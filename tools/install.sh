#!/usr/bin/env bash
# Install the pinned comparator backend into .tools/ (gitignored).
# Usage: tools/install.sh [go|landrun|comparator|nanoda]...   (default: all)
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
source "$ROOT/tools/versions.env"
TOOLS="$ROOT/.tools"
SRC="$TOOLS/src"
BIN="$TOOLS/bin"
mkdir -p "$SRC" "$BIN"

# Lean toolchain the tools are built with: the archive's own (= FC's).
LEAN_TOOLCHAIN=$(cat "$ROOT/lean-toolchain")

checkout() { # repo rev dir
  local repo=$1 rev=$2 dir=$3
  if [ ! -d "$dir/.git" ]; then
    git init -q "$dir"
    git -C "$dir" remote add origin "$repo"
  fi
  git -C "$dir" fetch -q --depth 1 origin "$rev"
  git -C "$dir" checkout -q --detach FETCH_HEAD
  [ "$(git -C "$dir" rev-parse HEAD)" = "$rev" ] || { echo "rev mismatch in $dir" >&2; exit 1; }
}

install_go() {
  local tarball="$TOOLS/$GO_VERSION.linux-amd64.tar.gz"
  if [ ! -x "$TOOLS/go/bin/go" ] || [ "$("$TOOLS/go/bin/go" env GOVERSION)" != "$GO_VERSION" ]; then
    curl -fsSL -o "$tarball" "https://go.dev/dl/$GO_VERSION.linux-amd64.tar.gz"
    echo "$GO_SHA256  $tarball" | sha256sum -c --quiet -
    rm -rf "$TOOLS/go"
    tar -C "$TOOLS" -xzf "$tarball"
    rm -f "$tarball"
  fi
  echo "go: $("$TOOLS/go/bin/go" env GOVERSION)"
}

install_landrun() {
  checkout "$LANDRUN_REPO" "$LANDRUN_REV" "$SRC/landrun"
  (cd "$SRC/landrun" && GOTOOLCHAIN=local GOFLAGS=-mod=readonly \
    "$TOOLS/go/bin/go" build -trimpath -o "$BIN/landrun" ./cmd/landrun)
  echo "landrun: $LANDRUN_REV"
}

install_comparator() {
  checkout "$COMPARATOR_REPO" "$COMPARATOR_REV" "$SRC/comparator"
  # The v4.33.0 tag targets Lean v4.33.0; build it with the archive's toolchain instead,
  # since the export format has to match the compiler that produced the .oleans.
  echo "$LEAN_TOOLCHAIN" > "$SRC/comparator/lean-toolchain"
  (cd "$SRC/comparator" && lake build comparator lean4export)
  local pinned
  pinned=$(git -C "$SRC/comparator/.lake/packages/lean4export" rev-parse HEAD)
  [ "$pinned" = "$LEAN4EXPORT_REV" ] || { echo "lean4export rev $pinned != $LEAN4EXPORT_REV" >&2; exit 1; }
  ln -sf "$SRC/comparator/.lake/build/bin/comparator" "$BIN/comparator"
  ln -sf "$SRC/comparator/.lake/packages/lean4export/.lake/build/bin/lean4export" "$BIN/lean4export"
  echo "comparator: $COMPARATOR_REV, lean4export: $LEAN4EXPORT_REV, built with $LEAN_TOOLCHAIN"
}

install_nanoda() {
  checkout "$NANODA_REPO" "$NANODA_REV" "$SRC/nanoda"
  (cd "$SRC/nanoda" && cargo build --release --locked)
  ln -sf "$SRC/nanoda/target/release/nanoda_bin" "$BIN/nanoda_bin"
  echo "nanoda: $NANODA_REV"
}

targets=("$@")
[ ${#targets[@]} -gt 0 ] || targets=(go landrun comparator nanoda)
for t in "${targets[@]}"; do "install_$t"; done
