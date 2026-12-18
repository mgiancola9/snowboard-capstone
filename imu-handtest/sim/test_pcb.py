"""Checks the pcb profile: front-end formulas, ADC, IMU clipping, faults, resets, the
Bluetooth link model and stand-in, the packet schema, sensor fitting, outputs. Also pins the
esp32 profile's output so adding the pcb profile can't change it.

    .venv/bin/python -m unittest discover -s imu-handtest/sim -v
"""

import hashlib
import io
import math
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import ble_link  # noqa: E402
import ble_packets as bp  # noqa: E402
import fake_board as fb  # noqa: E402
import pcb  # noqa: E402

G = fb.G


def cfg(*sets):
    return fb.load_config((), sets, None, "pcb")


def board(scenario="still", *sets, seed=None):
    return pcb.PcbBoard(scenario, cfg(*sets), seed=seed)


def rows(scenario, seconds, *sets):
    out, _ = pcb.run_offline(board(scenario, *sets), seconds)
    return [r for _, r, _ in out]


def front_end(*sets, ch=0):
    c = fb.effective_config(cfg(*sets))
    return pcb.FrontEnd(c, c["profile_pcb"]["channel"][ch], fb.np.random.default_rng(0), 0.01)


class Esp32Unchanged(unittest.TestCase):
    """Pins the esp32 output. Changed on purpose once: IMU noise, steps and timing fitted to
    bench logs t1/t2. If this fails, the bench-rig data changed: update only on purpose."""
    EXPECTED = {
        "still": "dfb980f0af6cb3b8ea3a7a5488e5a80e7364f1824c78e552e89cf364bed8a19a",
        "jump": "8efd6db93784f032422a49c748b42590c6a1b162bbba918d38124b48094fdef3",
        "ride": "836e91f5e47525da9a7fcfe56fe76125665eccfd8fd94064469d5ebe610d7bbf",
    }

    def test_esp32_output_is_byte_identical(self):
        c = fb.load_config()
        self.assertEqual(c["profile"], "esp32")
        for sc, digest in self.EXPECTED.items():
            o = io.StringIO()
            fb.run_stream(fb.FakeBoard(sc, c), 10, o)
            self.assertEqual(hashlib.sha256(o.getvalue().encode()).hexdigest(), digest, sc)


