<h1 align="center"><img src="../assets/pid.svg" width="32" height="32" alt=""> LLM-PID-Tuner</h1>

<p align="center">
  <strong>Tune PID gains with an LLM and check the response after each change.</strong><br>
  Start with a simulated heater, then connect your board or Simulink model.
</p>

<p align="center">
  <a href="https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/v2.7.0/llm-pid-tuner-v2.7.0-windows-x64.zip"><img src="../assets/windows.svg" alt="Download the Windows x64 desktop app v2.7.0 (ZIP)" height="38"></a>&nbsp;
  <a href="https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/skill-pid-tuning-v1.0.0/pid-tuning-skill-v1.0.0.zip"><img src="../assets/skill.svg" alt="Download the standalone Agent Skill v1.0.0 (ZIP)" height="38"></a>
</p>

<p align="center">
  <a href="../../README.md">中文</a> ·
  <a href="#desktop-quick-start">Quick start</a> ·
  <a href="#connect-an-llm">AI</a> ·
  <a href="#bring-your-own-project">Hardware</a> ·
  <a href="#run-from-source">Source</a> ·
  <a href="https://youtu.be/Giruc9kN53Y">Video</a>
</p>

<picture>
  <source media="(max-width: 540px)" srcset="../assets/response-en-small.png">
  <img src="../assets/response-en.png" width="100%" alt="Simulated heating from 20 °C toward 200 °C. At 60 seconds, the initial gains reach 138.8 °C and the offline-tuned gains reach 199.9 °C.">
</picture>

<details>
<summary>See both sets of gains and the raw data</summary>

We ran 12 rounds with the default **offline rules** in desktop v2.7.0, then tested each fixed set of gains in a fresh 60-second run. Both runs started at 20 °C with a 200 °C target, a 0.2 s sample interval and noise seed 0.

| Gains | Kp | Ki | Kd | Temperature at 60 s |
| :--- | ---: | ---: | ---: | ---: |
| Initial | 1 | 0.1 | 0.05 | 138.8 °C |
| Tuned | 3.8147 | 0.3434 | 0.05 | 199.9 °C |

