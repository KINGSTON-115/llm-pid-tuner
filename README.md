<h1 align="center"><img src="docs/assets/pid.svg" width="32" height="32" alt=""> LLM-PID-Tuner</h1>

<p align="center">
  <strong>用大模型自动调 PID，逐轮验证效果。</strong><br>
  先做温控仿真，再接控制板或 Simulink。
</p>

<p align="center">
  <a href="https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/v2.5.0/llm-pid-tuner-v2.5.0-windows-x64.zip"><img src="docs/assets/windows.svg" alt="下载 Windows x64 桌面版 v2.5.0（ZIP）" height="38"></a>&nbsp;
  <a href="https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/skill-pid-tuning-v1.0.0/pid-tuning-skill-v1.0.0.zip"><img src="docs/assets/skill.svg" alt="下载独立 Agent Skill v1.0.0（ZIP）" height="38"></a>
</p>

<p align="center">
  <a href="docs/en-US/README.md">English</a> ·
  <a href="#桌面版快速开始">快速开始</a> ·
  <a href="#接入大模型">接模型</a> ·
  <a href="#用在自己的项目里">接硬件</a> ·
  <a href="#从源码运行">源码</a> ·
  <a href="https://b23.tv/WVUuIFb">视频</a>
</p>

<picture>
  <source media="(max-width: 540px)" srcset="docs/assets/response-zh-small.png">
  <img src="docs/assets/response-zh.png" width="100%" alt="同一个温控仿真从 20 °C 加热，目标 200 °C。60 秒时，初始参数达到 138.8 °C，离线调参后达到 199.9 °C。">
</picture>

<details>
<summary>查看两组 PID 参数和原始数据</summary>

用桌面版 v2.5.0 的默认参数跑完 12 轮离线调参，再分别固定两组参数，从 20 °C 重新加热 60 秒。两次仿真的目标都是 200 °C，采样间隔 0.2 秒，噪声种子均为 0。

| 参数组 | Kp | Ki | Kd | 第 60 秒温度 |
| :--- | ---: | ---: | ---: | ---: |
| 初始 | 1 | 0.1 | 0.05 | 138.8 °C |
| 调参后 | 3.8147 | 0.3434 | 0.05 | 199.9 °C |

