"""Shows live where the gas is: on a dashboard (http://localhost:8000), here, and on node 2's LCD.

  python live_zone.py            learns from every results*/results.csv folder here

How it works: each node's rise above its normal level, as a share of the total rise, is compared
with the average shares of the 4 zones in your trials. The closest zone is the answer.
Every second it needs readings from all 3 nodes. Stop with Ctrl+C.
Every second is also saved in live_logs/<date>_<time>.csv, so a wrong answer can be checked later.
"""
import argparse
import csv
import glob
import json
import os
import statistics as st
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import run_trials as rt

NODES = rt.NODES
GAS_ON_MV = 60        # pilot, 25 Dec 2026: water rose at most 34 mV, alcohol at least 101 mV
WAIT_S = 4            # seconds of gas before the first answer
CLEAR_FRACTION = 0.35 # gas is over when the rise falls below this part of its highest value
CLEAR_S = 12          # ... for this many seconds in a row (real gas comes in gusts)
LEARN_S = 30          # seconds needed to learn the normal level


def shares(rise):
    r = [max(v, 0) for v in rise]
    total = sum(r)
    return [v / total for v in r] if total else [0, 0, 0]


def learn_spots(rows):
    """{'far left': average shares, ...} from the alcohol rows of results.csv"""
    groups = {}
    for r in rows:
        if r["pad"] == "alcohol":
            rise = [int(r[f"node{n}_highest_mV"]) - int(r[f"node{n}_before_mV"]) for n in NODES]
            if max(rise) >= GAS_ON_MV:            # otherwise the gas missed all nodes
                groups.setdefault(r["spot_name"], []).append(shares(rise))
    return {name: [st.mean(c) for c in zip(*g)] for name, g in groups.items()}


class Locator:
    """Feed one reading per node and second. state: learning, clean, gas (zone may be None yet)."""
    def __init__(self, spots):
        self.spots, self.air, self.event, self.zone, self.base = spots, [], None, None, None

    def update(self, mv):
        if self.event is None:
            # normal level: median of the last minute, or of the last 10 s if that is lower
            old = self.air[:-3]
            self.air = (self.air + [mv])[-63:]
            if len(self.air) < LEARN_S:
                return "learning"
            self.base = [min(st.median(c[-60:]), st.median(c[-10:])) for c in zip(*old)]
            if max(self.rise(mv)) < GAS_ON_MV:
                return "clean"
            self.event, self.zone, self.top, self.low = [], None, 0, 0
        rise = self.rise(mv)
        self.event.append(rise)
        self.top = max(self.top, *rise)
        self.low = self.low + 1 if max(rise) < max(CLEAR_FRACTION * self.top, GAS_ON_MV / 2) else 0
        if self.low >= CLEAR_S:                        # over: learn the normal level again
            self.event, self.zone, self.air = None, None, []
            return "learning"
        if len(self.event) > WAIT_S and not self.low:
            s = shares([max(c) for c in zip(*self.event[-20:])])
            self.zone = min(self.spots, key=lambda k: sum((a - b) ** 2 for a, b in zip(s, self.spots[k])))
        return "gas"

    def rise(self, mv):
        return [a - b for a, b in zip(mv, self.base)]


class Page(BaseHTTPRequestHandler):
    """Serves dashboard.html and the current state as JSON. Only this laptop can open it."""
    def do_GET(self):
        if self.path == "/api/state":
            nodes = {}
            for n in NODES:
                r = self.server.data.last(n)
                nodes[n] = {"mv": round(st.mean(r[1])), "temp": r[2], "hum": r[3], "gas": r[5], "p": r[6]} if r else None
            kind, body = "application/json", json.dumps({**self.server.state, "nodes": nodes}).encode()
        elif self.path == "/":
            with open(os.path.join(rt.HERE, "dashboard.html"), "rb") as f:
                kind, body = "text/html; charset=utf-8", f.read()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", nargs="*", default=sorted(glob.glob(os.path.join(rt.HERE, "results*", "results.csv"))))
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--web-port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true", help="don't open the dashboard by itself")
    a = ap.parse_args()
    trials = []
    for path in a.results:
        with open(path, newline="") as f:
            trials += csv.DictReader(f)
    spots = learn_spots(trials)
    print(f"Learned {', '.join(sorted(spots))} from {len(trials)} trials in {len(a.results)} files")
    data = rt.Data()
    client = rt.read_wifi(data, a.mqtt_port)
    locator, last = Locator(spots), None
    history, events = [], []                      # last 2 minutes of rises; what was found and when
    web = ThreadingHTTPServer(("127.0.0.1", a.web_port), Page)
    web.data, web.state = data, {"state": "learning", "zone": None, "history": [], "events": [], "gas_on": GAS_ON_MV}
    threading.Thread(target=web.serve_forever, daemon=True).start()
    print(f"Dashboard: http://localhost:{a.web_port}")
    if not a.no_browser:
        webbrowser.open(f"http://localhost:{a.web_port}")
    os.makedirs(os.path.join(rt.HERE, "live_logs"), exist_ok=True)
    log_path = os.path.join(rt.HERE, "live_logs", time.strftime("%Y-%m-%d_%H-%M-%S.csv"))
    log_file = open(log_path, "w", newline="", buffering=1)      # each line is saved at once
    log = csv.writer(log_file)
    log.writerow(["time", "state", "zone"] + [f"node{n}_{k}" for n in NODES for k in ("mV", "rise_mV", "tinyml_gas", "tinyml_p")])
    print(f"Saving to {log_path}")
    while True:
        rt.wait_for_nodes(data)
        rows = [data.last(n) for n in NODES]
        if None in rows:
            continue
        mv = [st.mean(r[1]) for r in rows]
        before = locator.event
        state = locator.update(mv)
        now = time.strftime("%H:%M:%S")
        if state == "gas" and before is None:
            events.insert(0, {"start": now, "end": None, "zone": None, "top": [0, 0, 0]})
        if state == "gas":
            events[0]["zone"] = locator.zone or events[0]["zone"]
            events[0]["top"] = [max(t, round(v)) for t, v in zip(events[0]["top"], locator.rise(mv))]
        elif events and not events[0]["end"]:
            events[0]["end"] = now
        cells = []
        for r, m, up in zip(rows, mv, locator.rise(mv) if state != "learning" else [None] * 3):
            cells += [round(m), "" if up is None else round(up), r[5], r[6]]
        log.writerow([now, state, (locator.zone or "") if state == "gas" else ""] + cells)
        history = (history + [[round(v) for v in locator.rise(mv)] if state != "learning" else None])[-120:]
        web.state = {"state": state, "zone": locator.zone if state == "gas" else None, "history": history,
                     "events": events[:8], "gas_on": GAS_ON_MV}
        if state == "gas" and locator.zone:
            answer, text = locator.zone, f"GAS: {locator.zone.upper()}"
        else:
            answer = "none"
            text = {"learning": "Learning the normal level, keep alcohol away", "clean": "No gas", "gas": "GAS: finding it"}[state]
        client.publish("gsl/result", answer)
        if text != last:
            print(f"\r{time.strftime('%H:%M:%S')}  {text}".ljust(79))
            last = text
        rt.show(rt.live(data))
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
