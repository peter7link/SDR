"""Capture 5s spectrograms (+/- 1500 Hz) of 4 East Asian WEFAX stations to visually distinguish real WEFAX from indoor EMI combs."""

import numpy as np
from scipy import signal
from PIL import Image, ImageDraw
from mirisdr_wrapper import MiriSDRDevice

TARGETS = [
    ("JMH Tokyo 3622.5 kHz", 3_622_500),
    ("JMH Tokyo 7795.0 kHz", 7_795_000),
    ("HLL2 Seoul 5857.5 kHz", 5_857_500),
    ("HLL2 Seoul 7433.5 kHz", 7_433_500),
]


def make_spec_panel(bb8k, fs=8000.0, title=""):
    # STFT: nperseg=256 (31.25 Hz bin, 32 ms window), hop=64 (8 ms -> 625 rows for 5s)
    f, t, Zxx = signal.stft(bb8k, fs=fs, window="hann", nperseg=256, noverlap=192, return_onesided=False)
    f = np.fft.fftshift(f)
    Zxx = np.fft.fftshift(Zxx, axes=0)
    mask = np.abs(f) <= 1500.0
    f_sub = f[mask]
    db = 20.0 * np.log10(np.maximum(np.abs(Zxx[mask, :]), 1e-9)).T  # (time, freq)

    lo, hi = np.percentile(db, [15, 99.2])
    norm = np.clip((db - lo) / max(hi - lo, 15.0), 0.0, 1.0)
    # Viridis-like / thermal colormap
    r = np.clip(norm * 2.2 - 0.5, 0, 1) * 255
    g = np.clip(norm * 1.6 - 0.2, 0, 1) * 255
    b = np.clip(0.3 + norm * 0.9 - np.maximum(0, norm - 0.6) * 2.0, 0, 1) * 255
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)

    # Resize to 320 x 360 panel
    im = Image.fromarray(rgb, mode="RGB").resize((320, 360), Image.BILINEAR)
    panel = Image.new("RGB", (340, 410), (18, 22, 30))
    panel.paste(im, (10, 30))
    draw = ImageDraw.Draw(panel)
    draw.text((12, 8), f"{title} ({lo:.0f}..{hi:.0f} dB)", fill=(235, 242, 255))

    # Draw dashed reference lines at -400 Hz (Black) and +400 Hz (White)
    for hz, col, lbl in [(-400, (255, 90, 90), "-400B"), (0, (140, 140, 140), "0"), (400, (90, 255, 130), "+400W")]:
        x = int(10 + (hz + 1500.0) / 3000.0 * 320)
        for y in range(30, 390, 10):
            draw.line([(x, y), (x, min(390, y + 4))], fill=col, width=1)
        draw.text((x - 14, 393), lbl, fill=col)
    return panel


def main():
    fs = 2_000_000
    offset = 250_000.0
    panels = []
    with MiriSDRDevice() as sdr:
        sdr.open(0)
        sdr.configure(freq_hz=7_545_000, sample_rate_hz=fs, bw_hz=1_536_000, gain_db=60, antenna="C")
        sdr.set_notch(0)
        for name, freq_hz in TARGETS:
            print(f"Capturing 5s of {name}...", flush=True)
            sdr.set_frequency(int(freq_hz - offset))
            iq, _ = sdr.capture_async(int(fs * 5.0), discard_samples=32768)
            n = np.arange(len(iq), dtype=np.float64)
            bb = (iq * np.exp(-2j * np.pi * (offset / fs) * n)).reshape(-1, 250).mean(axis=1)
            panels.append(make_spec_panel(bb, fs=8000.0, title=name))

    out = Image.new("RGB", (340 * len(panels), 410), (18, 22, 30))
    for i, p in enumerate(panels):
        out.paste(p, (i * 340, 0))
    out_path = r"E:\SDR\wefax_waterfall.png"
    out.save(out_path)
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
