#!/usr/bin/env bash
# Run the installed SAM3 service in the foreground (for systemd, supervisor or a container to keep).
#
#   bash sam3-service/start.sh TARGET_DIR [PORT]
#
# TARGET_DIR is the directory given to install.sh; PORT defaults to 18103. Ready after one to two minutes:
#   curl -s http://127.0.0.1:PORT/health     ->  "phase": "ready"
set -euo pipefail
if [ "$#" -lt 1 ]; then sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; fi
TARGET=$(realpath "$1")
[ -f "$TARGET/service.env" ] || { echo "$TARGET is not installed (run install.sh)" >&2; exit 1; }
set -a; . "$TARGET/service.env"; set +a
export PNG2PPTX_SAM_PORT="${2:-18103}"
# The service wants a run directory of its own that does not exist yet.
exec bash "$TARGET/repo/deploy/standalone/start_sam.sh" "$TARGET/runs/sam_$(date +%Y%m%d_%H%M%S)"
