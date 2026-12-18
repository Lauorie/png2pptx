# 系统与算法说明

本文说明 png2pptx 由哪些部分组成、一张图经过哪些处理、每一步依据什么做取舍。部署步骤见 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 1. 目标与约束

输入是一张图片（论文插图、流程图、示意图），输出是一页 PPTX。输出必须满足三条约束，它们优先于画面相似度：

| 约束 | 含义 |
| --- | --- |
| 文字可编辑 | 图中每一处文字都是 PowerPoint/WPS 的文本框，可以直接改字 |
| 不整图贴图 | 幻灯片上没有整页或大面积的图片；插画被拆成一个个矢量形状，只有照片保留为图片，且单张不超过幅面的 25% |
| 线条是线条 | 连线、框线、虚线、箭头是带线宽和箭头属性的线条对象，可以拖动端点、改颜色 |

## 2. 系统组成

```mermaid
flowchart LR
    subgraph CPU["CPU 机"]
        A[图片] --> B[补边<br/>svgrefine.pad]
        B --> C[出图<br/>png2svg]
        C --> D[精修<br/>svgrefine.pipeline]
        D --> E[转换<br/>convert.py + svg-to-pptx]
        E --> F[PPTX]
    end
    C -- HTTPS --> G[(Gemini API<br/>gemini-nano-banana-3)]
    D -- ssh / scp --> H
    subgraph GPU["GPU 机"]
        H[SAM3 服务<br/>微调权重 + 原版权重]
    end
```

| 部分 | 目录 | 语言环境 | 外部依赖 |
| --- | --- | --- | --- |
| 入口 | `bin/png2pptx` | bash | — |
| 补边 | `svg-refine/src/svgrefine/pad.py` | Python 3.12 | — |
| 出图 | `png2svg/image_to_svg.py` | Python 3.12 | Gemini API |
| 精修 | `svg-refine/src/svgrefine/` | Python 3.12 | SAM3 服务、LibreOffice、rapidocr（本地 OCR） |
| 转换 | `svg-refine/src/svgrefine/convert.py`、`svg-to-pptx/` | Python 3.13 | svg2ooxml 0.8.2 |
| SAM3 服务 | `sam3-service/`（安装脚本与补丁） | Python 3.12 + torch | 一块 GPU |

精修和转换用两个 Python 环境，原因是 svg2ooxml 要求 3.13，而精修依赖的 OCR 运行库在 3.12 上验证。两者之间通过文件和子进程交互。

## 3. 为什么需要精修

Gemini 给出的 SVG 有三类问题，直接转换达不到第 1 节的约束：

| 现象 | 后果 |
| --- | --- |
| 复杂部分（插画、图标、带底纹的面板）被它画成内嵌位图，有时整张图就是一张位图 | 违反“不整图贴图” |
| 文字的位置、字号、字重与原图有偏差，偶尔重复或漏字 | 文字叠印、错位 |
| 元素整体漂移（一列下移、一个面板偏移），线条被画成色块 | 画面与原图不符，线条不可编辑 |

精修以原图为唯一依据，重建这份 SVG。

## 4. 贯穿全程的原则：做了再验

精修的每一个决定都按同一方式做出：提出一个或几个候选画法，把候选渲染出来，与原图比对，通过同一条标准的才采用，否则换下一个候选或退回更保守的画法。代码里没有“这类图用这个阈值”的分支。

**保真标准**（`fidelity.py`）：两幅图缩到统一观看尺寸并轻微模糊后逐像素比较。一个像素算作“已还原”，当且仅当在对方图中 `align_px` 范围内存在颜色相近（CIELAB 距离小于 `delta_e`）且局部细节量相当（比值在 `detail_ratio` 内）的像素。候选通过的条件是：已还原像素的比例不低于 `min_share`，且未还原的连通区域不大于 `max_flaw_px`。

这条标准的两个性质决定了后面各步的行为：

- 边缘偏一两个像素能通过，所以矢量描摹的轻微抖动不会被拒绝；
- 照片被压成色块、渐变被切成色带时，颜色均值虽然对，局部细节量不对，所以不通过。

