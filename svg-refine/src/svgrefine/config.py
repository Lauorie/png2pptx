"""Every tunable of the refiner, read from one JSON file (the package ships default.json)."""
from __future__ import annotations

import json
from dataclasses import dataclass, fields, is_dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Type, TypeVar

T = TypeVar("T")
DEFAULT = Path(__file__).with_name("default.json")


@dataclass(frozen=True)
class Fidelity:
    """The one quality standard every candidate representation is held to."""
    view_width: int          # judged as seen with the canvas this many pixels wide (larger canvases are shrunk)
    blur_sigma: float        # both images are blurred this much first: anti-aliasing is not a difference
    coarse_delta_e: float    # ... for what is judged at a coarser scale (labels, thin strokes, dashes): pixels of
                             # a label or a hairline differ between renderers by more than a fill's do, and the
                             # reviewers' eyes do not tell a good label from a bad one by them
    text_max_flaw_px: int    # ... and the largest flaw of a label
    text_blur_em: float      # text is judged blurred by this share of its size, about one stroke: no deployed
                             # font has the original's glyph shapes, but place, size, weight and colour must match
    stroke_blur_width: float # a shape seen only through its stroke is judged blurred by this share of the stroke's
                             # width: its cross-section is the rasterizer's, but place, weight and colour must match
    dash_blur_period: float  # dashed strokes are seen blurred by this share of their dash period: no renderer
                             # keeps the dash phase, but place, width, colour and duty must match
    align_px: int            # a candidate may sit this far off and still count as the same drawing
    delta_e: float           # CIELAB distance under which a pixel's colour counts as reproduced
    detail_sigma: float      # Gaussian window over which local detail (the spread of colour) is measured
    detail_floor: float      # spread below this (CIELAB) is not visible detail
    detail_ratio: float      # local detail may shrink or grow by at most this factor
    min_share: float         # share of pixels that must be reproduced
    max_flaw_px: int         # largest connected area left unreproduced, in pixels of the view
    mend_share: float        # a traced part stays when the flaws to paint over are no more than this share of it


@dataclass(frozen=True)
class Overlays:
    probe_scale: float       # coverage of each model element is first measured at this scale
    inside_share: float      # an element belongs to a raster when this share of it lies on the raster
    thin_px: float           # kept elements no thicker than this (half-width) have the pixels beneath rebuilt
    inpaint_radius: int
    drawing_min_elements: int   # this many touching shapes of one wordless group are one drawing (an icon)
    drawing_gap_px: int         # ... touching: their boxes no further apart than this
    promotion_rounds: int       # onbase: rounds of taking back what the slide fails on, topmost first
    ground_align_px: int        # onbase: a shape over the ground lies this close to the original's of it (the
                                # original's own shows beside one further off, an outline twice)


@dataclass(frozen=True)
class Glyphs:
    """Where to look for a label's glyphs in the original: only proposes candidates, verification decides."""
    ink_delta_e: float       # a stroke pixel lies within this CIELAB distance of the label's fill colour
    pad_em: float
    max_height_em: float
    width_share: float      # a label set in another face may run this share of its length longer or shorter
    rule_em: float          # a piece thinner than this share of the size and longer than the size is a rule
    search_em: float        # the original's label is looked for this many sizes around the model's
    blur_em: float          # label and original are matched blurred by this share of the size (about a stroke)
    extent_em: float        # the original's glyphs of a label must lie within this share of the size of it
    ink_share: float        # when the model's colour is the paper's, the label's is that of this share of the
                            # matched box farthest from the paper
    profile_em: float       # ink along the line is compared blurred by this share of the size
    weight_tolerance: float  # a label's ink may differ from the original's by this much (natural log)
    height_tolerance: float  # ... and its height from the glyphs' by this much (natural log)
    size_tolerance: float    # labels of one style are of one size: one written (in logs) further than this from
                             # the style's median size is not what the original shows beside the others
    min_view_px: float       # a label smaller than this at view size is not written: at a few pixels a stroke the
                             # standard cannot tell one face from another, and the eye does
    other_face_margin: float  # a weight or kind of face the model did not name must fit better by this much (the
                              # sum of the three misfits)
    min_match: float        # weakest normalised correlation taken for the label
    min_ink: float          # the place must vary at least this share as much as the label's rendering does


