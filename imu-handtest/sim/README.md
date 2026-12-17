# Fake board: the rig's data without the rig

`fake_board.py` stands in for the ESP32 + BNO085 + A301 bench rig, so the software and data
pipeline can be built without hardware. It prints exactly what
`firmware/imu_handtest_bno085` prints in CSV mode: the `#` startup lines, the header, and
100 Hz lines with the same columns and number formats. `tools/live_imu.py` can't tell the
difference.

Every number it uses, including the circuit parts on each pressure channel, is a setting in
[`rig.toml`](rig.toml).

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
```

On Windows, use `.venv\Scripts\python` and the `--log` mode. The live modes need Linux, macOS
or WSL. Python 3.11 or later is needed, to read `rig.toml`.

## The dashboard

`dashboard.py` starts a small server on your computer and opens http://127.0.0.1:8050 in your
browser. It works on Mac, Windows and Linux and needs no internet (the chart library is in
`dashboard/static`). Stop it with Ctrl+C in the terminal.

**Simulate tab.** Settings on the left, charts on the right.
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

**Log viewer tab.** Drop in any log: from the real rig (`live_imu.py --log`), the fake
board, or the dashboard's downloads. It shows the same charts with the labelled stretches
shaded, a summary (samples, length, rate, channels, labels, gaps, resets) and flags for
common problems: a channel that never leaves the floor (no supply or not wired), a floating
pin, readings stuck at the ceiling, lost samples, a board reset mid-log.

Options: `--config my_rig.toml` (start from your settings), `--port 8060` (if 8050 is taken),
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

The plotter's keys work in the live modes: digits set the label, and `z` zeroes yaw (the fake
board answers `# yaw zeroed`). Name simulated logs with `_sim` so they're never mistaken for
bench data.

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

**Where the sensors sit** isn't decided yet. The default puts p0 at the toe edge and p1 at the
heel edge under the front binding, each carrying 10% of that spot's load. At 100% a 9.5 mm
sensor would sit at the ceiling the whole run. Change `placement` and `load_share` when the
mounting is fixed.

**IMU.**
- Orientation is the scenario's truth plus noise, with a slow yaw drift (the game rotation
  vector has no magnetometer).
- The accelerometer reads gravity plus the scenario's vertical and sideways acceleration,
  rotated into the board frame, plus noise.
- The gyro reads body rates from the angle rates, plus a fixed bias and noise.
- `roll_acc` / `pitch_acc` are computed as the firmware does, so they disagree with `roll` /
  `pitch` while the board accelerates (turns, landings), as on the real board.
- Axis directions follow the firmware's maths. Check them against the real board's mounting
  before relying on signs.

**Not modelled:** any PCB part beyond supply, pull-down and filter capacitor (an amplifier
stage, say); the board resetting and resending its startup lines when the port opens; snow
vibration; temperature drift; USB timing jitter.

## Tests

```
.venv/bin/python -m unittest discover -s imu-handtest/sim -v
```

They check the format against the firmware's printf lines, the settings handling (overrides,
typos, per-channel parts), the physics against the README's numbers, and the dashboard's
server.
