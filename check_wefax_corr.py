"""Check JMH & HLL2 & JJC WEFAX stations for genuine +/-400 Hz WEFAX + 2 Hz (120 RPM) line periodicity."""

import numpy as np
from scipy import signal
from mirisdr_wrapper import MiriSDRDevice

CANDIDATES = [
    ("JMH Tokyo  3622.5 kHz", 3_622_500),
    ("JMH Tokyo  7795.0 kHz", 7_795_000),
    ("HLL2 Seoul 3585.0 kHz", 3_585_000),
    ("HLL2 Seoul 5857.5 kHz", 5_857_500),
    ("HLL2 Seoul 7433.5 kHz", 7_433_500),
    ("JJC Kyodo  8467.5 kHz", 8_467_500),
]


def main():
    fs = 2_000_000
    offset = 200_000.0
    with MiriSDRDevice() as sdr:
        sdr.open(0)
        sdr.configure(freq_hz=7_595_000, sample_rate_hz=fs, bw_hz=1_536_000, gain_db=60, antenna="C")
        sdr.set_notch(0)
        for name, freq_hz in CANDIDATES:
            sdr.set_frequency(int(freq_hz - offset))
            iq, _ = sdr.capture_async(int(fs * 2.5), discard_samples=32768)  # 2.5s = 5 WEFAX lines
            n = np.arange(len(iq), dtype=np.float64)
            bb = iq * np.exp(-2j * np.pi * (offset / fs) * n)
            # 2 MHz -> 8 kHz
            bb8 = bb.reshape(-1, 250).mean(axis=1)
            taps = signal.firwin(129, cutoff=650.0, fs=8000.0)
            z = signal.lfilter(taps, 1.0, bb8)[150:]

            # Spectrum check
            f, p = signal.welch(bb8, fs=8000, nperseg=1024, return_onesided=False)
            f = np.fft.fftshift(f); p = np.fft.fftshift(p)
            db = 10 * np.log10(np.maximum(p, 1e-18))
            fl = float(np.median(db[(np.abs(f) > 1200) & (np.abs(f) < 3500)]))
            pk_w = float(np.max(db[(f >= 300) & (f <= 500)])) - fl
            pk_b = float(np.max(db[(f >= -500) & (f <= -300)])) - fl

            # Check 120 RPM (0.5s = 4000 samples) autocorrelation of demodulated frequency!
            inst_f = np.angle(z[1:] * np.conj(z[:-1])) * (8000.0 / (2 * np.pi))
            inst_f = np.clip(inst_f, -600, 600)
            inst_f -= np.mean(inst_f)
            # Autocorrelation at lag = 4000 samples (0.500s = 120 RPM!)
            a = inst_f[:-4000]
            b = inst_f[4000:]
            corr_120 = float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))
            # Also check 60 RPM (1.0s = 8000 samples)
            a60, b60 = inst_f[:-8000], inst_f[8000:]
            corr_60 = float(np.dot(a60, b60) / (np.linalg.norm(a60) * np.linalg.norm(b60) + 1e-9))

            print(
                f"  {name:22s} | 黑(-400): {pk_b:+5.1f} dB | 白(+400): {pk_w:+5.1f} dB | "
                f"120RPM相关性: {corr_120:+.3f} | 60RPM: {corr_60:+.3f}"
            )


if __name__ == "__main__":
    main()