class FrontEndFormulas(unittest.TestCase):
    def test_vbias_from_divider(self):
        self.assertAlmostEqual(front_end().vbias, 3.3 * 10 / 66, places=9)   # 0.5 V

    def test_opamp_formula(self):
        fe = front_end()
        for r, expected in ((100e3, 1.0), (50e3, 1.5), (25e3, 2.5), (1e6, 0.55)):
            self.assertAlmostEqual(fe.vout_ideal(1 / r), 0.5 * (1 + 100e3 / r), places=9)
            self.assertAlmostEqual(fe.vout_ideal(1 / r), expected, places=9)

    def test_unplugged_gives_vbias(self):
        fe = front_end("profile_pcb.channel.0.fault=unplugged")
        self.assertEqual(fe.conductance(100.0), 0.0)
        self.assertAlmostEqual(fe.vout_ideal(fe.conductance(100.0)), fe.vbias)

    def test_rf_is_per_channel(self):
        fe = front_end("profile_pcb.channel.1.rf_ohm=47e3", ch=1)
        self.assertAlmostEqual(fe.vout_ideal(1 / 47e3), 1.0)
        self.assertEqual(front_end(ch=0).rf, 100e3)

    def test_rail_clamp(self):
        fe = front_end()
        self.assertAlmostEqual(fe.clamp(10.0), 3.3 - 0.02)
        self.assertAlmostEqual(fe.clamp(-1.0), 0.0 + 0.02)
        self.assertAlmostEqual(fe.clamp(1.234), 1.234)
        short = front_end("profile_pcb.channel.0.fault=short")
        self.assertAlmostEqual(short.clamp(short.vout_ideal(short.conductance(0))), 3.28)
        wide = front_end("profile_pcb.opamp.headroom_high_v=0.2")
        self.assertAlmostEqual(wide.clamp(10.0), 3.1)

    def test_adc_conversion(self):
        fe = front_end()
        self.assertEqual(fe.to_counts(0.0), 0)
        self.assertEqual(fe.to_counts(3.3), 4095)
        self.assertEqual(fe.to_counts(5.0), 4095)
        self.assertEqual(fe.to_counts(0.5), round(0.5 / 3.3 * 4095))   # 620
        self.assertAlmostEqual(fe.counts_to_volts(4095), 3.3)
        ten = front_end("profile_pcb.adc.bits=10")
        self.assertEqual(ten.to_counts(3.3), 1023)

    def test_filter_settles_within_a_sample(self):
        fe = front_end("profile_pcb.adc.noise_counts=0")
        counts, volts = fe.step(445.0)
        expected = fe.clamp(fe.vout_ideal(fe.k * 445.0))
        self.assertAlmostEqual(volts, expected, delta=0.002)   # 1.6 kHz corner vs 100 Hz (creep adds a little)
        self.assertAlmostEqual(counts, fe.to_counts(expected), delta=3)

    def test_esp32_floor_and_ceiling_dont_apply(self):
        short = [x["p0"] for x in rows("still", 2, "profile_pcb.channel.0.fault=short")]
        self.assertGreater(min(short), 3155 / 3300 * 4095)     # above the ESP32's 3155 mV ceiling
        fe = front_end()
        self.assertLess(fe.to_counts(0.1), 142 / 3300 * 4095)  # below its 142 mV floor

    def test_cold_changes_sensitivity_and_offset(self):
        warm = front_end()
        cold = front_end("profile_pcb.temperature.temp_c=-20")
        self.assertLess(cold.conductance(100), warm.conductance(100))
        self.assertNotAlmostEqual(cold.conductance(0), warm.conductance(0))


class Faults(unittest.TestCase):
    def test_unplugged_reads_vbias(self):
        p0 = [x["p0"] for x in rows("carve", 5, "profile_pcb.channel.0.fault=unplugged")]
        self.assertTrue(all(abs(c - 620) <= 6 for c in p0))

    def test_short_reads_top_rail_and_lights_red(self):
        r = rows("carve", 5, "profile_pcb.channel.1.fault=short")
        top = round(3.28 / 3.3 * 4095)
        self.assertTrue(all(abs(x["p1"] - top) <= 6 for x in r))
        self.assertTrue(all(x["flags"] & bp.FLAG_LED_RED for x in r[100:]))

    def test_module_reset_restarts_with_new_session(self):
        r = rows("carve", 8, "profile_pcb.reset.module_resets_at_s=[3.0]", "profile_pcb.reset.outage_s=1.5")
        sessions = sorted({x["session"] for x in r})
        self.assertEqual(sessions, [0, 1])
        first = next(x for x in r if x["session"] == 1)
        self.assertEqual(first["seq"], 0)
        self.assertIn("boot", first["event"])
        self.assertTrue(first["flags"] & bp.FLAG_BOOT)
        last0 = [x for x in r if x["session"] == 0][-1]
        self.assertAlmostEqual(first["arrival"] - last0["arrival"], 1.5, delta=0.1)
        self.assertEqual(first["t_ms"], 0)                        # tick restarts at boot

    def test_reset_button_is_marked(self):
        r = rows("still", 6, "profile_pcb.reset.button_presses_at_s=[2.0]")
        boot = next(x for x in r if x["session"] == 1)
        self.assertTrue(boot["flags"] & bp.FLAG_BUTTON_BOOT)
        self.assertIn("reset button", boot["event"])

    def test_esp32_faults_rejected_on_pcb(self):
        for f in ("floating", "no-3v3"):
            with self.assertRaises(SystemExit):
                cfg(f"profile_pcb.channel.0.fault={f}")


