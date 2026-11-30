# 广州杰至 RSPdx SDR 开源自研代码探索记录

> 记录时间：2026-11-30  
> 工作目录：`E:\SDR`

---

## 1. 硬件识别与底层驱动结论

* **设备型号**：广州杰至工作室 RSPdx 兼容版（Mirics `MSi001 + MSi2500` 架构）
* **USB 标识**：`USB\VID_1DF7&PID_3030`（序列号 `1911A00042`），系统已挂 `WinUSB` 驱动
* **官方 API 测试结论**：本机原有 `D:\Program Files\SDRplay\API\x64\sdrplay_api.dll` (v3.14) 在 `SelectDevice` 时直接触发官方反克隆校验报错 `sdrplay_api_FailedVerification5`（错误码 22），**不可用**。
* **纯开源方案（已完全跑通，零 SDRplay 依赖）**：
  * 拉取并基于 VS2022 编译了原生支持 RSPdx 的开源驱动 **`BertoldVdb/libmirisdr-6`**（自动加载开源固件 `msi2500-pps`，直接走 `libusb-1.0` / WinUSB）。
  * 核心产物：
    * `E:\SDR\bin\mirisdr.dll` + `E:\SDR\bin\libusb-1.0.dll`（复现编译脚本：`E:\SDR\build_mirisdr.bat`）
    * Python CFFI 封装：`E:\SDR\mirisdr_wrapper.py`（支持同步/异步零丢包采集、调频、增益、FM 陷波、天线 A/B/C 切换）
* **三路天线口实测匹配正常**：
  * `antenna="A"`：SMA 口 A（1 kHz – 2 GHz）
  * `antenna="B"`：SMA 口 B（1 kHz – 2 GHz，支持软件 Bias-T 偏置馈电）
  * `antenna="C"`：BNC 口 C（1 kHz – 200 MHz，偏中波/短波低频接收）

### 内部增益与射频前端结构
1. **最前端步进衰减器（Pads）**：0 ~ 36 dB（3 dB 步进）
2. **板载独立高频前置放大器（Pre-amp）**：≥ 30 MHz 约 +25 dB；≤ 2 MHz 直采通路约 +32 dB
3. **MSi001 芯片内三级增益**：片内 LNA（VHF ~24 dB / UHF ~7 dB / L 波段 ~4 dB）+ Mixer（19 dB）+ Baseband（0~59 dB）
4. **内置滤波**：10+ 组多波段预选带通滤波器 + FM / MW / DAB 陷波器（`libmirisdr-6` 调总增益时自动优先开启前级高放以获得最低底噪）

---

## 2. 已跑通的 4 项实测功能与成果

### ① 本地 FM 广播扫描与纯 Python WBFM 解调
* **脚本**：`E:\SDR\scan_and_demod_fm.py`
* **实测（ANT A + 室内随便一段电线）**：
  * 2 MSPS / 14-bit (`252_S16`)，扫出本地多个 FM 台（87.9 / 89.9 / 93.4 / 99.0 / 101.7 / 103.7 / 105.7 / 107.7 MHz），频谱图保存为 `E:\SDR\fm_spectrum.png`。
  * 自动锁定 **107.7 MHz** 异步采集 5 秒（10,000,000 点，**`lost=0`**），纯 NumPy/SciPy 解调输出清晰人声歌曲：`E:\SDR\fm_capture.wav`。

### ② 航空 VHF（118.55 – 137.00 MHz）宽带并行守候 + 自动静噪 + 声卡实时播音
* **脚本**：`E:\SDR\airband_monitor.py`（纯内置 `winmm.dll` 声卡输出，无需额外安装音频库）
* **核心机制**：
  * 6 MSPS / 6 MHz 宽带巡检 4 段，并行监控 **800+ 个 25 kHz 航空信道**，开启 FM 陷波器。
  * **双指标自动静噪**：同时比较“实时邻近 ±350 kHz 底噪”和“静态杂散基线”，自动屏蔽 `120.000 MHz` 等时钟杂散；载波跌破关闭门限立即静音清空音频队列（消除尾音沙沙声）；卡住无语音调制的持续干扰 8 秒后自动屏蔽。
