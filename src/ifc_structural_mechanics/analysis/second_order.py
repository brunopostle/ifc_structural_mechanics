"""Second-order runs: their loads and their imperfect geometry (cmk6).

Each load combination with ``second_order`` (``ifc/second_order.py``) is
solved by itself after the first-order analysis: the same model, its nodes
moved by the imperfections, one ``*STEP, NLGEOM`` with its load cases times
their factors, in a directory of its own. Its results replace the sum of its
load cases' that a first-order combination has. Only combinations: a
nonlinear result cannot be added to others, so second order is for the loads
that act together, and a load case by itself is a combination of it alone.

CalculiX's NLGEOM is large-deformation analysis, which for the small
rotations of a structure in service is second-order theory (measured on a
pin-ended column against e0 / (1 - N / Ncr) to 0.5% at 0.8 Ncr,
``docs/design/known_limitations.md``). Above the critical load it finds the
large deflection the structure takes, not a failure.
"""

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from ..domain.second_order import SecondOrder, second_order_of
from ..utils.error_handling import AnalysisError
from .buckling_loads import (
    BucklingLoadSet,
    _combination_names,
    _combination_set,
)

#: Load increments of a second-order step: CalculiX starts with a tenth of the
#: load and takes no more than that at a time, so the path to the load is
#: followed (measured on the column: one increment of the whole load finds the
#: same answer at 0.3 Ncr, and may jump past a limit point)
INCREMENT = 0.1


def second_order_sets(model: Any) -> List[Tuple[BucklingLoadSet, SecondOrder]]:
    """The load combinations analysed to second order, each as the set of
    loads its run applies, with its settings.

    A combination none of whose load cases has loads has no run, as it has
    no first-order results (``W-LOD-004``).

    Raises:
        AnalysisError: ``E-LOD-016`` for one with support displacements or
            temperature loads.
    """
    cases = [g for g in model.load_groups if g.is_load_case and g.has_actions]
    by_id = {g.id: g for g in cases}
    sets: List[Tuple[BucklingLoadSet, SecondOrder]] = []
    for combination, name in _combination_names(model):
        settings = second_order_of(combination)
        if settings is None:
            continue
        found = _combination_set(combination, name, by_id)
        if found is not None:
            sets.append((found, settings))
    for load_set, _ in sets:
        groups = [by_id[g] for g in load_set.factors]
        moved = [d.id for g in groups for d in g.support_displacements]
        heated = [t.id for g in groups for t in g.temperature_loads]
        if moved or heated:
            first = (moved or heated)[0]
            raise AnalysisError(
                f"{load_set.name} is analysed to second order and has "
                + (f"{len(moved)} support displacement(s) " if moved else "")
                + ("and " if moved and heated else "")
                + (f"{len(heated)} temperature load(s) " if heated else "")
                + f"(the first is {first}), which a second-order run does not "
                "take yet.",
                code="E-LOD-016",
                ifc_guids=[load_set.ifc_guid or ""] + moved + heated,
            )
    return sets


def member_axes(
    geometry: Any, frame: Optional[Sequence[Sequence[float]]]
) -> Optional[Dict[str, List[float]]]:
    """A curve member's axes, as ``section_axes`` in results.json gives them.

    ``x`` runs from the first point of the member's geometry to the last;
    ``1`` is the section's first direction, as analysed (the second of the
    element's ``beam_section_frames``), made square to ``x``; ``2 = x cross
    1``. None without a frame or a length.
    """
    if frame is None or not isinstance(geometry, (list, tuple)):
        return None
    try:
        x = [float(b) - float(a) for a, b in zip(geometry[0], geometry[-1])]
    except (TypeError, ValueError, IndexError):
        return None
    length = math.sqrt(sum(v * v for v in x))
    if length < 1e-12:
        return None
    x = [v / length for v in x]
    d1 = [float(v) for v in frame[1]]
    dot = sum(a * b for a, b in zip(x, d1))
    d1 = [a - dot * b for a, b in zip(d1, x)]
    norm = math.sqrt(sum(v * v for v in d1))
    if norm < 1e-9:
        return None
    d1 = [v / norm for v in d1]
    d2 = [
        x[1] * d1[2] - x[2] * d1[1],
        x[2] * d1[0] - x[0] * d1[2],
        x[0] * d1[1] - x[1] * d1[0],
    ]
    return {"x": x, "1": d1, "2": d2}


def imperfection_offsets(
    settings: SecondOrder,
    nodes: Mapping[int, Sequence[float]],
    members: Mapping[str, Any],
    member_nodes: Mapping[str, Sequence[int]],
    member_frames: Mapping[str, Optional[Sequence[Sequence[float]]]],
    support_nodes: Sequence[int],
) -> Tuple[Dict[int, np.ndarray], Dict[str, Any]]:
    """How far each node moves, and what was done, for results.json.

    Sway moves every node by the inclination times its height above the
    lowest support node (the lowest node, without supports). A bow moves the
    nodes of each of its members by ``ratio * L * sin(pi t)`` along the
    member's section axis, ``t`` the node's place along the line between its
    ends; their ends do not move.

    Args:
        settings: The load group's ``SecondOrder``.
        nodes: Every node's position.
        members: The curve members by id.
        member_nodes: The nodes of each member's elements.
        member_frames: A ``beam_section_frames`` entry of each member.
        support_nodes: The nodes of the supports.

    Raises:
        AnalysisError: ``E-SEC-011`` for a bowed member whose axes are not
            known (it has no beam elements).
    """
    offsets: Dict[int, np.ndarray] = {}
    record: Dict[str, Any] = {"sway": [float(v) for v in settings.sway]}
    if any(settings.sway):
        heights = [nodes[n][2] for n in support_nodes if n in nodes] or [
            p[2] for p in nodes.values()
        ]
        base = min(heights)
        record["sway_base_z_m"] = float(base)
        lean = np.array([settings.sway[0], settings.sway[1], 0.0])
        for node, position in nodes.items():
            offsets[node] = lean * (float(position[2]) - base)
    bows = []
    for bow in settings.bows:
        largest = 0.0
        for member_id in bow.members:
            member = members[member_id]
            axes = member_axes(member.geometry, member_frames.get(member_id))
            if axes is None:
                raise AnalysisError(
                    f"Member {member_id} is bowed by group {bow.group} and its "
                    "section axes are not known: it has no beam elements to "
                    "bow along them.",
                    code="E-SEC-011",
                    ifc_guids=[
                        getattr(member, "ifc_guid", None) or member_id,
                        bow.group,
                    ],
                )
            start = np.array(member.geometry[0], dtype=float)
            end = np.array(member.geometry[-1], dtype=float)
            length = float(np.linalg.norm(end - start))
            along = (end - start) / length
            way = np.array(axes[str(bow.axis)]) * bow.ratio * length
            for node in member_nodes.get(member_id, ()):
                t = float(np.dot(np.array(nodes[node], dtype=float) - start, along))
                t = min(max(t / length, 0.0), 1.0)
                move = way * math.sin(math.pi * t)
                offsets[node] = offsets.get(node, np.zeros(3)) + move
            largest = max(largest, abs(bow.ratio) * length)
        bows.append(
            {
                "group": bow.group,
                "ratio": bow.ratio,
                "axis": bow.axis,
                "members": [
                    getattr(members[m], "ifc_guid", None) or m for m in bow.members
                ],
                "largest_bow_m": largest,
            }
        )
    if bows:
        record["bows"] = bows
    record["largest_offset_m"] = float(
        max((float(np.linalg.norm(v)) for v in offsets.values()), default=0.0)
    )
    return offsets, record
