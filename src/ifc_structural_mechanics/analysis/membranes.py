"""Membranes: surface members that carry force in their plane only (``94g.48``).

An ``IfcStructuralSurfaceMember`` of PredefinedType ``MEMBRANE_ELEMENT``, the
usual idealisation of a timber-frame or masonry racking wall. CalculiX's own
membrane elements are of no use for it
(``docs/design/known_limitations.md``), so it is a shell
``MEMBRANE_THINNING`` times thinner of a material as many times stiffer and
denser: its stiffness in its plane and its mass are its own, its bending
stiffness 1% of a shell's. What little bending is left would carry a load
across its plane, and move absurdly far, so such a load is refused here, and
what reaches it through its joints is looked for in the results.
"""

from typing import Any, Dict, List, Optional

import numpy as np

from ..domain.load import AreaLoad, LineLoad
from ..domain.structural_member import SurfaceMember
from ..utils.error_handling import ModelExtractionError
from ..utils.messages import warning
from ..utils.vectors import cross3
from .boundary_condition_handling import _self_weight_acceleration, _to_global_axes

# Share of a load that may act across a membrane: a wall a little out of plumb
ACROSS_SHARE = 0.01
# Largest shear force per length across a membrane, as a share of the largest
# force per length in its plane, before the results are warned of
SHEAR_SHARE = 0.05
# The same as a share of the largest force per length in its plane in any load
# case, below which it is no more than noise: a wall that a load case leaves
# nearly unloaded has a few N/m of either (94g.54)
SHEAR_NOISE_SHARE = 0.01
# How far from a membrane's edge a line load along it may be, in metres
EDGE_TOLERANCE = 0.001


def membranes(model: Any) -> List[SurfaceMember]:
    """The surface members that carry force in their plane only."""
    return [m for m in model.members if getattr(m, "membrane", False) is True]


def _normal(member: SurfaceMember) -> np.ndarray:
    """Unit normal of a member's outline."""
    points = np.array(member.geometry, dtype=float)
    points = points - points[0]
    total = sum(cross3(a, b) for a, b in zip(points, np.roll(points, -1, axis=0)))
    return total / np.linalg.norm(total)


def _on_an_edge(member: SurfaceMember, load: LineLoad) -> bool:
    """Whether a line load runs along one side of a member's outline."""
    points = np.array(member.geometry, dtype=float)
    ends = np.array([load.start_position, load.end_position], dtype=float)
    for a, b in zip(points, np.roll(points, -1, axis=0)):
        span = np.linalg.norm(b - a)
        if span <= EDGE_TOLERANCE:
            continue
        along = (b - a) / span
        distances = (ends - a) @ along
        off = np.linalg.norm(ends - a - distances[:, None] * along, axis=1)
        if (
            off.max() <= EDGE_TOLERANCE
            and distances.min() >= -EDGE_TOLERANCE
            and distances.max() <= span + EDGE_TOLERANCE
        ):
            return True
    return False


def _acts_across(load: Any, member: SurfaceMember, normal, model: Any) -> bool:
    """Whether a load on a membrane has a part across its plane."""
    if isinstance(load, AreaLoad) and load.surface_reference == member.id:
        samples = load.bilinear or load.point_forces
    elif (
        isinstance(load, LineLoad)
        and load.along_surface
        and getattr(load, "member_reference", None) == member.id
        and not _on_an_edge(member, load)
    ):
        samples = load.samples
    else:
        return False
    vectors = [v for _, v in samples] if samples else [load.get_force_vector()]
    turned = [_to_global_axes(load, v, model) for v in vectors]
    forces = np.array([v for v in turned if v is not None], dtype=float)
    if not len(forces):
        return False  # E-LOD-004 as the loads are written
    across = np.abs(forces @ normal).max()
    return bool(across > ACROSS_SHARE * np.linalg.norm(forces, axis=1).max())