@dataclass(frozen=True)
class Face:
    family: str              # a face every PowerPoint and WPS has
    regular: str             # font files with its metrics, for measuring (fonts.conf renders the family with them)
    bold: str
    italic: str
    bold_italic: str


@dataclass(frozen=True)
class Text:
    sans: Face
    serif: Face
    monospace: Face
    handwriting: Face        # the casual script every Office has; no italic of its own
    east_asian_sans: Face    # the a:ea faces svgpptx gives Chinese, Japanese and Korean characters (fonts.EAST_ASIAN_FACES)
    east_asian_serif: Face
    min_ratio: float         # a refit may change the size at most this much
    max_ratio: float


@dataclass(frozen=True)
class Shapes:
    """How far a shape's counterpart in the original may lie from the model's drawing of it to be refitted
    onto it: only proposes candidates, verification decides."""
    pad_share: float         # search this share of the shape's shorter side around it
    min_pad_px: int          # and at least this many pixels; sides shorter than twice this are not resized
    min_ratio: float         # the counterpart's sides are within these ratios of the shape's
    max_ratio: float
    search_px: int           # the search looks at the shape's surroundings shrunk to this many pixels across
    grid: int                # in steps of the reach over this many
    colours: int             # a shape is matched as at most this many colours (a gradient's run in bands)


@dataclass(frozen=True)
class Drift:
    view_px: int             # the displacement field is found with the canvas shrunk to this many pixels across
    blur_px: float           # both images blurred this much (shrunk pixels) first: style is not displacement
    max_share: float         # a drift beyond this share of the canvas's longer side is not taken


@dataclass(frozen=True)
class Partition:
    min_main_fraction: float
    min_area: int
    iou_limit: float
    contain: float
    grow: int
    min_residual: int
    piece_gap: int           # leftover pieces no further apart than this are one part (a dashed line's dashes)
    split_area: int
    outline_luma: float
    min_segment: int


@dataclass(frozen=True)
class Trace:
    dilate: int              # overlap into neighbouring regions, never into what lies beneath
    under_tolerance: int     # per channel: a pixel this close to what lies beneath is left transparent
    under_class: float       # Lab distance at which a colour class is the background itself
    colour_tolerance: float  # first attempt: fewest flat colours keeping the mean Lab error under this
    max_colours: int         # second attempt, when the first fails verification
    sample: int
    speckle: int
    max_paths_per_kpx: float  # more paths per 1000 pixels than this is not an editable drawing
    drawing_paths: int       # ... unless it has no more than this many in all: a small part is a drawing
    drawing_flaw: float      # paths that fail stand all the same while no more than this share of the region is flawed
    drawing_grain: float     # ... or while a pixel differs from its neighbourhood's mean by no more than this
    drawing_tone_share: float  # ... over this share of it: a drawing, as a photograph is not
    supersample: int         # anti-aliasing is resolved and traced at up to this many times the resolution
    supersample_pixels: int  # ... as long as the finer crop has no more pixels than this
    rim_px: float            # how far from a colour its anti-aliased rim reaches
    mix_distance: float      # sRGB distance from the segment between two colours within which a pixel is their mix
    mix_margin: float        # a class within this share of a drawn colour is that colour, not a mix with it
    mix_sample: int          # pixels of a class sampled to tell whether it is a rim


@dataclass(frozen=True)
class Shading:
    """Regions shaded evenly, filled with a gradient (shading.shaded)."""
    min_area: int            # pixels: a smaller region is traced flat
    stops: int               # the ramp is read at this many places along it
    min_share: float         # this share of the region lies on the ramp, the rest is traced over it
    min_range: float         # Lab distance the ramp covers over the body of the area: less is one colour
    max_step: float          # share of that distance two neighbouring stops may differ by: more is two flat colours
    ground_share: float      # share of a large smooth area on one ramp that makes it a shaded ground
    grounds: bool            # whether shaded grounds are looked for at all (shadegrounds)
    regions: bool            # whether a region that fails flat tracing is tried as a gradient (shading.shaded)


