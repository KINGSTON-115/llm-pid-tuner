import json
import gc
import importlib.util
import os
from pathlib import Path
import time
from unittest.mock import patch, PropertyMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
if importlib.util.find_spec("PySide6") is None:
    pytest.skip("Install requirements-desktop.txt for native UI tests", allow_module_level=True)
from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtCore import QCoreApplication, QEvent, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QDialogButtonBox, QFileDialog, QStyle, QStyleOptionSpinBox
import shiboken6

from core.config import CONFIG, DEFAULT_CONFIG
from desktop.app import Workbench
from desktop.settings import SettingsDialog, save_settings
from desktop.widgets import STYLE
from desktop.theme import PALETTES
from desktop.preferences import Preferences


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    instance.setStyle("Fusion")
    # The Windows offscreen plugin does not enumerate system fonts.
    if not QFontDatabase.families():
        for path in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/segoeui.ttf"):
            if Path(path).exists():
                QFontDatabase.addApplicationFont(path)
    instance.setStyleSheet(STYLE)
    yield instance
    instance.closeAllWindows()
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    shiboken6.delete(instance)


def wait_for(app, condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(.01)
    assert condition(), "Timed out waiting for desktop state"


@pytest.fixture
def window(app, tmp_path):
    with patch.dict(CONFIG, {**DEFAULT_CONFIG, "CSV_EXPORT_PATH": "", "DESKTOP_LANGUAGE": "zh", "DESKTOP_THEME": "light"}, clear=True):
        with patch("core.config.CONFIG_PATH", str(tmp_path / "config.json")):
            widget = Workbench()
            widget.show()
            app.processEvents()
            yield widget
            if widget.session:
                widget.stop()
                wait_for(app, lambda: widget.session is None)
            widget.close()
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_real_run_reaches_ui_and_can_restart(app, window, tmp_path):
    window.samples.setValue(50)
    window.rounds.setValue(2)
    window.speed.setCurrentIndex(window.speed.findData(50))
    with patch("desktop.session.LLMTuner", side_effect=AssertionError("Unexpected network client")):
        window.start_button.click()
        assert not window.settings_button.isEnabled()
        wait_for(app, lambda: window.session is None)
        assert len(window.plot.samples) == 100
        assert window.table.rowCount() == 2
        assert window.metric_cards[0].value.text() != "—"
        assert window.start_button.isEnabled()
        assert window.export_button.isEnabled()
        window.archive.export_csv(str(tmp_path / "run.csv"))
        assert (tmp_path / "run.csv").stat().st_size > 100
        window.start_button.click()
        wait_for(app, lambda: window.session is None)
        assert window.archive.count == 100
        assert window.table.rowCount() == 2


def test_close_waits_for_worker_cleanup(app, window):
    window.samples.setValue(5000)
    window.start_button.click()
    worker = window.session
    wait_for(app, lambda: window.archive.count > 0)
    window.close()
    wait_for(app, lambda: not window.isVisible())
    assert not worker.running


def test_formula_editor_inspects_raw_symbols_and_saves_a_runnable_controller(app, window):
    from desktop.formula_editor import FormulaEditor, EXAMPLE
    editor = FormulaEditor(window)
    editor.editor.setPlainText("outer = gain * error\nu = lowpass(outer, tau)")
    assert not editor.inspect()  # Bounds are still required before saving.
    assert editor.last_inspection["symbols_requiring_parameter_bounds_or_signal_bindings"] == ["gain", "tau"]
    assert "gain" in editor.inspection.toPlainText()
    editor.editor.setPlainText(json.dumps(EXAMPLE))
    assert editor.inspect()
    editor.save()
    assert CONFIG["CONTROLLER_SPEC"] == EXAMPLE
    editor.deleteLater()
    window.samples.setValue(50)
    window.rounds.setValue(2)
    window.speed.setCurrentIndex(window.speed.findData(50))
    window._mode_changed()
    assert not window.gains["p"].isEnabled()
    window.start_session()
    assert not window.formula_button.isEnabled()
    wait_for(app, lambda: window.session is None, timeout=10)
    result = window.archive.result
    assert result["final_parameters_verified"]
    assert result["controller_kind"] == "formula"
    assert result["final_pid"] is None
    assert "Kp=" in window.current_pid.text()
    assert window.archive.count == 100


def test_controls_remain_readable_and_modes_are_explicit(app, window):
    for spin in window.gains.values():
        assert spin.lineEdit().width() >= 40
    window.mode.setCurrentIndex(window.mode.findData("hardware"))
    assert window.port.isVisible()
    assert window.strategy.currentData() == "ai"
    assert not window.gains["p"].isEnabled()
    window.resize(1120, 760)
    app.processEvents()
    assert window.start_button.isVisible()
    assert window.stop_button.isVisible()
    window.history_nav.click()
    assert window.tabs.currentWidget() is window.table


def test_settings_mask_key_and_only_persist_edits(app, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"LLM_API_KEY": "saved-secret", "custom": {"keep": True}}))
    with patch.dict(CONFIG, {**DEFAULT_CONFIG, "LLM_API_KEY": "env-secret"}, clear=True):
        with patch("core.config.CONFIG_PATH", str(path)):
            dialog = SettingsDialog()
            assert dialog.fields["LLM_API_KEY"].echoMode() == QLineEdit.EchoMode.Password
            dialog.fields["LLM_MODEL_NAME"].setText("test-model")
            dialog._save()
            assert dialog.result() == QDialog.DialogCode.Accepted
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    saved = json.loads(path.read_text())
    assert saved["LLM_API_KEY"] == "saved-secret"
    assert saved["custom"] == {"keep": True}
    assert saved["LLM_MODEL_NAME"] == "test-model"


