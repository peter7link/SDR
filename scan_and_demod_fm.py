"""Scan 87.5-108 MHz FM band using open-source libmirisdr-6, plot spectrum, and demodulate strongest station."""

import math
import wave
import numpy as np
from scipy import signal
from PIL import Image, ImageDraw
from mirisdr_wrapper import MiriSDRDevice


def compute_psd_db(iq, fs, nfft=4096):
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
    # Interpolate over the +/-12 kHz zero-IF DC region so LO leakage never creates fake spikes
    dc_mask = np.abs(freqs) < 12e3
    valid = ~dc_mask
    psd[dc_mask] = np.interp(freqs[dc_mask], freqs[valid], psd[valid])
    psd_db = 10.0 * np.log10(np.maximum(psd, 1e-18))
    return freqs, psd_db


def score_fm_wideband(f_mhz, p_db):
    """Score real WBFM broadcast energy using a ~100 kHz median/mean window (ignores narrow clock spurs!)."""
    df_mhz = float(np.median(np.diff(f_mhz)))
    # Use rolling 80 kHz median filter: rejects 1-bin clock spurs like 96.0 MHz while preserving 150 kHz FM humps!
    win = max(5, int(round(0.08 / df_mhz)) | 1)
    wide_db = signal.medfilt(p_db, kernel_size=win)
    noise = float(np.percentile(wide_db, 25))
    peak = float(np.max(wide_db))
    return peak - noise, noise, wide_db


def scan_fm_band(sdr, fs=2_000_000):
    centers = np.arange(88.2e6, 108.0e6, 1.4e6)
    all_freqs = []
    all_db = []
    for fc in centers:
        sdr.set_frequency(fc)
        iq, _ = sdr.capture_async(int(fs * 0.10), discard_samples=32768)
        freqs, psd_db = compute_psd_db(iq, fs, nfft=4096)
        mask = (freqs >= -0.7e6) & (freqs < 0.7e6)
        all_freqs.append((fc + freqs[mask]) / 1e6)
        all_db.append(psd_db[mask])

    return np.concatenate(all_freqs), np.concatenate(all_db)


def find_fm_stations(f_mhz, p_db, min_snr_db=4.5):
    _, noise_floor, wide_db = score_fm_wideband(f_mhz, p_db)
    df_mhz = float(np.median(np.diff(f_mhz)))
    min_dist = max(1, int(round(0.25 / df_mhz)))
    peaks, _ = signal.find_peaks(
        wide_db,
        height=noise_floor + min_snr_db,
        distance=min_dist,
        prominence=3.0,
    )
    stations = []
    for idx in peaks:
        freq = float(f_mhz[idx])
        freq_snap = round(freq, 1)
        pwr = float(wide_db[idx])
        snr = pwr - noise_floor
        stations.append((freq_snap, freq, pwr, snr))
    stations.sort(key=lambda x: x[3], reverse=True)
    return noise_floor, wide_db, stations


def save_spectrum_png(f_mhz, p_db, wide_db, noise_floor, stations, antenna, gain_db, out_path):
    W, H = 1400, 620
    ML, MR, MT, MB = 75, 30, 50, 60
    PW, PH = W - ML - MR, H - MT - MB

    img = Image.new("RGB", (W, H), (18, 22, 30))
    draw = ImageDraw.Draw(img)

    f_min, f_max = float(f_mhz[0]), float(f_mhz[-1])
    y_min = math.floor((noise_floor - 8.0) / 10.0) * 10.0
    y_max = math.ceil((float(np.percentile(p_db, 99.8)) + 12.0) / 10.0) * 10.0
    if y_max - y_min < 40:
        y_max = y_min + 40

    def fx(f):
        return ML + (f - f_min) / (f_max - f_min) * PW

    def fy(db):
        db = max(y_min, min(y_max, db))
        return MT + (y_max - db) / (y_max - y_min) * PH

    for db in range(int(y_min), int(y_max) + 1, 10):
        y = fy(db)
        draw.line([(ML, y), (ML + PW, y)], fill=(40, 48, 62), width=1)
        draw.text((12, y - 6), f"{db:4d} dB", fill=(170, 180, 195))

    for f in range(int(math.ceil(f_min)), int(math.floor(f_max)) + 1, 1):
        x = fx(f)
        color = (52, 62, 80) if f % 2 == 0 else (30, 36, 48)
        draw.line([(x, MT), (x, MT + PH)], fill=color, width=1)
        if f % 2 == 0:
            draw.text((x - 14, MT + PH + 10), f"{f} MHz", fill=(170, 180, 195))

    draw.rectangle([ML, MT, ML + PW, MT + PH], outline=(95, 110, 135), width=1)

    pts_raw = []
    pts_wide = []
    for px in range(PW):
        i0 = int(px / PW * len(f_mhz))
        i1 = max(i0 + 1, int((px + 1) / PW * len(f_mhz)))
        pts_raw.append((ML + px, fy(float(np.mean(p_db[i0:i1])))))
        pts_wide.append((ML + px, fy(float(np.max(wide_db[i0:i1])))))

    if len(pts_raw) >= 2:
        draw.line(pts_raw, fill=(45, 130, 185), width=1)
        draw.line(pts_wide, fill=(85, 230, 255), width=2)

    for freq_snap, freq_raw, power, snr in stations[:14]:
        x = fx(freq_raw)
        y = fy(power)
        draw.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(255, 196, 60))
        draw.text((x - 18, max(MT + 4, y - 18)), f"{freq_snap:.1f}", fill=(255, 225, 120))

    title = (
        f"Open-Source libmirisdr-6 + Python (NO SDRplay API/SDRuno) | "
        f"FM 87.5-108 MHz | Ant {antenna} | Gain {gain_db} dB | Floor {noise_floor:.1f} dBFS"
    )
    draw.text((ML, 16), title, fill=(235, 242, 255))
    img.save(out_path)


