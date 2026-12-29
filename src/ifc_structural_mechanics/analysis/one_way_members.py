"""Members that carry tension only or compression only (``94g.47``).

A TENSION_MEMBER (a strap, a rod) or COMPRESSION_MEMBER (a post that only
bears) is analysed as a pin-ended bar in a linear analysis, which carries both
signs. The results are those of the structure in the file only while its axial
force has the sign it can carry, everywhere along it: with the other sign it
would have gone slack or lifted off, and the forces of every other member would
be different too. A static analysis finds the results with those members slack
(``slack_members.py``, ``94g.52``); where that cannot be done (the structure
does not stand without them, a second-order or buckling analysis) such results
are refused, not given with a warning.

A load case that is wrong only by itself is a warning when the file has
combinations and they are in order: a combination in which no member has the
wrong sign is right as the sum of its cases, whatever each of them has alone.
"""

from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np

from ..utils.error_handling import ResultProcessingError
from ..utils.messages import warning

# What is no axial force of the wrong sign but rounding. The solver writes six
# figures of the stresses the force is integrated from, those of a bar's own
# bending under its weight among them; a bar with no force had 1e-12 of the
# largest force in a truss.
OWN_FORCE_SHARE = 1.0e-3
MODEL_FORCE_SHARE = 1.0e-6
NOISE_N = 1.0e-3

# What may be left of a force a slack member was relieved of: the stresses it
# is integrated from are good to about a thousandth
RELIEVED_SHARE = 2.0e-3

# and the same of the displacements, where the force is from the stretch
DISPLACEMENT_SHARE = 1.0e-5

_WRONG = {
    "tension": ("max_compression_N", "TENSION_MEMBER", "compression"),
    "compression": ("max_tension_N", "COMPRESSION_MEMBER", "tension"),
}
_BLOCKS = (("by_load_case", "load case"), ("by_load_combination", "combination"))


def one_way_members(model: Any) -> List[Any]:
    """The members that carry one sign of axial force only."""
    return [m for m in model.members if getattr(m, "carries", None)]


def _size(forces: Dict[str, float]) -> float:
    """The largest axial or shear force of a member's section forces."""
    return max(
        (
            abs(value)
            for key, value in forces.items()
            if key.endswith("_N") and isinstance(value, (int, float))
        ),
        default=0.0,
    )


def _forces_from_stretch(
    member: Any, shape: Dict[str, List[float]]
) -> Tuple[Dict[str, float], float]:
    """A bar's largest tension and compression from how its axis stretches.

    A buckling step writes the displacements under its loads and no stresses,
    so its results have no section forces. Between two cross-sections the
    force is E A times the stretch over the distance.

    Returns:
        The forces, by the names section forces have, and what of them may be
        rounding of the displacements.
    """
    start, end = (np.array(member.geometry[i], dtype=float) for i in (0, -1))
    along = (end - start) / np.linalg.norm(end - start)
    moved = np.array([shape[key] for key in ("ux_m", "uy_m", "uz_m")]).T
    steps = np.diff(shape["distance_m"])
    stiffness = member.material.elastic_modulus * member.section.area
    axial = stiffness * np.diff(moved @ along) / steps
    rounding = DISPLACEMENT_SHARE * float(np.abs(moved).max())
    return (
        {
            "max_tension_N": max(float(axial.max()), 0.0),
            "max_compression_N": max(float(-axial.min()), 0.0),
        },
        stiffness * rounding / float(steps.min()),
    )


