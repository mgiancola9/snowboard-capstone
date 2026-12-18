# Findings from the first longboard rides (t3–t6)

Logs: `data/bench/t3`–`t6`, recorded 2026-12-17. Sensors inside the rider's boot under the
insole (no puck), p0 front of the foot, p1 back; breadboard, ESP32 and power bank on a
longboard; slow turns down a hallway; streamed over BLE. Setup details in
`data/bench/README.md`. Analysis scripts used the simulator's sensor curve where a force is
quoted, so treat newtons as approximate until a weight test.

## 1. Bluetooth works

No resets, longest gap 25 ms, a small fraction of samples lost. Good enough to ride
untethered.

## 2. The toe/heel signal is real, and matches the IMU

- Front and back sensors move in opposite directions in every run (correlation −0.2 to −0.4).
- In t4, front-minus-back pressure tracks board tilt with correlation **0.90**; t6 gives
  0.69. Pressure and the IMU agree about which edge the board is on: the basis for turn
  detection.
- Turn rhythm: an edge change every ~2.4 s (t4) and ~1.6 s (t6); tilt about ±6° (t4) up to
  ~20° (t6).

## 3. The IMU axis changed between runs

The edge shows up in pitch in t4/t6 but in roll in t3, most likely because the breadboard
was turned 90°. Fix the IMU in one orientation and record it; the pipeline needs a setting
for which axis is the edge.

## 4. Some stretches aren't riding

t3 spends about 100 s tilted past 30° (including roll wrapping past ±180°), t5 about 46 s:
the board carried or flipped. Those must be trimmed before analysis. The dashboard's Log
viewer now flags this.

## 5. The loads through the sensors are small

Peaks of 2–5 N, typical 1–2 N when loaded. The boot spreads the load around the 9.5 mm pad,
so it carries about 1% of the foot's load. The simulator's pcb profile now uses this
(`load_share` 0.008), and `imu-handtest/sim/examples/longboard_boot.toml` reproduces the
rides on the breadboard profile.

## 6. Different resistors need converting before comparing

t5/t6 used 300 kΩ on the front and 100 kΩ on the back, so raw mV aren't comparable: in t5
the front looks twice as loaded in mV (1026 vs 499 mV) but in force the back peaks higher
(4.6 vs 3.9 N). Each channel must be converted to conductance (or force) with its own
resistor first: Rsensor = Rpulldown × (3.3 V / V − 1). Also, 100 kΩ reads anything under
about 1.2 N as the 142 mV floor, i.e. as nothing.

## 7. PCB recommendation: R3 and R4 = 470 kΩ

The planned PCB mounting is the same as these runs (in the boot, no puck). Measured sensor
conductance: about 0.4 µS typical, 1.78 µS (≈ 560 kΩ) at the peak. On the PCB front end,
Vout = VBIAS × (1 + Rf / Rsensor), 12-bit ADC, VBIAS 620 counts:

| Rf | Unloaded | Typical | Hallway peak | 3× peak | 5× peak | Headroom to rail |
|---|---|---|---|---|---|---|
| 100k (schematic) | 633 | 645 | 731 | 952 | 1173 | 31× |
| 220k | 648 | 675 | 864 | 1350 | 1836 | 14× |
| 330k | 661 | 702 | 985 | 1715 | 2444 | 9.5× |
| **470k** | **679** | **737** | **1140** | **2179** | **3218** | **6.6×** |
| 680k | 705 | 789 | 1372 | 2875 | clips | 4.6× |
| 1M | 745 | 868 | 1726 | 3936 | clips | 3.1× |

470 kΩ gives about 500 counts of signal at today's peaks (vs about 100 at 100 kΩ), leaves
6.6× headroom for harder riding on snow, and separates an unplugged sensor (620) from an
unloaded one (679) clearly enough for firmware to flag a disconnect (13 counts apart at
100 kΩ). Cf (47 pF) can stay; the corner moves to about 7 kHz.

Could still shift it: the A201 (planned for the PCB) may differ from the A301 used here:
check one in the boot; if it reads clearly lower, 680 kΩ, if higher, 330 kΩ. If a harder
session peaks above about 5× these runs, 330 kΩ. Buy a few 330k and 680k in the same
footprint as a cheap fallback.

## 8. Simulator matches

- Noise, sensor steps and timing fitted to t1/t2 (gyro steps 0.112 °/s, gravity reads 9.61,
  `t_ms` jitter ±1 ms).
- In-boot load share fitted to t3–t6.

## Not yet possible from these logs

- Force calibration (no labelled weights).
- Turn-detection accuracy (no labels or video).
- Front/rear balance and loading sequence (one boot).
- Speed (no GPS).
