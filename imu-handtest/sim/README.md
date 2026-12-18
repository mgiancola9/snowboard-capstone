# Fake board: the rig's data without the rig

`fake_board.py` stands in for the ESP32 + BNO085 + A301 bench rig, so the software and data
pipeline can be built without hardware. It prints exactly what
`firmware/imu_handtest_bno085` prints in CSV mode: the `#` startup lines, the header, and
100 Hz lines with the same columns and number formats. `tools/live_imu.py` can't tell the
difference.

Every number it uses, including the circuit parts on each pressure channel, is a setting in
[`rig.toml`](rig.toml).

It has two hardware profiles:

- **`esp32`** (the default): the breadboard rig above, exactly as before.
- **`pcb`**: the PCB being ordered: STM32WB5MMG talking Bluetooth to a phone, A201 sensors
  through an op-amp front end, the BNO085 on the binding. See [The PCB profile](#the-pcb-profile).

Pick one with `--profile pcb`, `profile = "pcb"` in a settings file, or the switch at the top
of the dashboard.

The data is modelled, not recorded. Use it to build and test code, not to draw conclusions
about the sensors. Replace the model's numbers with bench results as they come in.

## Quick start

From the repo root, once:

```
python3 -m venv .venv                  # or: uv venv .venv
.venv/bin/pip install -r imu-handtest/requirements.txt
mkdir -p data
```

Then:

```
# The dashboard in your browser: settings, charts, live mode, log viewer (any OS)
.venv/bin/python imu-handtest/sim/dashboard.py

# Watch it live in the real plotter (one command; close the window to stop)
.venv/bin/python imu-handtest/sim/fake_board.py --scenario ride --plot

# Make a log file for pipeline work, instantly
.venv/bin/python imu-handtest/sim/fake_board.py --scenario carve --log data/carve_sim.csv

# The same from the PCB, as the phone would log it
.venv/bin/python imu-handtest/sim/fake_board.py --profile pcb --scenario carve --log data/carve_pcb_sim.csv
```

On Windows, use `.venv\Scripts\python` and the `--log` mode. The live modes need Linux, macOS
or WSL. Python 3.11 or later is needed, to read `rig.toml`.

## The dashboard

`dashboard.py` starts a small server on your computer and opens http://127.0.0.1:8050 in your
browser. It works on Mac, Windows and Linux and needs no internet (the chart library is in
`dashboard/static`). Stop it with Ctrl+C in the terminal.

**Simulate tab.** Settings on the left, charts on the right. **Profile** at the top switches
between the bench rig and the PCB; the settings, charts and checks change with it.
- Pick a scenario and change the circuit (supply, pull-down, filter capacitor), each
  pressure sensor (placement, load share, wiring fault, its own parts), the rider, the
  scenario's shape, and under *Everything else* every other setting in `rig.toml`. The
  charts redraw as you change things, and the summary table under them gives min, mean,
  max and time at the ADC floor and ceiling per signal.
- **Play live** streams it in real time like the board. Keys `0`–`9` set the label, space
  clears it; **Record** then **Stop and save** downloads what was streamed, labels included.
- **Download CSV** saves the run in the layout `live_imu.py --log` writes.
- **Settings as TOML** gives your changes as a settings file, to use with `--config`.
- Drag across a chart to zoom (all four follow), double-click to zoom out. Hover for values.
- On the **pcb** profile: pressure is in ADC counts, with volts in the hover readout and
  dotted lines at VBIAS and the top rail; the IMU charts have dotted lines at ±8 g and
  ±2000 °/s. The status (green) and error (red) LEDs are shown above the charts, at the
  cursor or the latest sample. Boots, reset-button presses and link drops are marked on the
  charts and listed under them with lost samples. The settings cover the front-end parts
  (bias divider, Rf per channel, Cf, ADC filter), the sensor model, temperature, the IMU,
  the Bluetooth link and scheduled resets.

**Log viewer tab.** Drop in any log: from the real rig (`live_imu.py --log`), the fake
board, or the dashboard's downloads. It shows the same charts with the labelled stretches
shaded, a summary (samples, length, rate, channels, labels, gaps, resets) and flags for
common problems: a channel that never leaves the floor (no supply or not wired), a floating
pin, readings stuck at the ceiling, lost samples, a board reset mid-log.

PCB logs (they have `seq` and `p0_counts` columns) get their own checks: a channel stuck at
VBIAS (unplugged, or never loaded), a channel at the top rail (short), accelerometer or gyro
at full scale (8 g / 2000 °/s), sequence gaps per session with the samples lost, and module
resets (new sessions). PCB logs are charted against receive time, since `t_ms` restarts at
every boot. The viewer assumes the default scale (12-bit, 3.3 V, VBIAS 620 counts).

Options: `--config my_rig.toml` (start from your settings), `--profile pcb` (start on the PCB),
`--port 8060` (if 8050 is taken),
`--no-browser`, and `--host 0.0.0.0` to let others on your network open it (off by default).

## Changing the rig

There are three ways, from quickest to most lasting:

1. **One setting, one run:** `--set section.key=value`. Several are fine.
   ```
   --set pcb.pulldown_ohm=100e3
   --set pcb.filter_cap_f=47e-9
   --set channel.1.fault=floating          # channels count from 0
   --set channel.0.pulldown_ohm=10e3       # a part on one channel only
   --set rider.mass_kg=60
   ```
   Or change it in the dashboard and copy **Settings as TOML**.
2. **Your own settings file:** put only what you change in it and pass `--config`.
   `examples/riding_rig.toml` shows one: four sensors, a 47 nF capacitor, one channel with a
   different resistor. Several `--config` files stack, last wins, and `--set` goes on top.
3. **Edit `rig.toml` itself**, when the team agrees the rig has changed (for example, the
   real scale-sweep numbers).

`--print-config` prints the settings in effect after all of that; paste its output into a
file to start your own. A misspelt setting is an error, not silently ignored.

### What's in rig.toml

| Section | Settings |
|---|---|
| `[board]` | output rate, boot time, random seed |
| `[adc]` | ESP32 floor (142 mV), ceiling (3155 mV), noise |
| `[pcb]` | supply voltage, pull-down resistor, filter capacitor: the default for every channel |
| `[[channel]]` | one block per pressure sensor, in column order (p0, p1, ...): name, pin, where it sits, how much of that spot's load it carries, a wiring fault, and its own resistor, capacitor or supply if it differs from `[pcb]` |
| `[sensor]` | the A301's force-to-resistance curve, open-circuit resistance, rated range, creep |
| `[imu]` | orientation, accelerometer and gyro noise, gyro bias, yaw drift |
| `[rider]` | mass, share on the front foot |
| `[scenario.*]` | each scenario's length and shape (turn time, edge angle, jump height, sweep loads...) |
| `profile` | `"esp32"` or `"pcb"` |
| `[sensor_models.*]` | A301 and A201: 1/R = k·F, open-circuit resistance, rated range, creep, optional measured points |
| `[profile_pcb]` and below | everything the pcb profile adds: channels with Rf, bias divider, op-amp, ADC filter, 12-bit ADC, IMU ranges, Bluetooth link, resets, LEDs, temperature, overrides (see below) |

`[adc]`, `[pcb]`, `[[channel]]` and `[sensor]` are the bench rig's (esp32 only). `[pcb]` is
the breadboard divider; the name predates the PCB and is kept so old settings files work.

Each setting has a comment in the file saying what it is and where its value came from.

## Scenarios

| `--scenario` | Length | What happens |
|---|---|---|
| `still` | 30 s | Flat on the bench, hands off (the README's "quiet at rest" check) |
| `tilt` | 40 s | Hand test: roll ±35°, pitch ±25°, yaw ±60°, then a 20 N press on each sensor in turn |
| `scale-sweep` | 44 s | 2 / 5 / 10 / 15 kg on one sensor, each held 6 s, labels 1–4 (the README's bench test) |
| `carve` | 60 s | Linked heelside/toeside turns: ±30° edge roll, yaw swinging, weight moving toe ↔ heel |
| `jump` | 32 s | An ollie every 8 s: tail press, ~0.6 s airborne (\|a\| ≈ 0, sensors unloaded), ~4 g landing |
| `ride` | 70 s | Standing, carving, a jump, more carving, stopped |
| `hard-snow-chatter` | 40 s | Carving on hard, rough snow: 20–180 Hz vibration on the IMU and the pressure (amplitudes PLACEHOLDER). Content above 50 Hz aliases into the 100 Hz data, as on the real board |

On the pcb profile, `jump` adds a 12 g landing shock (PLACEHOLDER) so the accelerometer
clips at 8 g; set by `[profile_pcb.override.scenario.jump]`.

`--duration` overrides the length (the live modes run until you stop them). `--seed` makes a
run repeatable; same seed and same settings give the same data.

## Output modes

| Flag | What you get |
|---|---|
| `--plot` | a virtual serial port with `tools/live_imu.py` already attached; `--plot-log FILE` makes the plotter log too |
| `--serial` | the virtual port only, for your own reader; `--link /tmp/fake-esp32` gives it a fixed name |
| `--log FILE` | the layout `live_imu.py --log` writes (`host_time`, the board's columns, `label`) |
| `--out FILE` | the raw serial stream, startup lines included |
| none | the raw stream on stdout |
| `--ble` | pcb only: the Bluetooth stand-in on a local TCP port (see below) |
| `--fit-sensor CSV` | fit a sensor model to measured points and exit (see below) |

`--plot` and `--serial` are esp32 only: the PCB has no USB data link. For the pcb profile,
`--log` and `--out` write what the phone would receive: rows after the Bluetooth link, with
its losses, drops and resets.

The plotter's keys work in the live modes: digits set the label, and `z` zeroes yaw (the fake
board answers `# yaw zeroed`). Name simulated logs with `_sim` so they're never mistaken for
bench data.

`examples/longboard_boot.toml` reproduces the 2026-12-17 longboard rides (t3–t6): slow
2-second turns, small edge angles, sensors in the boot carrying about 1% of the foot's load,
300 kΩ front and 100 kΩ back. Its peaks match t5 (about 1030 / 500 mV).

## Model and assumptions

**Pressure.** Each channel is the README's divider: supply → A301 → pin, pin → pull-down →
GND, pin → capacitor → GND. The A301's conductance is taken as linear in force:
R = `ref_resistance_ohm` × `ref_force_n` / F, flat above `max_force_n`, `open_resistance_ohm`
unloaded. The pin voltage settles through the RC filter (time constant C × R_pull-down ∥
R_sensor), gets the ADC noise, and is clamped to the floor and ceiling. Creep is off by
default (`creep_per_decade`).

The curve (130 kΩ at 20 N) is fitted to one number from the README: a firm finger press reads
about 2000 mV. It gives 2 / 5 / 10 / 15 kg ≈ 1990 / 2610 / 2910 / 3030 mV. **That is the
model's guess, not a prediction.** When the real scale sweep is done, fit `ref_force_n` and
`ref_resistance_ohm` to it.

**Where the sensors sit.** p0 sits at the toe and p1 at the heel under the front binding. The
esp32 default has each carrying 10% of that spot's load (a bench-rig guess). The longboard
rides t3–t6, with the sensors inside the boot under the insole and no puck, measured about
1% (`load_share` 0.008; peaks 2–5 N). That is the planned mounting, so the pcb profile uses
0.008, and `examples/longboard_boot.toml` does the same on the esp32 profile.

**IMU.**
- Orientation is the scenario's truth plus noise, with a slow yaw drift (the game rotation
  vector has no magnetometer).
- The accelerometer reads gravity plus the scenario's vertical and sideways acceleration,
  rotated into the board frame, plus noise.
- The gyro reads body rates from the angle rates, plus a fixed bias and noise.
- `roll_acc` / `pitch_acc` are computed as the firmware does, so they disagree with `roll` /
  `pitch` while the board accelerates (turns, landings), as on the real board.
- Noise, output steps and timing are fitted to the first bench logs
  (`data/bench/t1_*.csv`, `t2_*.csv`): gyro and accelerometer readings come in the BNO085's
  own steps (0.112 °/s, 0.0039 m/s²), gravity reads 9.61 m/s² (`accel_scale` 0.98, measured
  on one unit), and each `t_ms` is off its 10 ms slot by about 1 ms, so gaps run 5–16 ms as
  on the rig. **Use `t_ms` for time; don't assume 10 ms per sample.**
- Axis directions follow the firmware's maths. Check them against the real board's mounting
  before relying on signs.

**Not modelled (esp32):** any part beyond supply, pull-down and filter capacitor; the board
resetting and resending its startup lines when the port opens; host-side USB delays
(`host_time` is evenly spaced). (The pcb
profile adds the op-amp stage, vibration and temperature drift.)

## The PCB profile

`--profile pcb` models the PCB from its schematic. Settings are in `[profile_pcb]` in
`rig.toml`; each has a comment giving its source. **Values marked PLACEHOLDER are guesses**;
values marked PROVISIONAL stand in for firmware that isn't written yet. Replace both as the
board, the datasheets and the firmware arrive.

**Hardware facts used:** STM32WB5MMG with Bluetooth to a phone, no USB data link. Pressure on
PA0 (forefoot) and PA1 (heel). BNO085 on SPI with INT, RST and WAKE. Green LED on PB5, red on
PB7, reset button on NRST. No battery measurement. Mounted on the binding, so the IMU axes
are the binding's, not the board's.

### Pressure chain

```
VBIAS = VDD × R_bottom / (R_top + R_bottom)  = 3.3 × 10k / (56k + 10k) = 0.5 V   (buffered)
Vout  = VBIAS × (1 + Rf / Rsensor)           TLV9004 inverting stage referenced to VBIAS
      clamped to [rail_low + headroom_low, rail_high − headroom_high]
      then Rf·Cf (47 pF) and the 1 kΩ / 100 nF RC filter (≈ 1.6 kHz)
counts = round(V / VREF × 4095)              STM32 12-bit ADC, VREF 3.3 V
```

The ESP32 floor and ceiling do not apply. `Rf` is set per channel (`rf_ohm`; R3 forefoot,
R4 heel, 100 kΩ by default).

**Sensor.** `sensor_model` picks a `[sensor_models.*]` entry; the pcb default is the A201
(100 lb). 1/R = k·F, so Vout is linear in force. `k` is a PLACEHOLDER (≈ 25 kΩ at 445 N)
until it's measured. Creep raises the conductance by `creep_per_decade` per decade of time
under load (PLACEHOLDER). Unloaded, the sensor is `open_resistance_ohm` (5 MΩ).

**Fitting k from bench points.** Measure (load, resistance) pairs with a multimeter and save
a CSV:

```
load_kg,resistance_ohm
2,566000
5,226000
```

(`load_n` instead of `load_kg` works too.) Then:

```
.venv/bin/python imu-handtest/sim/fake_board.py --fit-sensor data/a201_points.csv
```

prints k, R² and the worst error, and the line to paste into `rig.toml`. Or set
`points_csv = "data/a201_points.csv"` in the sensor model and the fit is used on every run
(paths are relative to the `sim` folder unless absolute).

**Cold.** `[profile_pcb.temperature]`: k changes by `sensitivity_per_c` per °C from `ref_c`,
and the zero-load conductance by `offset_siemens_per_c` (both PLACEHOLDER). At −20 °C the
unloaded reading rises by about 5 counts and a press reads lower.

### Faults (pcb)

| `fault` | Reads | Why |
|---|---|---|
| `unplugged` | VBIAS (≈ 620 counts) | no sensor: Rsensor = ∞, so Vout = VBIAS |
| `short` | the top rail (≈ 4070 counts) | Rsensor = 0: the op-amp saturates; the red LED lights after `short_detect_s` |
| module reset | nothing for `outage_s`, then a new session | `[profile_pcb.reset] module_resets_at_s`: the stream stops, then restarts with session + 1 and seq 0 |
| reset button | same, marked as the button | `button_presses_at_s`; the first sample has the button flag |

`floating` and `no-3v3` are esp32 faults and are refused on the pcb profile.

### IMU

The accelerometer clips at ±8 g (`accel_range_g`) and the gyro at ±2000 °/s
(`gyro_range_dps`); landing spikes clip there. Report rate `report_rate_hz` (100 Hz). Axes
are rotated into the binding frame by `binding_angle_deg` (PLACEHOLDER, 15°) about the
vertical. Orientation is the game rotation vector as a quaternion (always in the packet;
`output_quaternion = true` adds qw..qz columns); roll, pitch and yaw are computed from it
with the firmware's formulas, and yaw starts at 0 at each boot.

### Bluetooth: PROVISIONAL packet format

The real firmware format isn't written. **The format the simulator uses is provisional** and
defined in one place, [`ble_packets.py`](ble_packets.py) (version 2). When the firmware fixes
the real one, change that file and bump the version.

A notification payload is a 4-byte header (version, unit, session, sample count) then 31-byte
samples, little-endian. `unit` is 0 for the front binding unit and 1 for the rear
(`profile_pcb.unit_id`), so the phone can tell the two apart; version 2 added it.

| Bytes | Field | Scaling |
|---|---|---|
| u16 | `seq` | per sample; wraps at 65536; restarts at 0 on boot |
| u32 | `t_ms` | ms since boot |
| u16 ×2 | `p0`, `p1` | ADC counts (forefoot, heel) |
| i16 ×4 | `qw qx qy qz` | Q14 (÷ 16384), BNO085 native |
| i16 ×3 | `ax ay az` | Q8 m/s² (÷ 256); saturates at ±128 m/s² (≈ 13 g) |
| i16 ×3 | `gx gy gz` | Q9 rad/s (÷ 512) |
| u8 | flags | bit 0 green LED, bit 1 red LED, bit 2 reset-button boot, bit 3 first sample after a boot |

At the 244-byte payload (MTU 247), 7 samples fit per notification. **The default BLE MTU
(23, a 20-byte payload) can't carry even one sample**, so the firmware must negotiate a
larger MTU; the simulator refuses a `payload_bytes` under 35.

**The link model** (`[profile_pcb.ble]`): samples queue in the firmware's send buffer
(`tx_buffer_samples`, oldest dropped when full). Every `connection_interval_ms` up to
`notifications_per_interval` notifications go out, each as full as `payload_bytes` allows.
Each is lost with `loss_rate`; disconnects come at `disconnects_at_s` or at random
(`disconnect_mean_interval_s`) and last `reconnect_s`, and samples made while disconnected
are lost; delivery is delayed by `latency_ms` plus up to `latency_jitter_ms`. The receiver
writes the gaps it sees into the `event` column (`3 samples lost`, `disconnected;
reconnected`, `boot`, `boot (reset button)`). Interval, notifications per interval,
reconnect time and buffer size are PLACEHOLDERs: they depend on the phone.

**The stand-in link.** Serve the PCB's stream on a local TCP port, framed as Bluetooth
notifications (u16 length, then the payload), in real time:

```
.venv/bin/python imu-handtest/sim/fake_board.py --profile pcb --scenario ride --ble
.venv/bin/python imu-handtest/sim/ble_link.py --log data/ride_ble_sim.csv     # in another terminal
```

The server drops the connection when the link drops and refuses connections until it
reconnects; `ble_link.py` is a reference receiver that reconnects on its own. Use it, or
`ble_link.connect()` and `ble_packets.unpack_notification()`, as the starting point for the
phone app's decoder. Port: `port` (8765).

**Output columns (pcb):** `unit, session, seq, t_ms, roll, pitch, yaw, [qw, qx, qy, qz,] ax, ay,
az, gx, gy, gz, p0_counts, p1_counts, led_green, led_red, event`. `--log` adds `host_time`
first (receive time) and `label` last.

### LEDs (PROVISIONAL)

Green (PB5) blinks at `blink_hz` while not connected and is solid while streaming. Red (PB7)
lights for `red_after_boot_s` after each boot and while a channel sits within
`short_margin_counts` of the top rail for `short_detect_s`. Both are in every sample's flags
and in the `led_green` / `led_red` columns.

### Every PLACEHOLDER

| Setting | Value | Replace with |
|---|---|---|
| `sensor_models.a201.k_siemens_per_n` | 9e-8 S/N (≈ 25 kΩ at 445 N) | a fit to bench points (`--fit-sensor`) |
| `sensor_models.a201.creep_per_decade` | 0.03 | the A201 datasheet or a hold test |
| `profile_pcb.boot_ms` | 0 | the firmware's tick at the first sample |
| `profile_pcb.opamp.headroom_low_v`, `headroom_high_v` | 0.02 V | the TLV9004 datasheet's output swing at the load |
| `profile_pcb.adc.noise_counts` | 1.5 counts rms | a measurement on the board |
| `profile_pcb.imu.binding_angle_deg` | 15° | the rider's binding angle |
| `profile_pcb.ble.connection_interval_ms` | 15 ms | what the phone negotiates |
| `profile_pcb.ble.notifications_per_interval` | 4 | the phone's radio |
| `profile_pcb.ble.reconnect_s` | 1.5 s | a measurement with the phone app |
| `profile_pcb.ble.tx_buffer_samples` | 256 | the firmware's buffer |
| `profile_pcb.reset.outage_s` | 1.5 s | boot + reconnect time, measured |
| `profile_pcb.temperature.sensitivity_per_c` | 0.0065 /°C | the A201 datasheet (up to 0.36 %/°F) or a cold test |
| `profile_pcb.temperature.offset_siemens_per_c` | −2e-9 S/°C | a cold test |
| `profile_pcb.override.scenario.jump.landing_shock_g` | 12 g | a landing logged on the binding |
| `scenario.hard_snow_chatter.vib_accel_g`, `vib_gyro_dps`, `vib_load_share`, `band_low_hz`, `band_high_hz` | 1.5 g, 40 °/s, 0.25, 20–180 Hz | a log on hard snow |

### What the model already says about the design

These follow from the schematic values and the placeholder k; check them once k is
measured.

- **Rf: 470 kΩ recommended for R3/R4 (schematic: 100 kΩ).** From the longboard rides t3–t6
  (sensor in the boot, no puck, the planned mounting): a loaded sensor measured about 0.4 µS
  typical and 1.78 µS (≈ 560 kΩ) at the peak. At 470 kΩ that peak reads about 1140 counts
  (rest ≈ 680, VBIAS 620), leaving 6.6× headroom to the top rail for harder riding on snow;
  at 100 kΩ the same peak is only about 100 counts above rest. The profile keeps 100 kΩ until
  the schematic changes; try `--set profile_pcb.channel.0.rf_ohm=470e3` (and `.1.`). If the
  A201 reads clearly lower than the A301 in the boot, 680 kΩ; if a harder session peaks above
  about 5× t3–t6, 330 kΩ.

- **Unplugged and unloaded look almost the same.** With Rf = 100 kΩ an unloaded A201 (5 MΩ)
  reads about 633 counts and an unplugged one 620 (VBIAS): about 13 counts apart, a few
  times the ADC noise. The firmware can't reliably tell a disconnected sensor from an idle
  one by level alone. Options: a larger Rf, a known preload on the sensor, or a pull-up
  that sends an open input to a rail.
- **Resolution at 100 kΩ.** The rated 445 N reaches about 2.5 V (≈ 3100 counts), so the span
  is roughly 5.5 counts per newton and the top ~0.8 V of the ADC goes unused; a 20 N press
  is only about 100 counts above rest. A larger Rf uses more of the range but reaches the
  top rail sooner (the dashboard shows the Rsensor at full scale for each Rf).
- **The default BLE MTU is too small** for one sample (see above).
- **The packet's Q8 acceleration saturates at about 13 g**, so a 16 g accelerometer range
  would be cut in the packet unless the scaling changes.

### Overrides

Shared settings (`[imu]` noise, `[rider]`, `[scenario.*]`, `[board]`) apply to both profiles.
Where the PCB differs, put the change under `[profile_pcb.override]` with the same layout,
for example `[profile_pcb.override.scenario.jump] landing_shock_g = 12.0`. It's merged only
on the pcb profile. `--set` works the same way:
`--set profile_pcb.channel.0.rf_ohm=220e3`, `--set profile_pcb.ble.loss_rate=0.05`.

## Tests

```
.venv/bin/python -m unittest discover -s imu-handtest/sim -v
```

They check the format against the firmware's printf lines, the settings handling (overrides,
typos, per-channel parts), the physics against the README's numbers, and the dashboard's
server. `test_pcb.py` covers the pcb profile: the op-amp formula (unplugged gives VBIAS),
rail clamping, ADC conversion, IMU clipping, each fault and reset, Bluetooth loss,
disconnects and the TCP stand-in, the packet round trip, sensor fitting, every scenario in
every output mode, and a fixed hash of the esp32 output so the bench-rig profile can't drift.
