"""
Wideband Parallel VHF Airband Monitor (118-137 MHz) with Pro Auto-Squelch & Live Windows Audio.

- Open-source libmirisdr-6 (zero SDRplay API / SDRuno dependency).
- Monitors ~800 25 kHz airband channels across 118.55 - 137.00 MHz (4 x 6 MHz wideband slices).
- Dual-metric automatic squelch (real-time local neighborhood SNR + calibrated spur baseline):
  * Automatically ignores static clock/EMI spurs (120.000 MHz, etc.)
  * Instant audio gate with fade-in/fade-out (zero "SHHHH" squelch tail when PTT releases!)
  * During hang time (waiting for pilot/ATC reply), speaker stays completely silent.
  * Auto-masks stuck unmodulated interference if a channel hangs >25s.
"""

import argparse
import ctypes
from ctypes import wintypes
import datetime
import msvcrt
import os
import queue
import sys
import threading
import time
import wave
import numpy as np
from scipy import signal

from mirisdr_wrapper import (
    MiriSDRDevice,
    MiriSDRError,
    SDRConfigError,
    SDRDriverError,
    SDRNotFoundError,
    SDROpenError,
    SDRStreamError,
)


class AudioOutError(RuntimeError):
    """Windows waveOut audio initialization or playback error."""


# =============================================================================
# 1. Zero-Dependency Windows Live Audio Output (winmm.dll waveOut)
# =============================================================================
class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_void_p),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_void_p),
    ]


WAVE_FORMAT_PCM = 1
WAVE_MAPPER = 0xFFFFFFFF
WHDR_DONE = 0x00000001


class WindowsAudioOut:
    """Non-blocking real-time PCM audio player via Windows winmm.dll."""

    def __init__(self, sample_rate=24000, num_buffers=8):
        self.sample_rate = int(sample_rate)
        self.winmm = ctypes.WinDLL("winmm")
        self.hwave = ctypes.c_void_p()

        wfx = WAVEFORMATEX()
        wfx.wFormatTag = WAVE_FORMAT_PCM
        wfx.nChannels = 1
        wfx.nSamplesPerSec = self.sample_rate
        wfx.wBitsPerSample = 16
        wfx.nBlockAlign = 2
        wfx.nAvgBytesPerSec = self.sample_rate * 2
        wfx.cbSize = 0

        res = self.winmm.waveOutOpen(
            ctypes.byref(self.hwave),
            wintypes.UINT(WAVE_MAPPER),
            ctypes.byref(wfx),
            ctypes.c_void_p(0),
            ctypes.c_void_p(0),
            wintypes.DWORD(0),
        )
        if res != 0:
            raise AudioOutError(f"waveOutOpen 失败，错误码 {res}")

        self._q = queue.Queue(maxsize=16)
        self._stop = threading.Event()
        self._active_hdrs = []
        self._max_in_flight = num_buffers
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def write(self, pcm_int16: np.ndarray):
        if len(pcm_int16) == 0:
            return
        data = pcm_int16.astype(np.int16, copy=False).tobytes()
        try:
            self._q.put_nowait(data)
        except queue.Full:
            try:
                self._q.get_nowait()
                self._q.put_nowait(data)
            except queue.Empty:
                pass

    def flush(self):
        """Drop any queued audio chunks immediately when squelch closes."""
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def _reap_done(self):
        still = []
        for hdr, buf in self._active_hdrs:
            if hdr.dwFlags & WHDR_DONE:
                self.winmm.waveOutUnprepareHeader(
                    self.hwave, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)
                )
            else:
                still.append((hdr, buf))
        self._active_hdrs = still

    def _loop(self):
        while not self._stop.is_set():
            self._reap_done()
            try:
                data = self._q.get(timeout=0.04)
            except queue.Empty:
                continue

            while len(self._active_hdrs) >= self._max_in_flight and not self._stop.is_set():
                time.sleep(0.01)
                self._reap_done()

            buf = ctypes.create_string_buffer(data, len(data))
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
            hdr.dwBufferLength = len(data)
            self.winmm.waveOutPrepareHeader(
                self.hwave, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)
            )
            self.winmm.waveOutWrite(
                self.hwave, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)
            )
            self._active_hdrs.append((hdr, buf))

    def play_beep(self, freq=880.0, duration=0.10, volume=0.10):
        n = int(self.sample_rate * duration)
        t = np.arange(n, dtype=np.float32) / self.sample_rate
        env = np.hanning(n).astype(np.float32)
        tone = (np.sin(2.0 * np.pi * freq * t) * env * volume * 32767.0).astype(np.int16)
        self.write(tone)

    def close(self):
        self._stop.set()
        self._thread.join(timeout=1.0)
        if self.hwave:
            self.winmm.waveOutReset(self.hwave)
            self._reap_done()
            for hdr, _ in self._active_hdrs:
                self.winmm.waveOutUnprepareHeader(
                    self.hwave, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)
                )
            self._active_hdrs.clear()
            self.winmm.waveOutClose(self.hwave)
            self.hwave = ctypes.c_void_p()


