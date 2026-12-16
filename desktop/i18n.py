"""Desktop copy, translated at render time so existing sessions can change language."""
from __future__ import annotations

import re
from core.i18n import get_language


# One entry owns both languages; identifiers and exported data remain language neutral.
TEXT = {
    "law_source_model": ("模型建议", "Model"), "law_source_local": ("本地筛选", "Local"),
    "law_source_hold": ("保持参数", "Hold"),
    "law_selector": ("控制器类型", "Controller type"),
    "law_classic": ("经典 PID", "Classic PID"),
    "law_incremental": ("增量式 PID", "Incremental PID"),
    "law_backcalc": ("抗饱和 PID", "Anti-windup PID"),
    "law_filtered": ("微分滤波 PID", "Filtered D · PID"),
    "law_feedforward": ("前馈 + PID", "Feedforward PID"),
    "law_ladrc": ("一阶 LADRC", "1st-order LADRC"),
    "law_custom": ("自定义公式", "Custom formula"),
    "about_classic": ("位置式 PID，积分状态限制在 ±500。编辑范围或锁定后使用等价公式运行。", "Positional PID, integral clamped at ±500. Edited settings run as an equivalent formula."),
    "about_incremental": ("根据误差变化累加输出，反馈上一拍的限幅值。锁定 Kd 为 0 可试增量式 PI。", "Accumulate changes from the last clipped command. Lock Kd at zero for incremental PI."),
    "about_backcalc": ("用实际输出与未限幅输出之差修正积分，减轻长时间饱和造成的超调。", "Back-calculation corrects the integrator using the previous saturation error."),
    "about_filtered": ("对测量值微分并低通滤波，减弱噪声，避免设定值突变引起微分冲击。", "Low-pass the measurement derivative to reduce noise and setpoint kick."),
    "about_feedforward": ("以环境温度 20 °C 为基准估算稳态加热量，再用 PID 修正误差。", "Estimate heater effort relative to 20 °C ambient, then correct the error with PID."),
    "about_ladrc": ("扩张状态观测器估计温度和总扰动。先固定模型增益 b0，调整带宽和观测器倍率。", "Estimate temperature and total disturbance. Start with b0 locked; tune bandwidth and observer ratio."),
    "about_custom": ("仅调整已声明的参数，锁定项保持当前值。", "Only declared parameters can change. Locked values stay fixed."),
    "coef_Kp": ("比例增益", "Proportional gain"), "coef_Ki": ("积分增益", "Integral gain"),
    "coef_Kd": ("微分增益", "Derivative gain"), "coef_Kaw": ("回算增益 (1/s)", "Back-calculation (1/s)"),
    "coef_tau": ("滤波时间常数 (s)", "Filter time (s)"), "coef_Kff": ("加热前馈增益", "Heater feedforward"),
    "coef_wc": ("控制带宽 (rad/s)", "Bandwidth (rad/s)"), "coef_ratio": ("观测器带宽倍率", "Observer ratio"),
    "coef_b0": ("输入增益估计", "Estimated input gain"),
    "law_edit": ("参数", "Edit"), "law_key": ("参数说明", "Parameter"), "law_value": ("初值", "Initial"),
    "law_min": ("下限", "Min"), "law_max": ("上限", "Max"), "law_max_step": ("单轮最大变化", "Max step"),
    "law_locked": ("锁定", "Lock"), "law_reset": ("重置模板", "Reset template"),
    "law_apply": ("应用并预览", "Apply & preview"), "law_copy": ("复制 JSON", "Copy JSON"),
    "law_help": ("参数仅用于内置温控仿真。锁定项不参与本地或 AI 调参。", "Thermal simulation only. Locks apply to both local and AI proposals."),
    "law_invalid": ("请检查初值、上下限和单轮步长；步长必须大于 0。", "Check initial values, bounds and positive step sizes."),
    "law_preview": ("固定参数预览 · 60 秒 · 未调参", "Fixed controller preview · 60 s · No tuning"),
    "law_compare_note": ("内置模板初值 · 同一温控对象、起点和噪声。仅作教学对照，不代表最优性能。", "Template defaults · same thermal plant, start and noise. For teaching, not a ranking of optimal performance."),
    "law_compare": ("控制器对比", "Controllers"), "law_replay": ("复验曲线", "Replay"),
    "law_before": ("调参前", "Initial"), "law_after": ("调参后", "Final"),
    "law_verdict": ("独立复验 · {status}", "Cold replay · {status}"),
    "law_pass": ("相对初值改善", "Improved over baseline"), "law_fail": ("不建议直接采用", "Not recommended"),
    "law_detail": ("同一目标，重置后运行 3 × 60 秒。以下为均值，任一组退化均需复核。", "Same target, 3 × 60 s from reset. Averages below; each trial must pass."),
    "law_nochange": ("未验证出有效改善", "No verified improvement"), "law_invalid_replay": ("复验无法完成", "Replay unavailable"),
    "law_calls": ("模型请求 {calls} 次 · 本地试跑 {runs} 次", "{calls} model requests · {runs} local trials"),
    "law_budget": ("本目标的 6 次模型请求已用完，继续本地筛选。", "Six model requests used for this target. Local screening continues."),
    "law_observe": ("模型连续建议观察，暂停调用并保持参数。", "Repeated OBSERVE: pausing model calls and holding parameters."),
    "law_blocked": ("模型建议持续无效或接口拒绝请求，已暂停调用，改用本地筛选。", "Model calls suspended after rejected requests or ineffective proposals. Using local screening."),
    "law_recheck": ("需复核：{issues}", "Review: {issues}"),
    "compare": ("实验对比", "Compare runs"),
    "lab_try_ki": ("试一试 · 拖动 B 的积分系数 Ki", "Try it · Adjust Ki for B"),
    "lab_no_ki": ("两条曲线重合了。把 Ki 从 0 慢慢往右拖，观察 B 的末段误差。", "The curves overlap. Increase Ki from zero and watch the tail error of B."),
    "lab_overshoot_note": ("B 已超过目标值。试着减小 Ki，观察超调量和调节时间分别怎么变。", "B overshoots the target. Reduce Ki and see what happens to overshoot and settling time."),
    "lab_demo": ("温控示例", "Thermal demo"),
    "lab_current": ("本次实验", "Current run"),
    "lab_import": ("导入 CSV…", "Open CSV…"),
    "lab_add": ("更换 B 文件…", "Load B file…"),
    "lab_copy": ("复制实验摘要", "Copy summary"),
    "lab_close": ("关闭", "Close"),
    "lab_loading": ("正在本地读取数据…", "Reading locally…"),
    "lab_local": ("仅在本机分析，不调用 AI。按轮次、目标、参数变化和时间回绕分段。", "Local only, no AI. Split by round, target, gains or clock reset."),
    "lab_copied": ("已复制曲线来源、参数和指标，可粘贴到实验报告。", "Copied sources, parameters and metrics for your report."),
    "lab_format_hint": ("可直接导入桌面端导出的 CSV，或自备 UTF-8 文件。表头：timestamp_ms,setpoint,input（时间列也可用 timestamp 毫秒或 time_s 秒）。", "Open a desktop export or a UTF-8 CSV with timestamp_ms,setpoint,input. Time can also be timestamp (ms) or time_s (s)."),
    "lab_round": ("第 {index} 轮", "Round {index}"),
    "lab_segment": ("实验 {slot} 的数据段", "Segment {slot}"),
    "lab_unknown": ("未记录控制参数", "No parameters recorded"),
    "lab_count": ("采样点", "Samples"), "lab_initial": ("起点", "Initial"), "lab_target": ("目标值", "Target"),
    "lab_duration": ("时长 (s)", "Duration (s)"), "lab_mae": ("平均绝对误差", "MAE"),
    "lab_tail": ("末段 MAE", "Tail MAE"), "lab_peak": ("超调 (%)", "Overshoot (%)"), "lab_settling": ("调节时间 (s)", "Settling (s)"),
    "lab_basis": ("横轴为相对时间，虚线为目标。MAE 按时间加权，末段取最后 20%。超调相对起点到目标的幅度，调节带为该幅度的 ±2%。— 表示无法计算或未稳定。", "Elapsed time · dashed targets. Time-weighted MAE; tail = last 20%. Overshoot and ±2% settling use the initial-to-target step. — means undefined or not settled."),
    "lab_example_note": ("试着看末段 MAE：同样从 20 升到 60，A 只用比例控制，B 加入了积分。为什么 A 稳定后仍离目标有一段距离？", "Compare tail MAE. Both start at 20 and target 60. A uses proportional control; B adds integral action. Why does A settle below target?"),
    "lab_single": ("只读到一个数据段。点击「更换 B 文件」添加另一份实验记录。", "One segment. Use Load B file to compare a second recording."),
    "lab_short": ("有数据段不足两个采样点，不能计算时间指标。请检查采样时间和参数是否每行都在变化。", "A segment has fewer than two samples. Check the clock and whether gains change on every row."),
    "lab_mismatch": ("两段的起点、目标或时长不同，不能据此判断哪组参数更好。请尽量用相同工况重测。", "Initial value, target or duration differs. Do not rank gains from these runs. Repeat under matched conditions."),
    "lab_same": ("A 和 B 是同一段数据，请切换数据段或更换 B 文件。", "Same segment in A and B. Select another segment or load a B file."),
    "lab_caution": ("请核对设备、单位和负载是否相同。指标只描述这段数据，不代表实机一定稳定。", "Check device, units and load. These measurements describe this window, not guaranteed stability."),
    "lab_limit": ("文件过大，请拆分为每份不超过 32 MiB、10 万个采样点和 2000 段。", "Split into files of at most 32 MiB, 100,000 samples and 2,000 segments each."),
    "lab_file": ("无法读取文件，请检查路径和读取权限。", "Cannot read file. Check its location and permissions."),
    "lab_range": ("数据超出可绘制范围，请检查单位与数值。", "Values out of range. Check units and data."),
    "lab_format": ("没有读到有效数据，请检查 UTF-8 编码、表头及唯一时间列。", "No valid data. Check UTF-8 encoding, headers and a single time column."),
    "lab_row": ("第 {line} 行无效，请检查列数、重复时间、数值或参数格式。", "Invalid row {line}. Check column count, duplicate times, numbers and parameters."),
    "probe": ("只读检测串口", "Check telemetry"),
    "probe_demo": ("DEMO 虚拟串口 · 非真实设备", "DEMO · Simulated device"),
    "probe_listening": ("正在监听，约 4 秒…", "Listening for up to 4 seconds…"),
    "probe_note": ("不发送指令，不调用 AI。打开串口可能使部分开发板复位。能读到参数不代表已验证写入。", "No commands or AI calls. Opening a port may reset some boards. Reading gains does not verify writes."),
    "probe_open_failed": ("无法打开串口。请检查端口号和驱动，并关闭其他串口监视器。", "Cannot open port. Check the port and driver, and close other serial monitors."),
    "probe_failed": ("检测中断。请检查连接后重试。", "Check interrupted. Check the connection and try again."),
    "probe_quiet": ("端口已打开，未收到数据。请检查波特率、接线和固件是否主动上报。", "Port open, no data. Check baud rate, wiring and whether firmware streams automatically."),
    "probe_bad_csv": ("收到数据，但不是有效 CSV。请检查波特率和每行格式：时间戳,目标值,实测值,PWM,误差,P,I,D。", "No valid CSV. Check baud rate and row format: timestamp,setpoint,input,pwm,error,p,i,d."),
    "probe_bad_format": ("收到数据但无法解析，请核对硬件协议与波特率。", "Cannot parse data. Check the device protocol and baud rate."),
    "probe_partial": ("能读取曲线，但 PID 上报不完整。自动调参需要每行第 6–8 列为 P、I、D。", "Telemetry received, but gains are missing. Auto-tuning needs P, I and D in columns 6–8 on every row."),
    "probe_data": ("已读取遥测数据，未检查参数回读。", "Telemetry received. Gain read-back was not checked."),
    "probe_pid": ("已读取曲线数据和 PID 参数", "Telemetry and reported gains received"),
    "probe_counts": ("已解析 {valid} / {total} 条数据", "Parsed {valid} of {total} messages"),
    "probe_values": ("目标 {sp:.5g}    实测 {pv:.5g}", "Target {sp:.5g}    Measured {pv:.5g}"),
    "evaluated": ("已采样评估，不代表达标", "Evaluated · not a pass guarantee"),
    "unevaluated": ("未验证，请勿直接采用", "Unverified · check before use"),
    "formula_title": ("自定义控制公式", "Custom controller formula"),
    "formula_hint": ("可先输入公式识别符号，再用 JSON 声明参数范围。Python 仿真执行公式；外部设备需绑定已有参数。清空并保存后使用标准 PID。", "Inspect raw equations first, then declare parameter bounds in JSON. Python simulation executes the formula; external devices need existing parameter bindings. Clear and save to use standard PID."),
    "formula_example": ("填入示例", "Use example"),
    "formula_import": ("导入 JSON", "Import JSON"),
    "formula_inspect": ("识别参数与信号", "Inspect dependencies"),
    "formula_clear": ("恢复标准 PID", "Use standard PID"),
    "formula_default": ("当前使用标准 PID。", "Standard PID is selected."),
    "local_search": ("先在本地仿真筛选参数", "Screen candidates in local simulation"),
    "formula_parameters": ("公式参数：{parameters}", "Formula parameters: {parameters}"),
    "formula_summary": ("所需信号：{signals}\n参数范围与单轮步长：\n{parameters}\n计算层级 ← 参数依赖；状态算子嵌套深度：\n{layers}\n延迟反馈节点：{feedback}", "Required signals: {signals}\nParameter bounds and per-round steps:\n{parameters}\nLayers ← parameter dependencies; state operator nesting:\n{layers}\nDelayed feedback nodes: {feedback}"),
    "formula_unresolved": ("待声明为参数（需范围）或绑定到测量信号：{symbols}", "Declare bounds for parameters or bind these measured signals: {symbols}"),
    "window": ("LLM PID Tuner · 桌面工作台", "LLM PID Tuner · Desktop workbench"),
    "title": ("调参工作台", "Tuning workbench"),
    "preview": ("仿真预览", "Simulation preview"),
    "preview_source": ("初始 PID 预览  ·  60 秒  ·  未调参", "Initial PID preview · 60 s · No tuning"),
    "preview_pv": ("预览末值 / PV", "End PV"),
    "preview_mae": ("预览全程均值", "Full preview"),
    "control_output": ("控制输出 · OUT", "Control output · OUT"),
    "time_range": ("曲线时间范围", "Plot time window"),
    "focus_chart": ("放大响应曲线", "Expand chart"),
    "restore_chart": ("显示实验记录", "Show activity"),
    "initial_gains": ("初始 PID", "Initial PID"),
    "reset_gains": ("恢复默认值", "Reset gains"),
    "run_summary": ("{rounds} 轮   ·   每轮 {count} 点", "{rounds} rounds   ·   {count} pts / round"),
    "workspace": ("工作空间", "WORKSPACE"),
    "overview": ("实时调参", "Live tuning"),
    "history": ("轮次记录", "Round history"),
    "preferences": ("偏好设置", "PREFERENCES"),
    "connections": ("连接设置", "Connections"),
    "appearance": ("外观", "Appearance"),
    "language": ("语言 / Language", "Language / 语言"),
    "light": ("白昼模式", "Light"), "dark": ("暗黑模式", "Dark"), "system": ("跟随系统", "System"),
    "local": ("本机运行", "RUNNING LOCALLY"),
    "native": ("原生桌面工作台", "Native desktop workbench"),
    "export": ("导出结果", "Export"), "csv": ("采样数据 · CSV", "Sample data · CSV"),
    "json": ("调参报告 · JSON", "Tuning report · JSON"),
    "pv": ("当前响应 / PV", "Response PV"), "mae": ("平均绝对误差", "MAE"),
    "overshoot": ("超调量", "Overshoot"), "steady": ("稳态误差", "Steady error"),
    "waiting": ("等待采样", "Awaiting samples"), "round_hint": ("每轮完成后更新", "Per round"),
    "overshoot_hint": ("相对当前目标值", "vs. setpoint"),
    "steady_hint": ("最后 20% 采样均值", "Final 20%"),
    "response": ("系统响应", "System response"), "actual": ("响应值", "Response"), "target": ("目标值", "Setpoint"),
    "all_samples": ("全部采样", "All samples"), "last_60": ("最近 60 秒", "Last 60 s"), "last_120": ("最近 120 秒", "Last 120 s"),
    "samples": ("{count:,} 个采样点 · 已评估 {round} 轮", "{count:,} samples · {round} rounds evaluated"),
    "plot_limit": (" · 图中保留最近 6,000 点", " · Chart shows last 6,000"),
    "hover_hint": ("悬停查看数值", "Hover to inspect"),
    "plot_accessible": ("实时响应与控制输出曲线", "Live response and control output chart"),
    "plot_empty": ("等待采样数据", "Waiting for samples"),
    "analysis": ("调参分析", "Analysis"), "logs": ("运行日志", "Activity log"),
    "preview_readout": ("60 秒预览   ·   目标 {target:g}    响应 {pv:.2f}    误差 {error:.2f}", "60 s preview   ·   Target {target:g}    Response {pv:.2f}    Error {error:.2f}"),
    "selected_round": ("已高亮第 {index} 轮  ·  悬停可查看对应采样值", "Round {index} highlighted · Hover for values"),
    "hidden_round": ("第 {index} 轮不在当前曲线范围内，请切换时间范围或导出 CSV。", "Round {index} outside chart. Change time range or export CSV."),
    "select_hint": ("选择一轮以高亮曲线", "Select a round to highlight"),
    "preview_guide": ("修改右侧的目标值或 Kp、Ki、Kd，查看固定参数下的 60 秒响应。\n点击「开始调参」后，预览会替换为本次实验的数据。", "Change the setpoint or gains to preview a 60 s response with fixed gains.\nStart tuning to replace this preview with session data."),
    "analysis_empty": ("第一次使用？点击左侧「实验对比」，观察温控示例，或导入自己的 CSV。\n想亲手调参？设置目标值，点击「开始调参」。离线规则无需 API Key。", "Open Compare runs to try a thermal demo or import CSV.\nTo run a simulation, set a target and start tuning. Offline rules need no API key."),
    "analysis_hardware": ("先选串口，再点「只读检测串口」。DEMO 是虚拟设备，不需要接板或 API Key。\n真实设备请先核对协议、波特率和参数回读，再开始调参。", "Choose a port and check telemetry. DEMO needs no board or API key for this check.\nBefore tuning a real board, verify the protocol, baud rate and reported gains."),
    "col_round": ("轮次", "Round"), "col_mae": ("平均误差", "Mean error"), "col_steady": ("稳态误差", "Steady error"),
    "col_overshoot": ("超调 %", "Overshoot %"), "col_status": ("系统状态", "System status"), "col_stable": ("连续稳定轮数", "Stable rounds"),
    "ready_hint": ("本地仿真已就绪。", "Local simulation ready."),
    "elapsed": ("实验用时  {time}", "Elapsed  {time}"),
    "config": ("实验配置", "Experiment"), "environment": ("运行环境", "Environment"),
    "python": ("本地热系统仿真", "Thermal simulation"), "hardware": ("串口硬件", "Serial hardware"),
    "strategy": ("调参策略", "Strategy"), "offline": ("离线规则体验", "Offline rules"), "ai": ("AI 自动调参", "AI tuning"),
    "port": ("串口", "Serial port"), "refresh": ("刷新", "Refresh"), "sp": ("目标值 SP", "Setpoint SP"),
    "apply_sp": ("应用运行时目标值", "Apply setpoint"), "gain_accessible": ("初始 K{gain}", "Initial K{gain}"),
    "current_pid": ("当前 PID · {pid}", "Current PID · {pid}"), "final_pid": ("最终 PID · {pid}", "Final PID · {pid}"),
    "controller2": ("控制器 2", "Controller 2"), "advanced": ("高级参数", "Advanced options"),
    "rounds": ("最大轮数", "Max. rounds"), "batch": ("每轮采样", "Samples / round"), "speed": ("仿真速度", "Sim. speed"),
    "start": ("开始调参", "Start tuning"), "pause": ("暂停", "Pause"), "resume": ("继续", "Resume"), "stop": ("停止", "Stop"),
    "offline_hint": ("本地热模型与保守规则。无需 API Key。", "Local simulation. No API key needed."),
    "ai_hint": ("使用配置的 AI 模型：{model}", "Configured AI model: {model}"),
    "hardware_hint": ("读取设备当前 PID 和目标值。AI 会写回参数；停止仅结束上位机调参。", "Reads device PID and setpoint. AI writes updated gains; Stop ends host tuning only."),
    "simulink_hint": ("读取所选模型当前 PID，按仿真步返回曲线。", "Reads PID from the selected model. Samples arrive per simulation step."),
    "scan_error": ("串口扫描失败：{error}", "Serial scan failed: {error}"),
    "check_run": ("检查实验配置", "Check experiment settings"),
    "starting_offline": ("正在启动实验…\n离线规则体验 · 不调用 AI 模型。", "Starting experiment…\nOffline rules · No AI model calls."),
    "starting_ai": ("正在启动实验…\n等待采样完成后请求模型。", "Starting experiment…\nThe model will be requested after sampling."),
    "paused_hint": ("已暂停。模型请求可以完成，但参数将在继续后应用。", "Paused. An in-flight model request may finish; gains wait until you resume."),
    "resumed_hint": ("已继续运行。", "Run resumed."),
    "stopping_hint": ("正在释放连接；等待进行中的网络或 MATLAB 调用返回。", "Releasing connections; waiting for any in-flight network or MATLAB call."),
    "sp_requested": ("已请求目标值 {value:g}，在下一次采样时应用。", "Setpoint {value:g} requested; applies at the next sample."),
    "error_hint": ("SP {sp:g} · 误差 {error:.2f}", "SP {sp:g} · Error {error:.2f}"),
    "decision": ("第 {round} 轮 · {action}", "Round {round} · {action}"),
    "guardrails": ("安全护栏", "Safety guardrails"), "rollback_text": ("已回退到最佳参数。", "Reverted to the best PID."),
    "run_error": ("运行遇到问题\n\n{error}\n\n检查连接设置后可以重新开始。", "The run encountered a problem\n\n{error}\n\nCheck your connections, then start a new run."),
    "finished_hint": ("{reason}。可以导出数据，或开始新的实验。", "{reason}. Export your data or start a new experiment."),
    "export_title": ("导出本次实验", "Export this experiment"), "export_error": ("导出失败", "Export failed"),
    "exported": ("已导出：{path}", "Exported: {path}"),
    "save_error": ("无法保存", "Unable to save"), "preference_error": ("偏好设置未保存，已保留原设置。\n{error}", "Preferences could not be saved. Your previous settings were kept.\n{error}"),
    "ok": ("确定", "OK"), "save": ("保存设置", "Save settings"), "cancel": ("取消", "Cancel"), "browse": ("浏览…", "Browse…"),
    "settings_title": ("连接设置 · LLM PID Tuner", "Connections · LLM PID Tuner"),
    "settings_hint": ("配置保存在本机 config.json；API Key 遮掩显示。", "Saved locally in config.json. API keys are masked in the interface."),
    "ai_model": ("AI 模型", "AI model"), "protocol": ("接口协议", "Protocol"), "url": ("API 地址", "API URL"),
    "model": ("模型名称", "Model name"), "timeout": ("请求超时（秒）", "Timeout (s)"),
    "openai": ("OpenAI 兼容", "OpenAI compatible"), "anthropic": ("Claude 原生", "Claude native"),
    "openai_claude": ("Claude 中转", "Claude proxy"), "auto": ("自动识别", "Auto detect"),
    "provider_hint": ("支持 OpenAI 兼容服务、DeepSeek、Ollama 等。离线仿真无需配置模型。", "Supports OpenAI compatible services, DeepSeek, Ollama and more. Offline runs need no model."),
    "orca_hint": ("使用已有 OrcaRouter 配置。登录与模型选择沿用项目的 OrcaRouter 设置入口。", "Using existing OrcaRouter settings. Manage sign-in and models through the project's OrcaRouter settings entry."),
    "default_port": ("默认串口", "Default port"), "baud": ("波特率", "Baud rate"), "hw_protocol": ("硬件协议", "Hardware profile"),
    "generic_csv": ("通用串口 CSV", "Generic serial CSV"), "mspm0": ("MSPM0 DataVision（只读）", "MSPM0 DataVision (read only)"),
    "hw_settings_hint": ("连接时读取设备当前 PID。开始 AI 调参后，引擎会向设备写入调整后的参数。", "Reads current device PID on connection. Starting AI tuning allows the engine to write adjusted gains."),
    "model_file": ("模型文件", "Model file"), "pid_block": ("PID 模块路径", "PID block path"),
    "output_signal": ("输出信号", "Output signal"), "control_signal": ("控制信号", "Control signal"),
    "sp_block": ("目标值模块", "Setpoint block"), "matlab_root": ("MATLAB 安装路径", "MATLAB location"),
    "matlab_hint": ("需要本机 MATLAB Engine；双控制器等高级配置沿用 config.json。", "Requires MATLAB Engine. Advanced options, including dual controllers, use config.json."),
    "choose_model": ("选择 Simulink 模型", "Choose a Simulink model"),
    "check_settings": ("检查设置", "Check settings"), "invalid_url": ("API 地址需要以 http:// 或 https:// 开头。", "API URL must start with http:// or https://."),
    "invalid_config": ("配置文件必须是 JSON 对象。", "The configuration file must contain a JSON object."),
    "ready": ("准备就绪", "Ready"), "paused": ("已暂停", "Paused"), "stopping": ("正在停止", "Stopping"), "ended": ("已结束", "Finished"),
    "connecting": ("正在连接", "Connecting"), "connected": ("已连接", "Connected"), "collecting": ("正在采样", "Sampling"),
    "llm_request": ("分析响应", "Analyzing response"), "observing": ("稳定性观察", "Observing stability"),
    "observing_pending": ("继续优化", "Refining"), "fallback": ("使用保守规则", "Using fallback rules"),
    "rollback": ("回退到最佳参数", "Restoring best PID"), "completed": ("调参完成", "Tuning complete"),
    "stopped": ("已停止", "Stopped"), "error": ("运行出错", "Run failed"),
    "setpoint": ("目标值已更新", "Setpoint updated"), "setpoint_warning": ("目标值未生效", "Setpoint not applied"), "warning": ("运行提示", "Run notice"),
    "max_rounds_reached": ("已完成设定轮数", "Maximum rounds reached"), "stopped_by_user": ("已停止", "Stopped"),
    "stable_rounds_reached": ("已达到稳定标准", "Stability target reached"), "low_error_converged": ("低误差收敛", "Converged with low error"),
    "llm_marked_done": ("AI 已结束调参", "AI completed tuning"), "rollback_to_best": ("已回退到最佳参数", "Best PID restored"),
    "STABLE": ("稳定", "Stable"), "SLOW_RESPONSE": ("响应偏慢", "Slow response"), "OVERSHOOTING": ("存在超调", "Overshooting"), "OSCILLATING": ("存在振荡", "Oscillating"),
    "DAMP_OSCILLATION": ("抑制振荡", "Damp oscillation"), "REDUCE_OVERSHOOT": ("减少超调", "Reduce overshoot"),
    "BOOST_RESPONSE": ("加快响应", "Boost response"), "REDUCE_STEADY_ERROR": ("降低稳态误差", "Reduce steady error"),
    "FINE_TUNE": ("小步细调", "Fine tune"), "ADJUST_PID": ("调整 PID", "Adjust PID"), "UNKNOWN": ("未知", "Unknown"),
    "invalid_mode": ("请选择有效的运行环境。", "Choose a valid environment."),
    "invalid_strategy": ("请选择有效的调参策略。", "Choose a valid tuning strategy."),
    "finite_values": ("参数必须是有限数值。", "Parameters must be finite numbers."),
    "unsafe_pid": ("初始 PID 超出当前环境的安全范围，请检查参数。", "Initial PID exceeds this environment's safety limits. Check the gains."),
    "invalid_counts": ("轮数应为 1–500，每轮采样点应为 50–5000。", "Use 1–500 rounds and 50–5000 samples per round."),
    "invalid_speed": ("仿真速度应为 1–50 倍。", "Simulation speed must be between 1× and 50×."),
    "invalid_port": ("请选择具体串口，或使用 DEMO 虚拟串口。", "Choose a serial port, or use the DEMO virtual port."),
    "offline_only": ("离线规则体验仅用于本地热系统仿真；设备和 Simulink 请使用 AI 调参。", "Offline rules support thermal simulation only. Use AI tuning for hardware and Simulink."),
    "readonly_profile": ("MSPM0 DataVision 是只读协议，桌面调参暂不支持；请使用原有遥测入口。", "MSPM0 DataVision is read only and cannot be tuned here. Use the existing telemetry entry."),
    "missing_model": ("请在连接设置中填写模型名称。", "Enter a model name in Connections."),
    "missing_url": ("请填写有效的模型接口地址（http:// 或 https://）。", "Enter a valid model API URL (http:// or https://)."),
    "missing_simulink": ("请先在连接设置中选择 Simulink 模型。", "Choose a Simulink model in Connections first."),
}