def loads_across_membranes(
    model: Any, gravity: bool = False
) -> List[ModelExtractionError]:
    """An error (``E-LOD-019``) for each membrane loaded across its plane.

    By an area load, a line load inside its outline, its own weight in a load
    case that includes it, or a temperature difference across its thickness.
    A line load along an edge is not one: what the edge is joined to bears it,
    or ``check_membranes()`` finds that nothing does.

    Args:
        model: The domain model.
        gravity: Whether self-weight was asked for (``--gravity``).
    """
    errors = []
    cases = [g for g in model.load_groups if g.is_load_case]
    for member in membranes(model):
        normal = _normal(member)
        leans = abs(normal[2]) > ACROSS_SHARE
        found, guids = [], []
        for case in cases:
            loads = [
                load for load in case.loads if _acts_across(load, member, normal, model)
            ]
            heats = [
                t
                for t in case.temperature_loads
                if t.member_id == member.id and t.delta_t_z
            ]
            ids = sorted({a.action_id or a.id for a in [*loads, *heats]})
            if ids:
                found.append(f"{len(ids)} action(s) of load case {case.name}")
                guids.extend(ids)
            pull = _self_weight_acceleration(case)
            if abs(pull @ normal) > ACROSS_SHARE * np.linalg.norm(pull):
                found.append(f"its own weight in load case {case.name}")
        if gravity and leans:
            found.append("its own weight (--gravity)")
        if found:
            guid = member.ifc_guid or member.id
            errors.append(
                ModelExtractionError(
                    f"Member {guid} cannot be analysed. Its PredefinedType is "
                    "MEMBRANE_ELEMENT, which carries force in its plane only, "
                    f"and it is loaded across its plane by {', '.join(found)}.",
                    code="E-LOD-019",
                    ifc_guids=[guid, *guids],
                )
            )
    return errors


def refuse_nonlinear_membranes(
    model: Any, analysis_type: str, second_order: bool
) -> None:
    """Stop an analysis the thin shell of a membrane would make wrong.

    Its bending stiffness is not the member's, and a membrane has none: its
    own modes of vibration and buckling would be found among the structure's.

    Raises:
        ModelExtractionError: ``E-IFC-007``.
    """
    found = membranes(model)
    if not found or (analysis_type == "linear_static" and not second_order):
        return
    kind = "a second-order" if second_order else f"a {analysis_type}"
    guids = [m.ifc_guid or m.id for m in found]
    raise ModelExtractionError(
        f"{len(found)} member(s) are of PredefinedType MEMBRANE_ELEMENT, which "
        f"{kind} analysis cannot represent, only a linear static one: "
        f"{', '.join(guids[:3])}{' ...' if len(guids) > 3 else ''}.",
        code="E-IFC-007",
        ifc_guids=guids,
    )


def check_membranes(results: Dict[str, Any], model: Any) -> List[Dict[str, Any]]:
    """``W-RES-009`` when membranes carry force across their plane.

    A beam that pushes at a wall, or an edge that nothing holds, loads the
    bending stiffness left in it. The shear force across the member says so.

    Args:
        results: What ``ResultsExporter.build()`` gives.
        model: The domain model.
    """
    entries = {entry["id"]: entry for entry in results["members"]}
    worst: Optional[tuple] = None
    guids = []
    for member in membranes(model):
        of_member = None
        by_case = {
            case: [
                max(float(np.abs(fields[f"{k}_N_per_m"]).max()) for k in keys)
                for keys in (("vx", "vy"), ("nx", "ny", "nxy"))
            ]
            for case, fields in entries[member.id].get("surface_fields", {}).items()
            if "vx_N_per_m" in fields
        }
        largest = max((within for _, within in by_case.values()), default=0.0)
        for case, (across, within) in by_case.items():
            if across > max(SHEAR_SHARE * within, SHEAR_NOISE_SHARE * largest, 1.0):
                if of_member is None or across > of_member[0]:
                    of_member = (across, within, case)
        if of_member is not None:
            guid = member.ifc_guid or member.id
            guids.append(guid)
            if worst is None or of_member[0] > worst[0]:
                worst = (*of_member, guid)
    if worst is None:
        return []
    across, within, case, guid = worst
    return [
        warning(
            "W-RES-009",
            f"{len(guids)} MEMBRANE_ELEMENT member(s) carry force across their "
            f"plane, which a membrane cannot: up to {across / 1000.0:.3g} kN/m "
            f"in {guid}, load case '{case}', for {within / 1000.0:.3g} kN/m in "
            "its plane.",
            ifc_guids=guids,
        )
    ]
