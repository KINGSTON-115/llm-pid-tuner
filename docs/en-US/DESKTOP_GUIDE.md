# Native desktop workbench

The workbench uses PySide6 / Qt Widgets and opens as a standalone window. No browser or Node.js is needed.
It shares the existing tuning engine, PID guardrails, rollback and convergence checks.

## Run

**Windows portable build:** download `llm-pid-tuner-v2.7.0-windows-x64.zip` from the
[v2.7.0 Release](https://github.com/KINGSTON-115/llm-pid-tuner/releases/tag/v2.7.0), extract the entire folder,
and open `llm-pid-tuner-desktop.exe`. Python is not required. Keep `_internal` beside the EXEs.
The included `llm-pid-tuner.exe` supports terminal commands. Copy your old `config.json` into the new folder
to retain settings when upgrading; personal config files and credentials are not included in the release.

Use **Python 3.10+**:
check out the `v2.7.0` tag or a newer `dev` revision; source on `main` can lag behind release tags.

```powershell
python -m pip install -r requirements-desktop.txt
python launcher.py
```

`python desktop_main.py` and `python launcher.py gui` also open the desktop UI.
On Windows, open `desktop_main.pyw` with the Python installation containing the dependencies for a console-free launch.
The desktop supports Simplified Chinese and English throughout the interface.

For a packaged installation, open `dist/llm-pid-tuner-desktop/llm-pid-tuner-desktop.exe`.
Distribute the entire folder, including `_internal`. The packaged desktop reads `config.json` next to the EXE;
source launches read it from the working directory. Native desktop bundles are available starting with v2.5.0.

## Appearance and language

Use the sidebar to choose **Light**, **Dark**, or **System** appearance. System is the default
and follows operating system changes live. The theme covers the main window, charts, menus,
settings, file dialogs, and the native Windows title bar on supported Windows builds.

Choose **简体中文 / English** to switch the entire interface without restarting. Built-in messages,
existing activity logs, offline explanations, table headers and dialogs update immediately.
Switching during sampling or a pause preserves the data, history and current gains. Existing model
analysis and external diagnostics keep their original text. The next AI request asks for the selected
language; a request already in flight keeps its original language.

The choices are saved in local `config.json` as `DESKTOP_THEME` (`light` / `dark` / `system`)
and `DESKTOP_LANGUAGE` (`zh` / `en`). A failed save keeps the previous preferences and displays
an error. With no saved language, the system language is used. `python launcher.py gui --lang en`
overrides the startup language for that launch without changing the saved preference.
CSV and JSON field names remain stable for downstream tools.

## Use

The default **local thermal simulation / offline rules** runs without an API key or network requests.
Set initial PID gains and a setpoint, then select Start. The plots show actual simulated response,
setpoint and control output; hover to inspect values. The analysis panel explains each decision,
and round history shows errors, overshoot and stability. Advanced settings default to 12 rounds,
100 samples per round and 10× simulation speed. Speed changes pacing, not the simulation time step.

## Test a change in cooling

Before your first run, drag **Kp, Ki or Kd** in Classic PID to preview the next 60 seconds. You can also enter exact values or select **Reset gains**. A preview never replaces a recorded experiment.

1. In **Thermal simulation**, enable **Advanced options → Screen for cooling changes**. It is off by default and works with offline rules or AI tuning. It requires local screening and takes extra computation.
2. Select **Start tuning**. The app tries joint parameter changes, then takes smaller steps if too few candidates qualify. Each AI request includes at most three shortlisted options. The model's own proposals go through the same checks.
3. After a completed run with sampled final gains, open **Analysis**. Each cooling case compares initial and final gains in three 60-second cold starts with different noise seeds. One case keeps cooling unchanged; the other two increase cooling by 30% or decrease it by 20% at 30 seconds.

**2/3 passed** means one case still needs review. Look for the flagged overshoot, settling time or error. Passing all three checks shows an improvement over the initial gains in these simulations, not convergence or hardware safety. This option is unavailable for serial hardware and Simulink.

The Windows ZIP includes Rust acceleration for local previews, screening and replays. It does not affect live sampling or model latency. From source, the [native extension](https://github.com/KINGSTON-115/llm-pid-tuner/blob/v2.7.0/native/README.md) is optional. Missing extensions and unsupported formulas fall back to Python with a smaller search budget, so the selected gains may differ.

## Try another controller

In **Thermal simulation**, open **Classic PID** and try Incremental PID, Anti-windup PID, Filtered D, Feedforward PID or first-order LADRC. Choose **Edit** to change initial values, bounds, step limits and locks. Select **JSON** to import a formula. The Windows ZIP includes `examples/controllers/cascaded_thermal.json`. [Detailed formula guide in Chinese](../zh-CN/CONTROLLERS.md)

- Before the first run, the 60-second preview uses fixed parameters. It does not call an API or record samples.
- In AI mode, the local heat model screens proposals before applying them. After repeated errors the app pauses requests and switches to local search. No MCP server is required.
- Once the final parameters have been sampled, open **Compare runs → Replay** to compare three matched cold starts. Gains restored at the end may still be unverified. Test again before using them.
- To compare existing data, open a desktop CSV in **Compare runs** or import a UTF-8 CSV with `timestamp_ms,setpoint,input`. Use `time_s` instead for seconds.

## Connect a model or device

Use **Connections** to configure the model API, serial protocol or Simulink paths.
Only edited fields are saved; unknown config keys are preserved. API keys are masked in the UI but
stored in the existing local JSON config, not an encrypted credential store. Environment overrides
are reapplied on the next launch. AI mode uses the project's existing provider clients.
Existing OrcaRouter credentials and model selections are reused. Configure login and catalog selection
through `python tuner.py --orcarouter-settings`; the desktop keeps those provider fields read-only.

- **Hardware:** select an explicit serial port, or `DEMO` for the virtual device. Use **Check telemetry** to inspect readings without writing gains. Actual tuning writes to the device; supervise it and keep independent limits and a power cutoff. Initial PID and
  setpoint are read from telemetry; connecting does not overwrite them. AI tuning applies subsequent
  adjustments. The read-only MSPM0 DataVision profile is not supported for desktop tuning.
- **Simulink:** requires a local MATLAB Engine installation and a configured model/output signal.
  Advanced dual-controller and separate gain-block settings still come from `config.json`.
  Curves arrive per simulation step. See the [MATLAB guide](MATLAB_GUIDE.md).

Pause suspends sampling and parameter application. An in-flight model request may finish, but its
result waits for resume. Stop ends the tuning session and releases connections; it does not send
an emergency-stop command to physical hardware. In-flight network and MATLAB calls may need to
finish or time out. Closing the window waits for worker cleanup.

Export CSV for complete telemetry or JSON for round metrics and final gains. The plot retains up
to 6,000 samples; export includes all samples spooled to disk. Export before restarting or closing,
which discards the temporary session. Dual-controller telemetry is included in CSV.

Legacy entry points remain: `python launcher.py --tui`, `python launcher.py sim`,
`python launcher.py tune COM5`, and `python launcher.py --plain`.
In the Windows bundle, replace `python launcher.py` with `.\llm-pid-tuner.exe` for these commands.
For OrcaRouter login and model selection, use `.\llm-pid-tuner.exe tune --orcarouter-settings`.

## Build

```powershell
python -m pip install -r requirements-desktop.txt pyinstaller pytest
python -m pytest
python -m PyInstaller --noconfirm llm-pid-tuner-desktop.spec
```

The desktop bundle has no console window and does not include WebEngine. Automated checks use
offline simulation, the virtual serial device and test doubles. Real hardware and Simulink models
require validation in their target environments.

Desktop regression checks cover switching preferences while paused, preserving data and history,
resuming and updating the setpoint, stop/cleanup, complete exports, failed saves, dialog signal cleanup,
invalid samples, time windows and the 6,000-point chart limit. Both themes have text/trace contrast
checks; all four theme/language combinations are checked at the compact window size.
Popup regression tests open appearance, language, run-mode and provider lists and inspect painted text
for normal and selected rows, repeated theme changes, mouse/keyboard selection and Windows DPI scaling.
