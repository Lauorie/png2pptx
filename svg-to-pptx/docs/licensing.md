# AGPL 的处理建议

> 声明：本文不是法律意见，作者不是律师。结论请交学校法务或知识产权部门确认后再执行。
> 写于 2026-12-11。

## 结论

**建议：按 AGPL 合规上线——把 `svgpptx` 的完整源码公开，并在服务页面上放源码链接。**
成本接近零（本项目的 `pyproject.toml` 已经声明 `AGPL-3.0-only`，代码里没有不能公开的内容），
而且无论条款怎么解释都站得住。

**备选：** 如果学校不愿意公开源码，向作者申请教育机构授权（见下文"备选方案"）。

**不建议：** 不公开源码、也不取得商业授权就上线。

## 事实

| 事实 | 依据 |
|---|---|
| `svg2ooxml` 0.8.2 的许可证是 `AGPL-3.0-only`，另有商业授权 | 已安装包的 `METADATA`：`License-Expression: AGPL-3.0-only`；随包文件 `licenses/LICENSE`、`licenses/LICENSE-COMMERCIAL.md` |
| `svgpptx` 通过 `import` 直接调用它，同一进程 | `src/svgpptx/api.py:25`：`from svg2ooxml.core.pptx_exporter import SvgToPptxExporter` |
| `svgpptx` 没有改动 `svg2ooxml` 的源码，也没有运行时打补丁；所有修正都在调用前（改 SVG）和调用后（改 PPTX）做 | `src/svgpptx/` 中只有上面这一处引用 |
| 部署方式是校内网络服务：学生上传图片，拿回 PPTX，不拿到程序本身 | 用户说明 |
| 上游的 PNG→SVG 步骤是另一个程序，通过 SVG 文件交接 | 目录结构 |

## 条款原文

AGPL-3.0 全文取自 SPDX 许可证库
（`https://raw.githubusercontent.com/spdx/license-list-data/main/text/AGPL-3.0-only.txt`，
2026-12-11 下载，sha256 `d8a6cc31abc16b6748c7a21f21611f5a1ec33f67d22ca23d7da1c19b95496bee`）。
以下均为原句。

**第 0 条，什么算"修改"和"基于"：**

> To "modify" a work means to copy from or adapt all or part of the work in a fashion requiring
> copyright permission, other than the making of an exact copy. The resulting work is called a
> "modified version" of the earlier work or a work "based on" the earlier work.

**第 0 条，网络交互本身不算分发：**

> To "convey" a work means any kind of propagation that enables other parties to make or receive
> copies. Mere interaction with a user through a computer network, with no transfer of a copy, is
> not conveying.

**第 13 条，AGPL 特有的网络服务义务：**

> Notwithstanding any other provision of this License, if you modify the Program, your modified
> version must prominently offer all users interacting with it remotely through a computer network
> (if your version supports such interaction) an opportunity to receive the Corresponding Source of
> your version by providing access to the Corresponding Source from a network server at no charge,
> through some standard or customary means of facilitating copying of software.

**第 5 条，独立作品放在一起不受传染（"聚合"）：**

> A compilation of a covered work with other separate and independent works, which are not by
> their nature extensions of the covered work, and which are not combined with it such as to form
> a larger program, in or on a volume of a storage or distribution medium, is called an
> "aggregate" [...] Inclusion of a covered work in an aggregate does not cause this License to
> apply to the other parts of the aggregate.

**作者自己的说法**（随包 `LICENSE-COMMERCIAL.md`，"When You Need a Commercial License"）：

> You offer svg2ooxml's functionality over a network (SaaS) without releasing your application's
> source code

以及同一文件的 FAQ：

> We offer discounted or free commercial licenses for individual developers, non-profits, and
> educational institutions. Reach out.

## 分析

1. **第 13 条的触发条件是"if you modify the Program"。** 我们没有改 `svg2ooxml` 的文件。但
   `svgpptx` 导入并调用它，两者组成一个程序；这是否构成第 0 条意义上的"基于"原作品的作品，
   条文没有给出明确答案，这是 AGPL/GPL 长期存在的争议点。
2. **版权人的立场比条文字面更严。** 作者明确写了"通过网络提供 svg2ooxml 的功能而不公开你的
   应用源码"就需要商业授权。给学生用的转换服务正好落在这句话里。即使条文解释对我们有利，
   与版权人的公开立场相反地使用，风险不值得冒。
3. **公开源码能同时满足两种解释。** 公开 `svgpptx` 的完整源码并在服务页面给出链接，就满足了
   第 13 条要求的"prominently offer ... an opportunity to receive the Corresponding Source"，
   也符合作者说的"releasing your application's source code"。
4. **上游 PNG→SVG 不必公开，前提是保持独立。** 它是另一个程序，通过文件交接，不导入
   `svg2ooxml`，也不被 `svgpptx` 导入，符合第 5 条"separate and independent works"的描述。
   如果以后把两者合进同一个 Python 进程互相导入，这个结论就不再成立，需要重新评估。
5. **调用服务的网站后端同理。** 后端通过子进程或 HTTP 调用 `svgpptx`，各自独立，才能留在
   AGPL 之外；如果后端直接 `import svgpptx`，后端也成了同一程序的一部分。

## 上线前要做的事（按建议方案）

- [ ] 把 `svgpptx` 源码放到学生能访问的地址（校内 Git 或公开仓库均可，必须免费、无需申请）。
- [ ] 在转换服务的页面上放一个明显的"源代码"链接，指向与线上运行版本对应的那一版源码。
- [ ] 仓库根目录放 AGPL-3.0 全文（`LICENSE`），保留 `svg2ooxml` 的版权声明。
- [ ] 后端以独立进程或 HTTP 方式调用 `svgpptx`，不要 `import`。
- [ ] PNG→SVG 步骤保持独立进程、文件交接。
- [ ] 每次线上版本更新，链接指向的源码同步更新。
- [ ] 以上方案交学校法务确认。

## 备选方案：教育机构授权

如果学校不希望公开源码，可向 `license@svg2ooxml.com` 申请。作者在 FAQ 中写明对教育机构提供
"discounted or free commercial licenses"。公开价目最低一档是每年 5,000 美元（Startup），
教育机构的实际条件需要去信询问。申请信应说明：学校名称、校内非营利用途、预计用户量、
是否修改了库本身（没有）。这封信需要由学校出面发，本项目没有代发。

## 本文没有核实的事

- 作者对"教育机构免费或折扣"的实际执行条件（只有 FAQ 里的一句话）。
- 中国法律下 AGPL 第 13 条对"导入但未修改"情形的适用（没有检索到可引用的判例，未写入）。
- `svg2ooxml` 的其他依赖（tinycss2、click、lxml、pydantic）的许可证兼容性：均为常见宽松
  许可证，但本文没有逐个核对版本对应的许可证文本。
