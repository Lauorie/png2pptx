# Threshold change log

`thresholds.toml` is frozen. It changes only by the user's written decision. Every change
appends one entry here with: date, who decided, why, and the values before and after
(plus the new digest from `thresholds_digest`).

| Date | Who | Why | Before / after | Digest |
|------|-----|-----|----------------|--------|
| 2026-12-11 | user | Confirmed and froze the initial values | none / initial values (`frozen = true`) | cae04f72d97b |
| 2026-12-11 | user | "边缘召回率门槛加上"：合成线条图丢掉右半张时全图 SSIM 0.96、最差分块 0.75，已冻结的两道 SSIM 门槛都拦不住，边缘召回率约 0.5（见 tests/acceptance/test_metrics.py）。只新增、不放宽任何已有门槛。 | `[ssim]` 无 `edge_recall_min` / `edge_recall_min = 0.90`（每张图） | f7ef86c5fd7f |
