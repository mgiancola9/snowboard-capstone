"""Checks the dashboard server's API (the page itself was checked in a browser).

    .venv/bin/python -m unittest discover -s imu-handtest/sim -v
"""

import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(__file__))
import dashboard  # noqa: E402
import fake_board as fb  # noqa: E402


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dashboard.Handler.base_cfg = fb.load_config()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        cls.server.daemon_threads = True
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.url + path) as r:
            return r.status, r.read()

    def post(self, path, body):
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(), method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_page_and_static_files(self):
        for path in ("/", "/static/app.js", "/static/app.css", "/static/uPlot.iife.min.js"):
            self.assertEqual(self.get(path)[0], 200, path)

    def test_no_files_outside_the_page(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/static/../../fake_board.py")

    def test_defaults_are_rig_toml(self):
        d = json.loads(self.get("/api/defaults")[1])
        self.assertEqual(d["settings"], fb.load_config())
        self.assertEqual(set(d["scenarios"]), set(fb.SCENARIOS))

    def test_generate_matches_fake_board(self):
        code, body = self.post("/api/generate", {"scenario": "tilt", "duration": 2})
        self.assertEqual(code, 200)
        d = json.loads(body)
        board = fb.FakeBoard("tilt", fb.load_config())
        self.assertEqual(d["lines"], [board.next_sample()[0] for _ in range(200)])

    def test_edited_settings_apply(self):
        s = fb.load_config()
        s["channel"] = s["channel"][:1]
        s["pcb"]["vcc_v"] = 1.65
        d = json.loads(self.post("/api/generate", {"scenario": "tilt", "settings": s})[1])
        self.assertEqual(d["header"][-1], "p0_mv")
        self.assertLess(max(int(l.split(",")[12]) for l in d["lines"]), 1100)

    def test_bad_settings_are_400_with_reason(self):
        for body in ({"scenario": "surf"},
                     {"scenario": "tilt", "settings": {"pcb": {"pulldwn": 1}}},
                     {"scenario": "tilt", "duration": 99999}):
            code, msg = self.post("/api/generate", body)
            self.assertEqual(code, 400)
            self.assertTrue(json.loads(msg)["error"])

    def test_csv_is_live_imu_layout(self):
        code, body = self.post("/api/csv", {"scenario": "scale-sweep", "duration": 5})
        lines = body.decode().splitlines()
        self.assertEqual(code, 200)
        self.assertTrue(lines[0].startswith("host_time,t_ms,"))
        self.assertTrue(lines[0].endswith(",label"))
        self.assertEqual(len(lines), 501)

    def test_live_stream_sends_header_then_batches(self):
        q = urllib.request.quote(json.dumps({"scenario": "carve"}))
        with urllib.request.urlopen(f"{self.url}/api/live?q={q}", timeout=5) as r:
            self.assertEqual(r.readline().strip(), b"event: header")
            self.assertIn(b"t_ms,roll", r.readline())
            r.readline()
            batch = json.loads(r.readline().decode()[len("data: "):])
            self.assertEqual(len(batch), 10)

    # -- pcb profile --------------------------------------------------------------------
    def pcb_settings(self):
        s = fb.load_config()
        s["profile"] = "pcb"
        return s

    def test_defaults_list_profiles_and_pcb_faults(self):
        d = json.loads(self.get("/api/defaults")[1])
        self.assertEqual(d["profiles"], ["esp32", "pcb"])
        self.assertNotIn("floating", d["pcb_faults"])

    def test_generate_pcb_matches_cli(self):
        import io
        import pcb
        code, body = self.post("/api/generate", {"scenario": "jump", "duration": 3, "settings": self.pcb_settings()})
        self.assertEqual(code, 200)
        d = json.loads(body)
        self.assertEqual(d["profile"], "pcb")
        self.assertEqual(d["header"][:4], ["rx_s", "unit", "session", "seq"])
        self.assertIn("p0_counts", d["header"])
        self.assertEqual(d["pcb"]["vbias_counts"], 620)
        self.assertAlmostEqual(d["pcb"]["accel_max"], 8 * fb.G)
        out = io.StringIO()
        pcb.run_stream(pcb.PcbBoard("jump", fb.load_config(profile="pcb")), 3, out)
        cli = out.getvalue().splitlines()[3:]
        self.assertEqual([l.split(",", 1)[1] for l in d["lines"]], cli)

    def test_pcb_faults_and_resets_reach_the_page(self):
        s = self.pcb_settings()
        s["profile_pcb"]["channel"][0]["fault"] = "unplugged"
        s["profile_pcb"]["reset"]["button_presses_at_s"] = [1.0]
        d = json.loads(self.post("/api/generate", {"scenario": "still", "duration": 4, "settings": s})[1])
        i = d["header"].index("p0_counts")
        self.assertTrue(all(abs(int(l.split(",")[i]) - 620) < 8 for l in d["lines"]))
        self.assertTrue(any("boot (reset button)" in l for l in d["lines"]))

    def test_pcb_rejects_esp32_faults(self):
        s = self.pcb_settings()
        s["profile_pcb"]["channel"][0]["fault"] = "floating"
        code, msg = self.post("/api/generate", {"scenario": "still", "settings": s})
        self.assertEqual(code, 400)
        self.assertIn("esp32", json.loads(msg)["error"])

    def test_pcb_csv_is_the_log_layout(self):
        code, body = self.post("/api/csv", {"scenario": "carve", "duration": 2, "settings": self.pcb_settings()})
        lines = body.decode().splitlines()
        self.assertEqual(code, 200)
        self.assertTrue(lines[0].startswith("host_time,unit,session,seq,t_ms,"))
        self.assertEqual(len(lines), 201)

    def test_pcb_live_stream(self):
        q = urllib.request.quote(json.dumps({"scenario": "carve", "settings": self.pcb_settings()}))
        with urllib.request.urlopen(f"{self.url}/api/live?q={q}", timeout=5) as r:
            self.assertEqual(r.readline().strip(), b"event: pcb")
            self.assertIn(b"vbias_counts", r.readline())
            r.readline()
            self.assertEqual(r.readline().strip(), b"event: header")
            self.assertIn(b"rx_s,unit,session,seq", r.readline())
            r.readline()
            rows = []
            while len(rows) < 20:
                rows += json.loads(r.readline().decode()[len("data: "):])
                r.readline()
            self.assertEqual([int(x.split(",")[3]) for x in rows[:20]], list(range(20)))


if __name__ == "__main__":
    unittest.main()
