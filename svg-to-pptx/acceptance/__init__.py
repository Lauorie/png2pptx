"""Acceptance harness for svgpptx (not shipped with the wheel)."""

from .features import Feature, load_features

__all__: list[str] = ["Feature", "load_features"]
