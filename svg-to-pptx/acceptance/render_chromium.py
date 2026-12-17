"""Render SVG files with headless Chromium and read facts from the live DOM.

The picture is the reference a browser user sees; the facts (texts with their
boxes, how many images are drawn) come from the same rendering.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

from playwright.sync_api import Browser, Error, sync_playwright

from .facts import SvgFacts, TextFact

logger = logging.getLogger(__name__)

_PREPARE_JS = """
(longEdge) => {
  const svg = document.querySelector('svg');
  if (!svg) return null;
  let w = 0, h = 0;
  const vb = svg.viewBox && svg.viewBox.baseVal;
  if (vb && vb.width > 0 && vb.height > 0) { w = vb.width; h = vb.height; }
  else {
    const r = svg.getBoundingClientRect();
    w = parseFloat(svg.getAttribute('width')) || r.width || 300;
    h = parseFloat(svg.getAttribute('height')) || r.height || 150;
  }
  const scale = longEdge / Math.max(w, h);
  const W = Math.max(1, Math.round(w * scale)), H = Math.max(1, Math.round(h * scale));
  svg.setAttribute('width', W); svg.setAttribute('height', H);
  svg.style.width = W + 'px'; svg.style.height = H + 'px';
  svg.style.display = 'block'; svg.style.background = 'white';
  svg.style.position = 'absolute'; svg.style.left = '0'; svg.style.top = '0'; svg.style.margin = '0';
  if (document.body) { document.body.style.margin = '0'; document.body.style.background = 'white'; }
  return [W, H];
}
"""

_FACTS_JS = """
async () => {
  const svg = document.querySelector('svg');
  const frame = svg.getBoundingClientRect();
  const SKIP = new Set(['defs', 'symbol', 'clipPath', 'mask', 'marker', 'pattern', 'linearGradient', 'radialGradient', 'filter']);
  const shown = (el) => {
    for (let n = el; n && n !== svg.parentNode; n = n.parentNode) {
      if (n.nodeType !== 1) continue;
      if (SKIP.has(n.localName)) return false;
      const cs = getComputedStyle(n);
      if (cs.display === 'none') return false;
    }
    return getComputedStyle(el).visibility !== 'hidden';
  };
  const texts = [], fonts = new Set();
  for (const el of svg.querySelectorAll('text')) {
    if (!shown(el)) continue;
    const content = el.textContent || '';
    if (!content.trim()) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 && r.height <= 0) continue;
    texts.push({text: content, bbox: [(r.left - frame.left) / frame.width, (r.top - frame.top) / frame.height,
                                      (r.right - frame.left) / frame.width, (r.bottom - frame.top) / frame.height]});
    fonts.add(getComputedStyle(el).fontFamily);
  }
  // Characters that follow each other on one line: the text nodes of a <text>, cut wherever a tspan/textPath starts a
  // new position (x, y, dx or dy) or the element is not laid out as plain flowing text.
  const lines = [];
  const flow = (node, out) => {
    for (const child of node.childNodes) {
      if (child.nodeType === 3) { out[out.length - 1] += child.data; continue; }
      if (child.nodeType !== 1) continue;
      if (['title', 'desc', 'metadata'].includes(child.localName)) continue;
      const cs = getComputedStyle(child);
      if (cs.display === 'none') continue;
      const breaks = ['x', 'y', 'dx', 'dy', 'rotate', 'textLength'].some((name) => child.hasAttribute(name)) || child.localName === 'textPath';
      if (breaks) out.push('');
      flow(child, out);
      if (breaks) out.push('');
    }
  };
  for (const el of svg.querySelectorAll('text')) {
    if (!shown(el) || el.hasAttribute('rotate') || el.hasAttribute('textLength')) continue;
    const cs = getComputedStyle(el);
    if (cs.whiteSpace !== 'normal' && cs.whiteSpace !== 'nowrap') continue;
    if (el.getAttribute('xml:space') === 'preserve' || el.querySelector('[*|space=preserve]')) continue;
    const parts = [''];
    flow(el, parts);
    for (const part of parts) { const line = part.split(' ').join(' ').split(String.fromCharCode(9)).join(' ').split(String.fromCharCode(10)).join(' ').split(String.fromCharCode(13)).join(' ').split(' ').filter((w) => w).join(' '); if (line.includes(' ')) lines.push(line); }
  }
  const target = (use) => {
    const ref = use.getAttribute('href') || use.getAttributeNS('http://www.w3.org/1999/xlink', 'href') || '';
    return ref.startsWith('#') ? document.getElementById(ref.slice(1)) : null;
  };
  const href = (el) => el.getAttribute('href') || el.getAttributeNS('http://www.w3.org/1999/xlink', 'href') || '';
  const decodes = new Map();   // a broken image draws nothing, so only images whose data decodes are counted
  for (const el of svg.querySelectorAll('image')) {
    const source = href(el);
    if (decodes.has(source)) continue;
    const probe = new Image();
    probe.src = source;
    decodes.set(source, await probe.decode().then(() => probe.naturalWidth > 0, () => false));
  }
  const drawn = (el, depth) => {
    if (!el || depth > 20) return 0;
    if (el.localName === 'image') return decodes.get(href(el)) ? 1 : 0;
    if (el.localName === 'use') return drawn(target(el), depth + 1);
    let n = 0;
    for (const child of el.children) {
      if (SKIP.has(child.localName)) continue;
      if (getComputedStyle(child).display === 'none') continue;
      n += drawn(child, depth + 1);
    }
    return n;
  };
  let images = 0;
  for (const child of svg.children) {
    if (SKIP.has(child.localName) || getComputedStyle(child).display === 'none') continue;
    images += drawn(child, 0);
  }
  const broken = Array.from(svg.querySelectorAll('image')).filter((el) => !decodes.get(href(el))).length;
  return {texts, images, broken, lines, fonts: Array.from(fonts).sort()};
}
"""


@contextmanager
def chromium() -> Iterator[Browser]:
    """A headless Chromium for a batch of renders."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            yield browser
        finally:
            browser.close()


