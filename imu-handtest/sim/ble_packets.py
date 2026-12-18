"""PROVISIONAL Bluetooth packet format for the PCB (STM32WB5MMG -> phone).

The STM32 firmware's real format isn't written yet. This is the one place the simulator
defines it, so when the firmware team fixes the real one, change it here (and the version)
and everything else follows. Little-endian throughout.

A notification (one BLE GATT notification payload):

    offset  size  field
    0       1     version      FORMAT_VERSION
    1       1     unit         which binding unit sent it: 0 front, 1 rear (two units per rider)
    2       1     session      increments (wrapping) at every module boot
    3       1     count        samples in this notification
    4       31*n  samples

Version 2 added the unit byte, so the phone can tell the front and rear units apart.

A sample (SAMPLE_SIZE = 31 bytes):

    offset  size  type  field      unit / scaling
    0       2     u16   seq        per sample, wraps at 65536; restarts at 0 on boot
    2       4     u32   t_ms       module tick (ms since boot)
    6       2     u16   p0         forefoot ADC counts (0..4095)
    8       2     u16   p1         heel ADC counts
    10      8     4xi16 qw qx qy qz  orientation quaternion, Q14 (value / 16384), BNO085 native
    18      6     3xi16 ax ay az   acceleration, Q8 m/s² (value / 256), BNO085 native
    24      6     3xi16 gx gy gz   rotation rate, Q9 rad/s (value / 512), BNO085 native
    30      1     u8    flags      bit 0 green LED, bit 1 red LED, bit 2 first sample after a
                                   reset-button boot, bit 3 first sample after any boot
"""

import math
import struct

FORMAT_VERSION = 2
HEADER = struct.Struct("<BBBB")
SAMPLE = struct.Struct("<HIHH4h3h3hB")
HEADER_SIZE = HEADER.size          # 4
SAMPLE_SIZE = SAMPLE.size          # 31

Q_QUAT = 1 << 14
Q_ACCEL = 1 << 8
Q_GYRO = 1 << 9

FLAG_LED_GREEN = 0x01
FLAG_LED_RED = 0x02
FLAG_BUTTON_BOOT = 0x04
FLAG_BOOT = 0x08

FIELDS = ["seq", "t_ms", "p0", "p1", "qw", "qx", "qy", "qz",
          "ax", "ay", "az", "gx", "gy", "gz", "flags"]


def samples_per_notification(payload_bytes):
    n = (payload_bytes - HEADER_SIZE) // SAMPLE_SIZE
    if n < 1:
        raise ValueError(f"payload_bytes {payload_bytes} can't hold one sample "
                         f"({HEADER_SIZE + SAMPLE_SIZE} bytes needed)")
    return n


def _i16(x):
    return max(-32768, min(32767, int(round(x))))


def pack_sample(s):
    """s: dict with seq, t_ms, p0, p1 (counts), qw..qz, ax..az (m/s²), gx..gz (deg/s), flags."""
    d2r = math.pi / 180
    return SAMPLE.pack(
        s["seq"] & 0xFFFF, s["t_ms"] & 0xFFFFFFFF, int(s["p0"]), int(s["p1"]),
        _i16(s["qw"] * Q_QUAT), _i16(s["qx"] * Q_QUAT), _i16(s["qy"] * Q_QUAT), _i16(s["qz"] * Q_QUAT),
        _i16(s["ax"] * Q_ACCEL), _i16(s["ay"] * Q_ACCEL), _i16(s["az"] * Q_ACCEL),
        _i16(s["gx"] * d2r * Q_GYRO), _i16(s["gy"] * d2r * Q_GYRO), _i16(s["gz"] * d2r * Q_GYRO),
        s.get("flags", 0) & 0xFF)


def unpack_sample(b):
    v = SAMPLE.unpack(b)
    r2d = 180 / math.pi
    return {"seq": v[0], "t_ms": v[1], "p0": v[2], "p1": v[3],
            "qw": v[4] / Q_QUAT, "qx": v[5] / Q_QUAT, "qy": v[6] / Q_QUAT, "qz": v[7] / Q_QUAT,
            "ax": v[8] / Q_ACCEL, "ay": v[9] / Q_ACCEL, "az": v[10] / Q_ACCEL,
            "gx": v[11] / Q_GYRO * r2d, "gy": v[12] / Q_GYRO * r2d, "gz": v[13] / Q_GYRO * r2d,
            "flags": v[14]}


def pack_notification(session, samples, unit=0):
    return HEADER.pack(FORMAT_VERSION, unit & 0xFF, session & 0xFF, len(samples)) + \
        b"".join(pack_sample(s) for s in samples)


def unpack_notification(payload):
    """-> (session, [sample dicts, each with "unit"]). Raises ValueError on a malformed payload."""
    if len(payload) < HEADER_SIZE:
        raise ValueError("notification shorter than its header")
    version, unit, session, count = HEADER.unpack_from(payload)
    if version != FORMAT_VERSION:
        raise ValueError(f"packet format version {version}, expected {FORMAT_VERSION}")
    if len(payload) != HEADER_SIZE + count * SAMPLE_SIZE:
        raise ValueError(f"notification length {len(payload)} doesn't match count {count}")
    samples = [unpack_sample(payload[HEADER_SIZE + i * SAMPLE_SIZE:HEADER_SIZE + (i + 1) * SAMPLE_SIZE])
               for i in range(count)]
    for s in samples:
        s["unit"] = unit
    return session, samples
