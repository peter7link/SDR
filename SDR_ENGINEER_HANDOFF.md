---
title: 广州杰至 RSPdx SDR 工程师接入与交接手册 (Engineer Handoff Manual)
hardware: 广州杰至工作室 RSPdx 兼容版 (Mirics MSi001 + MSi2500 + MCP23S18)
usb_id: "VID_1DF7&PID_3030 (Serial: 1911A00042)"
driver_stack: "WinUSB + libusb-1.0 + BertoldVdb/libmirisdr-6 (msi2500-pps 开源固件)"
workspace: "E:\\SDR"
runtime: "Windows x64 | Python 3.12.10 | numpy 2.5.1 | scipy 1.16.1 | cffi 2.0.0 | Pillow 10.4.0"
status: "Production Verified (Zero SDRplay API Dependency)"
updated: "2026-11-30"
---

# 广州杰至 RSPdx SDR 工程师接入与交接手册

> **适用对象**：接手本项目的嵌入式/射频/DSP 工程师，以及需要基于本设备编写采集、解调、频谱分析或 EMC 测试脚本的 **AI Coding Agent**。  
> **文档定位**：唯一事实来源（Single Source of Truth）。包含硬件架构、驱动铁律、底层 C API 与 Python 封装规范、可直接复用的生产级代码模板及排障手册。

---

## 0. 核心铁律（AI 与工程师必读 TL;DR）

在编写或运行任何代码前，必须遵守以下 6 条硬性约束：

1. **严禁使用官方 `sdrplay_api.dll` / `sdrplay_wrapper.py`**  
   本机硬件在调用官方 API v3.14 的 `SelectDevice()` 时会直接触发反克隆校验失败：`sdrplay_api_FailedVerification5`（错误码 `22`）。**所有新代码必须基于纯开源方案 `mirisdr_wrapper.py`（底层为 `E:\SDR\bin\mirisdr.dll` + `libusb-1.0.dll`）**。
2. **Windows 必须挂载 `WinUSB` 驱动且不可被其他进程占用**  
   `VID_1DF7&PID_3030` 必须绑定 `WinUSB`。如果系统中 `SDRplay API Service` 或其他终端窗口正在占用设备，`mirisdr_open_ex()` 会报错 `SDROpenError`（`LIBUSB_ERROR_ACCESS` / `BUSY`）。
3. **射频输入安全红线：`≤ 0 dBm`**  
   严禁将带电电路裸金属直接接触天线口；接入 LISN 或强功率源时，必须串联**瞬态限幅器 + 10~20 dB 外部衰减器**，并先在软件中拉高板载步进衰减器（`0~36 dB`）。
4. **Bias-T（偏置馈电）仅位于 `ANT B`**  
   仅当 `ANT B` 接有源 LNA / 有源磁环天线时才允许开启 Bias-T；接直流短路天线（如普通闭环磁环、偶极子巴伦）前务必确认 Bias-T 关闭。
5. **零中频（Zero-IF）务必做偏置调谐（Offset Tuning）**  
   默认配置为 `if_freq = 0`（Zero-IF），`0 Hz` 处必然存在直流尖峰与本振泄漏。接收窄带信号（HF AM/SSB/WEFAX、航空 AM、WBFM）时，**LO 必须偏离目标频率 `200~250 kHz`**，在基带用 NCO 搬移回 `0 Hz`。
6. **异步回调严禁阻塞 & 必须保持强引用**  
   `mirisdr_read_async()` 的 CFFI 回调在 USB 线程内执行，回调内只能做轻量拷贝并塞入队列；同时必须保持 Python 回调函数对象的强引用，防止被 GC 回收导致段错误（Segfault）。

---

## 1. 硬件架构与射频前端规格

### 1.1 核心芯片与硬件识别

| 项目 | 参数 / 实测值 |
|---|---|
| 设备型号 | 广州杰至工作室 RSPdx 兼容版 |
| 射频架构 | Mirics `MSi001`（多波段调谐器）+ `MSi2500`（双通道 14-bit ADC + USB 2.0 桥接 + 8051 MCU） |
| 前端控制 | `MCP23S18`（SPI I/O 扩展芯片，控制天线开关、预选滤波、陷波器、衰减器、Bias-T） |
| USB 标识 | `VID = 0x1DF7`, `PID = 0x3030` |
| 实测序列号 | `1911A00042` |
| `libmirisdr-6` 硬件类型 | `MIRISDR_HW_RSPDXR2`（内部区分 `RSPdx` 直采 LNA = `32 dB`，区别于 RSPdx-R2 的 `37 dB`） |
| 开源固件 | `msi2500-pps`（内置于 `mirisdr.dll`，`mirisdr_open_ex` 时自动加载至 RAM，默认保留原 VID/PID/Serial） |
| 频率覆盖 | `1 kHz – 2 GHz`（连续覆盖，实测晶振频偏约 `+2.5 ppm`） |

### 1.2 射频信号链拓扑

```text
[ANT A (SMA, 1kHz-2GHz)] ──┐
[ANT B (SMA, 1kHz-2GHz)] ──┼─► [SP3T 天线开关] ─► [步进衰减器 Pads: 0~36 dB, 3 dB步进]
   └─(Bias-T 馈电口, A1)   │         │
[ANT C (BNC, 1kHz-200MHz)]─┘         ▼
                          [多波段预选带通/低通滤波器组 (10+ 组)]
                                     │
                          [可切换陷波器: FM(0x01) / DAB(0x02) / MW(0x04)]
                                     │
              ┌──────────────────────┴──────────────────────┐
              ▼ (正常路径: >2 MHz 或 DS_OFF)                 ▼ (直采路径: ≤2 MHz, GPIO_2=1)
  [板载前置高放 Pre-amp: ~+25 dB (≥30 MHz)]       [500kHz/2MHz LPF + 直采 LNA (+32 dB)]
              │                                             │
              ▼                                             │
  [MSi001 调谐器: LNA + Mixer + IF 滤波器 + Baseband]        │
              │ (I / Q 模拟输出)                             │ (仅接入 I-ADC)
              └──────────────────────┬──────────────────────┘
                                     ▼
                         [MSi2500 双路 14-bit ADC]
                                     │ (1024B USB 包, 带硬件样本计数器头)
                                     ▼
                       [USB 2.0 Bulk -> WinUSB -> libusb-1.0]
                                     │
                                     ▼
                    [mirisdr.dll (解包/丢包检测/可选基带转换)]
                                     │
                                     ▼
                     [Python CFFI (mirisdr_wrapper.py) / C]
```

### 1.3 三路天线口特性（实测已验证）

| 参数值 | 物理接口 | 适用频段 | 特殊能力 | 推荐用途 |
|---|---|---|---|---|
| `"A"` (`0`) | SMA（50 Ω） | `1 kHz – 2 GHz` | 全频段 | FM 广播、VHF/UHF、ADS-B (1090 MHz)、卫星 |
| `"B"` (`1`) | SMA（50 Ω） | `1 kHz – 2 GHz` | **支持软件 Bias-T 馈电** | 接有源 LNA（如 1.7 GHz GK-2A 卫星）或有源磁环天线 |
| `"C"` (`2`) | BNC（50 Ω） | `1 kHz – 200 MHz` | 低频直通优化 | 中波 MW、短波 HF（3–30 MHz）、HF WEFAX、VHF 航空波段 |

