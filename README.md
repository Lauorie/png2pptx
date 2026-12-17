# png2pptx

把论文插图、流程图等图片（png / jpg / webp）转成可编辑的单页 PPTX：文字是文本框，图形是矢量形状，线条和箭头是线条对象，只有照片保留为图片。

## 1. 组成

一张图依次经过四步：

| 步骤 | 目录 | 作用 | 运行位置 |
| --- | --- | --- | --- |
| 补边 | `svg-refine`（`svgrefine.pad`） | 把图补到模型支持的宽高比，使模型画布与原图坐标一致 | CPU 机 |
| 出图 | `png2svg` | 调用 Gemini `gemini-nano-banana-3`（`svg_layering`）得到分层 SVG | CPU 机，访问 Google API |
| 精修 | `svg-refine`（`svgrefine.pipeline`） | 对照原图重建 SVG：文字定位与字体拟合、底色分层、直线/虚线/箭头提取、SAM3 部件拆分与描摹、照片部件；每一步都渲染比对后才采用 | CPU 机，经 ssh 调用 SAM3 服务 |
| 转换 | `svg-to-pptx` + `svg-refine/src/svgrefine/convert.py` | SVG 转 PPTX（基于 svg2ooxml 0.8.2，并修正其若干行为） | CPU 机 |

另有一个 GPU 服务：

| 服务 | 目录 | 作用 |
| --- | --- | --- |
| SAM3 分割服务 | `sam3-service`（补丁，应用于仓库 `Lauorie/png2pptx-20261123`） | 精修时把插画拆成部件、识别照片区域 |

目录一览：

```
bin/png2pptx          入口脚本：图片 → PPTX
scripts/setup.sh      建两个 Python 环境、装手写体字体
png2svg/              Gemini 出图脚本
svg-refine/           精修（Python 3.12）
svg-to-pptx/          SVG → PPTX 转换器（Python 3.13，AGPL-3.0）
sam3-service/         SAM3 服务相对原仓库的补丁
```

## 2. CPU 机的准备

要求 Ubuntu 24.04（LibreOffice 24.2）。已验证的机器：16 vCPU，32 GiB 内存。

精修的最后一步用 LibreOffice 把 PPTX 渲染出来与原图比对，比对结果决定取舍，所以 LibreOffice 的版本属于运行条件。Ubuntu 22.04 自带的 LibreOffice 7.3 画径向渐变的方式不同：全流程可以跑通，但测试 `test_radial_gradients_are_drawn_as_svg_spreads_them` 失败，含径向渐变的图结果会与验证过的版本不一致。

系统软件：

```bash
sudo apt-get install -y libreoffice-impress poppler-utils fontconfig libcairo2 \
  fonts-liberation fonts-noto-cjk openssh-client curl
curl -LsSf https://astral.sh/uv/install.sh | sh      # uv，用来建 Python 3.12 和 3.13 环境
```

| 软件 | 用途 | 已验证版本 |
| --- | --- | --- |
| LibreOffice（`soffice`） | 精修的最后一步把 PPTX 渲染出来与原图比对 | 24.2.7（要求 24.2） |
| poppler-utils（`pdftocairo`） | 同上，PDF 转 PNG | 24.02 |
| fonts-liberation、fonts-noto-cjk | 文字度量与渲染。PowerPoint/WPS 中的 Arial、Times New Roman、Courier New、微软雅黑、宋体用它们按度量兼容字体代替，映射见 `svg-refine/src/svgrefine/fonts.conf` | — |
| ssh / scp | 向 SAM3 服务所在机器传图、取结果 | — |

Python 环境和手写体字体（Comic Relief，装到 `~/.local/share/fonts/comicrelief`）：

```bash
bash scripts/setup.sh
```

脚本可以重复执行。它会检查上表的命令和字体是否齐全，缺少时报出名称并退出。

