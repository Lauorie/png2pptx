# 直接转换模式

`bin/png2pptx-direct` 把模型输出的分层 SVG 直接转成 PPTX，不经过精修，不需要 GPU 机和 SAM3 服务。

```mermaid
flowchart LR
    A[图片] --> B[补边] --> C[出图<br/>分层提示词] --> E[转换] --> F[PPTX]
    C -. HTTPS .-> G[(Gemini API)]
```

| 步骤 | 作用 |
| --- | --- |
| 补边 | 把图补到模型支持的宽高比 |
| 出图 | Gemini 按 `png2svg/prompts/layered.txt` 的提示词把图片画成分层 SVG：每个插画对象是一张透明底的位图，文字是文本元素 |
| 转换 | SVG 转成 PPTX：位图成为图片对象，文字成为文本框 |

## 部署

只需要 CPU 机。按 [DEPLOYMENT.md](DEPLOYMENT.md) 的 C1、C2、C3 三步完成（系统软件、Python 环境、Gemini key），跳过第一部分（GPU 机）和 C4、C5。

| 项目 | 要求 |
| --- | --- |
| 机器 | Ubuntu 24.04，2 核 4 GiB 起；磁盘 5 GB |
| 网络 | 能访问 Google Gemini API、GitHub、PyPI |
| Gemini API key | 付费项目的 key |

自检与试运行：

```bash
bash scripts/doctor.sh -d
bin/png2pptx-direct /tmp/png2pptx-direct-smoke examples/sample.png
```

成功标志：自检最后一行是 `all checks passed`；试运行最后一行是 `1 of 1 converted: /tmp/png2pptx-direct-smoke/pptx`。

## 调用方式

```bash
bin/png2pptx-direct [-j 并行数] [-p 提示词文件] 输出目录 图片...
```

| 项目 | 说明 |
| --- | --- |
| 输入 | png / jpg / webp 文件，文件名（不含扩展名）作为结果名，一次调用内不能重名 |
| 输出 | `输出目录/pptx/NAME.pptx` |
| 退出码 | 0：全部成功；1：有图片失败，失败的名称打印在标准错误；2：参数错误或缺少 key |
| `-j` | 同时发给模型的图片数，默认 4 |
| `-p` | 提示词文件，默认 `png2svg/prompts/layered.txt` |
| 重试 | 用同一个输出目录再次调用，已有 SVG 或 PPTX 的图片不重做 |

系统没有常驻的 HTTP 接口。业务后端把脚本作为离线任务调用：把上传的图片存成文件，为每个任务分配一个输出目录，调用后按退出码取结果文件。同一个输出目录不能被两个调用同时使用。

`输出目录` 的结构：

| 路径 | 内容 |
| --- | --- |
| `padded/NAME.png`、`padded/NAME.pad.json` | 补边后的图片和补边记录 |
| `model/svg/NAME.svg` | 模型输出的 SVG，单个文件可超过 100 MB |
| `model/records.jsonl` | 每次模型调用的耗时、尝试次数、token 用量 |
| `pptx/NAME.pptx` | 结果 |
| `logs/` | `pad.log`、`model.log`、`model_plain.log`、`convert.log`、`fallback.txt` |

中间文件体积大，取走 PPTX 后应删除输出目录。

## 回退

模型对部分图片在分层提示词下不返回 SVG（重试 3 次后仍然没有）。脚本对这些图片改用模型的默认提示词再请求一轮，成功的图片名记在 `logs/fallback.txt`。默认提示词的输出通常把插画合成一张或少数几张位图，对象不分层。

## 耗时与资源

| 项目 | 实测（17 张图） |
| --- | --- |
| 出图 | 单张 75–420 秒；需要重试时按次数累加，单次请求超时 600 秒 |
| 转换 | 单张 5–20 秒 |
| 模型输出 token | 单张 2 万–5.5 万 |
| 转换内存峰值 | 0.75 GiB（111 MB 的 SVG）；脚本的上限是 4 GiB |
| PPTX 大小 | 14 KB–46 MB |

在有 systemd 用户会话的机器上，出图和转换各在自己的内存上限内运行。容器里通常没有 systemd 用户会话，此时不设上限，用容器的内存限制兜底，4 GiB 即可。

## 输出的性质

17 张图（论文示意图、流程图）的实测情况：

| 项目 | 情况 |
| --- | --- |
| 文字 | 全部是文本框。字体是模型选的 Inter、Roboto、Lato、Plus Jakarta Sans 等，Office 和 WPS 不自带，打开时被替换成本机字体；字号和位置与原图有偏差 |
| 图片对象 | 每张 0–12 张。17 张图中 7 张含有铺满整页的图片，在 PowerPoint 或 WPS 里点击时先选中的是整页图片 |
| 内容 | 位图由模型重新生成，部分对象与原图不同（形状、颜色、多出或缺少的细节） |
| 幅面 | 与补边后的图片一致，比原图多出补上的边 |
| 模型失败 | 17 张中 1 张在分层提示词下始终不返回 SVG，由回退得到结果；1 张第 2 次请求才成功 |

需要“没有整页图片、内容与原图一致、字体为 Office 自带字体”的输出时使用 `bin/png2pptx`（经过精修，需要 GPU 机）。

## 排查

| 现象 | 看哪里 | 常见原因 |
| --- | --- | --- |
| `GEMINI_API_KEY is not set` | — | 没有 `.env`，或运行环境没有带上环境变量 |
| `model/svg/` 里没有某张图的 SVG | `logs/model.log`、`logs/model_plain.log` | key 不属于付费项目（HTTP 429）；机器访问不了 Google API；两种提示词下模型都不返回 SVG |
| 有 SVG 但没有 PPTX | `logs/convert.log` | 该行 JSON 的 `"ok": false` 带有原因；SVG 超过 256 MB 时被拒绝 |
