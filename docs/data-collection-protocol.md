# Data collection protocol

How to run a test session so the logs can be used for calibration and for checking the
pipeline. Most of it is about recording what happened; t1–t6 can't be used for calibration
because nothing records what the loads were.

## Before the session

- **Wiring:** tape or glue the jumpers; clamp the sensor leads so a pull lands on the clamp,
  not the sensor's connector tab. Keep the tab out of the boot and unfolded.
- **IMU orientation:** fix the breadboard flat to the deck in one orientation and keep it
  there. Photograph it and write it down (e.g. "USB end toward the nose"). In t3 the edge
  showed up in roll, in t4/t6 in pitch, most likely because the breadboard was turned.
- **Rig checks** (from `imu-handtest/README.md`): quiet at 142 mV, each sensor rises only
  when pressed, IMU follows tilt.
- **Know which channel is which:** press only the toe, then only the heel; note p0/p1.
- **Resistors:** same value on both channels unless you're testing resistors. Write them
  down. For in-boot loads, 300 kΩ shows light loads best (100 kΩ hides anything under about
  1.2 N).

## Logging

```
python imu-handtest/tools/live_imu.py --log data/bench/t<N>_<test>_<resistors>.csv
python imu-handtest/tools/live_imu.py --ble --log data/bench/t<N>_<test>_<resistors>.csv   # over Bluetooth
```

(`--ble` and the Bluetooth sketch are on the `imu-handtest` branch as of 2026-12-17.)

- Start every run with **three sharp stomps** (they line the log up with video), and end
  with three if you can.
- **Film every run.** Turn timing from video is our ground truth for turn detection.
- Press **`1` when riding starts and space when it stops.** Optional: `2` at the start of each
  toeside turn, `3` at each heelside turn (or mark turns from the video afterwards).
- Stop the log before carrying or flipping the board, or note when you did.
- Stop the logger cleanly (close the plot window) rather than killing it, so the last rows
  are written.

## Calibration (once per session, 10 minutes)

1. **Bench:** each sensor with a puck and weighed objects (e.g. 1, 2, 5, 10 kg), 5 s each, a
   label per weight. Write the weights down.
2. **In the boot, sitting, laced, foot off the ground:** 10 s (lacing preload).
3. **On a bathroom scale, booted foot only, holding a wall:** flat, full toe, full heel, 5 s
   each, a label per position. Write down the scale reading each time.

## Riding

Gentle to harder: weight shifts, squats, walking, then rides. On the longboard, include some
harder turns than t3–t6 so we can check the PCB resistor headroom.

## Notes

Add a row per log to `data/bench/README.md`:

| File | Date | Link | Resistors (p0 / p1) | Channel → spot | IMU orientation | Rider, boot | What was done | Scale / weight readings |
|---|---|---|---|---|---|---|---|---|

Then open the log in the dashboard's Log viewer (`imu-handtest/sim/dashboard.py`, Log viewer
tab) the same day: it flags stuck channels, lost samples, resets and stretches where the
board was carried, so a bad run can be redone while you're still set up.
