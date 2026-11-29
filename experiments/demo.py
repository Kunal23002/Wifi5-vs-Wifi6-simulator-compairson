#!/usr/bin/env python3
"""Live demo: run Wi-Fi 5, Wi-Fi 6 and Wi-Fi 6 + OBSS/PD side by side for one
scenario and print a comparison table (about 10 s on a laptop).

Examples:
    python experiments/demo.py                       # APs 30 m apart, clients within 5 m
    python experiments/demo.py --d 30 --R 10         # same spacing, bigger cells: SR hurts
    python experiments/demo.py --d 25 --R 5 --th -62 # aggressive threshold
"""

import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "ns-3.49" / "build" / "scratch" / "ns3.49-sr-study-optimized"


def run(args):
    out = subprocess.run([str(BIN), *args], capture_output=True, text=True, cwd=ROOT / "results")
    line = [l for l in out.stdout.splitlines() if l.startswith("RESULT ")]
    if not line:
        raise SystemExit(out.stderr[-1500:])
    return json.loads(line[0][7:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--d", type=float, default=30, help="AP-to-AP distance (m)")
    ap.add_argument("--R", type=float, default=5, help="max client distance from its AP (m)")
    ap.add_argument("--th", type=float, default=-72, help="OBSS/PD threshold (dBm)")
    ap.add_argument("--load", type=float, default=150, help="offered load per network (Mbit/s)")
    ap.add_argument("--run", type=int, default=1, help="topology number")
    a = ap.parse_args()
    (ROOT / "results").mkdir(exist_ok=True)
    common = [f"--apDistance={a.d}", f"--staRadius={a.R}", f"--load={a.load}", f"--run={a.run}",
              "--simTime=5"]
    cfgs = {
        "Wi-Fi 5 (802.11ac)": ["--std1=ac", "--std2=ac"],
        "Wi-Fi 6, OBSS/PD off": ["--std1=ax", "--std2=ax", "--sr1=0", "--sr2=0"],
        f"Wi-Fi 6, OBSS/PD {a.th:g} dBm": ["--std1=ax", "--std2=ax", f"--obssPd={a.th}"],
    }
    rssi = 20 - 46.67 - 35 * __import__("math").log10(a.d)
    print(f"\nTwo Wi-Fi networks on one 20 MHz channel, APs {a.d:g} m apart "
          f"(neighbor AP heard at {rssi:.1f} dBm), clients within {a.R:g} m, "
          f"{a.load:g} Mbit/s offered per network\n")
    with ThreadPoolExecutor(3) as ex:
        res = dict(zip(cfgs, ex.map(lambda c: run(c + common), cfgs.values())))
    hdr = f"{'Configuration':28s} {'Net 1':>7s} {'Net 2':>7s} {'Total':>7s} {'MCS':>5s} {'MPDU fail':>9s} {'SR resets':>9s}"
    print(hdr)
    print("-" * len(hdr))
    base = None
    for name, r in res.items():
        b = r["bss"]
        tot = b[0]["goodput"] + b[1]["goodput"]
        base = base if base is not None else tot
        mcs = sum((x["meanMcs"] or 0) for x in b) / 2
        fail = sum((x["mpduFailRatio"] or 0) for x in b) / 2
        resets = sum(x["obssPdResets"] for x in b)
        print(f"{name:28s} {b[0]['goodput']:7.1f} {b[1]['goodput']:7.1f} {tot:7.1f} "
              f"{mcs:5.1f} {fail:9.1%} {resets:9d}")
    print("\n(goodput in Mbit/s over a 5 s measurement window)")


if __name__ == "__main__":
    main()