def t(key: str, **values) -> str:
    pair = TEXT[key]
    return pair[0 if get_language() == "zh" else 1].format(**values)


def token(key: str) -> str:
    return t(key) if key in TEXT else key


class Bindings:
    """Small explicit binding registry; changing copy never resets widget state."""
    def __init__(self):
        self.items = []

    def bind(self, setter, key, **values):
        self.items.append((setter, key, values))
        setter(t(key, **values))

    def refresh(self):
        for setter, key, values in self.items:
            setter(t(key, **values))


# Exact built-in runtime messages. Arbitrary provider/model text stays verbatim.
RUNTIME = [
    ("模型回复不可用，保持实测参数，不写入。", "Unusable model reply; hold measured values without writing."),
    ("模型不可用或连续建议无效，停止写入。", "Model unavailable or repeatedly ineffective. No further writes."),
    ("本地复演有改善，下一轮采样验证。", "Local replay improved; verify in the next window."),
    ("没有验证出改善，保持当前参数。", "No validated improvement; holding parameters."),
    ("模型建议未采用。本地复演有改善，下一轮采样验证。", "Model proposal not selected. Local replay improved; verify in the next window."),
    ("模型建议未采用。没有验证出改善，保持当前参数。", "Model proposal not selected. No validated improvement; holding parameters."),
    ("目标已改变，等待完整采样窗口。", "Target changed; collect a full window."),
    ("未确认 PID 回读。请检查固件是否处理 SET，并上报实际参数。", "PID read-back not confirmed. Check firmware SET handling and reported gains."),
    ("PID 回读不完整。请在每行 CSV 上报 p,i,d（双环还需 p2,i2,d2）。", "Missing PID read-back. Report p,i,d on every CSV frame (p2,i2,d2 for dual PID)."),
    ("采样时 PID 发生变化，请检查其他调参工具和固件。", "Reported PID changed during sampling. Check other writers and firmware."),
    ("正在准备调参环境…", "Preparing the tuning environment…"),
    ("已停止调参。", "Tuning stopped by user."),
    ("低误差收敛。", "Converged with low error."),
    ("已完成设定轮数。", "Reached maximum tuning rounds."),
    ("AI 已结束调参。", "LLM marked the tuning run as done."),
    ("未提供分析摘要。", "No analysis summary was provided."),
    ("  AI 正在分析…", "  LLM is thinking..."),
    ("Simulink 模式需要填写 MATLAB_OUTPUT_SIGNAL。", "MATLAB_OUTPUT_SIGNAL is required for Simulink mode."),
    ("MSPM0 DataVision 协议只读：尚未确认命令协议，已禁用 PID 写回。", "MSPM0 DataVision profile is read-only: PID write-back is disabled until a command protocol is confirmed."),
    ("MSPM0 DataVision 协议只读：尚未确认命令协议，已禁用目标值写回。", "MSPM0 DataVision profile is read-only: setpoint write-back is disabled until a command protocol is confirmed."),
    ("检测到震荡，保守降低 P/I 并增加 D。", "Oscillation detected; conservatively reduce P/I and increase D."),
    ("检测到超调，优先降低 P/I 并增加阻尼。", "Overshoot detected; reduce P/I and increase damping."),
    ("响应偏慢，适度增加 P，并在稳态误差偏大时增加 I。", "Slow response; moderately increase P and raise I if steady-state error is high."),
    ("系统基本稳定但仍有稳态误差，微增 I。", "Response is mostly stable with residual error; slightly increase I."),
    ("进入细调阶段，做小步修正。", "Fine-tuning with small adjustments."),
    ("连接清理失败，请检查设备状态。", "Connection cleanup failed. Check the device state."),
]
RUNTIME.extend(TEXT[key] for key in (
    "invalid_mode", "invalid_strategy", "finite_values", "unsafe_pid", "invalid_counts",
    "invalid_speed", "invalid_port", "offline_only", "readonly_profile", "missing_model",
    "missing_url", "missing_simulink", "invalid_config", "invalid_url",
))

