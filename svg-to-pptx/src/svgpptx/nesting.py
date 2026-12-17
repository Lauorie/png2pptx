"""Deep nesting: collapse wrapper groups, refuse what stays too deep.

svg2ooxml's ``Group.bbox`` (``ir/scene.py:198``) recomputes the boxes of its children on every access
and reads each child twice (``hasattr(child, "bbox")``, then ``child.bbox``), so a chain of ``d``
nested ``<g>`` costs 2**d (d=22 takes 26 s, and conversions run one at a time). Its traversal also
silently drops everything below roughly 255 nested elements (Python's recursion limit).

The work is therefore counted as svg2ooxml spends it (``nesting_work``): every shape and every group,
times 2**(groups around it), a ``<use>`` continuing into what it points at. Wrapper groups below
``Limits.keep_group_depth`` nested groups - a depth no real document reaches, and the reason the groups
of ordinary documents stay PowerPoint groups - are merged into their parent, and while the work is
still over ``Limits.max_nesting_work`` shallower wrappers are merged too, down to none. A group is
merged only when that changes nothing that is drawn:

* ``transform`` is multiplied into the children's transforms (user space is unchanged);
* inherited properties (``fill``, ``stroke``, ``font-*`` ...) are copied onto children that do not set
  them (a child's own value always wins, ``inherit`` takes the group's); a child whose own value is
  relative to the inherited one (``font-size="50%"``, ``1.5em``, ``larger``, ``font-weight="bolder"``)
  gets the two combined when that is a plain product, and otherwise the group is kept;
* ``opacity`` is multiplied into the one child of a group that has only one (group opacity composites
  the group as a unit, which for a single element equals the element's own opacity);
* ``id`` / ``class`` / ``data-*`` go when nothing refers to them.

Anything else on a group (``clip-path``, ``mask``, ``filter``, ``display``, animation, ``style``...)
keeps the group. What remains is checked against ``Limits.max_depth`` and ``Limits.max_nesting_work``;
a document over either is refused (``NestingTooDeepError``).
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional, Sequence, Set, Tuple

import tinycss2
from lxml import etree

from .cost import CAP, DRAWN, NOT_RENDERED, Edge, children, href_target, index_ids, local, total
from .geometry import IDENTITY, Matrix, format_matrix, multiply, tag
from .inheritance import pushed_down
from .limits import DEFAULT_LIMITS, Limits
from .transforms import parse_attribute

logger = logging.getLogger(__name__)

MAX_PARSE_DEPTH = DEFAULT_LIMITS.max_parse_depth  # for ``lenient``, which must stop before lxml does
DOUBLING = frozenset(("g",))  # containers that become a group whose box svg2ooxml recomputes twice per access
TRANSFORMABLE = frozenset("g use text image rect circle ellipse line polyline polygon path".split())
RENDERED = TRANSFORMABLE | {"a", "switch", "svg", "foreignObject"}
CONTAINER_NAMES = frozenset("g a switch svg use foreignObject".split())  # children that are not single shapes
BLOCKING_CHILDREN = frozenset("title desc metadata script style animate animateTransform animateMotion animateColor set".split())
TEXT_PARENTS = frozenset("text tspan textPath switch".split())  # a switch picks one child: merging would change which
INHERITED = frozenset("""
    clip-rule color color-interpolation color-interpolation-filters color-rendering direction fill fill-opacity fill-rule
    font-family font-size font-size-adjust font-stretch font-style font-variant font-weight letter-spacing
    marker-end marker-mid marker-start paint-order pointer-events shape-rendering stroke stroke-dasharray
    stroke-dashoffset stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity stroke-width text-anchor
    text-rendering visibility word-spacing writing-mode
