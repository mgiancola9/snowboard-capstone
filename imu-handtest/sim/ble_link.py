"""Stand-in for the PCB's Bluetooth link to the phone, for software on a PC.

LinkModel   what the radio does to the data: connection events every connection
            interval, a few notifications per event, each holding as many samples as the
            payload fits, random loss, disconnects and reconnects, added latency.
Receiver    what the phone side does: decode notifications (ble_packets.py), spot lost
            samples (sequence gaps), new sessions (module resets) and reconnects.
serve()     a local TCP server that sends the notifications as they would arrive over the
            air; the software under test connects to it like it would to the board.
            Wire framing: each notification is a 2-byte little-endian length + the payload.
connect()   a client for that server that reconnects on its own (reference receiver).

    python imu-handtest/sim/fake_board.py --profile pcb --ble            # the board side
    python imu-handtest/sim/ble_link.py --log data/ble_sim.csv           # a receiver
"""

import argparse
import collections
import heapq
import math
import os
import socket
import struct
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ble_packets as bp  # noqa: E402

FRAME = struct.Struct("<H")


def euler_from_quat(q):
    """The firmware's formulas (imu_handtest_bno085.ino), in degrees."""
    w, x, y, z = q
    roll = math.degrees(math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y)))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, 2 * (w * y - z * x)))))
    yaw = math.degrees(math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))
    return roll, pitch, yaw


class LinkModel:
    def __init__(self, ble, rng_or_seed=0):
        seed = int(rng_or_seed.integers(2 ** 32)) if hasattr(rng_or_seed, "integers") else rng_or_seed
        self.rng = np.random.default_rng(seed)
        self.interval = ble["connection_interval_ms"] / 1000
        self.n_notif = int(ble["notifications_per_interval"])
        self.per_notif = bp.samples_per_notification(int(ble["payload_bytes"]))
        self.loss = ble["loss_rate"]
        self.reconnect_s = ble["reconnect_s"]
        self.latency = ble["latency_ms"] / 1000
        self.jitter = ble["latency_jitter_ms"] / 1000
        self.buffer = int(ble["tx_buffer_samples"])
        self.mean_disc = ble["disconnect_mean_interval_s"]
        self.fixed = sorted(ble["disconnects_at_s"])
        self.next_random = self._draw(0.0)
        self.queue = collections.deque()
        self.next_event = 0.0
        self.down_until = 0.0
        self.last_arrival = 0.0
        self.events = []                      # (time, text), for the receiver's log
        self.stats = collections.Counter()

    def _draw(self, t):
        return t + self.rng.exponential(self.mean_disc) if self.mean_disc > 0 else math.inf

    def is_up(self, t):
        return t >= self.down_until

    def _down(self, t, until, why):
        self.queue.clear()
        self.down_until = max(self.down_until, until)
        self.stats["disconnects"] += 1
        heapq.heappush(self.events, (t, f"disconnected ({why})" if why else "disconnected"))
        heapq.heappush(self.events, (self.down_until, "reconnected"))

    def force_down(self, t, until):
        """The module reset: the link drops and comes back when the board has booted."""
        self._down(t, until, "module reset")

    def feed(self, t, session, sample):
        if not self.is_up(t):
            self.stats["dropped_while_down"] += 1
            return
        if len(self.queue) >= self.buffer:
            self.queue.popleft()
            self.stats["tx_overflow"] += 1
        self.queue.append((session, sample))

    def advance(self, t):
        """Run the connection events up to time t; return [(arrival time, payload)]."""
        out = []
        while self.next_event <= t + 1e-9:
            te = self.next_event
            self.next_event += self.interval
            while self.fixed and self.fixed[0] <= te:
                td = self.fixed.pop(0)
                if self.is_up(td):
                    self._down(td, td + self.reconnect_s, "")
            if self.next_random <= te:
                if self.is_up(self.next_random):
                    self._down(self.next_random, self.next_random + self.reconnect_s, "")
                self.next_random = self._draw(self.down_until)
            if not self.is_up(te):
                continue
            for _ in range(self.n_notif):
                if not self.queue:
                    break
                session = self.queue[0][0]
                batch = []
                while self.queue and len(batch) < self.per_notif and self.queue[0][0] == session:
                    batch.append(self.queue.popleft()[1])
                payload = bp.pack_notification(session, batch, batch[0].get("unit", 0))
                if self.loss and self.rng.random() < self.loss:
                    self.stats["lost_notifications"] += 1
                    self.stats["lost_samples"] += len(batch)
                    continue
                delay = self.latency + (self.jitter * self.rng.random() if self.jitter else 0.0)
                arrival = max(te + delay, self.last_arrival)     # BLE keeps order
                self.last_arrival = arrival
                out.append((arrival, payload))
                self.stats["notifications"] += 1
                self.stats["samples"] += len(batch)
        return out

    def events_before(self, t):
        out = []
        while self.events and self.events[0][0] <= t:
            out.append(heapq.heappop(self.events))
        return out


