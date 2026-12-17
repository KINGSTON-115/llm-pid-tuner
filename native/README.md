# 可选的 Rust 热仿真内核（开发者）

`desktop/preview.py` 在独立的固定目标热仿真中使用 `ThermalReplay`。经典 PID 快捷路径和公式控制器均可加速。响应预览返回完整曲线；候选筛选和冷启动复验只返回 MAE、尾段 MAE、超调、调节时间和 PWM 变化量。实时采样、设备写入、Simulink 和模型请求不经过此内核。

## 从源码构建

需要 Rust stable、Cargo 以及 CPython 3.10+，Windows x64 使用 MSVC 工具链。无需修改默认 Python 依赖。以下命令在仓库根目录执行，使用已安装项目依赖的解释器：

```powershell
$py = 'C:/Users/Administrator/conda-envs/matlab310/python.exe'
& $py -m pip install ./native
& $py -c "from desktop.native_controller import _KERNEL; assert _KERNEL.API_VERSION == 2"
& $py -m pytest -q tests/test_native_controller.py tests/test_thermal_harness.py
```

仅构建 wheel 时，在已安装 maturin 的环境执行 `maturin build --release --locked -m native/Cargo.toml`。PyInstaller 会收集打包解释器能导入的 `_llm_pid_kernel`；构建加速版前先执行上面的导入检查，打包后确认 `_internal` 里有对应的扩展模块。最终用户不需要 Rust 或 Cargo。

## 批量筛选与一致性

- Python 保留公式解析与检查、参数投影、去重、排序和最终决策。每批只编译一次公式，按声明顺序传递参数。第 0～4 个寄存器是信号，之后依次是参数和其余寄存器。每个候选都有独立的温度、控制器状态和限幅反馈。
- 使用原 `random.Random(seed).gauss` 序列；只缓存整数种子的不可变噪声，最多 16 条。所有候选共享相同扰动，复验仍使用独立的保留种子。修改 `sim/model.py` 或 `pid_lab.metrics` 时，同步检查 `native/src/thermal.rs` 和逐点差分测试。
- 一批最多 24 组，每组最多 300 步。计算时释放 GIL；4 组起使用最多 4 个线程，单核或线程池不可用时串行执行。结果保持输入顺序。单次复验的运算错误会抛出；批量筛选时只淘汰出错的候选。
- 桌面暂停和停止在每次原生调用前后检查，暂停期间不发布结果，停止则丢弃当前批次。需要逐点检查的自定义控制对象保留原逐步循环。

## 边界与回退

- 支持六个内置模板的公式，以及使用四则运算、幂、`abs`、`min`、`max`、`clip`、`integral`、`derivative`、`lowpass`、`delay` 的自定义公式。含其他函数或复杂 `delay` 初值的公式整次使用 Python。
- 没有扩展、扩展无法加载或接口版本不匹配（含旧版 0.1.0）时使用 Python。可在启动进程前设置 `LLM_PID_DISABLE_NATIVE=1` 强制使用 Python。更改指令编码、信号布局或状态语义时，同步更新 Rust 与 Python 的接口版本及差分测试。
