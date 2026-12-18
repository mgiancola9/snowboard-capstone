"""Fake ESP32 + BNO085 + A301 rig: the bench board's serial stream, without the board.

Produces exactly what `firmware/imu_handtest_bno085` prints in CSV mode (READABLE = false,
PRINT_EVERY = 1): the `#` startup lines, the header, then 100 Hz lines of
`t_ms,roll,pitch,yaw,roll_acc,pitch_acc,ax,ay,az,gx,gy,gz,p0_mv,...` with the same number
formats. Motion comes from a scenario; the pressure channels come from a model of the
A301-100 divider circuit. Every number is a setting in rig.toml.

    # Live: fake board + the real plotter, one command (Linux, macOS, WSL)
    python imu-handtest/sim/fake_board.py --scenario ride --plot

    # A log in the layout live_imu.py --log writes, generated instantly
    python imu-handtest/sim/fake_board.py --scenario carve --log data/carve_sim.csv

    # Change any setting
    python imu-handtest/sim/fake_board.py --scenario tilt --set pcb.pulldown_ohm=10e3 --plot

See sim/README.md.
"""

import argparse
import copy
import math
import os
import subprocess
import sys
import time

import numpy as np

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(HERE, "rig.toml")
LIVE_IMU = os.path.join(HERE, "..", "tools", "live_imu.py")

G = 9.80665
COLUMNS = ["t_ms", "roll", "pitch", "yaw", "roll_acc", "pitch_acc",
           "ax", "ay", "az", "gx", "gy", "gz"]
CHANNEL_KEYS = {"name", "pin", "placement", "load_share", "fault",
                "pulldown_ohm", "filter_cap_f", "vcc_v"}
PLACEMENTS = {"front-toe", "front-heel", "rear-toe", "rear-heel", "front", "rear", "none"}
FAULTS = {"", "floating", "no-3v3"}
PROFILES = {"esp32", "pcb"}
PCB_CHANNEL_KEYS = {"name", "pin", "placement", "load_share", "fault", "rf_ohm"}
PCB_FAULTS = {"", "unplugged", "short"}
# Lists of tables ([[...]] blocks) and the keys their entries may have
LIST_KEYS = {"channel": CHANNEL_KEYS, "profile_pcb.channel": PCB_CHANNEL_KEYS}
OVERRIDE = "profile_pcb.override"


# --------------------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------------------

class ConfigError(SystemExit):
    pass


def _read_toml(path):
    if tomllib is None:
        raise ConfigError("Reading rig.toml needs Python 3.11 or later.")
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"Settings file not found: {path}")
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}")


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _check_entries(entries, allowed, where):
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ConfigError(f"{where}: must be [[...]] blocks")
    for i, ch in enumerate(entries):
        for k in ch:
            if k not in allowed:
                raise ConfigError(f"{where} {i}: unknown channel setting {k!r}. "
                                  f"Allowed: {', '.join(sorted(allowed))}")


