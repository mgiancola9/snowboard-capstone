"""Checks the fake board against the real rig's format, the README's numbers and rig.toml.

    .venv/bin/python -m unittest discover -s imu-handtest/sim -v
"""

import csv
import io
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import fake_board as fb  # noqa: E402


def cfg(*sets, fsr=None, files=()):
    return fb.load_config(files, sets, fsr)


def stream(scenario, seconds, *sets, fsr=None, seed=None):
    board = fb.FakeBoard(scenario, cfg(*sets, fsr=fsr), seed=seed)
    out = io.StringIO()
    fb.run_stream(board, seconds, out)
    lines = out.getvalue().splitlines()
    i = next(i for i, l in enumerate(lines) if l.startswith("t_ms"))
    return lines[:i], lines[i].split(","), [l.split(",") for l in lines[i + 1:]]


class Format(unittest.TestCase):
    def test_header_and_startup_match_firmware(self):
        startup, header, rows = stream("still", 1)
        self.assertTrue(all(l.startswith("#") for l in startup))
        self.assertEqual(header, fb.COLUMNS + ["p0_mv", "p1_mv"])
        self.assertEqual(len(rows), 100)
        self.assertTrue(all(len(r) == 14 for r in rows))

    def test_number_formats_match_firmware_printf(self):
        r = stream("tilt", 1)[2][50]
        self.assertTrue(r[0].isdigit())                          # %lu millis
        for v in r[1:6] + r[9:12]:
            self.assertEqual(len(v.split(".")[1]), 2)            # %.2f
        for v in r[6:9]:
            self.assertEqual(len(v.split(".")[1]), 3)            # %.3f
        self.assertTrue(r[12].isdigit())                         # %d mV

    def test_example_configs_load_and_run(self):
        here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples")
        for name in sorted(os.listdir(here)):
            c = fb.load_config([os.path.join(here, name)])
            b = fb.make_board("carve", c)
            for _ in range(10):
                b.next_sample()

    def test_longboard_example_matches_t5_peaks(self):
        c = fb.load_config([os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "longboard_boot.toml")])
        b = fb.FakeBoard("carve", c)
        peaks = [0, 0]
        for _ in range(6000):
            parts = b.next_sample()[0].split(",")
            peaks = [max(peaks[0], int(parts[12])), max(peaks[1], int(parts[13]))]
        self.assertAlmostEqual(peaks[0], 1026, delta=200)   # t5: front 1026 mV, back 499 mV
        self.assertAlmostEqual(peaks[1], 499, delta=150)

    def test_rate_follows_setting(self):
        t = [int(r[0]) for r in stream("still", 2, "board.timestamp_jitter_ms=0")[2]]
        self.assertTrue(all(b - a == 10 for a, b in zip(t, t[1:])))
        rows = stream("still", 1, "board.rate_hz=50")[2]
        self.assertEqual(len(rows), 50)

    def test_fsr_count(self):
        for n in (0, 1, 2):
            _, header, rows = stream("still", 0.1, fsr=n)
            self.assertEqual(len(header), 12 + n)
            self.assertEqual(len(rows[0]), 12 + n)

    def test_log_matches_live_imu_log_layout(self):
        board = fb.FakeBoard("scale-sweep", cfg())
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.csv")
            fb.run_log(board, 10, path)
            with open(path, newline="") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0])[0], "host_time")
        self.assertEqual(list(rows[0])[-1], "label")
        self.assertEqual({r["label"] for r in rows}, {"", "1"})

    def test_same_seed_same_data(self):
        a, b = stream("ride", 5, seed=3)[2], stream("ride", 5, seed=3)[2]
        self.assertEqual(a, b)
        self.assertNotEqual(a, stream("ride", 5, seed=4)[2])


