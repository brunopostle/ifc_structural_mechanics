"""Envelopes point by point over load combinations (schema 1.30, ISM #3).

A member's ``combination_envelope`` is the largest of each value anywhere
along it, from one combination. Design needs more: the largest moment over a
support and the largest in a span usually come from different combinations,
and a short span may govern a deflection check with less deflection than the
long one beside it. These functions give, at each point along a curve member
(each station of its diagrams and deflected shapes), at each point of a
surface member's mesh and for each reaction of a support, the largest and the
smallest value over a set of combinations and the combination each is from.

Each value is ``{"max": [...], "min": [...], "max_from": [...],
"min_from": [...]}`` (scalars for a support), where ``max_from`` and
``min_from`` are indices into the results' ``load_combinations``. Where two
combinations give the same value, the first listed is named.
"""

from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .surface_fields import rounded

DIAGRAM_KEYS = ("N_N", "Vf1_N", "Vf2_N", "T_Nm", "Mf1_Nm", "Mf2_Nm")
SHAPE_KEYS = ("ux_m", "uy_m", "uz_m", "rx_rad", "ry_rad", "rz_rad")

# Distances closer than this are one station
_SAME_STATION_M = 1e-6


def _extremes(values: np.ndarray, indices: Sequence[int]) -> Dict[str, Any]:
    """The largest and smallest of each column of *values* (one row a
    combination) and the combination index of each."""
    top = np.argmax(values, axis=0)
    bottom = np.argmin(values, axis=0)
    columns = np.arange(values.shape[1])
    return {
        "max": [float(v) for v in values[top, columns]],
        "min": [float(v) for v in values[bottom, columns]],
        "max_from": [int(indices[i]) for i in top],
        "min_from": [int(indices[i]) for i in bottom],
    }


def _stations(diagrams: Sequence[Dict[str, List[float]]]) -> List[Tuple[float, int]]:
    """The stations an envelope of *diagrams* is given at: each distance
    any of them has, twice (before and after, side 0 and 1) where any of
    them jumps there, once (side 0) elsewhere."""
    distances: List[float] = []
    jumps: List[float] = []
    for diagram in diagrams:
        listed = diagram["distance_m"]
        distances.extend(listed)
        jumps.extend(
            a for a, b in zip(listed, listed[1:]) if abs(b - a) < _SAME_STATION_M
        )
    merged: List[float] = []
    for distance in sorted(distances):
        if not merged or distance - merged[-1] >= _SAME_STATION_M:
            merged.append(distance)
    stations: List[Tuple[float, int]] = []
    for distance in merged:
        stations.append((distance, 0))
        if any(abs(distance - j) < _SAME_STATION_M for j in jumps):
            stations.append((distance, 1))
    return stations


def _sampler(distances: np.ndarray, stations: List[Tuple[float, int]]):
    """How to read a diagram at *stations*: a function of its values giving
    them there, before a jump of its own at a station (side 0) or after it
    (side 1), and along a straight line between its stations."""
    at = np.array([d for d, _ in stations])
    exact = []
    for i, (distance, side) in enumerate(stations):
        near = np.flatnonzero(np.abs(distances - distance) < _SAME_STATION_M)
        if near.size:
            exact.append((i, int(near[-1] if side else near[0])))
    rows = np.array([i for i, _ in exact], dtype=int)
    columns = np.array([j for _, j in exact], dtype=int)

    def sample(values: np.ndarray) -> np.ndarray:
        sampled = np.interp(at, distances, values)
        sampled[rows] = values[columns]
        return sampled

    return sample


def diagram_envelope(
    diagrams: Dict[int, Dict[str, List[float]]],
    keys: Sequence[str] = DIAGRAM_KEYS,
) -> Optional[Dict[str, Any]]:
    """The envelope of a curve member's diagrams, one per combination index.

    The diagrams need not share their stations: the envelope is given at
    every station of any of them, with a diagram's value between its own
    stations along a straight line, and twice where any diagram jumps.
    """
    if not diagrams:
        return None
    indices = list(diagrams)
    listed = [diagrams[i] for i in indices]
    stations = _stations(listed)
    envelope: Dict[str, Any] = {"distance_m": [d for d, _ in stations]}
    samplers = [
        _sampler(np.asarray(d["distance_m"], dtype=float), stations) for d in listed
    ]
    for key in keys:
        if not all(key in d for d in listed):
            continue
        rows = [
            sample(np.asarray(diagram[key], dtype=float))
            for diagram, sample in zip(listed, samplers)
        ]
        envelope[key] = _extremes(np.asarray(rows), indices)
    return envelope


def combined_fields(
    by_case: Dict[str, Dict[str, List[float]]],
    factors: Dict[str, float],
    keys: Sequence[str],
) -> Optional[Dict[str, np.ndarray]]:
    """Fields given per load case at the same points (a curve member's
    deflected shapes, a surface member's fields), times their factors and
    added; None when a case of *factors* has none."""
    combined: Dict[str, np.ndarray] = {}
    for case, factor in factors.items():
        fields = by_case.get(case)
        if fields is None:
            return None
        for key in keys:
            if key in fields:
                term = factor * np.asarray(fields[key], dtype=float)
                combined[key] = combined[key] + term if key in combined else term
    return combined or None


def field_envelope(
    by_combination: Dict[int, Dict[str, np.ndarray]],
    keys: Sequence[str],
) -> Optional[Dict[str, Any]]:
    """The envelope, point by point, of fields given at the same points for
    each combination index. Values have six significant figures."""
    if not by_combination:
        return None
    indices = list(by_combination)
    envelope: Dict[str, Any] = {}
    for key in keys:
        if not all(key in f for f in by_combination.values()):
            continue
        values = np.asarray([by_combination[i][key] for i in indices])
        extremes = _extremes(values, indices)
        extremes["max"] = rounded(extremes["max"])
        extremes["min"] = rounded(extremes["min"])
        envelope[key] = extremes
    return envelope or None


def value_envelope(by_combination: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    """The envelope of single values (a support's reactions), per key."""
    keys: List[str] = []
    for values in by_combination.values():
        keys.extend(
            k for k, v in values.items() if isinstance(v, float) and k not in keys
        )
    envelope: Dict[str, Any] = {}
    for key in keys:
        chosen = {i: v[key] for i, v in by_combination.items() if key in v}
        top = max(chosen, key=lambda i: (chosen[i], -i))
        bottom = min(chosen, key=lambda i: (chosen[i], i))
        envelope[key] = {
            "max": chosen[top],
            "min": chosen[bottom],
            "max_from": top,
            "min_from": bottom,
        }
    return envelope