def _deep_update(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


def _merge(base, over, where, path=""):
    for k, v in over.items():
        key = f"{path}{k}"
        if key == OVERRIDE:  # free-form; checked against the shared settings in _validate
            if not isinstance(v, dict):
                raise ConfigError(f"{where}: {key!r} must be a table")
            _deep_update(base.setdefault(k, {}), v)
            continue
        if k not in base:
            raise ConfigError(f"{where}: unknown setting {key!r} (check the spelling against rig.toml)")
        if key in LIST_KEYS:
            _check_entries(v, LIST_KEYS[key], f"{where} {key}")
            base[k] = copy.deepcopy(v)
        elif isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise ConfigError(f"{where}: {key!r} must be a table")
            _merge(base[k], v, where, key + ".")
        else:
            if _is_number(base[k]) and not _is_number(v):
                raise ConfigError(f"{where}: {key!r} must be a number, got {v!r}")
            base[k] = v


def _parse_value(text):
    try:
        return tomllib.loads(f"v = {text}")["v"]
    except Exception:
        return text  # bare word: a string


def _apply_set(cfg, item):
    if "=" not in item:
        raise ConfigError(f"--set {item!r}: use key=value, e.g. pcb.pulldown_ohm=100e3")
    key, text = item.split("=", 1)
    parts = key.strip().split(".")
    value = _parse_value(text.strip())
    node, named, entry_of = cfg, [], None   # named: the path without list indexes
    for i, p in enumerate(parts[:-1]):
        if isinstance(node, list):
            if not p.isdigit() or int(p) >= len(node):
                raise ConfigError(f"--set {key}: no channel {p} (there are {len(node)})")
            node = node[int(p)]
            entry_of = ".".join(named)          # node is an entry of this [[list]]
            continue
        entry_of = None
        named.append(p)
        if ".".join(named).startswith(OVERRIDE) and len(named) > 2:
            node = node.setdefault(p, {})
        elif isinstance(node, dict) and p in node:
            node = node[p]
        else:
            raise ConfigError(f"--set {key}: unknown setting {'.'.join(parts[:i + 1])!r}")
    last = parts[-1]
    if entry_of in LIST_KEYS:
        if last not in LIST_KEYS[entry_of]:
            raise ConfigError(f"--set {key}: unknown channel setting {last!r}")
        node[last] = value
    elif isinstance(node, dict) and ".".join(named).startswith(OVERRIDE):
        node[last] = value           # checked against the shared settings in _validate
    elif isinstance(node, dict):
        if last not in node:
            raise ConfigError(f"--set {key}: unknown setting (check rig.toml)")
        if _is_number(node[last]) and not _is_number(value):
            raise ConfigError(f"--set {key}: must be a number, got {text!r}")
        node[last] = value
    else:
        raise ConfigError(f"--set {key}: can't set that")


def cfg_get(cfg, dotted):
    node = cfg
    for p in dotted.split("."):
        node = node[p]
    return node


def active_channels(cfg):
    return cfg["profile_pcb"]["channel"] if cfg.get("profile") == "pcb" else cfg["channel"]


def effective_config(cfg):
    """The settings a board runs with: for the pcb profile, its override laid over the
    shared sections."""
    if cfg.get("profile") != "pcb":
        return cfg
    eff = copy.deepcopy(cfg)
    _merge(eff, eff["profile_pcb"].get("override", {}), OVERRIDE)
    return eff


def _validate(cfg):
    if not 0 < cfg["board"]["rate_hz"] <= 1000:
        raise ConfigError("board.rate_hz must be between 0 and 1000")
    chans = cfg["channel"]
    if len(chans) > 4:
        raise ConfigError("At most 4 channels (the plotter reads up to 4)")
    for i, ch in enumerate(chans):
        if ch.get("placement", "none") not in PLACEMENTS:
            raise ConfigError(f"channel {i}: placement must be one of {', '.join(sorted(PLACEMENTS))}")
        if ch.get("fault", "") not in FAULTS:
            raise ConfigError(f"channel {i}: fault must be \"\", \"floating\" or \"no-3v3\"")
        for k in ("pulldown_ohm", "vcc_v"):
            if k in ch and ch[k] <= 0:
                raise ConfigError(f"channel {i}: {k} must be positive")
    if cfg["pcb"]["pulldown_ohm"] <= 0 or cfg["pcb"]["vcc_v"] <= 0:
        raise ConfigError("pcb.pulldown_ohm and pcb.vcc_v must be positive")
    if cfg["sensor"]["ref_force_n"] <= 0 or cfg["sensor"]["ref_resistance_ohm"] <= 0:
        raise ConfigError("sensor.ref_force_n and sensor.ref_resistance_ohm must be positive")
    if cfg.get("profile", "esp32") not in PROFILES:
        raise ConfigError(f"profile must be one of {', '.join(sorted(PROFILES))}")
    _validate_pcb(cfg)
    if cfg.get("profile") == "pcb":
        chans = cfg["profile_pcb"]["channel"]
    sw = effective_config(cfg)["scenario"]["scale_sweep"]
    if chans and not 0 <= sw["channel"] < len(chans):
        raise ConfigError(f"scenario.scale_sweep.channel must be 0..{len(chans) - 1}")


def _validate_pcb(cfg):
    pc = cfg["profile_pcb"]
    try:
        effective_config({**cfg, "profile": "pcb"})
    except SystemExit as e:
        raise ConfigError(f"{OVERRIDE}: {e}")
    if pc["unit_id"] not in (0, 1):
        raise ConfigError("profile_pcb.unit_id must be 0 (front binding) or 1 (rear)")
    if pc["sensor_model"] not in cfg["sensor_models"]:
        raise ConfigError(f"profile_pcb.sensor_model must be one of {', '.join(sorted(cfg['sensor_models']))}")
    if len(pc["channel"]) > 2:
        raise ConfigError("profile_pcb has two pressure channels (PA0, PA1); at most 2 [[profile_pcb.channel]]")
    for i, ch in enumerate(pc["channel"]):
        if ch.get("placement", "none") not in PLACEMENTS:
            raise ConfigError(f"profile_pcb channel {i}: placement must be one of {', '.join(sorted(PLACEMENTS))}")
        if ch.get("fault", "") not in PCB_FAULTS:
            raise ConfigError(f"profile_pcb channel {i}: fault must be \"\", \"unplugged\" or \"short\" "
                              "(floating and no-3v3 are esp32 faults)")
        if not ch.get("rf_ohm", 0) > 0:
            raise ConfigError(f"profile_pcb channel {i}: rf_ohm must be positive")
    if not 0 < pc["imu"]["report_rate_hz"] <= 1000:
        raise ConfigError("profile_pcb.imu.report_rate_hz must be between 0 and 1000")
    if not 8 <= pc["adc"]["bits"] <= 16:
        raise ConfigError("profile_pcb.adc.bits must be 8..16")
    ble = pc["ble"]
    if not 0 <= ble["loss_rate"] <= 1:
        raise ConfigError("profile_pcb.ble.loss_rate must be 0..1")
    if ble["connection_interval_ms"] <= 0 or ble["notifications_per_interval"] < 1:
        raise ConfigError("profile_pcb.ble: connection_interval_ms and notifications_per_interval must be positive")
    import ble_packets
    need = ble_packets.HEADER_SIZE + ble_packets.SAMPLE_SIZE
    if ble["payload_bytes"] < need:
        raise ConfigError(f"profile_pcb.ble.payload_bytes {ble['payload_bytes']} can't hold one sample "
                          f"({need} bytes): the default MTU's 20-byte payload is too small for the "
                          "provisional packet; the phone must negotiate a larger MTU")
    for k in ("r_top_ohm", "r_bottom_ohm"):
        if pc["bias"][k] <= 0:
            raise ConfigError(f"profile_pcb.bias.{k} must be positive")


def load_config(paths=(), sets=(), n_fsr=None, profile=None):
    """rig.toml, then each --config file over it, then each --set, then --profile, then --fsr."""
    cfg = _read_toml(DEFAULT_CONFIG)
    for p in paths:
        _merge(cfg, _read_toml(p), p)
    for s in sets:
        _apply_set(cfg, s)
    if profile is not None:
        cfg["profile"] = profile
    if n_fsr is not None:
        holder = cfg["profile_pcb"] if cfg.get("profile") == "pcb" else cfg
        if not 0 <= n_fsr <= len(holder["channel"]):
            raise ConfigError(f"--fsr {n_fsr}: the settings define {len(holder['channel'])} channel(s)")
        holder["channel"] = holder["channel"][:n_fsr]
    _validate(cfg)
    return cfg


def dump_config(cfg):
    """The settings in effect, as TOML (paste into your own file to start from them)."""

    def val(v):
        if isinstance(v, str):
            return '"' + v.replace('"', '\\"') + '"'
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, list):
            return "[" + ", ".join(val(x) for x in v) + "]"
        return repr(v)

    def is_tables(v):
        return isinstance(v, list) and bool(v) and all(isinstance(x, dict) for x in v)

    def plain(d):
        return {k: v for k, v in d.items() if not isinstance(v, dict) and not is_tables(v)}

    out = [f"{k} = {val(v)}" for k, v in plain(cfg).items()]
    if out:
        out.append("")

    def blocks(name, items):
        for item in items:
            out.append(f"[[{name}]]")
            out.extend(f"{ck} = {val(cv)}" for ck, cv in item.items())
            out.append("")

    def table(name, d):
        scalars = plain(d)
        if scalars or not d:
            out.append(f"[{name}]")
            out.extend(f"{k} = {val(v)}" for k, v in scalars.items())
            out.append("")
        for k, v in d.items():
            if is_tables(v):
                blocks(f"{name}.{k}", v)
        for k, v in d.items():
            if isinstance(v, dict):
                table(f"{name}.{k}", v)

    for k, v in cfg.items():
        if is_tables(v):
            blocks(k, v)
        elif isinstance(v, dict):
            table(k, v)
    return "\n".join(out)


