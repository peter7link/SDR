"""Quick probe of ANT C across MW (0.5-1.7 MHz) and HF shortwave bands (3-16 MHz)."""

import numpy as np
from scipy import signal
from mirisdr_wrapper import MiriSDRDevice


def probe_band(sdr, name, freq_hz, fs=2_000_000):
    sdr.set_frequency(freq_hz)
    iq, lost = sdr.capture_async(int(fs * 0.25), discard_samples=32768)
    iq = iq - np.mean(iq)
    freqs, psd = signal.welch(iq, fs=fs, window="hann", nperseg=4096, return_onesided=False, scaling="spectrum")
    freqs = np.fft.fftshift(freqs)
    psd = np.fft.fftshift(psd)
    dc = np.abs(freqs) < 10e3
    psd[dc] = np.median(psd[~dc])
    db = 10.0 * np.log10(np.maximum(psd, 1e-18))
    mask = np.abs(freqs) <= 0.7e6
    sub_f = (freq_hz + freqs[mask]) / 1e6
    sub_db = db[mask]
    floor = float(np.median(sub_db))
    pk_i = int(np.argmax(sub_db))
    pk_f = float(sub_f[pk_i])
    pk_snr = float(sub_db[pk_i] - floor)
    max_abs = float(np.max(np.abs(iq)))
    print(f"  {name:18s} (center {freq_hz/1e6:6.3f} MHz): floor={floor:5.1f} dB | peak {pk_f:7.3f} MHz (SNR +{pk_snr:4.1f} dB) | max|IQ|={max_abs:.3f} | lost={lost}")


def main():
    with MiriSDRDevice() as sdr:
        info = sdr.open(0)
        print(f"Opened {info['board']} ({info['vid']}:{info['pid']}), testing ANT C:")
        sdr.configure(freq_hz=7_200_000, sample_rate_hz=2_000_000, bw_hz=1_536_000, gain_db=70, antenna="C")
        for name, fc in [
            ("MW AM (1.0 MHz)", 1_000_000),
            ("60m/49m (6.0 MHz)", 6_000_000),
            ("41m SW  (7.3 MHz)", 7_300_000),
            ("31m SW  (9.6 MHz)", 9_600_000),
            ("25m SW (11.8 MHz)", 11_800_000),
            ("19m SW (15.3 MHz)", 15_300_000),
            ("FM     (98.0 MHz)", 98_000_000),
        ]:
            probe_band(sdr, name, fc)


if __name__ == "__main__":
    main()
