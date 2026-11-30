"""Probe live NHK World-Japan (300 kW Yamata) & Oceania shortwave stations right now on ANT C, and record strongest AM audio."""

import wave
import numpy as np
from scipy import signal
from mirisdr_wrapper import MiriSDRDevice

STATIONS = [
    ("NHK World-Japan  9870 kHz",  9_870_000),
    ("NHK World-Japan 11815 kHz", 11_815_000),
    ("NHK World-Japan 11825 kHz", 11_825_000),
    ("NHK World-Japan 15280 kHz", 15_280_000),
    ("NHK / Asia SW    9750 kHz",  9_750_000),
    ("NHK / Asia SW    6190 kHz",  6_190_000),
    ("NHK / Asia SW    7355 kHz",  7_355_000),
    ("RNZ Pacific      9700 kHz",  9_700_000),
    ("RNZ Pacific     11725 kHz", 11_725_000),
    ("RNZ Pacific     13755 kHz", 13_755_000),
    ("Reach Beyond AU 11875 kHz", 11_875_000),
    ("Reach Beyond AU 11905 kHz", 11_905_000),
    ("Reach Beyond AU  9910 kHz",  9_910_000),
]


def demod_sw_am(iq, fs=2_000_000, offset_hz=200_000.0):
    n = np.arange(len(iq), dtype=np.float64)
    bb = iq * np.exp(-2j * np.pi * (offset_hz / fs) * n)
    # 2 MHz -> 80 kHz -> 16 kHz (25 x 5 = 125)
    x80 = bb.reshape(-1, 25).mean(axis=1)
    taps = signal.firwin(129, cutoff=4500.0, fs=80_000.0)
    x16 = signal.lfilter(taps, 1.0, x80)[::5]
    env = np.abs(x16)
    b, a = signal.butter(4, [150.0, 4200.0], btype="bandpass", fs=16_000.0)
    aud = signal.lfilter(b, a, env)[1600:]
    aud = aud - np.mean(aud)
    pk = float(np.percentile(np.abs(aud), 99.5))
    if pk > 1e-9:
        aud = np.clip(aud / pk * 0.85, -1.0, 1.0)
    return (aud * 32767.0).astype(np.int16)


def main():
    fs = 2_000_000
    offset = 200_000.0
    with MiriSDRDevice() as sdr:
        sdr.open(0)
        sdr.configure(freq_hz=9_670_000, sample_rate_hz=fs, bw_hz=1_536_000, gain_db=55, antenna="C")
        sdr.set_notch(0)
        print("Scanning NHK & Oceania SW broadcasters on ANT C (gain=55 dB)...")
        hits = []
        for name, freq_hz in STATIONS:
            sdr.set_frequency(int(freq_hz - offset))
            iq, _ = sdr.capture_async(int(fs * 0.4), discard_samples=32768)
            n = np.arange(len(iq), dtype=np.float64)
            bb40 = (iq * np.exp(-2j * np.pi * (offset / fs) * n)).reshape(-1, 50).mean(axis=1)
            f, p = signal.welch(bb40, fs=40_000, nperseg=1024, return_onesided=False)
            f = np.fft.fftshift(f); p = np.fft.fftshift(p)
            db = 10 * np.log10(np.maximum(p, 1e-18))
            carrier = float(np.max(db[np.abs(f) <= 250]))
            sideband = float(np.mean(db[(np.abs(f) >= 500) & (np.abs(f) <= 3500)]))
            floor = float(np.median(db[(np.abs(f) >= 8000) & (np.abs(f) <= 18000)]))
            snr = carrier - floor
            sb_snr = sideband - floor
            hits.append((snr, sb_snr, name, freq_hz))
            print(f"  {name:26s} | 载波 SNR: {snr:+5.1f} dB | 边带语音: {sb_snr:+5.1f} dB")

        hits.sort(reverse=True)
        # Record top NHK hit (or top overall hit > 10 dB)
        nhk_hits = [h for h in hits if "NHK" in h[2] and h[0] > 8.0]
        target = nhk_hits[0] if nhk_hits else (hits[0] if hits[0][0] > 8.0 else None)
        if target:
            snr, sb_snr, name, freq_hz = target
            print(f"\nRecording 6s AM audio of {name} (carrier +{snr:.1f} dB)...")
            sdr.set_frequency(int(freq_hz - offset))
            iq, lost = sdr.capture_async(int(fs * 6.0), discard_samples=32768)
            pcm = demod_sw_am(iq, fs=fs, offset_hz=offset)
            out_path = r"E:\SDR\sw_nhk_capture.wav"
            with wave.open(out_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm.tobytes())
            print(f"Saved {out_path} (lost={lost})")
        else:
            print("\nNo strong NHK/Oceania signal > 8 dB detected right now.")


if __name__ == "__main__":
    main()