""".split())
INERT = frozenset("class role lang tabindex focusable".split())
NEUTRAL = {"opacity": "1", "clip-path": "none", "mask": "none", "filter": "none"}
CSS_TRANSFORM = ("style", "transform-origin", "transform-box", "translate", "rotate", "scale")
REFERENCE = re.compile(r"#([^\s)\"'#;,]+)")
TIMING = re.compile(r"([^\s;+\-.]+)\.[A-Za-z]")
XML_NS = "http://www.w3.org/XML/1998/namespace"


class NestingTooDeepError(ValueError):
    """The document nests deeper than the converter can handle."""


def depth_of(root: etree._Element) -> int:
    """The depth of the deepest element (the root is 0), found without recursion."""
    deepest, stack = 0, [(root, 0)]
    while stack:
        node, level = stack.pop()
        deepest = max(deepest, level)
        stack.extend((child, level + 1) for child in node if isinstance(child.tag, str))
    return deepest


def check_text_depth(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> None:
    """Refuse a ``<text>`` whose tspans nest deeper than ``limits.max_depth`` (the tspan walkers recurse)."""
    for text in root.iter(tag("text")):
        if depth_of(text) > limits.max_depth:
            raise NestingTooDeepError(f"the SVG nests a text more than {limits.max_depth:,} elements deep (max_depth)")


def nesting_work(root: etree._Element) -> int:
    """The work svg2ooxml spends on boxes: every shape and group times 2**(groups around it), ``<use>`` followed."""
    ids = index_ids(root)

    def own(node: etree._Element) -> Tuple[int]:
        name = local(node)
        return (2,) if name in DOUBLING else (1,) if name in DRAWN else (0,)

    def edges(node: etree._Element) -> Sequence[Edge]:
        name = local(node)
        if name in DRAWN:
            return ()
        if name == "use":
            target = href_target(node, ids)
            return () if target is None else ((target, (2,)),)
        if name in NOT_RENDERED and name != "symbol":
            return ()
        factor = (2,) if name in DOUBLING else (1,)
        return [(child, factor) for child in children(node)]
    return total(root, own, edges, 1)[0]


def check_limits(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> None:
    """Raise ``NestingTooDeepError`` when what remains of the nesting is too deep for the converter."""
    depth = depth_of(root)
    if depth > limits.max_depth:
        raise NestingTooDeepError(f"the SVG nests {depth:,} elements deep, over the limit of {limits.max_depth:,} (max_depth)")
    work = nesting_work(root)
    if work > limits.max_nesting_work:
        measured = f"{work:,}" if work < CAP else f"over {CAP:,}"
        raise NestingTooDeepError("the SVG nests groups (with clip paths, masks, filters or the like, or through <use>) too deeply for the "
                                  f"number of shapes inside them: a nesting work of {measured} (every shape and group, doubled for each group "
                                  f"around it), over the limit of {limits.max_nesting_work:,} (max_nesting_work)")


def referenced_ids(root: etree._Element) -> Set[str]:
    """Every id something might point at (``#id``, ``url(#id)``, SMIL ``begin="id.end"``); an over-approximation."""
    found: Set[str] = set()
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        for name, value in node.attrib.items():
            if "#" in value:
                found.update(REFERENCE.findall(value))
            if name in ("begin", "end"):
                found.update(TIMING.findall(value))
        if node.tag == tag("style") and node.text:
            found.update(REFERENCE.findall(node.text))
    return found


def _opacity(value: Optional[str]) -> Optional[float]:
    try:
        number = float(value) if value is not None else 1.0
    except ValueError:
        return None
    return number if 0.0 <= number <= 1.0 else None


def _plan(group: etree._Element, ids: Set[str]) -> Optional[Tuple[Matrix, float, Dict[str, str]]]:
    """(transform, opacity, inherited properties) a group carries, None when it carries anything else."""
    matrix, opacity, inherited = IDENTITY, 1.0, {}
    for name, value in group.attrib.items():
        if name == "transform":
            parsed = parse_attribute(value)
            if parsed is None:
                return None
            matrix = parsed
        elif name == "opacity":
            parsed_opacity = _opacity(value)
            if parsed_opacity is None:
                return None
            opacity = parsed_opacity
        elif name in INHERITED:
            inherited[name] = value
        elif name == "id":
            if value in ids:
                return None
        elif name in NEUTRAL and value.strip() == NEUTRAL[name]:
            continue
        elif name in INERT or name.startswith(("data-", "aria-")) or name.startswith(f"{{{XML_NS}}}lang"):
            continue
        elif name.startswith("{") and not name.startswith(f"{{{XML_NS}}}"):
            continue  # a foreign namespace (inkscape:label ...)
        else:
            return None
    return matrix, opacity, inherited


def _unwrap(group: etree._Element, ids: Set[str]) -> bool:
    """Merge a group into its parent when nothing it carries is lost. Returns whether it was merged."""
    parent = group.getparent()
    if parent is None or not isinstance(parent.tag, str) or local(parent) in TEXT_PARENTS:
        return False
    plan = _plan(group, ids)
    if plan is None:
        return False
    matrix, opacity, inherited = plan
    kids = [child for child in group if isinstance(child.tag, str)]
    if any(local(kid) in BLOCKING_CHILDREN for kid in kids):
        return False
    rendered = [kid for kid in kids if local(kid) in RENDERED]
    if opacity != 1.0 and (len(kids) != 1 or len(rendered) != 1 or _opacity(kids[0].get("opacity")) is None):
        return False
    new: Dict[int, Matrix] = {}
    if matrix != IDENTITY:
        for kid in rendered:
            if local(kid) not in TRANSFORMABLE or any(kid.get(name) for name in CSS_TRANSFORM):
                return False
            own = parse_attribute(kid.get("transform")) if kid.get("transform") is not None else IDENTITY
            if own is None:
                return False
            new[id(kid)] = multiply(matrix, own)
    pushed: List[Tuple[etree._Element, str, str]] = []
    for kid in kids:
        if inherited and kid.get("style"):
            return False  # a declaration left in ``style`` outranks the attribute that would be set
        for name, value in inherited.items():
            possible, text = pushed_down(name, value, kid)
            if not possible:
                return False
            if text is not None:
                pushed.append((kid, name, text))
    for kid, name, text in pushed:
        kid.set(name, text)
    for kid in kids:
        if id(kid) in new:
            kid.set("transform", format_matrix(new[id(kid)]))
        if opacity != 1.0:
            kid.set("opacity", format(opacity * float(kid.get("opacity", "1")), ".10g"))
    for child in list(group):
        group.addprevious(child)
    parent.remove(group)
    return True


def _rules_left(text: str) -> bool:
    """True when a style sheet still holds a style rule (``@font-face`` and ``@import`` do not depend on the structure)."""
    for item in tinycss2.parse_stylesheet(text, skip_comments=True, skip_whitespace=True):
        if item.type == "qualified-rule" or (item.type == "at-rule" and item.lower_at_keyword not in ("font-face", "import")):
            return True
    return False


def _merge_below(root: etree._Element, keep: int, ids: Set[str]) -> int:
    """Merge the wrapper groups that sit inside more than ``keep`` groups. Returns how many went."""
    candidates: List[etree._Element] = []
    stack: List[Tuple[etree._Element, int]] = [(root, 0)]
    while stack:
        node, level = stack.pop()
        if node.tag == tag("g"):
            level += 1
            if level > keep:
                candidates.append(node)
        stack.extend((child, level) for child in reversed(list(node)) if isinstance(child.tag, str))
    return sum(_unwrap(group, ids) for group in candidates)


def _carried(node: etree._Element, rendered: Sequence[etree._Element]) -> List[Tuple[str, str]]:
    """Take the attributes of a wide group that its parts must carry; they are removed from the group itself.

    svg2ooxml writes what a group sets beyond the inherited properties - its ``opacity`` above all, which becomes
    the alpha of each shape - only for a group whose children are all shapes (measured: with one group among the
    children, or with the shapes one group further down, eight shapes at 50 % came out opaque). So the parts of a
    group of shapes are given its attributes (all but the ``id``) and the group keeps none: every part is then
    the group svg2ooxml would have converted, with fewer shapes, and each shape is written as it was. A group
    with groups among its children keeps its attributes; its parts are plain, and svg2ooxml does with the group
    what it did before. Either way the slide shows what it showed with the group whole.

    DrawingML has no opacity, filter, mask or blend mode of a group: what svg2ooxml writes is the alpha of every
    shape, which is what a browser paints where the shapes of the group do not overlap. A ``<svg>`` or
    ``<symbol>`` keeps its attributes: they describe a viewport.
    """
    if node.tag not in (tag("g"), tag("a")) or any(local(child) in CONTAINER_NAMES for child in rendered):
        return []
    carried = [(str(name), str(value)) for name, value in node.attrib.items() if name != "id"]
    for name, _ in carried:
        del node.attrib[name]
    return carried


def split_wide_groups(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> int:
    """Put the children of a container with more than ``limits.max_siblings`` of them into groups. Returns the groups added.

    svg2ooxml compares every pair of shapes in a group (3,990 in one group take 10 s); in runs of
    ``limits.sibling_chunk``, in the order they had, the same shapes take a quarter of that. The parts carry the
    attributes of the group they are cut from (``_carried``), so what is written for each shape is what was written
    for it in the whole group.
    """
    if any(_rules_left(sheet.text or "") for sheet in root.iter(tag("style"))):
        return 0  # a selector left unresolved may depend on the structure
    added = 0
    wide = [node for node in root.iter(tag("svg"), tag("g"), tag("a"), tag("symbol")) if len(node) > limits.max_siblings]
    for node in wide:
        rendered = [child for child in node if isinstance(child.tag, str) and local(child) in RENDERED]
        if len(rendered) <= limits.max_siblings:
            continue
        carried = _carried(node, rendered)
        for start in range(0, len(rendered), limits.sibling_chunk):
            group = etree.Element(tag("g"))
            for name, value in carried:
                group.set(name, value)
            rendered[start].addprevious(group)
            group.extend(rendered[start:start + limits.sibling_chunk])  # in the order they had; what is not drawn stays behind
            added += 1
    if added:
        logger.info("put the shapes of wide containers into %d groups", added)
    return added


def collapse_wrappers(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> int:
    """Merge wrapper groups into their parents until the nesting is affordable. Returns how many went.

    Groups nested deeper than ``limits.keep_group_depth`` always go; while ``nesting_work`` is still over
    ``limits.max_nesting_work`` the depth kept is halved, down to no wrapper at all.
    """
    if any(_rules_left(sheet.text or "") for sheet in root.iter(tag("style"))):
        return 0  # a rule left in a style sheet (a selector css.py does not resolve) may depend on the structure
    ids = referenced_ids(root)
    merged, keep = 0, limits.keep_group_depth
    while True:
        merged += _merge_below(root, keep, ids)
        if keep == 0 or nesting_work(root) <= limits.max_nesting_work:
            break
        keep //= 2
    if merged:
        logger.info("merged %d wrapper groups (kept those nested %d deep or less)", merged, keep)
    return merged