The simulation used unrounded gains. No LLM was involved. These are example values, not settings for real hardware. [View all 301 samples](../assets/thermal-step.csv) · [Simulation model](https://github.com/KINGSTON-115/llm-pid-tuner/blob/v2.7.0/sim/model.py)

</details>

## Desktop quick start

<a id="star-history" href="https://www.star-history.com/?repos=KINGSTON-115%2Fllm-pid-tuner&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=KINGSTON-115/llm-pid-tuner&type=date&theme=dark&legend=top-left&sealed_token=-jtUW5cYPUGqtvzDDldf5jRjkZ9FU85x0zaizpza3zjIAlZIoIUNaY6zI2Y-P_qec8vzQV1SHDj4IrEjoEy5AXn45k_NshJEaS54lWWwWs0cH82DHkARXQ" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=KINGSTON-115/llm-pid-tuner&type=date&legend=top-left&sealed_token=-jtUW5cYPUGqtvzDDldf5jRjkZ9FU85x0zaizpza3zjIAlZIoIUNaY6zI2Y-P_qec8vzQV1SHDj4IrEjoEy5AXn45k_NshJEaS54lWWwWs0cH82DHkARXQ" />
   <img align="right" width="35%" alt="Star History Chart" src="https://api.star-history.com/chart?repos=KINGSTON-115/llm-pid-tuner&type=date&legend=top-left&sealed_token=-jtUW5cYPUGqtvzDDldf5jRjkZ9FU85x0zaizpza3zjIAlZIoIUNaY6zI2Y-P_qec8vzQV1SHDj4IrEjoEy5AXn45k_NshJEaS54lWWwWs0cH82DHkARXQ" />
 </picture>
</a>

**No Python, hardware or API key needed.**

1. Download the [Windows x64 ZIP](https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/v2.7.0/llm-pid-tuner-v2.7.0-windows-x64.zip). **Extract the whole archive** to a writable folder. Keep `_internal` next to the executables.
2. Open `llm-pid-tuner-desktop.exe`. Leave **Thermal simulation** and **Offline rules** selected.
3. Drag **Kp** to see the 60-second preview change. Select **Reset gains**, then **Start tuning**. Compare error and overshoot in **Round history**.

[Desktop guide](DESKTOP_GUIDE.md) · [v2.7.0 release notes](https://github.com/KINGSTON-115/llm-pid-tuner/releases/tag/v2.7.0) · [Star History](https://www.star-history.com/?repos=KINGSTON-115%2Fllm-pid-tuner&type=date&legend=top-left)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/workbench-en-dark.png">
  <img src="../assets/workbench-en-light.png" alt="Desktop v2.7.0: Classic PID after 12 rounds, with all three cooling checks passed." width="100%">
</picture>

**What if the fan suddenly speeds up?** For a second run like the one above, enable **Advanced options → Screen for cooling changes** before starting. Check **Analysis** for results with normal, 30% stronger and 20% weaker cooling. This option is off by default and only applies to thermal simulation.

Click **Export** before starting the next run. Use the CSV to plot the samples and the JSON to review each round and the final gains.

## Connect an LLM

Open **Connections** and enter the protocol, API URL, model name and key. Save, switch the strategy to **AI tuning**, and run the same thermal simulation again.

The model suggests parameter changes based on measured responses. The tuner limits each change. In thermal simulation, it tries proposals locally before verifying them in the next round. Read **Analysis** for the reasoning, then check **Round history**: did the faster response come at the cost of more overshoot?

Use an OpenAI-compatible endpoint, the native Claude API, OrcaRouter, or a local service such as Ollama or LM Studio. [Provider examples](CONFIGURATION.md#model-apis) · [Set gain limits](CONFIGURATION.md#tuning-preferences-and-bounds)

> Online models may incur charges. Keys are stored in the local `config.json`. Remove them before sharing your configuration.

## Bring your own project

| What you have | Where to start |
| :--- | :--- |
| A different controller | In thermal simulation, switch **Classic PID** to Incremental PID, Feedforward PID or first-order LADRC. You can also [import a custom formula](DESKTOP_GUIDE.md#try-another-controller). |
| An Arduino, ESP32 or another board | Check the [serial format](CONFIGURATION.md#serial-hardware) and [example firmware](https://github.com/KINGSTON-115/llm-pid-tuner/blob/v2.7.0/firmware.cpp) before selecting **Serial hardware → Check telemetry**. The firmware must report measurements and accept gain changes. |
| A Simulink model | Follow the [MATLAB / Simulink guide](MATLAB_GUIDE.md) to install a compatible MATLAB Engine, select your model and specify the PID block and output signal. |
| A CSV from an earlier experiment | Open **Compare runs** offline or use the [Agent Skill](#agent-skill-dlc) with your existing AI assistant. |

> [!WARNING]
> Hardware tuning writes gains to the device. Supervise it and keep independent temperature limits, sensor fault protection and a physical power cutoff. **Stop ends host-side tuning. It is not an emergency stop.**

### Agent Skill DLC

[Download the standalone Skill v1.0.0](https://github.com/KINGSTON-115/llm-pid-tuner/releases/download/skill-pid-tuning-v1.0.0/pid-tuning-skill-v1.0.0.zip). Put the extracted `pid-tuning/` folder in your agent's skills directory and reload it, or ask the agent to read `SKILL.md` directly. If your agent supports `$skill-name`, attach a CSV and try:

```text
Use $pid-tuning to compare these heating runs. Which had the least overshoot?
To heat up faster, which single gain would you change next, and when would you roll back?
```

[Setup and examples](SKILL_DLC.md) · [Skill source](https://github.com/KINGSTON-115/llm-pid-tuner/tree/skill-pid-tuning-v1.0.0/skills/pid-tuning) · Included scripts run offline using only the Python 3.10+ standard library.

## Run from source

Use **Python 3.10+**. The default development branch is `dev`. Substitute `v2.7.0` for `dev` to reproduce the desktop release. The code on `main` can lag behind its documentation.

```bash
git clone -b dev https://github.com/KINGSTON-115/llm-pid-tuner.git
cd llm-pid-tuner
python -m pip install -r requirements.txt
python launcher.py
```

<details>
<summary>Terminal commands, configuration and troubleshooting</summary>

```bash
python launcher.py --tui      # Select a terminal mode
python launcher.py sim        # Simulation TUI
python launcher.py tune COM5  # Serial tuning; replace COM5 with your port
python simulator.py --plain   # Plain text simulation
python doctor.py              # Check configuration and connectivity
```

In the Windows bundle, replace `python launcher.py` with `.\llm-pid-tuner.exe`. To upgrade, copy your `config.json` into the new folder.

[Example configuration](https://github.com/KINGSTON-115/llm-pid-tuner/blob/v2.7.0/config.example.json) · [Troubleshooting](CONFIGURATION.md#troubleshooting) · [Architecture and serial protocol](PROJECT_DOC.md)

</details>

## Community and tutorials

Looking for help? Share **what you're controlling, the sample interval, the setpoint and a response plot**. Tell us which part of the response you want to improve.

QQ group **1082281492** · [YouTube](https://youtu.be/Giruc9kN53Y) · [Bilibili](https://b23.tv/WVUuIFb) · [Report an issue](https://github.com/KINGSTON-115/llm-pid-tuner/issues) · [All releases](https://github.com/KINGSTON-115/llm-pid-tuner/releases) · [MIT](../../LICENSE)
