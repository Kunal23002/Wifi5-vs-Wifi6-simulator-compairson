#!/usr/bin/env python3
"""Turn results/*.jsonl into presentation figures (figures/*.png) and a table of
key numbers (figures/key_numbers.json).

Usage: python analysis/make_figures.py [figure-name ...]
"""

import json
import math
import os
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "results"
FIG = ROOT / "figures"
FIG.mkdir(exist_ok=True)

# ---- style (light chart surface, validated categorical palette) ----
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
BASE = "#c3c2b7"
C = {  # fixed categorical order: entity -> color never changes between figures
    "wifi6": "#2a78d6",
    "sr-72": "#eb6834",
    "wifi5": "#1baf7a",
    "sr-78": "#eda100",
    "sr-62": "#e87ba4",
}
MARK = {"wifi6": "o", "sr-72": "s", "wifi5": "^", "sr-78": "D", "sr-62": "v"}
LABEL = {
    "wifi5": "Wi-Fi 5 (802.11ac)",
    "wifi6": "Wi-Fi 6, OBSS/PD off",
    "sr-72": "Wi-Fi 6, OBSS/PD -72 dBm",
    "sr-78": "Wi-Fi 6, OBSS/PD -78 dBm",
    "sr-62": "Wi-Fi 6, OBSS/PD -62 dBm",
}
DIVERGING = LinearSegmentedColormap.from_list(
    "gainloss", ["#a12a2a", "#e34948", "#f3a9a8", "#f0efec", "#86b6ef", "#2a78d6", "#104281"])

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": BASE, "axes.labelcolor": INK2, "axes.titlecolor": INK,
    "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "axes.spines.top": False, "axes.spines.right": False,
    "font.family": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
    "font.size": 11, "axes.titlesize": 12.5, "axes.titleweight": "bold",
    "axes.labelsize": 11, "legend.frameon": False, "lines.linewidth": 2,
    "figure.dpi": 110, "savefig.dpi": 200, "savefig.bbox": "tight",
})

# ---- model constants (must match scratch/sr-study.cc defaults) ----
AP_POWER, REF_LOSS, EXP = 20.0, 46.67, 3.5


def rssi(d):
    return AP_POWER - REF_LOSS - 10 * EXP * np.log10(d)


def dist_for(rssi_dbm):
    return 10 ** ((AP_POWER - REF_LOSS - rssi_dbm) / (10 * EXP))


KEY = {}

# SLIDES=1 renders presentation versions: no figure title (the slide heading says it),
# larger text, written to figures/slides/.
SLIDES = os.environ.get("SLIDES") == "1"
if SLIDES:
    FIG = FIG / "slides"
    FIG.mkdir(exist_ok=True)
    plt.rcParams.update({"font.size": 15, "axes.titlesize": 16, "axes.labelsize": 15,
                         "xtick.labelsize": 13.5, "ytick.labelsize": 13.5,
                         "legend.fontsize": 14})
    # Navy chrome matching the deck's navy/off-white theme; transparent background so
    # charts sit on the slide.
    INK, INK2, MUTED, GRID, BASE = "#0F1C33", "#3F4A60", "#545E6E", "#DEDAD0", "#B9BEC9"
    plt.rcParams.update({
        "figure.facecolor": "none", "axes.facecolor": "none", "savefig.facecolor": "none",
        "savefig.transparent": True, "axes.edgecolor": BASE, "axes.labelcolor": INK2,
        "axes.titlecolor": INK, "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK,
        "grid.color": GRID, "legend.labelcolor": INK2,
    })


FS = 1.45 if SLIDES else 1.0


def suptitle(fig, *a, **k):
    if not SLIDES:
        fig.suptitle(*a, **k)