def test_invalid_config_file_is_not_overwritten(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("invalid JSON")
    with pytest.raises(ValueError):
        save_settings({"LLM_MODEL_NAME": "new"}, path)
    assert path.read_text() == "invalid JSON"


def test_existing_orcarouter_model_stays_read_only(app):
    with patch.dict(CONFIG, {"LLM_PROVIDER": "orcarouter_oauth", "LLM_MODEL_NAME": "orcarouter/auto"}):
        dialog = SettingsDialog()
        assert dialog.fields["LLM_PROVIDER"].currentData() == "orcarouter_oauth"
        assert not dialog.fields["LLM_MODEL_NAME"].isEnabled()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_live_theme_and_language_switch_preserves_paused_session(app, window, tmp_path):
    window.samples.setValue(5000)
    window.start_button.click()
    worker, archive, plot = window.session, window.archive, window.plot
    wait_for(app, lambda: archive.count > 3)
    window.pause_button.click()
    QTest.qWait(150)  # Let an in-flight sample and the event queue settle.
    count, points = archive.count, list(plot.samples)
    assert worker.controller.is_paused
    window.language_select.setCurrentIndex(window.language_select.findData("en"))
    window.theme_select.setCurrentIndex(window.theme_select.findData("dark"))
    QTest.qWait(150)
    assert window.session is worker and window.archive is archive and window.plot is plot
    assert archive.count == count and list(plot.samples) == points
    assert worker.controller.is_paused and window.pause_button.text() == "Resume"
    assert "Paused" in window.badge.text()
    assert window.start_button.text() == "Start tuning"
    assert window.mode.currentData() == "python" and window.strategy.currentData() == "offline"
    assert not window.mode.isEnabled() and not window.settings_button.isEnabled()
    assert window.plot.colors == PALETTES["dark"]
    assert app.palette().color(QPalette.ColorRole.Window).name() == PALETTES["dark"].background
    assert "Collecting data for round 1." in window.logs.toPlainText()
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved == {"DESKTOP_LANGUAGE": "en", "DESKTOP_THEME": "dark"}
    window.setpoint.setValue(140)
    window.apply_setpoint.click()
    window.pause_button.click()
    wait_for(app, lambda: any(s["setpoint"] == 140 for s in plot.samples))
    window.stop_button.click()
    wait_for(app, lambda: window.session is None)
    assert window.archive.result["completed_reason"] == "stopped_by_user"
    assert window.start_button.isEnabled()
    assert "Stopped" in window.badge.text()


def test_completed_history_and_offline_analysis_retranslate_without_data_loss(app, window, tmp_path):
    window.rounds.setValue(2)
    window.samples.setValue(50)
    window.speed.setCurrentIndex(window.speed.findData(50))
    window.start_button.click()
    wait_for(app, lambda: window.session is None)
    metrics = list(window.archive.metrics)
    pid, count = dict(window.archive.result["final_pid"]), window.archive.count
    window.range_select.setCurrentIndex(1)
    window.history_nav.click()
    window.preferences.set_language("en")
    assert window.table.horizontalHeaderItem(0).text() == "Round"
    assert window.table.item(0, 4).text() == "Slow response"
    assert "Offline rules" in window.analysis.toPlainText()
    assert "Final PID" in window.current_pid.text()
    assert window.tabs.currentWidget() is window.table and window.history_nav.isChecked()
    assert window.range_select.currentData() == 60 and window.plot.window_seconds == 60
    assert window.archive.count == count and window.archive.metrics == metrics
    assert window.archive.result["final_pid"] == pid
    for fmt in ("csv", "json"):
        path = tmp_path / ("export." + fmt)
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")) as choose:
            window.export(fmt)
        assert choose.call_args.args[1] == "Export this experiment"
        assert choose.call_args.kwargs["options"] == QFileDialog.Option.DontUseNativeDialog
        assert path.stat().st_size > 100
    window.preferences.set_language("zh")
    assert window.table.item(0, 4).text() == "响应偏慢"
    assert "离线规则" in window.analysis.toPlainText()


def test_settings_retranslate_keeps_edits_and_masks_secrets(app, window):
    dialog = SettingsDialog(window)
    try:
        dialog.fields["LLM_MODEL_NAME"].setText("my-unsaved-model")
        window.preferences.set_language("en")
        assert dialog.windowTitle() == "Connections · LLM PID Tuner"
        assert dialog.fields["LLM_API_BASE_URL"].accessibleName() == "API URL"
        assert dialog.fields["LLM_PROVIDER"].currentText() == "OpenAI compatible"
        assert dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).text() == "Save settings"
        assert dialog.fields["LLM_MODEL_NAME"].text() == "my-unsaved-model"
        assert dialog.fields["LLM_API_KEY"].echoMode() == QLineEdit.EchoMode.Password
        window.preferences.set_theme("dark")
        assert dialog.palette().color(QPalette.ColorRole.Window).name() == PALETTES["dark"].background
    finally:
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_closed_settings_disconnects_language_callback(app, window, capsys):
    dialog = SettingsDialog(window)
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    window.preferences.set_language("en")
    app.processEvents()
    assert "already deleted" not in capsys.readouterr().err