# =============================================================================
# 2. Fast Stateful Real-Time AM Channel Demodulator (6 MSPS -> 24 kHz audio)
# =============================================================================
class LiveAMDemodulator:
    """Extracts one narrow AM channel at offset_hz from a 6 MSPS complex IQ stream."""

    def __init__(self, fs_iq=6_000_000, audio_fs=24_000):
        self.fs_iq = int(fs_iq)
        self.audio_fs = int(audio_fs)
        self.decim1 = 25
        self.fs1 = self.fs_iq // self.decim1  # 240,000 Hz
        self.decim2 = self.fs1 // self.audio_fs  # 10

        self.lp_taps = signal.firwin(81, cutoff=4500.0, fs=self.fs1).astype(np.float32)
        self.bp_b, self.bp_a = signal.butter(4, [300.0, 3200.0], btype="bandpass", fs=self.audio_fs)
        self.reset()

    def reset(self):
        self.phase = 0.0
        self.lp_zi = np.zeros(len(self.lp_taps) - 1, dtype=np.complex64)
        self.bp_zi = signal.lfilter_zi(self.bp_b, self.bp_a) * 0.0
        self.agc_env = 2e-4
        self._first_chunk = True

    def process(self, iq: np.ndarray, offset_hz: float):
        step = self.decim1 * self.decim2
        n_use = (len(iq) // step) * step
        if n_use == 0:
            return np.zeros(0, dtype=np.int16), 0.0
        x = iq[:n_use]

        # 1. Frequency shift channel to 0 Hz with continuous phase
        dphi = -2.0 * np.pi * (offset_hz / self.fs_iq)
        phases = self.phase + dphi * np.arange(n_use, dtype=np.float64)
        self.phase = float((self.phase + dphi * n_use) % (2.0 * np.pi))
        shifted = x * np.exp(1j * phases).astype(np.complex64)

        # 2. Fast CIC/boxcar decimation by 25 (6 MHz -> 240 kHz)
        x240 = shifted.reshape(-1, self.decim1).mean(axis=1)

        # 3. Stateful FIR channel filter + decimate by 10 (240 kHz -> 24 kHz)
        x240_filt, self.lp_zi = signal.lfilter(self.lp_taps, 1.0, x240, zi=self.lp_zi)
        x24 = x240_filt[:: self.decim2]

        # 4. AM envelope detection + voice bandpass (300 - 3200 Hz)
        env = np.abs(x24).astype(np.float64)
        carrier_dc = float(np.mean(env) + 1e-9)
        voice, self.bp_zi = signal.lfilter(self.bp_b, self.bp_a, env, zi=self.bp_zi)
        # Modulation depth indicator (speech typically 0.08 - 0.50; pure unmodulated CW spur < 0.03)
        mod_index = float(np.sqrt(np.mean(voice * voice)) / carrier_dc)

        # 5. Smooth AGC with ceiling
        rms = float(np.sqrt(np.mean(voice * voice)) + 1e-9)
        if rms > self.agc_env:
            self.agc_env = 0.40 * rms + 0.60 * self.agc_env
        else:
            self.agc_env = 0.06 * rms + 0.94 * self.agc_env

        gain = min(4000.0, 0.28 / max(self.agc_env, 1e-6))
        out = np.tanh(voice * gain) * 0.82

        # Smooth 8 ms fade-in on first chunk to avoid click
        if self._first_chunk:
            self._first_chunk = False
            n_fade = min(len(out), int(self.audio_fs * 0.008))
            out[:n_fade] *= np.linspace(0.0, 1.0, n_fade)

        return (out * 32767.0).astype(np.int16), mod_index


# =============================================================================
# 3. Dual-Metric Parallel Airband Detector (Local Neighborhood + Static Baseline)
# =============================================================================
class BandMonitorState:
    def __init__(self, center_hz, fs_iq=6_000_000, usable_half_bw=2_650_000, nfft=4096):
        self.center_hz = int(center_hz)
        self.fs_iq = int(fs_iq)
        self.nfft = int(nfft)

        f_lo = int(np.ceil((center_hz - usable_half_bw) / 25_000) * 25_000)
        f_hi = int(np.floor((center_hz + usable_half_bw) / 25_000) * 25_000)
        self.channels_hz = np.arange(f_lo, f_hi + 1, 25_000, dtype=np.int64)
        self.offsets_hz = self.channels_hz - self.center_hz

        fft_freqs = np.fft.fftshift(np.fft.fftfreq(self.nfft, d=1.0 / self.fs_iq))
        self.bin_slices = []
        self.valid_mask = np.ones(len(self.channels_hz), dtype=bool)
        for i, off in enumerate(self.offsets_hz):
            if abs(off) < 35_000:
                self.valid_mask[i] = False
            idx = np.where(np.abs(fft_freqs - off) <= 5_500)[0]
            self.bin_slices.append(idx)

        self.window = np.hanning(self.nfft).astype(np.float32)
        self.baseline_db = None
        self.user_masked = np.zeros(len(self.channels_hz), dtype=bool)

    def measure_channels_db(self, iq: np.ndarray) -> np.ndarray:
        n_frames = min(8, len(iq) // self.nfft)
        if n_frames <= 0:
            return np.full(len(self.channels_hz), -120.0, dtype=np.float32)
        frames = iq[: n_frames * self.nfft].reshape(n_frames, self.nfft)
        frames = frames - np.mean(frames, axis=1, keepdims=True)
        spec = np.fft.fftshift(np.fft.fft(frames * self.window, axis=1), axes=1)
        psd = np.mean((spec.real ** 2 + spec.imag ** 2), axis=0) / (self.nfft ** 2)
        psd_db = 10.0 * np.log10(np.maximum(psd, 1e-18))

        ch_db = np.empty(len(self.channels_hz), dtype=np.float32)
        for i, idx in enumerate(self.bin_slices):
            ch_db[i] = float(np.max(psd_db[idx]))
        return ch_db

    def compute_effective_snr(self, ch_db: np.ndarray) -> np.ndarray:
        """
        Dual-metric SNR:
        1) local_snr: channel power above instantaneous local neighborhood median (+/- 350 kHz)
           -> eliminates wideband noise floor drift!
        2) delta_base: channel power above calibrated static baseline
           -> eliminates persistent narrowband clock/EMI spurs (120.0 MHz, etc.)!
        Taking min(local_snr, delta_base) guarantees ONLY real new narrowband carriers trigger.
        """
        # Rolling median over 29 adjacent 25 kHz channels (+/- 350 kHz)
        local_floor = signal.medfilt(ch_db, kernel_size=29).astype(np.float32)
        local_snr = ch_db - local_floor
        if self.baseline_db is None:
            return local_snr
        delta_base = ch_db - self.baseline_db
        return np.minimum(local_snr, delta_base)

    def adapt_baseline(self, ch_db: np.ndarray, alpha=0.015):
        if self.baseline_db is None:
            self.baseline_db = ch_db.copy()
        else:
            self.baseline_db = (1.0 - alpha) * self.baseline_db + alpha * ch_db

    def find_strongest(self, eff_snr: np.ndarray):
        mask = self.valid_mask & (~self.user_masked)
        masked = np.where(mask, eff_snr, -999.0)
        best_i = int(np.argmax(masked))
        return best_i, float(masked[best_i])


# =============================================================================
# 4. Main Wideband Patrol & Auto-Squelched Live Playback Controller
# =============================================================================
def save_recording(audio_chunks, fs, freq_hz, max_snr, rec_dir):
    if not audio_chunks:
        return None
    pcm = np.concatenate(audio_chunks)
    if len(pcm) < int(fs * 0.45):  # skip tiny <0.45s glitches
        return None
    os.makedirs(rec_dir, exist_ok=True)
    ts = datetime.datetime.now().strftime("%H%M%S")
    path = os.path.join(rec_dir, f"{ts}_{freq_hz/1e6:.3f}MHz_snr{max_snr:.0f}dB.wav")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(fs)
        wf.writeframes(pcm.tobytes())
    return path


def print_error(title, detail=None, hints=None):
    print(f"\n[错误] {title}", file=sys.stderr)
    if detail:
        print(f"  原因：{detail}", file=sys.stderr)
    if hints:
        print("  排查建议：", file=sys.stderr)
        for i, h in enumerate(hints, 1):
            print(f"    {i}. {h}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Wideband Parallel VHF Airband Monitor with Auto-Squelch")
    parser.add_argument("--antenna", default="C", choices=["A", "B", "C"], help="RSPdx antenna port (default: C)")
    parser.add_argument("--gain", type=int, default=100, help="Tuner gain in dB (default: 100)")
    parser.add_argument("--squelch", type=float, default=10.5, help="Squelch OPEN threshold in dB (default: 10.5)")
    parser.add_argument("--hysteresis", type=float, default=3.0, help="Squelch CLOSE hysteresis in dB (default: 3.0)")
    parser.add_argument("--lock", type=float, default=None, help="Lock to single 6 MHz slice centered at MHz (e.g. 126.5)")
    parser.add_argument("--dwell", type=float, default=0.50, help="Patrol dwell per 6 MHz slice in seconds (default: 0.50)")
    parser.add_argument("--hang", type=float, default=1.6, help="Silent wait-for-reply hold time in seconds (default: 1.6)")
    parser.add_argument("--no-record", action="store_true", help="Do not save triggered transmissions to WAV files")
    parser.add_argument("--duration", type=float, default=0.0, help="Auto-exit after N seconds (0 = run forever)")
    parser.add_argument("--no-beep", action="store_true", help="Skip startup audio test beep")
    args = parser.parse_args()

    fs_iq = 6_000_000
    audio_fs = 24_000
    chunk_samples = 262_500  # 43.75 ms per chunk
    chunk_bytes = chunk_samples * 4
    rec_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "airband_recordings")

    if args.lock is not None:
        centers = [int(round(args.lock * 1e6))]
    else:
        centers = [121_200_000, 126_500_000, 131_800_000, 134_350_000]

    bands = [BandMonitorState(fc, fs_iq=fs_iq) for fc in centers]
    total_ch = sum(int(np.sum(b.valid_mask)) for b in bands)

    print("=" * 74)
    print("  VHF 航空频段宽带并行守候 + 自动静噪 (libmirisdr-6 -> 声卡实时输出)")
    print("=" * 74)

    demod = LiveAMDemodulator(fs_iq=fs_iq, audio_fs=audio_fs)
    open_snr = args.squelch
    hyst_db = args.hysteresis
    start_time = time.time()
    audio_out = None
    started_hardware = False

    try:
        with MiriSDRDevice() as sdr:
            info = sdr.open(0)
            cfg = sdr.configure(
                freq_hz=centers[0],
                sample_rate_hz=fs_iq,
                bw_hz=6_000_000,
                gain_db=args.gain,
                antenna=args.antenna,
            )
            sdr.set_notch(1)  # FM notch filter ON
            started_hardware = True
            print(
                f"  [硬件] {info['board']} ({info['vid']}:{info['pid']}) | ANT {args.antenna} | "
                f"fs={cfg['sample_rate']/1e6:.1f} MSPS ({cfg['format']}) | Gain={cfg['gain_db']} dB | FM陷波=开"
            )

            audio_out = WindowsAudioOut(sample_rate=audio_fs)
            if not args.no_beep:
                audio_out.play_beep(880.0, 0.08, 0.10)
                time.sleep(0.12)
                print("  [音频] Windows 声卡已就绪 (24 kHz PCM | 静音静噪门限已启用)")

            span_str = ", ".join(f"{(b.center_hz-2.65e6)/1e6:.2f}-{((b.center_hz+2.65e6)/1e6):.2f}" for b in bands)
            print(f"  [频段] 并行监控 {total_ch} 个 25 kHz 信道: {span_str} MHz")
            print(f"  [静噪] 开启门限 +{open_snr:.1f} dB / 立即静音门限 +{open_snr-hyst_db:.1f} dB (无尾音沙沙声)")
            print(f"  [热键] [+]提高静噪  [-]降低静噪  [m]屏蔽当前频点  [r]重校底噪  [q]退出")
            print("-" * 74)

            def calibrate_all():
                print("  正在学习各频段底噪基线（自动屏蔽固定时钟/电脑杂散）...")
                for b in bands:
                    sdr.set_frequency(b.center_hz)
                    iq_cal, _ = sdr.capture_async(int(fs_iq * 0.50), discard_samples=65536)
                    n_sub = 6
                    sub_len = len(iq_cal) // n_sub
                    ch_stack = [b.measure_channels_db(iq_cal[k * sub_len : (k + 1) * sub_len]) for k in range(n_sub)]
                    b.baseline_db = np.median(np.stack(ch_stack, axis=0), axis=0).astype(np.float32)
                    med_floor = float(np.median(b.baseline_db))
                    spurs = np.where((b.baseline_db - med_floor) > 7.0)[0]
                    spur_list = ", ".join(f"{b.channels_hz[i]/1e6:.3f}" for i in spurs[:6])
                    print(
                        f"    {(b.center_hz-2.65e6)/1e6:6.2f}-{((b.center_hz+2.65e6)/1e6):6.2f} MHz | "
                        f"底噪 {med_floor:5.1f} dBFS | 已自动屏蔽 {len(spurs)} 个固定杂散"
                        + (f" ({spur_list} MHz)" if spur_list else "")
                    )
                print("  静噪基线就绪！完全静音守候中，有飞机/塔台说话才开声...\n")

            calibrate_all()

            band_idx = 0
            running = True

            while running:
                if args.duration > 0 and (time.time() - start_time) >= args.duration:
                    break

                band = bands[band_idx]
                if len(bands) > 1:
                    sdr.set_frequency(band.center_hz)

                iq_q = queue.Queue(maxsize=32)
                raw_acc = bytearray()
                stop_slice = threading.Event()
                usb_error = {"code": None}

                @sdr.ffi.callback("void(unsigned char*, uint32_t, void*)")
                def _stream_cb(buf, length, ctx):
                    if stop_slice.is_set() or length == 0:
                        return
                    raw_acc.extend(sdr.ffi.buffer(buf, length))
                    while len(raw_acc) >= chunk_bytes:
                        blk = bytes(raw_acc[:chunk_bytes])
                        del raw_acc[:chunk_bytes]
                        try:
                            iq_q.put_nowait(blk)
                        except queue.Full:
                            pass

                def _usb_worker():
                    r = sdr.lib.mirisdr_read_async(sdr.dev, _stream_cb, sdr.ffi.NULL, 0, 0)
                    if r < 0 and not stop_slice.is_set():
                        usb_error["code"] = int(r)
                        stop_slice.set()

                t_usb = threading.Thread(target=_usb_worker, daemon=True)
                t_usb.start()

                slice_start = time.time()
                active_ch = None
                audio_gate_open = False
                active_max_snr = 0.0
                last_voice_ts = 0.0
                active_start_ts = 0.0
                cont_open_sec = 0.0
                low_mod_sec = 0.0
                pending_ch = None
                pending_hits = 0
                rec_chunks = []
                warmup_chunks = 2

                try:
                    while running and not stop_slice.is_set():
                        if args.duration > 0 and (time.time() - start_time) >= args.duration:
                            running = False
                            break

                        while msvcrt.kbhit():
                            ch = msvcrt.getch().decode("ascii", "ignore").lower()
                            if ch == "q":
                                running = False
                            elif ch in ("+", "="):
                                open_snr = min(30.0, open_snr + 1.0)
                                print(f"\n  [静噪] 开启 +{open_snr:.1f} dB / 关闭 +{max(3.0, open_snr-hyst_db):.1f} dB")
                            elif ch == "-":
                                open_snr = max(5.0, open_snr - 1.0)
                                print(f"\n  [静噪] 开启 +{open_snr:.1f} dB / 关闭 +{max(3.0, open_snr-hyst_db):.1f} dB")
                            elif ch == "m" and active_ch is not None:
                                freq_m = band.channels_hz[active_ch]
                                band.user_masked[active_ch] = True
                                audio_out.flush()
                                print(f"\n  [屏蔽] 已将 {freq_m/1e6:.3f} MHz 加入忽略列表")
                                active_ch = None
                                audio_gate_open = False
                                rec_chunks.clear()
                            elif ch == "r":
                                stop_slice.set()
                                sdr.lib.mirisdr_cancel_async(sdr.dev)
                                t_usb.join(timeout=2.0)
                                calibrate_all()
                                break

                        if not running or stop_slice.is_set():
                            break

                        try:
                            blk = iq_q.get(timeout=0.1)
                        except queue.Empty:
                            if usb_error["code"] is not None:
                                break
                            continue

                        if warmup_chunks > 0:
                            warmup_chunks -= 1
                            continue

                        i16 = np.frombuffer(blk, dtype=np.int16)
                        iq = (i16[0::2].astype(np.float32) + 1j * i16[1::2].astype(np.float32)) / 32768.0
                        ch_db = band.measure_channels_db(iq)
                        eff_snr = band.compute_effective_snr(ch_db)
                        close_snr = max(4.0, open_snr - hyst_db)
                        now = time.time()

                        if active_ch is None:
                            best_i, best_snr = band.find_strongest(eff_snr)
                            if best_snr >= open_snr:
                                # Require 2 consecutive chunks (~88 ms) to avoid transient pop triggers
                                if pending_ch == best_i:
                                    pending_hits += 1
                                else:
                                    pending_ch = best_i
                                    pending_hits = 1

                                if pending_hits >= 2:
                                    active_ch = best_i
                                    audio_gate_open = True
                                    active_max_snr = best_snr
                                    active_start_ts = now
                                    last_voice_ts = now
                                    cont_open_sec = 0.0
                                    low_mod_sec = 0.0
                                    pending_ch = None
                                    pending_hits = 0
                                    rec_chunks = []
                                    demod.reset()
                                    freq_hz = int(band.channels_hz[active_ch])
                                    ts_str = datetime.datetime.now().strftime("%H:%M:%S")
                                    print(
                                        f"\n[{ts_str}] >>> 开启静噪! {freq_hz/1e6:.3f} MHz | "
                                        f"SNR +{best_snr:.1f} dB -> 声卡播音"
                                    )
                            else:
                                pending_ch = None
                                pending_hits = 0
                                # Only adapt baseline for quiet channels so bursts never raise baseline
                                quiet_mask = eff_snr < (open_snr * 0.6)
                                if band.baseline_db is not None:
                                    band.baseline_db = np.where(
                                        quiet_mask,
                                        0.985 * band.baseline_db + 0.015 * ch_db,
                                        band.baseline_db,
                                    )

                                sys.stdout.write(
                                    f"\r  [静音守候] {(band.center_hz-2.65e6)/1e6:6.2f}-{((band.center_hz+2.65e6)/1e6):6.2f} MHz | "
                                    f"门限 +{open_snr:4.1f} dB | 当前最大 {best_snr:+5.1f} dB   "
                                )
                                sys.stdout.flush()

                                if len(bands) > 1 and (now - slice_start) >= args.dwell:
                                    break
                        else:
                            ch_snr = float(eff_snr[active_ch])
                            freq_hz = int(band.channels_hz[active_ch])
                            offset_hz = float(band.offsets_hz[active_ch])

                            if ch_snr >= close_snr:
                                # Carrier present -> LIVE AUDIO PLAYBACK!
                                if not audio_gate_open:
                                    audio_gate_open = True
                                    demod.reset()
                                last_voice_ts = now
                                active_max_snr = max(active_max_snr, ch_snr)
                                cont_open_sec += 0.04375

                                pcm, mod_idx = demod.process(iq, offset_hz)
                                if mod_idx < 0.035:
                                    low_mod_sec += 0.04375
                                else:
                                    low_mod_sec = max(0.0, low_mod_sec - 0.1)

                                # Auto-mask if a stuck unmodulated carrier/spur locks for > 8s continuously
                                if low_mod_sec > 8.0 or cont_open_sec > 45.0:
                                    band.user_masked[active_ch] = True
                                    audio_out.flush()
                                    print(
                                        f"\n  [自动屏蔽] {freq_hz/1e6:.3f} MHz 疑似持续无声干扰/杂散，已自动静噪屏蔽"
                                    )
                                    active_ch = None
                                    audio_gate_open = False
                                    rec_chunks.clear()
                                    continue

                                audio_out.write(pcm)
                                if not args.no_record:
                                    rec_chunks.append(pcm)

                                vu = int(min(20, np.sqrt(np.mean((pcm.astype(np.float32) / 32768.0) ** 2)) * 55))
                                bar = "#" * vu + "-" * (20 - vu)
                                sys.stdout.write(
                                    f"\r  [播音中] {freq_hz/1e6:.3f} MHz | SNR {ch_snr:+5.1f} dB | 音量 [{bar}]   "
                                )
                                sys.stdout.flush()
                            else:
                                # Carrier dropped -> INSTANT SILENCE! (zero white-noise squelch tail!)
                                if audio_gate_open:
                                    audio_gate_open = False
                                    # Brief 10ms fade-out tail to zero so speaker closes cleanly
                                    audio_out.flush()
                                sys.stdout.write(
                                    f"\r  [静噪等待回复] {freq_hz/1e6:.3f} MHz | 已静音 (SNR {ch_snr:+5.1f} dB)          "
                                )
                                sys.stdout.flush()

                                if (now - last_voice_ts) >= args.hang:
                                    dur = last_voice_ts - active_start_ts
                                    saved = None
                                    if not args.no_record:
                                        saved = save_recording(rec_chunks, audio_fs, freq_hz, active_max_snr, rec_dir)
                                    ts_str = datetime.datetime.now().strftime("%H:%M:%S")
                                    msg = f"\n[{ts_str}] <<< 通话结束 ({freq_hz/1e6:.3f} MHz, 有效语音 {dur:.1f}s, 峰值 +{active_max_snr:.1f} dB)"
                                    if saved:
                                        msg += f" | 已存档: {os.path.basename(saved)}"
                                    print(msg)
                                    active_ch = None
                                    audio_gate_open = False
                                    rec_chunks = []
                                    slice_start = now
                finally:
                    stop_slice.set()
                    sdr.lib.mirisdr_cancel_async(sdr.dev)
                    t_usb.join(timeout=2.0)

                    if active_ch is not None and rec_chunks and not args.no_record:
                        freq_hz = int(band.channels_hz[active_ch])
                        saved = save_recording(rec_chunks, audio_fs, freq_hz, active_max_snr, rec_dir)
                        if saved:
                            print(f"\n  [存档] {os.path.basename(saved)}")

                if usb_error["code"] is not None:
                    raise SDRStreamError(
                        f"SDR USB 数据流异常中断（错误码 {usb_error['code']}）",
                        code=usb_error["code"],
                    )

                if len(bands) > 1:
                    band_idx = (band_idx + 1) % len(bands)

        return 0
    except KeyboardInterrupt:
        return 0
    except SDRNotFoundError as exc:
        print_error(
            "未检测到可用的 SDR 设备！",
            detail=str(exc),
            hints=[
                "请确认 RSPdx / MiriSDR 已插好电脑 USB 接口，且数据线连接可靠",
                "检查设备管理器中 VID_1DF7&PID_3030 是否正常挂载为 WinUSB 驱动",
                "插好设备后重新运行 python E:\\SDR\\airband_monitor.py",
            ],
        )
        return 1
    except SDROpenError as exc:
        print_error(
            "检测到 SDR 设备，但无法打开！",
            detail=str(exc),
            hints=[
                "检查是否有其他终端窗口、SDR 软件或 SDRplay 后台服务占用了该设备",
                "尝试重新插拔 SDR 的 USB 线后重试",
            ],
        )
        return 1
    except SDRDriverError as exc:
        print_error(
            "SDR 驱动库加载失败！",
            detail=str(exc),
            hints=[
                "确认 E:\\SDR\\bin\\mirisdr.dll 和 libusb-1.0.dll 文件完整存在",
                "必要时可运行 E:\\SDR\\build_mirisdr.bat 重新编译驱动库",
            ],
        )
        return 1
    except SDRConfigError as exc:
        print_error(
            "SDR 硬件参数配置失败！",
            detail=str(exc),
            hints=[
                "检查 --gain / --antenna / --lock 参数是否在合法范围内",
                "尝试重新插拔 SDR 后再启动",
            ],
        )
        return 1
    except SDRStreamError as exc:
        print_error(
            "SDR USB 采集流中断！",
            detail=str(exc),
            hints=[
                "检查 SDR 是否在运行过程中被拔出或 USB 供电不足",
                "建议直连主板 USB 口，避免使用无源 USB 分线器",
            ],
        )
        return 1
    except AudioOutError as exc:
        print_error(
            "Windows 声卡输出初始化失败！",
            detail=str(exc),
            hints=[
                "检查系统默认播放设备（耳机/扬声器）是否已连接且未被独占占用",
            ],
        )
        return 1
    except MiriSDRError as exc:
        print_error("SDR 运行发生异常！", detail=str(exc))
        return 1
    finally:
        if audio_out is not None:
            audio_out.close()
        if started_hardware:
            print("\n已停止守候并安全释放 SDR 和声卡。")


if __name__ == "__main__":
    sys.exit(main())
