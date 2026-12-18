"""Profile "pcb": the PCB being ordered (STM32WB5MMG + BNO085 + A201 op-amp front end,
Bluetooth to a phone). Settings: [profile_pcb] and [sensor_models] in rig.toml.

Pressure channel, per sensor:
    VBIAS = VDD x Rbottom / (Rtop + Rbottom)                    (0.5 V, buffered)
    Vout  = VBIAS x (1 + Rf / Rsensor)                          (TLV9004, inverting, ref VBIAS)
    clamped to [rail_low + headroom_low, rail_high - headroom_high]
    -> Rf || Cf pole, then the 1 kΩ / 100 nF filter -> STM32 12-bit ADC, counts = V / VREF x 4095
Sensor: 1/Rsensor = k x F (with creep and temperature), open circuit when unloaded.
"""

import csv
import heapq
import math
import os
import time

import numpy as np

import ble_packets as bp
import fake_board as fb
from ble_link import LinkModel, Receiver, euler_from_quat  # noqa: F401  (euler: re-exported)

G = fb.G


# ---------------------------------------------------------------------------------------
# Sensor models
# ---------------------------------------------------------------------------------------

def read_points(path):
    """Measured (force N, resistance Ω) points from a CSV with load_n or load_kg and
    resistance_ohm columns."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    pts = []
    for r in rows:
        r = {k.strip().lower(): v for k, v in r.items() if k}
        if "load_n" in r:
            f_n = float(r["load_n"])
        elif "load_kg" in r:
            f_n = float(r["load_kg"]) * G
        else:
            raise ValueError(f"{path}: needs a load_n or load_kg column")
        if "resistance_ohm" not in r:
            raise ValueError(f"{path}: needs a resistance_ohm column")
        pts.append((f_n, float(r["resistance_ohm"])))
    if not any(f > 0 for f, _ in pts):
        raise ValueError(f"{path}: no points with a load above zero")
    return pts


def fit_sensor(path):
    """Least-squares fit of 1/R = k x F through the origin. Returns k, the number of points,
    R² of the conductance fit and the worst relative error in resistance."""
    pts = [(f, r) for f, r in read_points(path) if f > 0 and r > 0]
    F = np.array([p[0] for p in pts])
    Gs = 1 / np.array([p[1] for p in pts])
    k = float(np.sum(F * Gs) / np.sum(F * F))
    pred = k * F
    ss_res = float(np.sum((Gs - pred) ** 2))
    ss_tot = float(np.sum((Gs - Gs.mean()) ** 2)) or 1e-30
    worst = float(np.max(np.abs((1 / pred) - (1 / Gs)) * Gs))
    return {"k_siemens_per_n": k, "points": len(pts), "r2": 1 - ss_res / ss_tot,
            "worst_resistance_error": worst}


def sensor_k(model):
    """The model's k, fitted from points_csv when that's set."""
    path = model.get("points_csv", "")
    if not path:
        return model["k_siemens_per_n"]
    if not os.path.exists(path):
        alt = os.path.join(fb.HERE, path)
        if os.path.exists(alt):
            path = alt
    return fit_sensor(path)["k_siemens_per_n"]


# ---------------------------------------------------------------------------------------
# The analog front end and ADC, one channel
# ---------------------------------------------------------------------------------------

class FrontEnd:
    def __init__(self, cfg, ch, rng, dt):
        pc = cfg["profile_pcb"]
        model = cfg["sensor_models"][pc["sensor_model"]]
        b, op, flt, adc, tmp = pc["bias"], pc["opamp"], pc["adc_filter"], pc["adc"], pc["temperature"]
        self.rng, self.dt = rng, dt
        self.vbias = b["vdd_v"] * b["r_bottom_ohm"] / (b["r_top_ohm"] + b["r_bottom_ohm"])
        self.rf = ch["rf_ohm"]
        self.cf = op["cf_f"]
        self.v_lo = op["rail_low_v"] + op["headroom_low_v"]
        self.v_hi = op["rail_high_v"] - op["headroom_high_v"]
        self.tau_amp = self.rf * self.cf
        self.tau_flt = flt["r_ohm"] * flt["c_f"]
        self.vref = adc["vref_v"]
        self.full = (1 << adc["bits"]) - 1
        self.noise = adc["noise_counts"]
        self.fault = ch.get("fault", "")
        self.k = sensor_k(model)
        self.r_open = model["open_resistance_ohm"]
        self.f_max = model["max_force_n"]
        self.creep = model["creep_per_decade"]
        d_t = tmp["temp_c"] - tmp["ref_c"]
        self.k_temp = 1 + tmp["sensitivity_per_c"] * d_t
        self.g_offset = tmp["offset_siemens_per_c"] * d_t
        self.loaded_s = 0.0
        self.v_amp = self.v_adc = self.vbias

    # The formulas, usable on their own (tests, the dashboard's readouts)
    def conductance(self, force_n):
        """1/Rsensor in siemens. Unplugged: 0. Short: infinite."""
        if self.fault == "unplugged":
            return 0.0
        if self.fault == "short":
            return math.inf
        g = 1 / self.r_open
        if force_n > 0:
            g = max(g, self.k * self.k_temp * min(force_n, self.f_max))
            if self.creep:
                g *= 1 + self.creep * math.log10(1 + self.loaded_s)
        return max(0.0, g + self.g_offset)

    def vout_ideal(self, g):
        """Vout = VBIAS (1 + Rf / Rsensor) = VBIAS (1 + Rf x G)."""
        return math.inf if math.isinf(g) else self.vbias * (1 + self.rf * g)

    def clamp(self, v):
        return min(max(v, self.v_lo), self.v_hi)

    def to_counts(self, v):
        return int(min(max(round(v / self.vref * self.full), 0), self.full))

    def counts_to_volts(self, c):
        return c * self.vref / self.full

    def step(self, force_n, substeps=10):
        """One sample: returns (ADC counts, volts at the ADC pin)."""
        self.loaded_s = self.loaded_s + self.dt if force_n > 0.5 else 0.0
        target = self.clamp(self.vout_ideal(self.conductance(force_n)))
        h = self.dt / substeps
        k_amp = 1 - math.exp(-h / self.tau_amp) if self.tau_amp > 0 else 1.0
        k_flt = 1 - math.exp(-h / self.tau_flt) if self.tau_flt > 0 else 1.0
        for _ in range(substeps):
            self.v_amp += (target - self.v_amp) * k_amp
            self.v_adc += (self.v_amp - self.v_adc) * k_flt
        counts = self.v_adc / self.vref * self.full + self.rng.normal(0, self.noise)
        return int(min(max(round(counts), 0), self.full)), self.v_adc


# ---------------------------------------------------------------------------------------
# Quaternions (w, x, y, z), ZYX Euler angles as the firmware computes them
# ---------------------------------------------------------------------------------------

def quat_from_euler(roll, pitch, yaw):
    cr, sr = math.cos(math.radians(roll) / 2), math.sin(math.radians(roll) / 2)
    cp, sp = math.cos(math.radians(pitch) / 2), math.sin(math.radians(pitch) / 2)
    cy, sy = math.cos(math.radians(yaw) / 2), math.sin(math.radians(yaw) / 2)
    return (cr * cp * cy + sr * sp * sy, sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy, cr * cp * sy - sr * sp * cy)


def quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw)


# ---------------------------------------------------------------------------------------
# The board
# ---------------------------------------------------------------------------------------

class PcbBoard:
    """Samples at the IMU report rate. tick() advances one sample period and returns
    (sample dict or None during a reset outage, events, label)."""

    def __init__(self, scenario, cfg, seed=None):
        self.raw_cfg = cfg
        self.cfg = cfg = fb.effective_config(cfg)
        pc = cfg["profile_pcb"]
        self.pc = pc
        self.dt = 1.0 / pc["imu"]["report_rate_hz"]
        self.rng = np.random.default_rng(cfg["board"]["seed"] if seed is None else seed)
        self.channels = pc["channel"]
        self.n_fsr = len(self.channels)
        self.scn = fb.SCENARIOS[scenario](cfg, self.n_fsr, self.rng)
        self.fe = [FrontEnd(cfg, ch, self.rng, self.dt) for ch in self.channels]
        imu = cfg["imu"]
        self.imu, self.pimu = imu, pc["imu"]
        self.mount = math.radians(pc["imu"]["binding_angle_deg"])
        self.q_mount = (math.cos(self.mount / 2), 0.0, 0.0, math.sin(self.mount / 2))
        self.acc_max = pc["imu"]["accel_range_g"] * G
        self.gyro_max = pc["imu"]["gyro_range_dps"]
        self.yaw_drift_dps = self.rng.normal(0, imu["yaw_drift_sd_dps"])
        self.gyro_bias = self.rng.normal(0, imu["gyro_bias_sd_dps"], 3)
        self.reset_cfg = pc["reset"]
        self.leds = pc["leds"]
        self.resets = sorted([(t, "module_reset") for t in self.reset_cfg["module_resets_at_s"]] +
                             [(t, "reset_button") for t in self.reset_cfg["button_presses_at_s"]])
        self.t = 0.0
        self.prev = None
        self.session = 0
        self.seq = 0
        self.boot_t = 0.0
        self.boot_kind = "power_on"
        self.first_after_boot = True
        self.yaw_ref = None
        self.down_until = -1.0
        self.short_s = [0.0] * self.n_fsr
        self.top_counts = [fe.to_counts(fe.v_hi) for fe in self.fe]

    @property
    def duration(self):
        return self.scn.duration

    @property
    def vbias(self):
        return self.fe[0].vbias if self.fe else 0.5

    def columns(self):
        return pcb_columns(self.n_fsr, self.pimu["output_quaternion"])

    def is_up(self, t=None):
        return (self.t if t is None else t) >= self.down_until

    def tick(self, connected=True):
        t = self.t
        events = []
        while self.resets and self.resets[0][0] <= t:
            _, kind = self.resets.pop(0)
            events.append(kind)
            self.down_until = t + self.reset_cfg["outage_s"]
            self.boot_kind = kind
        st = self.scn.state(t)
        roll, pitch, yaw, a_vert, a_lat, loads, label = st[:7]
        vib = st[7] if len(st) > 7 else None
        yaw += self.yaw_drift_dps * t

        # Board-frame rates and specific force, as in the esp32 profile
        if self.prev is None:
            self.prev = (roll, pitch, yaw)
        dr, dp, dy = ((roll - self.prev[0]) / self.dt, (pitch - self.prev[1]) / self.dt,
                      (yaw - self.prev[2]) / self.dt)
        self.prev = (roll, pitch, yaw)
        phi, th = math.radians(roll), math.radians(pitch)
        gyro = np.array([dr - dy * math.sin(th),
                         dp * math.cos(phi) + dy * math.cos(th) * math.sin(phi),
                         -dp * math.sin(phi) + dy * math.cos(th) * math.cos(phi)])
        f_up = G + a_vert
        acc = np.array([-f_up * math.sin(th),
                        f_up * math.sin(phi) * math.cos(th) + a_lat * math.cos(phi),
                        f_up * math.cos(phi) * math.cos(th) - a_lat * math.sin(phi)])
        if vib:
            gyro = gyro + np.array(vib["gyro"])
            acc = acc + np.array(vib["acc"])
        gyro = gyro + self.gyro_bias + self.rng.normal(0, self.imu["gyro_noise_dps"], 3)
        acc = acc * self.imu["accel_scale"] + self.rng.normal(0, self.imu["accel_noise_ms2"], 3)
        n = self.imu["orientation_noise_deg"]
        r_n, p_n, y_n = roll + self.rng.normal(0, n), pitch + self.rng.normal(0, n), yaw + self.rng.normal(0, n)

        forces = fb.map_loads(loads, self.channels)
        readings = [fe.step(f) for fe, f in zip(self.fe, forces)]
        for i, (c, _) in enumerate(readings):
            self.short_s[i] = self.short_s[i] + self.dt if c >= self.top_counts[i] - self.leds["short_margin_counts"] else 0.0
        self.t += self.dt

        if t < self.down_until:     # module in reset: nothing is sampled or sent
            return None, events, label
        if self.first_after_boot:
            if t > 0 or self.session or self.seq:
                self.session = (self.session + 1) & 0xFF
            self.seq = 0
            self.boot_t = t
            self.yaw_ref = y_n       # the game rotation vector starts at the heading at boot
            events.append("boot" if self.boot_kind == "power_on" else f"boot after {self.boot_kind}")

        # Into the binding frame: rotate about the board's vertical axis by the binding angle
        c, s = math.cos(self.mount), math.sin(self.mount)
        acc = np.array([acc[0] * c + acc[1] * s, -acc[0] * s + acc[1] * c, acc[2]])
        gyro = np.array([gyro[0] * c + gyro[1] * s, -gyro[0] * s + gyro[1] * c, gyro[2]])
        acc = np.clip(acc, -self.acc_max, self.acc_max)          # BNO085 full scale
        gyro = np.clip(gyro, -self.gyro_max, self.gyro_max)
        q = quat_mul(quat_from_euler(r_n, p_n, y_n - self.yaw_ref), self.q_mount)

        flags = 0
        up_since = t - self.boot_t
        green = connected or (t * self.leds["blink_hz"]) % 1 < 0.5
        red = up_since < self.leds["red_after_boot_s"] or any(x >= self.leds["short_detect_s"] for x in self.short_s)
        flags |= bp.FLAG_LED_GREEN if green else 0
        flags |= bp.FLAG_LED_RED if red else 0
        if self.first_after_boot:
            flags |= bp.FLAG_BOOT | (bp.FLAG_BUTTON_BOOT if self.boot_kind == "reset_button" else 0)
            self.first_after_boot = False
        sample = {"seq": self.seq, "t_ms": int(self.pc["boot_ms"] + round(up_since * 1000)),
                  "p0": readings[0][0] if self.n_fsr > 0 else 0,
                  "p1": readings[1][0] if self.n_fsr > 1 else 0,
                  "qw": q[0], "qx": q[1], "qy": q[2], "qz": q[3],
                  "ax": acc[0], "ay": acc[1], "az": acc[2], "gx": gyro[0], "gy": gyro[1], "gz": gyro[2],
                  "flags": flags, "session": self.session, "unit": self.pc["unit_id"]}
        self.seq = (self.seq + 1) & 0xFFFF
        return sample, events, label

    def schedule_boot(self):
        self.first_after_boot = True


# ---------------------------------------------------------------------------------------
# What the receiver (phone or PC) writes
# ---------------------------------------------------------------------------------------

def pcb_columns(n_fsr, quaternion):
    cols = ["unit", "session", "seq", "t_ms", "roll", "pitch", "yaw"]
    if quaternion:
        cols += ["qw", "qx", "qy", "qz"]
    cols += ["ax", "ay", "az", "gx", "gy", "gz"]
    cols += [f"p{i}_counts" for i in range(n_fsr)]
    return cols + ["led_green", "led_red", "event"]


def format_row(row, n_fsr, quaternion):
    out = [str(row.get("unit", 0)), str(row["session"]), str(row["seq"]), str(row["t_ms"]),
           f"{row['roll']:.2f}", f"{row['pitch']:.2f}", f"{row['yaw']:.2f}"]
    if quaternion:
        out += [f"{row[k]:.4f}" for k in ("qw", "qx", "qy", "qz")]
    out += [f"{row[k]:.3f}" for k in ("ax", "ay", "az")] + [f"{row[k]:.2f}" for k in ("gx", "gy", "gz")]
    out += [str(row[f"p{i}"]) for i in range(n_fsr)]
    out += [str(int(bool(row["flags"] & bp.FLAG_LED_GREEN))), str(int(bool(row["flags"] & bp.FLAG_LED_RED))),
            row.get("event", "")]
    return ",".join(out)


def header_lines(board):
    return [f"# PCB profile (simulated), PROVISIONAL packet format v{bp.FORMAT_VERSION}",
            f"# pressure in ADC counts (0..{board.fe[0].full if board.fe else 4095}, "
            f"{board.fe[0].vref if board.fe else 3.3} V), VBIAS {board.vbias:.3f} V",
            ",".join(board.columns())]


# ---------------------------------------------------------------------------------------
# Running: board -> link -> receiver
# ---------------------------------------------------------------------------------------

class Pipeline:
    """Board, Bluetooth link model and receiver, stepped one sample at a time.

    step() returns the rows delivered by then, each (arrival time s, row dict, label), in
    arrival order. Rows carry the receiver's event text (boots, reconnects)."""

    def __init__(self, board, link=None):
        self.board = board
        self.link = link or LinkModel(board.pc["ble"], board.rng)
        self.rx = Receiver()
        self.heap = []
        self.labels = {}
        self.counter = 0
        self.board_events = []

    def step(self):
        b = self.board
        t = b.t
        sample, events, label = b.tick(connected=self.link.is_up(t) and b.is_up(t))
        for e in events:
            self.board_events.append((t, e))
            if e in ("module_reset", "reset_button"):
                self.link.force_down(t, b.down_until)
                b.schedule_boot()
        if sample is not None:
            self.labels[(sample["session"], sample["seq"])] = label
            self.link.feed(t, sample["session"], sample)
        for arrival, payload in self.link.advance(t):
            heapq.heappush(self.heap, (arrival, self.counter, payload))
            self.counter += 1
        return self.deliver(t)

    def deliver(self, now):
        out = []
        while self.heap and self.heap[0][0] <= now:
            arrival, _, payload = heapq.heappop(self.heap)
            for row in self.rx.receive(payload, arrival, self.link.events_before(arrival)):
                out.append((arrival, row, self.labels.pop((row["session"], row["seq"]), "")))
        return out

    def flush(self):
        """Send what's still queued and deliver everything in flight (end of an offline run)."""
        t = self.board.t
        for _ in range(1000):
            if not self.link.queue:
                break
            t += self.link.interval
            for arrival, payload in self.link.advance(t):
                heapq.heappush(self.heap, (arrival, self.counter, payload))
                self.counter += 1
        return self.deliver(math.inf)


def run_offline(board, duration):
    pipe = Pipeline(board)
    rows = []
    for _ in range(fb.n_samples(board, duration)):
        rows.extend(pipe.step())
    rows.extend(pipe.flush())
    return rows, pipe


def run_stream(board, duration, out):
    rows, _ = run_offline(board, duration)
    q = board.pimu["output_quaternion"]
    for line in header_lines(board):
        out.write(line + "\n")
    for _, row, _ in rows:
        out.write(format_row(row, board.n_fsr, q) + "\n")


def run_log(board, duration, path, start_time=None):
    t0 = time.time() if start_time is None else start_time
    rows, _ = run_offline(board, duration)
    q = board.pimu["output_quaternion"]
    with open(path, "w", newline="") as f:
        f.write(",".join(["host_time"] + board.columns() + ["label"]) + "\r\n")
        for arrival, row, label in rows:
            f.write(f"{t0 + arrival:.4f},{format_row(row, board.n_fsr, q)},{label}\r\n")
    return len(rows)
