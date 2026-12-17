# IMU + pressure hand test

Bench rig for the Smart Snowboard. An ESP32 reads a BNO085 IMU (board angle and motion) and
FlexiForce A301-100 pressure sensors (foot force), then streams 100 Hz CSV over USB to a laptop,
which plots it live and logs it to a file.

```
A301 sensors ──┐
               ├── ESP32 ── USB ──► laptop: tools/live_imu.py ──► live plot + data/*.csv
BNO085 (SPI) ──┘
```

**Quick start**, if the board is already wired and flashed:

```
git checkout fsr-a301-bench
python3 -m venv .venv
.venv/bin/pip install -r imu-handtest/requirements.txt
mkdir -p data
.venv/bin/python imu-handtest/tools/live_imu.py --log data/test.csv
```

With no load, the pressure trace sits at about 142 mV and rises when a sensor is pressed. If
it doesn't, work through the steps below in order.

**No board?** `sim/fake_board.py` produces the same stream on a virtual serial port or as log
files, so software and data processing can go ahead without hardware. See `sim/README.md`.

---

## 1. Parts

| Part | Qty | Notes |
|---|---|---|
| ESP32 DevKit (classic, 38-pin) | 1 | Use a USB **data** cable. Charge-only cables don't show a port. |
| Adafruit BNO085 breakout | 1 | Wired over SPI (see below) |
| Tekscan FlexiForce A301-100 | 1–2 | 445 N rated, 9.5 mm sensing area |
| 200 kΩ resistor | 1 per sensor | Pull-down for each sensor |
| 0.1 µF capacitor | 1 per sensor | Noise filter. Use 47 nF for riding tests (see notes). |
| Breadboard and jumpers | | Plus 2 jumpers from ESP32 3V3 and GND to the rails |

## 2. Wiring

Disconnect USB before rewiring.

### Power rails (easy to miss)

| ESP32 pin | Breadboard |
|---|---|
| 3V3 | + rail |
| GND | − rail |

The pressure circuit depends on these two jumpers. If the − rail isn't connected to ESP32 GND,
the sensor pin floats and the plot shows full-scale noise even with no load. On long
breadboards the rails are often **split in the middle**, so put everything on the same half.

### Pressure sensors (A301-100)

```
3V3 (+ rail) ──── A301 outer pin
                  A301 centre pin     (leave empty)
                  A301 outer pin ──┬──── GPIO34      sensor 1
                                   ├── 200 kΩ ──── GND (− rail)
                                   └── 0.1 µF ──── GND (− rail)
```

Sensor 2 is identical, on **GPIO35**, with its **own** 200 kΩ and 0.1 µF. Use only ADC1 pins
(GPIO32–39); ADC2 pins stop working when Bluetooth or Wi-Fi is on. The A301 tail is
heat-sensitive polyester, so solder quickly or use crimp or clip connectors.

### BNO085 IMU (SPI)

| Adafruit BNO085 | ESP32 |
|---|---|
| VIN | 3V3 |
| GND | GND |
| SCL (SPI clock) | GPIO18 (SCK) |
| SDA (SPI data out) | GPIO19 (MISO) |
| DI (SPI data in) | GPIO23 (MOSI) |
| CS | GPIO27 |
| INT | GPIO26 |
| RST | GPIO25 |
| P0 | 3V3 |
| P1 | 3V3 |

P0 and P1 must both be high at reset to select SPI mode. Leave the other breakout pins
disconnected. The STEMMA QT cable cannot carry SPI. **The BNO085 must be connected:** the
sketch waits for it at startup and won't stream pressure data without it.

## 3. Install the tools (once per laptop)

### Firmware toolchain

These are Arduino dependencies, not Python ones, so they are **not** in `requirements.txt`.
The versions below are the ones the rig was tested with.

**Arduino IDE:**

1. Settings → *Additional boards manager URLs*:
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
2. Boards Manager → install **esp32 by Espressif, 3.3.12**
3. Library Manager → install **Adafruit BNO08x 1.2.7** and accept its dependencies
   (Adafruit BusIO, Adafruit Unified Sensor)
4. Tools → Board → **ESP32 Dev Module**

**Or arduino-cli** (macOS: `brew install arduino-cli`):

```
arduino-cli config init
arduino-cli config add board_manager.additional_urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core update-index
arduino-cli core install esp32:esp32@3.3.12
arduino-cli lib install "Adafruit BNO08x@1.2.7"
```

### Python (live plotter)

From the repo root:

| macOS / Linux | Windows (PowerShell) |
|---|---|
| `python3 -m venv .venv` | `py -m venv .venv` |
| `.venv/bin/pip install -r imu-handtest/requirements.txt` | `.venv\Scripts\pip install -r imu-handtest\requirements.txt` |

## 4. Flash the ESP32

Plug in the ESP32 and find its port:

- macOS: `ls /dev/cu.*`, which shows something like `/dev/cu.usbserial-0001`
- Windows: Device Manager → Ports, which shows something like `COM3`
- Or: `arduino-cli board list`

Flash with the IDE (open `firmware/imu_handtest_bno085/imu_handtest_bno085.ino` → Upload), or:

```
arduino-cli compile -b esp32:esp32:esp32 -u -p <port> imu-handtest/firmware/imu_handtest_bno085
```

The sketch on this branch is already set for the bench rig:

| Setting (top of sketch) | Value | Meaning |
|---|---|---|
| `FSR_PINS` | `{34, 35}` | Two sensors. Use `{34}` for one, or GPIO35 shows noise until it's wired. |
| `READABLE` | `false` | Full CSV for the plotter |
| `PRINT_EVERY` | `1` | Every sample (100 Hz) |

