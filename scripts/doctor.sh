#!/usr/bin/env bash
# Check that this machine can run bin/png2pptx: tools, fonts, environments, configuration, the SAM3 service
# and the Gemini key. Every line is one check; a failed one says what to do.
#
#   bash scripts/doctor.sh [-c CONFIG] [-d]   (default: svg-refine/configs/sam3.json)
#
#   -d  check only what bin/png2pptx-direct needs: no configuration, no SAM3 service
#
# Exit status 0 when every check passes.
set -uo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
CONFIG="$ROOT/svg-refine/configs/sam3.json"
DIRECT=0
while getopts "c:d" opt; do case "$opt" in c) CONFIG=$OPTARG ;; d) DIRECT=1 ;; *) exit 2 ;; esac; done
PY="$ROOT/svg-refine/.venv/bin/python"
failed=0
ok() { echo "[ ok ] $1"; }
bad() { echo "[FAIL] $1"; echo "       -> $2"; failed=$((failed + 1)); }

for tool in soffice pdftocairo fc-match ssh scp curl; do
  if command -v "$tool" > /dev/null; then ok "command $tool"; else bad "command $tool not found" "install the system packages (docs/DEPLOYMENT.md, step C1)"; fi
done

version=$(soffice --version 2> /dev/null | grep -oE '[0-9]+\.[0-9]+' | head -1)
case "$version" in
  24.*|25.*|26.*) ok "LibreOffice $version" ;;
  *) bad "LibreOffice ${version:-missing}; 24.2 or newer is needed" "use Ubuntu 24.04, or install LibreOffice 24.2+ (older versions draw gradients differently)" ;;
esac

for family in "Liberation Sans" "Liberation Serif" "Liberation Mono" "Noto Sans CJK SC" "Noto Serif CJK SC" "Comic Relief"; do
  found=$(fc-match --format='%{family}' "$family" 2> /dev/null)
  case "$found" in *"$family"*) ok "font $family" ;; *) bad "font $family not installed" "apt-get install fonts-liberation fonts-noto-cjk; Comic Relief comes with scripts/setup.sh" ;; esac
done

if "$PY" -c 'import svgrefine, cv2, cairosvg, vtracer, rapidocr_onnxruntime, requests' 2> /dev/null; then ok "environment svg-refine/.venv"; else bad "environment svg-refine/.venv is missing or incomplete" "bash scripts/setup.sh"; fi
if "$ROOT/svg-to-pptx/.venv/bin/python" -c 'import svgpptx, svg2ooxml' 2> /dev/null; then ok "environment svg-to-pptx/.venv"; else bad "environment svg-to-pptx/.venv is missing or incomplete" "bash scripts/setup.sh"; fi

# Only this one line of .env is read: the file may hold other services' entries that are not shell assignments.
if [ -z "${GEMINI_API_KEY:-}" ] && [ -f "$ROOT/.env" ]; then
  GEMINI_API_KEY=$(sed -n 's/^GEMINI_API_KEY=//p' "$ROOT/.env" | tail -1 | tr -d '"'"'"'\r')
fi
if [ -z "${GEMINI_API_KEY:-}" ]; then
  bad "GEMINI_API_KEY is not set" "export it, or write it into $ROOT/.env (see .env.example)"
else
  code=$(printf 'header = "x-goog-api-key: %s"\n' "$GEMINI_API_KEY" | curl -s -o /dev/null -m 30 -w '%{http_code}' -K - \
    "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1")
  if [ "$code" = 200 ]; then ok "Gemini key accepted (whether its project is paid shows on the first conversion)"; else bad "Gemini API answered HTTP $code" "check the key, and that this machine reaches generativelanguage.googleapis.com"; fi
fi

if [ "$DIRECT" = 1 ]; then
  if [ "$failed" -gt 0 ]; then echo "$failed check(s) failed"; exit 1; fi
  echo "all checks passed"; exit 0
fi

if [ ! -f "$CONFIG" ]; then
  bad "no configuration at $CONFIG" "cp svg-refine/configs/sam3.example.json svg-refine/configs/sam3.json and fill in the service"
  echo "$failed check(s) failed"; exit 1
fi
if grep -q 'USER@HOST\|/PATH/ON/SERVER\|:PORT' "$CONFIG"; then
  bad "configuration still holds placeholders" "fill in ssh_target, ssh_port, remote_dir and url in both segmenter.params and photos.params"
  echo "$failed check(s) failed"; exit 1
fi
ok "configuration $CONFIG"

read -r TARGET PORT RDIR URL < <("$PY" -c 'import json, sys; p = json.load(open(sys.argv[1]))["segmenter"]["params"]; print(p["ssh_target"], p["ssh_port"], p["remote_dir"], p["url"])' "$CONFIG")
if ssh -o BatchMode=yes -o ConnectTimeout=15 -p "$PORT" "$TARGET" true 2> /dev/null; then
  ok "ssh to $TARGET without a password"
  if ssh -o BatchMode=yes -p "$PORT" "$TARGET" "mkdir -p '$RDIR' && test -w '$RDIR'" 2> /dev/null; then ok "remote directory $RDIR is writable"; else bad "remote directory $RDIR cannot be written" "create it on the GPU machine and make it writable for the ssh user"; fi
  health=$(ssh -o BatchMode=yes -p "$PORT" "$TARGET" "curl -s --noproxy '*' -m 10 '$URL/health'" 2> /dev/null)
  case "$health" in
    *'"phase": "ready"'*|*'"phase": "busy"'*) ok "SAM3 service at $URL answers" ;;
    *) bad "SAM3 service at $URL does not answer as ready" "start it on the GPU machine (sam3-service/start.sh) and wait one to two minutes" ;;
  esac
  for section in segmenter photos; do
    work=$(mktemp -d)
    if (cd "$ROOT/svg-refine" && "$PY" - "$CONFIG" "$section" "$ROOT/examples/sample.png" "$work" > "$work/log" 2>&1 <<'PYEOF'
import sys
from pathlib import Path
from svgrefine.config import load
from svgrefine.segment import segmenter
cfg = load(Path(sys.argv[1]))
part = getattr(cfg, sys.argv[2])
assert segmenter(part.kind)(part.params, Path(sys.argv[3]), Path(sys.argv[4]) / "masks") is not None
PYEOF
    ); then ok "a segmentation request with the weights of '$section' succeeds"; else bad "a segmentation request with the weights of '$section' fails: $(tail -1 "$work/log" | cut -c1-200)" "for 'photos' the service must be started with the released weights (SAM3_ORIGINAL)"; fi
    rm -rf "$work"
  done
else
  bad "ssh to $TARGET (port $PORT) needs a password or fails" "install this machine's public key on the GPU machine (ssh-copy-id -p $PORT $TARGET)"
fi

if [ "$failed" -gt 0 ]; then echo "$failed check(s) failed"; exit 1; fi
echo "all checks passed"
