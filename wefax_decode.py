"""
Pure-Python HF WEFAX Receiver & Decoder (IOC 576, 120 RPM).
Receives HF weather facsimile directly from RSPdx via open-source libmirisdr-6,
downconverts to 8 kHz complex baseband, demodulates +/-400 Hz F3C FM to grayscale,
auto-corrects crystal slant & horizontal phase, and saves a crisp PNG weather chart!
"""

import argparse
import queue
import sys
import threading
import time
import numpy as np
from scipy import signal
from PIL import Image

from mirisdr_wrapper import MiriSDRDevice


def decode_wefax_image(bb8k: np.ndarray, fs=8000.0, rpm=120.0, width=1809, out_path="wefax.png"):
    # 1. Matched dual-bandpass envelope detector: White (+400 Hz) vs Black (-400 Hz)
    #    Far superior to raw FM discriminator under weak HF ionospheric fading (no FM click noise!)
    n = np.arange(len(bb8k), dtype=np.float64)
    taps_env = signal.firwin(161, cutoff=240.0, fs=fs)
    zw = signal.lfilter(taps_env, 1.0, bb8k * np.exp(-2j * np.pi * (400.0 / fs) * n))
    zb = signal.lfilter(taps_env, 1.0, bb8k * np.exp(+2j * np.pi * (400.0 / fs) * n))
    ew = np.abs(zw)[200:]
    eb = np.abs(zb)[200:]

    gray_1d = (((ew - eb) / (ew + eb + 1e-9) + 1.0) * 127.5).astype(np.float32)
    gray_1d = np.clip(gray_1d, 0.0, 255.0)
    print(f"  [解调] 双带通匹配滤波 (+400Hz 白 / -400Hz 黑) 完成")

    # 4. Auto-slant correction: search slight sample-clock error (+/- 40 ppm around nominal line length)
    nom_line = fs * (60.0 / rpm)  # 4000.0 samples/line at 8000 Hz, 120 RPM
    n_lines = int(len(gray_1d) // (nom_line + 1.0))
    if n_lines < 10:
        raise RuntimeError(f"Captured signal too short ({n_lines} lines)")

    def build_img(line_len):
        # Fast vectorized bilinear resampling to (n_lines, width)
        rows = np.arange(n_lines, dtype=np.float64)[:, None] * line_len
        cols = np.linspace(0.0, line_len, width, endpoint=False, dtype=np.float64)[None, :]
        idx = rows + cols
        i0 = np.floor(idx).astype(np.int64)
        frac = (idx - i0).astype(np.float32)
        i0 = np.clip(i0, 0, len(gray_1d) - 2)
        return gray_1d[i0] * (1.0 - frac) + gray_1d[i0 + 1] * frac

    # Search slant in [-0.20, +0.20] samples/line (covers +/- 50 ppm crystal error!)
    best_len = nom_line
    best_score = -1e18
    for delta in np.linspace(-0.20, 0.20, 41):
        cand_len = nom_line + delta
        im = build_img(cand_len)
        # Vertical alignment score: crisp vertical borders/grid lines have minimal vertical difference
        vdiff = np.mean(np.abs(im[1:, ::2] - im[:-1, ::2]))
        col_var = float(np.var(np.mean(im[:, ::2], axis=0)))
        score = col_var - 10.0 * vdiff
        if score > best_score:
            best_score = score
            best_len = cand_len

    ppm = (best_len - nom_line) / nom_line * 1e6
    print(f"  [斜率校正] 最佳行长 {best_len:.4f} samples/line (晶振偏差 {ppm:+.1f} ppm) | 共 {n_lines} 行")
    img = build_img(best_len)

    # 5. Auto horizontal phase alignment: put the quietest/whitest or darkest vertical border at x=0
    # Many WEFAX margins have a dark/black phasing/border bar or pure white border;
    # find narrow (~30px) band with lowest vertical variance (most uniform column strip = page margin!)
    col_vstd = np.std(img, axis=0)
    k = 36
    smooth_std = np.convolve(np.concatenate([col_vstd, col_vstd[:k]]), np.ones(k) / k, mode="valid")[:width]
    margin_x = int(np.argmin(smooth_std))
    img = np.roll(img, -margin_x, axis=1)

    # Gentle contrast stretch (keep natural look without blowing out text/coastlines)
    lo, hi = np.percentile(img, [2, 98])
    if hi - lo > 40:
        img = np.clip((img - lo) / (hi - lo) * 255.0, 0.0, 255.0)

    out_u8 = img.astype(np.uint8)
    Image.fromarray(out_u8, mode="L").save(out_path)
    print(f"  [完成] 已保存短波气象传真图: {out_path} ({width} x {n_lines} px)")
    return out_path, n_lines


def main():
    parser = argparse.ArgumentParser(description="Capture & Decode HF WEFAX Weather Chart via libmirisdr-6")
    parser.add_argument("--freq", type=float, default=5857.5, help="Assigned WEFAX carrier freq in kHz (default: 5857.5 HLL2)")
    parser.add_argument("--duration", type=float, default=90.0, help="Capture duration in seconds (default: 90s = 180 lines)")
    parser.add_argument("--antenna", default="C", choices=["A", "B", "C"], help="RSPdx antenna port (default: C)")
    parser.add_argument("--gain", type=int, default=55, help="HF tuner gain in dB (default: 55)")
    parser.add_argument("--out", default=r"E:\SDR\wefax_chart.png", help="Output PNG path")
    parser.add_argument("--from-npy", default=None, help="Re-decode an existing saved 8 kHz baseband .npy file")
    args = parser.parse_args()

    if args.from_npy:
        bb8k = np.load(args.from_npy)
        decode_wefax_image(bb8k, fs=8000.0, rpm=120.0, width=1809, out_path=args.out)
        return

    fs_iq = 2_000_000
    offset_hz = 200_000.0
    # 2,000,000 / 25 / 10 = 8,000 Hz exact!
    decim1, decim2 = 25, 10
    step = decim1 * decim2  # 250
    chunk_samples = 200_000  # 0.10 s per chunk (exact multiple of 250)
    chunk_bytes = chunk_samples * 4

    lp_taps = signal.firwin(81, cutoff=2500.0, fs=fs_iq / decim1).astype(np.float32)
    lp_zi = np.zeros(len(lp_taps) - 1, dtype=np.complex64)

    freq_hz = int(round(args.freq * 1000.0))
    print("=" * 70)
    print(f"  短波气象传真 (HF WEFAX) 实时接收与纯 Python 解码")
    print(f"  目标频点: {args.freq:.1f} kHz | ANT {args.antenna} | 录制时长: {args.duration:.0f}s (~{int(args.duration*2)} 行)")
    print("=" * 70)

    bb_chunks = []
    phase = 0.0

    with MiriSDRDevice() as sdr:
        info = sdr.open(0)
        cfg = sdr.configure(
            freq_hz=int(freq_hz - offset_hz),
            sample_rate_hz=fs_iq,
            bw_hz=1_536_000,
            gain_db=args.gain,
            antenna=args.antenna,
        )
        sdr.set_notch(0)
        print(f"  [硬件] {info['board']} | fs={cfg['sample_rate']/1e6:.1f} MSPS ({cfg['format']}) | Gain={cfg['gain_db']} dB")

        iq_q = queue.Queue(maxsize=32)
        raw_acc = bytearray()
        stop_ev = threading.Event()
        total_need_chunks = int(round(args.duration / 0.10)) + 2  # +2 warmup chunks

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
                    pass

        def _usb():
            sdr.lib.mirisdr_read_async(sdr.dev, _cb, sdr.ffi.NULL, 0, 0)

        t = threading.Thread(target=_usb, daemon=True)
        t.start()

        dphi = -2.0 * np.pi * (offset_hz / fs_iq)
        got_chunks = 0
        try:
            while got_chunks < total_need_chunks:
                blk = iq_q.get(timeout=5.0)
                got_chunks += 1
                if got_chunks <= 2:
                    continue  # skip startup transient

                i16 = np.frombuffer(blk, dtype=np.int16)
                iq = (i16[0::2].astype(np.float32) + 1j * i16[1::2].astype(np.float32)) / 32768.0
                phases = phase + dphi * np.arange(len(iq), dtype=np.float64)
                phase = float((phase + dphi * len(iq)) % (2.0 * np.pi))
                shifted = iq * np.exp(1j * phases).astype(np.complex64)

                # 2 MSPS -> 80 kHz -> 8 kHz
                x80 = shifted.reshape(-1, decim1).mean(axis=1)
                x80f, lp_zi = signal.lfilter(lp_taps, 1.0, x80, zi=lp_zi)
                x8 = x80f[::decim2]
                bb_chunks.append(x8)

                sec = (got_chunks - 2) * 0.10
                if (got_chunks - 2) % 50 == 0 or got_chunks == total_need_chunks:
                    pct = sec / args.duration * 100.0
                    print(f"  [接收中] {sec:5.1f}s / {args.duration:.0f}s ({pct:4.0f}%) | 已收 ~{int(sec*2)} 扫描行", flush=True)
        finally:
            stop_ev.set()
            sdr.lib.mirisdr_cancel_async(sdr.dev)
            t.join(timeout=2.0)

    bb8k = np.concatenate(bb_chunks)
    # Save raw 8 kHz baseband so we can re-tune decoder parameters without re-recording
    np.save(r"E:\SDR\wefax_bb8k.npy", bb8k)
    decode_wefax_image(bb8k, fs=8000.0, rpm=120.0, width=1809, out_path=args.out)


if __name__ == "__main__":
    main()