字体文件路径写在配置的 `text` 一节。系统字体不在 `/usr/share/fonts/truetype/liberation`、`/usr/share/fonts/opentype/noto` 时（非 Ubuntu 发行版），需要改这些路径。

## 3. SAM3 服务（GPU 机）

服务代码在仓库 [`Lauorie/png2pptx-20261123`](https://github.com/Lauorie/png2pptx-20261123) 的提交 `7d36dd3`，本仓库的 `sam3-service/sam3-service.patch` 在其上增加两项能力：按任意文本提示分割、同时加载 SAM3 原版权重（请求里用 `"weights": "original"` 选择）。

已验证的环境：1 块 GPU，两套权重共占显存约 7.5 GiB；Python 3.12，torch 2.12.1+cu130。

```bash
git clone https://github.com/Lauorie/png2pptx-20261123.git && cd png2pptx-20261123
git checkout 7d36dd3
git apply /path/to/png2pptx/sam3-service/sam3-service.patch

# 微调权重（10081250502 字节）
mkdir -p weights/sam3_best_epoch7 && cd weights/sam3_best_epoch7
H=https://huggingface.co/Laurie/png2pptx-20261123/resolve/main/sam3_best_epoch7
curl -fL -o best.json $H/best.json
curl -fL -C - --retry 5 -o best.pt $H/best.pt
sha256sum best.pt        # a9dc4a2a9752165feac412f961c6fa6e017f60fb8f178621d9caba93aa0276ed
cd ../..

# 原版权重 sam3.pt（3450062241 字节）：Hugging Face 的 facebook/sam3，需登录并申请访问
#   hf download facebook/sam3 sam3.pt --local-dir /data/models/sam3
sha256sum /data/models/sam3/sam3.pt   # 9999e2341ceef5e136daa386eecb55cb414446a00ac2b55eb2dfd2f7c3cf8c9e

# 环境（只建 SAM3 的，约 5 GB）。需要一个 CPython 3.12；系统没有时用 uv 装
uv python install 3.12
PNG2PPTX_SKIP_SENSENOVA=1 PNG2PPTX_BASE_PYTHON=$(uv python find 3.12) bash deploy/standalone/setup_gpu_envs.sh /data/png2pptx-envs

# 启动：前台运行，约 1–2 分钟就绪，交给 systemd / supervisor / 容器托管
PNG2PPTX_SAM_PYTHON=/data/png2pptx-envs/sam3/bin/python \
PNG2PPTX_SAM_ORIGINAL=/data/models/sam3/sam3.pt \
PNG2PPTX_SAM_PORT=18103 \
  bash deploy/standalone/start_sam.sh /data/png2pptx-runs/sam_$(date +%Y%m%d_%H%M%S)

curl -s http://127.0.0.1:18103/health      # "phase": "ready" 即就绪
```

`start_sam.sh` 的参数是一个尚不存在的运行目录，每次启动换一个新的。该仓库的 `DEPLOYMENT.zh-CN.md` 有 GPU 环境的更多说明；本项目只用到其中的 SAM3 部分。

服务按文件路径收发数据，所以精修端通过 ssh 把图片放到 GPU 机上、在 GPU 机上请求服务、再把结果取回。需要：

- CPU 机能免密 ssh 登录 GPU 机（`ssh -p 端口 用户@主机` 不出现密码提示）。两者是同一台机器时同样经 ssh 访问本机，`ssh_target` 可以写 `~/.ssh/config` 里的主机别名；
- GPU 机上有一个可写目录，供精修端放每次请求的文件（配置里的 `remote_dir`）。该目录下的文件不会自动清理，每张图约 1–5 MB，需要定期删除旧的子目录。

服务一次处理一个请求，忙时返回 503，精修端会等待重试，因此多个精修进程可以共用一个服务。

## 4. 配置

```bash
cp svg-refine/configs/sam3.example.json svg-refine/configs/sam3.json
```

在 `sam3.json` 里填写 `segmenter.params` 和 `photos.params` 两处（内容相同）：

| 键 | 含义 | 示例 |
| --- | --- | --- |
| `ssh_target` | GPU 机的 ssh 登录名与主机 | `root@gpu-host` |
| `ssh_port` | ssh 端口 | `22` |
| `remote_dir` | GPU 机上放请求文件的目录 | `/data/png2pptx-jobs` |
| `url` | 在 GPU 机上访问服务的地址 | `http://127.0.0.1:18103` |

`sam3.json` 不入库。其余参数是经过开发集与验证集回归的取值，上线不需要改。

Gemini 的 key 放在环境变量 `GEMINI_API_KEY`，或写进仓库根目录的 `.env`（参照 `.env.example`，不入库）。key 必须属于付费项目，免费额度对该模型为 0。

## 5. 运行

```bash
bin/png2pptx OUT_DIR 图片1.png 图片2.png ...
bin/png2pptx -j 4 -c svg-refine/configs/sam3.json OUT_DIR figures/*.png
```

| 参数 | 含义 | 默认 |
| --- | --- | --- |
| `-j` | 同时精修的图片数；每张最多占用 5 GiB 内存 | 2 |
| `-c` | 配置文件 | `svg-refine/configs/sam3.json` |

结果在 `OUT_DIR/pptx/图片名.pptx`。全部成功时退出码为 0；有图片失败时退出码为 1，并打印失败的图片名。同一个 `OUT_DIR` 再次运行时，已完成的步骤不会重做，可用于失败后重试。

`OUT_DIR` 的内容：

| 路径 | 内容 |
| --- | --- |
| `pptx/NAME.pptx` | 交付结果 |
| `padded/` | 补边后的图与补边信息 |
| `model/svg/NAME.svg` | Gemini 给出的 SVG；`model/records.jsonl` 记录每次调用 |
| `refined/NAME/NAME.svg` | 精修后的 SVG；同目录的 `report.json` 是各步骤的检验记录 |
| `logs/` | 各步骤日志：`pad.log`、`model.log`、`refine_NAME.log`、`convert.log` |

耗时与资源（16 vCPU 机器上的实测）：出图每张约 2–4 分钟；精修加转换，41 张图 4 路并行共约 50 分钟。在 systemd 用户会话可用的机器上，每个进程在各自的内存上限内运行（精修 5 GiB，转换 6 GiB），超限时只有该进程被终止；容器里没有 systemd 时不设上限，需要由容器的内存限制兜底。单张图精修超过 90 分钟会被终止。

接入业务系统时，把 `bin/png2pptx` 作为一个离线任务调用即可：输入是图片文件，输出是 PPTX 文件，过程没有常驻进程。

## 6. 测试

```bash
cd svg-refine  && .venv/bin/python -m pytest tests -q      # 约 2 分钟，不需要 SAM3 服务和 Gemini
cd svg-to-pptx && uv pip install -p .venv/bin/python pytest && .venv/bin/python -m pytest tests -q
```

`svg-refine` 的测试里有 4 项标记为预期失败（见第 7 节的渐变开关）。

## 7. 现状

在 41 张开发与验证用图、20 张未参与开发的图上：文字全部为可编辑文本框，没有超过幅面 25% 的图片，转换无失败。

仍有偏差的情形：

- 小图标和复杂插画的描摹与原图有形状差异；
- 渐变填充以色带近似。渐变还原的两项机制已实现，由配置 `shading.regions`、`shading.grounds` 关闭，原因是在实际图片上结果不稳定；
- 字体与字重按度量兼容字体拟合，与原图字体不一定一致；
- 曲线箭头、穿过密集数据点的细线按描摹处理，不是线条对象。

## 8. 许可

`svg-to-pptx` 依赖 svg2ooxml（AGPL-3.0），因此按 AGPL-3.0-only 发布；通过网络对外提供本服务时需遵守 AGPL 的源码提供义务。手写体字体 Comic Relief 采用 SIL OFL 1.1。SAM3 权重的使用受 Meta 的 SAM 许可约束。
