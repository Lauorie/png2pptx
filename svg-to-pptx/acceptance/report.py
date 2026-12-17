"""Write the one-page acceptance report (self-contained HTML) and its machine-readable summary."""
from __future__ import annotations

import base64
import html
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from PIL import Image

from .checks import Check, Verdict
from .runner import ImageRow

THUMB_WIDTH = 420
SECTIONS = (("external", "已用外部工具证实"), ("libreoffice", "只在 LibreOffice 里看过（不计入任何门槛）"), ("unverified", "未验证"))
STYLE = """
body{font:14px/1.5 system-ui,"Noto Sans CJK SC",sans-serif;margin:24px;color:#1b1f24;background:#fff}
h1{font-size:22px;margin:0 0 4px} h2{font-size:17px;margin:28px 0 8px;padding:6px 10px;border-left:5px solid #888;background:#f3f4f6}
h2.external{border-color:#1a7f37} h2.libreoffice{border-color:#bf8700} h2.unverified{border-color:#cf222e}
table{border-collapse:collapse;width:100%;margin:6px 0} th,td{border:1px solid #d0d7de;padding:4px 8px;text-align:left;vertical-align:top}
th{background:#f6f8fa;font-weight:600} td.num{text-align:right;font-variant-numeric:tabular-nums}
.pass{color:#1a7f37;font-weight:600} .fail{color:#cf222e;font-weight:600} .na{color:#6e7781}
.verdict{display:inline-block;padding:4px 14px;border-radius:6px;color:#fff;font-weight:700;font-size:18px}
.PASS{background:#1a7f37} .FAIL{background:#cf222e} .PROVISIONAL{background:#bf8700}
.meta{color:#57606a;font-size:13px} details{margin:2px 0} .imgs{display:flex;gap:8px;flex-wrap:wrap} .imgs figure{margin:4px 0}
.imgs img{max-width:420px;border:1px solid #d0d7de} figcaption{font-size:12px;color:#57606a} .bad{background:#ffebe9}
code{background:#f6f8fa;padding:1px 4px;border-radius:3px}
"""


def _thumbnail(path: Path) -> Optional[str]:
    """A small JPEG of a picture as a data URI (None when the picture is missing)."""
    if not path.is_file():
        return None
    image = Image.open(path).convert("RGB")
    image.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 3))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=70)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _state(check: Check) -> str:
    if check.passed is True:
        return '<span class="pass">达标</span>'
    if check.passed is False:
        return '<span class="fail">不达标</span>'
    return '<span class="na">—</span>'


def _check_table(checks: Sequence[Check]) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(check.title)}</td><td>{html.escape(check.gate or '只报告')}</td>"
        f"<td>{html.escape(check.value or '未测')}</td><td>{_state(check)}</td><td>{html.escape(check.detail)}</td></tr>"
        for check in checks)
    return f"<table><tr><th>检查</th><th>门槛</th><th>实测</th><th>结果</th><th>依据 / 说明</th></tr>{rows}</table>"


def _number(value: Optional[float], digits: int = 3) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _badness(row: ImageRow) -> tuple:
    """Sort key: failed conversions and gate failures first, then by the LibreOffice edge recall and SSIM."""
    external_bad = (not row.converted) + bool(row.xsd) + bool(row.opc) + bool(row.sdk) + ((row.text_recall or 1.0) < 1.0) + ((row.extra_pictures or 0) > 0)
    return (-external_bad, row.lo_edge_recall if row.lo_edge_recall is not None else 2.0, row.lo_ssim if row.lo_ssim is not None else 2.0)


