# RSPdx Open-Source SDR Toolkit (`libmirisdr-6` + Python)

纯开源、零 SDRplay 官方 API 依赖的 **广州杰至 RSPdx 兼容版 SDR（MSi001 + MSi2500）** Python/C 驱动封装与实战应用套件，内置 **Antigravity (`agy`) 专属 Skill**，克隆到任意电脑即可开箱即用并让 AI 自动掌握本设备全部接入知识。

## 核心文档与 AI Skill

- **工程师完整交接手册（含硬件规格、代码模板、排障表）**：[`SDR_ENGINEER_HANDOFF.md`](./SDR_ENGINEER_HANDOFF.md)
- **历史探索与实测笔记**：[`SDR_Exploration_Notes.md`](./SDR_Exploration_Notes.md)
- **Antigravity (`agy`) 自动发现技能**：[`.agents/skills/rspdx-sdr/SKILL.md`](./.agents/skills/rspdx-sdr/SKILL.md)

### 如何在其他电脑（工作电脑 / 出差笔记本）让 `agy` 全局检索此知识？

1. 克隆本仓库：
   ```bash
   git clone git@github.com:peter7link/SDR.git
   ```
2. 在本仓库目录内打开 `agy` 时，会自动识别 `.agents/skills/rspdx-sdr`。
3. 如果希望在**任意其他项目目录**也能被 `agy` 全局检索，在 `~/.gemini/config/skills.json` 中加入：
   ```json
   {
     "entries": [
       { "path": "/你的路径/SDR/.agents/skills" }
     ]
   }
   ```

## 快速开始（Windows x64）

1. 确认设备 `VID_1DF7&PID_3030` 已挂载 **WinUSB** 驱动（勿启动 SDRplay API Service）。
2. 安装 Python 依赖（64-bit Python 3.12+）：
   ```powershell
   pip install numpy scipy cffi pillow
   ```
3. 运行内置工具：
   ```powershell
   # VHF 航空频段 800+ 信道宽带并行守候 + 自动静噪 + 声卡实时播音
   python airband_monitor.py

   # 短波/中波交互式实时收音机 (AM/USB/LSB)
   python sw_radio.py --freq 6190 --antenna C --gain 55

   # 短波气象传真 (HF WEFAX) 实时接收与纯 Python 解码
   python wefax_decode.py --freq 7795.0 --duration 660 --gain 55 --out jmh_full.png

   # 本地 FM 广播扫描出图 + WBFM 解调
   python scan_and_demod_fm.py
   ```

> **提示**：仓库 `bin/` 中已预编译 `mirisdr.dll` 与 `libusb-1.0.dll`（Windows x64），克隆后无需安装 VS2022 即可直接运行。如需自行重新编译，拉取 [`BertoldVdb/libmirisdr-6`](https://github.com/BertoldVdb/libmirisdr-6) 与 `libusb` 后执行 `build_mirisdr.bat`。
