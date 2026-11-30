"""Quick scan of VHF Airband (118-137 MHz) with max-hold + average PSD to detect ATIS / aircraft AM voice."""

import math
import wave
import numpy as np
from scipy import signal
from PIL import Image, ImageDraw
from mirisdr_wrapper import MiriSDRDevice


def compute_psd_db(iq, fs, nfft=8192):
    iq = iq - np.mean(iq)
    freqs, psd = signal.welch(
        iq,
        fs=fs,
        window="hann",
        nperseg=nfft,
        noverlap=nfft // 2,
        return_onesided=False,
        scaling="spectrum",
    )
    freqs = np.fft.fftshift(freqs)
    psd = np.fft.fftshift(psd)
    dc_mask = np.abs(freqs) < 8e3
    valid = ~dc_mask
    psd[dc_mask] = np.interp(freqs[dc_mask], freqs[valid], psd[valid])
    return freqs, 10.0 * np.log10(np.maximum(psd, 1e-18))


def demod_am(iq, fs=2_000_000, offset_hz=250_000.0):
    # Shift desired channel to 0 Hz
    n = np.arange(len(iq), dtype=np.float64)
    iq = iq * np.exp(-2j * np.pi * (offset_hz / fs) * n)
    # Decimate 2 MHz -> 200 kHz -> 25 kHz -> 12.5 kHz
    iq = signal.decimate(iq, 10, ftype="fir")  # 200 kHz
    iq = signal.decimate(iq, 8, ftype="fir")   # 25 kHz
    # Narrow AM channel filter (+/- 5 kHz)
    taps = signal.firwin(129, cutoff=4500.0, fs=25000.0)
    iq = signal.lfilter(taps, 1.0, iq)
    # Envelope detector + highpass 250 Hz to remove DC carrier
    env = np.abs(iq)
    b, a = signal.butter(4, [250.0, 3500.0], btype="bandpass", fs=25000.0)
    audio = signal.lfilter(b, a, env)
    audio = audio[1500:]
    peak = float(np.percentile(np.abs(audio), 99.5))
    if peak > 1e-9:
        audio = np.clip(audio / peak * 0.85, -1.0, 1.0)
    return (audio * 32767.0).astype(np.int16)


def save_wav(samples_int16, fs, path):
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(fs)
        wf.writeframes(samples_int16.tobytes())


def main():
    fs = 2_000_000
    with MiriSDRDevice() as sdr:
        sdr.open(0)
        sdr.configure(freq_hz=127_500_000, sample_rate_hz=fs, bw_hz=1_536_000, gain_db=105, antenna="A")

        # 1. Full 118-137 MHz sweep (1.4 MHz steps, 0.25s per step)
        print("Scanning 118.0 - 137.0 MHz (VHF Airband)...")
        centers = np.arange(118.7e6, 136.8e6, 1.4e6)
        all_f, all_p = [], []
        for fc in centers:
            sdr.set_frequency(fc)
            iq, _ = sdr.capture_async(int(fs * 0.20), discard_samples=32768)
            freqs, psd_db = compute_psd_db(iq, fs, nfft=8192)
            mask = (freqs >= -0.7e6) & (freqs < 0.7e6)
            all_f.append((fc + freqs[mask]) / 1e6)
            all_p.append(psd_db[mask])

        f_mhz = np.concatenate(all_f)
        p_db = np.concatenate(all_p)
        floor = float(np.percentile(p_db, 40))

        # Exclude known 24 MHz crystal harmonics (120.000 MHz!) and find narrowband AM carriers (> 7 dB SNR)
        df_mhz = float(np.median(np.diff(f_mhz)))
        min_dist = max(1, int(round(0.025 / df_mhz)))
        peaks, _ = signal.find_peaks(p_db, height=floor + 7.0, distance=min_dist, prominence=5.0)
        cands = []
        for idx in peaks:
            fm = float(f_mhz[idx])
            snr = float(p_db[idx] - floor)
            # Flag exact multiples of 24 MHz / 12 MHz / 4 MHz clock spurs
            is_clock = any(abs(fm - clk) < 0.006 for clk in (120.0, 128.0, 132.0, 136.0))
            cands.append((fm, float(p_db[idx]), snr, is_clock))
        cands.sort(key=lambda x: x[2], reverse=True)

        print(f"Airband noise floor: {floor:.1f} dBFS | Found {len(cands)} narrow peaks (>7 dB SNR):")
        for fm, pwr, snr, is_clk in cands[:20]:
            tag = " [likely clock/PC spur]" if is_clk else ""
            # Snap to 25 kHz airband grid
            snapped = round(fm / 0.025) * 0.025
            print(f"  {fm:7.3f} MHz (25k grid: {snapped:7.3f}) | {pwr:6.1f} dBFS | SNR +{snr:4.1f} dB{tag}")

        # 2. Also specifically monitor known Shanghai ATIS / VOLMET / ACARS channels for 0.8s each
        known = [
            ("ATIS/VOLMET 127.600", 127.600e6),
            ("ATIS ZSSS 127.650", 127.650e6),
            ("ATIS ZSPD 127.850", 127.850e6),
            ("ATIS ZSPD 126.250", 126.250e6),
            ("ATIS ZSSS 132.450", 132.450e6),
            ("ACARS 131.450", 131.450e6),
            ("ACARS 131.550", 131.550e6),
        ]
        print("\nChecking key Shanghai ATIS / VOLMET / ACARS frequencies:")
        best_atis = None
        for name, freq_hz in known:
            offset = 250_000.0
            sdr.set_frequency(int(freq_hz - offset))
            iq, _ = sdr.capture_async(int(fs * 0.5), discard_samples=32768)
            freqs, psd_db = compute_psd_db(iq, fs, nfft=8192)
            # Measure power within +/- 4 kHz of offset vs surrounding +/- 100 kHz
            sig_mask = np.abs(freqs - offset) <= 4e3
            bg_mask = (np.abs(freqs - offset) >= 20e3) & (np.abs(freqs - offset) <= 120e3)
            sig_pk = float(np.max(psd_db[sig_mask]))
            bg_med = float(np.median(psd_db[bg_mask]))
            snr = sig_pk - bg_med
            print(f"  {name:22s}: carrier SNR = {snr:+5.1f} dB (peak {sig_pk:.1f} vs floor {bg_med:.1f} dBFS)")
            if "ATIS" in name and snr > 6.0:
                if best_atis is None or snr > best_atis[2]:
                    best_atis = (name, freq_hz, snr)

        if best_atis:
            name, freq_hz, snr = best_atis
            print(f"\nStrong ATIS signal found on {name} (+{snr:.1f} dB)! Recording 6s AM audio...")
            offset = 250_000.0
            sdr.set_frequency(int(freq_hz - offset))
            iq, lost = sdr.capture_async(int(fs * 6.0), discard_samples=65536)
            audio = demod_am(iq, fs=fs, offset_hz=offset)
            wav_path = r"E:\SDR\airband_atis.wav"
            save_wav(audio, 25000, wav_path)
            print(f"Saved {wav_path} (lost={lost})")
        else:
            print("\nNo continuous ATIS carrier above +6 dB SNR detected on the short indoor wire.")


if __name__ == "__main__":
    main()