# ---------------------------------------------------------------- loading
def load(name):
    path = RES / f"{name}.jsonl"
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("stalled_final"):
            continue  # still deadlocked after 5 attempts (ns-3 BlockAck issue): exclude
        p = d["params"]
        b1, b2 = d["bss"]
        cfg = p["cfg"]
        key = cfg
        if cfg == "wifi6_sr":
            key = f"sr{int(p['obssPd'])}"
        stas = [s["goodput"] for b in d["bss"] for s in b["sta"]]
        g = np.array(stas)
        row = dict(
            cfg=cfg, key=key, obssPd=p.get("obssPd", -72), d=p["apDistance"],
            R=p.get("staRadius", 10), run=p["run"], load=p.get("load", 100),
            rate=p.get("rate", "minstrel"), mcs=p.get("mcs", 7),
            placement=p.get("placement", "random"), legacyDefer=p.get("legacyDefer", 1),
            g1=b1["goodput"], g2=b2["goodput"], tot=b1["goodput"] + b2["goodput"],
            jain_sta=(g.sum() ** 2) / (len(g) * (g ** 2).sum()) if (g ** 2).sum() > 0 else np.nan,
            jain_bss=((b1["goodput"] + b2["goodput"]) ** 2)
            / (2 * (b1["goodput"] ** 2 + b2["goodput"] ** 2))
            if (b1["goodput"] + b2["goodput"]) > 0 else np.nan,
            min_sta=g.min(),
            attempts=d.get("attempts", 1), stalled=d.get("stalled_final", False),
        )
        for i, b in enumerate((b1, b2), 1):
            for m in ["meanMcs", "mpduFailRatio", "restrictedFrac", "obssPdResets",
                      "p50DelayMs", "p95DelayMs", "meanDelayMs", "lossRatio", "meanTxPowerDbm"]:
                v = b.get(m)
                row[f"{m}{i}"] = np.nan if v is None else v
        for m in ["meanMcs", "mpduFailRatio", "restrictedFrac", "p95DelayMs", "meanDelayMs",
                  "lossRatio", "p50DelayMs"]:
            row[m] = np.nanmean([row[f"{m}1"], row[f"{m}2"]])
        row["sta"] = [(i, s["goodput"], s["dOwn"], s["dOther"])
                      for i, b in enumerate(d["bss"]) for s in b["sta"]]
        rows.append(row)
    return pd.DataFrame(rows)


def ci(x):
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n < 2:
        return (x.mean() if n else np.nan), 0.0
    return x.mean(), stats.t.ppf(0.975, n - 1) * x.std(ddof=1) / math.sqrt(n)


def summarize(df, by, col):
    out = df.groupby(by)[col].apply(lambda s: pd.Series(ci(s), index=["mean", "ci"])).unstack()
    return out.reset_index()


def paired_gain(df, base_key, test_key, by, col="tot"):
    """Per-run relative gain (test vs base, same topology/run), aggregated with CI."""
    idx = by + ["run"]
    b = df[df.key == base_key].set_index(idx)[col]
    t = df[df.key == test_key].set_index(idx)[col]
    j = pd.concat([b.rename("b"), t.rename("t")], axis=1).dropna()
    j["gain"] = 100 * (j.t - j.b) / j.b

    def agg(s):
        m, h = ci(s)
        x = s.dropna().values
        # paired t-test on per-topology gains (H0: mean gain = 0)
        p = stats.ttest_1samp(x, 0.0).pvalue if len(x) > 1 and np.std(x) > 0 else np.nan
        return pd.Series([m, h, p, len(x)], index=["mean", "ci", "p", "n"])

    return j.reset_index().groupby(by)["gain"].apply(agg).unstack().reset_index()


def end_label(ax, x, y, text, color, dy=0):
    ax.annotate(text, (x, y), xytext=(6, dy), textcoords="offset points", va="center",
                fontsize=9.5 * FS, color=INK2)
    ax.plot([x], [y], marker="o", ms=0)  # keep autoscale aware


def shade_regimes(ax, th=-72, label=True):
    lo, hi = dist_for(th), dist_for(-82)
    ax.axvspan(lo, hi, color="#eda100", alpha=0.10, lw=0, zorder=0)
    ax.axvline(dist_for(-62), color=BASE, lw=1, ls=":", zorder=0)
    ax.axvline(hi, color=BASE, lw=1, ls=":", zorder=0)
    if label:
        ymax = ax.get_ylim()[1]
        ax.text((lo + hi) / 2, ymax * 0.985, f"OBSS/PD {th} dBm\nactive window", ha="center",
                va="top", fontsize=8.5 * FS, color=INK2)


def save(fig, name):
    fig.savefig(FIG / f"{name}.png")
    plt.close(fig)
    print("wrote", name)


