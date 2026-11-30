---
name: rspdx-sdr
description: >-
  Hardware specs, open-source libmirisdr-6 driver rules, Python CFFI wrapper APIs,
  real-time DSP recipes, and troubleshooting runbook for the Guangzhou Jiezhi RSPdx
  compatible SDR (VID 1DF7, PID 3030). Use this skill whenever the user asks to
  capture IQ samples, demodulate RF signals (FM, VHF airband AM, HF SW AM/USB/LSB,
  HF WEFAX, ADS-B, weather satellites), perform EMC pre-compliance sweeps, extend
  mirisdr_wrapper.py, or debug RSPdx / MiriSDR USB and DSP issues.
---

# Guangzhou Jiezhi RSPdx SDR Engineering Skill

## Critical Invariants (Must Follow)

1. **Never use official `sdrplay_api.dll` or `sdrplay_wrapper.py`** — official SDRplay API v3.14 fails on `SelectDevice` with `sdrplay_api_FailedVerification5` (error code `22`). Always use the pure open-source `libmirisdr-6` stack (`mirisdr_wrapper.py` + `bin/mirisdr.dll` + `bin/libusb-1.0.dll`).
2. **Windows Driver Requirement** — `VID_1DF7&PID_3030` must be bound to **WinUSB** (via Zadig if needed). Stop any `SDRplay API Service` or competing terminal process to prevent `SDROpenError` (`LIBUSB_ERROR_ACCESS`).
3. **RF Input Safety Red Line (`≤ 0 dBm`)** — Never touch live circuits directly. For LISN / EMC measurements, always insert an external transient limiter + 10–20 dB attenuator and start with low gain / high onboard step attenuator.
4. **Bias-T Only on `ANT B`** — Never enable `mirisdr_set_bias(dev, 1)` when a DC-shorted passive antenna is connected to `ANT B`.
5. **Offset Tuning Under Zero-IF** — Default `configure()` runs Zero-IF (`if_freq = 0`), which has a DC/LO spike at 0 Hz. Always offset-tune the LO by `200–250 kHz` for narrowband reception (HF, AM, SSB, WEFAX, WBFM) and shift back digitally with a continuous-phase NCO.
6. **Async Callback Safety** — Keep `mirisdr_read_async` callbacks non-blocking (copy bytes to a `queue.Queue` only), retain a strong Python reference to the `@ffi.callback` object until the USB thread joins, and never call control functions from inside the callback.

## Quick Hardware & Parameter Reference

- **Chipset**: `MSi001` tuner + `MSi2500` dual 14-bit ADC/USB 2.0 + `MCP23S18` SPI front-end expander (`1 kHz – 2 GHz`, measured crystal offset `+2.5 ppm`).
- **Antenna Ports**:
  - `A` (`0`, SMA): `1 kHz – 2 GHz` (FM, VHF/UHF, 137.9 MHz LRPT, 1090 MHz ADS-B)
  - `B` (`1`, SMA): `1 kHz – 2 GHz` (**Bias-T capable**)
  - `C` (`2`, BNC): `1 kHz – 200 MHz` (recommended for MW, HF SW, WEFAX, VHF Airband)
- **Switchable Notch Bitmask (`sdr.set_notch(mask)`)**: `0x00` off, `0x01` FM (85–100 MHz, **enable for VHF Airband**), `0x02` DAB (165–230 MHz), `0x04` MW (0.4–1.6 MHz).
- **Recommended Band Settings**:
  - **HF / WEFAX (3–30 MHz)**: `ANT C`, `fs=2e6`, `bw=1.536e6`, `gain=45..65 dB`, `notch=0`
  - **WBFM (87.5–108 MHz)**: `ANT A`, `fs=2e6`, `bw=1.536e6`, `gain=85..105 dB` (check `max(|IQ|) < 0.90`), `notch=0`
  - **VHF Airband (118–137 MHz)**: `ANT C/A`, `fs=6e6`, `bw=6e6`, `gain=95..105 dB`, `notch=1`
- **ADC Sweet Spot**: `≤ 6.0 MSPS` gives 14-bit (`252_S16`, zero drop verified); `≤ 7.5 MSPS` stays within optimal 15 MHz ADC clock. Note that wide analog filters (`5/6/7/8 MHz`) have `8.0–12.2 dB` higher insertion loss than `1.536 MHz` (not reflected in `get_gain()`), so lock bandwidth during comparative/EMC sweeps.

## Standard Workflow for Writing New SDR Scripts

1. Import `MiriSDRDevice` (and structured exceptions) from `mirisdr_wrapper.py` and always use `with MiriSDRDevice() as sdr:`.
2. For snapshot analysis: call `sdr.capture_async(num_samples, discard_samples=65536)`, verify `lost == 0` and `max(abs(iq)) < 0.90`.
3. For real-time streaming: use the producer/consumer pattern (USB thread -> `bytearray` exact-frame slicer -> `queue.Queue` -> stateful `lfilter(..., zi=...)` & continuous-phase NCO), dropping the first 2 warmup chunks.
4. For advanced front-end controls already exported by `bin/mirisdr.dll` (step attenuator `0–36 dB`, `ANT B` Bias-T, `≤ 2 MHz` direct sampling, `gap_fill`, or native C Low-IF `baseband=1` streaming), consult the full manual in [SDR_ENGINEER_HANDOFF.md](../../../SDR_ENGINEER_HANDOFF.md).

## Verification Smoke Test

Run this command (from the repository root) to verify USB connectivity, driver loading, and zero packet loss:

```powershell
python -c "import numpy as np; from mirisdr_wrapper import MiriSDRDevice; sdr=MiriSDRDevice(); info=sdr.open(0); cfg=sdr.configure(100e6, 2_000_000, 1_536_000, 80, 'A'); iq, lost=sdr.capture_async(200_000); print(info, cfg, iq.shape, 'max|IQ|=', round(float(np.max(np.abs(iq))), 4), 'lost=', lost); sdr.close()"
```

Expected: `lost= 0` and `max|IQ|` between `0.01` and `0.85`.

## Detailed Reference

- Full Engineer Handoff Manual (RF signal-chain diagrams, full CFFI/C API definitions, copy-pasteable production code templates, DSP patterns, troubleshooting runbook): [SDR_ENGINEER_HANDOFF.md](../../../SDR_ENGINEER_HANDOFF.md)
- Historical field notes & test findings: [SDR_Exploration_Notes.md](../../../SDR_Exploration_Notes.md)
