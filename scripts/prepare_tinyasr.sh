#!/usr/bin/env bash
# Build the TinyASR engine (GPL-3.0-or-later) from a pinned upstream commit into
# vendor/tinyasr/ (ignored by git). Requires git and a Rust toolchain (1.85+).
# Model files are not fetched here: the app downloads them when they are needed.
set -euo pipefail

TINYASR_COMMIT="39021c5372df3d311c9968583c60331e03ab097b"
TINYASR_REPO="https://github.com/dkaraush/tinyasr"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENDOR_DIR="$ROOT_DIR/vendor/tinyasr"

if [[ -f "$VENDOR_DIR/libtinyasr.dylib" && -f "$VENDOR_DIR/LICENSE" \
      && "$(cat "$VENDOR_DIR/COMMIT" 2>/dev/null)" == "$TINYASR_COMMIT" ]]; then
    echo "  ✓ TinyASR ${TINYASR_COMMIT:0:7} already prepared"
    exit 0
fi

if ! command -v cargo >/dev/null; then
    echo "TinyASR needs a Rust toolchain (https://rustup.rs)." >&2
    exit 1
fi

echo "▸ Building TinyASR ${TINYASR_COMMIT:0:7}..."
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# The upstream repository also stores every model file; fetch only the sources.
git init --quiet "$TMP_DIR/src"
cd "$TMP_DIR/src"
git remote add origin "$TINYASR_REPO"
git sparse-checkout set --no-cone /src/ /include/ /Cargo.toml /README.md /LICENSE
git fetch --quiet --depth 1 --filter=blob:none origin "$TINYASR_COMMIT"
git checkout --quiet FETCH_HEAD

MACOSX_DEPLOYMENT_TARGET=13.0 cargo rustc --quiet --release --lib \
    --features c-api --crate-type cdylib --target aarch64-apple-darwin \
    --target-dir "$TMP_DIR/target" -- \
    -C link-arg=-Wl,-install_name,@rpath/libtinyasr.dylib

mkdir -p "$VENDOR_DIR"
cp "$TMP_DIR/target/aarch64-apple-darwin/release/libtinyasr.dylib" "$VENDOR_DIR/"
cp LICENSE "$VENDOR_DIR/LICENSE"
echo "$TINYASR_COMMIT" > "$VENDOR_DIR/COMMIT"

echo "  ✓ TinyASR prepared at $VENDOR_DIR"
