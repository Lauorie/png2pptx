# png2pptx

把论文插图、流程图、示意图等图片（png / jpg / webp）转成可编辑的单页 PPTX。

| 输出的性质 | 说明 |
| --- | --- |
| 文字可编辑 | 图中每一处文字都是文本框 |
| 不整图贴图 | 插画被拆成独立的矢量形状；只有照片保留为图片，且单张不超过幅面的 25% |
| 线条是线条 | 连线、框线、虚线、箭头是带线宽和箭头属性的线条对象 |

## 文档

| 文档 | 内容 | 读者 |
| --- | --- | --- |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | 从空机器到跑通的逐步部署手册，每一步有成功标志；调用方式、耗时、排查、维护 | 部署和运维 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系统组成、算法流程、SAM3 两套权重的分工、产物与报告字段、配置说明、验证情况 | 需要理解或修改系统的人 |
| [docs/DIRECT.md](docs/DIRECT.md) | 直接转换模式 `bin/png2pptx-direct`：不经过精修、不需要 GPU 机的部署、调用方式和输出性质 | 部署和运维 |

## 系统概览

```mermaid
flowchart LR
    A[图片] --> B[补边] --> C[出图] --> D[精修] --> E[转换] --> F[PPTX]
    C -. HTTPS .-> G[(Gemini API)]
    D -. ssh .-> H[SAM3 服务<br/>GPU 机]
```

| 步骤 | 作用 |
| --- | --- |
| 补边 | 把图补到模型支持的宽高比，使模型画布与原图坐标一致 |
| 出图 | Gemini 把图片画成分层 SVG：文字和简单图形是矢量，复杂部分是内嵌位图 |
| 精修 | 以原图为依据重建这份 SVG：校正文字位置和字体，提取线条和箭头，把位图部分拆成部件并逐个描摹成矢量，照片保留为图片。每个决定都经过“渲染后与原图比对”才采用 |
| 转换 | SVG 转成 PPTX，保留分组和名称，线条、文本框按 PowerPoint 的对象写出 |

精修调用一个部署在 GPU 机上的 SAM3 分割服务，使用两套权重：微调版负责把图形拆成部件，原版负责识别照片。

## 部署所需

| 项目 | 要求 |
| --- | --- |
| CPU 机 | Ubuntu 24.04，建议 8 核 16 GiB 起 |
| GPU 机 | 1 块 NVIDIA GPU，显存 ≥ 12 GiB |
| Gemini API key | 付费项目的 key |
| SAM3 权重（两份） | 安装脚本自动从 <https://huggingface.co/Laurie/Sams> 下载 |

部署步骤的概要（完整命令和每步的成功标志见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)）：

```bash
# GPU 机
bash sam3-service/install.sh /data/png2pptx-sam3
bash sam3-service/start.sh /data/png2pptx-sam3

# CPU 机
bash scripts/setup.sh                                   # 建环境、装字体
cp .env.example .env                                    # 填 GEMINI_API_KEY
cp svg-refine/configs/sam3.example.json svg-refine/configs/sam3.json   # 填 SAM3 服务的连接信息
bash scripts/doctor.sh                                  # 自检，全部 [ ok ] 即可
bin/png2pptx /tmp/png2pptx-smoke examples/sample.png    # 试运行
```

## 使用

```bash
bin/png2pptx [-c 配置文件] [-j 并行数] 输出目录 图片...
```

结果在 `输出目录/pptx/NAME.pptx`。退出码 0 表示全部成功，1 表示有图片失败。同一个输出目录重复调用时只补做未完成的部分。

直接转换模式跳过精修，只需要 CPU 机和 Gemini key，输出不具备本页开头表格里的三项性质（见 [docs/DIRECT.md](docs/DIRECT.md)）：

```bash
bin/png2pptx-direct [-j 并行数] [-p 提示词文件] 输出目录 图片...
```

## 目录

```
bin/png2pptx            入口
bin/png2pptx-direct     直接转换模式的入口
scripts/setup.sh        建 Python 环境、装字体（CPU 机）
scripts/doctor.sh       自检（CPU 机）
sam3-service/           SAM3 服务的安装脚本、启动脚本、systemd 单元、补丁（GPU 机）
png2svg/                Gemini 出图
svg-refine/             精修
svg-to-pptx/            SVG → PPTX 转换器
examples/sample.png     试运行用的示例图
docs/                   部署手册、系统与算法说明
```

## 许可

`svg-to-pptx` 依赖 svg2ooxml（AGPL-3.0），按 AGPL-3.0-only 发布。详见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) 的“许可”一节。
