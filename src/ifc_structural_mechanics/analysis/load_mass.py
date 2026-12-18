"""Load cases as mass in a modal analysis (``d4f``, ``--mass-from``).

The mass of a modal analysis is that of the members' materials. A load may
stand for mass as well (finishes, partitions, cladding, a share of the imposed
load), but nothing in IFC says which, so a load case is mass only when the user
names it, with a factor. Its loads are put on the nodes as a static step of the
case would put them (``_write_validated_loads_within_step``, times the case's
Coefficient), and each node's force along gravity, divided by g and times the
factor, becomes a point mass there (a CalculiX ``MASS`` element, which the
writer adds). A point mass has the same inertia in every direction, as the
mass of a floor finish has.

What of a case is not weight is left out and said so (``W-LOD-018``): forces
across gravity or against it, and moments at nodes. A case's self-weight
(``SelfWeightCoefficients``) is the members' mass already and is not counted
twice.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from ..domain.structural_model import StructuralModel
from ..utils.error_handling import AnalysisError

#: What CalculiX says of every ``*MASS`` card, whatever else the file has: it
#: makes a material ``MASS`` of its own for the point masses, with no elastic
#: constants, and naming a material so with some does not stop it (measured on
#: 2.23). The writer's materials have other names, so it is never one of them.
MASS_MATERIAL_WARNING = (
    "in calinput: no elastic constants were assigned to material MASS in a "
    "(thermo)mechanical calculation"
)

#: A force smaller than this, as a share of the largest, is rounding
_NEGLIGIBLE = 1e-9


@dataclass
class LoadMass:
    """What a load case named as mass gave.

    Attributes:
        load_case: The load case's name.
        factor: The share of its loads that is mass, as asked for.
        mass_kg: The mass put on the nodes.
        nodes: How many nodes have some of it.
        left_out: What of the case is not weight, ``{"upward_N",
            "sideways_N", "moment_Nm", "self_weight"}``, the forces as the
            sizes of those at each node added up, times the factor.
    """

    load_case: str
    factor: float
    mass_kg: float = 0.0
    nodes: int = 0
    left_out: Dict[str, Any] = field(default_factory=dict)


def load_mass_cases(
    model: StructuralModel, mass_from: Optional[Dict[str, float]]
) -> List[Tuple[Any, float]]:
    """The load cases named as mass, each with its factor.

    Args:
        model: The structural model.
        mass_from: ``{load case name: factor}``.

    Raises:
        AnalysisError: ``E-LOD-012`` for a name the model has no load case
            with loads by, or more than one, or a factor that is not
            positive.
    """
    if not mass_from:
        return []
    cases = [g for g in model.load_groups if g.is_load_case and g.has_actions]
    found: List[Tuple[Any, float]] = []
    wrong: List[str] = []
    for name, factor in mass_from.items():
        matches = [case for case in cases if case.name == name]
        if len(matches) != 1:
            wrong.append(f"{name!r}" + (" (more than one)" if matches else ""))
        elif not factor > 0:
            wrong.append(f"{name!r} with the factor {factor:g}")
        else:
            found.append((matches[0], float(factor)))
    if wrong:
        raise AnalysisError(
            "The modal analysis was asked to take as mass load cases the model "
            "does not have as one load case with loads, or with a factor that "
            "is not positive: "
            + ", ".join(wrong)
            + ". Load cases: "
            + (", ".join(case.name for case in cases) or "none")
            + ".",
            code="E-LOD-012",
        )
    return found


class _CollectedLoads:
    """Takes what a step of a load case would write and keeps the ``*CLOAD``
    values, ``{node: [fx, fy, fz, mx, my, mz]}``."""

    def __init__(self) -> None:
        self.forces: Dict[int, np.ndarray] = {}
        self._pending = ""
        self._cload = False

    def write(self, text: str) -> int:
        self._pending += text
        *lines, self._pending = self._pending.split("\n")
        for line in lines:
            self._take(line)
        return len(text)

    def finish(self) -> None:
        if self._pending:
            self._take(self._pending)
            self._pending = ""

    def _take(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith("**") or not stripped:
            return
        if stripped.startswith("*"):
            self._cload = stripped.split(",")[0].strip().upper() == "*CLOAD"
            return
        if not self._cload:
            raise AnalysisError(
                f"A load line cannot be taken as mass: {stripped}",
                code="E-GEN-001",
            )
        node, dof, value = (part.strip() for part in stripped.split(","))
        forces = self.forces.setdefault(int(node), np.zeros(6))
        forces[int(dof) - 1] += float(value)


def node_masses(
    model: StructuralModel,
    cases: List[Tuple[Any, float]],
    gravity_direction: List[float],
    gravity: float,
    short_id_map: Optional[Dict[str, str]] = None,
    element_sets: Optional[Dict[str, List[int]]] = None,
    node_coords: Optional[Dict[int, Tuple[float, float, float]]] = None,
    u1_element_sets: Optional[set] = None,
    elements_data: Optional[Dict[int, Dict]] = None,
) -> Tuple[Dict[int, float], List[LoadMass]]:
    """The point masses of the load cases named as mass.

    Args:
        model: The structural model.
        cases: The load cases and their factors (``load_mass_cases``).
        gravity_direction: Down, as a vector.
        gravity: g, m/s², the weight of a kilogram.
        short_id_map, element_sets, node_coords, u1_element_sets,
            elements_data: As for writing a static step.

    Returns:
        ``({node: mass kg}, [LoadMass per case])``.
    """
    from .boundary_condition_handling import (
        _POINT_LOAD_SNAP,
        _coefficient,
        _warn_model,
        _write_validated_loads_within_step,
        guids_of,
    )

    down = np.asarray(gravity_direction, dtype=float)
    down = down / np.linalg.norm(down)
    masses: Dict[int, float] = {}
    records: List[LoadMass] = []
    # Point loads moved to a node, for W-LOD-007 as in a static step
    model._moved_point_loads = {}
    try:
        for case, factor in cases:
            records.append(
                _case_masses(
                    model,
                    case,
                    factor,
                    down,
                    gravity,
                    masses,
                    lambda target, group_id: _write_validated_loads_within_step(
                        target,
                        model,
                        short_id_map,
                        element_sets,
                        node_coords,
                        target_group_id=group_id,
                        u1_element_sets=u1_element_sets,
                        elements_data=elements_data,
                    ),
                    _coefficient(case),
                )
            )
    finally:
        moved = model._moved_point_loads
        del model._moved_point_loads
    if moved:
        _warn_model(
            model,
            "W-LOD-007",
            f"{len(moved)} point load(s) taken as mass are further than "
            f"{_POINT_LOAD_SNAP} m from any mesh node and are put at the nearest "
            f"one, up to {max(moved.values()):.2f} m from where the file puts "
            f"them. The first are {', '.join(list(moved)[:5])}.",
            ifc_guids=guids_of(model, moved),
        )
    return masses, records


def load_transfer_node_masses(
    model: StructuralModel,
    short_id_map: Optional[Dict[str, str]] = None,
    element_sets: Optional[Dict[str, List[int]]] = None,
    node_coords: Optional[Dict[int, Tuple[float, float, float]]] = None,
    u1_element_sets: Optional[set] = None,
    elements_data: Optional[Dict[int, Dict]] = None,
) -> Dict[int, float]:
    """The mass of the load-transfer surfaces on the nodes of the members
    along their edges, kg (``pro.2``).

    It is put there as their weight is: the line loads of 1 m/s² along z
    (``model.load_transfer_weight``) on the nodes, each node's force along z
    its mass.

    Raises:
        AnalysisError: ``E-GEN-001`` for a node given a mass less than zero.
    """
    from ..domain.load import LoadGroup
    from .boundary_condition_handling import _write_validated_loads_within_step

    weights = (getattr(model, "load_transfer_weight", None) or {}).get(2)
    if not weights:
        return {}
    collected = _CollectedLoads()
    _write_validated_loads_within_step(
        collected,  # type: ignore[arg-type]
        model,
        short_id_map,
        element_sets,
        node_coords,
        u1_element_sets=u1_element_sets,
        elements_data=elements_data,
        load_groups=[LoadGroup(id="load_transfer_mass", loads=weights)],
    )
    collected.finish()
    masses = {
        node: float(forces[2])
        for node, forces in collected.forces.items()
        if abs(float(forces[2])) > 0.0
    }
    largest = max(masses.values(), default=0.0)
    negative = [node for node, mass in masses.items() if mass < 0.0]
    if negative:
        raise AnalysisError(
            "The mass of the load-transfer surfaces would put less than nothing "
            f"on {len(negative)} node(s), the first {negative[0]}, "
            f"{min(masses.values()):.3g} kg of at most {largest:.3g} kg.",
            code="E-GEN-001",
        )
    return masses


def _case_masses(
    model: StructuralModel,
    case: Any,
    factor: float,
    down: np.ndarray,
    gravity: float,
    masses: Dict[int, float],
    write_loads: Any,
    coefficient: float,
) -> LoadMass:
    """Add one load case's point masses to ``masses`` and say what it gave.

    ``write_loads(target, group id)`` writes the case's loads as its static
    step would.
    """
    collected = _CollectedLoads()
    write_loads(collected, case.id)
    collected.finish()
    scale = factor * coefficient
    record = LoadMass(case.name, factor)
    upward = sideways = moment = 0.0
    largest = max(
        (float(np.linalg.norm(f[:3])) for f in collected.forces.values()),
        default=0.0,
    )
    for node, forces in collected.forces.items():
        force = scale * forces[:3]
        along = float(force @ down)
        sideways += float(np.linalg.norm(force - along * down))
        moment += float(np.linalg.norm(scale * forces[3:]))
        if along > _NEGLIGIBLE * largest * abs(scale):
            masses[node] = masses.get(node, 0.0) + along / gravity
            record.mass_kg += along / gravity
            record.nodes += 1
        elif along < 0.0:
            upward -= along
    left_out: Dict[str, Any] = {}
    for name, size in (
        ("upward_N", upward),
        ("sideways_N", sideways),
        ("moment_Nm", moment),
    ):
        if size > 1e-6 * max(record.mass_kg * gravity, 1.0):
            left_out[name] = size
    if getattr(case, "includes_self_weight", False) is True:
        left_out["self_weight"] = True
    record.left_out = left_out
    return record


def mass_groups(masses: Dict[int, float]) -> List[Tuple[float, List[int]]]:
    """The nodes of each point mass as it is written, one ``*MASS`` card a
    value: ``[(mass kg, [nodes])]``, by node."""
    groups: Dict[str, List[int]] = {}
    for node in sorted(masses):
        groups.setdefault(f"{masses[node]:.9e}", []).append(node)
    return [(float(value), nodes) for value, nodes in groups.items()]
