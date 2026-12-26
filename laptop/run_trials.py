"""Guides you through the trials of a run sheet and saves every reading.

  python run_trials.py           nodes connected with USB cables
  python run_trials.py --wifi    nodes connected over Wi-Fi (starts its own MQTT broker)
  python run_trials.py --check   only show live readings, record nothing

Writes to the results folder: raw.csv (10 readings per second and node) and results.csv
(before and highest mV per trial). Stop with Ctrl+C at any time; the next run continues
with the first trial that is not finished.
"""
import argparse
import csv
import json
import os
import socket
import statistics as st
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NODES = (1, 2, 3)
WARM_UP_MIN = 10
RAW_COLS = ["trial", "attempt", "phase", "time_s", "node", "mv", "temp_c", "humidity"]


class Data:
    """Latest second-long batches from every node. time = when the last reading arrived."""
    def __init__(self):
        self.lock = threading.Lock()
        self.rows = {n: [] for n in NODES}       # (time, [mv x10], temp, humidity, uptime ms)

    def add(self, node, text):
        try:
            m = json.loads(text)
            row = (time.time(), [int(v) for v in m["mv"]], m["t"], m["h"], m["ms"], m.get("g"), m.get("p"))
        except (ValueError, KeyError, TypeError):
            return                                # half a line, e.g. just after opening the port
        if node in self.rows and row[1]:
            with self.lock:
                self.rows[node] = self.rows[node][-1800:] + [row]

    def between(self, node, t0, t1):
        with self.lock:
            return [r for r in self.rows[node] if t0 < r[0] <= t1]

    def last(self, node):
        with self.lock:
            r = self.rows[node][-1] if self.rows[node] else None
        return r if r and time.time() - r[0] < 3.5 else None

    def missing(self):
        return [n for n in NODES if not self.last(n)]


def read_usb(data, ports):
    import serial
    from serial.tools import list_ports
    opened = set()

    def reader(port):
        try:
            with serial.Serial(port, 115200, timeout=1) as s:
                while True:
                    line = s.readline().decode("ascii", "ignore").strip()
                    if line.startswith("DATA "):
                        _, node, text = line.split(" ", 2)
                        data.add(int(node), text)
        except (OSError, ValueError, serial.SerialException) as e:
            if "denied" in str(e).lower():
                print(f"\n{port} is busy. Close the PlatformIO Monitor.")
        finally:
            opened.discard(port)                  # unplugged: try again when it comes back

    def finder():
        while True:
            for p in ports or [p.device for p in list_ports.comports() if p.vid == 0x303A]:
                if p not in opened:
                    opened.add(p)
                    threading.Thread(target=reader, args=(p,), daemon=True).start()
            time.sleep(3)
    threading.Thread(target=finder, daemon=True).start()