def test_preference_write_failure_rolls_back_ui_and_memory(app, window, tmp_path):
    original_style = app.styleSheet()
    with patch("desktop.settings.os.replace", side_effect=OSError("disk unavailable")):
        with patch("desktop.app.warning") as warn:
            window.theme_select.setCurrentIndex(window.theme_select.findData("dark"))
        assert warn.call_count == 1
    assert window.preferences.theme == "light" and window.theme_select.currentData() == "light"
    assert not (tmp_path / "config.json").exists()
    assert CONFIG["DESKTOP_THEME"] == "light" and app.styleSheet() == original_style
    assert not list(tmp_path.glob(".pid-config-*"))
    with patch("desktop.settings.save_settings", side_effect=ValueError("invalid JSON")):
        with patch("desktop.app.warning"):
            window.language_select.setCurrentIndex(window.language_select.findData("en"))
    assert window.preferences.language == "zh" and window.language_select.currentData() == "zh"
    assert window.start_button.text() == "开始调参"


def test_restart_honors_saved_preferences_and_cli_override(app, window):
    window.preferences.set_theme("dark")
    window.preferences.set_language("en")
    reloaded = Preferences()
    try:
        assert reloaded.theme == "dark" and reloaded.language == "en"
    finally:
        reloaded.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    overridden = Preferences(language="zh")
    try:
        assert overridden.language == "zh" and CONFIG["DESKTOP_LANGUAGE"] == "en"
    finally:
        overridden.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_system_theme_tracks_os_changes_only_while_selected(app, window):
    preferences = window.preferences
    with patch.object(Preferences, "resolved_theme", new_callable=PropertyMock, return_value="dark"):
        preferences.set_theme("system")
        assert window.plot.colors == PALETTES["dark"]
    with patch.object(Preferences, "resolved_theme", new_callable=PropertyMock, return_value="light"):
        preferences._system_changed(Qt.ColorScheme.Light)
        assert window.plot.colors == PALETTES["light"]
    preferences.set_theme("dark")
    with patch.object(preferences, "_apply_theme") as apply:
        preferences._system_changed(Qt.ColorScheme.Light)
        apply.assert_not_called()