def check_one_way_members(
    results: Dict[str, Any],
    model: Any,
    slack: Optional[Mapping[str, Mapping[str, float]]] = None,
) -> List[Dict[str, Any]]:
    """Refuse results with an axial force a member cannot carry.

    Every load case and every combination is looked at, a combination analysed
    to second order by the results of its own run, and in a buckling analysis
    the forces under each set of loads (from the bars' stretch).

    Args:
        results: What ``ResultsExporter.build()`` gives.
        model: The domain model.
        slack: ``{combination or load case: {member id: force in N}}``, the
            force of the wrong sign each slack member was relieved of there:
            what is left of it is the difference of two numbers of that size.

    Returns:
        The warning ``W-RES-008`` when load cases are wrong only by themselves
        and there are combinations, which are all in order; else nothing.

    Raises:
        ResultProcessingError: ``E-RES-009``, naming each such member with
            its largest force of the wrong sign and where it has it.
    """
    members = one_way_members(model)
    if not members:
        return []
    slack = slack or {}
    entries = {entry["id"]: entry for entry in results["members"]}
    largest: Dict[Tuple[str, str], float] = {}
    for entry in entries.values():
        for block, _ in _BLOCKS:
            for name, values in entry.get(block, {}).items():
                size = _size(values.get("section_forces", {}))
                largest[block, name] = max(largest.get((block, name), 0.0), size)

    combined = any(block == "by_load_combination" for block, _ in largest)
    # (line, GlobalId) of each member wrong in what counts, and in a case alone
    refused, alone = [], []
    for member in members:
        key, kind, sign = _WRONG[member.carries]
        found: Dict[str, List[Tuple[float, str]]] = {b: [] for b, _ in _BLOCKS}
        for block, what in _BLOCKS:
            for name, values in entries[member.id].get(block, {}).items():
                forces, rounding = values.get("section_forces", {}), 0.0
                shape = entries[member.id].get("deflected_shapes", {}).get(name)
                if not forces and shape and block == "by_load_case":
                    forces, rounding = _forces_from_stretch(member, shape)
                if key not in forces:
                    raise ResultProcessingError(
                        f"The axial force of {kind} {member.ifc_guid or member.id} "
                        f"in {what} '{name}' is not in the results, so whether it "
                        f"is in {sign} is not known.",
                        code="E-RES-009",
                        ifc_guids=[member.ifc_guid or member.id],
                    )
                noise = max(
                    OWN_FORCE_SHARE * _size(forces),
                    MODEL_FORCE_SHARE * largest[block, name],
                    NOISE_N,
                    rounding,
                    RELIEVED_SHARE * slack.get(name, {}).get(member.id, 0.0),
                )
                if forces[key] > noise:
                    found[block].append((forces[key], f"{what} '{name}'"))
        guid = member.ifc_guid or member.id
        for block, listed in (
            ("by_load_combination", refused),
            ("by_load_case", alone if combined else refused),
        ):
            if found[block]:
                force, _ = max(found[block])
                line = (
                    f"{kind} {guid}: {sign} up to {force / 1000.0:.3g} kN, in "
                    + ", ".join(where for _, where in found[block])
                )
                listed.append((line, guid))
    if refused:
        raise ResultProcessingError(
            f"{len(refused)} member(s) have an axial force they cannot carry, so "
            "these are not the results of the structure in the file. "
            + "; ".join(line for line, _ in refused)
            + ".",
            code="E-RES-009",
            ifc_guids=[guid for _, guid in refused],
        )
    if not alone:
        return []
    return [
        warning(
            "W-RES-008",
            f"{len(alone)} member(s) have an axial force they cannot carry in a "
            "load case by itself, though in no combination: "
            + "; ".join(line for line, _ in alone[:3])
            + (" ..." if len(alone) > 3 else "")
            + ". Do not use the results of those load cases by themselves.",
            ifc_guids=[guid for _, guid in alone],
        )
    ]


def modal_warnings(model: Any) -> List[Dict[str, Any]]:
    """The warning that a modal analysis has one-way members stiff both ways."""
    members = one_way_members(model)
    if not members:
        return []
    guids = [m.ifc_guid or m.id for m in members]
    return [
        warning(
            "W-RES-007",
            f"{len(members)} member(s) that carry tension only or compression "
            "only have their stiffness both ways in the modal analysis: "
            + ", ".join(guids[:3])
            + (" ..." if len(guids) > 3 else "")
            + ".",
            ifc_guids=guids,
        )
    ]
