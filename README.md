# Wi-Fi 5 vs Wi-Fi 6 Simulator Comparison

**Kunal Elchipuram and Vishwesh Krishna Hariharakrishnan**

CS 268 Wireless Mobile Networking, San José State University

An ns-3.49 simulation comparing Wi-Fi 5 (802.11ac), Wi-Fi 6 (802.11ax),
and Wi-Fi 6 with OBSS/PD spatial reuse in two co-channel wireless networks.
The experiments vary AP spacing, client radius, offered load, OBSS/PD threshold,
rate control, partial adoption, and Wi-Fi 5/6 coexistence.

## Setup

Requires Python 3, a C++ compiler, `curl`, `tar`, `bzip2`, and `patch`.
On macOS, install Xcode Command Line Tools for the compiler.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
scripts/setup_ns3.sh
```

The setup script downloads and verifies ns-3.49, applies the included patch,
copies the simulation scenario into its scratch directory, and builds it.
It refuses to overwrite an existing `ns-3.49/` directory.

## Run the demo

```bash
python experiments/demo.py --d 30 --R 5
python experiments/demo.py --d 30 --R 10
```

The demo prints throughput, MCS, MPDU failure ratio, and spatial-reuse resets
for Wi-Fi 5, Wi-Fi 6, and Wi-Fi 6 with OBSS/PD.

## Run experiments and analysis

```bash
python experiments/run_experiments.py --list
python experiments/run_experiments.py distance threshold load fixedmcs adoption edge coexist -j 7
python analysis/make_figures.py
```

The runner creates `results/` and saves resumable JSONL output.
Analysis reads those results and creates charts and summary numbers in `figures/`.
Run all experiment groups before generating the complete figure set.
Generated outputs are ignored by Git.

## Source files

| Path | Purpose |
| --- | --- |
| `experiments/sr-study.cc` | ns-3 simulation scenario |
| `experiments/demo.py` | Side-by-side comparison for one scenario |
| `experiments/run_experiments.py` | Parallel, resumable experiment sweeps |
| `analysis/make_figures.py` | Charts and summary statistics |
| `scripts/setup_ns3.sh` | Download, patch, and build ns-3.49 |
| `patches/ns-3.49-wifi-legacy-defer-to-he-ppdu.patch` | Opt-in legacy PHY deferral fix |
| `requirements.txt` | Python analysis dependencies and build tools |

## Model notes

The default scenario uses two BSSs sharing a 20 MHz channel at 5 GHz, with four
clients per BSS, log-distance propagation, downlink UDP traffic, and Minstrel-HT
rate control. OBSS/PD uses ns-3's `ConstantObssPdAlgorithm`.

The included patch adds an opt-in `WifiPhy::DeferToUnsupportedPpdu` attribute
so legacy Wi-Fi 5 devices can defer to unsupported Wi-Fi 6 transmissions above
CCA sensitivity. The coexistence sweep compares patched and stock behavior.
The runner detects stalled BlockAck windows and retries with fresh MAC randomness
on the same topology, recording retry counts in its output.

## Licensing

No repository-wide license has been selected. The scenario derives from ns-3's
`wifi-spatial-reuse.cc`, and the patch modifies ns-3 source; these files derive
from GPL-2.0-only code. The ns-3 dependency is downloaded during setup.
