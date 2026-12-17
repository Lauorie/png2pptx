"""Turn the per-image rows of a run into gate checks, each labelled with its evidence."""
from __future__ import annotations

from typing import List, Optional, Sequence

from .checks import Check
from .runner import ImageRow, percentile
from .thresholds import Thresholds

NOT_RUN = "尚未运行"


def _count(rows: Sequence[ImageRow], attribute: str) -> int:
    return sum(len(getattr(row, attribute) or []) for row in rows)


def external_checks(rows: Sequence[ImageRow], t: Thresholds) -> List[Check]:
    """Gates backed by tools other than our own judgement (validators, Chromium's DOM, the package XML)."""
    failed = [row.name for row in rows if not row.converted]
    xsd, opc = _count(rows, "xsd"), _count(rows, "opc")
    checks = [
        Check("convert", "全部转换成功", "0 失败", f"{len(failed)} 失败 / {len(rows)}", not failed, "external",
              "、".join(failed[:10])),
        Check("xsd", "ECMA-376 Transitional XSD 校验", f"≤ {t.schema.ecma376_xsd_errors_max} 错误",
              f"{xsd} 错误，涉及 {sum(1 for row in rows if row.xsd)} 个文件", xsd <= t.schema.ecma376_xsd_errors_max, "external",
              "lxml XMLSchema + ECMA-376 第 5 版 Part 4 模式文件"),
        Check("opc", "OPC 包结构", f"≤ {t.schema.opc_errors_max} 错误", f"{opc} 错误", opc <= t.schema.opc_errors_max, "external",
              "内容类型、关系指向、关系引用"),
    ]
    if any(row.converted and row.sdk is None for row in rows):
        checks.append(Check("sdk", "Open XML SDK 校验", f"≤ {t.schema.openxml_sdk_errors_max} 错误", None, None, "unverified",
                            "校验器未能运行"))
    else:
        sdk = _count(rows, "sdk")
        checks.append(Check("sdk", "Open XML SDK 校验（Office2016 / 2019 / Microsoft365）",
                            f"≤ {t.schema.openxml_sdk_errors_max} 错误", f"{sdk} 错误", sdk <= t.schema.openxml_sdk_errors_max,
                            "external", "DocumentFormat.OpenXml OpenXmlValidator"))
    measured = [row for row in rows if row.text_recall is not None]
    if measured:
        low = [row for row in measured if row.text_recall < t.text.recall_min]
        worst = min(row.text_recall for row in measured)
        checks.append(Check("text_recall", "文字召回率（逐图）", f"每张 ≥ {t.text.recall_min:.0%}",
                            f"{len(low)} 张不达标，最低 {worst:.1%}", not low and len(measured) == len(rows), "external",
                            "Chromium DOM 中渲染出的 <text> 对比 PPTX 原生文本框（包内 XML）"))
        extra = [row for row in measured if (row.extra_pictures or 0) > t.raster.extra_pictures_max]
        checks.append(Check("raster", "栅格化不增加（逐图）", f"多出的图片 ≤ {t.raster.extra_pictures_max}",
                            f"{len(extra)} 张多出图片", not extra and len(measured) == len(rows), "external",
                            "PPTX 图片数 − Chromium 中实际绘制的 <image> 数"))
        lost = [row.name for row in measured if (row.extra_pictures or 0) < 0]
        checks.append(Check("pictures_lost", "图片未丢失（逐图，未设门槛）", None, f"{len(lost)} 张少了图片", None, "external",
                            "PPTX 图片数少于 Chromium 实际绘制的 <image> 数：" + ("、".join(lost[:10]) or "无")))
    else:
        checks.append(Check("text_recall", "文字召回率（逐图）", f"每张 ≥ {t.text.recall_min:.0%}", None, None, "unverified", NOT_RUN))
        checks.append(Check("raster", "栅格化不增加（逐图）", f"多出的图片 ≤ {t.raster.extra_pictures_max}", None, None, "unverified", NOT_RUN))
    checked = [row for row in rows if row.spaces_checked is not None]
    if checked:
        lost = [(row.name, row.spaces_glued) for row in checked if row.spaces_glued]
        examples = "；".join(f"{name}: {'、'.join(pairs[:3])}" for name, pairs in lost[:6])
        checks.append(Check("spaces", "词间空格保留（文字召回率不看空白，另查；未设门槛）", None,
                            f"{sum(len(pairs) for _, pairs in lost)} 处空格丢失，涉及 {len(lost)} 张（共查 {sum(row.spaces_checked or 0 for row in checked)} 处）",
                            None, "external", ("Chromium DOM 对比 PPTX 段落。" + examples) if lost else "Chromium DOM 对比 PPTX 段落"))
    upstream = sorted((row.upstream_edge_recall, row.name) for row in rows if row.upstream_edge_recall is not None)
    if upstream:
        worst = "、".join(f"{name} {value:.2f}" for value, name in upstream[:10])
        checks.append(Check("upstream", "上游 PNG→SVG 保真度（原始 PNG 对比 Chromium 渲染的 SVG，只报告）", None,
                            f"边缘召回率最低 {upstream[0][0]:.2f}，中位数 {upstream[len(upstream) // 2][0]:.2f}（{len(upstream)} 张）",
                            None, "external", "不是本工具能修的部分；最差 10 张：" + worst))
    return checks


