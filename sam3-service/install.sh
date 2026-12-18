#!/usr/bin/env bash
# Install the SAM3 service on the GPU machine: code, patch, fine-tuned weights, Python environment.
#
#   SAM3_ORIGINAL=/path/to/sam3.pt bash sam3-service/install.sh TARGET_DIR
#
# SAM3_ORIGINAL is the released checkpoint sam3.pt of facebook/sam3 on Hugging Face (access has to be requested
# there, so this script cannot fetch it). Everything else is downloaded. Safe to run again: finished steps are skipped.
# Needs: git, curl, sha256sum, uv, an NVIDIA GPU with its driver. About 16 GB under TARGET_DIR.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_URL="${PNG2PPTX_SAM_REPO:-https://github.com/Lauorie/png2pptx-20261123.git}"
COMMIT=7d36dd3
WEIGHTS_URL="${PNG2PPTX_SAM_WEIGHTS_URL:-https://huggingface.co/Laurie/png2pptx-20261123/resolve/main/sam3_best_epoch7}"
FINETUNED_SHA=a9dc4a2a9752165feac412f961c6fa6e017f60fb8f178621d9caba93aa0276ed
ORIGINAL_SHA=9999e2341ceef5e136daa386eecb55cb414446a00ac2b55eb2dfd2f7c3cf8c9e

if [ "$#" -ne 1 ]; then sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; fi
TARGET=$(realpath -m "$1")
for tool in git curl sha256sum uv nvidia-smi; do
  command -v "$tool" > /dev/null || { echo "missing on PATH: $tool" >&2; exit 1; }
done
: "${SAM3_ORIGINAL:?set SAM3_ORIGINAL to the path of sam3.pt (see docs/DEPLOYMENT.md, step G2)}"
SAM3_ORIGINAL=$(realpath "$SAM3_ORIGINAL")
[ -f "$SAM3_ORIGINAL" ] || { echo "no file at $SAM3_ORIGINAL" >&2; exit 1; }

echo "[1/5] checking $SAM3_ORIGINAL"
echo "$ORIGINAL_SHA  $SAM3_ORIGINAL" | sha256sum --check --quiet

echo "[2/5] service code at $COMMIT with the patch"
mkdir -p "$TARGET"
[ -d "$TARGET/repo/.git" ] || git clone -q "$REPO_URL" "$TARGET/repo"
cd "$TARGET/repo"
git checkout -q "$COMMIT"
if ! git apply --reverse --check "$HERE/sam3-service.patch" 2> /dev/null; then git apply "$HERE/sam3-service.patch"; fi

echo "[3/5] fine-tuned weights (10 GB)"
mkdir -p weights/sam3_best_epoch7
curl -fsSL -o weights/sam3_best_epoch7/best.json "$WEIGHTS_URL/best.json"
if ! echo "$FINETUNED_SHA  weights/sam3_best_epoch7/best.pt" | sha256sum --check --status 2> /dev/null; then
  curl -fL -C - --retry 5 -o weights/sam3_best_epoch7/best.pt "$WEIGHTS_URL/best.pt"
  echo "$FINETUNED_SHA  weights/sam3_best_epoch7/best.pt" | sha256sum --check --quiet
fi

echo "[4/5] Python environment (5 GB)"
uv python install 3.12
PNG2PPTX_SKIP_SENSENOVA=1 PNG2PPTX_BASE_PYTHON=$(uv python find 3.12) bash deploy/standalone/setup_gpu_envs.sh "$TARGET/envs"

echo "[5/5] writing $TARGET/service.env"
printf 'PNG2PPTX_SAM_PYTHON=%s\nPNG2PPTX_SAM_ORIGINAL=%s\n' "$TARGET/envs/sam3/bin/python" "$SAM3_ORIGINAL" > "$TARGET/service.env"
echo "installed. Start with: bash $HERE/start.sh $TARGET"
