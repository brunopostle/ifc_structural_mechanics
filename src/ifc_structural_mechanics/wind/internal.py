"""Internal pressure load cases on the envelope of a closed building.

The CFD has the air outside a closed building only (its openings are closed,
``docs/design/wind.md``), so the codes' internal pressure is added as load
cases of its own: one for each coefficient, a positive one pushing the
envelope out and a negative one pulling it in (EN 1991-1-4 7.2.9, cpi; ASCE
7-22 26.13 and 27.3-1, GCpi). The coefficients are
``BBIM_Wind.InternalPressureCoefficients``, else the code's for an enclosed
building with no dominant opening (``W-WND-009``). The pressure is the
coefficient times the code's velocity pressure at the top of the building,
qp(h) (zi = h, EN 7.2.9 (8)) or qh times Kd (ASCE 7-22), the largest of the
directions run, times the run's factor.

The envelope is the members the CFD loaded from one side only: a member with
air on both sides (a canopy, a parapet, a free-standing wall) has the same
internal pressure on both or none, and gets no load. A member whose faces are
on one side for all but ``ONE_SIDED`` of their area (an eave's overhang) is
taken as envelope, the whole of it. Each envelope member gets one constant
``IfcStructuralLoadPlanarForce`` in GLOBAL_COORDS along its outward normal,
which any tool that reads uniform area loads reads the same way. The pressure
acts on the whole face, openings included: the openings are closed in the CFD
and their wind goes to the member round them, so the inside of a window pushes
on its frame as well. A planar force acts on the face less its openings, so a
member with openings has the pressure times its whole face over its net face
(``EnvelopeMember.scale``), its force exact and moved to its net centroid. Without a
design code (``BBIM_Wind.Code``) there is no velocity pressure to start from,
so there are no internal load cases (``W-WND-010``).
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from ..utils.messages import warning
from .mapping import (
    _anticlockwise,
    _signed_area_centroid,
    planar_force_scale,
    remove_actions,
    turned_back,
    wind_load_case,
    wind_load_cases_of,
)

# A member is envelope when the CFD faces on its other side are at most this
# fraction of the area of its faces
ONE_SIDED = 0.1
# The BBIM_Wind.Source of the internal pressure load cases
SOURCE = "Internal"


@dataclass
class EnvelopeMember:
    """A member of the envelope, in the model's axes.

    Attributes:
        ifc_guid: Its GlobalId.
        outward: The unit normal of its face towards the outside air.
        area: Its whole face, openings included, square metres: what the
            internal pressure acts on.
        net_area: Its face less its openings, what a planar force on it acts
            on.
        centroid: The centroid of the net face, metres.
    """

    ifc_guid: str
    outward: np.ndarray
    area: float
    net_area: float
    centroid: np.ndarray

    @property
    def scale(self) -> float:
        """The planar force over the pressure: whole face over net face."""
        return self.area / self.net_area if self.net_area > 0 else 1.0


@dataclass
class InternalCase:
    """One internal pressure load case.

    Attributes:
        coefficient: cpi or GCpi.
        pressure: The pressure on the inside of the envelope, Pa, positive
            outwards.
        load_case: Its Name.
        force: The force of its loads, newtons, model axes.
        moment: Their moment about the model's origin, newton metres.
        guid: The load case's GlobalId, once written.
        ifc_force: Its force as the written file states it.
        ifc_moment: Its moment as the written file states it.
    """

    coefficient: float
    pressure: float
    load_case: str
    force: List[float]
    moment: List[float]
    guid: Optional[str] = None
    ifc_force: Optional[List[float]] = None
    ifc_moment: Optional[List[float]] = None


@dataclass
class InternalPressure:
    """The internal pressure of a run.

    Attributes:
        symbol: cpi or GCpi.
        basis: Where the coefficients come from, in words.
        velocity_pressure: qp(h) or qh, Pa, the largest of the directions.
        bearing: The direction that gave it.
        pressure_factor: The code's factor on it besides the coefficient
            (ASCE 7-22 Kd, else 1).
        factor: The run's factor.
        members: The envelope.
        open_members: GlobalIds of the members with air on both sides.
        cases: A load case per coefficient.
        warnings: Coded warnings.
    """

    symbol: str
    basis: str
    velocity_pressure: float
    bearing: float
    pressure_factor: float
    factor: float
    members: List[EnvelopeMember] = field(default_factory=list)
    open_members: List[str] = field(default_factory=list)
    cases: List[InternalCase] = field(default_factory=list)
    warnings: List[Dict[str, Any]] = field(default_factory=list)


def whole_area(member: Mapping[str, Any]) -> float:
    """A member's face with its openings, square metres."""
    return float(
        _signed_area_centroid(
            _anticlockwise(np.asarray(member["outline"], dtype=float))
        )[0]
    )


