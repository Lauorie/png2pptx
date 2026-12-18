#!/usr/bin/env bash
# Install the SAM3 service on the GPU machine: code, patch, both checkpoints, Python environment.
#
#   bash sam3-service/install.sh TARGET_DIR
#
# Both checkpoints come from https://huggingface.co/Laurie/Sams and are checked against their SHA-256.
# Set SAM3_ORIGINAL=/path/to/sam3.pt to use a copy of the released checkpoint that is already on the machine.
# Safe to run again: finished steps are skipped, downloads are resumed.
# Needs: git, curl, sha256sum, uv, an NVIDIA GPU with its driver. About 20 GB under TARGET_DIR.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_URL="${PNG2PPTX_SAM_REPO:-https://github.com/Lauorie/png2pptx-20261123.git}"
COMMIT=7d36dd3
WEIGHTS_URL="${PNG2PPTX_SAM_WEIGHTS_URL:-https://huggingface.co/Laurie/Sams/resolve/main}"
FINETUNED_SHA=a9dc4a2a9752165feac412f961c6fa6e017f60fb8f178621d9caba93aa0276ed
ORIGINAL_SHA=9999e2341ceef5e136daa386eecb55cb414446a00ac2b55eb2dfd2f7c3cf8c9e

if [ "$#" -ne 1 ]; then sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; fi
TARGET=$(realpath -m "$1")
for tool in git curl sha256sum uv nvidia-smi; do
  command -v "$tool" > /dev/null || { echo "missing on PATH: $tool" >&2; exit 1; }
done
# Fetch URL to FILE unless FILE already has the SHA-256 wanted; fail when it has not afterwards.
fetch() {
  local url=$1 file=$2 sha=$3
  if ! echo "$sha  $file" | sha256sum --check --status 2> /dev/null; then
    curl -fL -C - --retry 5 -o "$file" "$url"
    echo "$sha  $file" | sha256sum --check --quiet
  fi
}

echo "[1/5] released weights sam3.pt (3.3 GB)"
mkdir -p "$TARGET/weights"
SAM3_ORIGINAL=$(realpath -m "${SAM3_ORIGINAL:-$TARGET/weights/sam3.pt}")
fetch "$WEIGHTS_URL/sam3.pt" "$SAM3_ORIGINAL" "$ORIGINAL_SHA"

echo "[2/5] service code at $COMMIT with the patch"
[ -d "$TARGET/repo/.git" ] || git clone -q "$REPO_URL" "$TARGET/repo"
cd "$TARGET/repo"
git checkout -q "$COMMIT"
if ! git apply --reverse --check "$HERE/sam3-service.patch" 2> /dev/null; then git apply "$HERE/sam3-service.patch"; fi

echo "[3/5] fine-tuned weights (10 GB)"
mkdir -p weights/sam3_best_epoch7
curl -fsSL -o weights/sam3_best_epoch7/best.json "$WEIGHTS_URL/sam3_best_epoch7/best.json"
fetch "$WEIGHTS_URL/sam3_best_epoch7/best.pt" weights/sam3_best_epoch7/best.pt "$FINETUNED_SHA"

echo "[4/5] Python environment (5 GB)"
uv python install 3.12
PNG2PPTX_SKIP_SENSENOVA=1 PNG2PPTX_BASE_PYTHON=$(uv python find 3.12) bash deploy/standalone/setup_gpu_envs.sh "$TARGET/envs"

echo "[5/5] writing $TARGET/service.env"
printf 'PNG2PPTX_SAM_PYTHON=%s\nPNG2PPTX_SAM_ORIGINAL=%s\n' "$TARGET/envs/sam3/bin/python" "$SAM3_ORIGINAL" > "$TARGET/service.env"
echo "installed. Start with: bash $HERE/start.sh $TARGET"
