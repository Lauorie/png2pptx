# 部署手册

按顺序执行本文的步骤即可把服务搭起来。每一步都给出“执行什么”和“看到什么算成功”；最后用自检脚本和一张示例图确认整套系统可用。系统由哪些部分组成、各自做什么，见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 0. 部署形态与资源

系统分两部分，可以在两台机器上，也可以在同一台机器上：

| 部分 | 运行内容 | 要求 |
| --- | --- | --- |
| GPU 机 | SAM3 分割服务（常驻进程） | 1 块 NVIDIA GPU，显存 ≥ 12 GiB（实占约 7.5 GiB）；磁盘 20 GB；能访问 GitHub、Hugging Face、PyPI |
| CPU 机 | `bin/png2pptx`（按任务调用，无常驻进程） | Ubuntu 24.04；每路并行需 1 个核和 5 GiB 内存（建议 8 核 16 GiB 起）；磁盘 5 GB；能访问 Google Gemini API、GitHub、PyPI；能 ssh 到 GPU 机 |

需要事先准备的三样东西：

| 准备项 | 用途 | 获取方式 |
| --- | --- | --- |
| Gemini API key | 出图 | Google AI Studio，必须属于**付费**项目（免费额度对所用模型为 0） |
| SAM3 原版权重 `sam3.pt` | 识别照片 | Hugging Face `facebook/sam3`，需登录并在页面上申请访问，通过后下载（步骤 G2） |
| CPU 机到 GPU 机的免密 ssh | 精修调用 SAM3 | 步骤 C4 |

微调权重（10 GB）由安装脚本自动下载，不需要准备。

部署顺序：先 GPU 机（G1–G4），再 CPU 机（C1–C6）。

---

## 第一部分：GPU 机

### G1. 取得代码，安装 uv

```bash
git clone https://github.com/Lauorie/png2pptx.git
cd png2pptx
curl -LsSf https://astral.sh/uv/install.sh | sh && export PATH="$HOME/.local/bin:$PATH"
```

成功标志：`uv --version` 和 `nvidia-smi` 都有输出。

### G2. 下载 SAM3 原版权重

在 <https://huggingface.co/facebook/sam3> 登录并申请访问，通过后：

```bash
uvx --from huggingface_hub hf auth login          # 粘贴 Hugging Face 的访问令牌
uvx --from huggingface_hub hf download facebook/sam3 sam3.pt --local-dir /data/models/sam3
```

成功标志：`/data/models/sam3/sam3.pt` 存在，大小 3450062241 字节。路径可以换成别处，后面用同一个路径即可。

### G3. 安装服务

```bash
SAM3_ORIGINAL=/data/models/sam3/sam3.pt bash sam3-service/install.sh /data/png2pptx-sam3
```

脚本依次做五件事，每件完成后打印一行 `[n/5]`：校验 `sam3.pt` 的 SHA-256；克隆服务代码（`Lauorie/png2pptx-20261123` 的提交 `7d36dd3`）并打上本仓库的补丁；下载微调权重 `best.pt`（10 GB）并校验；建 Python 环境（torch 等，约 5 GB）；写出 `service.env`。

耗时取决于网速，实测 20–40 分钟。中断后重新执行同一条命令即可，已完成的步骤会跳过，下载会续传。

成功标志：最后一行是 `installed. Start with: bash .../start.sh /data/png2pptx-sam3`。

### G4. 启动服务

先在前台试一次：

```bash
bash sam3-service/start.sh /data/png2pptx-sam3          # 第二个参数是端口，默认 18103
```

另开一个终端：

```bash
curl -s http://127.0.0.1:18103/health
```

成功标志：1–2 分钟后返回的 JSON 里有 `"phase": "ready"`。此时 `nvidia-smi` 显示该进程占用约 7.5 GiB 显存。

确认后按 Ctrl-C 停掉，交给 systemd 托管（没有 systemd 的环境用 supervisor 或容器的启动命令，执行的都是上面这条 `start.sh`）：

```bash
sed -e "s#/PATH/TO/png2pptx#$(pwd)#" -e "s#/PATH/TO/sam3#/data/png2pptx-sam3#" \
  sam3-service/png2pptx-sam3.service | sudo tee /etc/systemd/system/png2pptx-sam3.service > /dev/null
sudo systemctl daemon-reload && sudo systemctl enable --now png2pptx-sam3
```

最后建一个目录给精修端放请求文件：

```bash
mkdir -p /data/png2pptx-jobs
```