class Imu(unittest.TestCase):
    def test_landing_clips_at_8g(self):
        r = rows("jump", 8)
        peak = max(max(abs(x["ax"]), abs(x["ay"]), abs(x["az"])) for x in r)
        self.assertAlmostEqual(peak, 8 * G, delta=0.01)

    def test_gyro_clips_at_2000_dps(self):
        r = rows("tilt", 30, "scenario.tilt.yaw_deg=5000")
        peak = max(abs(x["gz"]) for x in r)
        self.assertAlmostEqual(peak, 2000, delta=0.1)

    def test_ranges_are_settings(self):
        r = rows("jump", 8, "profile_pcb.imu.accel_range_g=16")
        peak = max(abs(x["az"]) for x in r)
        self.assertGreater(peak, 8 * G + 1)

    def test_report_rate(self):
        r = rows("still", 2, "profile_pcb.imu.report_rate_hz=50")
        self.assertEqual(len(r), 100)
        self.assertEqual(r[1]["t_ms"] - r[0]["t_ms"], 20)

    def test_binding_frame(self):
        flat = rows("still", 1, "profile_pcb.imu.binding_angle_deg=0")
        turned = rows("still", 1, "profile_pcb.imu.binding_angle_deg=30")
        self.assertAlmostEqual(sum(x["yaw"] for x in flat) / len(flat), 0, delta=0.5)
        self.assertAlmostEqual(sum(x["yaw"] for x in turned) / len(turned), 30, delta=0.5)

    def test_quaternion_is_unit_and_optional_columns(self):
        for x in rows("tilt", 5):
            self.assertAlmostEqual(math.sqrt(x["qw"] ** 2 + x["qx"] ** 2 + x["qy"] ** 2 + x["qz"] ** 2), 1, delta=1e-3)
        self.assertNotIn("qw", pcb.pcb_columns(2, False))
        self.assertIn("qw", pcb.pcb_columns(2, True))

    def test_chatter_adds_high_frequency_energy(self):
        def hf(scn):
            az = [x["az"] for x in rows(scn, 20)]
            return sum((b - a) ** 2 for a, b in zip(az, az[1:])) / len(az)
        self.assertGreater(hf("hard-snow-chatter"), 20 * hf("carve"))


class Packets(unittest.TestCase):
    SAMPLE = {"seq": 65535, "t_ms": 123456789, "p0": 620, "p1": 4095, "qw": 0.7071, "qx": 0.0,
              "qy": -0.7071, "qz": 0.01, "ax": -78.4, "ay": 0.5, "az": 9.81, "gx": 1999.0,
              "gy": -5.5, "gz": 0.0, "flags": bp.FLAG_LED_GREEN | bp.FLAG_BOOT}

    def test_sample_round_trip(self):
        b = bp.pack_sample(self.SAMPLE)
        self.assertEqual(len(b), bp.SAMPLE_SIZE)
        back = bp.unpack_sample(b)
        for k in ("seq", "t_ms", "p0", "p1", "flags"):
            self.assertEqual(back[k], self.SAMPLE[k])
        for k in ("qw", "qx", "qy", "qz"):
            self.assertAlmostEqual(back[k], self.SAMPLE[k], delta=1 / bp.Q_QUAT)
        for k in ("ax", "ay", "az"):
            self.assertAlmostEqual(back[k], self.SAMPLE[k], delta=1 / bp.Q_ACCEL)
        for k in ("gx", "gy", "gz"):
            self.assertAlmostEqual(back[k], self.SAMPLE[k], delta=180 / math.pi / bp.Q_GYRO)

    def test_notification_round_trip(self):
        samples = [dict(self.SAMPLE, seq=i) for i in range(7)]
        payload = bp.pack_notification(300, samples, unit=1)       # session wraps to 44
        self.assertEqual(len(payload), bp.HEADER_SIZE + 7 * bp.SAMPLE_SIZE)
        session, back = bp.unpack_notification(payload)
        self.assertEqual(session, 300 & 0xFF)
        self.assertEqual([s["seq"] for s in back], list(range(7)))
        self.assertTrue(all(s["unit"] == 1 for s in back))
        self.assertEqual(bp.pack_notification(session, back, unit=1), payload)   # stable once quantized

    def test_payload_capacity(self):
        self.assertEqual(bp.samples_per_notification(244), 7)
        self.assertEqual(bp.samples_per_notification(35), 1)
        with self.assertRaises(ValueError):
            bp.samples_per_notification(20)

    def test_malformed_payloads_raise(self):
        good = bp.pack_notification(1, [self.SAMPLE])
        for bad in (good[:2], good[:-1], bytes([99]) + good[1:]):
            with self.assertRaises(ValueError):
                bp.unpack_notification(bad)


