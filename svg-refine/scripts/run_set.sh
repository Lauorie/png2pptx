#!/bin/bash
# run_set.sh RUN_DIR CONFIG [NAME...] : refine the named (default: every) padded image of RUN_DIR, convert,
# and score every converted deck against the baseline.
# RUN_DIR layout: padded/NAME.png + NAME.pad.json, model/svg/NAME.svg, pptx_baseline/pptx/NAME.pptx (svgpptx as is).
set -euo pipefail
R=$(realpath "$1"); CONFIG=$(realpath "$2")
HERE=$(cd "$(dirname "$0")/.." && pwd)
ROOT=$(cd "$HERE/.." && pwd)
CAP="$ROOT/svg-to-pptx/bin/capped"
shift 2
NAMES=${*:-$(ls "$R"/padded/*.png | xargs -n1 basename | sed 's/\.png$//')}
cd "$HERE"
nice -n 10 ionice -c2 -n7 "$CAP" -m 8G .venv/bin/python -m svgrefine.pipeline "$R" $NAMES --config "$CONFIG"
SVGS=(); for n in $NAMES; do SVGS+=("$R/refined/$n/$n.svg"); done
# The converter as the refiner's last check ran it: interpreter and settings from the config.
read -r PY COST MARKUP RAISE < <(python3 -c 'import json, sys; c = json.load(open(sys.argv[1]))["converter"]; print(c["python"], c["max_path_cost"], c["max_markup_bytes"], c["text_raise_em"])' "$CONFIG")
case "$PY" in /*) ;; *) PY="$HERE/$PY" ;; esac
nice -n 10 "$CAP" -m 6G "$PY" -I src/svgrefine/convert.py "$R/pptx" "${SVGS[@]}" \
  --max-path-cost "$COST" --max-markup-bytes "$MARKUP" --text-raise-em "$RAISE" >> "$R/convert.log"
nice -n 10 "$CAP" -m 6G .venv/bin/python -m svgrefine.evaluate "$R" --config "$CONFIG" \
  --variant "baseline=$R/pptx_baseline/pptx" --variant "refined=$R/pptx"