> 端口间隔离度实测约 `26 – 45 dB`（来自 `libmirisdr-6/src/sdrplay.c`）。

### 1.4 预选滤波器与可切换陷波器

`libmirisdr-6` 会根据当前调谐频率自动切换板载预选滤波器：
- **HF 滤波组**：`500 kHz LPF`（窄带低中频/直采自动启用）、`2 MHz LPF`、`2–12 MHz BPF`、`12–30 MHz BPF`
- **VHF/UHF/L 滤波组**：`30–60`、`60–120`、`120–250`、`250–300`、`300–380`、`380–420`、`420–1000`、`1000–2000 MHz`

**可切换陷波器掩码**（`mirisdr_set_notch(dev, mask)` / `sdr.set_notch(mask)`，支持按位或 `|` 组合）：

| 常量名 | 掩码值 | 抑制频段 | 实测抑制深度 | 使用建议 |
|---|---|---|---|---|
| 无陷波 | `0x00` | — | — | 接收 FM 广播或中波时必须关闭 |
| `MIRISDR_NOTCH_FM` | `0x01` | `85 – 100 MHz` | `51 – 53 dB` | **接收 VHF 航空（118–137 MHz）务必开启**，防止强 FM 台阻塞/互调 |
| `MIRISDR_NOTCH_DAB` | `0x02` | `165 – 230 MHz` | `50 – 72 dB` | 当地有强数字广播/寻呼干扰时开启 |
| `MIRISDR_NOTCH_MW` | `0x04` | `0.4 – 1.6 MHz` | `19 – 28 dB` | 短波受强中波台阻塞时开启（注意：硬件上 FM 与 MW 陷波共用 `MCP23S18 A4` 开关） |

### 1.5 增益架构与实测推荐值

本设备有**两套独立控制**：
1. **前端步进衰减器（`attenuator` / Pads）**：位于 LNA 之前，`0 ~ 36 dB`（3 dB 步进，由 3/6/12/15 dB 四级串联组成；1.5 GHz 时最大约 31 dB）。**不计入 `tuner_gain` 总增益**，专门用于强信号抗过载（如 EMC 摸底、近距离发射源）。
2. **总增益（`tuner_gain`）**：调用 `sdr.set_gain(gain_db)` 时，`libmirisdr-6` 按**最优噪声系数（低 NF）优先顺序**自动分配：
   - **板载独立前置高放（Pre-amp）**：≥ 30 MHz 约 `+25 dB`（优先开启）
   - **MSi001 片内 LNA**：VHF `+24 dB` / UHF Band IV-V `+7 dB` / L 波段 `+4 dB`（AM 端口无 LNA，改用 Mixbuffer `0/24 dB`）
   - **MSi001 Mixer**：`+19 dB`
   - **MSi001 Baseband**：`0 – 59 dB`（1 dB 步进）

**实测场景推荐增益配置**：

| 应用场景 | 频段 | 推荐天线 | 采样率 / 带宽 | 推荐 `gain_db` | 陷波器 `notch` | 备注 |
|---|---|---|---|---|---|---|
| 中波 / 短波广播 & WEFAX | `0.5 – 30 MHz` | `C` | `2 MSPS` / `1.536 MHz` | `45 – 65 dB` | `0`（强中波干扰可试 `4`） | 增益过高易被室内开关电源噪底压饱和 |
| 本地 WBFM 广播 | `87.5 – 108 MHz` | `A` | `2 MSPS` / `1.536 MHz` | `85 – 105 dB` | `0` | 检查 `max(|IQ|) < 0.90`，若削波降至 `85 dB` |
| VHF 航空频段并行守候 | `118 – 137 MHz` | `C` / `A` | `6 MSPS` / `6.0 MHz` | `95 – 105 dB` | `1`（**FM 陷波开**） | 6 MHz 滤波器插损比 1.536 MHz 多 ~9.7 dB |
| 极轨气象卫星 LRPT | `137.9 MHz` | `A` | `2 MSPS` / `1.536 MHz` | `90 – 105 dB` | `1` | 配合 53.4 cm 120° V 型偶极天线 |
| 飞机 ADS-B | `1090 MHz` | `A` | `2–6 MSPS` / `5.0 MHz` | `80 – 100 dB` | `0` | 需使用室外或窗边短鞭/共线天线 |
| EMC 近场 / 传导摸底 | `150 kHz – 1 GHz` | `A` / `C` | `2–6 MSPS` | **先低后高** (`20–40 dB`) | `0` | **先加外部+板载衰减器，确认不削波再降衰减** |

---

## 2. 采样格式、带宽、采样率与性能边界

### 2.1 ADC 打包格式与 USB 吞吐量

MSi2500 以 **1024 字节 USB 包**传输，包头含硬件样本计数器（用于精确检测丢包 `lost`）。`AUTO` 模式下（Bulk 默认按 `32 MB/s` 规划，硬件上限约 `56 MB/s`），驱动自动选择能塞进 USB 带宽的最高位宽格式：

| 格式字符串 | 每 1KB 包样本数 | 位宽 / 类型 | `int16` 每样本字节 | USB 速率公式 | 推荐采样率区间 |
|---|---|---|---|---|---|
| `252_S16` | 252 | **14-bit 复数 I/Q** | 4 B (`int16 I, Q`) | `fs × 1024 / 252` | `≤ 6.0 MSPS`（**最佳动态范围**） |
| `336_S16` | 336 | **12-bit 复数 I/Q** | 4 B (`int16 I, Q`) | `fs × 1024 / 336` | `6.0 – 8.0 MSPS` |
| `384_S16` | 384 | **10+2 bit 复数 I/Q** | 4 B (`int16 I, Q`) | `fs × 1024 / 384` | `8.0 – 10.0 MSPS` |
| `504_S16` | 504 | 8-bit 复数（输出 `int16`） | 4 B | `fs × 1024 / 504` | `> 10 MSPS` |
| `504_S8` | 504 | 8-bit 复数（输出 `int8`） | 2 B | `fs × 1024 / 504` | 极限宽带（Bulk 最高 ~27.5 MSPS） |
| `504/672/768_REAL_S16` | 504/672/768 | 单路实数 ADC | 2 B | `fs × 1024 / N` | 仅低中频单路或直采（`≤ 2 MHz`） |

