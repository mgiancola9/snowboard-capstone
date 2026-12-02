# IMU hand test

Proof of concept: ESP32 + IMU streaming orientation over USB, plotted live on a laptop.

| Sketch | IMU | Notes |
|---|---|---|
| `firmware/imu_handtest_gy521` | GY-521 (MPU-6050) | No libraries. Complementary filter on the ESP32. Yaw drifts (no magnetometer). |
| `firmware/imu_handtest_bno085` | Adafruit BNO085 over SPI | Needs the "Adafruit BNO08x" library. Orientation fused on the chip. |

Both print the same CSV columns at 100 Hz:
`t_ms,roll,pitch,yaw,roll_acc,pitch_acc,ax,ay,az,gx,gy,gz` (degrees, m/s², deg/s),
followed by one `pN_mv` column per FSR pressure sensor.

## FlexiForce A301-100 wiring (current bench setup, BNO085 sketch)

The BNO085 sketch now defaults to two sensors (`FSR_PINS = {34, 35}`) and full-rate CSV
(`READABLE = false`, `PRINT_EVERY = 1`) for `tools/live_imu.py`.

```
3V3 (+ rail) ──── A301 outer pin
                  A301 centre pin     (leave empty)
                  A301 outer pin ──┬──── GPIO34   (sensor 2: GPIO35, with its own R and C)
                                   ├── 200 kΩ ──── GND (− rail)
                                   └── 0.1 µF ──── GND (− rail)
```

- **Jumper the breadboard rails to the ESP32.** Run a jumper from ESP32 3V3 to the + rail and
  from ESP32 GND to the − rail. If the resistor's rail isn't grounded, the pin floats and reads
  mains hum (full-scale swings at ~40 Hz). Watch for split rails on long breadboards.
- **Why 200 kΩ:** the A301 is several MΩ unloaded and hundreds of kΩ under light load. With
  10 kΩ, light presses stay below the ESP32's ~142 mV ADC floor and read as nothing. 2.2 MΩ
  responds but picks up heavy mains noise. With 200 kΩ, a firm finger press reaches ~2000 mV
  and resting noise is about ±1 mV.
- **Why 0.1 µF:** it filters out mains pickup and steadies the ADC sampling. With 200 kΩ it
  cuts off at ~8 Hz, which is fine for bench tests. Use 47 nF (~17 Hz) before riding tests so
  landing peaks aren't blunted.
- Unloaded reads 142 mV, which is the ESP32 ADC floor, not 0. Sensor resistance ≈
  200 kΩ × (3300 − mV) / mV.
- Status (2026-11-27): sensor 1 is verified on GPIO34. Sensor 2 on GPIO35 still needs wiring
  and a check. The scale sweep to confirm 15 kg (~150 N) stays under ~3000 mV is still to do.

## FSR402 pressure sensor wiring (original setup, both sketches)

```
3V3 ──── FSR leg A
         FSR leg B ──┬──── GPIO34   (second sensor: GPIO35)
                     └── 10kΩ ──── GND
```

More force means lower FSR resistance and a higher reading: about 0 mV unloaded, about
2000–3000 mV pressed firmly. Set `FSR_PINS` at the top of the sketch to the pins in use
(`{34}` for one sensor, `{34, 35}` for two). Use ADC1 pins (32–39) only, because ADC2
pins stop working once Bluetooth or Wi-Fi is on. Don't solder to the FSR tabs; use a
breadboard or female jumpers. FSR resistance ≈ 10 kΩ × (3300 − mV) / mV.

## GY-521 wiring (ESP32 DevKit)

| GY-521 | ESP32 |
|---|---|
| VCC | 3V3 |
| GND | GND |
| SDA | GPIO21 |
| SCL | GPIO22 |

Keep the sensor still for ~2 s after boot while it calibrates the gyro.

## BNO085 SPI wiring (classic ESP32 DevKit)

Disconnect USB and any other power before rewiring. Replace the old I2C connections
with the following connections; the STEMMA QT cable alone cannot carry SPI.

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

P0 and P1 must both be high when the sensor resets to select SPI mode. Connect both
INT and RST; the sketch uses GPIO25 to reset the sensor during initialization.
Leave other breakout pins disconnected. These GPIOs match the constants at the top
of `firmware/imu_handtest_bno085/imu_handtest_bno085.ino`.

SPI avoids the BNO085/ESP32 I2C compatibility issue documented in
[Adafruit's wiring guide](https://learn.adafruit.com/adafruit-9-dof-orientation-imu-fusion-breakout-bno085/arduino#spi-wiring).
Install "Adafruit BNO08x" and its dependencies before compiling. Open the serial
monitor at 115200 baud; successful initialization prints `# BNO085 found over SPI`.

Current test status: compiled with ESP32 core 3.3.12 and Adafruit BNO08x 1.2.7.
SPI works on hardware: `# BNO085 found over SPI` appears and orientation readings stream.
The FSR pressure readings have not been tested on hardware yet.

Troubleshooting: if the serial output stops at `# SPI bus started; initializing BNO085...`,
the sensor isn't answering over SPI. The Adafruit library waits indefinitely for the
sensor's product ID instead of returning false, so the retry message never prints. The
original failure was a disconnected DI wire (GPIO23): the sensor could send data but never
received the ESP32's requests. Check DI first, then SCL, SDA and CS, and P0/P1 = 3V3.

## Output modes

At the top of each sketch:

- `READABLE = true`, `PRINT_EVERY = 50` (default): 2 lines/s of `roll:..,pitch:..,ax:..` for eyeballing in
  Serial Monitor at 115200, or as live graphs in Tools > Serial Plotter.
- `READABLE = false`, `PRINT_EVERY = 1`: full 100 Hz CSV for `tools/live_imu.py`.

The filter always runs at 100 Hz; `PRINT_EVERY` only thins what gets printed.

## Live plot

Flash with `READABLE = false` and `PRINT_EVERY = 1` first.

```
python3 -m venv .venv
.venv/bin/pip install -r imu-handtest/requirements.txt
.venv/bin/python imu-handtest/tools/live_imu.py --log handtest.csv
```

Close the Arduino Serial Monitor first, since only one program can hold the port.

Keys in the plot window: `0`-`9` tag samples in the CSV `label` column, space clears the tag,
`z` recalibrates (GY-521, hold it still) or zeroes yaw (BNO085).