class Receiver:
    """Decodes notifications into rows: the sample's fields (pressure as counts p0, p1),
    roll/pitch/yaw from the quaternion, and an event note for boots, gaps and reconnects."""

    def __init__(self):
        self.last = {}     # unit -> (session, seq): front and rear are tracked separately
        self.notes = []

    def note(self, text):
        self.notes.append(text)

    def receive(self, payload, arrival=0.0, link_events=()):
        session, samples = bp.unpack_notification(payload)
        self.notes.extend(text for _, text in link_events)
        rows = []
        for s in samples:
            ev, self.notes = self.notes, []
            booted = s["flags"] & bp.FLAG_BOOT
            if booted:
                ev.append("boot (reset button)" if s["flags"] & bp.FLAG_BUTTON_BOOT else "boot")
            last = self.last.get(s["unit"])
            if last is not None:
                if last[0] == session:
                    expected = (last[1] + 1) & 0xFFFF
                    if s["seq"] != expected:
                        ev.append(f"{(s['seq'] - expected) & 0xFFFF} samples lost")
                elif not booted:
                    ev.append(f"new session {session} (boot sample lost)")
            self.last[s["unit"]] = (session, s["seq"])
            roll, pitch, yaw = euler_from_quat((s["qw"], s["qx"], s["qy"], s["qz"]))
            rows.append({**s, "session": session, "roll": roll, "pitch": pitch, "yaw": yaw,
                         "event": "; ".join(ev), "arrival": arrival})
        return rows


# ---------------------------------------------------------------------------------------
# TCP stand-in
# ---------------------------------------------------------------------------------------

def serve(board, duration=None, host="127.0.0.1", port=None, realtime=True, log=None):
    """Run the board in real time and send its notifications to whoever is connected."""
    log = log or (lambda m: print(m, file=sys.stderr))
    ble = board.pc["ble"]
    port = ble["port"] if port is None else port
    link = LinkModel(ble, board.rng)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(1)
    srv.setblocking(False)
    log(f"PCB Bluetooth stand-in on {host}:{srv.getsockname()[1]} (scenario {board.scn.key}). "
        f"Connect with: python imu-handtest/sim/ble_link.py --port {srv.getsockname()[1]}")
    client, heap, n = None, [], 0
    total = int(round(duration / board.dt)) if duration else None
    start = time.monotonic()

    def drop(why):
        nonlocal client
        if client:
            try:
                client.close()
            except OSError:
                pass
            client = None
            log(f"  phone disconnected ({why})")

    try:
        while total is None or n < total:
            t = board.t
            try:
                conn, _ = srv.accept()
                if link.is_up(t) and board.is_up(t):
                    drop("replaced by a new connection")
                    client = conn
                    client.setblocking(True)
                    log("  phone connected")
                else:
                    conn.close()             # radio down: refuse, the client retries
            except BlockingIOError:
                pass
            connected = client is not None and link.is_up(t) and board.is_up(t)
            sample, events, _ = board.tick(connected=connected)
            for e in events:
                log(f"  {t:7.2f} s  {e}")
                if e in ("module_reset", "reset_button"):
                    link.force_down(t, board.down_until)
                    board.schedule_boot()
            if sample is not None and connected:
                link.feed(t, sample["session"], sample)
            for arrival, payload in link.advance(t):
                heapq.heappush(heap, (arrival, n, payload))
            if client and not link.is_up(t):
                heap.clear()
                drop("link dropped")
            while heap and heap[0][0] <= t:
                _, _, payload = heapq.heappop(heap)
                if client:
                    try:
                        client.sendall(FRAME.pack(len(payload)) + payload)
                    except OSError:
                        drop("receiver closed")
            n += 1
            if realtime:
                delay = start + n * board.dt - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
    except KeyboardInterrupt:
        pass
    finally:
        drop("stopped")
        srv.close()
    return link.stats


def connect(host="127.0.0.1", port=8765, retry_s=0.25, stop=None):
    """Yield ("connected", None), ("notification", payload) and ("disconnected", None),
    reconnecting until stop() returns True."""
    stop = stop or (lambda: False)
    while not stop():
        try:
            s = socket.create_connection((host, port), timeout=2)
        except OSError:
            time.sleep(retry_s)
            continue
        s.settimeout(1.0)
        got_any = False
        buf = b""
        try:
            while not stop():
                try:
                    chunk = s.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                if not got_any:
                    got_any = True
                    yield "connected", None
                buf += chunk
                while len(buf) >= FRAME.size:
                    (n,) = FRAME.unpack_from(buf)
                    if len(buf) < FRAME.size + n:
                        break
                    yield "notification", buf[FRAME.size:FRAME.size + n]
                    buf = buf[FRAME.size + n:]
        except OSError:
            pass
        finally:
            s.close()
        if got_any:
            yield "disconnected", None
        time.sleep(retry_s)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Reference receiver for the PCB Bluetooth stand-in: "
                                             "prints or logs the decoded rows, reconnecting on drops.")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--log", metavar="FILE", help="write rows to this CSV")
    ap.add_argument("--quaternion", action="store_true", help="include qw, qx, qy, qz columns")
    args = ap.parse_args(argv)
    import pcb
    rx = Receiver()
    out = open(args.log, "w", newline="") if args.log else None
    header = None
    try:
        for kind, payload in connect(args.host, args.port):
            if kind != "notification":
                rx.note(kind)
                print(f"# {kind}", file=sys.stderr)
                continue
            rows = rx.receive(payload, time.time())
            n_fsr = 2
            if header is None:
                header = ["host_time"] + pcb.pcb_columns(n_fsr, args.quaternion)
                print(",".join(header[1:]))
                if out:
                    out.write(",".join(header) + "\r\n")
            for r in rows:
                line = pcb.format_row(r, n_fsr, args.quaternion)
                print(line)
                if out:
                    out.write(f"{r['arrival']:.4f},{line}\r\n")
                    out.flush()
    except KeyboardInterrupt:
        pass
    finally:
        if out:
            out.close()


if __name__ == "__main__":
    main()