> **关键性能甜点（`MIRISDR_ADC_CLOCK_BEST`）**：  
> MSi2500 内部默认以 `2 × fs` 对信号过采样再 2 倍抽取。其 ADC 时钟在 **`≤ 15 MHz`（即 `fs ≤ 7.5 MSPS`）时有效分辨率最佳**；超过 `7.5 MSPS` 后有效位宽逐渐下降；超过 `14.5 MSPS` 后自动旁路内部抽取器（`decimation_bypass = "AUTO"`）。  
> **工程结论**：日常开发优先选用 **`2.0 MSPS`（14-bit）** 或 **`6.0 MSPS`（14-bit，`252_S16` 约 24.4 MB/s，实测零丢包）**。

### 2.2 中频模式与模拟滤波器带宽

| 中频模式 (`if_freq`) | 可选合法模拟带宽 (`bandwidth`, Hz) | 说明 |
|---|---|---|
| **Zero-IF (`0`)** | `1536000`, `5000000`, `6000000`, `7000000`, `8000000`, `14000000`(无滤波) | 最低采样率 `1.3 MSPS`；`1.536 MHz` 在 `±700 kHz` 内平坦，有效抑制邻道混叠 |
| **Low-IF `450000`** | `200000`, `300000`, `600000` | 避开零中频 DC；配合 `baseband=1` 最低可输出 `3516 SPS` |
| **Low-IF `1620000`** | `600000`, `1536000` | 4×IF = `6.48 MSPS`（免 NCO 零损耗下变频） |
| **Low-IF `2048000`** | `600000`, `1536000` | 需 `6.7584 MSPS` + NCO |

> **⚠️ 宽滤波器电平跌落陷阱（绝对功率对比必看）**：  
> 根据 `libmirisdr-6` 实测，相对于 `1.536 MHz` 滤波器，宽带模拟滤波器在调谐器内部存在额外插损（**驱动报告的 `gain_db` 不包含此损耗**）：
> - `200 kHz ~ 1.536 MHz`：基准（差异 ≤ 0.3 dB）
> - `5 MHz`：**低 8.0 dB**
> - `6 MHz`：**低 9.7 dB**
> - `7 MHz`：**低 11.0 dB**
> - `8 MHz` / 无滤波：**低 12.2 dB**  
> 因此做频谱对比或 EMC 测量时，**必须固定相同的 `bandwidth` 设置**！

---

## 3. 工作区目录与文件清单 (`E:\SDR`)

| 路径 | 类别 | 状态 | 说明 |
|---|---|---|---|
| `E:\SDR\bin\mirisdr.dll` | 原生驱动库 | **核心生产** | VS2022 x64 编译的 `libmirisdr-6` 动态库（内含 `msi2500-pps` 固件） |
| `E:\SDR\bin\libusb-1.0.dll` | USB 依赖库 | **核心生产** | `libusb` VS2022 MS64 DLL，需与 `mirisdr.dll` 同目录 |
| `E:\SDR\mirisdr_wrapper.py` | Python 封装 | **核心生产** | 纯 Python CFFI 封装（`MiriSDRDevice` + 结构化异常类） |
| `E:\SDR\build_mirisdr.bat` | 构建脚本 | **维护工具** | 一键使用 VS2022 `cl.exe` 重新编译 `mirisdr.dll` |
| `E:\SDR\libmirisdr-6\` | C 驱动源码 | **上游源码** | `BertoldVdb/libmirisdr-6` 完整源码及权威文档 `doc\c-api.md`、`include\mirisdr.h` |
| `E:\SDR\libusb\` | 依赖源码/库 | **构建依赖** | `libusb-1.0` 头文件与 VS2022/MinGW 预编译库 |
| `E:\SDR\airband_monitor.py` | 实时应用 | **已验证** | 118.55–137 MHz 航空宽带并行守候（6 MSPS × 4 段、双指标自动静噪、`winmm.dll` 播音、自动录 WAV） |
| `E:\SDR\sw_radio.py` | 实时应用 | **已验证** | 短波/中波交互式实时收音机（AM/USB/LSB、东亚电台预设、动态调频/带宽/增益、录音） |
| `E:\SDR\wefax_decode.py` | 解码工具 | **已验证** | 短波 HF WEFAX 气象传真接收与纯 Python 解码（双带通匹配滤波 + 自动斜率 ppm 校正） |
| `E:\SDR\scan_and_demod_fm.py` | 扫描/解调 | **已验证** | 87.5–108 MHz FM 扫频出图 + 自动选最强台异步采集并 WBFM 解调为 WAV |
| `E:\SDR\scan_airband.py` | 诊断脚本 | 工具 | 航空频段 Max-Hold + Average PSD 快速扫描 |
| `E:\SDR\scan_sw_nhk.py` | 诊断脚本 | 工具 | 扫描东亚/大洋洲短波电台载波与边带 SNR 并录 6 秒 AM 样本 |
| `E:\SDR\probe_ant_c.py` | 诊断脚本 | 工具 | 快速巡检 ANT C 中波/短波/FM 各频段底噪与峰值 |
| `E:\SDR\probe_wefax.py` | 诊断脚本 | 工具 | 探测东亚 13 个 HF WEFAX 频点活跃度 |
| `E:\SDR\wefax_waterfall.py` | 诊断脚本 | 工具 | 生成 4 个 WEFAX 频点 `±1.5 kHz` 语谱图以鉴别室内开关电源梳状干扰 |
| `E:\SDR\check_wefax_corr.py` | 诊断脚本 | 工具 | 校验 WEFAX `±400 Hz` 频移与 2 Hz（120 RPM）行周期相关性 |
| `E:\SDR\SDR_Exploration_Notes.md` | 探索笔记 | 参考 | 历史探索记录与实测结果摘要 |
| `E:\SDR\sdrplay_wrapper.py` | 官方 API 封装 | **⛔ 已废弃** | 仅作历史对照；在本机触发反克隆错误码 22，**禁止使用** |

---

## 4. 环境部署、驱动检查与重新编译

### 4.1 运行环境（当前已就绪）

- **OS**：Windows x64
- **Python**：`3.12.10`（64-bit，**必须 64-bit** 以匹配 x64 `mirisdr.dll`）
- **已验证依赖版本**：`numpy==2.5.1`, `scipy==1.16.1`, `cffi==2.0.0`, `Pillow==10.4.0`
- **声卡输出**：直接调用 Windows 系统内置 `winmm.dll`（`waveOut`），**零第三方音频库依赖**（无需 PyAudio/sounddevice）。

若在新机器部署，只需安装 4 个包：
```powershell
pip install numpy scipy cffi pillow
```

### 4.2 USB 驱动检查清单

1. 插入 RSPdx 后，打开设备管理器（或 PowerShell）确认设备存在且驱动为 **WinUSB**：
   ```powershell
   Get-PnpDevice | Where-Object { $_.InstanceId -like "*VID_1DF7*" } | Format-Table Status, Class, FriendlyName, InstanceId -AutoSize
   ```
2. 若未绑定 WinUSB（显示未知设备或绑定了旧驱动），使用 **Zadig** 选择 `VID 1DF7 / PID 3030` 替换为 **WinUSB**。
3. 若本机装过 SDRplay 官方套件，确认 `SDRplay API Service` 已停止，防止后台抢占 USB 句柄：
   ```powershell
   Get-Service *sdrplay* -ErrorAction SilentlyContinue
   ```

### 4.3 一键重新编译 `mirisdr.dll`

如需修改 `E:\SDR\libmirisdr-6\src\` 源码或升级上游版本，直接运行：
```powershell
E:\SDR\build_mirisdr.bat
```
构建脚本核心命令（`libmirisdr.c` 为单编译单元聚合文件，通过 `#include` 汇总所有子模块）：
```bat
call "C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"
cl.exe /nologo /O2 /MD /LD /Dmirisdr_EXPORTS ^
  /I"E:\SDR\libmirisdr-6\include" ^
  /I"E:\SDR\libusb\include" ^
  "E:\SDR\libmirisdr-6\src\libmirisdr.c" ^
  /Fo:"E:\SDR\bin\libmirisdr.obj" ^
  /Fe:"E:\SDR\bin\mirisdr.dll" ^
  /link "E:\SDR\libusb\VS2022\MS64\dll\libusb-1.0.lib"
copy /Y "E:\SDR\libusb\VS2022\MS64\dll\libusb-1.0.dll" "E:\SDR\bin\libusb-1.0.dll"
```

