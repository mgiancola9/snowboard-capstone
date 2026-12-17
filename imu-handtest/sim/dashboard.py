"""Browser dashboard for the fake board: change settings and see the data, play it live,
download CSVs, and open real or simulated logs.

    python imu-handtest/sim/dashboard.py                 # opens http://127.0.0.1:8050
    python imu-handtest/sim/dashboard.py --config my_rig.toml --port 8060 --no-browser
    python imu-handtest/sim/dashboard.py --profile pcb   # start on the PCB (switchable in the page)

Runs on Mac, Windows and Linux (no virtual serial port). Python standard library only,
plus numpy for the simulator. The page works offline; the chart library is in
dashboard/static.
"""

import argparse
import copy
import json
import os
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_board as fb  # noqa: E402
import pcb  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "dashboard")
MAX_SECONDS = 600          # longest run one request may generate
LIVE_BATCH_S = 0.1         # live mode sends a batch of samples this often

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".txt": "text/plain; charset=utf-8"}


class BadRequest(Exception):
    pass


def build(base_cfg, body):
    """Settings from the page -> (board, duration). The page sends the whole edited
    settings object; it is checked against rig.toml exactly as a --config file is."""
    scenario = body.get("scenario", "tilt")
    if scenario not in fb.SCENARIOS:
        raise BadRequest(f"unknown scenario {scenario!r}")
    cfg = copy.deepcopy(base_cfg)
    try:
        fb._merge(cfg, body.get("settings", {}), "dashboard")
        fb._validate(cfg)
    except SystemExit as e:  # ConfigError
        raise BadRequest(str(e))
    seed = body.get("seed")
    board = fb.make_board(scenario, cfg, seed=None if seed in (None, "") else int(seed))
    duration = float(body.get("duration") or board.duration)
    if not 0 < duration <= MAX_SECONDS:
        raise BadRequest(f"duration must be between 0 and {MAX_SECONDS} s")
    return board, duration


def is_pcb(board):
    return isinstance(board, pcb.PcbBoard)


def pcb_meta(board):
    """What the page needs to draw the PCB's charts: ADC scale, VBIAS, rails, IMU ranges."""
    fe = board.fe[0] if board.fe else None
    return {"full_counts": fe.full if fe else 4095, "vref_v": fe.vref if fe else 3.3,
            "vbias_v": board.vbias, "vbias_counts": fe.to_counts(board.vbias) if fe else 620,
            "top_counts": board.top_counts[0] if fe else 4095,
            "accel_max": board.acc_max, "gyro_max": board.gyro_max}


def pcb_line(arrival, row, board):
    """A receiver row with its arrival time first (rx_s): t_ms restarts at every boot, so
    the charts use the time the phone received the sample."""
    return f"{arrival:.4f}," + pcb.format_row(row, board.n_fsr, board.pimu["output_quaternion"])


def pcb_header(board):
    return ["rx_s"] + board.columns()


def generate(board, duration):
    if is_pcb(board):
        rows, _ = pcb.run_offline(board, duration)
        return [pcb_line(a, r, board) for a, r, _ in rows], [lab for _, _, lab in rows]
    lines, labels = [], []
    for _ in range(fb.n_samples(board, duration)):
        line, label = board.next_sample()
        lines.append(line)
        labels.append(label)
    return lines, labels