服务只监听本机端口，不需要对外开放；精修端通过 ssh 访问它。

---

## 第二部分：CPU 机

### C1. 安装系统软件

```bash
sudo apt-get update
sudo apt-get install -y libreoffice-impress poppler-utils fontconfig libcairo2 \
  fonts-liberation fonts-noto-cjk openssh-client curl git
curl -LsSf https://astral.sh/uv/install.sh | sh && export PATH="$HOME/.local/bin:$PATH"
```

成功标志：`soffice --version` 显示 `LibreOffice 24.2` 或更高。

必须是 24.2 及以上：精修的最后一步用 LibreOffice 把 PPTX 画出来与原图比对，Ubuntu 22.04 自带的 7.3 画渐变的方式不同，会使结果偏离验证过的版本。

### C2. 取得代码，建 Python 环境

```bash
git clone https://github.com/Lauorie/png2pptx.git
cd png2pptx
bash scripts/setup.sh
```

脚本建两个环境（`svg-refine/.venv` 为 Python 3.12，`svg-to-pptx/.venv` 为 Python 3.13，由 uv 自动下载解释器），把手写体字体 Comic Relief 装到 `~/.local/share/fonts/comicrelief`，并检查系统命令和字体是否齐全。

成功标志：最后一行是 `setup done`。缺少命令或字体时脚本会报出名称并退出，补齐后重新执行。

### C3. 写入 Gemini key

```bash
cp .env.example .env
# 编辑 .env，填入 GEMINI_API_KEY=你的key
chmod 600 .env
```

`.env` 不入库。也可以不建文件，直接在运行环境里设置环境变量 `GEMINI_API_KEY`。

### C4. 配置到 GPU 机的免密 ssh

```bash
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
ssh-copy-id -p 22 用户@GPU机地址
ssh -o BatchMode=yes -p 22 用户@GPU机地址 echo ok
```

成功标志：最后一条命令不询问密码，直接打印 `ok`。

CPU 部分和 GPU 部分在同一台机器时也要做这一步，地址写 `127.0.0.1`（本机需要运行 sshd）。

### C5. 填写配置

```bash
cp svg-refine/configs/sam3.example.json svg-refine/configs/sam3.json
```

编辑 `svg-refine/configs/sam3.json`，文件里有两处 `"params"`（`segmenter` 和 `photos` 各一处），把两处的下面四项都改掉，两处填相同的值：

| 键 | 填什么 | 示例 |
| --- | --- | --- |
| `ssh_target` | C4 里用的 `用户@GPU机地址` | `"root@10.0.0.8"` |
| `ssh_port` | ssh 端口（数字） | `22` |
| `remote_dir` | G4 最后建的目录 | `"/data/png2pptx-jobs"` |
| `url` | 在 GPU 机上访问服务的地址 | `"http://127.0.0.1:18103"` |

其余内容不要改，包括两处各自的 `"weights"`（一处 `finetuned`、一处 `original`，含义见 ARCHITECTURE.md 第 6 节）。`sam3.json` 不入库。

### C6. 自检与试运行

```bash
bash scripts/doctor.sh
```

逐项检查系统命令、LibreOffice 版本、字体、两个 Python 环境、Gemini key、配置、ssh、远程目录、SAM3 服务，并用两套权重各发一次真实的分割请求。

成功标志：每一行都是 `[ ok ]`，最后一行是 `all checks passed`。失败的行下面带有处理办法。

然后转一张示例图：

```bash
bin/png2pptx /tmp/png2pptx-smoke examples/sample.png
```

成功标志：1–5 分钟后打印 `1 of 1 converted: /tmp/png2pptx-smoke/pptx`，退出码为 0。用 PowerPoint 或 WPS 打开 `/tmp/png2pptx-smoke/pptx/sample.pptx`：标题、三个框里的文字和虚线下方的说明共 5 处都是可以直接编辑的文本框，连线和虚线可以单独选中，页面上没有图片。

至此部署完成。

---

## 第三部分：使用与运维

### 调用方式

```bash
bin/png2pptx [-c 配置文件] [-j 并行数] 输出目录 图片...
```

| 项目 | 说明 |
| --- | --- |
| 输入 | png / jpg / webp 文件，文件名（不含扩展名）作为结果名，一次调用内不能重名 |
| 输出 | `输出目录/pptx/NAME.pptx` |
| 退出码 | 0：全部成功；1：有图片失败，失败的名称打印在标准错误；2：参数或配置错误 |
| `-j` | 同时精修的图片数，默认 2。每路占 1 个核、最多 5 GiB 内存 |
| 重试 | 用同一个输出目录再次调用，已完成的步骤不重做，只补失败的部分 |

