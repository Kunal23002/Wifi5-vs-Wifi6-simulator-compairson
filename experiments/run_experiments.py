#!/usr/bin/env python3
"""Parallel, resumable experiment runner for the ns-3 spatial-reuse study.

Each experiment expands to a list of parameter dicts; every dict is one ns-3
run of scratch/sr-study.cc. Results are appended as JSON lines to
results/<experiment>.jsonl and runs already present are skipped, so the
script can be interrupted and restarted safely.

Usage:
    python experiments/run_experiments.py <experiment> [<experiment> ...] [-j N]
    python experiments/run_experiments.py --list
"""

import argparse
import itertools
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "ns-3.49" / "build" / "scratch" / "ns3.49-sr-study-optimized"
RESULTS = ROOT / "results"

DIST = [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 60]
RUNS = list(range(1, 11))  # 10 random topologies per point

# Named configurations of the two BSSs
CFG = {
    "wifi5": dict(std1="ac", std2="ac", sr1=0, sr2=0),
    "wifi6": dict(std1="ax", std2="ax", sr1=0, sr2=0),
    "wifi6_sr": dict(std1="ax", std2="ax", sr1=1, sr2=1),
}


def grid(**axes):
    keys = list(axes)
    for vals in itertools.product(*(axes[k] for k in keys)):
        yield dict(zip(keys, vals))


def with_cfg(name, **extra):
    d = dict(CFG[name])
    d["cfg"] = name
    d.update(extra)
    return d


RADII = [5, 10]  # client cell radius: clients within R metres of their AP


def exp_distance():
    """E1: AP-distance sweep x cell radius, saturated downlink, Minstrel-HT."""
    for p in grid(staRadius=RADII, apDistance=DIST, run=RUNS):
        for c in ["wifi5", "wifi6"]:
            yield with_cfg(c, load=150, **p)
        for th in [-78, -72, -62]:
            yield with_cfg("wifi6_sr", load=150, obssPd=th, **p)


def exp_threshold():
    """E2: OBSS_PD threshold x AP distance heatmap (x cell radius), saturated."""
    for p in grid(staRadius=RADII, apDistance=[10, 15, 20, 25, 30, 35, 40, 50], run=RUNS[:8]):
        yield with_cfg("wifi6", load=150, **p)
        for th in range(-82, -61, 2):
            yield with_cfg("wifi6_sr", load=150, obssPd=th, **p)


def exp_load():
    """E3: offered-load sweep (throughput, delay, loss) at AP distance 30 m."""
    loads = [5, 10, 20, 30, 40, 50, 60, 70, 80, 100, 150]
    for p in grid(staRadius=RADII, apDistance=[30], load=loads, run=RUNS[:8]):
        for c in ["wifi5", "wifi6"]:
            yield with_cfg(c, **p)
        yield with_cfg("wifi6_sr", obssPd=-72, **p)


def exp_fixedmcs():
    """E0b: fixed-MCS check vs Minstrel (does constant rate overstate SR gains?)."""
    for p in grid(staRadius=RADII, apDistance=DIST, run=RUNS[:5]):
        for mcs in [3, 7]:
            yield with_cfg("wifi6", load=150, rate="constant", mcs=mcs, **p)
            yield with_cfg("wifi6_sr", load=150, rate="constant", mcs=mcs, obssPd=-72, **p)


def exp_adoption():
    """E4: partial adoption - only BSS1 enables SR. Who wins, who loses?"""
    for p in grid(staRadius=RADII, apDistance=DIST, run=RUNS[:8]):
        yield dict(std1="ax", std2="ax", sr1=1, sr2=0, cfg="sr_bss1_only", obssPd=-72,
                   load=150, **p)
        yield with_cfg("wifi6_sr", load=150, obssPd=-72, **p)
        yield with_cfg("wifi6", load=150, **p)


def exp_edge():
    """E4b: one client per BSS at the cell edge facing the neighbor vs facing away."""
    for p in grid(staRadius=RADII, apDistance=DIST, run=[1, 2, 3]):
        for pl in ["edge", "far"]:
            yield with_cfg("wifi6", load=150, placement=pl, nSta=1, **p)
            yield with_cfg("wifi6_sr", load=150, placement=pl, nSta=1, obssPd=-72, **p)