def test_chart_rejects_corrupt_samples_and_bounds_memory(app, window):
    plot = window.plot
    sample = {"timestamp": 0, "input": 20, "setpoint": 100, "pwm": 25, "error": 80, "p": 1, "i": .1, "d": 0}
    for invalid in ({}, {**sample, "input": float("nan")}, {**sample, "timestamp": None},
                    {**sample, "pwm": "bad"}, {**sample, "input": 1e300}):
        assert not plot.add_sample(invalid)
        window._event({**invalid, "type": "sample"})
    assert len(plot.samples) == 0 and window.archive.count == 0
    window._event({**{k: str(v) for k, v in sample.items()}, "type": "sample"})
    assert window.metric_cards[0].value.text() == "20.00" and window.archive.count == 1
    for i in range(1, 6100):
        assert plot.add_sample({**sample, "timestamp": i * 1000})
    assert len(plot.samples) == 6000
    assert not plot.add_sample({**sample, "timestamp": 1})
    plot.window_seconds = 60
    assert len(plot.visible_samples()) == 61
    for theme in ("light", "dark"):
        plot.set_theme(theme)
        plot.hover_x = plot.width() / 2
        assert not plot.grab().isNull()
    plot.clear()
    assert not plot.samples and plot.hover_x is None
    assert not plot.grab().isNull()


def test_numeric_step_buttons_work_in_both_themes(app, window):
    spin = window.setpoint
    for theme in ("light", "dark"):
        window.preferences.set_theme(theme)
        option = QStyleOptionSpinBox()
        spin.initStyleOption(option)
        spin.setValue(200)
        for control, expected in ((QStyle.SubControl.SC_SpinBoxUp, 201), (QStyle.SubControl.SC_SpinBoxDown, 200)):
            rect = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, control, spin)
            QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=rect.center())
            assert spin.value() == expected


def assert_popup_text(view, row, color):
    """Check painted glyphs, since the native combo delegate can ignore view colors."""
    rect = view.visualRect(view.model().index(row, 0)).adjusted(12, 2, -12, -2)
    image = view.viewport().grab().toImage()
    scale = image.devicePixelRatio()
    rect = QRect(round(rect.x() * scale), round(rect.y() * scale),
                 round(rect.width() * scale), round(rect.height() * scale))
    rect = rect.intersected(image.rect())
    expected = QColor(color)
    matches = sum(
        max(abs(actual.red() - expected.red()), abs(actual.green() - expected.green()),
            abs(actual.blue() - expected.blue())) < 48
        for y in range(rect.top(), rect.bottom() + 1)
        for x in range(rect.left(), rect.right() + 1)
        for actual in (image.pixelColor(x, y),)
    )
    assert matches >= 10, f"Row {row}: no readable text in {color} ({matches} matching pixels)"