class Handler(BaseHTTPRequestHandler):
    base_cfg = None  # set in main()

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    # -- helpers --------------------------------------------------------------------
    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def json_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise BadRequest("request too large")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            raise BadRequest("request is not JSON")

    # -- routes ---------------------------------------------------------------------
    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            return self.static("index.html")
        if url.path.startswith("/static/"):
            return self.static(os.path.join("static", os.path.basename(url.path)))
        if url.path == "/api/defaults":
            return self.send(200, json.dumps({
                "settings": self.base_cfg,
                "scenarios": {k: v.__doc__.strip().split("\n")[0] for k, v in fb.SCENARIOS.items()},
                "columns": fb.COLUMNS,
                "placements": sorted(fb.PLACEMENTS),
                "faults": sorted(fb.FAULTS),
                "pcb_faults": sorted(fb.PCB_FAULTS),
                "profiles": sorted(fb.PROFILES),
                "max_seconds": MAX_SECONDS,
            }))
        if url.path == "/api/live":
            return self.live(parse_qs(url.query))
        self.send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        url = urlparse(self.path)
        try:
            body = self.json_body()
            board, duration = build(self.base_cfg, body)
            if url.path == "/api/generate":
                lines, labels = generate(board, duration)
                out = {"lines": lines, "labels": labels, "rate_hz": 1 / board.dt}
                if is_pcb(board):
                    out.update(profile="pcb", header=pcb_header(board), pcb=pcb_meta(board))
                else:
                    out.update(profile="esp32", header=board.startup_lines()[-1].split(","))
                return self.send(200, json.dumps(out))
            if url.path == "/api/csv":
                name = f"{body.get('scenario', 'run')}_sim.csv"
                disp = {"Content-Disposition": f'attachment; filename="{name}"'}
                if is_pcb(board):   # the same file as fake_board.py --profile pcb --log
                    fd, path = tempfile.mkstemp(suffix=".csv")
                    os.close(fd)
                    try:
                        pcb.run_log(board, duration, path)
                        with open(path, "rb") as f:
                            return self.send(200, f.read(), "text/csv; charset=utf-8", disp)
                    finally:
                        os.remove(path)
                lines, labels = generate(board, duration)
                t0 = time.time()
                head = ["host_time"] + board.startup_lines()[-1].split(",") + ["label"]
                rows = [",".join(head)] + [f"{t0 + i * board.dt:.4f},{l},{lab}"
                                           for i, (l, lab) in enumerate(zip(lines, labels))]
                return self.send(200, "\r\n".join(rows) + "\r\n", "text/csv; charset=utf-8", disp)
            if url.path == "/api/toml":
                return self.send(200, fb.dump_config(board.cfg), "text/plain; charset=utf-8")
            self.send(404, json.dumps({"error": "not found"}))
        except BadRequest as e:
            self.send(400, json.dumps({"error": str(e)}))

    def static(self, rel):
        path = os.path.normpath(os.path.join(WEB, rel))
        if not path.startswith(WEB) or not os.path.isfile(path):
            return self.send(404, "not found", "text/plain")
        with open(path, "rb") as f:
            self.send(200, f.read(), TYPES.get(os.path.splitext(path)[1], "application/octet-stream"))

    def live(self, query):
        """Server-sent events: the board's lines in real time, a batch every 100 ms."""
        try:
            body = json.loads(query.get("q", ["{}"])[0])
            board, _ = build(self.base_cfg, {**body, "duration": None})
        except (BadRequest, json.JSONDecodeError) as e:
            return self.send(400, json.dumps({"error": str(e)}))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        per_batch = max(1, int(round(LIVE_BATCH_S / board.dt)))
        t_next = time.monotonic()
        if is_pcb(board):
            pipe = pcb.Pipeline(board)
            head = pcb.header_lines(board)[:-1] + [",".join(pcb_header(board))]
            meta = f"event: pcb\ndata: {json.dumps(pcb_meta(board))}\n\n"

            def next_batch():
                return [pcb_line(a, r, board) for _ in range(per_batch) for a, r, _ in pipe.step()]
        else:
            head, meta = board.startup_lines(), ""

            def next_batch():
                return [board.next_sample()[0] for _ in range(per_batch)]
        try:
            self.wfile.write(f"{meta}event: header\ndata: {json.dumps(head)}\n\n".encode())
            while True:
                batch = next_batch()
                self.wfile.write(f"data: {json.dumps(batch)}\n\n".encode())
                self.wfile.flush()
                t_next += per_batch * board.dt
                time.sleep(max(0.0, t_next - time.monotonic()))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # the page stopped or changed settings


def main(argv=None):
    ap = argparse.ArgumentParser(description="Browser dashboard for the fake board.")
    ap.add_argument("--config", action="append", default=[], metavar="FILE",
                    help="settings file laid over rig.toml, as the page's starting point")
    ap.add_argument("--profile", choices=sorted(fb.PROFILES), help="start on this hardware profile")
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--host", default="127.0.0.1",
                    help="127.0.0.1 keeps it on this computer (default); 0.0.0.0 shares it on your network")
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    args = ap.parse_args(argv)

    Handler.base_cfg = fb.load_config(args.config, profile=args.profile)
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as e:
        raise SystemExit(f"Can't use port {args.port} ({e.strerror}). Try --port 8060.")
    server.daemon_threads = True
    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '') else args.host}:{args.port}"
    print(f"Fake board dashboard on {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
