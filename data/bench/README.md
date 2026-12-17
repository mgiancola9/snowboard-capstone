# Bench logs

Recorded with `imu-handtest/tools/live_imu.py --log` from the BNO085 sketch
(`imu-handtest/firmware/imu_handtest_bno085`). Columns: `host_time, t_ms, roll, pitch, yaw,
roll_acc, pitch_acc, ax, ay, az, gx, gy, gz, p0_mv[, p1_mv], label`, about 100 rows/s.
Pressure circuit: 3V3 → A301-100 → pin, pin → pull-down → GND, pin → 0.1 µF → GND.
p0 is GPIO34, p1 is GPIO35. No log here has labels.

| File | Date | Link | Pull-down | What was done |
|---|---|---|---|---|
| `t1_finger_100k_200k.csv` | 2026-11-27 | USB | 100k and 200k on p0 (which part is which isn't recorded) | Finger presses on p0, ~570 of them, peaks to ~2000 mV |
| `t2_objects_S1.csv` | 2026-11-27 | USB | not recorded | Objects placed on the sensors, peaks ~1400–1480 mV |
| `t3_ble_powerbank.csv` | 2026-12-17 | BLE, power bank | 200k both | First Bluetooth run, 228 s, riding (roll spans ±180°, up to 3.7 g); peaks 618 / 860 mV |
| `t4_ble_powerbank.csv` | 2026-12-17 | BLE, power bank | 200k both | 79 s riding, peaks ~550–580 mV |
| `t5_p0front300k_p1back100k.csv` | 2026-12-17 | BLE, power bank | p0 (front) 300k, p1 (back) 100k | 112 s riding, peaks 1026 / 499 mV |
| `t6_p0front300k_p1back100k.csv` | 2026-12-17 | BLE, power bank | p0 (front) 300k, p1 (back) 100k | 54 s riding; p0 loaded most of the run, p1 only twice, at the end |

The t0 test (2.2 MΩ pull-down) is not shared.

t3–t6 setup: riding a longboard, with the sensors inside the rider's boot and the breadboard,
ESP32 and power bank on the board.

Notes:
- t3–t6: standing and riding put only about 2–5 N through the sensors (from the sim's sensor
  curve), against ~20 N for a firm fingertip on the bare pad (t1). The boot spreads the load
  around the 9.5 mm pad, so it carries roughly 1% of the foot's load in this mounting.
- t5/t6 can't compare the two resistors: the two sensors were loaded differently.
- Bluetooth runs lost under 0.2% of samples (longest gap 25 ms).
- t3–t6 were stopped by killing the plotter, so a few final rows may be missing.
