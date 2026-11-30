"""
Interactive Shortwave / Mediumwave Live Radio Receiver (AM / USB / LSB) for RSPdx / MiriSDR.

- Open-source libmirisdr-6 (zero SDRplay API / SDRuno dependency).
- Zero-dependency Windows live audio output via winmm.dll waveOut.
- Built-in East Asia broadcast presets (NHK, KBS, RTI, Voice of Korea, Radio Nikkei, etc.).
- Real-time hotkeys for frequency tuning, preset switching, AM/USB/LSB mode, bandwidth, gain, and recording.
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


# Built-in East Asia shortwave & mediumwave presets (freq in kHz)
PRESETS = [
    ("NHK 华语/东亚", 6190.0),
    ("NHK 华语晚间", 9750.0),
    ("NHK 华语深夜", 9765.0),
    ("NHK 日语国际", 9870.0),
    ("Radio Nikkei 1", 6055.0),
    ("KBS 华语短波", 6095.0),
    ("KBS 华语短波2", 9770.0),
    ("KBS 华语中波", 1170.0),
    ("RTI 央广短波1", 6105.0),
    ("RTI 央广短波2", 6180.0),
    ("RTI 央广短波3", 9735.0),
    ("朝鲜之声 华语", 6185.0),
    ("中波台湾/东亚", 1557.0),
]

BW_OPTIONS_HZ = [3000, 4500, 6000, 8500]
MODES = ["AM", "USB", "LSB"]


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

    def __init__(self, sample_rate=20000, num_buffers=8):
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
# 2. Real-Time Stateful Shortwave / Mediumwave Demodulator (2 MSPS -> 20 kHz)
# =============================================================================
class LiveSWDemodulator:
    def __init__(self, fs_iq=2_000_000, audio_fs=20_000, bw_hz=4500, mode="AM", comb_notch=False):
        self.fs_iq = int(fs_iq)
        self.audio_fs = int(audio_fs)
        self.decim1 = 25   # 2,000,000 -> 80,000 Hz
        self.fs1 = self.fs_iq // self.decim1
        self.decim2 = self.fs1 // self.audio_fs  # 80,000 -> 20,000 Hz (4x)

        self.stage2_taps = signal.firwin(81, cutoff=9000.0, fs=self.fs1).astype(np.float32)
        self.bw_hz = int(bw_hz)
        self.mode = mode.upper()
        self.comb_notch = bool(comb_notch)
        # Narrow IIR notches targeting local 992/1982/2979/3965 Hz SMPS comb whistles
        self.notch_freqs = [992.0, 1982.0, 2979.0, 3965.0]
        self.notch_ba = [signal.iirnotch(f0, Q=22.0, fs=self.audio_fs) for f0 in self.notch_freqs]
        self._build_channel_filters()
        self.reset()

    def _build_channel_filters(self):
        bw = float(self.bw_hz)
        nyq = self.audio_fs * 0.5
        bw = min(bw, nyq - 500.0)

        # Complex channel filter for AM (symmetric lowpass)
        self.am_taps = signal.firwin(129, cutoff=bw, fs=self.audio_fs).astype(np.float32)
        self.hp_b, self.hp_a = signal.butter(4, [120.0, bw], btype="bandpass", fs=self.audio_fs)

        # Complex analytic filters for USB / LSB (great for dodging adjacent-channel jamming)
        lo_ssb = 200.0
        hi_ssb = min(bw, 4500.0)
        half_w = max(400.0, (hi_ssb - lo_ssb) * 0.5)
        center = lo_ssb + half_w
        proto = signal.firwin(129, cutoff=half_w, fs=self.audio_fs)
        k = np.arange(129, dtype=np.float64) - 64.0
        self.usb_taps = (proto * np.exp(2j * np.pi * (center / self.audio_fs) * k)).astype(np.complex64)
        self.lsb_taps = np.conj(self.usb_taps).astype(np.complex64)

    def set_bw(self, bw_hz):
        self.bw_hz = int(bw_hz)
        self._build_channel_filters()
        self.reset()

    def set_mode(self, mode):
        self.mode = mode.upper()
        self.reset()

    def reset(self):
        self.phase = 0.0
        self.s2_zi = np.zeros(len(self.stage2_taps) - 1, dtype=np.complex64)
        self.ch_zi = np.zeros(128, dtype=np.complex64)
        self.hp_zi = signal.lfilter_zi(self.hp_b, self.hp_a) * 0.0
        self.notch_zi = [signal.lfilter_zi(b, a) * 0.0 for b, a in self.notch_ba]
        self.agc_env = 1e-3

    def process(self, iq: np.ndarray, offset_hz: float):
        step = self.decim1 * self.decim2
        n_use = (len(iq) // step) * step
        if n_use == 0:
            return np.zeros(0, dtype=np.int16), -99.0, 0.0
        x = iq[:n_use]

        # 1. Frequency shift to 0 Hz with continuous phase
        dphi = -2.0 * np.pi * (offset_hz / self.fs_iq)
        phases = self.phase + dphi * np.arange(n_use, dtype=np.float64)
        self.phase = float((self.phase + dphi * n_use) % (2.0 * np.pi))
        shifted = x * np.exp(1j * phases).astype(np.complex64)

        # 2. Decimate 2 MSPS -> 80 kHz
        x80 = shifted.reshape(-1, self.decim1).mean(axis=1)

        # Quick SNR estimate from 80 kHz baseband (carrier +/- 300 Hz vs +/- 10..30 kHz floor)
        nfft = min(2048, len(x80))
        if nfft >= 256:
            win = np.hanning(nfft).astype(np.float32)
            spec = np.fft.fftshift(np.fft.fft(x80[:nfft] * win))
            psd = 10.0 * np.log10(np.maximum((spec.real ** 2 + spec.imag ** 2) / (nfft ** 2), 1e-18))
            freqs = np.fft.fftshift(np.fft.fftfreq(nfft, d=1.0 / self.fs1))
            sig_pk = float(np.max(psd[np.abs(freqs) <= 500.0]))
            floor = float(np.median(psd[(np.abs(freqs) >= 10_000.0) & (np.abs(freqs) <= 30_000.0)]))
            snr_db = sig_pk - floor
        else:
            snr_db = 0.0

        # 3. Decimate 80 kHz -> 20 kHz
        x80_f, self.s2_zi = signal.lfilter(self.stage2_taps, 1.0, x80, zi=self.s2_zi)
        x20 = x80_f[:: self.decim2]

        # 4. Channel filter + demodulate
        if self.mode == "AM":
            ch_sig, self.ch_zi = signal.lfilter(self.am_taps, 1.0, x20, zi=self.ch_zi)
            env = np.abs(ch_sig).astype(np.float64)
            audio, self.hp_zi = signal.lfilter(self.hp_b, self.hp_a, env, zi=self.hp_zi)
        elif self.mode == "USB":
            ch_sig, self.ch_zi = signal.lfilter(self.usb_taps, 1.0, x20, zi=self.ch_zi)
            audio = ch_sig.real.astype(np.float64)
        else:  # LSB
            ch_sig, self.ch_zi = signal.lfilter(self.lsb_taps, 1.0, x20, zi=self.ch_zi)
            audio = ch_sig.real.astype(np.float64)

        # 4.5 Optional comb-notch filter for local 992/1982/2979/3965 Hz SMPS interference
        if self.comb_notch:
            for idx, (nb, na) in enumerate(self.notch_ba):
                audio, self.notch_zi[idx] = signal.lfilter(nb, na, audio, zi=self.notch_zi[idx])

        # 5. Smooth broadcast AGC + soft limiter
        rms = float(np.sqrt(np.mean(audio * audio)) + 1e-9)
        if rms > self.agc_env:
            self.agc_env = 0.35 * rms + 0.65 * self.agc_env
        else:
            self.agc_env = 0.04 * rms + 0.96 * self.agc_env

        gain = min(5000.0, 0.25 / max(self.agc_env, 1e-6))
        out = np.tanh(audio * gain) * 0.85
        vu = float(np.sqrt(np.mean(out * out)))
        return (out * 32767.0).astype(np.int16), snr_db, vu


def print_error(title, detail=None, hints=None):
    print(f"\n[错误] {title}", file=sys.stderr)
    if detail:
        print(f"  原因：{detail}", file=sys.stderr)
    if hints:
        print("  排查建议：", file=sys.stderr)
        for i, h in enumerate(hints, 1):
            print(f"    {i}. {h}", file=sys.stderr)


def compute_lo_and_offset(freq_hz: int):
    """Use 200 kHz offset tuning to keep the signal well clear of the 0 Hz DC spike."""
    if freq_hz >= 400_000:
        return freq_hz - 200_000, 200_000.0
    return freq_hz + 200_000, -200_000.0


def find_preset_label(freq_khz: float):
    for name, f in PRESETS:
        if abs(f - freq_khz) < 0.6:
            return name
    return ""


def scan_presets(sdr, fs_iq=2_000_000):
    print("\n  正在快速扫描东亚短波/中波预设电台...")
    results = []
    for name, f_khz in PRESETS:
        freq_hz = int(round(f_khz * 1000))
        lo_hz, offset_hz = compute_lo_and_offset(freq_hz)
        sdr.set_frequency(lo_hz)
        iq, _ = sdr.capture_async(int(fs_iq * 0.25), discard_samples=32768)
        n = np.arange(len(iq), dtype=np.float64)
        bb40 = (iq * np.exp(-2j * np.pi * (offset_hz / fs_iq) * n)).reshape(-1, 50).mean(axis=1)
        freqs, psd = signal.welch(bb40, fs=40_000, nperseg=1024, return_onesided=False)
        freqs = np.fft.fftshift(freqs)
        psd = np.fft.fftshift(psd)
        db = 10.0 * np.log10(np.maximum(psd, 1e-18))
        carrier = float(np.max(db[np.abs(freqs) <= 400]))
        floor = float(np.median(db[(np.abs(freqs) >= 8000) & (np.abs(freqs) <= 18000)]))
        snr = carrier - floor
        results.append((snr, f_khz, name))
        bar = "#" * max(0, min(20, int(snr / 1.5)))
        print(f"    {f_khz:7.1f} kHz | {name:14s} | SNR {snr:+5.1f} dB  {bar}")
    results.sort(reverse=True)
    if results:
        top_snr, top_f, top_name = results[0]
        print(f"  最强电台：{top_f:.1f} kHz ({top_name}, +{top_snr:.1f} dB)\n")
    return results


def main():
    parser = argparse.ArgumentParser(description="Interactive Shortwave / Mediumwave Live Radio Receiver")
    parser.add_argument("--freq", type=float, default=6190.0, help="Center frequency in kHz (default: 6190.0)")
    parser.add_argument("--antenna", default="C", choices=["A", "B", "C"], help="RSPdx antenna port (default: C)")
    parser.add_argument("--gain", type=int, default=55, help="Tuner gain in dB (default: 55, recommended 45-65 for SW)")
    parser.add_argument("--bw", type=int, default=4500, help="Audio filter bandwidth in Hz (default: 4500)")
    parser.add_argument("--mode", default="AM", choices=["AM", "USB", "LSB", "am", "usb", "lsb"], help="Demod mode (default: AM)")
    parser.add_argument("--notch", action="store_true", help="Enable comb notch filter (992/1982/2979/3965 Hz SMPS whistle)")
    parser.add_argument("--scan", action="store_true", help="Scan East Asia presets before tuning")
    parser.add_argument("--duration", type=float, default=0.0, help="Auto-exit after N seconds (0 = run forever)")
    parser.add_argument("--stop-file", default=None, help="Gracefully exit if this file appears")
    args = parser.parse_args()

    if args.stop_file and os.path.exists(args.stop_file):
        try:
            os.remove(args.stop_file)
        except OSError:
            pass

    fs_iq = 2_000_000
    audio_fs = 20_000
    chunk_samples = 100_000  # 50 ms per chunk
    chunk_bytes = chunk_samples * 4

    freq_khz = float(args.freq)
    gain_db = int(args.gain)
    mode_idx = MODES.index(args.mode.upper())
    bw_idx = min(range(len(BW_OPTIONS_HZ)), key=lambda i: abs(BW_OPTIONS_HZ[i] - args.bw))
    preset_idx = 0
    for i, (_, pf) in enumerate(PRESETS):
        if abs(pf - freq_khz) < 0.6:
            preset_idx = i
            break

    print("=" * 74)
    print("  RSPdx 短波 / 中波实时收音机 (libmirisdr-6 -> Windows 声卡实时播音)")
    print("=" * 74)

    audio_out = None
    rec_wf = None
    rec_path = None
    started_hardware = False
    start_time = time.time()

    try:
        with MiriSDRDevice() as sdr:
            info = sdr.open(0)
            lo_hz, offset_hz = compute_lo_and_offset(int(round(freq_khz * 1000)))
            cfg = sdr.configure(
                freq_hz=lo_hz,
                sample_rate_hz=fs_iq,
                bw_hz=1_536_000,
                gain_db=gain_db,
                antenna=args.antenna,
            )
            sdr.set_notch(0)
            started_hardware = True
            print(
                f"  [硬件] {info['board']} ({info['vid']}:{info['pid']}) | ANT {args.antenna} | "
                f"fs={cfg['sample_rate']/1e6:.1f} MSPS ({cfg['format']}) | Gain={cfg['gain_db']} dB"
            )

            if args.scan:
                scan_presets(sdr, fs_iq=fs_iq)
                lo_hz, offset_hz = compute_lo_and_offset(int(round(freq_khz * 1000)))
                sdr.set_frequency(lo_hz)

            audio_out = WindowsAudioOut(sample_rate=audio_fs)
            demod = LiveSWDemodulator(
                fs_iq=fs_iq,
                audio_fs=audio_fs,
                bw_hz=BW_OPTIONS_HZ[bw_idx],
                mode=MODES[mode_idx],
                comb_notch=args.notch,
            )
            print("  [音频] Windows 声卡已就绪 (20 kHz 实时输出)")
            print("  [热键] [[/]] ±5kHz  [,/.] ±1kHz  [+/-] 增益  [m] AM/USB/LSB  [b] 带宽")
            print("         [n] 啸叫陷波  [p] 下个东亚预设  [f] 输入频率  [s] 扫预设  [r] 录音  [q] 退出")
            print("-" * 74)

            running = True
            need_retune = False
            need_scan = False
            need_input_freq = False

            while running:
                if args.duration > 0 and (time.time() - start_time) >= args.duration:
                    break

                if need_scan:
                    need_scan = False
                    scan_presets(sdr, fs_iq=fs_iq)
                    need_retune = True

                if need_input_freq:
                    need_input_freq = False
                    try:
                        raw_in = input("\n  请输入新频率 (kHz，例如 6190 / 9750 / 1170，直接回车取消): ").strip()
                        if raw_in:
                            val = float(raw_in)
                            if val < 100.0:  # user typed MHz like 6.19
                                val *= 1000.0
                            freq_khz = max(100.0, min(30000.0, val))
                            need_retune = True
                    except ValueError:
                        print("  [提示] 频率格式无效，保持当前频率。")
                    except EOFError:
                        pass

                if need_retune:
                    need_retune = False
                    lo_hz, offset_hz = compute_lo_and_offset(int(round(freq_khz * 1000)))
                    sdr.set_frequency(lo_hz)
                    demod.reset()
                    audio_out.flush()

                iq_q = queue.Queue(maxsize=24)
                raw_acc = bytearray()
                stop_stream = threading.Event()
                usb_error = {"code": None}

                @sdr.ffi.callback("void(unsigned char*, uint32_t, void*)")
                def _stream_cb(buf, length, ctx):
                    if stop_stream.is_set() or length == 0:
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
                    if r < 0 and not stop_stream.is_set():
                        usb_error["code"] = int(r)
                        stop_stream.set()

                t_usb = threading.Thread(target=_usb_worker, daemon=True)
                t_usb.start()

                snr_smooth = None
                try:
                    while running and not stop_stream.is_set():
                        if args.duration > 0 and (time.time() - start_time) >= args.duration:
                            running = False
                            break
                        if args.stop_file and os.path.exists(args.stop_file):
                            running = False
                            break

                        while msvcrt.kbhit():
                            ch = msvcrt.getch().decode("ascii", "ignore").lower()
                            if ch == "q":
                                running = False
                            elif ch == "n":
                                demod.comb_notch = not demod.comb_notch
                                demod.reset()
                                print(f"\n  [陷波] 开关电源啸叫陷波={'开' if demod.comb_notch else '关'}")
                            elif ch == "[":
                                freq_khz = max(100.0, freq_khz - 5.0)
                                need_retune = True
                                stop_stream.set()
                            elif ch == "]":
                                freq_khz = min(30000.0, freq_khz + 5.0)
                                need_retune = True
                                stop_stream.set()
                            elif ch == ",":
                                freq_khz = max(100.0, freq_khz - 1.0)
                                need_retune = True
                                stop_stream.set()
                            elif ch == ".":
                                freq_khz = min(30000.0, freq_khz + 1.0)
                                need_retune = True
                                stop_stream.set()
                            elif ch in ("+", "="):
                                gain_db = min(105, gain_db + 5)
                                sdr.set_gain(gain_db)
                                print(f"\n  [增益] {gain_db} dB")
                            elif ch == "-":
                                gain_db = max(0, gain_db - 5)
                                sdr.set_gain(gain_db)
                                print(f"\n  [增益] {gain_db} dB")
                            elif ch == "b":
                                bw_idx = (bw_idx + 1) % len(BW_OPTIONS_HZ)
                                demod.set_bw(BW_OPTIONS_HZ[bw_idx])
                                print(f"\n  [带宽] ±{BW_OPTIONS_HZ[bw_idx]/1000:.1f} kHz")
                            elif ch == "m":
                                mode_idx = (mode_idx + 1) % len(MODES)
                                demod.set_mode(MODES[mode_idx])
                                print(f"\n  [模式] {MODES[mode_idx]}")
                            elif ch == "p":
                                preset_idx = (preset_idx + 1) % len(PRESETS)
                                pname, freq_khz = PRESETS[preset_idx]
                                print(f"\n  [预设] 切换到 {freq_khz:.1f} kHz ({pname})")
                                need_retune = True
                                stop_stream.set()
                            elif ch == "f":
                                need_input_freq = True
                                stop_stream.set()
                            elif ch == "s":
                                need_scan = True
                                stop_stream.set()
                            elif ch == "r":
                                if rec_wf is None:
                                    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                                    rec_path = os.path.join(
                                        os.path.dirname(os.path.abspath(__file__)),
                                        f"sw_{int(round(freq_khz))}kHz_{ts}.wav",
                                    )
                                    rec_wf = wave.open(rec_path, "wb")
                                    rec_wf.setnchannels(1)
                                    rec_wf.setsampwidth(2)
                                    rec_wf.setframerate(audio_fs)
                                    print(f"\n  [录音] 开始录音 -> {os.path.basename(rec_path)}")
                                else:
                                    rec_wf.close()
                                    rec_wf = None
                                    print(f"\n  [录音] 已停止并保存: {os.path.basename(rec_path)}")

                        if not running or stop_stream.is_set():
                            break

                        try:
                            blk = iq_q.get(timeout=0.1)
                        except queue.Empty:
                            if usb_error["code"] is not None:
                                break
                            continue

                        i16 = np.frombuffer(blk, dtype=np.int16)
                        iq = (i16[0::2].astype(np.float32) + 1j * i16[1::2].astype(np.float32)) / 32768.0
                        pcm, snr_db, vu = demod.process(iq, offset_hz)
                        audio_out.write(pcm)
                        if rec_wf is not None:
                            rec_wf.writeframes(pcm.tobytes())

                        snr_smooth = snr_db if snr_smooth is None else (0.8 * snr_smooth + 0.2 * snr_db)
                        bar_n = int(min(16, vu * 40))
                        bar = "#" * bar_n + "-" * (16 - bar_n)
                        tag = find_preset_label(freq_khz)
                        tag_str = f" ({tag})" if tag else ""
                        rec_str = " [REC]" if rec_wf is not None else ""
                        sys.stdout.write(
                            f"\r  [{MODES[mode_idx]:3s}] {freq_khz:7.1f} kHz{tag_str:15s} | "
                            f"BW {BW_OPTIONS_HZ[bw_idx]/1000:3.1f}k | G={gain_db:2d}dB | "
                            f"SNR {snr_smooth:+5.1f}dB | [{bar}]{rec_str}   "
                        )
                        sys.stdout.flush()
                finally:
                    stop_stream.set()
                    sdr.lib.mirisdr_cancel_async(sdr.dev)
                    t_usb.join(timeout=2.0)

                if usb_error["code"] is not None:
                    raise SDRStreamError(
                        f"SDR USB 数据流异常中断（错误码 {usb_error['code']}）",
                        code=usb_error["code"],
                    )

        return 0
    except KeyboardInterrupt:
        return 0
    except SDRNotFoundError as exc:
        print_error(
            "未检测到可用的 SDR 设备！",
            detail=str(exc),
            hints=[
                "请确认 RSPdx / MiriSDR 已插好电脑 USB 接口",
                "短波/中波建议将天线接在 ANT C（BNC 口）",
                "插好后重新运行 python E:\\SDR\\sw_radio.py --freq 6190",
            ],
        )
        return 1
    except SDROpenError as exc:
        print_error(
            "检测到 SDR 设备，但无法打开！",
            detail=str(exc),
            hints=[
                "检查是否有其他终端窗口、SDR 软件或后台服务占用了设备",
                "尝试重新插拔 USB 线后重试",
            ],
        )
        return 1
    except SDRDriverError as exc:
        print_error("SDR 驱动库加载失败！", detail=str(exc))
        return 1
    except SDRConfigError as exc:
        print_error("SDR 参数配置失败！", detail=str(exc))
        return 1
    except SDRStreamError as exc:
        print_error("SDR USB 采集流中断！", detail=str(exc))
        return 1
    except AudioOutError as exc:
        print_error("Windows 声卡初始化失败！", detail=str(exc))
        return 1
    except MiriSDRError as exc:
        print_error("SDR 运行异常！", detail=str(exc))
        return 1
    finally:
        if rec_wf is not None:
            rec_wf.close()
        if audio_out is not None:
            audio_out.close()
        if started_hardware:
            print("\n已停止收音并安全释放 SDR 和声卡。")


if __name__ == "__main__":
    sys.exit(main())