### 4.4 5 秒冒烟测试（验证硬件、驱动、零丢包）

```powershell
python -c "import numpy as np; from mirisdr_wrapper import MiriSDRDevice; sdr=MiriSDRDevice(); print('Devs:', sdr.list_devices()); info=sdr.open(0); cfg=sdr.configure(100e6, 2_000_000, 1_536_000, 80, 'A'); iq, lost=sdr.capture_async(200_000); print('OK:', info, cfg, iq.shape, iq.dtype, 'max|IQ|=', round(float(np.max(np.abs(iq))), 4), 'lost=', lost); sdr.close()"
```
预期输出：`lost= 0`、`iq.dtype == complex64`、`max|IQ|` 在 `0.01 ~ 0.85` 之间。

---

## 5. Python 封装 (`mirisdr_wrapper.py`) 与 C API 参考

### 5.1 `MiriSDRDevice` 现有接口速查

| 方法 | 签名 | 返回值 / 说明 |
|---|---|---|
| `__init__` | `MiriSDRDevice(bin_dir=None)` | 默认加载同目录 `bin\mirisdr.dll`（自动调用 `os.add_dll_directory`）；失败抛 `SDRDriverError` |
| `list_devices` | `list_devices() -> list[dict]` | 无侵入枚举 USB 设备（含 `vid, pid, serial, usb_port, product, name, hw_flavour`） |
| `open` | `open(index=0) -> dict` | 自动加载开源固件并打开设备，返回 `vid, pid, serial, board`；失败抛 `SDRNotFoundError` / `SDROpenError` |
| `configure` | `configure(freq_hz=98e6, sample_rate_hz=2_000_000, bw_hz=1_536_000, gain_db=95, antenna="A") -> dict` | 一键设置 `BULK` + `AUTO` + `IF=0` + 采样率 + 带宽 + 关陷波 + 天线 + 频率 + 增益 + `reset_buffer`；返回实际生效的 `sample_rate, format, gain_db` |
| `set_frequency` | `set_frequency(freq_hz)` | 设置中心 LO 频率（Hz），内置 `20 ms` 锁相环稳定延时 |
| `set_gain` / `get_gain` | `set_gain(gain_db)` / `get_gain() -> int` | 设置/读取总增益（dB） |
| `set_antenna` | `set_antenna("A"\|"B"\|"C")` | 切换天线口，内置 `20 ms` 稳定延时 |
| `set_notch` | `set_notch(mask)` | 设置陷波器位掩码（`0`, `1`=FM, `2`=DAB, `4`=MW） |
| `capture_async` | `capture_async(num_samples, discard_samples=65536) -> (np.ndarray, int)` | 一次性异步零丢包采集；返回 `(iq_complex64, lost_samples)`，幅度归一化到 `[-1.0, 1.0]` |
| `close` | `close()` | 安全释放设备、关闭 Bias-T/前置放大器/陷波器、使调谐器进入 Standby（支持 `with MiriSDRDevice() as sdr:`） |

### 5.2 异常体系

```text
RuntimeError
 └── MiriSDRError (含 .code 属性)
      ├── SDRDriverError   # bin\mirisdr.dll 或 libusb-1.0.dll 缺失/加载失败
      ├── SDRNotFoundError # USB 未检测到 RSPdx 或 index 越界
      ├── SDROpenError     # 检测到设备但打不开（驱动非 WinUSB 或被其他进程占用）
      ├── SDRConfigError   # 频率/采样率/带宽/增益/天线设置失败
      └── SDRStreamError   # 异步流中断（USB 拔出/供电不足/底层返回负值）
```

### 5.3 底层 `mirisdr.dll` 已编译导出但尚未封装的高级能力

当前 `mirisdr_wrapper.py` 的 `CDEF` 仅声明了最常用的 25 个 C 函数。实际上 `E:\SDR\bin\mirisdr.dll` **已经编译并导出了全部 `libmirisdr-6` 能力**，只需在 `CDEF` 中追加声明即可直接调用：

| 能力 | C 函数签名（已在 `mirisdr.dll` 中导出） | 典型场景 |
|---|---|---|
| **Bias-T 偏置馈电（ANT B）** | `int mirisdr_set_bias(mirisdr_dev_t *p, int bias);` / `mirisdr_get_bias` | 为外置 LNA / 有源磁环天线供电 |
| **前端步进衰减器（0–36 dB）** | `int mirisdr_set_attenuator(mirisdr_dev_t *p, int db);` / `mirisdr_get_attenuator` | EMC 摸底、强信号防 LNA 过载（3 dB 步进） |
| **≤2 MHz 直采模式** | `int mirisdr_set_direct_sampling(mirisdr_dev_t *p, int on);`（`0=OFF, 1=ON, 3=AUTO`） | 长波/中波/低频传导 EMC（绕过 MSi001，直通 I-ADC + 32 dB LNA） |
| **原子化调谐（含硬件能力查询）** | `mirisdr_tune()` / `mirisdr_tune_check()` / `mirisdr_get_frontend_caps()` | 一次 USB 请求同时改频+IF+滤波+增益+前端，且返回精确生效值 |
| **驱动内置低中频基带流** | `mirisdr_set_stream()`（`sc.baseband = 1`, `sc.gap_fill = 1`） | 硬件跑 Low-IF（彻底消除零中频 DC），C 层自动下变频+半带抽取输出 `complex64` |
| **精确丢包定位** | `mirisdr_get_buffer_info()`（仅回调内调用） | 获取当前 buffer 的绝对样本时间索引 `index` 与 `gaps[]` 位置 |
| **关闭时退回 ROM** | `cfg.flags = MIRISDR_OPEN_ROM_ON_CLOSE` (`1 << 1`) | 与期望出厂状态的第三方工具共存时使用 |

### 5.4 线程安全与回调规范（源自 `include/mirisdr.h`）

