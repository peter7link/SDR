"""Minimal pure-Python wrapper for SDRplay API v3.x via CFFI (no SDRuno/SDRconnect GUI needed)."""

import os
import threading
import time
import numpy as np
from cffi import FFI

DEFAULT_DLL_PATHS = [
    r"D:\Program Files\SDRplay\API\x64\sdrplay_api.dll",
    r"C:\Program Files\SDRplay\API\x64\sdrplay_api.dll",
]

CDEF = r"""
typedef void *HANDLE;

// ---- sdrplay_api_tuner.h ----
typedef enum {
    sdrplay_api_BW_Undefined = 0,
    sdrplay_api_BW_0_200     = 200,
    sdrplay_api_BW_0_300     = 300,
    sdrplay_api_BW_0_600     = 600,
    sdrplay_api_BW_1_536     = 1536,
    sdrplay_api_BW_5_000     = 5000,
    sdrplay_api_BW_6_000     = 6000,
    sdrplay_api_BW_7_000     = 7000,
    sdrplay_api_BW_8_000     = 8000
} sdrplay_api_Bw_MHzT;

typedef enum {
    sdrplay_api_IF_Undefined = -1,
    sdrplay_api_IF_Zero      = 0,
    sdrplay_api_IF_0_450     = 450,
    sdrplay_api_IF_1_620     = 1620,
    sdrplay_api_IF_2_048     = 2048
} sdrplay_api_If_kHzT;

typedef enum {
    sdrplay_api_LO_Undefined = 0,
    sdrplay_api_LO_Auto      = 1,
    sdrplay_api_LO_120MHz    = 2,
    sdrplay_api_LO_144MHz    = 3,
    sdrplay_api_LO_168MHz    = 4
} sdrplay_api_LoModeT;

typedef enum {
    sdrplay_api_EXTENDED_MIN_GR = 0,
    sdrplay_api_NORMAL_MIN_GR   = 20
} sdrplay_api_MinGainReductionT;

typedef enum {
    sdrplay_api_Tuner_Neither  = 0,
    sdrplay_api_Tuner_A        = 1,
    sdrplay_api_Tuner_B        = 2,
    sdrplay_api_Tuner_Both     = 3
} sdrplay_api_TunerSelectT;

typedef struct {
    float curr;
    float max;
    float min;
} sdrplay_api_GainValuesT;

typedef struct {
    int gRdB;
    unsigned char LNAstate;
    unsigned char syncUpdate;
    sdrplay_api_MinGainReductionT minGr;
    sdrplay_api_GainValuesT gainVals;
} sdrplay_api_GainT;

typedef struct {
    double rfHz;
    unsigned char syncUpdate;
} sdrplay_api_RfFreqT;

typedef struct {
    unsigned char dcCal;
    unsigned char speedUp;
    int trackTime;
    int refreshRateTime;
} sdrplay_api_DcOffsetTunerT;

typedef struct {
    sdrplay_api_Bw_MHzT bwType;
    sdrplay_api_If_kHzT ifType;
    sdrplay_api_LoModeT loMode;
    sdrplay_api_GainT gain;
    sdrplay_api_RfFreqT rfFreq;
    sdrplay_api_DcOffsetTunerT dcOffsetTuner;
} sdrplay_api_TunerParamsT;

// ---- sdrplay_api_control.h ----
typedef enum {
    sdrplay_api_AGC_DISABLE  = 0,
    sdrplay_api_AGC_100HZ    = 1,
    sdrplay_api_AGC_50HZ     = 2,
    sdrplay_api_AGC_5HZ      = 3,
    sdrplay_api_AGC_CTRL_EN  = 4
} sdrplay_api_AgcControlT;

typedef enum {
    sdrplay_api_ADSB_DECIMATION                  = 0,
    sdrplay_api_ADSB_NO_DECIMATION_LOWPASS       = 1,
    sdrplay_api_ADSB_NO_DECIMATION_BANDPASS_2MHZ = 2,
    sdrplay_api_ADSB_NO_DECIMATION_BANDPASS_3MHZ = 3
} sdrplay_api_AdsbModeT;

typedef struct {
    unsigned char DCenable;
    unsigned char IQenable;
} sdrplay_api_DcOffsetT;

typedef struct {
    unsigned char enable;
    unsigned char decimationFactor;
    unsigned char wideBandSignal;
} sdrplay_api_DecimationT;

typedef struct {
    sdrplay_api_AgcControlT enable;
    int setPoint_dBfs;
    unsigned short attack_ms;
    unsigned short decay_ms;
    unsigned short decay_delay_ms;
    unsigned short decay_threshold_dB;
    int syncUpdate;
} sdrplay_api_AgcT;

typedef struct {
    sdrplay_api_DcOffsetT dcOffset;
    sdrplay_api_DecimationT decimation;
    sdrplay_api_AgcT agc;
    sdrplay_api_AdsbModeT adsbMode;
} sdrplay_api_ControlParamsT;

// ---- sdrplay_api_rsp1a.h ----
typedef struct {
    unsigned char rfNotchEnable;
    unsigned char rfDabNotchEnable;
} sdrplay_api_Rsp1aParamsT;

typedef struct {
    unsigned char biasTEnable;
} sdrplay_api_Rsp1aTunerParamsT;

// ---- sdrplay_api_rsp2.h ----
typedef enum {
    sdrplay_api_Rsp2_ANTENNA_A = 5,
    sdrplay_api_Rsp2_ANTENNA_B = 6
} sdrplay_api_Rsp2_AntennaSelectT;

typedef enum {
    sdrplay_api_Rsp2_AMPORT_1 = 1,
    sdrplay_api_Rsp2_AMPORT_2 = 0
} sdrplay_api_Rsp2_AmPortSelectT;

typedef struct {
    unsigned char extRefOutputEn;
} sdrplay_api_Rsp2ParamsT;

typedef struct {
    unsigned char biasTEnable;
    sdrplay_api_Rsp2_AmPortSelectT amPortSel;
    sdrplay_api_Rsp2_AntennaSelectT antennaSel;
    unsigned char rfNotchEnable;
} sdrplay_api_Rsp2TunerParamsT;

// ---- sdrplay_api_rspDuo.h ----
typedef enum {
    sdrplay_api_RspDuoMode_Unknown      = 0,
    sdrplay_api_RspDuoMode_Single_Tuner = 1,
    sdrplay_api_RspDuoMode_Dual_Tuner   = 2,
    sdrplay_api_RspDuoMode_Master       = 4,
    sdrplay_api_RspDuoMode_Slave        = 8
} sdrplay_api_RspDuoModeT;

typedef enum {
    sdrplay_api_RspDuo_AMPORT_1 = 1,
    sdrplay_api_RspDuo_AMPORT_2 = 0
} sdrplay_api_RspDuo_AmPortSelectT;

typedef struct {
    int extRefOutputEn;
} sdrplay_api_RspDuoParamsT;

typedef struct {
    unsigned char resetGainUpdate;
    unsigned char resetRfUpdate;
} sdrplay_api_RspDuo_ResetSlaveFlagsT;

typedef struct {
    unsigned char biasTEnable;
    sdrplay_api_RspDuo_AmPortSelectT tuner1AmPortSel;
    unsigned char tuner1AmNotchEnable;
    unsigned char rfNotchEnable;
    unsigned char rfDabNotchEnable;
    sdrplay_api_RspDuo_ResetSlaveFlagsT resetSlaveFlags;
} sdrplay_api_RspDuoTunerParamsT;

// ---- sdrplay_api_rspDx.h ----
typedef enum {
    sdrplay_api_RspDx_ANTENNA_A = 0,
    sdrplay_api_RspDx_ANTENNA_B = 1,
    sdrplay_api_RspDx_ANTENNA_C = 2
} sdrplay_api_RspDx_AntennaSelectT;

typedef enum {
    sdrplay_api_RspDx_HDRMODE_BW_0_200 = 0,
    sdrplay_api_RspDx_HDRMODE_BW_0_500 = 1,
    sdrplay_api_RspDx_HDRMODE_BW_1_200 = 2,
    sdrplay_api_RspDx_HDRMODE_BW_1_700 = 3
} sdrplay_api_RspDx_HdrModeBwT;

typedef struct {
    unsigned char hdrEnable;
    unsigned char biasTEnable;
    sdrplay_api_RspDx_AntennaSelectT antennaSel;
    unsigned char rfNotchEnable;
    unsigned char rfDabNotchEnable;
} sdrplay_api_RspDxParamsT;

typedef struct {
    sdrplay_api_RspDx_HdrModeBwT hdrBw;
} sdrplay_api_RspDxTunerParamsT;

// ---- sdrplay_api_dev.h ----
typedef enum {
    sdrplay_api_ISOCH = 0,
    sdrplay_api_BULK  = 1
} sdrplay_api_TransferModeT;

typedef struct {
    double fsHz;
    unsigned char syncUpdate;
    unsigned char reCal;
} sdrplay_api_FsFreqT;

typedef struct {
    unsigned int sampleNum;
    unsigned int period;
} sdrplay_api_SyncUpdateT;

typedef struct {
    unsigned char resetGainUpdate;
    unsigned char resetRfUpdate;
    unsigned char resetFsUpdate;
} sdrplay_api_ResetFlagsT;

typedef struct {
    double ppm;
    sdrplay_api_FsFreqT fsFreq;
    sdrplay_api_SyncUpdateT syncUpdate;
    sdrplay_api_ResetFlagsT resetFlags;
    sdrplay_api_TransferModeT mode;
    unsigned int samplesPerPkt;
    sdrplay_api_Rsp1aParamsT rsp1aParams;
    sdrplay_api_Rsp2ParamsT rsp2Params;
    sdrplay_api_RspDuoParamsT rspDuoParams;
    sdrplay_api_RspDxParamsT rspDxParams;
} sdrplay_api_DevParamsT;

// ---- sdrplay_api_rx_channel.h ----
typedef struct {
    sdrplay_api_TunerParamsT       tunerParams;
    sdrplay_api_ControlParamsT     ctrlParams;
    sdrplay_api_Rsp1aTunerParamsT  rsp1aTunerParams;
    sdrplay_api_Rsp2TunerParamsT   rsp2TunerParams;
    sdrplay_api_RspDuoTunerParamsT rspDuoTunerParams;
    sdrplay_api_RspDxTunerParamsT  rspDxTunerParams;
} sdrplay_api_RxChannelParamsT;

// ---- sdrplay_api_callback.h ----
typedef enum {
    sdrplay_api_Overload_Detected  = 0,
    sdrplay_api_Overload_Corrected = 1
} sdrplay_api_PowerOverloadCbEventIdT;

typedef enum {
    sdrplay_api_MasterInitialised    = 0,
    sdrplay_api_SlaveAttached        = 1,
    sdrplay_api_SlaveDetached        = 2,
    sdrplay_api_SlaveInitialised     = 3,
    sdrplay_api_SlaveUninitialised   = 4,
    sdrplay_api_MasterDllDisappeared = 5,
    sdrplay_api_SlaveDllDisappeared  = 6
} sdrplay_api_RspDuoModeCbEventIdT;

typedef enum {
    sdrplay_api_GainChange          = 0,
    sdrplay_api_PowerOverloadChange = 1,
    sdrplay_api_DeviceRemoved       = 2,
    sdrplay_api_RspDuoModeChange    = 3,
    sdrplay_api_DeviceFailure       = 4
} sdrplay_api_EventT;

typedef struct {
    unsigned int gRdB;
    unsigned int lnaGRdB;
    double currGain;
} sdrplay_api_GainCbParamT;

typedef struct {
    sdrplay_api_PowerOverloadCbEventIdT powerOverloadChangeType;
} sdrplay_api_PowerOverloadCbParamT;

typedef struct {
    sdrplay_api_RspDuoModeCbEventIdT modeChangeType;
} sdrplay_api_RspDuoModeCbParamT;

typedef union {
    sdrplay_api_GainCbParamT          gainParams;
    sdrplay_api_PowerOverloadCbParamT powerOverloadParams;
    sdrplay_api_RspDuoModeCbParamT    rspDuoModeParams;
} sdrplay_api_EventParamsT;

typedef struct {
    unsigned int firstSampleNum;
    int grChanged;
    int rfChanged;
    int fsChanged;
    unsigned int numSamples;
} sdrplay_api_StreamCbParamsT;

typedef void (*sdrplay_api_StreamCallback_t)(short *xi, short *xq, sdrplay_api_StreamCbParamsT *params, unsigned int numSamples, unsigned int reset, void *cbContext);
typedef void (*sdrplay_api_EventCallback_t)(sdrplay_api_EventT eventId, sdrplay_api_TunerSelectT tuner, sdrplay_api_EventParamsT *params, void *cbContext);

typedef struct {
    sdrplay_api_StreamCallback_t StreamACbFn;
    sdrplay_api_StreamCallback_t StreamBCbFn;
    sdrplay_api_EventCallback_t  EventCbFn;
} sdrplay_api_CallbackFnsT;

// ---- sdrplay_api.h ----
typedef enum {
    sdrplay_api_Success               = 0,
    sdrplay_api_Fail                  = 1,
    sdrplay_api_InvalidParam          = 2,
    sdrplay_api_OutOfRange            = 3,
    sdrplay_api_GainUpdateError       = 4,
    sdrplay_api_RfUpdateError         = 5,
    sdrplay_api_FsUpdateError         = 6,
    sdrplay_api_HwError               = 7,
    sdrplay_api_AliasingError         = 8,
    sdrplay_api_AlreadyInitialised    = 9,
    sdrplay_api_NotInitialised        = 10,
    sdrplay_api_NotEnabled            = 11,
    sdrplay_api_HwVerError            = 12,
    sdrplay_api_OutOfMemError         = 13,
    sdrplay_api_ServiceNotResponding  = 14,
    sdrplay_api_StartPending          = 15,
    sdrplay_api_StopPending           = 16,
    sdrplay_api_InvalidMode           = 17,
    sdrplay_api_FailedVerification1   = 18,
    sdrplay_api_FailedVerification2   = 19,
    sdrplay_api_FailedVerification3   = 20,
    sdrplay_api_FailedVerification4   = 21,
    sdrplay_api_FailedVerification5   = 22,
    sdrplay_api_FailedVerification6   = 23,
    sdrplay_api_InvalidServiceVersion = 24
} sdrplay_api_ErrT;

typedef struct {
    char SerNo[64];
    unsigned char hwVer;
    sdrplay_api_TunerSelectT tuner;
    sdrplay_api_RspDuoModeT rspDuoMode;
    unsigned char valid;
    double rspDuoSampleFreq;
    HANDLE dev;
} sdrplay_api_DeviceT;

typedef struct {
    sdrplay_api_DevParamsT       *devParams;
    sdrplay_api_RxChannelParamsT *rxChannelA;
    sdrplay_api_RxChannelParamsT *rxChannelB;
} sdrplay_api_DeviceParamsT;

typedef struct {
    char file[256];
    char function[256];
    int  line;
    char message[1024];
} sdrplay_api_ErrorInfoT;

sdrplay_api_ErrT        sdrplay_api_Open(void);
sdrplay_api_ErrT        sdrplay_api_Close(void);
sdrplay_api_ErrT        sdrplay_api_ApiVersion(float *apiVer);
sdrplay_api_ErrT        sdrplay_api_LockDeviceApi(void);
sdrplay_api_ErrT        sdrplay_api_UnlockDeviceApi(void);
sdrplay_api_ErrT        sdrplay_api_GetDevices(sdrplay_api_DeviceT *devices, unsigned int *numDevs, unsigned int maxDevs);
sdrplay_api_ErrT        sdrplay_api_SelectDevice(sdrplay_api_DeviceT *device);
sdrplay_api_ErrT        sdrplay_api_ReleaseDevice(sdrplay_api_DeviceT *device);
const char*             sdrplay_api_GetErrorString(sdrplay_api_ErrT err);
sdrplay_api_ErrorInfoT* sdrplay_api_GetLastError(sdrplay_api_DeviceT *device);
sdrplay_api_ErrT        sdrplay_api_GetDeviceParams(HANDLE dev, sdrplay_api_DeviceParamsT **deviceParams);
sdrplay_api_ErrT        sdrplay_api_Init(HANDLE dev, sdrplay_api_CallbackFnsT *callbackFns, void *cbContext);
sdrplay_api_ErrT        sdrplay_api_Uninit(HANDLE dev);
sdrplay_api_ErrT        sdrplay_api_Update(HANDLE dev, sdrplay_api_TunerSelectT tuner, unsigned int reasonForUpdate, unsigned int reasonForUpdateExt1);
"""

