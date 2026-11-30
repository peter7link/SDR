"""Probe active East Asian HF WEFAX stations on ANT C right now."""

import numpy as np
from scipy import signal
from mirisdr_wrapper import MiriSDRDevice

STATIONS = [
    ("JMH Tokyo (3.6 MHz)",  3_622_500),
    ("JMH Tokyo (7.8 MHz)",  7_795_000),
    ("JMH Tokyo (14.0 MHz)", 13_988_500),
    ("HLL2 Seoul (3.6 MHz)", 3_585_000),
    ("HLL2 Seoul (5.9 MHz)", 5_857_500),
    ("HLL2 Seoul (7.4 MHz)", 7_433_500),
    ("HLL2 Seoul (9.2 MHz)", 9_165_000),
    ("JJC Kyodo (4.3 MHz)",  4_316_000),
    ("JJC Kyodo (8.5 MHz)",  8_467_500),
    ("JJC Kyodo (12.7 MHz)", 12_745_500),
    ("BAF Beijing (5.5 MHz)", 5_526_900),
    ("BAF Beijing (8.1 MHz)", 8_121_900),
    ("BAF Beijing (10.1 MHz)", 10_116_900),
]


def main():
    fs = 2_000_000
    offset = 200_000.0
    with MiriSDRDevice() as sdr:
        info = sdr.open(0)
        cfg = sdr.configure(freq_hz=7_595_000, sample_rate_hz=fs, bw_hz=1_536_000, gain_db=50, antenna="C")
        sdr.set_notch(0)
        print(f"Probing HF WEFAX on {info['board']} ANT C (gain={cfg['gain_db']} dB)...")
        print("-" * 82)
        results = []
        for name, freq_hz in STATIONS:
            sdr.set_frequency(int(freq_hz - offset))
            iq, lost = sdr.capture_async(int(fs * 0.6), discard_samples=32768)
            max_abs = float(np.max(np.abs(iq)))
            # Downconvert to baseband around freq_hz -> decimate 2 MHz -> 20 kHz (100x)
            n = np.arange(len(iq), dtype=np.float64)
            bb = iq * np.exp(-2j * np.pi * (offset / fs) * n)
            bb20 = bb.reshape(-1, 100).mean(axis=1)  # 20 kHz complex
            freqs, psd = signal.welch(bb20, fs=20_000, window="hann", nperseg=1024, return_onesided=False, scaling="spectrum")
            freqs = np.fft.fftshift(freqs)
            psd = np.fft.fftshift(psd)
            db = 10.0 * np.log10(np.maximum(psd, 1e-18))

            # WEFAX black = -400 Hz, white = +400 Hz
            w_black = float(np.max(db[(freqs >= -480) & (freqs <= -320)]))
            w_white = float(np.max(db[(freqs >= 320) & (freqs <= 480)]))
            w_mid   = float(np.max(db[(freqs >= -250) & (freqs <= 250)]))
            bg      = float(np.median(db[(np.abs(freqs) >= 1800) & (np.abs(freqs) <= 6000)]))
            snr_w = w_white - bg
            snr_b = w_black - bg
            score = max(snr_w, snr_b)
            results.append((score, name, freq_hz, snr_b, snr_w, w_mid - bg, max_abs))
            print(
                f"  {name:24s} ({freq_hz/1e3:8.1f} kHz) | "
                f"黑(-400Hz): {snr_b:+5.1f} dB | 白(+400Hz): {snr_w:+5.1f} dB | "
                f"中(0Hz): {w_mid-bg:+5.1f} dB | max|IQ|={max_abs:.2f}"
            )

        results.sort(reverse=True)
        print("-" * 82)
        print("Top candidates:")
        for r in results[:4]:
            print(f"  {r[1]} ({r[2]/1e3:.1f} kHz): best WEFAX tone SNR = {r[0]:+.1f} dB")


if __name__ == "__main__":
    main()