class Settings(unittest.TestCase):
    def test_rig_toml_loads_and_round_trips(self):
        c = cfg()
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write(fb.dump_config(c))
        try:
            self.assertEqual(cfg(files=[f.name]), c)
        finally:
            os.unlink(f.name)

    def test_override_file_changes_only_what_it_names(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write("[pcb]\npulldown_ohm = 10e3\n")
        try:
            c = cfg(files=[f.name])
        finally:
            os.unlink(f.name)
        self.assertEqual(c["pcb"]["pulldown_ohm"], 10e3)
        self.assertEqual(c["pcb"]["filter_cap_f"], cfg()["pcb"]["filter_cap_f"])

    def test_typo_is_an_error(self):
        with self.assertRaises(SystemExit):
            cfg("pcb.pulldwn_ohm=1")
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write("[pcb]\npulldown = 10e3\n")
        try:
            with self.assertRaises(SystemExit):
                cfg(files=[f.name])
        finally:
            os.unlink(f.name)

    def test_bad_values_are_errors(self):
        for bad in ("pcb.pulldown_ohm=abc", "channel.0.placement=nose", "channel.1.fault=smoke",
                    "channel.5.fault=floating", "pcb.vcc_v=0"):
            with self.assertRaises(SystemExit, msg=bad):
                cfg(bad)

    def test_per_channel_component_override(self):
        rows = stream("tilt", 40, "channel.1.pulldown_ohm=10e3")[2]
        p0 = max(int(r[12]) for r in rows)
        p1 = max(int(r[13]) for r in rows)
        self.assertGreater(p0, 1900)   # 200 kΩ: a 20 N press reads ~2000 mV
        self.assertLess(p1, 400)       # 10 kΩ: the same press barely clears the floor

    def test_vcc_scales_reading(self):
        hi = max(int(r[12]) for r in stream("tilt", 40)[2])
        lo = max(int(r[12]) for r in stream("tilt", 40, "pcb.vcc_v=1.65")[2])
        self.assertAlmostEqual(lo / hi, 0.5, delta=0.03)

    def test_placement_moves_load(self):
        toe = stream("carve", 60)[2]
        swapped = stream("carve", 60, 'channel.0.placement="front-heel"',
                         'channel.1.placement="front-toe"')[2]
        corr_toe = sum(float(r[1]) * int(r[12]) for r in toe)
        corr_swap = sum(float(r[1]) * int(r[12]) for r in swapped)
        self.assertGreater(corr_toe, 0)    # toe sensor loads up on toeside (+roll)
        self.assertLess(corr_swap, corr_toe)


class Physics(unittest.TestCase):
    def test_rest_reads_adc_floor(self):
        self.assertTrue(all(int(r[12]) == 142 for r in stream("still", 5)[2]))

    def test_firm_press_near_2000_mv(self):
        c = cfg()
        ch = fb.A301Channel(c, c["channel"][0], fb.np.random.default_rng(0), 0.01)
        for _ in range(100):
            mv = ch.step(20.0)
        self.assertAlmostEqual(mv, 2000, delta=40)

    def test_readings_stay_inside_adc_range(self):
        mv = [int(r[12]) for r in stream("jump", 16, "pcb.filter_cap_f=0", "channel.0.load_share=1.0")[2]]
        self.assertEqual(min(mv), 142)
        self.assertEqual(max(mv), 3155)

    def test_scale_sweep_rises_with_load(self):
        board = fb.FakeBoard("scale-sweep", cfg())
        plateaus = {}
        for _ in range(4400):
            line, label = board.next_sample()
            if label:
                plateaus.setdefault(label, []).append(int(line.split(",")[12]))
        med = [sorted(plateaus[k])[len(plateaus[k]) // 2] for k in "1234"]
        self.assertEqual(med, sorted(med))

    def test_creep_raises_a_held_reading(self):
        def held(creep):
            c = cfg(f"sensor.creep_per_decade={creep}")
            ch = fb.A301Channel(c, c["channel"][0], fb.np.random.default_rng(0), 0.01)
            first = [ch.step(20.0) for _ in range(100)][-1]
            last = [ch.step(20.0) for _ in range(6000)][-1]
            return last - first
        self.assertLess(abs(held(0.0)), 5)
        self.assertGreater(held(0.05), 30)

    def test_gravity_magnitude_at_rest(self):
        for r in stream("still", 2)[2]:
            ax, ay, az = map(float, r[6:9])
            self.assertAlmostEqual(math.sqrt(ax * ax + ay * ay + az * az), 9.61, delta=0.25)   # accel_scale 0.98

    def test_timestamps_jitter_like_the_bench_logs(self):
        t = [int(r[0]) for r in stream("still", 60)[2]]
        d = [b - a for a, b in zip(t, t[1:])]
        mean = sum(d) / len(d)
        sd = math.sqrt(sum((x - mean) ** 2 for x in d) / len(d))
        self.assertAlmostEqual(mean, 10.0, delta=0.05)
        self.assertAlmostEqual(sd, 1.33, delta=0.25)           # t1/t2: 1.33 ms
        self.assertTrue(all(x > 0 for x in d))

    def test_imu_steps_are_the_bno085_resolution(self):
        for r in stream("still", 2)[2]:
            for v in r[9:12]:
                self.assertAlmostEqual(float(v) / 0.1119, round(float(v) / 0.1119), delta=0.06)

    def test_airborne_is_near_free_fall(self):
        rows = stream("jump", 8)[2]
        lows = [math.sqrt(sum(float(v) ** 2 for v in r[6:9])) for r in rows[350:390]]
        self.assertLess(max(lows), 0.5)

    def test_gyro_integrates_to_roll(self):
        rows = stream("tilt", 10)[2]
        acc = sum(float(r[9]) for r in rows) * 0.01
        self.assertAlmostEqual(acc, float(rows[-1][1]) - float(rows[0][1]), delta=1.0)

    def test_accel_only_angles_agree_when_not_accelerating(self):
        for r in stream("tilt", 10)[2]:
            self.assertAlmostEqual(float(r[1]), float(r[4]), delta=1.5)

    def test_floating_fault_swings_full_scale(self):
        rows = stream("still", 2, 'channel.1.fault="floating"')[2]
        p1 = [int(r[13]) for r in rows]
        self.assertGreater(max(p1) - min(p1), 2500)
        self.assertTrue(all(int(r[12]) == 142 for r in rows))

    def test_yaw_zero(self):
        board = fb.FakeBoard("tilt", cfg())
        for _ in range(2500):
            board.next_sample()
        self.assertEqual(board.zero_yaw(), "# yaw zeroed")
        self.assertLess(abs(float(board.next_sample()[0].split(",")[3])), 2.0)


if __name__ == "__main__":
    unittest.main()
