"""Display helpers for embedding formation-map SVGs in Streamlit."""

from __future__ import annotations

import base64
from collections.abc import Mapping
import mimetypes
from pathlib import Path
from typing import Any

from ming_world_engine.ui.formation_assets import FORMATION_ASSETS
from ming_world_engine.ui.formation_map import build_formation_model, render_formation_svg


REPO_ROOT = Path(__file__).resolve().parents[3]


def _root_path(root: str | Path | None = None) -> Path:
    return Path(root) if root is not None else REPO_ROOT


def formation_data_uri_assets(root: str | Path | None = None) -> dict[str, str]:
    """Return formation asset ids mapped to data URIs for iframe-safe SVG use."""

    base = _root_path(root)
    assets: dict[str, str] = {}
    for asset_id, relative_path in FORMATION_ASSETS.items():
        path = base / relative_path
        if not path.is_file():
            continue
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        assets[asset_id] = f"data:{mime};base64,{encoded}"
    return assets


def formation_asset_mtime_signature(root: str | Path | None = None) -> tuple[tuple[str, int], ...]:
    """Return stable asset mtimes for Streamlit cache invalidation."""

    base = _root_path(root)
    signature: list[tuple[str, int]] = []
    for asset_id, relative_path in FORMATION_ASSETS.items():
        path = base / relative_path
        mtime_ns = path.stat().st_mtime_ns if path.is_file() else -1
        signature.append((asset_id, int(mtime_ns)))
    return tuple(signature)


def build_formation_svg_for_display(
    snapshot: Mapping[str, Any],
    view: str,
    assets: Mapping[str, str],
) -> str:
    """Build responsive SVG markup from an already-cached snapshot mapping."""

    model = build_formation_model(snapshot, view)
    svg = render_formation_svg(model, assets)
    return svg.replace("<svg ", '<svg width="100%" height="100%" ', 1)


__all__ = [
    "build_formation_svg_for_display",
    "formation_asset_mtime_signature",
    "formation_data_uri_assets",
]