系统没有常驻的 HTTP 接口。业务后端把 `bin/png2pptx` 作为离线任务调用：把上传的图片存成文件，为每个任务分配一个输出目录，调用后按退出码取结果文件。

### 耗时

| 阶段 | 单张耗时 |
| --- | --- |
| 出图（Gemini） | 1–4 分钟 |
| 精修 | 2–10 分钟，内容越密越久；超过 90 分钟会被终止 |
| 转换 | 数秒 |

实测 41 张图、4 路并行，精修加转换共约 50 分钟。SAM3 服务一次处理一个请求，每张图调用两次、每次数秒，多路并行共用一个服务即可。

### 内存上限

在有 systemd 用户会话的机器上，每个精修进程在自己的 5 GiB 上限内运行，超限时只有该进程被终止。容器里通常没有 systemd 用户会话，此时不设上限，需要用容器的内存限制兜底：按 `并行数 × 5 GiB` 配置，且不低于 8 GiB。

### 日志与排查

| 现象 | 看哪里 | 常见原因 |
| --- | --- | --- |
| `GEMINI_API_KEY is not set` | — | C3 未做，或运行环境没有带上环境变量 |
| 某张图失败，`model/svg/` 里没有它的 SVG | `logs/model.log` | key 不属于付费项目（HTTP 429，quota 为 0）；机器访问不了 Google API；内容被模型拒绝（会自动重试 3 次） |
| 某张图失败，`refined/NAME/` 里没有 SVG | `logs/refine_NAME.log` 的末尾 | `SAM3 returned HTTP ...`：服务未就绪或启动时没带原版权重；`ssh`/`scp` 报错：免密登录失效或 `remote_dir` 不可写；进程被终止：内存超限 |
| 有精修结果但没有 PPTX | `logs/convert.log` | 该行 JSON 的 `"ok": false` 带有原因 |
| 自检里 LibreOffice 一项失败 | — | 系统不是 Ubuntu 24.04，LibreOffice 低于 24.2 |
| 文字位置整体偏移或字体不对 | `fc-match "Liberation Sans"` | 字体未装全，重新执行 `scripts/setup.sh` |

每张图的详细过程数据在 `refined/NAME/report.json`，字段含义见 ARCHITECTURE.md 第 7 节。

### 例行维护

| 事项 | 做法 |
| --- | --- |
| GPU 机上的请求文件 | `remote_dir` 下每次调用留下一个子目录（每张图约 1–5 MB），不会自动删除。定期清理，例如 `find /data/png2pptx-jobs -mindepth 1 -maxdepth 1 -mtime +7 -exec rm -rf {} +` |
| SAM3 服务的运行目录 | 每次启动在 `/data/png2pptx-sam3/runs/` 下新建一个目录，旧的可以删除 |
| 输出目录 | 除 `pptx/` 外都是中间产物，交付后可删除；保留 `refined/NAME/report.json` 便于排查 |
| 重启 SAM3 服务 | `sudo systemctl restart png2pptx-sam3`，1–2 分钟后就绪；重启期间到达的请求会失败，对应的图片用同一个输出目录重跑即可 |
| 升级代码 | `git pull` 后重新执行 `bash scripts/setup.sh` 和 `bash scripts/doctor.sh` |

### 测试

```bash
cd svg-refine && .venv/bin/python -m pytest tests -q
```

约 2 分钟，不需要 SAM3 服务和 Gemini。预期结果：`32 passed, 4 xfailed`（4 项预期失败对应当前关闭的渐变功能）。

### 安全事项

- `.env` 和 `svg-refine/configs/sam3.json` 含密钥与内网地址，已在 `.gitignore` 中，不要提交。
- SAM3 服务没有鉴权，只应监听本机或内网，不要暴露到公网。
- 转换器对输入 SVG 有大小、耗时、内存上限（`svg-to-pptx/README.md`），输入图片本身没有额外校验，业务后端应限制上传文件的类型和大小。

### 许可

`svg-to-pptx` 依赖 svg2ooxml（AGPL-3.0），按 AGPL-3.0-only 发布；通过网络对外提供本服务时需遵守 AGPL 的源码提供义务。手写体字体 Comic Relief 采用 SIL OFL 1.1。SAM3 权重的使用受 Meta 的 SAM 许可约束。
