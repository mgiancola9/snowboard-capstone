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


if __name__ == "__main__":
    unittest.main()
