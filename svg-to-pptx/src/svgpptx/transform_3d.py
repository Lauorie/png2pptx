"""3D transform functions without perspective, projected onto the drawing plane as Chromium does.

Without ``perspective()`` a 3D transform is affine, and what is drawn is the xy part of the 4x4 matrix (z is dropped):
``rotateX(60deg)`` squeezes y by cos 60, ``translateZ(10px)`` and ``scaleZ(3)`` change nothing, ``rotate3d(0, 0, 2, a)`` is
``rotate(a)``. Products are formed in 4x4 before the projection (a rotation about x followed by one about y is not the
product of their 2D parts).
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

from .geometry import Matrix

Mat4 = Tuple[Tuple[float, ...], Tuple[float, ...], Tuple[float, ...], Tuple[float, ...]]  # rows, column vectors: p' = M p
IDENTITY4: Mat4 = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))


def lift(m: Matrix) -> Mat4:
    """A 2D matrix (a, b, c, d, e, f) as 4x4."""
    a, b, c, d, e, f = m
    return ((a, c, 0.0, e), (b, d, 0.0, f), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))


def project(m: Mat4) -> Matrix:
    """The 2D matrix of what a 4x4 draws on the plane."""
    return (m[0][0], m[1][0], m[0][1], m[1][1], m[0][3], m[1][3])


def mul4(outer: Mat4, inner: Mat4) -> Mat4:
    """The transform that applies ``inner`` first."""
    return tuple(tuple(sum(outer[r][k] * inner[k][c] for k in range(4)) for c in range(4)) for r in range(4))  # type: ignore[return-value]


def translation(x: float, y: float, z: float) -> Mat4:
    return ((1.0, 0.0, 0.0, x), (0.0, 1.0, 0.0, y), (0.0, 0.0, 1.0, z), (0.0, 0.0, 0.0, 1.0))


def scaling(x: float, y: float, z: float) -> Mat4:
    return ((x, 0.0, 0.0, 0.0), (0.0, y, 0.0, 0.0), (0.0, 0.0, z, 0.0), (0.0, 0.0, 0.0, 1.0))


def axis_rotation(x: float, y: float, z: float, degrees: float) -> Mat4:
    """Rotation about an axis (any length; the zero vector gives no rotation)."""
    length = math.sqrt(x * x + y * y + z * z)
    if length == 0:
        return IDENTITY4
    x, y, z = x / length, y / length, z / length
    c, s, t = math.cos(math.radians(degrees)), math.sin(math.radians(degrees)), 1 - math.cos(math.radians(degrees))
    return ((t * x * x + c, t * x * y - s * z, t * x * z + s * y, 0.0),
            (t * x * y + s * z, t * y * y + c, t * y * z - s * x, 0.0),
            (t * x * z - s * y, t * y * z + s * x, t * z * z + c, 0.0),
            (0.0, 0.0, 0.0, 1.0))


def from_matrix3d(v: list) -> Optional[Mat4]:
    """``matrix3d`` (16 numbers, column-major); None when it has a perspective part."""
    rows = tuple(tuple(float(v[col * 4 + row]) for col in range(4)) for row in range(4))
    if rows[3] != (0.0, 0.0, 0.0, 1.0):
        return None
    return rows  # type: ignore[return-value]