* **实测（ANT C + 室内短线）**：成功实时截获 **126.050 / 126.650 / 125.400 MHz**（峰值达 **+32 dB SNR**）的清晰进近塔台与机长通话，音频自动保存在 `E:\SDR\airband_recordings\`（如 `235853_126.650MHz_snr32dB.wav`）。
* **手动运行命令**：
  ```powershell
  python E:\SDR\airband_monitor.py
  # 可选参数：--lock 126.5（死守单段6MHz） --squelch 10.5 --antenna C
  # 终端快捷键：[+]提高门限  [-]降低门限  [m]屏蔽当前频点  [r]重校底噪  [q]退出
  ```

### ③ 短波气象传真（HF WEFAX）接收与纯 Python 解码
* **脚本**：`E:\SDR\wefax_decode.py`、`E:\SDR\wefax_waterfall.py`、`E:\SDR\probe_wefax.py`
* **实测（ANT C + 室内短线，北京时间 00:22 / 16:22 UTC）**：
  * 语谱诊断图 `E:\SDR\wefax_waterfall.png` 发现室内存在间隔约 **1.984 kHz** 的开关电源梳状干扰（压住了首尔 HLL2 `5857.5 / 7433.5 kHz`）。
  * **日本东京气象厅 JMH `7795.0 kHz`** 刚好落在干扰缝隙中，成功录制 90 秒（179 行）并纯 Python 解码出 `E:\SDR\jmh_7795_chart.png`（及匹配滤波版 `E:\SDR\jmh_7795_clean.png`），清晰可见日本气象厅矩形图例框、等值线、黑色页边距，自动斜率校正精准测得 `+2.5 ppm`。
* **收完整一整幅图命令**（建议长线拉到窗外，单幅约 10–11 分钟）：
  ```powershell
  python E:\SDR\wefax_decode.py --freq 7795.0 --duration 660 --gain 55 --out E:\SDR\jmh_full.png
  ```

### ④ 短波国际广播（NHK / 澳洲）实测与现状
* **脚本**：`E:\SDR\scan_sw_nhk.py`
* **现状结论**：
  * **澳洲官方 ABC Radio Australia**：已于 2017 年 1 月永久关闭短波发射台；大洋洲替代台为 **RNZ Pacific（新西兰）**（9700 / 11725 / 13755 kHz）和 **Reach Beyond Australia**（西澳库努纳拉）。
  * **日本 NHK World-Japan（茨城八俣 300 kW）**：华东极易收到；黄金时段为**北京时间 18:00–23:00**（6 / 7 / 9 MHz 对东亚定向波束）；白天至 23:00 还可收日本国内短波 **Radio Nikkei 1（6055 kHz）**。
  * 凌晨 00:38 实测扫到 `9870 kHz`（NHK 日语 +8.2 dB）、`11725 kHz`（+9.5 dB）、`6190 kHz`（+21.8 dB，`E:\SDR\sw_nhk_capture.wav`）。

---

## 3. 气象卫星云图（2026 年最新现状）

* **已退役**：经典 **NOAA-15 / 18 / 19（137 MHz 模拟 APT）** 已于 2025 年 6–8 月全部退役停播。
* **目前可收的 3 条路线**：
  1. **137.9 MHz 极轨数字高清彩色云图（俄罗斯 Meteor-M2-3 / M2-4，LRPT 72 kbps OQPSK）**：RSPdx 内置高放足够，需两根 **53.4 cm** 导线折 120° V 型偶极天线放阳台/开阔处，录 I/Q 后用 **SatDump** 解码。
  2. **1692.14 MHz 静止气象卫星（韩国 GK-2A，LRIT）**：东经 128.2° 24 小时播发东亚全圆盘高清云图；需 60–80 cm 栅格天线 + 1.7 GHz SAW+LNA（可用 ANT B Bias-T 供电）。
  3. **短波 HF WEFAX（东京 JMH `3622.5 / 7795.0 / 13988.5 kHz`）**：已用现有线和纯 Python 跑通。

---

## 4. 硬件定位对比与 EMC 摸底潜力

### 与 Zynq-7020 + AD9363 开发板对比
* **RSPdx 优势**：1 kHz–2 GHz 全覆盖（原生强短波）、14-bit ADC、机身自带 10+ 组预选带通滤波器与陷波器，**1 GHz 以下开箱直接接天线听现实信号，抗干扰能力明显优于裸前端开发板**。
* **Zynq-7020 + AD9363 优势**：可发射（全双工）、覆盖 70 MHz–6 GHz（高频优势）、20–56 MHz 大带宽、双通道相干测向/MIMO、片上 ARM+FPGA 硬实时处理。
* **当前性能瓶颈**：RSPdx 在消费级 2 GHz 以下接收机中已接近“甜点天花板”，**当前 95% 的瓶颈在于室内短线天线和周边开关电源干扰**（短波配窗边小磁环天线如 YouLoop/MLA-30+ 提升巨大）。

### 用作 EMC 预测试（Pre-compliance）与近场定位
* **适用范围**：非常适合 **150 kHz–30 MHz 传导摸底**（配高频电流卡钳或 LISN）和 **30 MHz–1 GHz 辐射近场定位**（配绝缘 H/E 近场探头），用 Python 做“整改前 vs 整改后”差值曲线和谐波追踪非常顺手。
* **局限**：无出厂绝对 dBm/dBµV 校准（适合相对对比）；Peak/AVG 检波（摸底压低 Peak 即可保证暗室 QP 同步下降）。
* **⚠️ 安全红线**：天线口安全输入 ≤ **0 dBm**，严禁裸金属触碰带电板子；接 LISN 必须串联**瞬态限幅器 + 10~20 dB 衰减器**；测未知强源前先拉高前端衰减器、调低增益；测低频时建议笔记本拔电源用电池供电以隔离电脑开关电源噪声。

---

## 5. 后续待继续折腾的方向（备选）
* [ ] 写一个 **EMC 摸底扫频与整改前后差值对比工具**（150 kHz–30 MHz / 30 MHz–1 GHz）
* [ ] 写一个 **交互式短波 AM/SSB 实时收音机**（输入频点声卡直接出声，傍晚试听 NHK / Radio Nikkei）
* [ ] 窗外拉长线录一幅完整的 **JMH 7795 kHz** 11 分钟清晰天气图
* [ ] 折一副 53.4 cm V 型天线挑战 **Meteor-M2-3/M2-4（137.9 MHz）** 太空直收高清彩色云图
* [ ] 试收 **1090 MHz 飞机 ADS-B** 实时解码航班位置