图中使用未舍入的参数。这是一次仿真示例，不是实机推荐值，也没有调用大模型。[查看 301 个采样点](docs/assets/thermal-step.csv) · [查看仿真模型](https://github.com/KINGSTON-115/llm-pid-tuner/blob/v2.5.0/sim/model.py)

</details>

## 桌面版快速开始

<a id="star-history" href="https://www.star-history.com/?repos=KINGSTON-115%2Fllm-pid-tuner&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=KINGSTON-115/llm-pid-tuner&type=date&theme=dark&legend=top-left&sealed_token=-jtUW5cYPUGqtvzDDldf5jRjkZ9FU85x0zaizpza3zjIAlZIoIUNaY6zI2Y-P_qec8vzQV1SHDj4IrEjoEy5AXn45k_NshJEaS54lWWwWs0cH82DHkARXQ" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=KINGSTON-115/llm-pid-tuner&type=date&legend=top-left&sealed_token=-jtUW5cYPUGqtvzDDldf5jRjkZ9FU85x0zaizpza3zjIAlZIoIUNaY6zI2Y-P_qec8vzQV1SHDj4IrEjoEy5AXn45k_NshJEaS54lWWwWs0cH82DHkARXQ" />
   <img align="right" width="35%" alt="Star History Chart" src="https://api.star-history.com/chart?repos=KINGSTON-115/llm-pid-tuner&type=date&legend=top-left&sealed_token=-jtUW5cYPUGqtvzDDldf5jRjkZ9FU85x0zaizpza3zjIAlZIoIUNaY6zI2Y-P_qec8vzQV1SHDj4IrEjoEy5AXn45k_NshJEaS54lWWwWs0cH82DHkARXQ" />
 </picture>
</a>

**无需安装 Python、连接硬件或填写 API Key。**

1. 下载 [Windows x64 版](https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/v2.5.0/llm-pid-tuner-v2.5.0-windows-x64.zip)，**完整解压**到可写目录，保留 `_internal`。
2. 双击 `llm-pid-tuner-desktop.exe`，保留默认的「本地热系统仿真」和「离线规则体验」。
3. 点 **开始调参**，看绿色曲线怎样接近目标虚线。打开 **轮次记录**，比较每轮的误差和超调。

[桌面指南](docs/zh-CN/DESKTOP_GUIDE.md) · [v2.5.0 发布说明](https://github.com/KINGSTON-115/llm-pid-tuner/releases/tag/v2.5.0) · [Star History](https://www.star-history.com/?repos=KINGSTON-115%2Fllm-pid-tuner&type=date&legend=top-left)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/workbench-zh-dark.png">
  <img src="docs/assets/workbench-zh-light.png" alt="桌面版 v2.5.0：左侧查看轮次，中央显示温度和控制输出，右侧开始调参，下方显示回退原因。" width="100%">
</picture>

**最后一轮不一定最好。** 上图中，第 12 轮的平均误差比第 10 轮大，程序回退到了第 10 轮的参数。

写实验报告时，记得在下一次运行前点 **导出结果**。用 CSV 画曲线，用 JSON 查看每轮指标和最终参数。

## 接入大模型

打开 **连接设置**，填写接口协议、API 地址、模型名称和密钥。保存后把「调参策略」切换为 **AI 自动调参**，在同一个温控仿真里再跑一次。

模型根据采样数据给出新的 Kp、Ki、Kd，程序限制每次调整幅度，再用下一轮数据验证。对照 **调参分析** 和 **轮次记录** 看看：升温快了，超调有没有变大？

支持 OpenAI 兼容接口、Claude 原生接口、OrcaRouter，以及 Ollama、LM Studio 等本地服务。[查看各接口填写示例](docs/zh-CN/CONFIGURATION.md#模型接口) · [设置参数边界](docs/zh-CN/CONFIGURATION.md#调参偏好与护栏)

> 在线模型可能收费。密钥保存在本机 `config.json`，分享配置或求助时请先移除密钥。

## 用在自己的项目里

| 手头有什么 | 怎么开始 |
| :--- | :--- |
| Arduino、ESP32 等控制板 | 先核对[串口数据格式](docs/zh-CN/CONFIGURATION.md#串口硬件)和[示例固件](https://github.com/KINGSTON-115/llm-pid-tuner/blob/v2.5.0/firmware.cpp)，确认固件能上报数据、接收参数，再选「串口硬件」。 |
| 已有 Simulink 模型 | 按 [MATLAB / Simulink 指南](docs/zh-CN/MATLAB_GUIDE.md)安装匹配的 MATLAB Engine，指定模型、PID 块和输出信号。 |
| 只有一份实验 CSV | 把数据交给已有的 AI 助手，用下面的 [Agent Skill](#agent-skill-dlc) 分析，不必安装桌面版。 |

> [!WARNING]
> 实机调参会写入参数，请全程值守，保留独立限温、传感器故障保护和物理断电手段。**软件的「停止」只结束上位机调参，不是设备急停。**

### Agent Skill DLC

[下载独立 Skill v1.0.0](https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/skill-pid-tuning-v1.0.0/pid-tuning-skill-v1.0.0.zip)，把解压后的 `pid-tuning/` 放进助手的 skills 目录并重新加载。也可以让助手直接读取其中的 `SKILL.md`。在支持 `$skill-name` 的助手里，附上 CSV 后试试：

```text
用 $pid-tuning 比较这几轮温控数据。哪一轮超调最小？如果还想缩短升温时间，
下一轮只改一个参数，你建议改哪个？什么情况下应该退回原值？
```

[安装与示例](docs/zh-CN/SKILL_DLC.md) · [Skill 源码](https://github.com/KINGSTON-115/llm-pid-tuner/tree/skill-pid-tuning-v1.0.0/skills/pid-tuning) · 随包脚本只做离线计算，使用 Python 3.10+ 标准库。

## 从源码运行

使用 **Python 3.10+**。默认开发分支是 `dev`；复现上面的发布版请将 `dev` 换成 `v2.5.0`。`main` 同步用户文档，代码可能较旧。

```bash
git clone -b dev https://github.com/KINGSTON-115/llm-pid-tuner.git
cd llm-pid-tuner
python -m pip install -r requirements.txt
python launcher.py
```

<details>
<summary>终端命令、配置文件与故障排查</summary>

```bash
python launcher.py --tui      # 选择终端模式
python launcher.py sim        # 仿真调参
python launcher.py tune COM5  # 串口调参，请替换为实际端口
python simulator.py --plain   # 纯文本仿真
python doctor.py              # 检查配置和连接
```

Windows 发布包中，把 `python launcher.py` 换成 `.\llm-pid-tuner.exe`。升级时可将自己的 `config.json` 复制到新目录。

[配置模板](https://github.com/KINGSTON-115/llm-pid-tuner/blob/v2.5.0/config.example.json) · [故障排查](docs/zh-CN/CONFIGURATION.md#常见问题) · [项目原理与串口协议](docs/zh-CN/PROJECT_DOC.md)

</details>

开发分支还可以试用[增量式 PID、前馈、一阶 LADRC 和自定义控制公式](https://github.com/KINGSTON-115/llm-pid-tuner/blob/dev/docs/custom-controller-dev.md)，这些功能不在 v2.5.0 安装包里。

## 交流与教程

调不稳？带上**控制对象、采样周期、目标值和一张响应曲线**，说说你想改善什么。这样大家更容易帮你判断下一步该改哪里。

QQ 1 群 **1082281492** · [B 站教程](https://b23.tv/WVUuIFb) · [YouTube](https://youtu.be/Giruc9kN53Y) · [提交问题](https://github.com/KINGSTON-115/llm-pid-tuner/issues) · [所有版本](https://github.com/KINGSTON-115/llm-pid-tuner/releases) · [MIT](LICENSE)
