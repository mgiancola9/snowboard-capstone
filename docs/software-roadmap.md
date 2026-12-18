# Software roadmap

As of 2026-12-17. The aim: a turn-based feedback pipeline, tested on real and simulated data,
ready before the first snow sessions in early January, with the open questions in front of
the coach early enough to get answers.

**Principle: feedback is per turn, not per run.** Raw data → turns → per-turn metrics → run
summary → at most 3 takeaways (FR-APP-7). Everything below builds toward that.

**Principle: the pipeline doesn't care which board made the data.** The first stage converts
each source to sensor conductance (1/R): the breadboard measures mV through a pull-down, the
PCB measures ADC counts through an op-amp, but both measure the sensor's resistance. Force in
newtons is one more step, once a weight test gives a sensor curve.

```
breadboard CSV (mV + pull-down per channel) ─┐
PCB / BLE packets (counts + Rf per channel) ─┼─> conductance + IMU + time ─> clean ─> turns ─> metrics ─> takeaways
simulator (either profile)                   ─┘
```

## Now: next two weeks, with the data we have

| # | Task | Done when | Requirements |
|---|---|---|---|
| 1 | **Feedback specification** to the coach ([feedback-spec.md](feedback-spec.md)) | Coach has answered the open questions and marked up the takeaway list | FR-PRC-6/7, FR-APP-7, K_*_FLAG |
| 2 | **Pipeline foundation** in Python: adapters for breadboard CSV, simulator and PCB packets → conductance; time from `t_ms` (never sample count); gaps and resets; trim carried or flipped stretches; a setting for which IMU axis is the edge axis | Runs on t1–t6 and sim logs; unit tests | FR-PRC-2, FR-SEN-7 |
| 3 | **Turns and per-turn metrics**: direction, start and end; toe/heel distribution; peak edge angle and time on edge; toeside vs heelside symmetry; consistency. Run summary and first takeaway rules | Pressure-based edges agree with IMU tilt on t4/t6; sim runs score against known turns | FR-PRC-6/8, FR-APP-7 |
| 4 | **Simulator:** two-unit mode (front and rear binding angles, separate clocks with offset and drift); a longboard scenario shaped like t4; R3/R4 = 470 kΩ once the schematic changes | Two-unit sim logs with a known clock offset | — |
| 5 | **Sync stage** ([two-unit-sync.md](two-unit-sync.md)): rough alignment from phone receive time, fine alignment by matching the two units' gyro/accelerometer, drift tracking, sync-quality flag | Recovers a known offset and drift on sim data to under 10 ms | FR-SEN-4, FR-PRC-1, K_SYNC_TOL |

Already done on `sim-board` (2026-12-17): unit ID in the provisional packet format (v2),
pcb load share fitted to t3–t6, `examples/longboard_boot.toml`, a carried/flipped check in
the dashboard's log viewer.

## Before snow (early January)

| # | Task | Notes |
|---|---|---|
| 6 | **Choose the phone app platform and who builds it.** BLE decoder with acknowledge-and-resume (FR-TRF-2 to 5), storage by run, feedback screens | The biggest piece not yet started. The simulator's TCP stand-in (`fake_board.py --ble`) lets it start without hardware |
| 7 | **Run record format and export**: what one stored run contains (samples, quality flags, calibration ID, turns, metrics) | The contract between firmware, pipeline and app (c_runData, FR-APP-12). Write it down before three people invent it |
| 8 | **Speed** from phone GPS plus IMU (FR-PRC-4; IMU may only bridge GPS gaps up to K_DR_MAX = 1.5 s). **Session → runs**, ignoring lifts and stops (FR-PRC-5) | Can be built on simulated GPS and lift rides first |
| 9 | **One more longboard session, done properly** ([data-collection-protocol.md](data-collection-protocol.md)): IMU fixed in a known orientation, video, sync stomps, start/stop marks, some harder turns | First labelled turns, so turn detection gets a real accuracy number. Confirms the 470 kΩ headroom |
| 10 | **Agree the packet format with the PCB firmware author**: unit ID, per-sample `t_ms` and `seq`, session counter | Today it's provisional and lives only in `imu-handtest/sim/ble_packets.py` |

## On snow (January onward)

| # | Task | Notes |
|---|---|---|
| 11 | **Validate against video with the coach**: turn boundaries, thresholds, takeaway wording | Collingwood sessions with his athletes |
| 12 | **Snow-only parts**: edge angle relative to the slope (FR-PRC-3 says "relative to the snow surface", the IMU measures against gravity), vibration and chatter (skid vs carve), the deceleration flag | Needs snow data |
| 13 | **Improvement demo design**: the 2–3 metrics that show change between two runs, and how repeatable they are run to run | Demo contract item 5 |

## Process

Per *Project Goals & Development Plan*: one GitHub issue per task above, feature branches,
pull requests into `main` with one reviewer, CI running the tests. The work so far is on
`sim-board` and should move to `main` by pull request.

## What needs a person, not code

- The coach's answers on the feedback spec (task 1).
- A decision on the app platform and owner (task 6).
- Updating R3/R4 in the schematic if the team accepts 470 kΩ
  ([bench-findings-2026-12-17.md](bench-findings-2026-12-17.md)).
- Recording which resistor and IMU orientation each log used, every time.