def read_wifi(data, port):
    import asyncio
    import logging
    import paho.mqtt.client as mqtt
    from amqtt.broker import Broker
    logging.basicConfig(level=logging.CRITICAL)

    async def serve():
        broker = Broker({"listeners": {"default": {"type": "tcp", "bind": f"0.0.0.0:{port}"}},
                         "plugins": {"amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True}}})
        await broker.start()
        await asyncio.Event().wait()
    threading.Thread(target=lambda: asyncio.run(serve()), daemon=True).start()

    def on_message(_c, _u, msg):
        node = msg.topic.split("/")[2]
        if node.isdigit():
            data.add(int(node), msg.payload.decode("ascii", "ignore"))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, *_: c.subscribe("gsl/node/+/raw")
    client.on_message = on_message
    client.reconnect_delay_set(1, 5)
    client.connect_async("127.0.0.1", port)
    time.sleep(1.5)                               # the broker needs a moment to start
    client.loop_start()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))               # sends nothing, only finds our own address
        print(f"LAPTOP_IP for config.h: {s.getsockname()[0]}")
    except OSError:
        print("This laptop is not on a network.")
    print("If Windows asks about the firewall, allow private networks.")
    return client


def live(data):
    out = []
    for n in NODES:
        r = data.last(n)
        out.append(f"node {n}: {st.mean(r[1]):4.0f} mV" if r else f"node {n}:   --   ")
    return "   ".join(out)


def show(text):
    print("\r" + text.ljust(78), end="", flush=True)


def wait_for_nodes(data):
    while data.missing():
        show(f"Waiting for node {', '.join(map(str, data.missing()))}.   {live(data)}")
        time.sleep(0.5)


def countdown(data, seconds, text):
    """Returns (start, end). Counts down with live readings."""
    t0 = time.time()
    while (left := t0 + seconds - time.time()) > 0:
        show(f"{text} {left:3.0f} s   {live(data)}")
        time.sleep(min(0.5, left))
    print()
    return t0, time.time()


def ask(text):
    return input(f"\a>>> {text} ").strip().lower()


def append(path, cols, rows):
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(cols)
        w.writerows(rows)


def warm_up(data):
    wait_for_nodes(data)
    while True:
        rows = [data.last(n) for n in NODES]
        if None in rows:
            wait_for_nodes(data)
            continue
        left = WARM_UP_MIN * 60 - min(r[4] for r in rows) / 1000
        if left <= 0:
            break
        show(f"Warming up {left / 60:4.1f} min   {live(data)}")
        time.sleep(1)
    print()


def recover(data, before, max_wait):
    """Waits until each node is back near its level before the trial."""
    t0 = time.time()
    while time.time() - t0 < max_wait:
        now = {n: data.last(n) for n in NODES}
        if all(now[n] and st.mean(now[n][1]) - before[n] < max(20, 0.05 * before[n]) for n in NODES):
            print("\nThe readings are back to normal.")
            return
        show(f"Waiting for clean air {max_wait - (time.time() - t0):3.0f} s   {live(data)}")
        time.sleep(0.5)
    print("\nNot fully back to normal, going on anyway.")


def run_trial(data, trial, attempt, a, paths):
    name, pad, tid = trial["spot_name"], trial["pad"], trial["trial"]
    side = f"{trial['away_from_straws_cm']} cm from the straws, {trial['side_cm']}"
    print(f"\n=== {tid}: {pad.upper()} at {name.upper()} ({side}) ===")
    ask(f"Prepare a fresh pad with {pad}, but keep it far away. Press Enter.")
    wait_for_nodes(data)
    b0, b1 = countdown(data, a.before, "Clean air, keep the pad away")
    ask(f"Put the pad down now: {side}. Press Enter AS SOON AS it is down.")
    g0, g1 = countdown(data, a.after, "Recording, don't move anything")
    time.sleep(1.2)                               # let the last batch arrive
    raw, before, highest, gaps = [], {}, {}, []
    for phase, t0, t1 in (("before", b0, b1), ("placing", b1, g0), ("pad", g0, g1)):
        for n in NODES:
            rows = data.between(n, t0, t1)
            if phase != "placing" and len(rows) < 0.8 * (t1 - t0) - 1:
                gaps.append(n)
            for t, mv, temp, hum, *_ in rows:
                raw += [[tid, attempt, phase, round(t - (len(mv) - 1 - i) * 0.1 - g0, 1), n, v, temp, hum]
                        for i, v in enumerate(mv)]
            means = [st.mean(r[1]) for r in rows]  # 1 s averages, so one noisy reading can't win
            if means and phase == "before":
                before[n] = round(st.median(means[len(means) // 2:]))
            elif means and phase == "pad":
                highest[n] = round(max(means))
    append(paths["raw"], RAW_COLS, raw)
    ask("Remove the pad, put it in a closed bag or jar, and press Enter.")
    if gaps:
        print(f"Node {', '.join(map(str, sorted(set(gaps))))} stopped sending during this trial. Check it; the trial will be repeated.")
        return None
    for n in NODES:
        print(f"  node {n}: before {before[n]} mV, highest {highest[n]} mV, change {highest[n] - before[n]:+d}")
    note = input("Note for this trial (Enter = none, r = repeat the trial): ").strip()
    recover(data, before, a.max_wait)
    if note.lower() == "r":
        return None
    return [v for n in NODES for v in (before[n], highest[n])] + [note]


def summary(results):
    print("\nAverage change (highest - before), mV")
    print(f"{'pad':22}" + "".join(f"{'node ' + str(n):>9}" for n in NODES))
    groups = {}
    for r in results:
        key = r["spot_name"] if r["pad"] == "alcohol" else "water (any spot)"
        groups.setdefault(key, []).append([int(r[f"node{n}_highest_mV"]) - int(r[f"node{n}_before_mV"]) for n in NODES])
    for key in sorted(groups):
        print(f"{key:22}" + "".join(f"{st.mean(c):9.0f}" for c in zip(*groups[key])))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wifi", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--skip-warm-up", action="store_true")
    ap.add_argument("--ports", nargs="*", help="USB ports, e.g. COM5 COM6 COM7 (normally found by itself)")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--before", type=float, default=60, help="seconds of clean air")
    ap.add_argument("--after", type=float, default=60, help="seconds with the pad")
    ap.add_argument("--max-wait", type=float, default=360, help="longest wait for clean air, seconds")
    ap.add_argument("--sheet", default=os.path.join(HERE, "pilot_runsheet.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    a = ap.parse_args()

    data = Data()
    read_wifi(data, a.mqtt_port) if a.wifi else read_usb(data, a.ports)
    if a.check:
        while True:
            r = data.last(1) or data.last(2) or data.last(3)
            show(live(data) + (f"   {r[2]} C  {r[3]} %" if r else ""))
            time.sleep(0.5)

    with open(a.sheet, newline="") as f:
        trials = list(csv.DictReader(f))
    os.makedirs(a.out, exist_ok=True)
    paths = {k: os.path.join(a.out, f"{k}.csv") for k in ("raw", "results")}
    done = []
    if os.path.exists(paths["results"]):
        with open(paths["results"], newline="") as f:
            done = list(csv.DictReader(f))
        print(f"{len(done)} trials are already done.")
    finished = {r["trial"] for r in done}
    if len(finished) < len(trials):
        if not a.skip_warm_up:
            warm_up(data)
        while not (fan := ask("Fan speed in % (keep it the same for all trials):").rstrip("% ")).isdigit():
            print("Type a number, for example 100.")
        cols = list(trials[0]) + ["fan_percent", "finished_at"]
        for t in trials:
            attempt = 0
            while t["trial"] not in finished:
                attempt += 1
                r = run_trial(data, t, attempt, a, paths)
                if r is None:
                    continue
                keep = [t[c] for c in list(t)[:7]]
                append(paths["results"], cols, [keep + r + [fan, time.strftime("%Y-%m-%d %H:%M:%S")]])
                finished.add(t["trial"])
                print(f"Saved. {len(finished)} of {len(trials)} trials done.")
    with open(paths["results"], newline="") as f:
        summary(list(csv.DictReader(f)))
    print(f"\nAll done. Send Claude the two files in {a.out}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Run the same command to continue.")
        sys.exit(0)