def _image_rows(rows: Sequence[ImageRow], out: Path) -> str:
    parts: List[str] = []
    for row in sorted(rows, key=_badness):
        median = sorted(row.frame_ious)[len(row.frame_ious) // 2] if row.frame_ious else None
        bad = (not row.converted) or row.xsd or row.opc or row.sdk or (row.text_recall is not None and row.text_recall < 1.0) or (row.extra_pictures or 0) > 0
        figures = "".join(
            f'<figure><a href="{html.escape(folder)}/{html.escape(row.name)}.png"><img src="{data}" alt=""></a><figcaption>{caption}</figcaption></figure>'
            for folder, caption in (("original", "原始 PNG"), ("reference", "Chromium 渲染 SVG（参考）"), ("libreoffice", "LibreOffice 渲染 PPTX"), ("heatmaps", "差异热图（蓝框 = 最差分块）"))
            if (data := _thumbnail(out / folder / f"{row.name}.png")))
        notes: List[str] = []
        if row.error:
            notes.append(f"转换失败：{html.escape(row.error)}")
        for label, findings in (("XSD", row.xsd), ("OPC", row.opc), ("SDK", row.sdk or [])):
            if findings:
                first = findings[0]
                notes.append(f"{label} {len(findings)} 处，例：<code>{html.escape(first.part)}</code> {html.escape(first.message[:200])}")
        if row.text_missing:
            notes.append("未找到的文字：" + "；".join(html.escape(text[:60]) for text in row.text_missing[:8]))
        if row.unsupported:
            notes.append("不支持的特性告警：" + "、".join(html.escape(item) for item in row.unsupported))
        if row.warnings:
            notes.append("告警：" + "、".join(html.escape(item) for item in row.warnings))
        if row.svg_images_broken:
            notes.append(f"SVG 里有 {row.svg_images_broken} 个内嵌位图数据损坏（浏览器也画不出来）")
        if (row.extra_pictures or 0) < 0:
            notes.append(f"PPTX 比 SVG 少 {-row.extra_pictures} 张图片")
        if row.svg_parsed_as_xml is False:
            notes.append("SVG 不是合法 XML，参考图按 HTML 规则解析")
        if row.reference_error:
            notes.append("参考图渲染失败：" + html.escape(row.reference_error))
        detail = f'<details><summary>{html.escape(row.name)}</summary>{"<br>".join(notes)}<div class="imgs">{figures}</div></details>'
        parts.append(
            f'<tr class="{"bad" if bad else ""}"><td>{detail}</td>'
            f'<td class="num">{len(row.xsd)}/{len(row.opc)}/{"—" if row.sdk is None else len(row.sdk)}</td>'
            f'<td class="num">{"—" if row.text_recall is None else f"{row.text_recall:.1%}"}</td>'
            f'<td class="num">{"—" if row.native_shapes is None else row.native_shapes}</td>'
            f'<td class="num">{"—" if row.pictures is None else row.pictures} / {"—" if row.svg_images is None else row.svg_images}</td>'
            f'<td class="num">{"—" if row.extra_pictures is None else row.extra_pictures}</td>'
            f'<td class="num">{_number(row.lo_ssim)}</td><td class="num">{_number(row.lo_tile_min)}</td>'
            f'<td class="num">{_number(row.lo_edge_recall)}</td><td class="num">{_number(median, 2)}</td>'
            f'<td class="num">{_number(row.upstream_edge_recall, 2)}</td><td class="num">{_number(row.e2e_lo_edge_recall, 2)}</td>'
            f'<td class="num">{row.seconds:.1f}</td></tr>')
    head = ("<tr><th>图（点开看对照图）</th><th>XSD/OPC/SDK 错误</th><th>文字召回率</th><th>原生形状</th><th>图片 PPTX / SVG</th>"
            "<th>多出图片</th><th>SSIM†</th><th>最差分块†</th><th>边缘召回†</th><th>文本框 IoU‡</th>"
            "<th>上游边缘召回§</th><th>端到端边缘召回†§</th><th>耗时 s</th></tr>")
    notes = ("† 只在 LibreOffice 里看过。‡ 按 XML 外框算，未经任何 Office 渲染器。"
             "§ 以原始 PNG 为参考：上游 = Chromium 渲染的 SVG，端到端 = 渲染的 PPTX。")
    return f"<table>{head}{''.join(parts)}</table><p class='meta'>{notes}</p>"


def write_report(out: Path, rows: Sequence[ImageRow], checks: Sequence[Check], result: Verdict, meta: Dict[str, Any]) -> Path:
    """Write ``index.html``, ``summary.json`` and ``per_image.jsonl`` under ``out``; returns the HTML path."""
    sections = "".join(
        f'<h2 class="{key}">{title}</h2>' + _check_table([check for check in checks if check.evidence == key])
        for key, title in SECTIONS)
    meta_line = " · ".join(f"{html.escape(str(key))}: <code>{html.escape(str(value))}</code>" for key, value in meta.items())
    document = (
        f'<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><title>svg-to-pptx 验收报告</title><style>{STYLE}</style></head><body>'
        f'<h1>svg-to-pptx 验收报告</h1><p><span class="verdict {result}">{result}</span></p><p class="meta">{meta_line}</p>'
        f'<p class="meta">PASS 需要每一项门槛都由外部工具证实达标；有门槛未验证时结论只能是 PROVISIONAL；任何一项被外部工具证实不达标即 FAIL。</p>'
        f'{sections}<h2>逐图结果（最差的在前）</h2>{_image_rows(rows, out)}</body></html>')
    target = out / "index.html"
    target.write_text(document, encoding="utf-8")
    summary = {"verdict": result, "meta": meta,
               "checks": [{"id": c.id, "title": c.title, "gate": c.gate, "value": c.value, "passed": c.passed,
                           "evidence": c.evidence, "detail": c.detail} for c in checks]}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "per_image.jsonl").open("w", encoding="utf-8") as log:
        for row in rows:
            log.write(json.dumps(row.to_record(), ensure_ascii=False, default=lambda item: item.__dict__) + "\n")
    return target
