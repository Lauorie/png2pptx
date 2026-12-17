# 模式文件来源（2026-12-11 下载）

| 目录 | 来源 | 压缩包 sha256 |
|---|---|---|
| `transitional/` | ECMA-376 第 5 版 Part 4（2016-12）内的 `OfficeOpenXML-XMLSchema-Transitional.zip`；https://ecma-international.org/wp-content/uploads/ECMA-376-4_5th_edition_december_2016.zip | bd25da1109f73762356596918bf5ff8b74a1331642dba5f1c1d1dfc6bed34ecd |
| `opc/` | ECMA-376 第 5 版 Part 2（2021-12）内的 `OpenPackagingConventions-XMLSchema.zip`；https://ecma-international.org/wp-content/uploads/ECMA-376-2_5th_edition_december_2021.zip | 1d489dc491168ea1f9e9a59063acc8dd5f02b4ad1d21aa7ec19ba9a58d020c70 |
| `dc/` | `opc-coreProperties.xsd` 导入的 Dublin Core 模式：https://www.dublincore.org/schemas/xmls/qdc/2008/02/11/{dc,dcterms,dcmitype}.xsd 和 https://www.w3.org/2001/xml.xsd | — |

选 Transitional 而不是 Strict 的依据：产物各部件的根命名空间是
`http://schemas.openxmlformats.org/presentationml/2006/main`，等于 `transitional/pml.xsd` 的
`targetNamespace`；Strict 版是 `http://purl.oclc.org/ooxml/presentationml/main`（Part 1 压缩包
sha256 9d0bcad9cf06054785b03762fcfadbf6bab7e54a5f9d69434e34b7fd464d4129，未入库）。
PowerPoint 自己保存的文件用哪一套，等样本文件到了再核对（Task 3）。

注意：`opc-coreProperties.xsd` 写的导入地址是 Dublin Core 2003/04/02 版，该地址已不可用，这里用的是
2008/02/11 版，由 `validate_xsd.py` 的解析器按文件名映射到本地。