HW_NAMES = {
    1: "RSP1",
    255: "RSP1A",
    2: "RSP2",
    3: "RSPduo",
    4: "RSPdx",
    6: "RSP1B",
}

UPDATE_TUNER_FRF = 0x00020000
UPDATE_TUNER_GR = 0x00008000
UPDATE_CTRL_OVERLOAD_ACK = 0x04000000
UPDATE_EXT1_RSPDX_ANTENNA = 0x00000004


class SDRplayDevice:
    def __init__(self, dll_path=None):
        self.ffi = FFI()
        self.ffi.cdef(CDEF)
        if dll_path is None:
            for p in DEFAULT_DLL_PATHS:
                if os.path.exists(p):
                    dll_path = p
                    break
        if not dll_path or not os.path.exists(dll_path):
            raise FileNotFoundError("Could not find sdrplay_api.dll")
        self.lib = self.ffi.dlopen(dll_path)
        self.opened = False
        self.selected = False
        self.streaming = False
        self.dev = None
        self.params = None

        self._lock = threading.Lock()
        self._capturing = False
        self._target_samples = 0
        self._collected = 0
        self._i_chunks = []
        self._q_chunks = []
        self._done_event = threading.Event()
        self._overload_pending = False

        # Keep strong references to CFFI callbacks
        self._stream_a_cb = self.ffi.callback(
            "void(short*, short*, sdrplay_api_StreamCbParamsT*, unsigned int, unsigned int, void*)",
            self._on_stream_a,
        )
        self._stream_b_cb = self.ffi.callback(
            "void(short*, short*, sdrplay_api_StreamCbParamsT*, unsigned int, unsigned int, void*)",
            self._on_stream_b,
        )
        self._event_cb = self.ffi.callback(
            "void(sdrplay_api_EventT, sdrplay_api_TunerSelectT, sdrplay_api_EventParamsT*, void*)",
            self._on_event,
        )
        self._cb_fns = self.ffi.new("sdrplay_api_CallbackFnsT*")
        self._cb_fns.StreamACbFn = self._stream_a_cb
        self._cb_fns.StreamBCbFn = self._stream_b_cb
        self._cb_fns.EventCbFn = self._event_cb

    def _check(self, err, ctx=""):
        if err != 0:
            msg = self.ffi.string(self.lib.sdrplay_api_GetErrorString(err)).decode("utf-8", "replace")
            raise RuntimeError(f"SDRplay API error in {ctx}: {err} ({msg})")

    def open(self, device_index=0):
        self._check(self.lib.sdrplay_api_Open(), "Open")
        self.opened = True

        ver = self.ffi.new("float*")
        self._check(self.lib.sdrplay_api_ApiVersion(ver), "ApiVersion")
        self.api_version = ver[0]

        self._check(self.lib.sdrplay_api_LockDeviceApi(), "LockDeviceApi")
        try:
            devs = self.ffi.new("sdrplay_api_DeviceT[16]")
            num_devs = self.ffi.new("unsigned int*")
            self._check(self.lib.sdrplay_api_GetDevices(devs, num_devs, 16), "GetDevices")
            count = num_devs[0]
            if count == 0:
                raise RuntimeError("No SDRplay devices found by sdrplay_apiService.")
            if device_index >= count:
                raise IndexError(f"Requested device_index={device_index}, found {count}")

            self.dev = self.ffi.new("sdrplay_api_DeviceT*")
            self.ffi.memmove(self.dev, devs + device_index, self.ffi.sizeof("sdrplay_api_DeviceT"))
            self.serial = self.ffi.string(self.dev.SerNo).decode("ascii", "replace")
            self.hw_ver = int(self.dev.hwVer)
            self.hw_name = HW_NAMES.get(self.hw_ver, f"Unknown({self.hw_ver})")

            self._check(self.lib.sdrplay_api_SelectDevice(self.dev), "SelectDevice")
            self.selected = True
        finally:
            self.lib.sdrplay_api_UnlockDeviceApi()

        params_ptr = self.ffi.new("sdrplay_api_DeviceParamsT**")
        self._check(self.lib.sdrplay_api_GetDeviceParams(self.dev.dev, params_ptr), "GetDeviceParams")
        self.params = params_ptr[0]
        return {
            "api_version": round(self.api_version, 2),
            "serial": self.serial,
            "hw_ver": self.hw_ver,
            "hw_name": self.hw_name,
        }

    def start(self, freq_hz=98.0e6, sample_rate_hz=2.0e6, bw_khz=1536, antenna="A", lna_state=4, gr_db=35, agc=True):
        dp = self.params.devParams
        ch = self.params.rxChannelA

        dp.fsFreq.fsHz = float(sample_rate_hz)
        ch.tunerParams.rfFreq.rfHz = float(freq_hz)
        ch.tunerParams.bwType = int(bw_khz)
        ch.tunerParams.ifType = self.lib.sdrplay_api_IF_Zero
        ch.tunerParams.gain.gRdB = int(gr_db)
        ch.tunerParams.gain.LNAstate = int(lna_state)

        ch.ctrlParams.dcOffset.DCenable = 1
        ch.ctrlParams.dcOffset.IQenable = 1
        ch.ctrlParams.agc.enable = self.lib.sdrplay_api_AGC_50HZ if agc else self.lib.sdrplay_api_AGC_DISABLE
        ch.ctrlParams.agc.setPoint_dBfs = -30

        if self.hw_ver == 4:  # RSPdx
            ant_map = {"A": 0, "B": 1, "C": 2}
            dp.rspDxParams.antennaSel = ant_map[antenna.upper()]
            dp.rspDxParams.hdrEnable = 0
            dp.rspDxParams.rfNotchEnable = 0
            dp.rspDxParams.rfDabNotchEnable = 0

        self._check(self.lib.sdrplay_api_Init(self.dev.dev, self._cb_fns, self.ffi.NULL), "Init")
        self.streaming = True
        time.sleep(0.15)  # settle

    def set_frequency(self, freq_hz):
        self.params.rxChannelA.tunerParams.rfFreq.rfHz = float(freq_hz)
        self._check(
            self.lib.sdrplay_api_Update(self.dev.dev, self.dev.tuner, UPDATE_TUNER_FRF, 0),
            "Update(Frf)",
        )
        self._ack_overload_if_needed()
        time.sleep(0.06)

    def set_antenna(self, antenna):
        if self.hw_ver != 4:
            return
        ant_map = {"A": 0, "B": 1, "C": 2}
        self.params.devParams.rspDxParams.antennaSel = ant_map[antenna.upper()]
        self._check(
            self.lib.sdrplay_api_Update(self.dev.dev, self.dev.tuner, 0, UPDATE_EXT1_RSPDX_ANTENNA),
            "Update(RspDx_Antenna)",
        )
        self._ack_overload_if_needed()
        time.sleep(0.08)

    def _ack_overload_if_needed(self):
        if self._overload_pending:
            self._overload_pending = False
            try:
                self.lib.sdrplay_api_Update(self.dev.dev, self.dev.tuner, UPDATE_CTRL_OVERLOAD_ACK, 0)
            except Exception:
                pass

    def capture(self, num_samples, timeout=10.0):
        self._ack_overload_if_needed()
        with self._lock:
            self._i_chunks = []
            self._q_chunks = []
            self._collected = 0
            self._target_samples = int(num_samples)
            self._done_event.clear()
            self._capturing = True

        ok = self._done_event.wait(timeout=timeout)
        with self._lock:
            self._capturing = False
            i_raw = b"".join(self._i_chunks)
            q_raw = b"".join(self._q_chunks)
            self._i_chunks = []
            self._q_chunks = []

        if not ok:
            raise TimeoutError(f"Timed out capturing {num_samples} samples (got {len(i_raw)//2})")

        xi = np.frombuffer(i_raw, dtype=np.int16)[:num_samples].astype(np.float32)
        xq = np.frombuffer(q_raw, dtype=np.int16)[:num_samples].astype(np.float32)
        # Scale int16/14-bit ADC values to [-1, 1] range
        return (xi + 1j * xq) / 32768.0

    def _on_stream_a(self, xi, xq, params, numSamples, reset, cbContext):
        if not self._capturing or numSamples == 0:
            return
        nbytes = numSamples * 2
        ib = bytes(self.ffi.buffer(xi, nbytes))
        qb = bytes(self.ffi.buffer(xq, nbytes))
        with self._lock:
            if not self._capturing:
                return
            self._i_chunks.append(ib)
            self._q_chunks.append(qb)
            self._collected += numSamples
            if self._collected >= self._target_samples:
                self._capturing = False
                self._done_event.set()

    def _on_stream_b(self, xi, xq, params, numSamples, reset, cbContext):
        pass

    def _on_event(self, eventId, tuner, params, cbContext):
        if eventId == self.lib.sdrplay_api_PowerOverloadChange:
            self._overload_pending = True

    def close(self):
        if self.streaming and self.dev is not None:
            try:
                self.lib.sdrplay_api_Uninit(self.dev.dev)
            except Exception:
                pass
            self.streaming = False
        if self.selected and self.dev is not None:
            try:
                self.lib.sdrplay_api_ReleaseDevice(self.dev)
            except Exception:
                pass
            self.selected = False
        if self.opened:
            try:
                self.lib.sdrplay_api_Close()
            except Exception:
                pass
            self.opened = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