1. **控制接口无内置互斥锁**：调频、调增益、切换天线等控制调用必须由**同一线程串行执行**（或由调用方加 `threading.Lock`）。
2. **回调内禁止调用控制接口**：在 `mirisdr_read_async` 回调内，只允许读取数据、调用 `mirisdr_get_buffer_info()` / `mirisdr_get_stream_stats()` 和 `mirisdr_cancel_async()`。
3. **防止取消竞态**：`mirisdr_cancel_async()` 只在进入 `mirisdr_read_async()` 之后才有效；因此必须配合一个独立的 `stop_event = threading.Event()`，并在回调开头检查 `if stop_event.is_set(): return`。
4. **退出实时流的标准三步**：
   ```python
   stop_event.set()
   sdr.lib.mirisdr_cancel_async(sdr.dev)
   usb_thread.join(timeout=2.0)
   ```

---

## 6. 生产级代码模板（可直接复制使用）

### 模板 1：最简一次性异步 IQ 采集 + 削波自检

适用于快照频谱分析、离线算法验证、自动化测试：

```python
import numpy as np
from mirisdr_wrapper import MiriSDRDevice

def capture_snapshot(freq_hz=100_000_000, fs=2_000_000, duration_s=0.5, gain_db=85, antenna="A", notch=0):
    with MiriSDRDevice() as sdr:
        info = sdr.open(0)
        cfg = sdr.configure(
            freq_hz=freq_hz,
            sample_rate_hz=fs,
            bw_hz=1_536_000 if fs <= 2_048_000 else 6_000_000,
            gain_db=gain_db,
            antenna=antenna,
        )
        sdr.set_notch(notch)

        n_samples = int(fs * duration_s)
        iq, lost = sdr.capture_async(n_samples, discard_samples=65536)

        peak = float(np.max(np.abs(iq)))
        if peak > 0.90:
            print(f"[WARN] ADC 接近削波 (max|IQ|={peak:.3f})，请降低 gain_db 或增加 attenuator！")
        if lost > 0:
            print(f"[WARN] 发生 USB 丢包: lost={lost} samples")

        print(f"Captured {len(iq):,} IQ @ {cfg['sample_rate']/1e6:.2f} MSPS ({cfg['format']}) | {info['board']}")
        return iq, cfg["sample_rate"], lost
```

---

### 模板 2：偏置调谐 + Welch 功率谱密度（自动剔除零中频 DC 尖峰）

适用于精确测频、信噪比评估、宽带扫频拼接：

```python
import numpy as np
from scipy import signal
from mirisdr_wrapper import MiriSDRDevice

def compute_clean_psd_db(iq: np.ndarray, fs: float, nfft: int = 4096, dc_guard_hz: float = 12_000.0):
    """计算复基带 Welch PSD (dBFS)，并插值抹除零中频 ±dc_guard_hz 内的本振泄漏。"""
    iq = iq - np.mean(iq)
    freqs, psd = signal.welch(
        iq,
        fs=fs,
        window="hann",
        nperseg=nfft,
        noverlap=nfft // 2,
        return_onesided=False,
        scaling="spectrum",
    )
    freqs = np.fft.fftshift(freqs)
    psd = np.fft.fftshift(psd)

    dc_mask = np.abs(freqs) < dc_guard_hz
    valid = ~dc_mask
    psd[dc_mask] = np.interp(freqs[dc_mask], freqs[valid], psd[valid])
    psd_db = 10.0 * np.log10(np.maximum(psd, 1e-18))
    return freqs, psd_db

def measure_narrowband_snr(sdr: MiriSDRDevice, target_freq_hz: int, fs: int = 2_000_000, offset_hz: float = 200_000.0):
    """LO 偏置 -200 kHz 避开 DC 尖峰，数字下变频后计算窄带信号 SNR。"""
    sdr.set_frequency(int(target_freq_hz - offset_hz))
    iq, lost = sdr.capture_async(int(fs * 0.30), discard_samples=32768)

    n = np.arange(len(iq), dtype=np.float64)
    # 搬移至 0 Hz 并 CIC 盒式抽取 50x -> 40 kHz
    bb40 = (iq * np.exp(-2j * np.pi * (offset_hz / fs) * n)).reshape(-1, 50).mean(axis=1)
    freqs, psd = signal.welch(bb40, fs=40_000.0, nperseg=1024, return_onesided=False)
    freqs = np.fft.fftshift(freqs)
    db = 10.0 * np.log10(np.maximum(np.fft.fftshift(psd), 1e-18))

    carrier_db = float(np.max(db[np.abs(freqs) <= 400.0]))
    floor_db = float(np.median(db[(np.abs(freqs) >= 8_000.0) & (np.abs(freqs) <= 18_000.0)]))
    return carrier_db - floor_db, carrier_db, floor_db, lost
```

---

### 模板 3：实时连续流架构（USB 生产者线程 + 固定帧长切片 + 有状态 DSP 消费者）

这是 `airband_monitor.py`、`sw_radio.py`、`wefax_decode.py` 经受过长时间实测验证的标准架构。关键要点：
- USB 回调内用 `bytearray` 拼装**精确整数倍的块大小**（确保抽取对齐，无边界样本丢失）。
- 使用连续相位 `self.phase` + `signal.lfilter(..., zi=...)` 保持跨块滤波器状态，**零爆音、零相位跳变**。
- 丢弃前 2 块热身数据（`warmup_chunks = 2`），消除切频/启动瞬态。

