"""Path closepath and subpaths."""
from __future__ import annotations

from typing import Callable, List

import pytest

from conftest import Converted
from features.shapegeom import Point, commands, corners, frame_px, names, only

TOL = 0.01
Convert = Callable[..., Converted]


def _paths(convert: Convert, d: str, attrs: str = 'fill="#ff0000" stroke="#0000ff"'):
    _, root = convert(f'<path d="{d}" {attrs}/>')
    shape = only(root)
    return shape, commands(shape)


def _near(points: List[Point]) -> list:
    return [pytest.approx(p, abs=TOL) for p in points]


# --- path.closepath ---------------------------------------------------------------------------

@pytest.mark.parametrize("z", ["Z", "z"])
def test_closepath_closes_the_subpath_at_its_start(convert: Convert, z: str) -> None:
    """Both spellings end the path with a:close after returning to the start (10,10); the vertices are the triangle's."""
    _, (listing,) = _paths(convert, f"M10 10 L50 10 L50 50 {z}")
    assert names(listing)[0] == "moveTo" and names(listing)[-1] == "close"
    assert corners(listing)[:3] == _near([(10, 10), (50, 10), (50, 50)])
    assert all(c == pytest.approx((10, 10), abs=TOL) for c in corners(listing)[3:])


def test_without_closepath_the_subpath_stays_open(convert: Convert) -> None:
    _, (listing,) = _paths(convert, "M10 10 L50 10 L50 50")
    assert "close" not in names(listing)


def test_relative_lineto_after_closepath_starts_from_the_subpath_start(convert: Convert) -> None:
    """After Z the current point is (10,10), not (50,50): ``l10 0`` ends at (20,10), never at (60,50)."""
    _, (listing,) = _paths(convert, "M10 10 L50 10 L50 50 Z l10 0")
    assert corners(listing)[-1] == pytest.approx((20, 10), abs=TOL)
    assert all(abs(p[0] - 60) > 1 for p in corners(listing))


def test_absolute_lineto_after_closepath_continues_from_the_start(convert: Convert) -> None:
    """``Z L10 50``: a segment from (10,10) to (10,50); the fill outline still contains the closing edge back to (10,10)."""
    _, (listing,) = _paths(convert, "M10 10 L50 10 L50 50 Z L10 50")
    pts = corners(listing)
    assert pts[-2:] == _near([(10, 10), (10, 50)])  # the closing edge to the start, then the new segment from there


def test_relative_moveto_after_closepath_is_relative_to_the_start_point(convert: Convert) -> None:
    """``Z m5 5 l10 0`` starts a new subpath at (10,10)+(5,5) = (15,15) and runs to (25,15)."""
    _, (listing,) = _paths(convert, "M10 10 h40 v40 z m5 5 l10 0")
    assert corners(listing)[-2:] == _near([(15, 15), (25, 15)])


def test_closepath_followed_by_moveto_keeps_a_close_for_the_first_subpath(convert: Convert) -> None:
    """``Z M100 100 h10``: the first subpath closes, the second is a separate open one."""
    _, (listing,) = _paths(convert, "M10 10 L50 10 L50 50 z M100 100 h10")
    assert names(listing).count("close") == 1 and names(listing).count("moveTo") == 2
    assert names(listing).index("close") < names(listing).index("moveTo", 1)
    assert corners(listing)[-2:] == _near([(100, 100), (110, 100)])


def test_closepath_drawing_continuation_loses_the_close_in_drawingml(convert: Convert) -> None:
    """Approximation: a command after Z without a new M is appended to the same DrawingML subpath, so the triangle gets
    no a:close (its outline is the same polyline, only the join at (10,10) becomes two butt ends)."""
    _, (listing,) = _paths(convert, "M10 10 L50 10 L50 50 Z L10 50")
    assert "close" not in names(listing)


# --- path.subpaths ----------------------------------------------------------------------------

def test_a_hole_stays_in_the_same_drawingml_path(convert: Convert) -> None:
    """Outer 40 x 40 square and an inner 20 x 20 square wound the other way are two closed subpaths of one a:path,
    which is what lets a fill leave the hole open."""
    _, paths = _paths(convert, "M10 10 h40 v40 h-40 z M20 20 v20 h20 v-20 z")
    assert len(paths) == 1
    (listing,) = paths
    assert names(listing).count("moveTo") == 2 and names(listing).count("close") == 2
    pts = corners(listing)
    assert pts[:4] == _near([(10, 10), (50, 10), (50, 50), (10, 50)])
    inner = list(pts[5:])
    assert inner[:4] == _near([(20, 20), (20, 40), (40, 40), (40, 20)])


def test_disjoint_parts_share_one_frame_that_is_their_union(convert: Convert) -> None:
    """Two squares far apart: one shape whose frame spans both and whose subpaths keep absolute positions."""
    shape, (listing,) = _paths(convert, "M10 10 h20 v20 h-20 z M100 80 h30 v10 h-30 z")
    assert frame_px(shape) == pytest.approx((10, 10, 120, 80), abs=TOL)
    pts = corners(listing)
    second = next(i for i, p in enumerate(pts) if p == pytest.approx((100, 80), abs=TOL))
    assert pts[second:second + 3] == _near([(100, 80), (130, 80), (130, 90)])


def test_three_subpaths_in_order(convert: Convert) -> None:
    _, (listing,) = _paths(convert, "M10 10 L20 10 M30 30 L40 30 M50 50 L60 50", attrs='fill="none" stroke="#0000ff"')
    assert names(listing) == ["moveTo", "lnTo"] * 3
    assert corners(listing) == _near([(10, 10), (20, 10), (30, 30), (40, 30), (50, 50), (60, 50)])