class Link(unittest.TestCase):
    def test_lossless_by_default(self):
        r = rows("carve", 10)
        self.assertEqual([x["seq"] for x in r], list(range(1000)))
        self.assertFalse(any("lost" in x["event"] for x in r))

    def test_loss_shows_as_sequence_gaps(self):
        out, pipe = pcb.run_offline(board("carve", "profile_pcb.ble.loss_rate=0.1"), 20)
        r = [x for _, x, _ in out]
        lost = pipe.link.stats["lost_samples"]
        self.assertGreater(lost, 50)
        self.assertEqual(len(r) + lost, 2000)
        gaps = sum(int(x["event"].split(" samples lost")[0].split()[-1]) for x in r if "samples lost" in x["event"])
        self.assertEqual(gaps, lost)

    def test_disconnect_and_reconnect(self):
        r = rows("carve", 10, "profile_pcb.ble.disconnects_at_s=[4.0]", "profile_pcb.ble.reconnect_s=2.0")
        back = next(x for x in r if "reconnected" in x["event"])
        self.assertIn("disconnected", back["event"])
        self.assertEqual(back["session"], 0)                     # same session: only the link dropped
        before = [x for x in r if x["arrival"] < back["arrival"]][-1]
        self.assertAlmostEqual(back["arrival"] - before["arrival"], 2.0, delta=0.1)
        self.assertIn("samples lost", back["event"])

    def test_batching_follows_payload_and_interval(self):
        b = board("still", "profile_pcb.ble.payload_bytes=65", "profile_pcb.ble.connection_interval_ms=50",
                  "profile_pcb.ble.notifications_per_interval=1")
        out, pipe = pcb.run_offline(b, 10)
        # 50 ms events, one notification of at most 2 samples: 40 samples/s get through, the
        # firmware buffer (256) overflows and the oldest are dropped
        self.assertLessEqual(len(out), 10 * 40 + 256 + 2)
        self.assertGreater(pipe.link.stats["tx_overflow"], 0)

    def test_latency(self):
        out, _ = pcb.run_offline(board("still", "profile_pcb.ble.latency_ms=80"), 2)
        first_arrival, row, _ = out[0]
        self.assertGreaterEqual(first_arrival, 0.08)

    def test_small_payload_rejected_with_reason(self):
        with self.assertRaises(SystemExit) as e:
            cfg("profile_pcb.ble.payload_bytes=20")
        self.assertIn("MTU", str(e.exception))

    def test_tcp_stand_in_with_reconnect(self):
        b = board("carve", "profile_pcb.ble.disconnects_at_s=[1.0]", "profile_pcb.ble.reconnect_s=0.5")
        port_holder, done = {}, threading.Event()

        def run():
            ble_link.serve(b, 3.0, port=0, log=lambda m: port_holder.setdefault("port", int(m.split(":")[1].split()[0]))
                           if "stand-in on" in m else None)
            done.set()
        threading.Thread(target=run, daemon=True).start()
        while "port" not in port_holder:
            pass
        rx, kinds, got = ble_link.Receiver(), [], []
        for kind, payload in ble_link.connect(port=port_holder["port"], retry_s=0.05, stop=done.is_set):
            kinds.append(kind)
            if kind == "notification":
                got.extend(rx.receive(payload))
        self.assertGreaterEqual(kinds.count("connected"), 2)       # reconnected after the drop
        self.assertIn("disconnected", kinds)
        self.assertTrue(any("samples lost" in x["event"] for x in got))


