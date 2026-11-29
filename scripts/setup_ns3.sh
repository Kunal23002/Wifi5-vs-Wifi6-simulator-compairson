#!/usr/bin/env bash
# Set up the ns-3.49 simulator used by this study.
#
#   1. downloads the official ns-3.49 release tarball from nsnam.org
#      (into the repository root; reused if already there),
#   2. checks its SHA-256 and extracts it to ./ns-3.49/,
#   3. applies patches/ns-3.49-wifi-legacy-defer-to-he-ppdu.patch,
#   4. copies the scenario experiments/sr-study.cc to ns-3.49/scratch/,
#   5. configures and builds ns-3 (optimized, only the modules we need).
#
# Usage (from anywhere, with the project venv active so cmake and ninja are on PATH):
#   source .venv/bin/activate
#   scripts/setup_ns3.sh             # full setup + build (~3 min on an Apple M1)
#   scripts/setup_ns3.sh --no-build  # stop after patching (skip configure/build)
#
# The script refuses to touch an existing ns-3.49/ directory.
set -euo pipefail

NS3_VERSION="3.49"
NS3_DIR="ns-${NS3_VERSION}"
TARBALL="${NS3_DIR}.tar.bz2"
URL="https://www.nsnam.org/releases/${TARBALL}"
SHA256="81c9eb0839d2b527e9cc01db7eb0a521d8fc6a520ebb23d17f3a5c96e47b4d68"

PATCH_FILE="patches/ns-3.49-wifi-legacy-defer-to-he-ppdu.patch"
SCENARIO="experiments/sr-study.cc"
MODULES="wifi;applications;internet;mobility;flow-monitor;propagation;spectrum"

BUILD=1
case "${1:-}" in
    "") ;;
    --no-build) BUILD=0 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "error: unknown option '$1' (try --help)" >&2; exit 2 ;;
esac

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

die() { echo "error: $*" >&2; exit 1; }

if [ -e "$NS3_DIR" ]; then
    die "$REPO_ROOT/$NS3_DIR already exists; refusing to overwrite it. Remove or rename it to start fresh."
fi
[ -f "$PATCH_FILE" ] || die "missing $PATCH_FILE"
[ -f "$SCENARIO" ] || die "missing $SCENARIO"

need=(curl tar bzip2 patch)
if [ "$BUILD" -eq 1 ]; then
    need+=(python3 cmake ninja)
fi
for tool in "${need[@]}"; do
    command -v "$tool" >/dev/null 2>&1 || {
        hint=""
        case "$tool" in cmake|ninja) hint=" (activate the venv: source .venv/bin/activate && pip install -r requirements.txt)" ;; esac
        die "'$tool' not found on PATH$hint"
    }
done
if [ "$BUILD" -eq 1 ] && ! command -v c++ >/dev/null 2>&1 && ! command -v g++ >/dev/null 2>&1 \
    && ! command -v clang++ >/dev/null 2>&1; then
    die "no C++ compiler found (install Xcode Command Line Tools on macOS, or g++/clang++ on Linux)"
fi

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        shasum -a 256 "$1" | awk '{print $1}'
    fi
}

# 1. Download (or reuse) the release tarball.
if [ -f "$TARBALL" ]; then
    echo "==> Reusing existing $TARBALL"
else
    echo "==> Downloading $URL"
    curl -fL --retry 3 -o "$TARBALL.part" "$URL"
    mv "$TARBALL.part" "$TARBALL"
fi

# 2. Verify and extract into a staging directory, so a failure never leaves a half-made ns-3.49/.
actual="$(sha256_of "$TARBALL")"
if [ "$actual" != "$SHA256" ]; then
    die "SHA-256 mismatch for $TARBALL (expected $SHA256, got $actual). Delete it and re-run."
fi
echo "==> SHA-256 OK"

STAGE="$(mktemp -d "$REPO_ROOT/.ns3-setup.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT

echo "==> Extracting $TARBALL"
tar -xjf "$TARBALL" -C "$STAGE"
[ -f "$STAGE/$NS3_DIR/VERSION" ] || die "unexpected tarball layout (no $NS3_DIR/VERSION)"

# 3. Apply our one ns-3 model change (opt-in WifiPhy::DeferToUnsupportedPpdu attribute).
echo "==> Applying $PATCH_FILE"
(
    cd "$STAGE/$NS3_DIR"
    patch -p1 --forward --batch --dry-run < "$REPO_ROOT/$PATCH_FILE" >/dev/null \
        || die "patch does not apply cleanly to the ns-$NS3_VERSION release"
    patch -p1 --forward --batch < "$REPO_ROOT/$PATCH_FILE"
)

# 4. Add the study scenario.
echo "==> Copying $SCENARIO to $NS3_DIR/scratch/"
cp "$SCENARIO" "$STAGE/$NS3_DIR/scratch/sr-study.cc"

mv "$STAGE/$NS3_DIR" "$REPO_ROOT/$NS3_DIR"
echo "==> ns-$NS3_VERSION source ready in $REPO_ROOT/$NS3_DIR"

if [ "$BUILD" -eq 0 ]; then
    echo "==> --no-build given; skipping configure and build."
    exit 0
fi

# 5. Configure and build (same flags as used for the study).
cd "$REPO_ROOT/$NS3_DIR"
echo "==> Configuring ns-3"
./ns3 configure -G Ninja -d optimized --enable-examples --disable-tests \
    --disable-python-bindings \
    --enable-modules="$MODULES"
echo "==> Building ns-3 (takes a few minutes)"
./ns3 build

BIN="build/scratch/ns${NS3_VERSION}-sr-study-optimized"
[ -x "$BIN" ] || die "build finished but $NS3_DIR/$BIN was not found"
echo "==> Done: $REPO_ROOT/$NS3_DIR/$BIN"
echo "    Try: python experiments/demo.py --d 30 --R 5"