```python
import queue
import threading
import numpy as np
from scipy import signal
from mirisdr_wrapper import MiriSDRDevice, SDRStreamError

class StatefulChannelExtractor:
    """将 2 MSPS 复 IQ 连续无失真下变频 + 抽取至 20 kHz 窄带复基带。"""
    def __init__(self, fs_iq=2_000_000, out_fs=20_000):
        self.fs_iq = fs_iq
        self.decim1 = 25                        # 2 MSPS -> 80 kHz (boxcar/CIC)
        self.fs1 = fs_iq // self.decim1         # 80 kHz
        self.decim2 = self.fs1 // out_fs        # 80 kHz -> 20 kHz (4x)
        self.taps = signal.firwin(81, cutoff=8_000.0, fs=self.fs1).astype(np.float32)
        self.reset()

    def reset(self):
        self.phase = 0.0
        self.zi = np.zeros(len(self.taps) - 1, dtype=np.complex64)

    def process(self, iq: np.ndarray, offset_hz: float) -> np.ndarray:
        step = self.decim1 * self.decim2
        n_use = (len(iq) // step) * step
        x = iq[:n_use]

        # 1. 连续相位数字下变频 (NCO)
        dphi = -2.0 * np.pi * (offset_hz / self.fs_iq)
        phases = self.phase + dphi * np.arange(n_use, dtype=np.float64)
        self.phase = float((self.phase + dphi * n_use) % (2.0 * np.pi))
        shifted = x * np.exp(1j * phases).astype(np.complex64)

        # 2. 一级快速抽取 (2 MSPS -> 80 kHz)
        x80 = shifted.reshape(-1, self.decim1).mean(axis=1)

        # 3. 二级有状态 FIR 抗混叠滤波 + 抽取 (80 kHz -> 20 kHz)
        x80_f, self.zi = signal.lfilter(self.taps, 1.0, x80, zi=self.zi)
        return x80_f[:: self.decim2]

def run_realtime_pipeline(target_freq_hz=6_190_000, duration_s=10.0):
    fs_iq = 2_000_000
    offset_hz = 200_000.0
    chunk_samples = 100_000   # 50 ms/块，严格为 100 的整数倍
    chunk_bytes = chunk_samples * 4

    dsp = StatefulChannelExtractor(fs_iq=fs_iq, out_fs=20_000)

    with MiriSDRDevice() as sdr:
        sdr.open(0)
        sdr.configure(
            freq_hz=int(target_freq_hz - offset_hz),
            sample_rate_hz=fs_iq,
            bw_hz=1_536_000,
            gain_db=55,
            antenna="C",
        )

        iq_q = queue.Queue(maxsize=24)
        raw_acc = bytearray()
        stop_ev = threading.Event()
        usb_err = {"code": None}

        # 保持 _cb 强引用直至 USB 线程结束
        @sdr.ffi.callback("void(unsigned char*, uint32_t, void*)")
        def _cb(buf, length, ctx):
            if stop_ev.is_set() or length == 0:
                return
            raw_acc.extend(sdr.ffi.buffer(buf, length))
            while len(raw_acc) >= chunk_bytes:
                blk = bytes(raw_acc[:chunk_bytes])
                del raw_acc[:chunk_bytes]
                try:
                    iq_q.put_nowait(blk)
                except queue.Full:
                    pass  # 消费者过慢时宁可丢整帧，绝不阻塞 USB 回调

        def _usb_worker():
            r = sdr.lib.mirisdr_read_async(sdr.dev, _cb, sdr.ffi.NULL, 0, 0)
            if r < 0 and not stop_ev.is_set():
                usb_err["code"] = int(r)
                stop_ev.set()

        t_usb = threading.Thread(target=_usb_worker, daemon=True)
        t_usb.start()

        n_chunks = int(round(duration_s / 0.05)) + 2
        got = 0
        try:
            while got < n_chunks and not stop_ev.is_set():
                blk = iq_q.get(timeout=2.0)
                got += 1
                if got <= 2:
                    continue  # 跳过启动瞬态
                i16 = np.frombuffer(blk, dtype=np.int16)
                iq = (i16[0::2].astype(np.float32) + 1j * i16[1::2].astype(np.float32)) / 32768.0
                bb20k = dsp.process(iq, offset_hz)
                # TODO: 在此对 bb20k (1000 samples @ 20 kHz) 做解调、FFT、送声卡或存盘
        finally:
            stop_ev.set()
            sdr.lib.mirisdr_cancel_async(sdr.dev)
            t_usb.join(timeout=2.0)

        if usb_err["code"] is not None:
            raise SDRStreamError(f"USB 异步流中断: {usb_err['code']}", code=usb_err["code"])
```

---

### 模板 4：扩展 `MiriSDRDevice` 启用步进衰减器、Bias-T 与直采模式

无需重新编译 DLL，直接扩展 CFFI 声明即可调用 `mirisdr.dll` 中已导出的硬件高级控制函数：

```python
from mirisdr_wrapper import MiriSDRDevice, SDRConfigError

EXTRA_CDEF = r"""
int mirisdr_set_bias(mirisdr_dev_t *p, int bias);
int mirisdr_get_bias(mirisdr_dev_t *p);
int mirisdr_set_attenuator(mirisdr_dev_t *p, int db);
int mirisdr_get_attenuator(mirisdr_dev_t *p);
int mirisdr_set_direct_sampling(mirisdr_dev_t *p, int on);
int mirisdr_get_direct_sampling(mirisdr_dev_t *p);
int mirisdr_set_gap_fill(mirisdr_dev_t *p, int on);
"""

class RSPdxAdvancedDevice(MiriSDRDevice):
    """在 MiriSDRDevice 基础上暴露 RSPdx 专属前端能力（步进衰减器、Bias-T、直采）。"""

    def __init__(self, bin_dir=None):
        super().__init__(bin_dir=bin_dir)
        self.ffi.cdef(EXTRA_CDEF)

    def set_attenuator(self, db: int) -> int:
        """设置前端步进衰减器：0~36 dB（3 dB 步进，位于 LNA 之前，独立于 tuner_gain）。"""
        if self.lib.mirisdr_set_attenuator(self.dev, int(db)) < 0:
            raise SDRConfigError(f"mirisdr_set_attenuator({db}) failed")
        return int(self.lib.mirisdr_get_attenuator(self.dev))

    def set_bias_t(self, enable: bool) -> int:
        """控制 ANT B 偏置馈电。⚠️ 警告：仅接有源 LNA/有源天线时开启！"""
        val = 1 if enable else 0
        if self.lib.mirisdr_set_bias(self.dev, val) < 0:
            raise SDRConfigError(f"mirisdr_set_bias({val}) failed")
        return int(self.lib.mirisdr_get_bias(self.dev))

    def set_direct_sampling(self, mode: int) -> int:
        """≤2 MHz 直采模式：0=OFF, 1=ON (强制 I-ADC), 3=AUTO（超过 2 MHz 自动切回调谐器）。"""
        if self.lib.mirisdr_set_direct_sampling(self.dev, int(mode)) < 0:
            raise SDRConfigError(f"mirisdr_set_direct_sampling({mode}) failed")
        return int(self.lib.mirisdr_get_direct_sampling(self.dev))

    def set_gap_fill(self, enable: bool):
        """开启后短丢包自动补零以维持相位/时间轴连续（最多补 16 个 USB 包）。"""
        self.lib.mirisdr_set_gap_fill(self.dev, 1 if enable else 0)
```

---

### 模板 5：原生 C/C++ 高性能接入（低中频 + 驱动内置 `baseband` 浮点流）

当需要极低 CPU 占用、C++ 集成、或者直接拿到**零 DC 偏移、精确时间轴对齐的 `complex float32` 基带流**时，推荐直接使用 `libmirisdr-6` 现代双配置 API（`mirisdr_tune` + `mirisdr_set_stream`）：