def net_area(member: Mapping[str, Any]) -> Tuple[float, np.ndarray]:
    """A member's face less its openings, and its centroid in local x, y."""
    area, centroid = _signed_area_centroid(
        _anticlockwise(np.asarray(member["outline"], dtype=float))
    )
    moment = area * centroid
    for hole in member["holes"]:
        a, c = _signed_area_centroid(_anticlockwise(np.asarray(hole, dtype=float)))
        area -= a
        moment = moment - a * c
    return area, (moment / area if area > 0 else centroid)


def envelope(
    members: Mapping[str, Mapping[str, Any]],
    sides: Mapping[str, Tuple[float, float]],
    direction: float,
) -> Tuple[List[EnvelopeMember], List[str]]:
    """The members the CFD loaded from one side, and those with air on both.

    Args:
        members: ``members.json`` of a case, by name.
        sides: By GlobalId, the area of the faces with the air on the
            member's local +z and -z sides (``WindLoads.sides``, summed over
            the directions).
        direction: The case's model direction, to turn its axes back.
    """
    inside, both = [], []
    for m in members.values():
        plus, minus = sides.get(m["ifc_guid"], (0.0, 0.0))
        if plus + minus <= 0:
            continue
        if min(plus, minus) > ONE_SIDED * (plus + minus):
            both.append(m["ifc_guid"])
            continue
        area, local = net_area(m)
        z = np.asarray(m["z"], dtype=float)
        centroid = (
            np.asarray(m["origin"], dtype=float)
            + local[0] * np.asarray(m["x"], dtype=float)
            + local[1] * np.asarray(m["y"], dtype=float)
        )
        inside.append(
            EnvelopeMember(
                ifc_guid=m["ifc_guid"],
                outward=turned_back(z if plus > minus else -z, direction),
                area=whole_area(m),
                net_area=float(area),
                centroid=turned_back(centroid, direction),
            )
        )
    return inside, both


def case_name(coefficient: float) -> str:
    """``Wind internal +0.2``."""
    return f"Wind internal {coefficient:+g}"


def internal_pressure(
    annex: Any,
    site: Any,
    peaks: Sequence[Tuple[float, float]],
    members: Mapping[str, Mapping[str, Any]],
    direction: float,
    sides: Mapping[str, Tuple[float, float]],
    factor: float,
    analysis_model: str,
) -> InternalPressure:
    """The internal pressure load cases of a run, not yet written.

    Args:
        annex: The design code.
        site: Its site data.
        peaks: Each direction's bearing and qp(h) (ASCE 7-22: qh), Pa.
        members: ``members.json`` of one direction's case.
        direction: That case's model direction.
        sides: By GlobalId, the face areas on each side, over the directions.
        factor: The run's factor.
        analysis_model: The analysis model's GlobalId, for the warnings.
    """
    bearing, q = max(peaks, key=lambda p: p[1])
    given = site.internal
    if given is None:
        coefficients = tuple(annex.internal_coefficients)
        basis = annex.internal_basis
    else:
        coefficients = given
        basis = (
            "BBIM_Wind.InternalPressureCoefficients of "
            f"{site.sources['InternalPressureCoefficients']}"
        )
    run = InternalPressure(
        symbol=annex.internal_symbol,
        basis=basis,
        velocity_pressure=float(q),
        bearing=float(bearing),
        pressure_factor=float(annex.internal_pressure_factor(site)),
        factor=float(factor),
    )
    if given is None:
        run.warnings.append(
            warning(
                "W-WND-009",
                f"The file gives no BBIM_Wind.InternalPressureCoefficients: the "
                f"internal pressure load cases take {annex.internal_symbol} "
                f"{', '.join(f'{c:+g}' for c in coefficients)}, by "
                f"{annex.internal_basis}.",
                ifc_guids=[analysis_model],
            )
        )
    run.members, run.open_members = envelope(members, sides, direction)
    if not coefficients:
        return run
    if not run.members:
        run.warnings.append(
            warning(
                "W-WND-010",
                "No internal pressure load cases: every member the wind loads "
                "has air on both sides, so none is part of a closed envelope.",
                ifc_guids=[analysis_model],
            )
        )
        return run
    for coefficient in coefficients:
        pressure = coefficient * q * run.pressure_factor * factor
        # Each member's force is its whole face's, at its net centroid, where
        # the planar force written over its net face puts it
        forces = [pressure * m.area * m.outward for m in run.members]
        run.cases.append(
            InternalCase(
                coefficient=float(coefficient),
                pressure=float(pressure),
                load_case=case_name(coefficient),
                force=[float(v) for v in np.sum(forces, axis=0)],
                moment=[
                    float(v)
                    for v in np.sum(
                        [np.cross(m.centroid, f) for m, f in zip(run.members, forces)],
                        axis=0,
                    )
                ],
            )
        )
    return run