@pytest.mark.parametrize("language", ["zh", "en"])
def test_popup_items_paint_readably_after_theme_changes(app, window, language):
    window.preferences.set_language(language)
    dialog = SettingsDialog(window)
    try:
        dialog.show()
        # Include sidebar, main form and settings; reopen the same views after each switch.
        combos = (window.theme_select, window.language_select, window.mode,
                  dialog.fields["LLM_PROVIDER"])
        for theme in ("light", "dark", "light"):
            window.preferences.set_theme(theme)
            colors = PALETTES[theme]
            for combo in combos:
                combo.showPopup()
                app.processEvents()
                view = combo.view()
                assert view.isVisible()
                selected = combo.currentIndex()
                assert_popup_text(view, selected, colors.accent)
                for row in range(combo.count()):
                    if row != selected:
                        assert_popup_text(view, row, colors.text)
                combo.hidePopup()
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_theme_popup_mouse_and_language_popup_keyboard_selection(app, window):
    combo = window.theme_select
    for theme in ("dark", "light"):
        combo.showPopup()
        app.processEvents()
        row = combo.findData(theme)
        rect = combo.view().visualRect(combo.model().index(row, 0))
        QTest.mouseClick(combo.view().viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        app.processEvents()
        assert not combo.view().isVisible()
        assert window.preferences.theme == theme
    combo = window.language_select
    combo.setFocus()
    QTest.keyClick(combo, Qt.Key.Key_Space)
    QTest.keyClick(combo.view(), Qt.Key.Key_End)
    QTest.keyClick(combo.view(), Qt.Key.Key_Return)
    app.processEvents()
    assert window.preferences.language == "en"
    assert window.start_button.text() == "Start tuning"


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_compact_layout_and_controls_are_usable(app, window, language, theme):
    window.preferences.set_language(language)
    window.preferences.set_theme(theme)
    window.resize(1120, 760)
    window.advanced_button.click()
    app.processEvents()
    assert window.size().width() == 1120
    for spin in window.gains.values():
        assert spin.lineEdit().width() >= 40
    for widget in (window.start_button, window.pause_button, window.stop_button, window.theme_select, window.language_select):
        assert widget.isVisible()
        assert window.rect().contains(widget.mapTo(window, widget.rect().center()))
    assert not window.grab().isNull()


def test_passive_demo_and_close_while_listening(app, window):
    from desktop.telemetry import TelemetryDialog
    from hw.bridge import SerialBridge
    assert not window.probe_button.isVisible()
    window.mode.setCurrentIndex(window.mode.findData("hardware"))
    assert window.probe_button.isVisible()
    with patch.object(SerialBridge, "send_command") as send, patch("desktop.session.LLMTuner") as tuner:
        dialog = TelemetryDialog(window, "DEMO", 115200, "generic_serial_csv")
        dialog.show()
        wait_for(app, lambda: dialog.close_button.text() == "确定")
        assert "PID" in dialog.status.text() and "Kp" in dialog.details.text()
        dialog.close()
        other = TelemetryDialog(window, "DEMO", 115200, "generic_serial_csv")
        other.show()
        other.reject()
        wait_for(app, lambda: not other.isVisible())
        assert not other.worker.isRunning()
        send.assert_not_called()
        tuner.assert_not_called()


def test_final_parameters_are_not_silently_assumed_verified(app, window):
    window._event({"type": "session_finished", "result": {"final_pid": {"p": 1, "i": 0, "d": 0},
                                                         "final_pid_verified": False}})
    assert "未验证" in window.current_pid.text()
    assert "未验证" in window.statusBar().currentMessage()
    window._event({"type": "session_finished", "result": {"final_parameters": {"gain": 1},
                                                         "final_parameters_verified": True}})
    assert "已采样评估" in window.current_pid.text()


def test_comparison_demo_import_two_files_and_recover_from_error(app, window, tmp_path):
    from desktop.comparison import ComparisonDialog
    with patch("desktop.session.LLMTuner", side_effect=AssertionError("Unexpected network")):
        dialog = ComparisonDialog(window)
        dialog.show()
        app.processEvents()
        assert len(dialog.plot.runs) == 2
        assert "积分" in dialog.note.text()
        before = window.gains["i"].value()
        dialog.integral.setValue(0)
        assert dialog.plot.runs[0].trace == dialog.plot.runs[1].trace
        dialog.integral.setValue(60)
        assert dialog.plot.runs[1].metrics["overshoot_percent"] > 1
        assert "超调" in dialog.note.text() and window.gains["i"].value() == before
        dialog.choices[1].setCurrentIndex(0)
        assert "同一段" in dialog.note.text()
        a = tmp_path / "a.csv"
        a.write_text("time_s,setpoint,input\n0,1,0\n1,1,1\n")
        b = tmp_path / "b.csv"
        b.write_text("timestamp_ms,setpoint,input\n0,2,0\n1000,2,1\n")
        dialog.load(a)
        wait_for(app, lambda: dialog.reader is None)
        assert len(dialog.plot.runs) == 1 and not dialog.integral.isVisible()
        assert "更换 B" in dialog.note.text()
        dialog.load(b, only_b=True)
        wait_for(app, lambda: dialog.reader is None)
        assert "不同" in dialog.note.text()
        assert dialog.cells[0][3].text() == "1" and dialog.cells[1][3].text() == "2"
        with patch("desktop.comparison.QApplication.clipboard") as clipboard:
            dialog.copy_result()
            text = clipboard.return_value.setText.call_args[0][0]
            assert "a.csv" in text and "b.csv" in text and "MAE" in text
            assert str(tmp_path) not in text
        b.write_text("time_s,setpoint,input\n0,1,bad\n")
        previous = list(dialog.plot.runs)
        dialog.load(b)
        wait_for(app, lambda: dialog.reader is None)
        assert dialog.plot.runs == previous and "第 2 行" in dialog.status.text()
        dialog.close()


def test_current_run_comparison_and_mode_switch_preserve_offline_choice(app, window):
    from desktop.comparison import ComparisonDialog
    window.resize(1120, 760)
    window.mode.setCurrentIndex(window.mode.findData("hardware"))
    app.processEvents()
    assert not window.probe_button.visibleRegion().isEmpty()
    window.mode.setCurrentIndex(window.mode.findData("python"))
    assert window.strategy.currentData() == "offline"
    window.samples.setValue(50)
    window.rounds.setValue(2)
    window.speed.setCurrentIndex(window.speed.findData(50))
    window.start_button.click()
    assert not window.compare_button.isEnabled() and not window.probe_button.isEnabled()
    wait_for(app, lambda: window.session is None)
    window.preferences.set_language("en")
    window.preferences.set_theme("dark")
    dialog = ComparisonDialog(window)
    dialog.show()
    wait_for(app, lambda: dialog.reader is None)
    assert [run.samples for run in dialog.plot.runs] == [50, 50]
    assert window.compare_button.text() == "Compare runs"
    assert dialog.grab().width() >= 900
    assert dialog.plot.runs[0].source == "Current run"
    dialog.current()
    dialog.reject()
    wait_for(app, lambda: not dialog.isVisible())
    assert window.archive.count == 100 and window.export_button.isEnabled()


def test_gain_sliders_sync_preview_reset_and_lock_during_a_run(window):
    initial = window.plot.preview
    slider, spin = window.gain_sliders["p"], window.gains["p"]
    slider.setValue(400)
    assert spin.value() == 2. and window.plot.preview != initial
    spin.setValue(82.5)
    assert slider.value() == slider.maximum() and spin.value() == 82.5
    slider.setValue(500)
    assert spin.value() == 41.25
    window.reset_gains.click()
    assert window.plot.preview == initial and slider.value() == 200
    assert not window.archive.count and not window.export_button.isEnabled()
    window._set_active(True)
    assert not slider.isEnabled() and not window.robust_search.isEnabled()
    window._set_active(False)
    assert slider.isEnabled() and window.robust_search.isEnabled()


def test_robust_switch_is_local_and_reports_each_group_in_both_languages(window, app):
    window.advanced_button.setChecked(True)
    if window.local_search.isChecked():
        window.local_search.click()
    assert not window.robust_search.isChecked()
    window.robust_search.click()
    assert window.local_search.isChecked() and not window.local_search.isEnabled()
    window.mode.setCurrentIndex(window.mode.findData("hardware"))
    assert not window.robust_search.isVisible()
    window.mode.setCurrentIndex(window.mode.findData("python"))
    assert window.robust_search.isVisible() and window.robust_search.isChecked()
    window.robust_search.click()
    assert window.local_search.isEnabled() and not window.local_search.isChecked()
    cases = {k: dict(recommended=k != 'weaker', issues=['tail'] if k == 'weaker' else [])
             for k in ('normal', 'stronger', 'weaker')}
    window.archive.result.update(final_pid=dict(p=1., i=.1, d=.05), replay=dict(scenarios=cases, recommended=False))
    window._analysis_event = dict(type="replay")
    window._render_analysis()
    assert "2/3" in window._verification_note() and "不建议" in window._verification_note()
    assert "散热减弱 20%    需复核：末段 MAE" in window.analysis.toPlainText()
    window.preferences.set_language("en")
    assert "Cooling −20%    Review: Tail MAE" in window.analysis.toPlainText()
    assert "cooling" in window.robust_search.text() and "Kp" in window.gain_sliders['p'].accessibleName()


def test_preview_is_live_local_and_never_exported(window, app):
    from sim.model import HeatingSimulator
    samples = window.plot.preview
    assert len(samples) == 300 and samples[-1]["timestamp"] == 60000
    assert not window.plot.samples and not window.archive.count and not window.export_button.isEnabled()
    assert "预览" in window.badge.text() and "60 秒" in window.analysis.toPlainText()
    with patch("desktop.session.SerialBridge") as device, patch("desktop.session.LLMTuner") as tuner:
        window.gains["i"].setValue(.3)
        assert samples != window.plot.preview
        window.reset_gains.click()
        assert window.plot.preview == samples
        window.setpoint.setValue(100)
        sim = HeatingSimulator(kp=1, ki=.1, kd=.05)
        sim.set_setpoint(100)
        for point in window.plot.preview:
            sim.compute_pid()
            sim.update()
            assert point == sim.get_data()
        assert window.metric_cards[0].value.text() == f"{sim.temp:.2f}"
        window.preferences.set_language("en")
        window.preferences.set_theme("dark")
        assert "preview" in window.badge.text() and "100" in window.analysis.toPlainText()
        assert window.session is None and not window.archive.count and not window.archive.metrics
        window.mode.setCurrentIndex(window.mode.findData("hardware"))
        assert not window.plot.preview and all(m.value.text() == "—" for m in window.metric_cards)
        assert "preview" not in window.badge.text()
        window.mode.setCurrentIndex(window.mode.findData("python"))
        with patch.dict(CONFIG, CONTROLLER_SPEC={"name": "custom"}):
            window._mode_changed()
            assert not window.plot.preview and not window.gain_group.isVisible()
        device.assert_not_called()
        tuner.assert_not_called()


@pytest.mark.parametrize("language", ["zh", "en"])
def test_first_screen_and_chart_focus_on_laptop(window, app, language):
    window.preferences.set_language(language)
    window.resize(1060, 650)
    app.processEvents()
    assert window.control_scroll.verticalScrollBar().maximum() == 0
    for widget in (window.mode, window.setpoint, window.gains["d"], window.advanced_button, window.start_button):
        assert not widget.visibleRegion().isEmpty()
    assert all(not card.icon.isVisible() for card in window.metric_cards)
    original = window.plot.height()
    window.focus_chart.click()
    app.processEvents()
    assert not window.activity_card.isVisible() and window.plot.height() > original
    assert window.start_button.isVisible()
    window.logs_nav.click()
    app.processEvents()
    assert window.activity_card.isVisible() and window.tabs.currentWidget() is window.logs
    assert window.logs_nav.isChecked() and not window.focus_chart.isChecked()
    window.mode.setCurrentIndex(window.mode.findData("hardware"))
    app.processEvents()
    assert not window.probe_button.visibleRegion().isEmpty()
    assert not window.gain_group.isVisible()


def test_history_highlights_preserve_real_data_and_reset_on_restart(app, window):
    window.samples.setValue(50)
    window.rounds.setValue(2)
    window.speed.setCurrentIndex(window.speed.findData(50))
    window.local_search.setChecked(False)
    window.start_session()
    assert not window.plot.preview and not window.start_button.isVisible()
    assert window.pause_button.isVisible() and window.stop_button.isVisible()
    assert window.apply_setpoint.isVisible() and not window.gain_group.isVisible()
    wait_for(app, lambda: window.session is None)
    assert not window.plot.preview and not window.apply_setpoint.isVisible()
    previous = list(window.plot.samples)
    assert [s["round"] for s in previous] == [1] * 50 + [2] * 50
    window.history_nav.click()
    window.table.selectRow(1)
    assert window.plot.selected_round == 2 and "第 2 轮" in window.sample_label.text()
    window.plot.hover_x = window.plot.width() / 2
    assert not window.plot.grab().isNull()
    window.preferences.set_language("en")
    assert window.plot.selected_round == 2 and "Round 2" in window.sample_label.text()
    window.range_select.setCurrentIndex(1)
    window.gains["i"].setValue(.3)
    assert list(window.plot.samples) == previous and not window.plot.preview
    window.overview.click()
    assert window.plot.selected_round is None
    window.history_nav.click()
    window.table.selectRow(0)
    window.start_session()
    assert window.plot.selected_round is None
    wait_for(app, lambda: window.session is None)
    assert window.archive.count == 100 and not window.plot.preview


@pytest.mark.parametrize("low,high", [(0., 0.), (-2., -2.), (-1., 0.), (-.02, .01), (0., 200.), (1.e-9, 1.e-7)])
def test_plot_ticks_cover_the_data(low, high):
    from desktop.widgets import axis_scale
    lower, upper, ticks = axis_scale(low, high, 4)
    assert upper >= high and lower <= low
    assert upper > lower and 1 <= ticks <= 8


def test_controller_library_parameters_preview_and_comparison(app, window):
    from desktop.comparison import ComparisonDialog
    from desktop.parameters import ParameterDialog
    from core.controller_catalog import template, TEMPLATE_IDS
    for key in TEMPLATE_IDS:
        window.law.setCurrentIndex(window.law.findData(key))
        assert len(window.plot.preview) == 300 and not window.archive.count
    assert window.law.currentData() == 'ladrc' and not window.gain_group.isVisible()
    initial = window.plot.preview[-1]['input']
    sheet = ParameterDialog(window, 'ladrc', template('ladrc'))
    assert sheet.rows['b0']['locked'].isChecked()
    sheet.rows['wc']['value'].setText('0.2')
    sheet.rows['ratio']['locked'].setChecked(True)
    sheet.submit()
    with patch('desktop.parameters.ParameterDialog', return_value=sheet), patch.object(sheet,'exec',return_value=1):
        window.edit_parameters.click()
    assert window._spec()['parameters']['ratio']['locked']
    assert window.plot.preview[-1]['input'] != initial
    window.preferences.set_language('en')
    assert 'Lock' in window.law_hint.text()
    window.mode.setCurrentIndex(window.mode.findData('hardware'))
    assert window._spec() is None and not window.law.isVisible() and not window.plot.preview
    window.mode.setCurrentIndex(window.mode.findData('python'))
    window.samples.setValue(50)
    window.rounds.setValue(2)
    window.speed.setCurrentIndex(window.speed.findData(50))
    window.start_session()
    assert not window.edit_parameters.isEnabled() and not window.law.isEnabled()
    wait_for(app, lambda: window.session is None, timeout=10)
    assert window.archive.result['final_parameters']['ratio'] == 4.
    assert 'Error' in window.metric_cards[0].hint.text() and 'Initial' in window.law_hint.text()
    assert 'Cold replay' in window.analysis.toPlainText() and window.archive.count == 100
    dialog = ComparisonDialog(window)
    dialog.controllers()
    assert len(dialog.sources[0]) == 6 and all(r.samples == 301 for r in dialog.sources[0])
    dialog.replay()
    assert len(dialog.sources[0]) == 6
    for run, side in zip(dialog.plot.runs, ('before', 'after')):
        assert run.metrics['mae'] == pytest.approx(window.archive.result['replay']['trials'][0][side]['mae'])
    dialog.deleteLater()


def test_benchmark_is_offline_until_confirmed_and_exports_without_rerun(window, app, tmp_path):
    from desktop.benchmark_dialog import BenchmarkDialog, ModelDialog
    CONFIG['LLM_API_BASE_URL'] = 'http://127.0.0.1:8123/v1'
    window.resize(1060, 650)
    app.processEvents()
    assert window.benchmark_button.text() == '模型评测' and window.benchmark_button.isVisible()
    window._set_active(True)
    assert not window.benchmark_button.isEnabled()
    window._set_active(False)
    dialog = BenchmarkDialog(window)
    dialog.show()
    dialog.rounds.setValue(2)
    assert dialog.plan().max_attempts == 0 and not dialog.cap.isEnabled()
    with patch('desktop.benchmark.LLMTuner') as client:
        editor = ModelDialog(dialog, ())
        editor.fields[0][0].setText('test-one')
        editor.fields[1][0].setText('test-two')
        editor.fields[1][1].setText('0.3')
        editor.fields[1][2].setText('2')
        editor.accept()
        dialog.models = editor.models
        dialog.update_budget()
        assert dialog.plan().max_attempts == 16 and dialog.cap.isEnabled()
        assert dialog.models[1].output_per_million == 2
        with patch.object(dialog, 'confirm', return_value=False) as confirm:
            dialog.start.click()
            confirm.assert_called_once()
        assert dialog.worker is None and not dialog.report
        dialog.models = ()
        dialog.update_budget()
        dialog.start.click()
        assert not dialog.start.isEnabled() and dialog.stop.isVisible()
        wait_for(app, lambda: dialog.worker is None, timeout=15)
        assert dialog.trials.rowCount() == 2 and dialog.scores.rowCount() == 1
        assert window.archive.count == 0 and dialog.exports[0].isEnabled()
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(tmp_path / 'test'), '')):
            dialog.exports[1].click()
        assert json.loads((tmp_path / 'test.json').read_text(encoding='utf8'))['max_attempts'] == 0
        dialog.reject()
        window.preferences.set_language('en')
        window.preferences.set_theme('dark')
        review = BenchmarkDialog(window)
        review.show()
        app.processEvents()
        assert window.benchmark_button.text() == 'Benchmark' and review.trials.rowCount() == 2
        assert review.rounds.value() == 2 and review.tabs.tabText(0) == 'Results'
        client.assert_not_called()
        review.reject()


def test_benchmark_close_drains_the_worker(window, app):
    from desktop.benchmark_dialog import BenchmarkDialog
    dialog = BenchmarkDialog(window)
    dialog.law.setCurrentIndex(6)
    dialog.show()
    dialog.start.click()
    dialog.close()
    wait_for(app, lambda: dialog.worker is None and not dialog.isVisible())
    assert dialog.report['cancelled'] and dialog.report['max_attempts'] == 0