文字、细线、虚线在更粗的尺度上判定（按字号、线宽、虚线周期模糊），因为不同渲染器对它们的抗锯齿不同。

## 5. 处理流程

### 5.1 补边（`pad.py`）

Gemini 只支持固定的几种宽高比。直接送原图时，它会把内容重排进自己的画布，位置全部偏移。补边把原图居中放到所需补白最少的受支持比例的画布上，补白颜色取原图边缘色，并把补边量写入 `NAME.pad.json`。此后模型画布与原图共用一个坐标系。

### 5.2 出图（`png2svg/image_to_svg.py`）

调用 Gemini `gemini-nano-banana-3` 的 `svg_layering` 任务，得到分层 SVG。429/5xx 等瞬时错误自动重试，每次调用的耗时和用量记在 `model/records.jsonl`。

### 5.3 精修（`svgrefine.pipeline.refine`）

```mermaid
flowchart TD
    S0[读入：补边原图 + 模型 SVG] --> S1[1 场景分析]
    S1 --> S2[2 文字定位]
    S2 --> S3[3 逐元素取舍]
    S3 --> S4[4 净版：擦去已保留的文字]
    S4 --> S5[5 照片识别<br/>SAM3 原版权重]
    S5 --> S6[6 底色分层]
    S6 --> S7[7 线条 / 虚线 / 箭头提取]
    S7 --> S8[8 部件拆分<br/>SAM3 微调权重]
    S8 --> S9[9 逐部件描摹]
    S9 --> S10[10 组装与命名]
    S10 --> S11[11 整页检验]
    S11 --> S12[12 交付渲染检验<br/>转 PPTX 后用 LibreOffice 画出]
    S12 --> S13[精修后的 SVG + report.json]
```

| 步骤 | 模块 | 做什么 | 依据 |
| --- | --- | --- | --- |
| 1 场景分析 | `svgdoc.py`、`scene.py` | 把模型 SVG 展开成按绘制顺序排列的元素；找出其中的位图区域，以及每个位置“下面是什么颜色、上面盖着什么” | 模型 SVG 的渲染 |
| 2 文字定位 | `reading.py` | 用本地 OCR（rapidocr）读出原图上每一行文字的准确位置，与模型给出的文字按内容和距离配对；模型重复写出的同一行文字删去多余的 | 模型知道“写了什么、大概在哪”，OCR 知道“准确在哪” |
| 3 逐元素取舍 | `overlays.py`、`textfit.py`、`glyphs.py`、`labelstyle.py`、`shapefit.py`、`drift.py` | 自上而下判断模型画的每个元素：原样保留、调整后保留、丢弃。文字的候选有：模型原样、按原图字形重新拟合位置/字号/字重的版本、按原图词位置排布的版本。形状的候选有：原位、按整体漂移场平移的、移动并缩放到原图对应图形上的 | 每个候选画在原图上，只在它可见的区域内按保真标准判定 |
| 4 净版 | `overlays.clean_plate` | 把已保留的文字从原图上擦掉，得到不含文字的底图 `clean.png` | 后续步骤不应把字形当成图形 |
| 5 照片识别 | `photos.py` | 请求 SAM3（原版权重，提示词 `photo`）找出照片区域。每张照片作为一张独立图片保留；面积超过幅面 `max_share`（25%）的不算照片，按图形重建 | 照片没有可重建的线条结构，描摹只会得到色块 |
| 6 底色分层 | `scene.grounds` | 找出大面积的单色区域（面板、背景），每块成为一个独立的填充形状，并记下每个位置“底下是什么颜色” | 之后的线条和部件是画在这些底色之上的 |
| 7 线条提取 | `lines.py`、`tracks.py`、`dashes.py` | 沿细线的骨架找直线段：穿过交叉点的线段连成一条，近水平/竖直的找平，端点接到交汇处；线端的三角形判为箭头并写成线条的箭头属性。等间距排列的短划重建为一条带虚线样式的线。连续同向转折的判为曲线，留给描摹 | 每条线按“中心线 + 线宽 + 颜色”重新画出后，与原图比对通过才成立 |
| 8 部件拆分 | `partition.py` | 请求 SAM3（微调权重）对净版分割，把互相重叠的掩膜整理成互不相交的区域和包含关系树；未被任何掩膜覆盖的内容按连通性和轮廓线切分 | 每个部件应是用户会单独选中的一个东西 |
| 9 逐部件描摹 | `regions.py`、`trace.py` | 对每个区域：按颜色归并、矢量化成平涂色路径，渲染回来比对；不通过则用更多颜色再试一次；仍不通过且符合“细节多、不是图形”的，保留为该区域的像素小图 | 保真标准；另有路径密度上限，过碎的不算可编辑图形 |
| 10 组装与命名 | `build.py`、`names.py`、`budget.py` | 把保留的模型元素、底色、线条、部件、图片按层次写回 SVG；部件用图中邻近的文字标签命名，便于在选择窗格里辨认。总形状数或轮廓点数超过转换器上限时，把最重的部件用更粗的精度重描 | — |
| 11 整页检验 | `verify.py` | 把组装好的整页渲染出来与原图比对。各部件单独通过不代表拼起来通过（互相遮挡、内容被误当背景），这里发现的问题区域退回像素 | 保真标准，作用于整页 |
| 12 交付渲染检验 | `deliver.py` | 把 SVG 实际转成 PPTX，用 LibreOffice 画出来，再与原图比对，结果写入报告 | LibreOffice 的抗锯齿、连线和排版与前面用的渲染器略有不同 |

