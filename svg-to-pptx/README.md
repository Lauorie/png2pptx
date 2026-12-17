# svg-to-pptx：SVG 转可编辑 PPTX

把 `gemini-nano-banana-3` 产出的分层 SVG 转成原生可编辑的 PPTX（每个 SVG 一页）。
转换核心是开源库 [svg2ooxml](https://github.com/BramAlkema/svg2ooxml) 0.8.2（**AGPL-3.0**，另有商业授权）；
本目录的 `svgpptx` 包只做两件事：转换前把 SVG 改写成它能正确处理的形式，转换后修掉它产物里的缺陷。

> 本文前半部分（"部署"到"上线前要知道的"）是给接入的后端看的；后半部分的两张表是给以后维护转换质量的人看的。

## 部署

### 1. 环境

| 项 | 要求 |
|---|---|
| Python | **3.13 及以上**（svg2ooxml 的硬性要求，3.12 装不上） |
| 系统 | Linux，纯 CPU，不需要 GPU，不需要联网（装依赖时除外） |
| 资源 | 重构为 `svgpptx` 包之前实测：单个转换进程峰值内存约 200 MB，单张 0.1–2 秒；新包未重测 |
| LibreOffice | **转换不需要**。只有 `svgpptx-check`（人工核对用）需要 `soffice` |

### 2. 安装

把整个 `svg-to-pptx/` 目录拷到服务器（不要拷 `.venv/`，在服务器上重建）：

```bash
cd svg-to-pptx
uv venv --python 3.13 .venv
uv pip install -p .venv/bin/python -r requirements.lock -e .   # 先装锁定的依赖版本，再装本包
```

没有 `uv` 时：`python3.13 -m venv .venv && .venv/bin/pip install -r requirements.lock -e .`。

`requirements.lock` 是验证时的精确版本；`pyproject.toml` 里是直接依赖的约束。
**`svg2ooxml` 必须是 0.8.2**（`pyproject.toml` 里写死 `==0.8.2`）：本包的修复都是针对这个版本的行为写的，换版本要重新逐张核对。
开发用的 `pytest`、`mypy`、`ruff` 在可选依赖 `dev` 里（`-e ".[dev]"`）。

### 3. 装完自检

```bash
.venv/bin/svgpptx /tmp/s2p_check path/to/any.svg
# 期望最后一行：converted 1, failed 0, skipped 0 -> /tmp/s2p_check/pptx
# 且第一行里 ConverterQuirks 的四项全为 True（说明装到的确实是 0.8.2）
```

也可以 `.venv/bin/python -m svgpptx ...`，等价；`.venv/bin/svgpptx --version` 看包版本。

### 4. 调用方式

**方式 A：进程内调用（推荐给常驻服务）**

```python
from pathlib import Path
from svgpptx import Converter

converter = Converter()                         # 进程启动时建一次（启动转换子进程，各先转一张自检 SVG）
result = converter.convert_file(Path("in/figure.svg"), Path("out/figure.pptx"))
if result.ok:
    ...   # out/figure.pptx 已写好；result.warnings 里有需要提示用户的事
else:
    ...   # result.error_code（ErrorCode 枚举）和 result.error_message 是原因；目标文件不会被创建或改动
```

- 已有 SVG 文本时用 `converter.convert_text(svg_text, Path("out/figure.pptx"), name="figure")`，其余同上。
- `Converter(ConverterConfig(pixels_per_unit=3.0, jpeg_quality=90, max_svg_bytes=64 * 1024 * 1024, isolation=IsolationConfig(...)))`：各项都有默认值，可只改需要的。
- `convert_file()` / `convert_text()` **不会因为输入有问题而抛异常**，失败一律体现在 `result.ok == False`，原因在 `result.error_code`。
- 目标目录不存在会在转换成功后自动创建。子进程只在自己的私有目录里写；成品由调用方进程拷到目标目录里一个**没有名字**的文件（`O_TMPFILE`），写完才起名并一步改名到目标（不支持无名文件的文件系统上先写隐藏名 `.<名字>.<随机串>.partial.pptx`，失败即删）。所以目标要么是旧文件、要么是完整的新文件，转换失败或任何一方被杀都不会在目标旁边留下半成品。
- 输入文件只打开一次：检查的是这个打开的文件，交给子进程的私有副本也从它拷出，子进程转换前对副本再查一遍大小和标记量——检查之后把路径换成别的文件不起作用。输入是目录、FIFO、设备等非普通文件时立即返回 `input_not_found`（不会阻塞）。
- **每次转换都在子进程里跑，带时间和内存上限**（见下一小节）。同一个 `Converter` 可以在多个线程间共享，同时进行的转换数等于子进程数（默认 2）。
- 服务退出时调用 `converter.close()`（或 `with Converter() as converter:`）结束子进程、清掉它们的临时目录（排队中的调用立即得到 `conversion_failed`「the converter is closed」）；不调用也会在解释器退出时自动清理。父进程被 `kill -9` / `SIGTERM` 时见下面「不留东西」一条。
- 用 gunicorn 等会 fork 的服务器时，**每个工作进程各建一个** `Converter`（fork 之后建）；在 fork 之前建好再继承下来的 `Converter` 会拒绝工作（`conversion_failed`，消息里写明原因）。

**进程隔离与资源上限（`IsolationConfig`，默认开启）**

学生上传的一张坏图或恶意构造的 SVG 不能让服务卡住、吃光内存或拖慢别人。图元个数之类的检查（见 `too_complex`）只能挡住已知的形状，所以真正的保证是：
转换在预先启动的子进程（`svgpptx.worker`）里进行，超时或超内存就连进程一起杀掉，调用方拿到明确的错误码，原位立即补上一个新的子进程（新进程在后台预热，就绪后才分配给调用方）。
**调用方等待的总时间有上限**：`deadline_seconds` 从调用开始计时，排队等空闲子进程的时间和转换时间共用这一份预算；排队超过 `queue_seconds` 仍没有空闲子进程，立即返回 `busy`（接入层可据此回复「稍后重试」）。先到先服务。

| 设置 | 默认 | 含义 |
|---|---|---|
| `workers` | 2 | 子进程个数，也就是同时进行的转换数。每个空闲子进程常驻约 70–160 MB |
| `deadline_seconds` | 30 | 一次调用的墙钟时间上限（排队 + 转换），超过即杀，返回 `timeout`，消息里写明实际用时和其中排队的时间。开发集 50 个文件里最慢的 2.6 秒（余量 11 倍） |
| `queue_seconds` | 10 | 等空闲子进程的最长时间，超过返回 `busy`。调用方最长等待 = `deadline_seconds`（实测 8 线程混合恶意任务：不超过上限 + 0.1 秒） |
| `memory_bytes` | 2 GiB | 单次转换的内存上限，超过即杀，返回 `out_of_memory`。开发集里最吃内存的文件（45 MB 的 SVG）峰值 256 MB，同一子进程连续转完全部文件后 310 MB（余量 6.5 倍） |
| `recycle_bytes` | 384 MiB | 转换结束后子进程仍占用超过这个数就换一个新的（防止长期运行后内存只涨不落） |
| `enabled` | `True` | 设为 `False` 则在调用方进程内转换：**没有任何时间 / 内存上限**，一次只转一个，只用于调试和测试 |
| `python` | `sys.executable` | 启动子进程用的解释器（uWSGI 等把 `sys.executable` 改掉的宿主需要显式指定；若是包装脚本必须 `exec` 解释器） |
| `kill_grace_seconds` | 5 | 父进程已死、子进程又卡在原生代码里时，内核在「期限 + 这么久」后结束它 |
| `restart_seconds` | 1 | 补位的子进程起不来时，下次重试前的等待（逐次加倍） |
| `max_message_bytes` | 4 MiB | 子进程回传的一行超过这么长即视为失常并杀掉（正常结果只有几 KB） |

- 时间：父进程等结果等到期限就 `SIGKILL` 子进程的整个进程组；子进程自己另设了一个 `剩余期限 + 5 秒` 的闹钟（`SIGALRM` 的默认动作，不依赖 Python 解释器还能不能响应），父进程不在了也会结束。
- 内存有两道：(1) 父进程每 50 ms 读一次 `/proc/<pid>/statm`，常驻内存（RSS）超过 `memory_bytes` 即杀；(2) 子进程在加载完库、转完自检图之后给自己设 `RLIMIT_DATA = 当时的数据段大小 + memory_bytes`，由内核即时强制，挡住 50 ms 内来不及看见的一次性大分配（此时库内分配失败，子进程报告 `out_of_memory` 后退出重建）。
  没有用 `RLIMIT_AS`：svg2ooxml 及其依赖启动后就占着约 700 MB 从不触碰的地址空间（RSS 只有 68 MB），按地址空间设限要么误杀要么形同虚设。
- 这些机制只在 Linux 上有（`/proc`、`resource`）。**限制加不上就直接报错**：平台不是 Linux、`setrlimit` 被拒绝、内核不对匿名内存执行 `RLIMIT_DATA`（4.7 之前）、子进程起不来，`Converter()` 都会抛 `IsolationUnavailableError`，不会悄悄退化成不设限。
- **不留东西**（每条都有测试，在私有 `TMPDIR` 里核对）：
  - 子进程只写自己的私有目录 `$TMPDIR/svgpptx_worker_*`（它的 `TMPDIR` 和工作目录都指向这里；输入副本 `input.svg`、成品 `result.pptx` 也在这里），每次转换后清空，子进程被杀或被替换时整个删除。目标目录里不会出现任何中间文件。
  - 子进程在所有退出路径上自己删目录：正常结束、管道关闭、`SIGTERM` / `SIGHUP`、以及**父进程死亡**（`PR_SET_PDEATHSIG`，并核对父进程号，父进程在设置之前就死了也能发现）。父进程在转换中途被 `kill -9` 或 `SIGTERM`：子进程立即结束（不等转换完成、不等期限），目录删除，目标目录没有任何文件。
  - 唯一的例外：父进程被杀的那一刻子进程正卡在原生代码里（解释器得不到执行机会），它由内核闹钟在「期限 + `kill_grace_seconds`」内结束，目录来不及删；**下一个 `Converter` 启动时会清扫**同一用户、记录的属主进程（`.owner`：进程号 + 启动时刻）已经不在的 `svgpptx_worker_*` 目录。属主还活着的目录、没有属主记录的目录、别的用户的目录一概不碰，同一台机器上可以同时跑多个 `Converter`。
  - 子进程输出再多也不占调用方内存：协议行有长度上限，stderr 每行只留前 2000 字节、每次转换最多转发 200 行；结束子进程不会被仍然占着管道的其他进程拖住（`close()` 实测 < 5 秒）。
- 子进程里的日志记录会原样转到父进程同名的 logger（`svgpptx.*`、`svg2ooxml.*`），库直接写到 stdout / stderr 的内容以 `WARNING` 记到 `svgpptx.isolation`。跨进程传递的只有 JSON（设置、任务、结果、日志），不反序列化任何对象。
- 子进程异常退出（段错误等）返回 `conversion_failed`，消息只有退出状态；它打印的内容在日志里（`svgpptx.isolation`），不进面向用户的消息。
- 正常文件的开销：开发集 50 个文件顺序转换，隔离前后 p50 0.28 s / 0.28 s，p95 1.43 s / 1.47 s；`Converter()` 构造约 0.5 秒（两个子进程并行预热）。
- `result.to_record()` 得到一个扁平、可 JSON 序列化的字典（命令行写进 `pptx_records.jsonl` 的就是它）。

**方式 B：命令行（批处理，或不想在服务进程里加载这些库）**

```bash
.venv/bin/svgpptx OUT_DIR SVG文件或目录 [更多...] [--force] [--pixels-per-unit 3] [--max-svg-mb 64] [--timeout-seconds 30] [--memory-mb 2048]
```

- 输出：`OUT_DIR/pptx/<SVG 文件名去掉扩展名>.pptx`，并向 `OUT_DIR/pptx_records.jsonl` **追加**一行记录（重转同一文件会有多行，取最后一行）。
- 给目录时只取该目录下的 `*.svg`，不递归；不是 SVG 文件或目录的参数会被跳过并给出警告。
- 已存在的 `<name>.pptx` 会跳过，`--force` 覆盖。
- 退出码：`0` 全部成功；`1` 至少有一个文件失败（其余文件照常转完）；`2` 一个 SVG 文件都没找到。
- 每次启动有固定开销（加载库 + 转一张自检 SVG）。命令行同样在子进程里转换，`--timeout-seconds`（默认 30）与 `--memory-mb`（默认 2048）对应上面的两个上限。
- 同名文件会互相覆盖：不同来源的同名 SVG 要用不同的 `OUT_DIR`。

### 5. 结果字段（两种方式是同一份）

`ConversionResult` 的字段，`to_record()` 的键与之同名（`error_code` 与 `warnings` 在记录里是字符串）：

| 字段 | 含义 | 建议处理 |
|---|---|---|
| `ok` | 是否转换成功 | `False` 时向用户报错，不提供下载 |
| `error_code` / `error_message` | 失败原因（仅失败时有）；`error_code` 取值见下 | 记日志；按 `error_code` 给用户提示 |
| `warnings` | 成功但值得提示的事，取值见下 | 非空时建议记日志或提示"建议核对" |
| `name`、`source`、`target` | 文件名（不含扩展名）、输入路径（`convert_text` 时为空）、输出路径 | |
| `seconds` | 耗时 | 监控用 |
| `stats`（记录里直接展开为同级的键） | 产物大小与各项改写 / 修复的命中次数 | 监控；排查画面问题时才用得上 |

`stats` 里的键：`svg_bytes`、`prepared_bytes`、`pptx_bytes`；`shapes`、`pictures`、`text_shapes`（产物里的形状 / 图片 / 文本框数量）；
`images`、`images_cropped`、`images_shrunk`、`image_uses_inlined`、`images_baked`、`images_external_dropped`、`images_unreadable`、`bitmaps_restored`（经占位图转换后写回原字节的图片数）；
`css_styled`、`markers_inherited`、`texts_split`、`texts_rotation_tagged`、`script_runs_marked`、`xml_recovered`、`root_rels_added`；
`line_ends_fixed`、`marker_shapes_removed`、`marker_shapes_kept`、`gradients_fixed`、`texts_rotated`、`script_runs`、`text_space_attributes_removed`、`text_runs_decoded`、`text_runs_planned`、`east_asian_runs`（文字修正，见下表）；
几何改写（按浏览器的画法处理形状与路径）：`shapes_removed`（浏览器不会画的形状，如负宽高、零尺寸、`points` 含坏记号，转换前已删掉）、`paths_truncated`（路径数据中途出错，只画到出错前，与浏览器一致；这是输入有问题的信号，想提示用户时看这个键）、`geometry_rewritten`、`rects_as_paths`（非等比缩放下的圆角矩形改写为带椭圆弧的路径）、`transforms_rewritten`（CSS `transform` / `transform-origin` 等折算成一个矩阵）、`transforms_ignored`（写法无效而被忽略的 `transform` 属性）、`shapes_invalid`（`shapes_removed` 中因值无效而删的部分，不含合法的零尺寸）、`unsupported_check_errors`（出错的不支持特性检测器个数；检测器报错不会让转换失败，但对应特性可能漏报）；
输入防护：`unsupported`（用到的不支持特性名单）、`text_clipped`（路径文字中落在路径之外、未画出的字符数，见同名警告）、`external_fonts_dropped`（被去掉的网络字体 / `@import` 个数，只是统计、不出警告）、`groups_collapsed`（合并掉的包装 `<g>`）、`numbers_invalid`、`numbers_clamped`、`canvas_scaled`（画布超过幻灯片上限被整体缩小）、`dashes_dropped`（过密或无效的虚线改画实线的条数）、`values_clamped`（包内被夹回 DrawingML 取值范围的整数个数）。
（完整名单以 `engine.py` 里 `Engine.convert()` 写出的 `stats` 为准；测试 `tests/test_readme.py` 核对本节、错误码表和警告表没有漏项。）

`error_code`（`svgpptx.ErrorCode`）：

| 取值 | 原因 |
|---|---|
| `input_not_found` | 文件不存在、读不了，或不是普通文件（目录、FIFO、设备；立即返回）（命令行传入不存在的路径会在收集阶段被跳过，不会走到这里） |
| `input_too_large` | 文件超过 `max_svg_bytes`（命令行 `--max-svg-mb`，默认 256 MiB，读文件之前按大小判定，消息里有实际大小和上限）；或 `data:` 内嵌数据之外的标记超过 4 MiB（解析之前按字节流统计：`style` 等所有属性值都算，只有 `href` / `src` / `url(` 里 `data:…,` 之后的 base64 内容不算；最大的开发集文件是 70.6 KB）；或改写之后交给 svg2ooxml 的文档仍超过 20 MiB（它自身的上限；大位图此时已不在文档里，见下） |
| `not_utf8` | 文件不是 UTF-8 文本 |
| `invalid_svg` | 内容不是 SVG 文档（容错解析也解析不出 `<svg>` 根） |
| `empty_svg` | 没有可画的东西：空文件、被截断的 SVG、只有定义 |
| `output_not_writable` | 目标目录建不出来或写不进去 |
| `nesting_too_deep` | 嵌套的代价太大：元素超过 2000 层；或合并包装 `<g>` 之后仍超过 200 层；或「每个图形与组 × 2^(外面套的组数)」之和超过 2^21（svg2ooxml 的 `Group.bbox` 就是这样重复计算的，`<use>` 指向的内容照算）而这些组带 `clip-path` / `mask` / `filter` 等无法合并。浏览器画得出来，但这样的输入不是正常的图。消息里有实测值、上限和配置项名 |
| `too_complex` | 这张图要 svg2ooxml 做的工作量过大。`error_message` 一律写明**数的是什么、实测值、上限值和配置项名**，例如 `the SVG draws 12,400 shapes, texts and pictures (…), over the limit of 10,000 (max_drawn)`。全部上限在 `svgpptx.Limits`（`ConverterConfig.limits`），都按「实际画出来的内容」统计（`<use>` 展开后计数，防引用炸弹）。**上限偏向放行**：每一项都用「该项最费时的那类文档」实测过（`tools/calibrate_limits.py`，结果见 `Limits` 各行注释），只拒绝实测约 10 秒以上或 1 GiB 以上的输入，同时每一项至少是开发集最大值的 5 倍；比大型真实图再大一倍的图也能转换（`tests/test_realistic_limits.py`）。几项同时接近上限时仍可能超时，那由 `timeout` 兜底。各项：绘制的图形 1 万个（开发集最大 782；文字拆成多个文本框后再数一次，marker 在每个顶点上画出的图形也算）、元素 25 万、路径坐标点 45 万（曲线 / 弧按 2.5 倍计）、文字片段（tspan 与逐字符坐标）全图 1.2 万 / 单个 `<text>` 1 万、文字 400 万字符、样式规则数 × 元素数 700 万、单个渐变 5000 个色标、色标总量 12 万（每个使用它的图形各算一次）、渐变与图案定义 3000 个、`clip-path` / `mask` / `pattern` 的内容 × 引用它的图形数 5 万、滤镜总量 4500（模糊按半径加权）；内嵌位图按文件头里的宽 × 高统计（解码之前）：单张 1 亿像素、全图 10 亿像素（解码每百万像素 12 毫秒、4.4 MB；开发集最大单张 420 万、全图 2410 万像素，60 张 2048×1152 是 1.42 亿）。通过 `<use>` 继承的填充只算到它真正到达的图形上（一个带渐变的图标不会让全图 1200 个文字都按渐变计）。循环引用的 `<use>`（引用自己所在的组）按浏览器的做法不画，不算错误 |
| `busy` | 所有子进程都在忙，等了 `IsolationConfig.queue_seconds`（默认 10 秒）仍没有空闲的。与这张图无关，对用户：稍后重试（接入层可回 503 + Retry-After） |
| `timeout` | 这次调用超过 `IsolationConfig.deadline_seconds`（默认 30 秒，含排队时间），子进程已被杀掉；消息写明实际秒数。对用户：这张图太复杂，无法转换 |
| `out_of_memory` | 单次转换的内存超过 `IsolationConfig.memory_bytes`（默认 2 GiB），子进程已被杀掉。对用户：同上 |
| `conversion_failed` | 转换过程本身出错（含子进程异常退出、`Converter` 已关闭），详见 `error_message` |

`warnings`（`svgpptx.ConversionWarning`）：

| 取值 | 含义 |
|---|---|
| `xml_recovered` | SVG 不是合法 XML，按容错规则解析的；结果通常是完整的，但建议核对 |
| `external_images_dropped` | 有按路径 / URL 引用（非内嵌）的图片被去掉，画面会缺图 |
| `unreadable_bitmaps` | 有内嵌位图的数据已损坏或被截断，无法解码；这些位图一律被去掉（不画黑块、不画占位），其余内容照常转换。统计里 `images_unreadable` 是被去掉的张数；后端应提示用户这张图缺图 |
| `invalid_geometry` | 输入里有**无效**的几何值，画面有一部分被丢掉或没有按写的变换：路径数据中途出错（只画到出错前，`paths_truncated`）、形状因值无效被删（负宽高 / 负半径、`points` 或宽高里有坏记号，`shapes_invalid`）、`transform` 属性写法不合 SVG 语法而被忽略（如 `rotate(30deg)`，浏览器同样按没写处理，`transforms_ignored`）。合法的零尺寸、缺省宽高、零长度弧不触发（它们本来就不画，是正常的 SVG） |
| `text_clipped` | 沿路径排的文字（`textPath`）有一部分落在路径之外（起点之前或终点之后）。浏览器不画这些字，转换结果里也不画，但**不会悄悄丢掉**：统计里 `text_clipped` 是没画的字符数。对用户：这条曲线文字被路径长度截断了，原图在浏览器里也是这样；要显示全，请加长路径或缩小字号 |
| `unsupported_feature` | SVG 用到了转换器画不出来的特性（名单在统计的 `unsupported` 里，如 `word-spacing`）；其余内容照常转换，这些特性对应的画面会与浏览器不同，建议提示用户核对 |

### 6. 输入要求

- UTF-8 编码的 SVG（带 BOM 也可），每个 SVG 生成一页幻灯片，页面比例取 SVG 的 `viewBox`。
- 位图必须以 base64 内嵌（`data:image/...;base64,`）。指向路径、`file://`、`http://` 的图片会被**直接去掉**（`stats` 里 `images_external_dropped` 计数，同时出 `external_images_dropped` 警告）。
- 嵌套：12 层以内的 `<g>` 照原样变成 PPT 组；更深处没有 `clip-path` / `mask` / `filter` / `id` 被引用等实质内容的包装组会被合并进父级（`transform` 相乘、可继承属性下推、单子元素时 `opacity` 相乘），统计里 `groups_collapsed` 是合并个数。工作量仍超预算时，12 层以内的包装组也会被合并（先 6 层、再 3、1、0 层）；还是太深的输入返回 `nesting_too_deep`。合并不改变画面：子元素相对父级的值（`font-size="50%"` / `1.5em`）先乘出来再下推，`larger` / `bolder` / `ex` / `calc()` 这类算不出来的就保留该组。同一个组里超过 1000 个图形时，按原顺序每 250 个包进一个 `<g>`（svg2ooxml 对同组图形两两比较，3990 个平铺要 10 秒，分组后 2.6 秒）。切分不改变写到幻灯片上的内容：组里全是图形时，原组的属性（`opacity`、`transform`、`clip-path`、可继承属性等，`id` 除外）移到每一段上——svg2ooxml 只对「直接子元素都是图形」的组把组的 `opacity` 写进每个图形的 alpha，隔一层就丢；组里还有子组时属性留在原组上，行为与不切分时相同（`tests/test_wide_groups.py` 逐图形比较切与不切的结果：数量、顺序、位置、填充、alpha）。DrawingML 没有组级的透明度 / 滤镜 / 蒙版 / 混合模式，组的 `opacity` 只能写成每个图形的 alpha：图形互不重叠处与浏览器一致，重叠处浏览器只显示上层（整组合成后再半透明），幻灯片上两层互相透出——切不切都一样。
- 数值：`NaN`、`inf`、写法不合法的数一律按浏览器的做法处理——属性无效被忽略（`transform` 无效即不变换，`tspan` 的坐标列表无效即忽略，宽高无效则该形状不画，路径画到出错处），出 `invalid_geometry` 警告（`numbers_invalid`）；单个长度溢出（`1e309`）视为极大，夹到 ±1e9（`numbers_clamped`）；`stdDeviation`/`numOctaves`/`order` 夹到 500/16/32（再大会让 svg2ooxml 耗尽内存）。画布宽高或 `viewBox` 为零得 `empty_svg`，为负或不合法则忽略；画布超过 5376 px（56 英寸，PowerPoint 的上限）时整体缩小（`canvas_scaled`）。包内超出 DrawingML 取值范围的整数被夹到范围内（`values_clamped`）。过密的 `stroke-dasharray`（一条描边超过 3000 段，写在图形、祖先或 `<use>` 上都算，单位按 svg2ooxml 的读法折算）改画实线，浏览器不认的写法（含负数）按没写处理（`dashes_dropped`）。`viewBox` 的宽或高小于单精度浮点最小值（如 `1e-320`）视为零：根元素得 `empty_svg`，嵌套的 `<svg>` 不画，`symbol` / `marker` / `pattern` 清空。只写了 `width` 或只写了 `height` 的大画布同样缩小（缺的一边取 `viewBox`，没有 `viewBox` 取 800 × 600，与 svg2ooxml 定幻灯片尺寸的规则一致）。
- 转换过程不访问网络、不在目标目录与临时目录之外写文件（含 `~/.cache`）；网络字体和 `@import` 会被去掉（svg2ooxml 本来也不会去下载，画面不变），只在统计里记 `external_fonts_dropped`，不出警告。
- 文件大小上限默认 256 MiB（模型输出的文件可达 100 MB，几乎全是内嵌位图）；其中 `data:` 之外的标记不超过 4 MiB。实测（默认配置，2048×1152 的噪声图）：100 MB 6.5 秒、子进程峰值 479 MB；150 MB 9.7 秒 / 672 MB；250 MB 15.7 秒 / 1053 MB；调用方进程始终约 45 MB（文件是流式拷给子进程的）。默认 2 个子进程，最坏情况合计约 2.1 GB。
- **大位图不经过 svg2ooxml**：svg2ooxml 遇到超过 10,000,000 字节的属性值会写出空白幻灯片，文档超过 20 MiB 则拒绝——一张 2336×1752 的 PNG 就超了。所以我们自己的位图处理（裁剪、按显示尺寸降采样）做完之后，`data:` URI 超过 64 KB（`stand_in_bytes`）的位图换成同格式、同像素尺寸的几 KB 占位图交给 svg2ooxml，转换完再按内容哈希把原图字节写回 `ppt/media/*`（统计项 `bitmaps_restored`）：显示尺寸够大的图**原样进入 PPTX，不重新编码**。占位图若没有原样回来（svg2ooxml 重绘了它），转换以 `conversion_failed` 结束，不会交付空白图片。svg2ooxml 会重绘的位图（`mask` 之下、模糊或调色滤镜之下、`pattern` / `marker` / `clipPath` 内）不换，行为与以前相同。
- **位图上的滤镜**：阴影类滤镜（`feDropShadow` 及其惯用写法）svg2ooxml 原样放图、不画阴影，保持不变；`feComposite` 一类（模型常写的边缘清理 `feMorphology` + `feGaussianBlur` + `feComposite`）svg2ooxml 会把图片换成 64×64 的灰块，我们改为去掉滤镜、原图照画，并以 `unsupported_feature`（`filters.feComposite` 等）告知。`<symbol>` 里的位图（svg2ooxml 不画）在转换前展开成组。
- svg2ooxml 写出空白幻灯片而文档明明有可画内容时，返回 `conversion_failed`（写明应画的数量），不再误报 `empty_svg`。
- 控制字符（XML 不允许的字符）在容错解析时被去掉，不会让转换失败。`clipPath` / `mask` 里的 `<polygon>` / `<polyline>` 在转换前改写成等价的 `<path>`（svg2ooxml 0.8.2 在这里会抛 `TypeError`）。

## 上线前要知道的

- **没有在真 PowerPoint 里打开验证过。** 目前所有核对都是在 LibreOffice 里做的。上线前请用 PowerPoint（以及学生常用的 WPS）各打开几张确认。
- **许可证：svg2ooxml 是 AGPL-3.0。** 作为网络服务提供给用户时，要能向使用者提供本服务的对应源码（含本目录的改动）；不方便公开就需要购买它的商业授权。
- **字体**：SVG 里用的网络字体（Open Sans、Tinos、Playfair Display 等）在没装这些字体的电脑上会被替换，字宽会有出入。
- **输入来自不可信用户时**：解析 XML 时不解析外部实体、不联网；非内嵌的图片引用在转换前就被去掉（底层库否则会把服务器本地的图片文件读进产物）。
  上传大小请在接入层自己限制（包内 `max_svg_bytes` 只是兜底）。单次转换的超时与内存上限包里已有（见「进程隔离与资源上限」），排队也有上限：所有子进程都忙时新的调用最多等 `queue_seconds`，然后得到 `busy`。

## 人工核对（可选）

```bash
# 用 LibreOffice 渲染 OUT_DIR/pptx/*.pptx，并和 OUT_DIR/render/ 或 OUT_DIR/preview/ 里的同名参考图并排
.venv/bin/svgpptx-check OUT_DIR      # 结果在 OUT_DIR/pptx_compare/，相似度在 OUT_DIR/pptx_render_scores.jsonl
```

可选参数：`--reference-dirs`（参考图所在的子目录，默认 `render preview`）、`--timeout`（LibreOffice 允许的秒数，默认 900）。
相似度只能发现大面积损坏，**不能代替看图**。需要 `soffice`。

## 转换前的改写（`svgpptx/prepare.py` 的 `prepare_svg()` 按下表顺序调用）

| 模块 | 改写 | 原因（svg2ooxml 0.8.2 的行为） |
|---|---|---|
| `lenient` | 非法 XML 按浏览器的 HTML5 规则容错解析（记录里 `xml_recovered: true`） | 模型写的 SVG 偶有 `&times;`、漏引号、标签不配对；libxml2 的容错会丢掉出错点之后的半张图 |
| `css` | `<style>` 规则和 `style` 属性按层叠规则写成普通属性；字重 600 写成 700 | 通过 CSS 给的 `text-anchor` 被忽略、父级 `font-size` 压过 tspan 自己的；600 不算粗体 |
| `text` | 按 SVG 规则折叠文字里的空白 | 源码换行缩进时，行内片段后的空格被吃掉（"Reasoning:Let"） |
| `tspans` | 把继承来的 `text-anchor` 写到每个 `<text>` 上 | 只认写在 `<text>` 自身上的 |
| `bitmaps` | 位图按矩形 `clip-path` 裁好；按 `preserveAspectRatio`（meet/slice 及各种对齐）裁切或缩框 | "裁剪 + 外层缩放"的位置算错；`preserveAspectRatio` 被忽略，直接拉伸 |
| `bitmaps` | 位图降采样到"每个显示单位 3 像素"（`--pixels-per-unit`） | 拒收超过 20MB 的 SVG |
| `bitmaps` | 展开引用位图的 `<use>` | 通过 `<use>` 摆放的位图被丢掉 |
| `bitmaps` | 旋转/斜切的位图把变换烤进像素（透明底） | 被拉伸进包围盒；PPT 的图片本身不支持斜切 |
| `markers` | 把继承来的 `marker-*` 写到每条线上；给每条带箭头的线一个唯一 `<title>` | 写在 `<g>` 上的箭头全部丢失；`<title>` 会被带到线和它的箭头轮廓上，后处理靠它认领轮廓 |
| `text` | `<tspan x dy>` 分行的文字拆成每行一个 `<text>`（行内可带样式片段） | 多行文字放错位置 |
| `tspans` | 嵌套 tspan 展平；`dx` 间距换成空格 | 公式一类的嵌套/位移片段丢失或跑位 |
| `text_baseline` | 上下标（`dy` / `baseline-shift`）去掉位移，位移量随文字段传到后处理（见下表“基线”一行） | 带 `dy` 的片段被拆成独立文本框并丢掉对齐 |
| `text` | 旋转文字改为"正放在锚点处"，角度记在 `<title>` 里 | 旋转丢失；旋转写在 `<text>` 上时还会把各片段的样式压平 |

## 转换后的修复（`package.py` 的 `repair_package()` → `slide_fixes.py`、`text_fixes.py`）

箭头和渐变几项由启动时转一张自检 SVG 决定，svg2ooxml 以后修好了会自动停用。

| 修复 | 原因 |
|---|---|
| 补 `_rels/.rels` | PyPI 上的 0.8.2 漏打了这个模板文件，产物任何软件都打不开 |
| 对调线的 `headEnd` / `tailEnd` | `marker-end` 被写到了线的起点，箭头全部反向 |
| 箭头轮廓识别成原生线端样式（三角/燕尾/开口/圆点/菱形 × 小中大）并删掉轮廓 | 工具另画一份箭头轮廓，而自带的类型和大小分类不准 |
| 认不出的自定义箭头（或颜色与线不同的）保留轮廓：终点端转回 180°，去掉误套的线条描边，取消原生线端 | 终点端轮廓方向相反；轮廓被套上线条的描边 |
| 线性渐变角度改为 `90° − 原值` | 角度写反（横向渐变条变竖向） |
| 文本框绕锚点旋转、删除漏进文字的记号并缩回宽度 | 配合预处理的旋转记号 |
| 文字段记号还原成原生上标/下标（`a:rPr baseline`） | 配合预处理记下的位移量 |
| 删掉 `a:t` 上的 `xml:space` 属性（空格留在文字里）；统计键 `text_space_attributes_removed` | svg2ooxml 给首尾带空格的文字段写了 `xml:space="preserve"`，ECMA-376 不允许 `a:t` 带属性，XSD 校验报错 |
| 含中日韩字符的文字段补写东亚字体 `a:ea`（保留 svg2ooxml 写的 `a:latin`）：优先取 SVG `font-family` 列表里第一个中日韩字体（如 SimSun、Microsoft YaHei、Noto Sans SC、思源系列或中文字体名），否则按文字和字体类别取默认值（汉字：衬线 SimSun、无衬线 Microsoft YaHei、等宽 SimHei、手写 KaiTi；假名 Yu Mincho / Yu Gothic；谚文 Batang / Malgun Gothic；完全没写 font-family 按衬线处理）；统计键 `east_asian_runs`。做法：预处理把 svg2ooxml 会丢的文字属性写成字符里的标记（Unicode 非字符 U+FDD0..U+FDD2，见 `text_marks.py`），转换后从幻灯片里读回并删掉；`text_runs_decoded` / `text_runs_planned` 是带标记 / 被修正的文字段数 | svg2ooxml 只把第一个字体写成 `a:latin`，主题里也没有东亚字体，PowerPoint 只能自己猜中文用什么字体 |
| 文字里的空白完全按浏览器（Chromium）的规则在预处理里算好（`text_space.py`）：默认折叠（跨 tspan、跨嵌套层级，首尾不留），`xml:space="preserve"` 和 CSS `white-space: pre / pre-wrap / break-spaces` 全部保留（换行、制表符各算一个空格，不换行）；`white-space` 声明优先于 `xml:space`，两者只认写在 `<text>` / `<tspan>` 上的（Chromium 如此）；U+00A0、U+2003 等 Unicode 空格是普通字符，逐个保留。算好的每个空格都以替身字符交给 svg2ooxml，转换后还原（计入 `text_runs_decoded`）；`<text>` 里的 `<title>` / `<desc>` 不再被当成文字 | svg2ooxml 自己的空白处理与浏览器不一致：缩进的源码里行内 tspan 后面的空格会丢，preserve 文本里的换行变成第二行，连续的不换行空格被并成一个，`<title>` 会混进文字 |
| 字距 `letter-spacing` 按浏览器的计算值写到每个文字段的 `a:rPr spc`（百分之一磅，px × 75）：`em` / `%` 按声明它的那个元素的字号，继承自 `<g>`，`<tspan>` 可以各有各的值，随变换缩放；行内 `<tspan dx>` 的间隔写成前一个字符的字距（不再用空格凑），文字最前面的 `dx` 平移整段，`dx` 列表也保持为一个文本框（`text_spacing.py`、`text_flow.py`） | svg2ooxml 只认写在 `<text>` 上的 `letter-spacing`，`em` 按固定字号算，`<g>` / `<tspan>` 上的被忽略；`dx` 之前用不换行空格近似，宽度不准 |
| 基线按浏览器实测值处理（`text_baseline.py`）：`dominant-baseline` / 写在 `<text>` 上的 `alignment-baseline`、`baseline-shift` 折算进文本框位置（central 0.35 em、middle 0.264 / 衬线 0.223 em、hanging 0.72 em、mathematical 0.45 em、text-before-edge 0.9 em…，等宽字体另有一组）；`<tspan>` 上的 `dy`、`baseline-shift`（sub / super / 长度 / em / %）、`alignment-baseline` 写成该文字段的 `a:rPr baseline`，位移量与 SVG 一致（不再统一成 −25 % / +30 %），`dy` 之后的文字保持下沉；转换器不再占用任何私用区字符 | svg2ooxml 只认三种基线且偏移量与浏览器不同，`text-top` / `text-bottom` 被误移，`alignment-baseline` 与 em 单位的 `baseline-shift` 被忽略；之前上下标的位移是固定值，U+E000 / U+E001 被当作内部记号吃掉 |
| 文字位置的单位先换算成用户单位（`text_position.py`）：`x` / `y` / `dx` / `dy` 的百分比按视口（有 viewBox 按 viewBox）、`em` 按所在元素自己的字号、pt / pc / in / cm / mm 按 CSS 换算；`<text>` 上单个 `dx` / `dy` 并入 `x` / `y` | svg2ooxml 把带单位的坐标当成裸数字（`50%` = 50 px、`2em` = 2 px） |
| 通过 `<use>` 画出的文字先展开成普通的组（`text_uses.py`）：目标是 `<text>` 或含文字的 `<g>` / 无 viewBox 的 `<symbol>` 时，写成 `transform` + `translate(x, y)` 包住目标副本 | svg2ooxml 丢掉 `<use>` 的 `x` / `y`，被引用的组里的文字整个丢失 |
| 文字样式按浏览器的计算值改写（`text_style.py`、`css_font.py`）：`font-size` 一律写成 px（缺省 16 px、关键字、em / %、larger / smaller）；CSS 的 `font` 简写、`font-variant-caps`、`text-decoration-line`、`text-transform` 在层叠时展开；小型大写、下划线 / 删除线（含线型与颜色、从 `<g>` 传下来的装饰）、`fill=none`、隐藏的 `<tspan>` 按文字段写进 `a:rPr`；`currentColor`、带 alpha 的颜色、`oblique <角度>`、`text-anchor=inherit` 先解析；`display:none` / `visibility:hidden` 的文字不输出；`text-transform: uppercase` 写成 `a:rPr cap="all"`、字符保持原样（可编辑的仍是作者输入的文字），`lowercase` / `capitalize` 在 DrawingML 里没有对应属性，只能改写字符（土耳其语 / 阿塞拜疆语的 i 按 `xml:lang` 处理）；下划线颜色取声明 `text-decoration` 的那个元素的填充色（Chromium 对 SVG 文字忽略 `text-decoration-color`，这里同样忽略）；`opacity` 逐层相乘（`<tspan>`、`<text>`、各级 `<g>`，再乘 `fill-opacity`）写成每段文字的 `a:alpha`；`font-size` 里的 `calc()` / `min()` / `max()` / `clamp()` 先算出 px（含 vw、`var()` 等算不出的按继承字号并报 `text.font-size-expression`）；`unicode-bidi` 用 Unicode 双向控制字符（RLO / LRO … PDF 等）写在文字里，存储顺序仍是逻辑顺序（逐字定位的文字里的 override 报 `text.bidi-override`）；含希伯来文、阿拉伯文、泰文、天城文等复杂文种的文字段补写 `a:cs` 字体 | svg2ooxml 不写缺省字号（PowerPoint 按 18 pt 画）、不认字号关键字与 `font` 简写，装饰和小型大写只认写在 `<text>` 上的，`fill=none` 的文字被画成黑色，隐藏的文字照样输出 |
| 逐字符定位的文字（`x` / `y` / `dx` / `dy` 列表）按 SVG 的 chunk 规则拆成普通文字（`text_chunks.py`）：每个带绝对坐标的字符起一个文本框并按 `text-anchor` 对齐，chunk 内的 `dx` 写成字距、`dy` 写成基线位移；已知字宽的字体（Arial / Times New Roman / Courier New 及其等宽度替代，`text_metrics.py`）里只是重述笔位的坐标（PDF 导出的 SVG）合并成一个文本框；把笔往回拉过前一个字符的 `dx`（上标下面再排下标）另起一个文本框，位置按字宽表算出 | svg2ooxml 每个字形一个左对齐的文本框，`text-anchor` 被忽略；负的字距在 LibreOffice 里不能把笔往回拉 |
| `textLength`（写在 `<text>` 或 `<tspan>` 上）换算成字距（`text_length.py`）：（指定长度 − 自然宽度）÷（字符数 − 1），加在除最后一个字符以外的每个字符后面，与已有的 `letter-spacing` 相加；`lengthAdjust="spacingAndGlyphs"` 也按字距处理（长度一致，字形不拉伸）。自然宽度取自字宽表，未收录的字体有误差 | svg2ooxml 把字距写成千分之一 px（应为百分之一磅），字符被拉开十几倍 |
| 竖排文字（`writing-mode` 为 `tb` / `vertical-rl` / `vertical-lr` / `sideways-*`）是一个自上而下的文本框（`text_encode.paragraph_plan` + `text_runs._stand_up`）：宽 1.5 em、以 x 居中、从 y 开始（`text-anchor` 沿列方向生效），`a:bodyPr vert="eaVert"`（拉丁字母顺时针转 90°，汉字直立）；`text-orientation: upright` 写成 `wordArtVert`，`sideways` 写成 `vert` | svg2ooxml 的文本框仍是横排的位置和尺寸，`vertical-lr` 被写成自下而上（`vert270`） |
| 希伯来文 / 阿拉伯文只按 `text-anchor` 和 `direction` 对齐（`text_encode.paragraph_plan`）：文档方向为 ltr 时 start 左边缘在 x、end 右边缘在 x，不加 `rtl`；`direction="rtl"`（可继承自 `<g>`）时对齐方向镜像并写 `rtl="1"` | svg2ooxml 见到这些文字就标成从右到左并把对齐方向反过来，文本框却按从左到右放置，文字偏出一个文本框的宽度 |
| 沿直线路径的文字（`<textPath>` 引用的路径是一条直线）改写成普通文字（`text_path.py`）：放在 `startOffset` 指定的点上，按路径方向旋转，按 `text-anchor` 对齐，保留 `<tspan>` 和样式。沿曲线的文字（`text_path_pieces.py`）切成若干段直的文字：每段尽量长，只要它的基线（该段下面的弦）离曲线不超过 0.08 em；每段是一个普通的可编辑文本框，从它第一个字符在路径上的位置开始，按弦的方向旋转。平缓的曲线只有一两段，很紧的圆弧每两三个字母一段；字符在路径上的位置按字宽表计算 | svg2ooxml 生成一个位于幻灯片原点的艺术字文本框，远离路径 |

转换时传的策略：`image.colorspace_normalization=skip`（默认会丢位图透明通道）；
`geometry.simplify_paths=False`、`detect_preset_shapes=False`（默认会把 16 段以上的折线按 1–1.5px 容差拟合成曲线，小图标走形）。

## 核对方式与现状

- **没有在真 PowerPoint 里打开验证过**，核对只在 LibreOffice 里做。
- 字体：SVG 用的网络字体（Open Sans、Tinos、Playfair Display 等）在没装这些字体的电脑上会被替换，字宽会有出入。
- 每项特性"做到什么程度、怎么验证、哪些是已知近似"不在本文里列举，统一记在特性表 `acceptance/features.toml`
  （由后续任务创建，目前尚不存在），验收阈值见已冻结的 `acceptance/thresholds.toml`。
- 上游 SVG 自身的问题不在本工具范围：内嵌位图 base64 损坏、模型把图画错等。