def exp_coexist():
    """E5: Wi-Fi 6 next to a legacy Wi-Fi 5 network (and model-artifact check)."""
    for p in grid(staRadius=RADII, apDistance=DIST, run=RUNS[:8]):
        base = dict(load=150, obssPd=-72, **p)
        yield dict(std1="ax", std2="ac", sr1=1, sr2=0, cfg="wifi6sr_vs_wifi5", **base)
        yield dict(std1="ax", std2="ac", sr1=0, sr2=0, cfg="wifi6_vs_wifi5", **base)
        yield dict(std1="ax", std2="ac", sr1=1, sr2=0, legacyDefer=0,
                   cfg="wifi6sr_vs_wifi5_nodefer", **base)
        yield with_cfg("wifi5", **base)
        yield with_cfg("wifi6", **base)
        yield with_cfg("wifi6_sr", **base)


EXPERIMENTS = {
    "distance": exp_distance,
    "threshold": exp_threshold,
    "load": exp_load,
    "fixedmcs": exp_fixedmcs,
    "adoption": exp_adoption,
    "edge": exp_edge,
    "coexist": exp_coexist,
}


def key_of(params):
    return json.dumps(params, sort_keys=True)


MAX_ATTEMPTS = 5


def run_one(params):
    """Run one configuration. ns-3.49 occasionally deadlocks a BlockAck agreement under
    saturated downlink (an AP stops sending data; see README). Such runs are detected
    by the simulator ("stalled") and re-run with fresh MAC randomness on the identical
    topology; the number of attempts is recorded."""
    t0 = time.time()
    for attempt in range(MAX_ATTEMPTS):
        args = [str(BIN), f"--attempt={attempt}"]
        for k, v in params.items():
            if k == "cfg":
                continue
            args.append(f"--{k}={v}")
        proc = subprocess.run(args, capture_output=True, text=True, cwd=RESULTS)
        res = None
        for line in proc.stdout.splitlines():
            if line.startswith("RESULT "):
                res = json.loads(line[7:])
        if res is None:
            raise RuntimeError(
                f"run failed: {' '.join(args)}\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
        stalled = any(b["stalled"] for b in res["bss"])
        if not stalled or attempt == MAX_ATTEMPTS - 1:
            res["params"] = params
            res["attempts"] = attempt + 1
            res["stalled_final"] = stalled
            res["wall"] = round(time.time() - t0, 2)
            return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("experiments", nargs="*")
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list or not a.experiments:
        for name, fn in EXPERIMENTS.items():
            print(f"{name:10s} {len(list(fn())):5d} runs  {(fn.__doc__ or '').strip()}")
        return
    RESULTS.mkdir(exist_ok=True)
    for name in a.experiments:
        out = RESULTS / f"{name}.jsonl"
        done = set()
        if out.exists():
            for line in out.read_text().splitlines():
                if line.strip():
                    done.add(key_of(json.loads(line)["params"]))
        todo = [p for p in EXPERIMENTS[name]() if key_of(p) not in done]
        print(f"[{name}] {len(todo)} runs to do ({len(done)} cached), {a.j} workers", flush=True)
        t0 = time.time()
        failures = 0
        with ProcessPoolExecutor(max_workers=a.j) as ex, out.open("a") as f:
            futs = {ex.submit(run_one, p): p for p in todo}
            for i, fut in enumerate(as_completed(futs), 1):
                try:
                    res = fut.result()
                    f.write(json.dumps(res) + "\n")
                    f.flush()
                except Exception as e:  # keep going, report at the end
                    failures += 1
                    print(e, file=sys.stderr)
                if i % 50 == 0 or i == len(todo):
                    print(f"[{name}] {i}/{len(todo)}  {time.time() - t0:.0f}s", flush=True)
        print(f"[{name}] finished in {time.time() - t0:.0f}s, {failures} failures", flush=True)


if __name__ == "__main__":
    main()