@dataclass(frozen=True)
class Lines:
    """Straight thin lines rebuilt as strokes (lines.straight_lines); lengths in view pixels."""
    max_width: float         # what is drawn wider than this is an area, not a line
    min_width: float         # ... and a line holds at least this much ink across
    min_length: float        # a line is at least this long
    min_segment: float       # ... and each straight run of it this long: a curve is left to be traced
    tolerance: float         # how far a straight run may stray from the pixels it follows
    through: float           # a line runs on through a crossing when it leaves it within this many degrees of straight on
    curve_turn: float        # degrees: corners turning the same way by less than this, one after another, are a curve
    head_size: float         # an arrowhead is no longer than this many widths of its line, or of the widest line
    min_dashes: int          # a dashed line has at least this many dashes
    max_dash_gap: float      # ... each no further from the next than this many times its own length (a dot: its width)


@dataclass(frozen=True)
class Reader:
    """The text detector that says where the original writes its lines (reading.READERS)."""
    kind: str
    params: Mapping[str, Any]
    min_confidence: float    # a line read with less than this is not trusted
    min_similarity: float    # a label is a line (or part of one) that shares this much of its characters
    exact_below: int         # ... all of them when the label has no more characters than this
    reach: float             # ... and stands no further from it than this share of the canvas diagonal
    distance_weight: float   # a match at the full reach counts this much less than one in place
    piece_reach: float       # lines read within the label's box, grown by this share of its shorter side,
    piece_gap: float         # pieces of one label along a line stand no further apart than this many times their height
    piece_similarity: float  # ... are the label in pieces when together they share this much of its characters


@dataclass(frozen=True)
class Segmenter:
    kind: str                # a name registered in segment.SEGMENTERS
    params: Mapping[str, Any]


@dataclass(frozen=True)
class Photos:
    """Photographs kept as pictures (photos.photographs)."""
    kind: str                # a name registered in segment.SEGMENTERS, asked for photographs
    params: Mapping[str, Any]
    max_share: float         # a photograph covers at most this share of the canvas: more is rebuilt, not pictured
    min_area: int            # ... and at least this many pixels
    min_fill: float          # one filling this share of its box is the box


@dataclass(frozen=True)
class Naming:
    leader_reach_em: float   # a model line counts as a label's leader when it starts this close to the label
    region_radius: int
    label_reach_em: float


@dataclass(frozen=True)
class Converter:
    """How the slide is made from the refined SVG; the last check judges that slide as LibreOffice draws it."""
    python: str              # interpreter of the svg2ooxml environment, relative to the project if not absolute
    max_path_cost: int
    max_drawn: int           # shapes, texts and pictures the converter takes in one slide
    budget_share: float      # the share of those limits the rebuilt parts are held to
    max_markup_bytes: int    # the converter's limit on a slide's markup: a rebuilt slide is all paths
    text_raise_em: float     # how far svg2ooxml sets text too low, in em (measured in LibreOffice)
    timeout_s: int           # for one conversion or one rendering
    delivery_rounds: int     # times the delivered slide may be patched where it fails and drawn again


@dataclass(frozen=True)
class Config:
    content_distance: float  # Lab-ish distance from what the model paints beneath, above which a pixel is content
    content_min_area: int    # connected content smaller than this many pixels is noise
    content_faint_distance: float   # ... and this far off it, a flat area is a pale ground
    content_faint_area: int         # ... when it has at least this many pixels
    content_faint_seed: int         # ... and a flat patch of this many shows its colour
    content_faint_depth: int        # grounds lying on grounds are looked for this deep
    fidelity: Fidelity
    overlays: Overlays
    glyphs: Glyphs
    text: Text
    shapes: Shapes
    drift: Drift
    partition: Partition
    trace: Trace
    shading: Shading
    lines: Lines
    reader: Reader
    segmenter: Segmenter
    photos: Photos
    naming: Naming
    converter: Converter


def _build(cls: Type[T], data: Mapping[str, Any]) -> T:
    names = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(names)
    missing = set(names) - set(data)
    if unknown or missing:
        raise ValueError(f"{cls.__name__}: unknown keys {sorted(unknown)}, missing keys {sorted(missing)}")
    values = {}
    for name, f in names.items():
        kind = globals().get(f.type) if isinstance(f.type, str) else f.type
        value = data[name]
        if is_dataclass(kind):
            value = _build(kind, value)
        elif isinstance(value, dict):
            value = MappingProxyType(dict(value))
        values[name] = value
    return cls(**values)


def load(path: Path) -> Config:
    return _build(Config, json.loads(path.read_text()))