两项渐变机制（`shading.py`、`shadegrounds.py`：把均匀过渡的区域画成渐变填充）已实现并有用例，由配置 `shading.regions`、`shading.grounds` 关闭，原因见第 8 节。

### 5.4 转换（`convert.py` + `svg-to-pptx`）

`svg-to-pptx` 是基于 svg2ooxml 0.8.2 的 SVG→PPTX 转换器，带输入校验和资源上限。`convert.py` 在其上修正 svg2ooxml 的若干行为，使结果满足第 1 节的约束：

- 精修命名的组保留为组，名称写入 PPTX；覆盖整页的包裹层被拆掉，否则第一次点击会选中整张图；
- 路径不回退成 EMF 或位图；
- 最底层的整页矩形变成幻灯片背景色，点击空白处不会选中任何东西；
- 文本框按 svg2ooxml 偏低的量上移，上下标按其实际占位修正；
- 径向渐变、`currentColor`、继承的描边属性、变换下的渐变坐标按 SVG 语义写出。

## 6. SAM3 服务与两套权重

精修在两处调用 SAM3，分别使用不同的权重：

| 调用 | 配置节 | 权重 | 提示词 | 输入 | 用途 |
| --- | --- | --- | --- | --- | --- |
| 照片识别（步骤 5） | `photos` | 原版 `sam3.pt`（3.3 GB），`"weights": "original"` | `["photo"]` | 补边原图 | 找出照片，保留为图片 |
| 部件拆分（步骤 8） | `segmenter` | 微调版 `best.pt`（10 GB），`"weights": "finetuned"` | `"all"`：微调时训练的全部形状类别（line、rectangle、circle、ellipse、block_arrow、polygon、triangle、diamond、other 等） | 净版 `clean.png` | 把图形内容拆成部件 |

两套都需要的原因：

- 微调是在图表形状类别上做的，微调后的模型对“photo”这类通用概念不再有响应，用它识别照片无效；
- 部件拆分的效果是在微调版上回归得到的，原版对图表形状的切分粒度没有验证过。

`sam3-service/sam3-service.patch` 为服务增加了这两项能力：一个进程同时加载两套权重、请求里用 `weights` 字段选择；类别名不在预设清单里时按自由文本提示处理。两套权重同时加载占显存约 7.5 GiB。两份文件放在 <https://huggingface.co/Laurie/Sams>，由 `sam3-service/install.sh` 下载并校验。

**接口**（服务监听在 GPU 机本地）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 返回 `phase`（`ready` / `busy`）等状态 |
| POST | `/v1/segment` | 请求体 `{"image": 服务器上的图片路径, "output": 服务器上的输出目录, "categories": "all" 或名称列表, "threshold": 0–1, "weights": "finetuned" 或 "original"}`；结果写入 `output` 目录：`predictions.json` 和各掩膜文件 |