# ---------------------------------------------------------------- figures
def fig_linkbudget():
    d = np.linspace(2, 70, 400)
    fig, ax = plt.subplots(figsize=(7.2, 4.0))
    ax.plot(d, rssi(d), color=C["wifi6"], lw=2.2)
    for th, txt in [(-62, "CCA energy detect (-62)"), (-72, "OBSS/PD -72"),
                    (-78, "OBSS/PD -78"), (-82, "Preamble detect floor (-82)")]:
        ax.axhline(th, color=BASE if th not in (-62, -82) else MUTED, lw=1, ls="--")
        ax.text(69, th + 0.6, txt, ha="right", va="bottom", fontsize=9 * FS, color=INK2)
    for dd in [dist_for(-62), dist_for(-72), dist_for(-78), dist_for(-82)]:
        ax.axvline(dd, color=GRID, lw=1)
    ax.axvspan(2, dist_for(-62), color="#e34948", alpha=0.07, lw=0)
    ax.axvspan(dist_for(-62), dist_for(-82), color="#eda100", alpha=0.10, lw=0)
    ax.axvspan(dist_for(-82), 70, color="#1baf7a", alpha=0.07, lw=0)
    ax.text(6, -98, "Always defer\n(energy detect)", ha="center", fontsize=9 * FS, color=INK2)
    ax.text(24, -98, "OBSS/PD can ignore\nthe neighbor", ha="center", fontsize=9 * FS, color=INK2)
    ax.text(54, -98, "Neighbor inaudible:\nfull reuse anyway", ha="center", fontsize=9 * FS,
            color=INK2)
    ax.set_xlim(2, 70)
    ax.set_ylim(-102, -35)
    ax.set_xlabel("AP-to-AP distance (m)")
    ax.set_ylabel("Neighbor AP signal at AP (dBm)")
    ax.set_title("Where spatial reuse can act: 20 dBm APs, indoor path loss (n = 3.5)")
    KEY["regime_m"] = {f"{t}": round(dist_for(t), 1) for t in (-62, -72, -78, -82)}
    save(fig, "f01_link_budget")


def _series_plot(ax, s, keys, xcol, ycol="mean", label_last=True, band=True):
    for k in keys:
        q = s[s.key == k].sort_values(xcol)
        if q.empty:
            continue
        ax.plot(q[xcol], q[ycol], color=C[k], marker=MARK[k], ms=5.5, mew=0,
                label=LABEL[k], zorder=3)
        if band:
            ax.fill_between(q[xcol], q[ycol] - q["ci"], q[ycol] + q["ci"], color=C[k],
                            alpha=0.15, lw=0, zorder=2)