```c
// 编译命令 (VS2022 x64 开发者命令行):
// cl /O2 /I"E:\SDR\libmirisdr-6\include" demo.c "E:\SDR\bin\mirisdr.lib"
#include <mirisdr.h>
#include <stdio.h>

static mirisdr_dev_t *g_dev = NULL;
static uint64_t g_samples = 0;

static void on_iq(unsigned char *buf, uint32_t len, void *ctx)
{
    mirisdr_buffer_info_t info;
    const float *iq = (const float *)buf;  // 交错 I, Q, I, Q (float32, 满量程 1.0)

    mirisdr_get_buffer_info(g_dev, &info);
    if (info.gap_samples > 0) {
        fprintf(stderr, "[GAP] missing=%llu before sample=%llu\n",
                (unsigned long long)info.gap_samples,
                (unsigned long long)info.sample);
    }

    g_samples += len / (2 * sizeof(float));
    if (g_samples >= 5 * 810000ULL) {      // 采集 5 秒后停止
        mirisdr_cancel_async(g_dev);
    }
    (void)iq; (void)ctx;
}

int main(void)
{
    mirisdr_receiver_t rx;
    if (mirisdr_list_receivers(NULL, NULL, &rx, 1) < 1) {
        fprintf(stderr, "No RSPdx found\n");
        return 1;
    }

    mirisdr_open_config_t oc;
    mirisdr_open_config_default(&oc);
    oc.usb_port = rx.usb_port;             // 按 USB 端口打开，无索引漂移竞争
    if (mirisdr_open_ex(&g_dev, &oc) < 0) return 1;

    // 1. 原子化配置调谐与前端（137.9 MHz 气象卫星，Low-IF 1.62 MHz 避开 DC）
    mirisdr_tune_config_t tc;
    mirisdr_tune_result_t tr;
    mirisdr_get_tune(g_dev, 0, &tc, NULL);
    tc.frequency        = 137900000;
    tc.if_freq          = 1620000;
    tc.low_if_auto      = 1;               // LO 自动置于目标上方 1.62 MHz
    tc.bandwidth        = 0;               // 驱动自动选最窄不裁剪带宽的滤波器
    tc.gain.mode        = MIRISDR_GAIN_TOTAL;
    tc.gain.total       = 95;
    tc.frontend.antenna = MIRISDR_ANTENNA_A;
    tc.frontend.notch   = MIRISDR_NOTCH_FM;
    tc.frontend.attenuator = 0;
    if (mirisdr_tune(g_dev, 0, &tc, &tr) < 0) return 1;

    // 2. 配置流：开启驱动内置 baseband，直接输出 810 kSPS complex float32（免 NCO/重采样）
    mirisdr_stream_config_t sc;
    mirisdr_stream_result_t sr;
    mirisdr_get_stream(g_dev, &sc, NULL);
    sc.transfer = "BULK";
    sc.baseband = 1;                       // 输出 0 Hz 为中心的 float32 I/Q，自动开启 gap_fill
    sc.rate     = 810000;                  // 6.48 MSPS / 8 -> 零 NCO & 零重采样最低 CPU
    if (mirisdr_set_stream(g_dev, &sc, &sr) < 0) return 1;

    printf("Running: out=%u SPS (ADC=%u SPS, %s, %d-bit) | LO=%u Hz | BW=%u Hz\n",
           sr.rate, sr.adc_rate, sr.format, sr.bits, tr.lo, tr.bandwidth);

    mirisdr_read_async(g_dev, on_iq, NULL, 0, 0);
    mirisdr_close(g_dev);
    return 0;
}
```

---

### 模板 6：EMC 预测试扫频与整改前后差值对比骨架

结合本硬件特性，做 `150 kHz–30 MHz`（传导）或 `30 MHz–1 GHz`（辐射近场）摸底时，必须**锁定步进衰减器、增益、模拟滤波器带宽完全一致**，仅比较相对差值 `ΔdB = After - Before`：

```python
import numpy as np
from scipy import signal
from mirisdr_wrapper import MiriSDRDevice

def emc_sweep(sdr, start_hz, stop_hz, step_hz=1_400_000, fs=2_000_000, nfft=4096,
              gain_db=30, antenna="C", avg_dwell_s=0.15):
    """固定增益与 1.536 MHz 带宽扫频，返回 (freqs_hz, avg_db, maxhold_db)。"""
    sdr.configure(freq_hz=start_hz + step_hz // 2, sample_rate_hz=fs, bw_hz=1_536_000,
                  gain_db=gain_db, antenna=antenna)
    centers = np.arange(start_hz + step_hz // 2, stop_hz + step_hz // 2, step_hz, dtype=np.int64)
    half = step_hz / 2.0
    all_f, all_avg, all_pk = [], [], []

    for fc in centers:
        sdr.set_frequency(int(fc))
        iq, lost = sdr.capture_async(int(fs * avg_dwell_s), discard_samples=32768)
        if float(np.max(np.abs(iq))) > 0.85:
            raise RuntimeError(f"过载告警 @ {fc/1e6:.2f} MHz！请增加衰减器或降低 gain_db 后重测")
        iq = iq - np.mean(iq)
        # 分帧计算 Average 与 Peak (Max-Hold)
        n_frames = len(iq) // nfft
        frames = iq[: n_frames * nfft].reshape(n_frames, nfft)
        win = np.hanning(nfft).astype(np.float32)
        spec = np.fft.fftshift(np.fft.fft(frames * win, axis=1), axes=1)
        pwr = (spec.real ** 2 + spec.imag ** 2) / (nfft ** 2)
        f = np.fft.fftshift(np.fft.fftfreq(nfft, d=1.0 / fs))

        # 抹除零中频 DC
        dc = np.abs(f) < 12e3
        avg_p = np.mean(pwr, axis=0)
        pk_p = np.max(pwr, axis=0)
        avg_p[dc] = np.interp(f[dc], f[~dc], avg_p[~dc])
        pk_p[dc] = np.interp(f[dc], f[~dc], pk_p[~dc])

        keep = (f >= -half) & (f < half)
        all_f.append(fc + f[keep])
        all_avg.append(10.0 * np.log10(np.maximum(avg_p[keep], 1e-18)))
        all_pk.append(10.0 * np.log10(np.maximum(pk_p[keep], 1e-18)))

    return np.concatenate(all_f), np.concatenate(all_avg), np.concatenate(all_pk)
```

---

## 7. 实测提炼的 DSP 工程模式（避坑指南）

以下是 `E:\SDR` 各实战脚本中已经验证有效的核心算法模式，新任务可直接复用：

1. **双指标自动静噪（`airband_monitor.py:BandMonitorState`）**  
   - **痛点**：室内存在固定时钟杂散（如 `120.000 MHz`）且宽带底噪会随时间漂移，单门限极易误触发。
   - **解法**：同时计算 `local_snr = ch_db - medfilt(ch_db, ±350 kHz)`（抗底噪漂移）和 `delta_base = ch_db - static_baseline_db`（屏蔽固定杂散），取 **`eff_snr = min(local_snr, delta_base)`**；开启需连续命中 2 帧（~88 ms），跌破关闭门限立即 `audio_out.flush()` 实现零尾音沙沙声；若载波调制深度 `mod_index < 0.035` 持续 >8 秒则判定为未调制干扰并自动屏蔽。
2. **宽带 FM 抗单频杂散选台（`scan_and_demod_fm.py:score_fm_wideband`）**  
   - 用 `80 kHz` 滚动中值滤波（`signal.medfilt`）平滑 PSD，单 bin 时钟杂散（如 `96.0 MHz`）会被完全滤除，而 `~150 kHz` 宽的真实 WBFM 广播包络得以完整保留。