If flashing hangs at "Connecting...", hold the board's **BOOT** button until it starts writing.

## 5. Run the live plot

Close the Arduino Serial Monitor first, because only one program can use the port. Then, from
the repo root:

```
mkdir -p data
.venv/bin/python imu-handtest/tools/live_imu.py --log data/<test-name>.csv
```

Add `--port <port>` if the script picks the wrong device. On Windows, use
`.venv\Scripts\python imu-handtest\tools\live_imu.py ...`.

**In the plot window:**

| Key | Action |
|---|---|
| `0`–`9` | Write that digit into the CSV `label` column, e.g. one digit per test load |
| space | Clear the label |
| `z` | Zero yaw (BNO085) or recalibrate the gyro (GY-521, hold still) |

Stop with Ctrl+C or by closing the window. **Stop the logger before renaming or moving its
file;** otherwise it keeps writing to the renamed file.

**Log file names:** use `data/t<N>_<test>_<sensor-or-setting>.csv`, e.g.
`data/t3_scale_sweep_200k.csv`, and keep a note of what each label digit meant. `*.csv` is
git-ignored, so copy logs to the team Drive or decide to commit `data/`.

## 6. Check the rig before testing

| Check | How | Pass |
|---|---|---|
| Quiet at rest | Hands off everything for 10 s | Each wired channel holds steady at ~142 mV |
| Each sensor responds | Press sensor 1, then sensor 2 | Only the pressed channel rises, then returns to ~142 |
| IMU alive | Tilt the board | Roll and pitch follow smoothly |

Then run the bench tests: the scale sweep (2/5/10/15 kg on a bathroom scale, label 1–4) and the
step loads with weighed objects.

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Pressure swings full scale (~40 Hz) with no load | Pin floating: the − rail isn't connected to ESP32 GND, or the resistor is in the wrong row | Add the GND jumper; check split rails and rows |
| Pressure reads 142 and never moves when pressed | No 3V3 at the sensor (+ rail not powered), sensor leads in the wrong rows, or the resistor value is too small | Add the 3V3 jumper. Test by jumpering + rail → GPIO34 row, which should read ~3155. Use 200 kΩ, not 10 kΩ. |
| Pressed signal is a fuzzy block | Resistor too large (e.g. 2.2 MΩ) and/or no capacitor | 200 kΩ + 0.1 µF |
| Output stops at `# SPI bus started; initializing BNO085...` | BNO085 not answering (usually the DI wire, GPIO23) | Check DI, then SCL, SDA and CS, and P0/P1 = 3V3 |
| Plotter finds no port | Charge-only cable, Serial Monitor holding the port, or a missing USB driver (CP210x/CH340) | Use a data cable, close the Monitor, install the driver |
| Plot shows text instead of CSV | `READABLE = true` | Set `READABLE = false`, `PRINT_EVERY = 1`, then reflash |

---

## Reference

### CSV format

Columns: `t_ms,roll,pitch,yaw,roll_acc,pitch_acc,ax,ay,az,gx,gy,gz` (ms, degrees, m/s², deg/s),
then one `pN_mv` per pressure sensor (ADC millivolts, 8-sample average). The logger adds
`host_time` at the front and `label` at the end. Lines may arrive slightly faster than 100 Hz;
use `t_ms` for timing.

### Converting a reading to sensor resistance

R_sensor ≈ R_pulldown × (3300 − mV) / mV, with R_pulldown = 200 kΩ on the current rig. 142 mV is
the ESP32 ADC floor (11 dB attenuation), not 0 V, so readings at 142 mean "at or below the
floor". The ceiling is about 3155 mV.

### Why these component values

- **200 kΩ:** the A301 is several MΩ unloaded and hundreds of kΩ under light load. With
  10 kΩ, light presses stay under the 142 mV floor and read as nothing. With 2.2 MΩ the input
  picks up heavy mains hum. With 200 kΩ, a firm finger press reaches ~2000 mV, with ±1 mV
  noise at rest.
- **0.1 µF:** a low-pass filter (~8 Hz with 200 kΩ) that removes mains pickup and steadies ADC
  sampling. Before riding tests, swap to 47 nF (~17 Hz) so landing peaks aren't blunted.
- Smoothing beyond the 8-sample average belongs in post-processing, not firmware. Log raw.

### Output modes

- `READABLE = true`, `PRINT_EVERY = 50`: 2 lines/s of `roll:..,pitch:..` for Serial Monitor
  or Serial Plotter at 115200.
- `READABLE = false`, `PRINT_EVERY = 1`: full 100 Hz CSV for `tools/live_imu.py` (the
  bench default on this branch).

### Other sketches and sensors

- `firmware/imu_handtest_gy521`: GY-521 (MPU-6050) on I2C (VCC→3V3, GND→GND, SDA→GPIO21,
  SCL→GPIO22). No libraries, complementary filter, and yaw drifts. Hold it still for ~2 s
  after boot. Same pressure wiring and CSV format.
- Original FSR402 setup: same circuit with 10 kΩ instead of 200 kΩ and no capacitor.

### Status (2026-11-27)

- Sensor 1 (A301 on GPIO34, 200 kΩ + 0.1 µF) is verified: quiet at rest, clean response to
  pressure.
- Sensor 2 on GPIO35 still needs wiring and a check.
- To do: the scale sweep, to confirm 15 kg (~150 N) stays under ~3000 mV with 200 kΩ, then
  step-load calibration with weighed objects.