def fig_distance():
    df = load("distance")
    KEY["distance_runs"] = int(len(df))
    KEY["distance_reruns"] = int((df.attempts > 1).sum())
    KEY["distance_stalled_final"] = int(df.stalled.sum())
    s = summarize(df, ["key", "R", "d"], "tot")
    keys = ["wifi5", "wifi6", "sr-78", "sr-72", "sr-62"]
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.6), sharey=True)
    for ax, R in zip(axes, [5, 10]):
        _series_plot(ax, s[s.R == R], keys, "d")
        ax.set_title(f"Clients within {R} m of their AP")
        ax.set_xlabel("AP-to-AP distance (m)")
        ax.set_ylim(0, None)
        shade_regimes(ax)
    axes[0].set_ylabel("Aggregate goodput, both networks (Mbit/s)")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=5, bbox_to_anchor=(0.5, 0.0), fontsize=9.5 * FS)
    suptitle(fig, "Aggregate throughput vs AP spacing (saturated downlink, Minstrel-HT, 10 topologies)",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f02_distance_aggregate")

    # paired SR gain vs Wi-Fi 6 off, and Wi-Fi 6 vs Wi-Fi 5
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.3), sharey=True)
    for ax, R in zip(axes, [5, 10]):
        sub = df[df.R == R]
        for k in ["sr-78", "sr-72", "sr-62"]:
            g = paired_gain(sub, "wifi6", k, ["d"])
            ax.plot(g.d, g["mean"], color=C[k], marker=MARK[k], ms=5.5, mew=0, label=LABEL[k])
            ax.fill_between(g.d, g["mean"] - g["ci"], g["mean"] + g["ci"], color=C[k],
                            alpha=0.15, lw=0)
            for _, r in g.iterrows():
                KEY.setdefault("sr_gain_pct", {}).setdefault(f"R{R}", {}).setdefault(k, {})[
                    int(r.d)] = [round(r["mean"], 1), round(r["ci"], 1),
                                 float(f"{r['p']:.2g}") if not np.isnan(r["p"]) else None]
        g = paired_gain(sub, "wifi5", "wifi6", ["d"])
        KEY.setdefault("wifi6_vs_wifi5_pct", {})[f"R{R}"] = {
            int(r.d): round(r["mean"], 1) for _, r in g.iterrows()}
        ax.axhline(0, color=INK2, lw=1)
        ax.set_title(f"Clients within {R} m of their AP")
        ax.set_xlabel("AP-to-AP distance (m)")
        shade_regimes(ax)
    axes[0].set_ylabel("Change vs Wi-Fi 6 with OBSS/PD off (%)")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.0), fontsize=9.5 * FS)
    suptitle(fig, "Spatial-reuse gain is positive only for small cells (paired by topology, 95% CI)",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f03_distance_sr_gain")

    # mechanism: MCS, MPDU failures, power-restricted fraction (OBSS/PD -72 vs off)
    fig, axes = plt.subplots(2, 3, figsize=(13, 6.6), sharex=True)
    metrics = [("meanMcs", "Mean data MCS chosen by Minstrel-HT"),
               ("mpduFailRatio", "MPDU failure ratio"),
               ("restrictedFrac", "Share of AP frames sent at reduced power")]
    for r, R in enumerate([5, 10]):
        sub = df[(df.R == R) & df.key.isin(["wifi6", "sr-72"])]
        for c, (m, title) in enumerate(metrics):
            ax = axes[r, c]
            ss = summarize(sub, ["key", "d"], m)
            _series_plot(ax, ss, ["wifi6", "sr-72"], "d")
            ax.set_title(f"{title}\n(clients within {R} m)", fontsize=10.5 * FS)
            if r == 1:
                ax.set_xlabel("AP-to-AP distance (m)")
            ax.set_ylim(bottom=0)
            shade_regimes(ax, label=False)
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 0.0))
    suptitle(fig, "Why: reuse transmissions go out at 11 dBm and collide, so Minstrel lowers the MCS",
                 y=1.01, fontsize=13 * FS, fontweight="bold")
    fig.tight_layout()
    save(fig, "f04_mechanism")

    # Wi-Fi generation decomposition at a few distances
    rows = []
    for R in [5, 10]:
        for dsel in [10, 20, 30, 40, 50]:
            sub = df[(df.R == R) & (df.d == dsel)]
            if sub.empty:
                continue
            m = {k: sub[sub.key == k]["tot"].mean() for k in ["wifi5", "wifi6", "sr-72"]}
            best_sr = max(sub[sub.key.str.startswith("sr")].groupby("key")["tot"].mean().items(),
                          key=lambda kv: kv[1])
            rows.append(dict(R=R, d=dsel, **m, best_sr=best_sr[0], best_sr_val=best_sr[1]))
    KEY["decomposition"] = rows
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.3), sharey=True)
    w = 0.26
    for ax, R in zip(axes, [5, 10]):
        q = [r for r in rows if r["R"] == R]
        x = np.arange(len(q))
        for i, k in enumerate(["wifi5", "wifi6", "sr-72"]):
            vals = [r[k] for r in q]
            ax.bar(x + (i - 1) * (w + 0.02), vals, width=w, color=C[k], label=LABEL[k],
                   zorder=3)
            for xi, v in zip(x + (i - 1) * (w + 0.02), vals):
                ax.text(xi, v + 1.5, f"{v:.0f}", ha="center", fontsize=8.5 * FS, color=INK2)
        ax.set_xticks(x, [f"{r['d']} m" for r in q])
        ax.set_title(f"Clients within {R} m of their AP")
        ax.set_xlabel("AP-to-AP distance")
        ax.grid(axis="x", visible=False)
    axes[0].set_ylabel("Aggregate goodput (Mbit/s)")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.0))
    suptitle(fig, "Generation gain (Wi-Fi 5 to 6) is large and consistent; spatial-reuse gain is conditional",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f05_generation_decomposition")

    # per-client view: who loses with OBSS/PD (R=10, distances where SR is active)
    st = []
    for _, r in df[df.key.isin(["wifi6", "sr-72"])].iterrows():
        for (b, gp, dOwn, dOther) in r.sta:
            st.append(dict(key=r.key, R=r.R, d=r.d, run=r.run, b=b, gp=gp, dOwn=dOwn,
                           dOther=dOther))
    st = pd.DataFrame(st)
    st["sta"] = st.groupby(["key", "R", "d", "run"]).cumcount()
    piv = st.pivot_table(index=["R", "d", "run", "sta"], columns="key", values="gp").dropna()
    geo = st[st.key == "wifi6"].set_index(["R", "d", "run", "sta"])[["dOwn", "dOther"]]
    piv = piv.join(geo)
    piv = piv.reset_index()
    active = piv[(piv.d >= 20) & (piv.d <= 35)]
    active = active.assign(
        sir=20 * 0 + (10 * EXP) * np.log10(active.dOther / active.dOwn),
        delta=active["sr-72"] - active["wifi6"])
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.4), sharey=True)
    for ax, R in zip(axes, [5, 10]):
        q = active[active.R == R]
        ax.scatter(q.sir, q.delta, s=14, color=C["sr-72"], alpha=0.55, lw=0, zorder=3)
        bins = np.arange(10, 60, 3)
        q2 = q.assign(bin=pd.cut(q.sir, bins))
        med = q2.groupby("bin", observed=True).delta.median()
        centers = [b.mid for b in med.index]
        ax.plot(centers, med.values, color=INK, lw=2, label="median per 3 dB bin", zorder=4)
        ax.axhline(0, color=INK2, lw=1)
        ax.set_title(f"Clients within {R} m (AP spacing 20-35 m)")
        ax.set_xlabel("Client's signal margin: own AP over neighbor AP (dB, from distances)")
        KEY.setdefault("per_client", {})[f"R{R}"] = dict(
            share_losing=round(float((q.delta < 0).mean()) * 100, 1),
            median_delta=round(float(q.delta.median()), 2))
    axes[0].set_ylabel("Per-client goodput change with OBSS/PD -72 (Mbit/s)")
    axes[0].legend(loc="lower right")
    suptitle(fig, "Clients with weak signal margin over the neighbor lose the most",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f06_per_client")

    # fairness: Jain's index over all 8 clients
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.0), sharey=True)
    for ax, R in zip(axes, [5, 10]):
        ss = summarize(df[df.R == R], ["key", "d"], "jain_sta")
        _series_plot(ax, ss, ["wifi5", "wifi6", "sr-72", "sr-62"], "d")
        ax.set_title(f"Clients within {R} m of their AP")
        ax.set_xlabel("AP-to-AP distance (m)")
        ax.set_ylim(0.4, 1.02)
        shade_regimes(ax, label=False)
    axes[0].set_ylabel("Jain's fairness index (8 clients)")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=4, bbox_to_anchor=(0.5, 0.0))
    suptitle(fig, "Fairness across all clients", y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f07_fairness")


def fig_threshold():
    df = load("threshold")
    KEY["threshold_runs"] = int(len(df))
    KEY["threshold_reruns"] = int((df.attempts > 1).sum())
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.0))
    allg = []
    mats = {}
    for R in [5, 10]:
        sub = df[df.R == R]
        rows = []
        for th in range(-82, -61, 2):
            g = paired_gain(sub, "wifi6", f"sr{th}", ["d"])
            g["th"] = th
            rows.append(g)
        g = pd.concat(rows)
        mats[R] = g.pivot(index="th", columns="d", values="mean").sort_index(ascending=False)
        allg.append(g["mean"].abs().max())
    lim = max(allg)
    norm = TwoSlopeNorm(vmin=-lim, vcenter=0, vmax=lim)
    for ax, R in zip(axes, [5, 10]):
        m = mats[R]
        im = ax.imshow(m.values, cmap=DIVERGING, norm=norm, aspect="auto")
        ax.set_xticks(range(m.shape[1]), [f"{c} m\n{rssi(c):.0f}" for c in m.columns])
        ax.set_yticks(range(m.shape[0]), [f"{i}" for i in m.index])
        ax.grid(False)
        for i in range(m.shape[0]):
            for j in range(m.shape[1]):
                v = m.values[i, j]
                txt = "0" if round(v) == 0 else f"{round(v):+d}"
                ax.text(j, i, txt, ha="center", va="center", fontsize=8 * FS,
                        color="white" if abs(v) > lim * 0.55 else INK)
        ax.set_title(f"Clients within {R} m of their AP")
        best = m.stack().idxmax()
        KEY.setdefault("threshold_best", {})[f"R{R}"] = dict(
            th=int(best[0]), d=int(best[1]), gain=round(float(m.stack().max()), 1))
        KEY.setdefault("threshold_matrix", {})[f"R{R}"] = {
            int(th): {int(d): round(float(v), 1) for d, v in row.items()}
            for th, row in m.iterrows()}
    axes[0].set_ylabel("OBSS/PD threshold (dBm)")
    cb = fig.colorbar(im, ax=axes, fraction=0.025, pad=0.02)
    cb.set_label("Change vs OBSS/PD off (%)")
    fig.supxlabel("AP-to-AP distance (m), and nominal neighbor AP signal at the AP (dBm)",
                  y=-0.07 if SLIDES else -0.04, color=INK2, fontsize=11 * FS)
    cb.outline.set_visible(False)
    suptitle(fig, "OBSS/PD threshold x AP spacing: blue = spatial reuse helps, red = it hurts",
                 y=1.0, fontsize=13 * FS, fontweight="bold")
    save(fig, "f08_threshold_heatmap")


