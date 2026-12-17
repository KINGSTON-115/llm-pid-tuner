# 可选的 Rust 控制公式内核（开发者）

`desktop/preview.py` 在公式模式下为每次独立的热仿真创建一个 `FixedController`，用于响应预览、候选筛选和冷启动复验。内核只计算单步控制输出，不访问配置、串口、Simulink 或大模型。实时采样、未编辑的经典 PID 快速路径和外部设备不使用它。

## 从源码构建

需要 Rust stable、Cargo 以及 CPython 3.10+，Windows x64 使用 MSVC 工具链。无需修改默认 Python 依赖。以下命令在仓库根目录执行，使用已安装项目依赖的解释器：

```powershell
$py = 'C:/Users/Administrator/conda-envs/matlab310/python.exe'
& $py -m pip install ./native
& $py -c "from desktop.native_controller import _KERNEL; assert _KERNEL is not None"
& $py -m pytest -q tests/test_native_controller.py
```

仅构建 wheel 时，在已安装 maturin 的环境执行 `maturin build --release --locked -m native/Cargo.toml`。PyInstaller 会收集打包解释器能导入的 `_llm_pid_kernel`；构建加速版前先执行上面的导入检查，打包后确认 `_internal` 里有对应的扩展模块。最终用户不需要 Rust 或 Cargo。

## 边界与回退

- Python 负责公式的语法、依赖关系、参数、输入信号及输出范围验证。Rust 只接收有限数和受限的寄存器指令。两组寄存器分别保存本次和上次采样；只有成功的步骤才提交状态。延迟反馈读取限幅后的历史输出。
- 支持六个内置模板的公式，以及使用四则运算、幂、`abs`、`min`、`max`、`clip`、`integral`、`derivative`、`lowpass`、`delay` 的自定义公式。含其他函数或复杂 `delay` 初值的公式整次使用 Python。运行中的非法计算会报错，不会改用其他参数继续。
- 没有扩展、扩展无法加载或接口版本不匹配时使用 Python。可在启动进程前设置 `LLM_PID_DISABLE_NATIVE=1` 强制使用 Python。更改指令编码、信号布局或状态语义时，同步更新 Rust 与 Python 的接口版本及差分测试。