def libreoffice_checks(rows: Sequence[ImageRow], t: Thresholds) -> List[Check]:
    """Figures seen only through LibreOffice: shown against the thresholds, never counted as passed."""
    scores = [row.lo_ssim for row in rows if row.lo_ssim is not None]
    if not scores:
        return [Check("lo_ssim", "SSIM（Chromium 参考图 对比 LibreOffice 渲染）", None, None, None, "libreoffice", NOT_RUN)]
    tiles = [row.lo_tile_min for row in rows if row.lo_tile_min is not None]
    recalls = [row.lo_edge_recall for row in rows if row.lo_edge_recall is not None]
    ious = [value for row in rows for value in row.frame_ious]
    checks = [
        Check("lo_ssim_min", "SSIM 最低值", None, f"{min(scores):.3f}（门槛 {t.ssim.min}，仅供参照）", None, "libreoffice",
              f"{len(scores)} 张；LibreOffice 的字体与排版不同于 PowerPoint"),
        Check("lo_ssim_p5", "SSIM 5 分位", None, f"{percentile(scores, 5):.3f}（门槛 {t.ssim.p5}，仅供参照）", None, "libreoffice"),
        Check("lo_tile_min", "最差分块 SSIM", None, f"{min(tiles):.3f}（门槛 {t.ssim.tile_min}，仅供参照）", None, "libreoffice"),
        Check("lo_edge_recall", "边缘召回率最低值", None, f"{min(recalls):.3f}（门槛 {t.ssim.edge_recall_min}，仅供参照）", None, "libreoffice",
              "参考图的边缘在渲染图附近也存在的比例；用来发现线条图局部丢失"),
    ]
    whole = sorted((row.e2e_lo_edge_recall, row.name) for row in rows if row.e2e_lo_edge_recall is not None)
    if whole:
        checks.append(Check("lo_end_to_end", "端到端（原始 PNG 对比 LibreOffice 渲染的 PPTX，只报告）", None,
                            f"边缘召回率最低 {whole[0][0]:.2f}，中位数 {whole[len(whole) // 2][0]:.2f}", None, "libreoffice",
                            "最差 10 张：" + "、".join(f"{name} {value:.2f}" for value, name in whole[:10])))
    if ious:
        checks.append(Check("frame_iou", "文本框位置 IoU（按 XML 里的外框，不是文字墨迹）", None,
                            f"中位数 {percentile(ious, 50):.2f}，5 分位 {percentile(ious, 5):.2f}（仅供参照）", None, "libreoffice",
                            "没有经过任何 Office 渲染器；外框比文字墨迹宽，数值偏低是预期的"))
    return checks


def unverified_checks(t: Thresholds, windows_results: Optional[str]) -> List[Check]:
    """Gates nothing has measured yet."""
    need_windows = "需要装有 PowerPoint 和 WPS 的 Windows 机器" if not windows_results else NOT_RUN
    return [
        Check("pp_repair", "PowerPoint 打开无修复提示", f"≤ {t.open.powerpoint_repair_prompts_max}", None, None, "unverified", need_windows),
        Check("wps_repair", "WPS 打开无修复提示", f"≤ {t.open.wps_repair_prompts_max}", None, None, "unverified", need_windows),
        Check("ssim", "SSIM（Chromium 对比 PowerPoint / WPS 导出图）",
              f"最低 ≥ {t.ssim.min}，5 分位 ≥ {t.ssim.p5}，最差分块 ≥ {t.ssim.tile_min}，边缘召回率每张 ≥ {t.ssim.edge_recall_min}",
              None, None, "unverified", need_windows),
        Check("text_box_iou", "文本框位置 IoU（PowerPoint 文字墨迹范围）",
              f"中位数 ≥ {t.text_box.iou_median_min}，5 分位 ≥ {t.text_box.iou_p5_min}", None, None, "unverified", need_windows),
        Check("end_to_end", "端到端（原始 PNG 对比 PowerPoint / WPS 导出图，只报告）", None, None, None, "unverified", need_windows),
        Check("samples", "DrawingML 写法对照 PowerPoint 样本文件", "逐项一致", None, None, "unverified", "等样本文件"),
        Check("features", "特性表每格有测试", f"≥ {t.tests.feature_cells_with_test_min:.0%}", None, None, "unverified", "特性表仍有待填的行"),
        Check("fix_ledger", "每项修复关掉后有测试变红", f"≥ {t.tests.fix_ledger_caught_min:.0%}", None, None, "unverified", NOT_RUN),
        Check("coverage", "分支覆盖率", f"≥ {t.tests.branch_coverage_min:.0%}", None, None, "unverified", NOT_RUN),
        Check("mutation", "变异测试得分", f"≥ {t.tests.mutation_score_min:.0%}", None, None, "unverified", NOT_RUN),
        Check("fuzz", "模糊与性质测试", f"≥ {t.robustness.fuzz_cases_min} 例，0 崩溃 / 0 残留 / 0 越界", None, None, "unverified", NOT_RUN),
        Check("performance", "p50 / p95 耗时、峰值内存、并发长跑",
              f"p95 ≤ {t.performance.p95_seconds_max}s，峰值 ≤ {t.performance.peak_rss_mb_max}MB，长跑 0 失败", None, None, "unverified", NOT_RUN),
        Check("holdout", "留出集成绩", "首跑全过", None, None, "unverified", "等留出图"),
    ]