def fig_load():
    df = load("load")
    KEY["load_runs"] = int(len(df))
    keys = ["wifi5", "wifi6", "sr-72"]
    fig, axes = plt.subplots(2, 3, figsize=(14, 7.4), sharex=True)
    for r, R in enumerate([5, 10]):
        sub = df[df.R == R]
        for c, (m, ttl, logy) in enumerate([("tot", "Aggregate goodput (Mbit/s)", False),
                                           ("p95DelayMs", "95th-percentile delay (ms)", True),
                                           ("lossRatio", "Packet loss ratio", False)]):
            ax = axes[r, c]
            ss = summarize(sub, ["key", "load"], m)
            ss = ss.assign(load2=ss["load"] * 2)
            _series_plot(ax, ss, keys, "load2", band=not logy)
            if logy:
                ax.set_yscale("log")
                ttl = ttl + ", mean of 8 topologies"
            ax.set_xlim(0, 205)
            ax.set_title(f"{ttl}\n(clients within {R} m, APs 30 m apart)", fontsize=10.5 * FS)
            if r == 1:
                ax.set_xlabel("Total offered downlink load (Mbit/s)")
        for k in keys:
            q = summarize(sub, ["key", "load"], "tot")
            q = q[q.key == k]
            KEY.setdefault("load_capacity", {}).setdefault(f"R{R}", {})[k] = round(
                float(q["mean"].max()), 1)
            dl = summarize(sub, ["key", "load"], "p95DelayMs")
            dl = dl[dl.key == k].set_index("load")["mean"]
            KEY.setdefault("load_p95_at_60", {}).setdefault(f"R{R}", {})[k] = round(
                float(dl.get(60, np.nan)), 1)
            KEY.setdefault("load_p95_at_40", {}).setdefault(f"R{R}", {})[k] = round(
                float(dl.get(40, np.nan)), 1)
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.0))
    suptitle(fig, "Traffic load: spatial reuse matters only once the channel is contended",
                 y=1.01, fontsize=13 * FS, fontweight="bold")
    fig.tight_layout()
    save(fig, "f09_load")