def _open(browser: Browser, svg: Path, long_edge: int) -> Tuple[Any, bool, List[int]]:
    """Load the SVG as a document; fall back to HTML parsing rules when it is not well-formed XML."""
    page = browser.new_page(viewport={"width": long_edge, "height": long_edge}, device_scale_factor=1)
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(("file:", "data:", "about:")) else route.abort())
    page.goto(svg.resolve().as_uri())
    as_xml = page.evaluate("() => !!document.documentElement && document.documentElement.localName === 'svg'"
                           " && !document.querySelector('parsererror')")
    if not as_xml:
        page.goto("about:blank")  # an XML error document cannot be rewritten in place
        page.set_content("<!DOCTYPE html><html><body>" + svg.read_text(encoding="utf-8-sig", errors="replace") + "</body></html>")
    size = page.evaluate(_PREPARE_JS, long_edge)
    if size is None:
        page.close()
        raise ValueError(f"{svg} has no <svg> element")
    return page, bool(as_xml), size


def render_svg(svg: Path, out_png: Path, long_edge: int, browser: Browser) -> SvgFacts:
    """Render one SVG to ``out_png`` (white background, longer edge ``long_edge`` px) and return its facts.

    Raises:
        ValueError: When the file holds no SVG element.
        playwright.sync_api.Error: When Chromium fails.
    """
    page, as_xml, (width, height) = _open(browser, svg, long_edge)
    try:
        page.set_viewport_size({"width": width, "height": height})
        page.screenshot(path=str(out_png), clip={"x": 0, "y": 0, "width": width, "height": height})
        raw: Dict[str, Any] = page.evaluate(_FACTS_JS)
    finally:
        page.close()
    texts = tuple(TextFact(item["text"], tuple(float(value) for value in item["bbox"])) for item in raw["texts"])
    return SvgFacts(width=width, height=height, texts=texts, images_rendered=int(raw["images"]),
                    images_broken=int(raw["broken"]), fonts_requested=tuple(raw["fonts"]), parsed_as_xml=as_xml,
                    lines=tuple(str(line) for line in raw["lines"]))


__all__ = ["Error", "chromium", "render_svg"]