class SensorAndOutputs(unittest.TestCase):
    def test_a201_is_the_pcb_default(self):
        self.assertEqual(cfg()["profile_pcb"]["sensor_model"], "a201")
        self.assertNotEqual(front_end().k, front_end("profile_pcb.sensor_model=a301").k)

    def test_fit_sensor_from_csv(self):
        k = 9e-8
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            f.write("load_kg,resistance_ohm\n")
            for kg in (1, 2, 5, 10, 20, 40):
                f.write(f"{kg},{1 / (k * kg * G):.1f}\n")
        try:
            r = pcb.fit_sensor(f.name)
            self.assertAlmostEqual(r["k_siemens_per_n"] / k, 1, delta=1e-4)
            self.assertGreater(r["r2"], 0.999)
            fe = front_end(f'sensor_models.a201.points_csv="{f.name}"', "sensor_models.a201.k_siemens_per_n=1e-3")
            self.assertAlmostEqual(fe.k / k, 1, delta=1e-4)          # points_csv wins over k
        finally:
            os.unlink(f.name)

    def test_every_scenario_and_output(self):
        for sc in fb.SCENARIOS:
            b = board(sc)
            o = io.StringIO()
            pcb.run_stream(b, 2, o)
            lines = o.getvalue().splitlines()
            self.assertTrue(lines[0].startswith("# PCB profile"))
            self.assertEqual(lines[2].split(","), b.columns())
            self.assertEqual(len(lines), 3 + 200, sc)
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "x.csv")
                self.assertEqual(pcb.run_log(board(sc), 2, path), 200)
                with open(path) as f:
                    head = f.readline().strip()
                self.assertTrue(head.startswith("host_time,unit,session,seq,t_ms"))
                self.assertTrue(head.endswith("event,label"))

    def test_profile_selection(self):
        self.assertEqual(fb.load_config()["profile"], "esp32")
        self.assertIsInstance(fb.make_board("still", fb.load_config()), fb.FakeBoard)
        self.assertIsInstance(fb.make_board("still", cfg()), pcb.PcbBoard)
        self.assertEqual(fb.load_config((), ["profile=pcb"])["profile"], "pcb")
        with self.assertRaises(SystemExit):
            fb.load_config((), ["profile=arduino"])

    def test_unit_id_reaches_the_receiver(self):
        r = rows("still", 1, "profile_pcb.unit_id=1")
        self.assertTrue(all(x["unit"] == 1 for x in r))
        with self.assertRaises(SystemExit):
            cfg("profile_pcb.unit_id=2")

    def test_receiver_tracks_units_separately(self):
        rx = ble_link.Receiver()
        s = dict(Packets.SAMPLE, flags=0)
        rx.receive(bp.pack_notification(0, [dict(s, seq=10)], unit=0))
        rx.receive(bp.pack_notification(0, [dict(s, seq=500)], unit=1))
        out = rx.receive(bp.pack_notification(0, [dict(s, seq=11)], unit=0))
        self.assertEqual(out[0]["event"], "")          # no false gap from the other unit

    def test_override_typo_is_an_error(self):
        with self.assertRaises(SystemExit):
            cfg("profile_pcb.override.scenario.jump.landing_shok_g=3")


if __name__ == "__main__":
    unittest.main()