def fig_fixedmcs():
    df = load("fixedmcs")
    dm = load("distance")
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.3), sharey=True)
    tones = {3: "#86b6ef", 7: "#1c5cab"}
    for ax, R in zip(axes, [5, 10]):
        for mcs in [3, 7]:
            sub = df[(df.R == R) & (df.mcs == mcs)]
            g = paired_gain(sub, "wifi6", "sr-72", ["d"])
            ax.plot(g.d, g["mean"], color=tones[mcs], marker="o", ms=5, mew=0,
                    label=f"Fixed HE-MCS {mcs}")
            ax.fill_between(g.d, g["mean"] - g["ci"], g["mean"] + g["ci"], color=tones[mcs],
                            alpha=0.15, lw=0)
            KEY.setdefault("fixedmcs_gain", {}).setdefault(f"R{R}", {})[f"mcs{mcs}"] = {
                int(r.d): round(r["mean"], 1) for _, r in g.iterrows()}
        g = paired_gain(dm[dm.R == R], "wifi6", "sr-72", ["d"])
        ax.plot(g.d, g["mean"], color=C["sr-72"], marker="s", ms=5, mew=0,
                label="Minstrel-HT (adaptive)")
        ax.axhline(0, color=INK2, lw=1)
        ax.set_title(f"Clients within {R} m of their AP")
        ax.set_xlabel("AP-to-AP distance (m)")
        shade_regimes(ax)
    axes[0].set_ylabel("OBSS/PD -72 gain vs off (%)")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.0))
    suptitle(fig, "Rate control changes the verdict: with a fixed MCS reuse always “helps”, with Minstrel-HT it can hurt",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f10_fixed_mcs_check")


def fig_adoption():
    df = load("adoption")
    df["key"] = df.apply(lambda r: "bss1only" if r.cfg == "sr_bss1_only" else r.key, axis=1)
    lab = {"wifi6": "Neither uses OBSS/PD", "bss1only": "Only network 1 uses OBSS/PD",
           "sr-72": "Both use OBSS/PD"}
    col = {"wifi6": C["wifi6"], "bss1only": "#6250d6", "sr-72": C["sr-72"]}
    fig, axes = plt.subplots(2, 2, figsize=(12.5, 7.2), sharex=True)
    for c, R in enumerate([5, 10]):
        sub = df[df.R == R]
        for r, (g, ttl) in enumerate([("g1", "Network 1 (may adopt OBSS/PD)"),
                                      ("g2", "Network 2 (OBSS/PD off unless 'both')")]):
            ax = axes[r, c]
            ss = summarize(sub, ["key", "d"], g)
            for k in ["wifi6", "bss1only", "sr-72"]:
                q = ss[ss.key == k].sort_values("d")
                ax.plot(q.d, q["mean"], color=col[k], marker="o", ms=5, mew=0, label=lab[k])
                ax.fill_between(q.d, q["mean"] - q["ci"], q["mean"] + q["ci"], color=col[k],
                                alpha=0.15, lw=0)
            ax.set_title(f"{ttl}\nclients within {R} m", fontsize=10.5 * FS)
            ax.set_ylim(bottom=0)
            shade_regimes(ax, label=False)
            if r == 1:
                ax.set_xlabel("AP-to-AP distance (m)")
        for k in ["bss1only", "sr-72"]:
            for g in ["g1", "g2"]:
                gg = paired_gain(sub, "wifi6", k, ["d"], col=g)
                KEY.setdefault("adoption", {}).setdefault(f"R{R}", {}).setdefault(k, {})[g] = {
                    int(r.d): round(r["mean"], 1) for _, r in gg.iterrows()}
    axes[0, 0].set_ylabel("Goodput (Mbit/s)")
    axes[1, 0].set_ylabel("Goodput (Mbit/s)")
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.0))
    suptitle(fig, "Partial adoption backfires: the network that enables OBSS/PD alone loses, its neighbor gains",
                 y=1.01, fontsize=13 * FS, fontweight="bold")
    fig.tight_layout()
    save(fig, "f11_adoption")


