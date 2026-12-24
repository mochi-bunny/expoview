"""Overlay registry: one visual channel per overlay, colour reserved for review state."""

from __future__ import annotations

from revsurf.model.types import OverlayDefinition

OVERLAY_REGISTRY: tuple[OverlayDefinition, ...] = (
    OverlayDefinition(
        name="complexity",
        label="Cyclomatic complexity",
        type="number",
        channel="size",
        levels=("function", "class", "module"),
        rollup="max",
        value_range=(1.0, 20.0),
        principle="Simplicity",
    ),
    OverlayDefinition(
        name="coupling",
        label="Coupling (fan-in + fan-out)",
        type="number",
        channel="border_width",
        levels=("function", "class", "module"),
        rollup="mean",
        value_range=(0.0, 10.0),
        principle="Low coupling",
    ),
    OverlayDefinition(
        name="cohesion",
        label="Cohesion (LCOM inverse)",
        type="number",
        channel="opacity",
        levels=("class", "module"),
        rollup="mean",
        value_range=(0.0, 1.0),
        principle="High cohesion",
    ),
    OverlayDefinition(
        name="cycles",
        label="Dependency cycles",
        type="edges",
        channel="edge_highlight",
        levels=("module", "function"),
        principle="Acyclic dependencies",
    ),
    OverlayDefinition(
        name="layers",
        label="Layer violations",
        type="edges",
        channel="edge_dashed",
        levels=("module",),
        principle="Layered architecture",
    ),
    OverlayDefinition(
        name="hotspots",
        label="Churn × complexity",
        type="number",
        channel="halo",
        levels=("function", "module"),
        rollup="max",
        value_range=(0.0, 40.0),
        principle="Hotspots",
    ),
    OverlayDefinition(
        name="coverage",
        label="Acceptance vs developer coverage",
        type="badge",
        channel="badge",
        levels=("function", "class", "module"),
        rollup="min",
        value_range=(0.0, 1.0),
        principle="Verifiability",
    ),
    OverlayDefinition(
        name="duplicates",
        label="Near-duplicate utilities",
        type="edges",
        channel="edge_link",
        levels=("function",),
        principle="DRY / reuse",
    ),
)

_BY_NAME: dict[str, OverlayDefinition] = {item.name: item for item in OVERLAY_REGISTRY}


def list_overlays() -> list[OverlayDefinition]:
    return list(OVERLAY_REGISTRY)


def get_overlay_definition(name: str) -> OverlayDefinition | None:
    return _BY_NAME.get(name)