def no_code(analysis_model: str) -> Dict[str, Any]:
    """``W-WND-010`` for a run with no design code."""
    return warning(
        "W-WND-010",
        "No internal pressure load cases: the file names no design code "
        "(BBIM_Wind.Code), so there is no velocity pressure for the internal "
        "pressure coefficients to multiply.",
        ifc_guids=[analysis_model],
    )


def write_internal_cases(
    ifc: Any,
    analysis_model: Any,
    run: Optional[InternalPressure],
    code: Optional[str],
) -> None:
    """Write the internal pressure load cases into the file.

    A load case this tool wrote before for a coefficient of the same sign
    keeps its place in combinations and has its actions replaced; one of a
    sign no longer given (or every one, with ``run`` None or without cases)
    is taken away with its actions.
    """
    import ifcopenshell.api.group
    import ifcopenshell.api.pset
    import ifcopenshell.api.structural

    from .. import __version__

    before = {
        pset.get("Coefficient", 0) > 0: case
        for case, pset in wind_load_cases_of(analysis_model)
        if pset.get("Source") == SOURCE
    }
    cases = [] if run is None else run.cases
    scale = planar_force_scale(ifc)
    for item in cases:
        case, pset = wind_load_case(
            ifc, analysis_model, before.pop(item.coefficient > 0, None), item.load_case
        )
        case.Description = (
            f"Internal pressure: {run.symbol} {item.coefficient:+g} x "
            f"{run.velocity_pressure:.4g} Pa (the largest velocity pressure at h, "
            f"wind from {run.bearing:g} degrees)"
            + ("" if run.pressure_factor == 1 else f" x {run.pressure_factor:g}")
            + ("" if run.factor == 1 else f" x {run.factor:g}")
            + f" = {item.pressure:.4g} Pa outwards on the envelope, openings "
            "included (on a member with openings, over the rest of its face)"
        )
        ifcopenshell.api.pset.edit_pset(
            ifc,
            pset=pset,
            properties={
                "Source": SOURCE,
                "Coefficient": float(item.coefficient),
                "Pressure": float(item.pressure),
                "Factor": float(run.factor),
                "Code": code,
                "Tool": f"ifc_structural_mechanics {__version__}",
            },
        )
        for member in run.members:
            value = item.pressure * member.scale * member.outward / scale
            load = ifc.createIfcStructuralLoadPlanarForce(
                f"{item.load_case}", *(float(v) for v in value)
            )
            activity = ifcopenshell.api.structural.add_structural_activity(
                ifc,
                applied_load=load,
                structural_member=ifc.by_guid(member.ifc_guid),
                ifc_class="IfcStructuralSurfaceAction",
                predefined_type="CONST",
                global_or_local="GLOBAL_COORDS",
            )
            activity.Name = item.load_case
            activity.ProjectedOrTrue = "TRUE_LENGTH"
            ifcopenshell.api.group.assign_group(ifc, products=[activity], group=case)
        item.guid = case.GlobalId
    for case in before.values():
        remove_actions(ifc, case)
        analysis_model.LoadedBy = [
            c for c in analysis_model.LoadedBy if c != case
        ] or None
        ifcopenshell.api.group.remove_group(ifc, group=case)