# --------------------------------------------------------------------------------------
# Pressure: FlexiForce A301 in the divider circuit
# --------------------------------------------------------------------------------------

class A301Channel:
    """One sensor: VCC -> A301 -> pin, pin -> pull-down -> GND, pin -> capacitor -> GND."""

    def __init__(self, cfg, ch, rng, dt):
        pcb, sensor, adc = cfg["pcb"], cfg["sensor"], cfg["adc"]
        self.rng = rng
        self.dt = dt
        self.vcc_mv = ch.get("vcc_v", pcb["vcc_v"]) * 1000
        self.r_pd = ch.get("pulldown_ohm", pcb["pulldown_ohm"])
        self.cap = ch.get("filter_cap_f", pcb["filter_cap_f"])
        self.fault = ch.get("fault", "")
        self.floor = adc["floor_mv"]
        self.ceil = adc["ceiling_mv"]
        self.noise = adc["noise_mv"]
        self.f_ref = sensor["ref_force_n"]
        self.r_ref = sensor["ref_resistance_ohm"]
        self.r_open = sensor["open_resistance_ohm"]
        self.f_max = sensor["max_force_n"]
        self.creep = sensor["creep_per_decade"]
        self.v = 0.0
        self.t = 0.0
        self.loaded_s = 0.0

    def sensor_resistance(self, force_n):
        if force_n <= 0:
            return self.r_open
        r = self.r_ref * self.f_ref / min(force_n, self.f_max)
        if self.creep:
            r /= 1 + self.creep * math.log10(1 + self.loaded_s)
        return min(r, self.r_open)

    def step(self, force_n, substeps=10):
        """Advance the RC node by one sample under a constant force; return the reading in mV."""
        self.t += self.dt
        self.loaded_s = self.loaded_s + self.dt if force_n > 0.5 else 0.0
        if self.fault == "floating":
            swing = 0.5 * (1 + math.sin(2 * math.pi * 40 * self.t + self.rng.normal(0, 0.6)))
            return int(self.floor + swing * (self.ceil - self.floor))
        if self.fault == "no-3v3":
            return int(self.floor)
        r_s = self.sensor_resistance(force_n)
        v_target = self.vcc_mv * self.r_pd / (self.r_pd + r_s)
        if self.cap > 0:
            tau = self.cap * (self.r_pd * r_s) / (self.r_pd + r_s)
            k = 1 - math.exp(-(self.dt / substeps) / tau)
            for _ in range(substeps):
                self.v += (v_target - self.v) * k
        else:
            self.v = v_target
        mv = self.v + self.rng.normal(0, self.noise)
        return int(min(max(mv, self.floor), self.ceil))


