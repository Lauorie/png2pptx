"""matrix(), transform lists, nested groups, root transforms and the stroke under transforms."""
from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

from conftest import slide_root
from features.shapegeom import commands, ellipse_points, frame_px, max_deviation, only, polyline
from features.transform_math import (
    TOL,
    Convert,
    Matrix,
    apply,
    assert_outline,
    check_rect,
    check_triangle,
    compose,
    rect_corners,
    rotate,
    scale,
    skew_x,
    translate,
)
from svgpptx import Converter

MATRICES = {
    "identity": (1, 0, 0, 1, 0, 0),
    "translation": (1, 0, 0, 1, 30, 40),
    "scale": (2, 0, 0, 3, 0, 0),
    "rotation90": (0, 1, -1, 0, 100, 0),
    "rot45-scale": (0.5, 0.5, -0.5, 0.5, 100, 100),
    "general": (1.2, 0.3, -0.4, 0.9, 15, -7),
    "mirror-shear": (-1, 0.5, 0.25, 1, 200, 10),
    "fractions": (0.707107, 0.707107, -0.707107, 0.707107, 1e1, 2.5e1),
}


@pytest.mark.parametrize("name", sorted(MATRICES))
def test_matrix_maps_every_corner_of_a_rect_and_a_triangle(convert: Convert, name: str) -> None:
    """matrix(a b c d e f): x' = a x + c y + e, y' = b x + d y + f, checked at every vertex."""
    matrix = MATRICES[name]
    text = " ".join(str(v) for v in matrix)
    check_rect(convert, f'transform="matrix({text})"', matrix)
    check_triangle(convert, f'<g transform="matrix({text})">{{}}</g>', matrix)


@pytest.mark.parametrize("separator", [" ", ",", ", ", "\n", "  ,  "])
def test_matrix_separators(convert: Convert, separator: str) -> None:
    matrix = MATRICES["general"]
    check_rect(convert, f'transform="matrix({separator.join(str(v) for v in matrix)})"', matrix)


def test_matrix_translation_and_scale_keep_the_preset_rect(convert: Convert) -> None:
    """A matrix without rotation or shear leaves the rect a native rectangle on the mapped frame (here 40,20,200,120: matrix(2 0 0 3 0 0) then +(30,40) gives x 70, y 70)."""
    shape = check_rect(convert, 'transform="matrix(2 0 0 3 30 40)"', (2, 0, 0, 3, 30, 40))
    assert frame_px(shape) == pytest.approx((70, 70, 200, 120), abs=TOL)


def test_matrix_of_an_ellipse_is_a_bezier_ellipse_within_bound(convert: Convert) -> None:
    """Approximation: a general matrix turns the ellipse into four Béziers within 0.02 px of the true image."""
    matrix = MATRICES["general"]
    _, root = convert('<ellipse cx="100" cy="80" rx="40" ry="20" fill="red" transform="matrix(1.2 0.3 -0.4 0.9 15 -7)"/>')
    (ring,) = polyline(commands(only(root))[0])
    assert max_deviation(ring, apply(matrix, ellipse_points(100, 80, 40, 20))) <= 0.02


def test_singular_matrix_collapses_the_shape_to_no_area(convert: Convert) -> None:
    """scale(0 1) flattens the rect onto a line; the emitted shape has a zero (1 EMU) width."""
    _, root = convert('<rect width="5" height="5" fill="green"/><rect x="20" y="10" width="100" height="40" transform="scale(0 1)"/>')
    flat = [s for s in root.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}sp") if frame_px(s)[2] < 0.01]
    assert len(flat) == 1


# --- transform.list ---------------------------------------------------------------------------

LISTS = {
    "translate(10 20) scale(2)": compose(translate(10, 20), scale(2)),
    "scale(2) translate(10 20)": compose(scale(2), translate(10, 20)),
    "translate(10,20),scale(2)": compose(translate(10, 20), scale(2)),
    "translate(10 20)scale(2)": compose(translate(10, 20), scale(2)),
    "  translate( 10 , 20 )   scale( 2 ) ": compose(translate(10, 20), scale(2)),
    "translate(30 40) rotate(30)": compose(translate(30, 40), rotate(30)),
    "rotate(30) translate(30 40)": compose(rotate(30), translate(30, 40)),
    "rotate(30) scale(2 1)": compose(rotate(30), scale(2, 1)),
    "scale(2 1) rotate(30)": compose(scale(2, 1), rotate(30)),
    "translate(50 50) rotate(45) translate(-50 -50)": rotate(45, 50, 50),
    "rotate(10) skewX(20) scale(1.5 0.5) translate(3 4)": compose(rotate(10), skew_x(20), scale(1.5, 0.5), translate(3, 4)),
    "translate(10) translate(0 5) translate(5)": translate(15, 5),
}


