#!/usr/bin/env bash
# Build both Python environments and install the handwriting font. Run from anywhere; safe to run again.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
FONT_URL="${PNG2PPTX_FONT_URL:-https://github.com/google/fonts/raw/main/ofl/comicrelief}"
FONT_DIR="$HOME/.local/share/fonts/comicrelief"

missing=()
for tool in uv soffice pdftocairo fc-match fc-cache ssh scp curl; do
  command -v "$tool" > /dev/null || missing+=("$tool")
done
if [ "${#missing[@]}" -gt 0 ]; then
  echo "missing on PATH: ${missing[*]} (see README, section 2)" >&2
  exit 1
fi

uv venv --allow-existing --python 3.12 "$ROOT/svg-refine/.venv"
uv pip install -p "$ROOT/svg-refine/.venv/bin/python" -r "$ROOT/svg-refine/requirements.lock.txt" \
  -r "$ROOT/png2svg/requirements.txt" -e "$ROOT/svg-refine"

uv venv --allow-existing --python 3.13 "$ROOT/svg-to-pptx/.venv"
uv pip install -p "$ROOT/svg-to-pptx/.venv/bin/python" -r "$ROOT/svg-to-pptx/requirements.lock" -e "$ROOT/svg-to-pptx"

mkdir -p "$FONT_DIR"
for face in Regular Bold; do
  [ -s "$FONT_DIR/ComicRelief-$face.ttf" ] || curl -fL --retry 3 -o "$FONT_DIR/ComicRelief-$face.ttf" "$FONT_URL/ComicRelief-$face.ttf"
done
fc-cache -f "$FONT_DIR"

for family in "Liberation Sans" "Liberation Serif" "Liberation Mono" "Noto Sans CJK SC" "Noto Serif CJK SC" "Comic Relief"; do
  found=$(fc-match --format='%{family}' "$family")
  case "$found" in *"$family"*) ;; *) echo "font family not installed: $family (fc-match gives $found)" >&2; exit 1 ;; esac
done
echo "setup done"
