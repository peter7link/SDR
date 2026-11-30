"""Pure-Python CFFI wrapper for open-source libmirisdr-6 (zero SDRplay API/software needed)."""

import os
import time
import numpy as np
from cffi import FFI

CDEF = r"""
typedef struct mirisdr_dev mirisdr_dev_t;

typedef struct mirisdr_receiver {
    uint16_t    vid, pid;
    char        serial[128];
    char        usb_port[48];
    const char *manufacturer;
    const char *product;
    const char *name;
    int         hw_flavour;
    uint32_t    serial_from_eeprom;
    uint32_t    reserved[31];
} mirisdr_receiver_t;

typedef struct mirisdr_fw_patch {
    unsigned int fields;
    uint16_t     vid;
    uint16_t     pid;
    char         serial[13];
    int          self_powered;
    int          max_ma;
    uint32_t     reserved[8];
} mirisdr_fw_patch_t;

typedef struct mirisdr_open_config {
    uint32_t           index;
    const char        *serial;
    const char        *usb_port;
    int                fd;
    const uint8_t     *firmware;
    uint32_t           firmware_size;
    const char        *firmware_path;
    int                firmware_ids;
    mirisdr_fw_patch_t firmware_patch;
    int                keep_running;
    int                external_tuner;
    uint8_t            gpio_input_mask;
    int                hw_flavour;
    uint32_t           flags;
    uint32_t           reserved[31];
} mirisdr_open_config_t;

typedef void (*mirisdr_read_async_cb_t)(unsigned char *buf, uint32_t len, void *ctx);

typedef struct mirisdr_stream_stats {
    uint64_t samples;
    uint64_t lost;
    uint64_t gaps;
    uint64_t jitter;
    uint64_t resyncs;
    uint64_t index;
    uint64_t filled;
    uint32_t reserved[32];
} mirisdr_stream_stats_t;

int mirisdr_list_receivers(const char *serial, const char *usb_port, mirisdr_receiver_t *out, int max);
void mirisdr_open_config_default(mirisdr_open_config_t *cfg);
int mirisdr_open_ex(mirisdr_dev_t **p, const mirisdr_open_config_t *cfg);
int mirisdr_close(mirisdr_dev_t *p);
const char *mirisdr_get_board_name(mirisdr_dev_t *p);
int mirisdr_get_usb_ids(mirisdr_dev_t *p, uint16_t *vid, uint16_t *pid);
int mirisdr_get_serial(mirisdr_dev_t *p, char *out, int len);

int mirisdr_set_transfer(mirisdr_dev_t *p, const char *v);
int mirisdr_set_sample_format(mirisdr_dev_t *p, const char *v);
const char *mirisdr_get_sample_format_selected(mirisdr_dev_t *p);
int mirisdr_set_sample_rate(mirisdr_dev_t *p, uint32_t rate);
uint32_t mirisdr_get_sample_rate(mirisdr_dev_t *p);
int mirisdr_set_center_freq(mirisdr_dev_t *p, uint32_t freq);
uint32_t mirisdr_get_center_freq(mirisdr_dev_t *p);
int mirisdr_set_if_freq(mirisdr_dev_t *p, uint32_t freq);
int mirisdr_set_bandwidth(mirisdr_dev_t *p, uint32_t bw);
int mirisdr_set_tuner_gain(mirisdr_dev_t *p, int gain);
int mirisdr_get_tuner_gain(mirisdr_dev_t *p);
int mirisdr_set_lna_gain(mirisdr_dev_t *p, int gain);
int mirisdr_set_mixer_gain(mirisdr_dev_t *p, int gain);
int mirisdr_set_baseband_gain(mirisdr_dev_t *p, int gain);
int mirisdr_set_antenna(mirisdr_dev_t *p, int antenna);
int mirisdr_get_antenna(mirisdr_dev_t *p);
int mirisdr_set_notch(mirisdr_dev_t *p, int notches);
int mirisdr_get_notch(mirisdr_dev_t *p);
int mirisdr_reset(mirisdr_dev_t *p);
int mirisdr_set_endpoint_halt(mirisdr_dev_t *p, int on);
int mirisdr_reset_buffer(mirisdr_dev_t *p);
int mirisdr_read_sync(mirisdr_dev_t *p, void *buf, int len, int *n_read);
int mirisdr_read_async(mirisdr_dev_t *p, mirisdr_read_async_cb_t cb, void *ctx, uint32_t num, uint32_t len);
int mirisdr_cancel_async(mirisdr_dev_t *p);
int mirisdr_get_stream_stats(mirisdr_dev_t *p, mirisdr_stream_stats_t *s);
"""