@pytest.mark.parametrize("text", sorted(LISTS))
def test_transform_list_applies_right_to_left(convert: Convert, text: str) -> None:
    """The last function is applied to the shape first; each outline vertex equals the matrix product's image."""
    check_rect(convert, f'transform="{text}"', LISTS[text])
    check_triangle(convert, f'<g transform="{text}">{{}}</g>', LISTS[text])


def test_the_order_of_a_list_matters(convert: Convert) -> None:
    """Sanity of the expectations: the two orders of translate/scale give different frames, and the converter follows each."""
    first = check_rect(convert, 'transform="translate(10 20) scale(2)"', LISTS["translate(10 20) scale(2)"])
    second = check_rect(convert, 'transform="scale(2) translate(10 20)"', LISTS["scale(2) translate(10 20)"])
    assert frame_px(first) == pytest.approx((50, 40, 200, 80), abs=TOL)
    assert frame_px(second) == pytest.approx((60, 60, 200, 80), abs=TOL)


# --- nested groups ----------------------------------------------------------------------------

def test_nested_groups_compose_outer_after_inner(convert: Convert) -> None:
    """<g translate(10 20)><g scale(2)>rect</g></g>: the rect is scaled first, then moved: frame (50,40,200,80)."""
    _, root = convert('<g transform="translate(10 20)"><g transform="scale(2)"><rect x="20" y="10" width="100" height="40" fill="red"/></g></g>')
    assert frame_px(only(root)) == pytest.approx((50, 40, 200, 80), abs=TOL)


def test_nested_groups_in_the_other_order(convert: Convert) -> None:
    """<g scale(2)><g translate(10 20)>rect</g></g>: frame (60,60,200,80)."""
    _, root = convert('<g transform="scale(2)"><g transform="translate(10 20)"><rect x="20" y="10" width="100" height="40" fill="red"/></g></g>')
    assert frame_px(only(root)) == pytest.approx((60, 60, 200, 80), abs=TOL)


@pytest.mark.parametrize("wrapper, matrix", [
    ('<g transform="translate(5 5)"><g transform="rotate(30)"><g transform="scale(2 1)">{}</g></g></g>',
     compose(translate(5, 5), rotate(30), scale(2, 1))),
    ('<g transform="scale(-1 1)"><g transform="rotate(90)">{}</g></g>', compose(scale(-1, 1), rotate(90))),
    ('<g transform="rotate(90 100 100)"><g transform="translate(50 0)">{}</g></g>', compose(rotate(90, 100, 100), translate(50, 0))),
    ('<g transform="translate(10 20)"><g><g transform="translate(1 2)">{}</g></g></g>', translate(11, 22)),
    ('<g transform="rotate(20)"><g transform="rotate(25)">{}</g></g>', rotate(45)),
])
def test_deep_nesting_equals_the_product_of_the_matrices(convert: Convert, wrapper: str, matrix: Matrix) -> None:
    check_triangle(convert, wrapper, matrix)


def test_group_and_element_transforms_combine(convert: Convert) -> None:
    """The group's transform is applied after the element's own: <g translate(10 20)><rect scale(2)/></g> is frame (50,40,200,80)."""
    _, root = convert('<g transform="translate(10 20)"><rect x="20" y="10" width="100" height="40" fill="red" transform="scale(2)"/></g>')
    assert frame_px(only(root)) == pytest.approx((50, 40, 200, 80), abs=TOL)


def test_a_group_transform_reaches_every_child(convert: Convert) -> None:
    """Two children of a rotated group are both rotated about the group's origin."""
    _, root = convert('<g transform="rotate(90 100 100)"><circle cx="150" cy="100" r="10" fill="red"/><circle cx="100" cy="150" r="5" fill="blue"/></g>')
    frames = sorted(round(v, 2) for s in root.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}sp") for v in frame_px(s)[:2])
    assert frames == sorted([round(100 - 10, 2), round(150 - 10, 2), round(50 - 5, 2), round(100 - 5, 2)])


# --- transform on the root element ------------------------------------------------------------

def _root_convert(converter: Converter, tmp_path: Path, transform: str) -> etree._Element:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" width="400" height="300" transform="{transform}">'
           '<rect x="20" y="10" width="100" height="40" fill="#ff0000"/></svg>')
    target = tmp_path / "root.pptx"
    result = converter.convert_text(svg, target)
    assert result.ok, result.error_message
    return only(slide_root(target))


@pytest.mark.parametrize("text, matrix", [("translate(30 40)", translate(30, 40)), ("rotate(90 200 150)", rotate(90, 200, 150)), ("scale(0.5)", scale(0.5))])
def test_transform_on_the_root_element_applies_to_the_content(converter: Converter, tmp_path: Path, text: str, matrix: Matrix) -> None:
    """SVG 2 allows transform on the outermost svg: the content is mapped as if wrapped in a group."""
    assert_outline(_root_convert(converter, tmp_path, text), apply(matrix, rect_corners()))