# Templates match in either language, allowing already displayed history to retranslate.
RUNTIME_TEMPLATES = [
    ("第 {n} 轮", "round {n}"),
    ("Simulink 数值配置无效：{error}", "Invalid Simulink numeric configuration: {error}"),
    ("第 {n} 轮正在采样。", "Collecting data for round {n}."),
    ("正在分析第 {n} 轮响应。", "Requesting PID for round {n}."),
    ("已达到连续 {n} 轮稳定。", "Reached {n} stable rounds."),
    ("第 {n} 轮 AI 不可用；使用保守规则。", "LLM unavailable at round {n}; using fallback."),
    ("目标值已更改为 {value}。", "Setpoint changed to {value}."),
    ("第 {n} 轮记录了更好的 PID：{pid}", "Round {n} captured a new best PID: {pid}"),
    ("第 {n} 轮已达标（连续稳定 {stable}/{required} 轮）；保持 PID，继续观察。", "Round {n} met good-enough criteria ({stable}/{required} stable rounds); holding PID and observing the next round."),
    ("系统稳定但尚未达到目标，继续调参：{detail}。", "Stable but still tuning because good-enough criteria were not met: {detail}."),
    ("本轮响应较 {target} 退化，已自动回退至 {pid}。", "Automatic rollback triggered because this round regressed against {target}. Reverted to {pid}."),
    ("{gain} 已达上限 {value}，将不会继续升高", "{gain} reached its upper limit {value}; no further increase"),
    ("{gain} 增幅过大，已从 {before} 限制到 {after}", "{gain} increase limited from {before} to {after}"),
    ("{gain} 超出上限，已裁剪到 {value}", "{gain} clipped to its upper limit {value}"),
    ("{gain} 已从 {before} 调整到 {after}", "{gain} adjusted from {before} to {after}"),
    ("无法连接 {port}：{error}", "Cannot connect to {port}: {error}"),
    ("释放连接失败：{error}", "Connection cleanup failed: {error}"),
    ("硬件 PID 写入失败：{error}", "Failed to apply hardware PID: {error}"),
    ("主 PID 已应用，但控制器 2 更新失败：{error}", "Primary PID was applied, but controller 2 update failed: {error}"),
    ("硬件目标值写入失败：{error}", "Failed to apply hardware setpoint: {error}"),
    ("Simulink 目标值更新失败：{error}", "Failed to update Simulink setpoint: {error}"),
    ("{seconds} 秒内未收到串口数据。请检查串口、波特率和固件输出。", "No serial data was received within {seconds}s. Check serial port selection, baud rate, and firmware output."),
    ("{seconds} 秒内未解析到有效的硬件采样。期望格式：{detail}", "No valid hardware samples were parsed within {seconds}s. Expected {detail}"),
    ("硬件采样在 {seconds} 秒后超时：收到 {count}/{total} 个有效采样，少于最低要求 {minimum} 个。", "Hardware sampling timed out after {seconds}s: collected {count}/{total} valid samples, below minimum {minimum}."),
    ("硬件采样在 {seconds} 秒后超时：收到 {count}/{total} 个有效采样，已达到最低要求 {minimum} 个，继续运行。", "Hardware sampling timed out after {seconds}s: collected {count}/{total} valid samples; reached minimum {minimum}, proceeding."),
    ("[警告] 模型返回内容无法解析为 JSON；忽略本轮。", "[WARN] LLM response could not be parsed as JSON; ignoring this round."),
    ("[错误] 模型请求重试后仍失败：{error}", "[ERROR] LLM request failed after retries: {error}"),
    ("\n[警告] AI 请求失败：{error}。将在 {seconds} 秒后重试…", "\n[WARN] LLM call failed: {error}. Retrying in {seconds}s..."),
    ("\n[错误] AI 请求在尝试 {count} 次后仍失败：{error}", "\n[ERROR] LLM call failed after {count} attempts: {error}"),
    ("\n[警告] SDK 请求失败，改用 HTTP：{error}", "\n[WARN] SDK request failed, falling back to HTTP: {error}"),
    ("\n[AI 原始响应预览]\n{content}...\n", "\n[LLM raw response preview]\n{content}...\n"),
]


def _pattern(template):
    return re.compile("^" + re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.+?)", re.escape(template)) + "$", re.DOTALL)


_MATCHERS = [(tuple(_pattern(v) for v in pair), pair) for pair in RUNTIME_TEMPLATES]


def runtime(message: str) -> str:
    """Translate only known application copy, never guess at external diagnostics."""
    index = 0 if get_language() == "zh" else 1
    for pair in RUNTIME:
        if message in pair:
            return pair[index]
    for translated in (("离线规则 · ", "Offline rules · "),
                       ("LLM 不可用，已启用保守兜底：", "AI unavailable; conservative fallback: ")):
        for source in translated:
            if message.startswith(source):
                return translated[index] + runtime(message[len(source):])
    for patterns, pair in _MATCHERS:
        for pattern in patterns:
            match = pattern.fullmatch(message)
            if match:
                values = match.groupdict()
                if "target" in values:
                    values["target"] = runtime(values["target"])
                return pair[index].format(**values)
    return message
