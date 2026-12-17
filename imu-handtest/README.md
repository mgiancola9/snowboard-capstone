# IMU hand test

Proof of concept: ESP32 + IMU streaming orientation over USB, plotted live on a laptop.

| Sketch | IMU | Notes |
|---|---|---|
| `firmware/imu_handtest_gy521` | GY-521 (MPU-6050) | No libraries. Complementary filter on the ESP32. Yaw drifts (no magnetometer). |
| `firmware/imu_handtest_bno085` | Adafruit BNO085 over SPI | Needs the "Adafruit BNO08x" library. Orientation fused on the chip. |

Both print the same CSV columns at 100 Hz:
`t_ms,roll,pitch,yaw,roll_acc,pitch_acc,ax,ay,az,gx,gy,gz` (degrees, m/s², deg/s),
followed by one `pN_mv` column per FSR pressure sensor.

## FSR402 pressure sensor wiring (both sketches)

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

- `READABLE = true`, `PRINT_EVERY = 50` (GY-521 default): 2 lines/s of `roll:..,pitch:..,ax:..` for eyeballing in
  Serial Monitor at 115200, or as live graphs in Tools > Serial Plotter.
- `READABLE = false`, `PRINT_EVERY = 1` (BNO085 default, with two sensors on GPIO34/35): full
  100 Hz CSV for `tools/live_imu.py`, over USB or Bluetooth.

The filter always runs at 100 Hz; `PRINT_EVERY` only thins what gets printed.

## Live plot

The BNO085 sketch is already set for this. For the GY-521, flash with `READABLE = false` and
`PRINT_EVERY = 1` first.

```
python3 -m venv .venv
.venv/bin/pip install -r imu-handtest/requirements.txt
.venv/bin/python imu-handtest/tools/live_imu.py --log handtest.csv
```

Close the Arduino Serial Monitor first, since only one program can hold the port.

Keys in the plot window: `0`-`9` tag samples in the CSV `label` column, space clears the tag,
`z` recalibrates (GY-521, hold it still) or zeroes yaw (BNO085).

## Bluetooth (BNO085 sketch)

The BNO085 sketch also sends its output over Bluetooth Low Energy, so the board can run from a
power bank with no cable. USB keeps working at the same time.

1. Flash with `READABLE = false` and `PRINT_EVERY = 1`, as for the live plot. `USE_BLE = true`
   is the default. The board advertises as `SnowboardIMU` (`BLE_NAME`).
2. Unplug USB and power the board from the power bank.
3. On the laptop:
   ```
   .venv/bin/python imu-handtest/tools/live_imu.py --ble --log data/<test-name>.csv
   ```
   The first time, macOS asks to let the terminal use Bluetooth: allow it (System Settings →
   Privacy & Security → Bluetooth). Don't pair the board in System Settings; the script
   connects by itself. `--ble OtherName` connects to a board with a different `BLE_NAME`.

The plot, labels and `z` work as over USB. If the link drops, the script reconnects on its
own; samples sent while it was down are lost, which shows as a jump in `t_ms`.

- **Check the rate.** The plot's readout shows the rate received. If it stays well under
  100 Hz, set `BLE_EVERY = 2` (50 Hz over Bluetooth; USB still gets every sample).
- **Range.** Expect roughly 10–30 m, less with a body between the board and the laptop.
- **Power bank.** Some banks switch off when the current draw is small (the ESP32 draws about
  100 mA). Leave it running a few minutes before relying on it.