def fig_edge():
    df = load("edge")
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.3), sharey=True)
    tone = {"edge": "#e34948", "far": "#2a78d6"}
    lab = {"edge": "Client on the side facing the neighbor AP",
           "far": "Client on the side away from the neighbor AP"}
    for ax, R in zip(axes, [5, 10]):
        for pl in ["edge", "far"]:
            sub = df[(df.R == R) & (df.placement == pl)]
            g = paired_gain(sub, "wifi6", "sr-72", ["d"])
            ax.plot(g.d, g["mean"], color=tone[pl], marker="o", ms=5, mew=0, label=lab[pl])
            KEY.setdefault("edge_gain", {}).setdefault(f"R{R}", {})[pl] = {
                int(r.d): round(r["mean"], 1) for _, r in g.iterrows()}
        ax.axhline(0, color=INK2, lw=1)
        ax.set_title(f"One client per network, {R} m from its AP")
        ax.set_xlabel("AP-to-AP distance (m)")
        shade_regimes(ax)
    axes[0].set_ylabel("OBSS/PD -72 gain vs off (%)")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 0.0))
    suptitle(fig, "Client position decides the outcome: cell-edge clients facing the neighbor lose",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f12_edge_vs_far")


def fig_coexist():
    df = load("coexist")
    lab = {
        "wifi6_sr": ("Wi-Fi 6 + OBSS/PD next to Wi-Fi 6 + OBSS/PD", C["sr-72"]),
        "wifi6": ("Wi-Fi 6 next to Wi-Fi 6 (OBSS/PD off)", C["wifi6"]),
        "wifi6sr_vs_wifi5": ("Wi-Fi 6 next to legacy Wi-Fi 5 (OBSS/PD on = off, identical)", "#6250d6"),
        "wifi5": ("Wi-Fi 5 next to Wi-Fi 5", C["wifi5"]),
    }
    fig, axes = plt.subplots(2, 2, figsize=(12.5, 7.2), sharex=True)
    for c, R in enumerate([5, 10]):
        sub = df[(df.R == R) & (df.legacyDefer == 1)]
        for r, (g, ttl) in enumerate([("g1", "Network 1 (always Wi-Fi 6)"),
                                      ("g2", "Network 2 (Wi-Fi 6 or legacy Wi-Fi 5)")]):
            ax = axes[r, c]
            ss = summarize(sub, ["cfg", "d"], g)
            for k, (lb, colr) in lab.items():
                if k == "wifi5" and g == "g1":
                    continue
                q = ss[ss.cfg == k].sort_values("d")
                ax.plot(q.d, q["mean"], color=colr, marker="o", ms=4.5, mew=0, label=lb)
            ax.set_title(f"{ttl}\nclients within {R} m", fontsize=10.5 * FS)
            ax.set_ylim(bottom=0)
            shade_regimes(ax, label=False)
            if r == 1:
                ax.set_xlabel("AP-to-AP distance (m)")
        for k in lab:
            q = sub[sub.cfg == k]
            KEY.setdefault("coexist", {}).setdefault(f"R{R}", {})[k] = {
                int(dd): [round(q[q.d == dd].g1.mean(), 1), round(q[q.d == dd].g2.mean(), 1)]
                for dd in sorted(q.d.unique())}
        # model artifact: legacy deferral off
        art = df[(df.R == R) & (df.cfg == "wifi6sr_vs_wifi5_nodefer")]
        KEY.setdefault("coexist_nodefer", {})[f"R{R}"] = {
            int(dd): [round(art[art.d == dd].g1.mean(), 1), round(art[art.d == dd].g2.mean(), 1)]
            for dd in sorted(art.d.unique())}
    axes[0, 0].set_ylabel("Goodput (Mbit/s)")
    axes[1, 0].set_ylabel("Goodput (Mbit/s)")
    h, l = axes[1, 0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.0), fontsize=9.5 * FS)
    suptitle(fig, "Coexistence: legacy Wi-Fi 5 frames carry no BSS color, so OBSS/PD cannot reuse over them",
                 y=1.01, fontsize=13 * FS, fontweight="bold")
    fig.tight_layout()
    save(fig, "f13_coexistence")

    # model-artifact figure
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.2), sharey=True)
    for ax, R in zip(axes, [5, 10]):
        for cfgk, colr, lb in [("wifi6sr_vs_wifi5", "#6250d6", "Patched: legacy defers to Wi-Fi 6 frames"),
                               ("wifi6sr_vs_wifi5_nodefer", MUTED, "Stock ns-3.49: Wi-Fi 6 frames = noise")]:
            q = df[(df.R == R) & (df.cfg == cfgk)]
            for g, ls in [("g1", "-"), ("g2", "--")]:
                ss = summarize(q, ["d"], g)
                ax.plot(ss.d, ss["mean"], color=colr, ls=ls, marker="o", ms=4, mew=0,
                        label=f"{lb} - {'Wi-Fi 6 net' if g == 'g1' else 'Wi-Fi 5 net'}")
        ax.set_title(f"Clients within {R} m of their AP")
        ax.set_xlabel("AP-to-AP distance (m)")
        ax.set_ylim(bottom=0)
    axes[0].set_ylabel("Goodput (Mbit/s)")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 0.0), fontsize=9.5 * FS)
    suptitle(fig, "Simulator check: without our patch, ns-3 lets Wi-Fi 5 talk over Wi-Fi 6 frames",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f14_model_artifact")


def fig_clientdist():
    """Per-client OBSS/PD gain vs the client's own distance to its AP (random placements)."""
    df = load("distance")
    rows = []
    for _, r in df[df.key.isin(["wifi6", "sr-72"])].iterrows():
        for i, (b, gp, dOwn, dOther) in enumerate(r.sta):
            rows.append(dict(key=r.key, R=r.R, d=r.d, run=r.run, i=i, gp=gp, dOwn=dOwn))
    st = pd.DataFrame(rows)
    pv = st.pivot_table(index=["R", "d", "run", "i"], columns="key", values="gp").dropna().reset_index()
    pv = pv.merge(st[st.key == "wifi6"][["R", "d", "run", "i", "dOwn"]], on=["R", "d", "run", "i"])
    pv["rel"] = 100 * (pv["sr-72"] - pv["wifi6"]) / pv["wifi6"]
    pv = pv[(pv.d >= 25) & (pv.d <= 35)]
    edges = [0, 2, 3, 4, 5, 7, 10]
    labels = ["0-2", "2-3", "3-4", "4-5", "5-7", "7-10"]
    pv["band"] = pd.cut(pv.dOwn, edges, labels=labels)
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.3), sharey=True)
    for ax, R in zip(axes, [5, 10]):
        q = pv[pv.R == R].groupby("band", observed=True)["rel"].agg(["median", "count"])
        x = np.arange(len(q))
        cols = ["#2a78d6" if v >= 0 else "#e34948" for v in q["median"]]
        ax.bar(x, q["median"], color=cols, width=0.62, zorder=3)
        for xi, (v, n) in zip(x, zip(q["median"], q["count"])):
            ax.text(xi, v + (1.2 if v >= 0 else -1.2), f"{v:+.0f}%", ha="center",
                    va="bottom" if v >= 0 else "top", fontsize=10 * FS, color=INK)
            ax.text(xi, -36, f"n={n}", ha="center", fontsize=8.5 * FS, color=MUTED)
        ax.axhline(0, color=INK2, lw=1)
        ax.set_xticks(x, [f"{b} m" for b in q.index])
        ax.set_xlabel("Client's distance from its own AP")
        ax.set_title(f"Clients placed within {R} m of their AP")
        ax.grid(axis="x", visible=False)
        ax.set_ylim(-40, 40)
        KEY.setdefault("client_distance_gain", {})[f"R{R}"] = {
            str(b): [round(float(v), 1), int(n)] for b, v, n in zip(q.index, q["median"], q["count"])}
    axes[0].set_ylabel("Median per-client goodput change (%)")
    suptitle(fig, "OBSS/PD -72 dBm: the gain shrinks with every meter between client and AP (APs 25-35 m apart)",
                 y=1.02, fontsize=13 * FS, fontweight="bold")
    save(fig, "f06b_client_distance")


FIGS = {
    "linkbudget": fig_linkbudget, "distance": fig_distance, "threshold": fig_threshold,
    "load": fig_load, "fixedmcs": fig_fixedmcs, "adoption": fig_adoption, "edge": fig_edge,
    "coexist": fig_coexist, "clients": fig_clientdist,
}


def main():
    names = sys.argv[1:] or list(FIGS)
    kn = ROOT / "figures" / "key_numbers.json"
    if kn.exists():
        KEY.update(json.loads(kn.read_text()))
    for n in names:
        try:
            FIGS[n]()
        except FileNotFoundError as e:
            print("skip", n, "(no results yet)", e)
    if not SLIDES:
        kn.write_text(json.dumps(KEY, indent=1, default=str))


if __name__ == "__main__":
    main()