服务按路径读写文件、一次处理一个请求（忙时返回 503）。精修端（`sam.py`）因此通过 ssh 完成一次调用：scp 上传图片 → 在 GPU 机上 curl 请求（遇 503 每秒重试，最多 600 次）→ scp 取回输出目录。服务只需监听 GPU 机的本地端口，不必对外开放。

## 7. 产物

`bin/png2pptx OUT_DIR ...` 运行后 `OUT_DIR` 的结构：

| 路径 | 内容 |
| --- | --- |
| `pptx/NAME.pptx` | 交付结果 |
| `padded/NAME.png`、`NAME.pad.json` | 补边后的图和补边信息 |
| `model/svg/NAME.svg`、`model/records.jsonl` | Gemini 的 SVG 和调用记录 |
| `refined/NAME/NAME.svg` | 精修后的 SVG |
| `refined/NAME/NAME.names.json` | 各组的名称和背景色，供转换使用 |
| `refined/NAME/report.json` | 精修报告，见下表 |
| `refined/NAME/clean.png`、`regions.png` | 净版、部件划分预览（排查用） |
| `logs/` | `pad.log`、`model.log`、`refine_NAME.log`、`convert.log` |

`report.json` 的主要字段：

| 字段 | 含义 |
| --- | --- |
| `texts` | 文字的取舍计数：`keep`（原样）、`refit`（重新拟合）、`drop`（丢弃） |
| `reader` | OCR 行数、模型标签数、配对成功数、删去的重复标签数 |
| `lines`、`dashed`、`arrowheads` | 提取出的线条数、其中虚线数、箭头数 |
| `photographs`、`pictures` | 识别出的照片数、最终的图片数 |
| `regions`、`paths` | 部件数、矢量路径总数 |
| `patches` | `traced`（描摹成功的部件数）、`pixels`（退回像素的小图数） |
| `slide_check`、`delivered_check` | 整页检验和交付渲染检验的结果：已还原比例 `share`、最大未还原区域 `flaw`（像素） |
| `decisions`、`attempts` | 每个元素的取舍、每个部件试过的画法及其得分 |
| `seconds` | 精修耗时 |

## 8. 配置

全部可调参数在一个 JSON 文件里（`svg-refine/configs/sam3.example.json`，结构定义和逐项说明在 `svg-refine/src/svgrefine/config.py`）。部署时只需要填 SAM3 服务的连接信息，其余取值经过回归，不建议改动。

| 配置节 | 内容 |
| --- | --- |
| `fidelity` | 保真标准的各项阈值 |
| `overlays`、`glyphs`、`text`、`shapes`、`drift` | 元素取舍、文字拟合、形状拟合、漂移估计；`text` 里是各字体族对应的字体文件 |
| `reader` | OCR 与标签配对 |
| `lines` | 线条、虚线、箭头的判定 |
| `segmenter`、`photos` | SAM3 的连接信息、权重选择、阈值 |
| `partition`、`trace` | 部件划分与描摹 |
| `shading` | 渐变。`regions`、`grounds` 两个开关当前为 `false` |
| `converter` | 转换器的解释器路径、形状数与标记大小上限、文本框上移量 |

渐变关闭的原因：区域渐变在 SVG 渲染下通过检验，但 PowerPoint/LibreOffice 画渐变的方式略有差异，叠在渐变上的补片会显现为斑块；渐变底会使其上的连线变粗变淡。两者在部分图上有改善、在部分图上变差，因此不进入交付配置。

## 9. 验证情况与现状

| 数据 | 张数 | 结果 |
| --- | --- | --- |
| 开发与验证用图 | 41 | 文字 2090/2090 可编辑；图片 68 张，无一超过幅面 25%；转换 0 失败 |
| 未参与开发的图 | 20 | 文字 583/583 可编辑；图片 9 张，无一超过幅面 25%；转换 0 失败 |

仍有偏差的情形：

- 小图标和复杂插画的描摹与原图有形状差异；
- 渐变填充以色带近似；
- 字体与字重按度量兼容字体拟合，与原图字体不一定一致；
- 曲线箭头、穿过密集数据点的细线按描摹处理，不是线条对象。