# --------------------------------------------------------------------------------------
# Scenarios. state(t) returns:
#   roll, pitch, yaw (deg); vertical linear acceleration, world frame (m/s²);
#   sideways acceleration, board frame (m/s²); loads; label.
# loads is either a list of forces per channel (bench scenarios) or a dict of foot loads
# {"front": (newtons, toe_fraction), "rear": (...)} that the board maps by placement.
# --------------------------------------------------------------------------------------

def _smoothstep(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def _window(t, start, end, ramp):
    return _smoothstep((t - start) / ramp) * _smoothstep((end - t) / ramp)


class Scenario:
    key = ""

    def __init__(self, cfg, n, rng):
        self.cfg = cfg
        self.p = cfg["scenario"][self.key]
        self.n = n
        self.rng = rng
        self.weight = cfg["rider"]["mass_kg"] * G
        self.front = cfg["rider"]["front_foot_share"]

    @property
    def duration(self):
        return self.p["duration_s"]

    def feet(self, total, toe=0.5):
        return {"front": (total * self.front, toe), "rear": (total * (1 - self.front), toe)}


class Still(Scenario):
    """Flat on the bench, hands off."""
    key = "still"

    def state(self, t):
        return 0.0, 0.0, 0.0, 0.0, 0.0, [0.0] * self.n, ""


class Tilt(Scenario):
    """Hand test: roll, then pitch, then yaw, then a press on each sensor in turn."""
    key = "tilt"

    def state(self, t):
        p = self.p
        c = t % 40
        roll = p["roll_deg"] * math.sin(2 * math.pi * c / 5) if c < 10 else 0.0
        pitch = p["pitch_deg"] * math.sin(2 * math.pi * (c - 10) / 5) if 10 <= c < 20 else 0.0
        yaw = p["yaw_deg"] * math.sin(2 * math.pi * (c - 20) / 10) if 20 <= c < 30 else 0.0
        forces = [0.0] * self.n
        for i in range(self.n):
            start = 30 + 2.5 * i
            if start <= c < start + 2:
                forces[i] = p["press_n"] * _window(c, start, start + 2, 0.3)
        return roll, pitch, yaw, 0.0, 0.0, forces, ""


class ScaleSweep(Scenario):
    """Known loads on one sensor via a bathroom scale, label set while each is held."""
    key = "scale_sweep"

    def state(self, t):
        p = self.p
        forces = [0.0] * self.n
        label = ""
        slot_len = p["hold_s"] + p["gap_s"]
        slot = int(t // slot_len)
        if slot < len(p["loads_kg"]) and self.n:
            local = t - slot * slot_len
            start, end = p["gap_s"] / 2, p["gap_s"] / 2 + p["hold_s"]
            if start <= local < end:
                f = p["loads_kg"][slot] * G
                forces[p["channel"]] = f * _window(local, start, end, 0.5) * \
                    (1 + 0.01 * math.sin(2 * math.pi * 1.3 * t))
                label = str(slot + 1)
        return 0.0, 0.0, 0.0, 0.0, 0.0, forces, label


class Carve(Scenario):
    """Linked turns: edge roll (+ toeside, - heelside), yaw swing, weight toward the edge."""
    key = "carve"

    def state(self, t):
        p = self.p
        w_turn = 2 * math.pi / (2 * p["turn_s"])
        edge = math.sin(w_turn * t)
        roll = p["edge_deg"] * edge + 2 * math.sin(2 * math.pi * 1.7 * t)
        pitch = -p["slope_deg"] + 1.5 * math.sin(2 * math.pi * 0.9 * t)
        yaw = 40 * math.sin(w_turn * t - math.pi / 2)
        lat = p["speed_ms"] * w_turn * 0.7 * edge
        total = self.weight * (1 + p["turn_load_gain"] * abs(edge)) * \
            (1 + p["chatter"] * self.rng.normal())
        toe = 0.5 + p["toe_heel_shift"] * edge
        return roll, pitch, yaw, 0.0, lat, self.feet(total, toe), ""


class Jump(Scenario):
    """Ollie every period: tail press and pop, airborne, landing spike, recovery."""
    key = "jump"

    def state(self, t):
        p = self.p
        local = t % p["period_s"]
        t_pop = p["period_s"] * 3 / 8
        t_air = t_pop + p["pop_s"]
        t_land = t_air + p["air_s"]
        roll = 1.5 * math.sin(2 * math.pi * 0.7 * t)
        pitch = -8.0
        a_vert, load, front = 0.0, 1.0, self.front
        if t_pop <= local < t_air:
            s = math.sin(math.pi * (local - t_pop) / p["pop_s"])
            load, a_vert = 1 + 0.8 * s, 0.8 * G * s
            pitch += 12 * s
            front = self.front * (1 - 0.6 * s)  # weight to the tail
        elif t_air <= local < t_land:
            load, a_vert = 0.0, -G
            pitch += -6 * math.sin(math.pi * (local - t_air) / p["air_s"])
        elif t_land <= local < t_land + p["landing_s"]:
            x = (local - t_land) / p["landing_s"]
            spike = math.exp(-((x - 0.15) / 0.12) ** 2)
            load = 1 + (p["landing_g"] - 1) * spike
            a_vert = (p["landing_g"] - 1) * G * spike
            shock_s = p.get("landing_shock_s", 0.0)
            if p.get("landing_shock_g", 0.0) > 0 and local < t_land + shock_s:
                a_vert += p["landing_shock_g"] * G * math.sin(math.pi * (local - t_land) / shock_s)
        total = self.weight * load
        if load > 0:
            total *= 1 + 0.03 * self.rng.normal()
        loads = {"front": (total * front, 0.5), "rear": (total * (1 - front), 0.5)}
        return roll, pitch, 0.0, a_vert, 0.0, loads, ""


class Ride(Scenario):
    """Standing, carving, a jump, carving, stopped."""
    key = "ride"
    BLEND_S = 1.0  # sections blend into each other over this long, so no step jumps

    def __init__(self, cfg, n, rng):
        super().__init__(cfg, n, rng)
        self.carve = Carve(cfg, n, rng)
        self.jump = Jump(cfg, n, rng)

    def _stand(self, t):
        return 0.0, 0.0, 0.0, 0.0, 0.0, self.feet(self.weight), ""

    def state(self, t):
        d = self.duration
        a, b, c, e = d * 5 / 70, d * 35 / 70, d * 43 / 70, d * 65 / 70
        parts = [(a, self._stand), (b, lambda u: self.carve.state(u - a)),
                 (c, lambda u: self.jump.state(u - b)), (e, lambda u: self.carve.state(u - c)),
                 (float("inf"), self._stand)]
        i = next(k for k, (end, _) in enumerate(parts) if t < end)
        cur = parts[i][1](t)
        half = self.BLEND_S / 2
        if i > 0 and t < parts[i - 1][0] + half:          # just after a boundary
            w = _smoothstep((t - (parts[i - 1][0] - half)) / self.BLEND_S)
            return _mix(parts[i - 1][1](t), cur, w)
        if parts[i][0] - half <= t:                          # just before one
            w = _smoothstep((t - (parts[i][0] - half)) / self.BLEND_S)
            return _mix(cur, parts[i + 1][1](t), w)
        return cur


def _mix(s0, s1, w):
    """Blend two scenario states: (1 - w) * s0 + w * s1."""
    out = [a + (b - a) * w for a, b in zip(s0[:5], s1[:5])]
    l0, l1 = s0[5], s1[5]
    if isinstance(l0, dict):
        loads = {k: (l0[k][0] + (l1[k][0] - l0[k][0]) * w, l0[k][1] + (l1[k][1] - l0[k][1]) * w) for k in l0}
    else:
        loads = [a + (b - a) * w for a, b in zip(l0, l1)]
    return (*out, loads, s1[6] if w >= 0.5 else s0[6])


class HardSnowChatter(Scenario):
    """Carving on hard, rough snow: high-frequency vibration on the IMU and the sensors."""
    key = "hard_snow_chatter"
    N_TONES = 8

    def __init__(self, cfg, n, rng):
        super().__init__(cfg, n, rng)
        self.carve = Carve(cfg, n, rng)
        p = self.p
        # A fixed set of tones in the vibration band, one set per axis. The signal is a
        # function of time evaluated at each sample, so tones above half the sample rate
        # alias into the data, as they would on the board.
        self.tones = [(rng.uniform(p["band_low_hz"], p["band_high_hz"], self.N_TONES),
                       rng.uniform(0, 2 * math.pi, self.N_TONES)) for _ in range(7)]

    def _vib(self, axis, t):
        f, ph = self.tones[axis]
        return float(np.sum(np.sin(2 * math.pi * f * t + ph))) / math.sqrt(self.N_TONES / 2)

    def state(self, t):
        roll, pitch, yaw, a_vert, lat, loads, label = self.carve.state(t)
        p = self.p
        acc = (0.4 * p["vib_accel_g"] * G * self._vib(0, t), 0.4 * p["vib_accel_g"] * G * self._vib(1, t),
               p["vib_accel_g"] * G * self._vib(2, t))
        gyro = tuple(p["vib_gyro_dps"] * self._vib(3 + i, t) for i in range(3))
        m = 1 + p["vib_load_share"] * self._vib(6, t)
        loads = {k: (max(0.0, f * m), toe) for k, (f, toe) in loads.items()}
        return roll, pitch, yaw, a_vert, lat, loads, label, {"acc": acc, "gyro": gyro}


SCENARIOS = {"still": Still, "tilt": Tilt, "scale-sweep": ScaleSweep,
             "carve": Carve, "jump": Jump, "ride": Ride, "hard-snow-chatter": HardSnowChatter}


def map_loads(loads, channels):
    """Foot loads -> force on each sensor, by its placement and load share."""
    if isinstance(loads, list):
        return loads
    out = []
    for ch in channels:
        place = ch.get("placement", "none")
        if place == "none":
            out.append(0.0)
            continue
        foot, _, edge = place.partition("-")
        total, toe = loads[foot]
        part = {"toe": toe, "heel": 1 - toe, "": 1.0}[edge]
        out.append(total * part * ch.get("load_share", 1.0))
    return out


# --------------------------------------------------------------------------------------
# The board
# --------------------------------------------------------------------------------------

def quantize(v, step):
    """Round to the sensor's output resolution (0 = off)."""
    return np.round(np.asarray(v) / step) * step if step else np.asarray(v)


class FakeBoard:
    """Turns a scenario into firmware-identical output lines."""

    def __init__(self, scenario, cfg=None, seed=None):
        self.cfg = cfg = cfg or load_config()
        b, imu = cfg["board"], cfg["imu"]
        self.dt = 1.0 / b["rate_hz"]
        self.rng = np.random.default_rng(b["seed"] if seed is None else seed)
        self.channels = cfg["channel"]
        self.n_fsr = len(self.channels)
        self.scn = SCENARIOS[scenario](cfg, self.n_fsr, self.rng)
        self.fsr = [A301Channel(cfg, ch, self.rng, self.dt) for ch in self.channels]
        self.imu = imu
        self.t = 0.0
        self.t_ms0 = b["boot_ms"]
        self.last_t_ms = -1
        self.yaw_offset = 0.0
        self.last_yaw = 0.0
        self.prev = None
        self.yaw_drift_dps = self.rng.normal(0, imu["yaw_drift_sd_dps"])
        self.gyro_bias = self.rng.normal(0, imu["gyro_bias_sd_dps"], 3)

    @property
    def duration(self):
        return self.scn.duration

    def startup_lines(self):
        header = ",".join(COLUMNS + [f"p{i}_mv" for i in range(self.n_fsr)])
        return ["# BNO085 SPI sketch starting",
                "# SPI bus started; initializing BNO085...",
                "# BNO085 found over SPI",
                "# reports enabled",
                header]

    def zero_yaw(self):
        self.yaw_offset += self.last_yaw
        return "# yaw zeroed"

    def next_sample(self):
        """Return (line, label) for the next sample."""
        imu, dt = self.imu, self.dt
        st = self.scn.state(self.t)
        roll, pitch, yaw, a_vert, a_lat, loads, label = st[:7]
        vib = st[7] if len(st) > 7 else None
        yaw += self.yaw_drift_dps * self.t

        # Body rates from Euler-angle rates (ZYX), deg/s
        if self.prev is None:
            self.prev = (roll, pitch, yaw)
        dr, dp, dy = ((roll - self.prev[0]) / dt, (pitch - self.prev[1]) / dt,
                      (yaw - self.prev[2]) / dt)
        self.prev = (roll, pitch, yaw)
        phi, th = math.radians(roll), math.radians(pitch)
        gyro = np.array([dr - dy * math.sin(th),
                         dp * math.cos(phi) + dy * math.cos(th) * math.sin(phi),
                         -dp * math.sin(phi) + dy * math.cos(th) * math.cos(phi)])
        if vib:
            gyro = gyro + np.array(vib["gyro"])
        gx, gy, gz = quantize(gyro + self.gyro_bias + self.rng.normal(0, imu["gyro_noise_dps"], 3),
                              imu["gyro_resolution_dps"])

        # Specific force in the board frame
        f_up = G + a_vert
        acc = np.array([-f_up * math.sin(th),
                        f_up * math.sin(phi) * math.cos(th) + a_lat * math.cos(phi),
                        f_up * math.cos(phi) * math.cos(th) - a_lat * math.sin(phi)])
        if vib:
            acc = acc + np.array(vib["acc"])
        ax, ay, az = quantize(acc * imu["accel_scale"] + self.rng.normal(0, imu["accel_noise_ms2"], 3),
                              imu["accel_resolution_ms2"])

        # Fused orientation (game rotation vector)
        n = imu["orientation_noise_deg"]
        r_out = roll + self.rng.normal(0, n)
        p_out = pitch + self.rng.normal(0, n)
        y_out = (yaw + self.rng.normal(0, n) - self.yaw_offset + 180) % 360 - 180
        self.last_yaw = y_out

        # The firmware's accel-only angles
        roll_acc = math.degrees(math.atan2(ay, az))
        pitch_acc = math.degrees(math.atan2(-ax, math.sqrt(ay * ay + az * az)))

        forces = map_loads(loads, self.channels)
        mv = [ch.step(f) for ch, f in zip(self.fsr, forces)]
        jit = self.cfg["board"]["timestamp_jitter_ms"]
        t_ms = self.t_ms0 + int(round(self.t * 1000 + (self.rng.normal(0, jit) if jit else 0)))
        t_ms = max(t_ms, self.last_t_ms + 1)
        self.last_t_ms = t_ms
        self.t += dt

        line = (f"{t_ms},{r_out:.2f},{p_out:.2f},{y_out:.2f},{roll_acc:.2f},{pitch_acc:.2f},"
                f"{ax:.3f},{ay:.3f},{az:.3f},{gx:.2f},{gy:.2f},{gz:.2f}")
        for v in mv:
            line += f",{v}"
        return line, label


# --------------------------------------------------------------------------------------
# Outputs
# --------------------------------------------------------------------------------------

def make_board(scenario, cfg, seed=None):
    """The board for the settings' profile: FakeBoard (esp32) or pcb.PcbBoard."""
    if cfg.get("profile") == "pcb":
        import pcb
        return pcb.PcbBoard(scenario, cfg, seed=seed)
    return FakeBoard(scenario, cfg, seed=seed)


def n_samples(board, duration):
    return int(round(duration / board.dt))


def run_stream(board, duration, out):
    for line in board.startup_lines():
        out.write(line + "\n")
    for _ in range(n_samples(board, duration)):
        out.write(board.next_sample()[0] + "\n")


def run_log(board, duration, path, start_time=None):
    """Write what live_imu.py --log would have written for this stream."""
    t0 = time.time() if start_time is None else start_time
    with open(path, "w", newline="") as f:
        header = ["host_time"] + COLUMNS + [f"p{i}_mv" for i in range(board.n_fsr)] + ["label"]
        f.write(",".join(header) + "\r\n")  # csv.writer's line ending
        for i in range(n_samples(board, duration)):
            line, label = board.next_sample()
            f.write(f"{t0 + i * board.dt:.4f},{line},{label}\r\n")


def run_serial(board, duration=None, link=None, realtime=True, plot_args=None):
    """Serve the stream on a pseudo-terminal, as the ESP32's USB serial port would.

    With plot_args (a list, possibly empty), also start tools/live_imu.py on the port and
    stop when its window is closed.
    """
    import select
    import tty

    master, slave = os.openpty()
    tty.setraw(slave)
    port = os.ttyname(slave)
    if link:
        if os.path.islink(link):
            os.unlink(link)
        os.symlink(port, link)
    where = link or port
    print(f"Fake board on {where}{f' -> {port}' if link else ''}: "
          f"{board.n_fsr} pressure channel(s), scenario {board.scn.key}. Ctrl+C to stop.",
          file=sys.stderr)

    plotter = None
    if plot_args is not None:
        plotter = subprocess.Popen([sys.executable, LIVE_IMU, "--port", port] + plot_args)
    else:
        print(f"  Plot it: python imu-handtest/tools/live_imu.py --port {where}", file=sys.stderr)

    def send(text):
        os.write(master, (text + "\r\n").encode())

    # The real board resets when a program opens its port and prints these again; a pty
    # can't see the open, so they go out once, at start (--plot attaches before they're read).
    for line in board.startup_lines():
        send(line)
    total = n_samples(board, duration) if duration else None
    n = 0
    t_next = time.monotonic()
    try:
        while total is None or n < total:
            if plotter is not None and plotter.poll() is not None:
                break
            r, _, _ = select.select([master], [], [], 0)
            if r:
                try:
                    data = os.read(master, 64)
                except OSError:
                    data = b""
                if b"z" in data:
                    send(board.zero_yaw())
            try:
                send(board.next_sample()[0])
            except OSError:
                pass  # nobody reading and the buffer is full: drop, as USB CDC would
            n += 1
            if realtime:
                t_next += board.dt
                delay = t_next - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
    except KeyboardInterrupt:
        pass
    finally:
        if plotter is not None and plotter.poll() is None:
            plotter.terminate()
        if link and os.path.islink(link):
            os.unlink(link)
        os.close(master)
        os.close(slave)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Fake ESP32 + BNO085 + A301 rig. Every number is a setting in sim/rig.toml.",
        epilog="Examples:\n"
               "  fake_board.py --scenario ride --plot\n"
               "  fake_board.py --scenario carve --log data/carve_sim.csv\n"
               "  fake_board.py --scenario tilt --set pcb.pulldown_ohm=10e3 --plot\n"
               "  fake_board.py --config my_rig.toml --print-config",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), default="tilt")
    ap.add_argument("--duration", type=float,
                    help="seconds (default: the scenario's duration_s; live runs until stopped)")
    ap.add_argument("--config", action="append", default=[], metavar="FILE",
                    help="settings file laid over rig.toml (repeatable, last wins)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="change one setting, e.g. pcb.filter_cap_f=47e-9 or channel.1.fault=floating")
    ap.add_argument("--profile", choices=sorted(PROFILES),
                    help="hardware: esp32 (bench rig, default from rig.toml) or pcb (the PCB, Bluetooth)")
    ap.add_argument("--fsr", type=int, help="keep only the first N channels")
    ap.add_argument("--seed", type=int, help="random seed (default: board.seed)")
    ap.add_argument("--print-config", action="store_true", help="print the settings in effect and exit")
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--plot", action="store_true",
                     help="live: virtual serial port + the real plotter (Linux, macOS, WSL)")
    out.add_argument("--serial", action="store_true", help="live: virtual serial port only")
    out.add_argument("--out", metavar="FILE", help="write the raw stream to a file")
    out.add_argument("--log", metavar="FILE", help="write a log file (host_time ... label)")
    out.add_argument("--ble", action="store_true",
                     help="pcb profile: serve the Bluetooth stand-in on a local TCP port (ble_link.py connects)")
    out.add_argument("--fit-sensor", metavar="CSV",
                     help="fit 1/R = k x F to measured points (load_n or load_kg, resistance_ohm) and exit")
    ap.add_argument("--plot-log", metavar="FILE", help="with --plot, have the plotter log to this file")
    ap.add_argument("--link", metavar="PATH", help="with --serial, also make this symlink to the port")
    ap.add_argument("--fast", action="store_true", help="live modes: don't pace to real time")
    args = ap.parse_args(argv)

    if args.fit_sensor:
        import pcb
        try:
            r = pcb.fit_sensor(args.fit_sensor)
        except (OSError, ValueError) as e:
            raise SystemExit(str(e))
        print(f"Fit of 1/R = k x F to {r['points']} points: k = {r['k_siemens_per_n']:.4g} S/N, "
              f"R² = {r['r2']:.4f}, worst resistance error {r['worst_resistance_error'] * 100:.1f}%")
        print("In rig.toml, under the sensor model ([sensor_models.a201]):")
        print(f"k_siemens_per_n = {r['k_siemens_per_n']:.4g}   # fitted from {args.fit_sensor}")
        print(f'# or keep the file in use: points_csv = "{args.fit_sensor}"')
        return
    cfg = load_config(args.config, args.set, args.fsr, args.profile)
    if args.print_config:
        print(dump_config(cfg))
        return
    board = make_board(args.scenario, cfg, seed=args.seed)
    duration = args.duration if args.duration is not None else board.duration

    if cfg["profile"] == "pcb":
        import ble_link
        import pcb
        if args.plot or args.serial:
            raise SystemExit("The PCB has no USB serial link, so --plot and --serial are esp32 only. "
                             "Use --ble (Bluetooth stand-in), --log, --out or the dashboard.")
        if args.ble:
            stats = ble_link.serve(board, args.duration, realtime=not args.fast)
            print(f"Link: {dict(stats)}", file=sys.stderr)
        elif args.log:
            n = pcb.run_log(board, duration, args.log)
            print(f"Wrote {n} samples to {args.log}", file=sys.stderr)
        elif args.out:
            with open(args.out, "w") as f:
                pcb.run_stream(board, duration, f)
            print(f"Wrote {args.out}", file=sys.stderr)
        else:
            pcb.run_stream(board, duration, sys.stdout)
        return
    if args.ble:
        raise SystemExit("--ble is for the pcb profile (the bench rig talks USB serial): add --profile pcb")

    if args.plot or args.serial:
        if os.name == "nt":
            raise SystemExit("Live modes need Linux, macOS or WSL. On Windows use --log or --out.")
        plot_args = None
        if args.plot:
            plot_args = ["--log", args.plot_log] if args.plot_log else []
        run_serial(board, args.duration, link=args.link, realtime=not args.fast,
                   plot_args=plot_args)
    elif args.log:
        run_log(board, duration, args.log)
        print(f"Wrote {n_samples(board, duration)} samples to {args.log}", file=sys.stderr)
    elif args.out:
        with open(args.out, "w") as f:
            run_stream(board, duration, f)
        print(f"Wrote {n_samples(board, duration)} samples to {args.out}", file=sys.stderr)
    else:
        run_stream(board, duration, sys.stdout)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:      # e.g. piped into head
        sys.stderr.close()