def demodulate_wbfm(iq, fs=2_000_000, deemph_us=50.0):
    iq = iq - np.mean(iq)
    decim1 = 8
    fs1 = fs / decim1  # 250 kHz
    taps1 = signal.firwin(129, cutoff=95e3, fs=fs)
    iq_filt = signal.lfilter(taps1, 1.0, iq)[::decim1]

    phase_diff = np.angle(iq_filt[1:] * np.conj(iq_filt[:-1]))

    tau = deemph_us * 1e-6
    alpha = 1.0 / (fs1 * tau + 1.0)
    audio_deemph = signal.lfilter([alpha], [1.0, -(1.0 - alpha)], phase_diff)

    taps_aud = signal.firwin(129, cutoff=15e3, fs=fs1)
    audio_lp = signal.lfilter(taps_aud, 1.0, audio_deemph)
    audio = signal.resample_poly(audio_lp, up=24, down=125)  # 250k -> 48k

    # Discard initial filter transient
    audio = audio[2400:]
    audio = audio - np.mean(audio)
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
        devs = sdr.list_devices()
        if not devs:
            raise RuntimeError("No MiriSDR devices found on USB!")
        info = sdr.open(0)
        print(f"Opened: {info['board']} ({info['vid']}:{info['pid']}) | Serial: {info['serial']}")

        cfg = sdr.configure(freq_hz=101_700_000, sample_rate_hz=fs, bw_hz=1_536_000, gain_db=105, antenna="A")
        print(f"Stream config: fs={cfg['sample_rate']} Hz | format={cfg['format']} | gain={cfg['gain_db']} dB")

        # Probe Antennas A, B, C around 101.7 MHz & 94.0 MHz using wideband FM metric
        ant_scores = {}
        for ant in ("A", "B", "C"):
            sdr.set_antenna(ant)
            best_ant_snr = -999.0
            max_abs = 0.0
            for fc in (94.0e6, 101.7e6, 107.0e6):
                sdr.set_frequency(fc)
                iq, lost = sdr.capture_async(int(fs * 0.08), discard_samples=32768)
                max_abs = max(max_abs, float(np.max(np.abs(iq))))
                freqs, psd_db = compute_psd_db(iq, fs, nfft=4096)
                mask = np.abs(freqs) <= 0.7e6
                snr, _, _ = score_fm_wideband((fc + freqs[mask]) / 1e6, psd_db[mask])
                best_ant_snr = max(best_ant_snr, snr)
            ant_scores[ant] = best_ant_snr
            print(f"  Antenna {ant}: wideband FM SNR = +{best_ant_snr:4.1f} dB (max |IQ| = {max_abs:.3f})")

        best_ant = max(ant_scores, key=ant_scores.get)
        sdr.set_antenna(best_ant)
        gain_now = sdr.get_gain()
        print(f"Selected Antenna {best_ant} (gain = {gain_now} dB)")

        # If clipping at 105 dB, back off slightly
        sdr.set_frequency(101.7e6)
        iq_chk, _ = sdr.capture_async(int(fs * 0.05), discard_samples=32768)
        if float(np.max(np.abs(iq_chk))) > 0.90:
            sdr.set_gain(85)
            gain_now = sdr.get_gain()
            print(f"Adjusted gain to {gain_now} dB to avoid ADC clipping.")

        print("Scanning 87.5 - 108.0 MHz...")
        f_mhz, p_db = scan_fm_band(sdr, fs=fs)
        noise_floor, wide_db, stations = find_fm_stations(f_mhz, p_db, min_snr_db=4.5)
        print(f"Noise floor: {noise_floor:.1f} dBFS | Found {len(stations)} FM broadcast stations:")
        for i, (f_snap, f_raw, pwr, snr) in enumerate(stations[:15], 1):
            print(f"  {i:2d}. {f_snap:5.1f} MHz (center {f_raw:6.3f} MHz) | {pwr:6.1f} dBFS | SNR +{snr:4.1f} dB")

        spec_path = r"E:\SDR\fm_spectrum.png"
        save_spectrum_png(f_mhz, p_db, wide_db, noise_floor, stations, best_ant, gain_now, spec_path)
        print(f"Saved spectrum image: {spec_path}")

        if stations:
            target_mhz = stations[0][0]
            print(f"Tuning to strongest station {target_mhz:.1f} MHz and recording 5.0s WBFM audio (async gapless)...")
            offset_hz = 250_000.0
            sdr.set_frequency(int(target_mhz * 1e6 - offset_hz))
            iq, lost = sdr.capture_async(int(fs * 5.0), discard_samples=65536)
            print(f"Captured {len(iq):,} I/Q samples (lost={lost})")
            n = np.arange(len(iq), dtype=np.float64)
            iq_shifted = iq * np.exp(-2j * np.pi * (offset_hz / fs) * n)
            audio = demodulate_wbfm(iq_shifted, fs=fs)
            wav_path = r"E:\SDR\fm_capture.wav"
            save_wav(audio, 48000, wav_path)
            rms = float(np.sqrt(np.mean((audio.astype(np.float32) / 32768.0) ** 2)))
            print(f"Saved demodulated FM audio: {wav_path} (RMS={rms:.3f}, 5.0s @ 48 kHz)")
        else:
            print("No FM stations above threshold detected.")


if __name__ == "__main__":
    main()