3. **短波弱信号 WEFAX 解调（`wefax_decode.py:decode_wefax_image`）**  
   - **痛点**：短波电离层衰落（QSB）下，普通 FM 鉴频器（`np.angle(z[1:]*conj(z[:-1]))`）会产生大量黑白“雪花噪点”（FM Click Noise）。
   - **解法**：改用**双带通匹配包络检波**——分别将 `+400 Hz`（白）与 `-400 Hz`（黑）搬移到 0 Hz 并过 240 Hz FIR 低通，灰度归一化公式 `(ew - eb) / (ew + eb + 1e-9)`；随后在 `±50 ppm` 内网格搜索最小垂直梯度行长，实测精准测出本机晶振偏差 `+2.5 ppm`。
4. **短波抗邻频干扰（`sw_radio.py:LiveSWDemodulator`）**  
   - 当 AM 广播一侧存在强邻频干扰或室内开关电源梳状噪点（实测室内间隔 ~`1.984 kHz`）时，利用复数解析带通滤波器 `usb_taps` / `lsb_taps = conj(usb_taps)` 切到干净一侧做单边带解调（ECSS 近似效果），可清晰度倍增。
5. **零依赖 Windows 实时音频（`WindowsAudioOut`）**  
   - 通过 `ctypes.WinDLL("winmm")` 维护 8 个异步 `WAVEHDR` 环形缓冲，队列满时丢弃最旧块防延迟累积，`flush()` 可瞬间清空静音。

---

## 8. 故障排查手册 (Troubleshooting Runbook)

| 现象 / 报错 | 根因分析 | 解决步骤 |
|---|---|---|
| `sdrplay_api_FailedVerification5` (Error 22) | 误用了官方 `sdrplay_api.dll` / `sdrplay_wrapper.py` | 改用 `mirisdr_wrapper.py` + `E:\SDR\bin\mirisdr.dll` |
| `SDRNotFoundError: 未检测到设备` | USB 未插紧、线缆仅供电无数据、或未装 WinUSB | 检查设备管理器 `VID_1DF7&PID_3030`，用 Zadig 绑定 `WinUSB` |
| `SDROpenError` (`-1` / `LIBUSB_ERROR_ACCESS`) | 另一个 Python 窗口、SDRuno 或 `SDRplay API Service` 占用了设备 | 关闭占用进程、停止 SDRplay 后台服务，必要时重插 USB |
| `SDRDriverError` (`OSError: [WinError 193]`) | 32-bit Python 加载了 64-bit DLL，或缺少 `libusb-1.0.dll` | 确认 `python -c "import struct; print(struct.calcsize('P')*8)"` 为 `64`；确保 `bin\mirisdr.dll` 与 `libusb-1.0.dll` 同目录 |
| `lost > 0`（USB 丢包 / 音频卡顿） | 回调里做了重计算、CPU 过载、接了无源 USB Hub 或采样率过高 | 1. 严格把 DSP 移出 USB 回调；2. 直连主板 USB 口；3. 优先使用 `2 MSPS` 或 `6 MSPS`；4. 若需保时间轴开启 `mirisdr_set_gap_fill(dev, 1)` |
| 频谱正中心出现巨大尖峰 | Zero-IF 模式固有的 DC 偏移与本振泄漏 | 接收窄带信号时 LO 偏置 `200~250 kHz`；或改用 C API `if_freq=1620000` + `baseband=1` |
| 全频段底噪抬升 / 出现虚假镜像台 | ADC 削波过载（`max(|IQ|) > 0.90`）或强本地 FM 台互调 | 降低 `gain_db`；在 VHF 航空波段开启 `sdr.set_notch(1)`；强场下调用 `mirisdr_set_attenuator()` |
| 短波全频段规律梳状竖线（约 1.984 kHz 间隔） | 室内电脑电源适配器/显示器开关电源近场耦合 | 换用笔记本电池供电、将天线（如 YouLoop/MLA-30+ 磁环或长线）拉至窗外远离主机 |
| 运行异步流时 Python 莫名闪退 (Access Violation) | `@ffi.callback` 局部函数被垃圾回收，或关闭前未等 USB 线程退出 | 将回调对象保存在外层作用域/实例属性中，并在 `finally` 中严格执行 `stop_ev.set()` -> `cancel_async` -> `thread.join()` |

---

## 9. 现有工具命令行速查

```powershell
# 1. VHF 航空频段 800+ 信道宽带并行守候（静噪播音 + 自动录 WAV 到 E:\SDR\airband_recordings\）
python E:\SDR\airband_monitor.py
python E:\SDR\airband_monitor.py --lock 126.5 --squelch 10.5 --antenna C

# 2. 短波 / 中波交互式实时收音机（支持 AM/USB/LSB 切换、东亚预设、录音）
python E:\SDR\sw_radio.py --freq 6190 --antenna C --gain 55
python E:\SDR\sw_radio.py --scan

# 3. 短波气象传真 (HF WEFAX) 接收与解码（东京气象厅 JMH 7795 kHz，完整一幅约 11 分钟）
python E:\SDR\wefax_decode.py --freq 7795.0 --duration 660 --gain 55 --out E:\SDR\jmh_full.png
# 从已录基带离线重调解码参数：
python E:\SDR\wefax_decode.py --from-npy E:\SDR\wefax_bb8k.npy --out E:\SDR\jmh_redecode.png

# 4. 本地 FM 广播扫描出图 + 自动解调最强台 5 秒音频
python E:\SDR\scan_and_demod_fm.py

# 5. 天线 ANT C 快速健康巡检
python E:\SDR\probe_ant_c.py
```

---

## 10. 后续推荐演进方向（Backlog）

1. **完善 `mirisdr_wrapper.py`**：将第 6 节模板 4 的 `set_attenuator`、`set_bias_t`、`set_direct_sampling`、`set_gap_fill` 及 `mirisdr_tune`/`mirisdr_set_stream`（Low-IF + `baseband=1`）正式并入主封装库。
2. **EMC 摸底与整改对比工具**：基于模板 6 实现 `150 kHz–30 MHz` / `30 MHz–1 GHz` 自动化扫频、JSON/NPZ 基线存档与“整改前 vs 整改后”差值曲线出图。
3. **137.9 MHz 极轨气象卫星（Meteor-M2-3 / M2-4 LRPT）**：制作 53.4 cm 120° V 型偶极子天线，录制 2 MSPS I/Q（`ANT A`, `notch=1`）交由 SatDump 解码高清彩色云图。
4. **1090 MHz ADS-B 航班追踪**：基于 `2 MSPS` 或 `6 MSPS` 异步流实现 Mode-S 前导码检测与实时解码。
5. **1692.14 MHz 静止气象卫星（韩国 GK-2A LRIT）**：使用 `ANT B` 开启 Bias-T 驱动 1.7 GHz SAW+LNA 与栅格抛物面天线。
