# Two binding units on one time base

Status: proposal, 2026-12-17.

Testing uses one boot because both units will be identical. The second unit adds front/rear
balance and the loading sequence (front toe → back toe), and those only mean something if the
two units' samples line up in time. The requirements set the limit: **within 10 ms**
(K_SYNC_TOL, one sample at 100 Hz; FR-SEN-4, FR-PRC-1), with a quality flag on any sample
outside it (FR-SEN-7).

## The problem

- Each unit has its own clock, started at its own power-on.
- Crystals drift: 20–50 ppm is typical, i.e. up to about 180 ms per hour between two units.
- So the offset has to be estimated and corrected continuously, not once.
- The phone's receive time isn't precise enough by itself: Bluetooth delivers in batches at
  each connection event, so arrival times jitter by tens of milliseconds.

## Proposed approach

1. **Each unit timestamps every sample with its own clock** and keeps a sequence number and
   a session counter. The provisional packet format already has these (`t_ms`, `seq`,
   `session`) and, since version 2, a **unit ID** (0 front, 1 rear) so the phone can tell
   the streams apart (`imu-handtest/sim/ble_packets.py`).
2. **Rough alignment from the phone:** relate each unit's clock to the phone's using receive
   times. Take the earliest arrivals in each window (the least delayed), not the average.
   Good to tens of milliseconds.
3. **Fine alignment from the board itself.** Both units are bolted to the same rigid board:
   - a rigid body has the same angular velocity everywhere, so both gyros see the same
     rotation (after removing each unit's binding angle);
   - bumps, chatter and landings hit both accelerometers at the same instant.
   Cross-correlate gyro (and accelerometer magnitude) between the units in windows of a few
   seconds. That gives the offset to well under one sample.
4. **Track drift:** fit offset against time across the run (a straight line is enough at
   these drift rates) and resample both units onto one time base.
5. **Report sync quality per run:** windows with too little motion to correlate (standing
   still) get a flag instead of a guessed offset (FR-SEN-7).
6. **Fallback:** a hop or stomp at the start of a run gives a clean sync event if
   correlation struggles.

Optional later: one unit broadcasts a time beacon and the other disciplines its clock to it.
More firmware work; the pipeline method above probably makes it unnecessary.

## Settings each unit needs

- Its own binding angle (front and rear usually point different ways, e.g. +15° and −15°),
  so each IMU's readings can be rotated into the board frame before comparing.
- Its own sensor calibration.

## Testing it before the second unit exists

The simulator will get a two-unit mode: the same ride, two binding angles, separate clocks
with a chosen offset and drift, separate Bluetooth links with their own losses. The sync
stage passes when it recovers the chosen offset and drift to within 10 ms across a run,
and flags the stretches where it can't.
