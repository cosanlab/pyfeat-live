"""Fex -> JSON-friendly per-face dicts.

Copied + lightly cleaned from the v1 components/_live_state.py
serialiser. Keeps the on-the-wire schema identical so the existing
overlay primitives (also ported) consume it without modification.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


_EMOTION_COLS = (
    "anger", "disgust", "fear", "happiness",
    "sadness", "surprise", "neutral",
)


def _blendshape_region_cols() -> tuple:
    """Blendshape coefficient names that have a mesh region (cached)."""
    from pyfeatlive_core.region_mesh import blendshape_region_names
    return blendshape_region_names()


def _rows_as_floats(fex: pd.DataFrame, columns: list[str]) -> list[list]:
    """Each row's values for ``columns`` as floats; missing or NaN is None."""
    values = fex.reindex(columns=columns).to_numpy(dtype=float)
    cleaned = values.astype(object)
    cleaned[np.isnan(values)] = None
    return cleaned.tolist()


def serialize_faces(
    fex: pd.DataFrame | None, *, mp_landmarks: bool
) -> list[dict[str, Any]]:
    if fex is None or len(fex) == 0:
        return []

    n_landmarks = 478 if mp_landmarks else 68

    # Iterating an Arrow-backed column index (pandas 3) is slow; do it once.
    names = fex.columns.tolist()
    cols = set(names)

    # For the mesh detectors (mp_landmarks=True) the full 478-point mesh may
    # live under different columns per detector:
    #   - MPDetector stores its 478 mesh in x_0..x_477 directly.
    #   - Detectorv2 stores only the dlib-68 subset in x_0..x_67; its full
    #     478 mesh lives in mesh_x_<i>/mesh_y_<i>.
    # Prefer mesh_x_/mesh_y_ when present so Detectorv2 yields a real 478 lm.
    use_mesh = mp_landmarks and "mesh_x_0" in cols
    if use_mesh:
        landmark_keys = [(f"mesh_x_{i}", f"mesh_y_{i}") for i in range(n_landmarks)]
    else:
        landmark_keys = [(f"x_{i}", f"y_{i}") for i in range(n_landmarks)]
    has_rect = all(
        c in cols
        for c in ("FaceRectX", "FaceRectY", "FaceRectWidth", "FaceRectHeight")
    )
    has_pose = all(c in cols for c in ("Pitch", "Roll", "Yaw"))
    has_gaze = all(c in cols for c in ("gaze_pitch", "gaze_yaw"))
    has_va = "valence" in cols and "arousal" in cols
    emotion_cols = [c for c in _EMOTION_COLS if c in cols]
    au_cols = [c for c in names if c.startswith("AU")]
    # Detectorv2 emits 52 ARKit blendshapes; serialise only the ones the mesh
    # overlay can draw (those with a region in py-feat's blendshape map).
    bs_cols = [c for c in _blendshape_region_cols() if c in cols]

    if "face_idx" in cols:
        face_idx_series = fex["face_idx"].tolist()
    else:
        face_idx_series = list(range(len(fex)))

    groups = {
        "rect": ["FaceRectX", "FaceRectY", "FaceRectWidth", "FaceRectHeight"] if has_rect else [],
        "lm": [key for pair in landmark_keys for key in pair],
        "pose": ["Pitch", "Roll", "Yaw"] if has_pose else [],
        "gaze": ["gaze_pitch", "gaze_yaw"] if has_gaze else [],
        "emotions": emotion_cols,
        "aus": au_cols,
        "blendshapes": bs_cols,
        "va": ["valence", "arousal"] if has_va else [],
    }
    spans, start = {}, 0
    for name, columns in groups.items():
        spans[name] = slice(start, start + len(columns))
        start += len(columns)
    rows = _rows_as_floats(fex, [c for columns in groups.values() for c in columns])

    out: list[dict[str, Any]] = []
    for row, fi in zip(rows, face_idx_series):
        face: dict[str, Any] = {"face_idx": int(fi)}
        if has_rect:
            face["rect"] = row[spans["rect"]]
        face["lm"] = row[spans["lm"]]
        if has_pose:
            face["pose"] = row[spans["pose"]]
        if has_gaze:
            face["gaze"] = row[spans["gaze"]]
        if emotion_cols:
            face["emotions"] = dict(zip(emotion_cols, row[spans["emotions"]]))
        if au_cols:
            face["aus"] = dict(zip(au_cols, row[spans["aus"]]))
        if bs_cols:
            face["blendshapes"] = dict(zip(bs_cols, row[spans["blendshapes"]]))
        if has_va:
            v, a = row[spans["va"]]
            if v is not None and a is not None:
                face["valence_arousal"] = {"valence": v, "arousal": a}
        out.append(face)
    return out