ANTENNA_MAP = {"A": 0, "B": 1, "C": 2}


class MiriSDRError(RuntimeError):
    """Base exception for all MiriSDR / RSPdx errors."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class SDRDriverError(MiriSDRError):
    """Failed to load mirisdr.dll / libusb-1.0.dll."""


class SDRNotFoundError(MiriSDRError):
    """No compatible SDR device detected or requested device index is out of range."""


class SDROpenError(MiriSDRError):
    """Device was detected on USB, but could not be opened (busy, driver mismatch, etc.)."""


class SDRConfigError(MiriSDRError):
    """Failed to configure SDR frequency, sample rate, gain, bandwidth, or antenna."""


class SDRStreamError(MiriSDRError):
    """USB IQ streaming failed or device was disconnected during capture."""


class MiriSDRDevice:
    def __init__(self, bin_dir=None):
        if bin_dir is None:
            bin_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin")
        dll_path = os.path.join(bin_dir, "mirisdr.dll")
        if not os.path.isfile(dll_path):
            raise SDRDriverError(f"找不到驱动动态库：{dll_path}")
        if hasattr(os, "add_dll_directory"):
            self._dll_dir_handle = os.add_dll_directory(bin_dir)
        self.ffi = FFI()
        self.ffi.cdef(CDEF)
        try:
            self.lib = self.ffi.dlopen(dll_path)
        except OSError as exc:
            raise SDRDriverError(f"加载驱动库失败（{dll_path}）：{exc}") from exc
        self.dev = None

    def list_devices(self):
        rx = self.ffi.new("mirisdr_receiver_t[8]")
        n = self.lib.mirisdr_list_receivers(self.ffi.NULL, self.ffi.NULL, rx, 8)
        if n < 0:
            raise MiriSDRError("枚举 USB SDR 设备失败（mirisdr_list_receivers）", code=n)
        out = []
        for i in range(min(n, 8)):
            out.append({
                "vid": f"{rx[i].vid:04x}",
                "pid": f"{rx[i].pid:04x}",
                "serial": self.ffi.string(rx[i].serial).decode("ascii", "replace"),
                "usb_port": self.ffi.string(rx[i].usb_port).decode("ascii", "replace"),
                "product": self.ffi.string(rx[i].product).decode("ascii", "replace") if rx[i].product else "",
                "name": self.ffi.string(rx[i].name).decode("ascii", "replace") if rx[i].name else "",
                "hw_flavour": int(rx[i].hw_flavour),
            })
        return out

    def open(self, index=0):
        devices = self.list_devices()
        if not devices:
            raise SDRNotFoundError("未检测到已连接的 MiriSDR / RSPdx 设备", code=-1)
        if index < 0 or index >= len(devices):
            raise SDRNotFoundError(
                f"设备索引 {index} 超出范围（当前仅检测到 {len(devices)} 台设备）",
                code=-1,
            )

        cfg = self.ffi.new("mirisdr_open_config_t*")
        self.lib.mirisdr_open_config_default(cfg)
        cfg.index = int(index)
        dev_ptr = self.ffi.new("mirisdr_dev_t**")
        r = self.lib.mirisdr_open_ex(dev_ptr, cfg)
        if r < 0:
            raise SDROpenError(f"打开 SDR 设备 #{index} 失败（mirisdr_open_ex 返回 {r}）", code=r)
        self.dev = dev_ptr[0]

        vid = self.ffi.new("uint16_t*")
        pid = self.ffi.new("uint16_t*")
        self.lib.mirisdr_get_usb_ids(self.dev, vid, pid)
        ser_buf = self.ffi.new("char[64]")
        self.lib.mirisdr_get_serial(self.dev, ser_buf, 64)
        bname = self.lib.mirisdr_get_board_name(self.dev)
        return {
            "vid": f"{vid[0]:04x}",
            "pid": f"{pid[0]:04x}",
            "serial": self.ffi.string(ser_buf).decode("ascii", "replace"),
            "board": self.ffi.string(bname).decode("ascii", "replace") if bname else "unknown",
        }

    def configure(self, freq_hz=98.0e6, sample_rate_hz=2_000_000, bw_hz=1_536_000, gain_db=95, antenna="A"):
        if self.lib.mirisdr_set_transfer(self.dev, b"BULK") < 0:
            raise SDRConfigError("mirisdr_set_transfer(BULK) failed")
        if self.lib.mirisdr_set_sample_format(self.dev, b"AUTO") < 0:
            raise SDRConfigError("mirisdr_set_sample_format(AUTO) failed")
        if self.lib.mirisdr_set_if_freq(self.dev, 0) < 0:
            raise SDRConfigError("mirisdr_set_if_freq(0) failed")
        if self.lib.mirisdr_set_sample_rate(self.dev, int(sample_rate_hz)) < 0:
            raise SDRConfigError("mirisdr_set_sample_rate failed")
        if self.lib.mirisdr_set_bandwidth(self.dev, int(bw_hz)) < 0:
            raise SDRConfigError("mirisdr_set_bandwidth failed")
        self.set_notch(0)
        self.set_antenna(antenna)
        self.set_frequency(freq_hz)
        self.set_gain(gain_db)
        self.lib.mirisdr_reset_buffer(self.dev)
        fmt = self.lib.mirisdr_get_sample_format_selected(self.dev)
        return {
            "sample_rate": int(self.lib.mirisdr_get_sample_rate(self.dev)),
            "format": self.ffi.string(fmt).decode("ascii", "replace") if fmt else "",
            "gain_db": int(self.lib.mirisdr_get_tuner_gain(self.dev)),
        }

    def set_frequency(self, freq_hz):
        if self.lib.mirisdr_set_center_freq(self.dev, int(freq_hz)) < 0:
            raise SDRConfigError(f"mirisdr_set_center_freq({freq_hz}) failed")
        time.sleep(0.02)

    def set_gain(self, gain_db):
        if self.lib.mirisdr_set_tuner_gain(self.dev, int(gain_db)) < 0:
            raise SDRConfigError(f"mirisdr_set_tuner_gain({gain_db}) failed")

    def get_gain(self):
        return int(self.lib.mirisdr_get_tuner_gain(self.dev))

    def set_antenna(self, antenna):
        ant_id = ANTENNA_MAP[antenna.upper()]
        if self.lib.mirisdr_set_antenna(self.dev, ant_id) < 0:
            raise SDRConfigError(f"mirisdr_set_antenna({antenna}) failed")
        time.sleep(0.02)

    def set_notch(self, mask):
        self.lib.mirisdr_set_notch(self.dev, int(mask))

    def capture_async(self, num_samples, discard_samples=65536):
        """Gapless async capture using 32 queued USB bulk transfers."""
        need_bytes = (int(num_samples) + int(discard_samples)) * 4
        chunks = []
        state = {"got": 0, "lost": 0, "done": False}
        stats = self.ffi.new("mirisdr_stream_stats_t*")

        @self.ffi.callback("void(unsigned char*, uint32_t, void*)")
        def _cb(buf, length, ctx):
            if state["done"] or length == 0:
                return
            chunks.append(bytes(self.ffi.buffer(buf, length)))
            state["got"] += length
            if state["got"] >= need_bytes:
                self.lib.mirisdr_get_stream_stats(self.dev, stats)
                state["lost"] = int(stats.lost)
                state["done"] = True
                self.lib.mirisdr_cancel_async(self.dev)

        r = self.lib.mirisdr_read_async(self.dev, _cb, self.ffi.NULL, 0, 0)
        if r < 0:
            raise SDRStreamError(f"USB 异步采集失败（mirisdr_read_async 返回 {r}）", code=r)

        raw = b"".join(chunks)
        iq_i16 = np.frombuffer(raw, dtype=np.int16)
        start = int(discard_samples) * 2
        end = start + int(num_samples) * 2
        iq_i16 = iq_i16[start:end]
        i = iq_i16[0::2].astype(np.float32)
        q = iq_i16[1::2].astype(np.float32)
        return (i + 1j * q) / 32768.0, state["lost"]

    def close(self):
        if self.dev is not None:
            self.lib.mirisdr_close(self.dev)
            self.dev = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
