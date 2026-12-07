"""Lateral-torsional buckling of I members by formula (``1b2``).

CalculiX analyses an I, T, L or channel beam as a rectangle tens of times too
stiff in torsion and without warping (``docs/design/sections.md``), so the
buckling factors of modes in which such members twist are too high
(``W-SEC-006``), and its U1 elements, which have the real torsion constant,
cannot be buckled at all (``E-SEC-009``). In a static analysis each doubly
symmetric I member is instead given the elastic critical moment of the
textbook formula, from its real section and the moments the analysis found::

    Mcr = C1 pi^2 E Iz / L^2 sqrt(Iw / Iz + L^2 G It / (pi^2 E Iz))

taken as it is in EN 1993-1-1 and the ECCS publications, with:

- ``L`` the member's length, both ends held against moving sideways and
  twisting and free to turn in plan and to warp ("fork" supports). Lateral
  restraint between its ends is not in the file and is not counted, which is
  on the safe side; a member with an end that nothing holds is a cantilever,
  for which the formula is unsafe, and is not given one.
- ``C1`` the AISC 360 ``Cb`` of its moment diagram, from the largest moment
  and those at the quarter points: 1.0 under a uniform moment, 1.14 under a
  uniform load (EN's C1 1.13), 2.27 under end moments of opposite sign (C1
  about 2.7, so this is on the safe side). It is held to 2.3
  (``MAX_MOMENT_FACTOR``, the limit of the 1989 AISC specification): where
  a diagram changes sign between its quarter points the formula can give
  more than the true C1 (balrobs' portal had a column at 2.77).
- The load at the shear centre. A load on the top flange lowers ``Mcr``, by
  tens of percent for slender members, so this is on the unsafe side, and
  ``W-SEC-007`` says so.
- ``It`` of the plates without the fillets (an IPE 300's 15.6 cm4 against the
  tables' 20.1, on the safe side) unless the file gives the constant, and
  ``Iw = tf b^3 (h - tf)^2 / 24``.

Axial force is not part of it: a column under compression and bending
buckles at a lower moment. The member's ``factor`` is ``Mcr`` over its
largest strong-axis moment, ``Mf1``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

import numpy as np

from ..domain.structural_member import CurveMember, SurfaceMember

#: Section types with an open, thin-walled section
OPEN_SECTIONS = ("i", "t", "l", "c")

#: The largest C1 given (see the module's docstring)
MAX_MOMENT_FACTOR = 2.3

#: How near a joint, support or other member a member's end must be to be
#: held by it, in metres (the writer's tolerance for connection nodes)
END_TOLERANCE = 0.01


@dataclass
class LateralTorsionalMember:
    """What the formula needs of one member."""

    elastic_modulus: float
    shear_modulus: float
    inertia_z: float
    torsional_constant: float
    warping_constant: float
    length: float


@dataclass
class LateralTorsionalScope:
    """The open-section members of a model, checked and not."""

    checked: Dict[str, LateralTorsionalMember]
    #: Members of another open section than a doubly symmetric I
    other_sections: List[str]
    #: I members with an end that nothing holds
    free_ends: List[str]


def critical_moment(member: LateralTorsionalMember, c1: float) -> float:
    """The elastic critical moment of a fork-supported I member, in N m."""
    e, g = member.elastic_modulus, member.shear_modulus
    iz, length = member.inertia_z, member.length
    euler = math.pi**2 * e * iz / length**2
    return (
        c1
        * euler
        * math.sqrt(
            member.warping_constant / iz
            + length**2 * g * member.torsional_constant / (math.pi**2 * e * iz)
        )
    )


def moment_factor(
    distances: Sequence[float], moments: Sequence[float]
) -> Optional[float]:
    """``Cb`` of AISC 360 (F1-1) of a moment diagram along a member.

    ``12.5 Mmax / (2.5 Mmax + 3 MA + 4 MB + 3 MC)`` with the absolute
    values of the largest moment and of those at the quarter, middle and three
    quarter points, at most ``MAX_MOMENT_FACTOR``. None when the member has no
    length or no moment.
    """
    x = np.asarray(distances, dtype=float)
    m = np.asarray(moments, dtype=float)
    if len(x) < 2:
        return None
    start, length = float(x[0]), float(x[-1] - x[0])
    largest = float(np.max(np.abs(m)))
    if length <= 0 or largest == 0:
        return None
    a, b, c = (
        abs(float(np.interp(start + f * length, x, m))) for f in (0.25, 0.5, 0.75)
    )
    return min(
        MAX_MOMENT_FACTOR, 12.5 * largest / (2.5 * largest + 3 * a + 4 * b + 3 * c)
    )


def lateral_torsional_scope(model) -> LateralTorsionalScope:
    """Which curve members of open section are checked, and why others are not.

    Members of no open section, and pin-jointed members, which carry no
    moment, are in neither list.
    """
    checked: Dict[str, LateralTorsionalMember] = {}
    other_sections: List[str] = []
    free_ends: List[str] = []
    for member in model.members:
        if not isinstance(member, CurveMember) or member.pin_jointed:
            continue
        section = member.section
        section_type = (getattr(section, "section_type", None) or "").lower()
        if section_type not in OPEN_SECTIONS:
            continue
        properties = _properties(member)
        if (
            section_type != "i"
            or not getattr(section, "doubly_symmetric", False)
            or properties is None
        ):
            other_sections.append(member.id)
            continue
        points = _points(member.geometry)
        if not all(_is_held(model, member, end) for end in (points[0], points[-1])):
            free_ends.append(member.id)
            continue
        checked[member.id] = properties
    return LateralTorsionalScope(checked, other_sections, free_ends)


def _properties(member) -> Optional[LateralTorsionalMember]:
    section, material = member.section, member.material
    values = (
        getattr(material, "elastic_modulus", None),
        getattr(section, "moment_of_inertia_z", None),
        getattr(section, "torsional_constant", None),
        getattr(section, "warping_constant", None),
    )
    if any(value is None or value <= 0 for value in values):
        return None
    points = _points(member.geometry)
    if points is None:
        return None
    length = float(sum(np.linalg.norm(b - a) for a, b in zip(points, points[1:])))
    if length <= 0:
        return None
    e, iz, it, iw = (float(value) for value in values)
    return LateralTorsionalMember(e, material.get_shear_modulus(), iz, it, iw, length)


def _points(geometry) -> Optional[List[np.ndarray]]:
    try:
        points = [np.array([float(v) for v in point]) for point in geometry]
    except (TypeError, ValueError):
        return None
    if len(points) < 2 or any(point.shape != (3,) for point in points):
        return None
    return points


def _is_held(model, member, point: np.ndarray) -> bool:
    """Whether a joint, a support or another member is at a member's end.

    A connection that holds nothing and joins the member alone does not
    hold it: ``cantilever_01`` has one at its free tip since analysis-models
    3bc8656 (``wfk``), and ``building_02`` has 287.
    """
    for connection in model.connections:
        joined = getattr(connection, "connected_members", None) or []
        if not connection.has_stiffness_properties() and all(
            other == member.id for other in joined
        ):
            continue
        position = getattr(connection, "position", None)
        if position is not None and (
            np.linalg.norm(np.asarray(position, dtype=float) - point) <= END_TOLERANCE
        ):
            return True
        edge = _points(getattr(connection, "edge", None) or ())
        if edge is not None and _distance_to_polyline(point, edge) <= END_TOLERANCE:
            return True
        face = _points(getattr(connection, "face", None) or ())
        if face is not None and _on_polygon(point, face):
            return True
    for other in model.members:
        if other is member:
            continue
        outline = _points(other.geometry)
        if outline is None:
            continue
        if isinstance(other, SurfaceMember):
            if _on_polygon(point, outline):
                return True
        elif _distance_to_polyline(point, outline) <= END_TOLERANCE:
            return True
    return False


def _distance_to_polyline(point: np.ndarray, points: List[np.ndarray]) -> float:
    best = math.inf
    for start, end in zip(points, points[1:]):
        along = end - start
        span = float(along @ along)
        t = (
            0.0
            if span == 0
            else min(1.0, max(0.0, float((point - start) @ along) / span))
        )
        best = min(best, float(np.linalg.norm(point - (start + t * along))))
    return best


def _on_polygon(point: np.ndarray, corners: List[np.ndarray]) -> bool:
    """Whether a point lies on a plane polygon or within the tolerance of it."""
    if len(corners) < 3:
        return False
    if _distance_to_polyline(point, corners + [corners[0]]) <= END_TOLERANCE:
        return True
    origin = corners[0]
    normal = np.zeros(3)
    for a, b in zip(corners, corners[1:] + [corners[0]]):
        normal += np.cross(a - origin, b - origin)
    size = float(np.linalg.norm(normal))
    if size == 0:
        return False
    normal /= size
    if abs(float((point - origin) @ normal)) > END_TOLERANCE:
        return False
    u = corners[1] - origin
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    flat = [(float((c - origin) @ u), float((c - origin) @ v)) for c in corners]
    x, y = float((point - origin) @ u), float((point - origin) @ v)
    inside = False
    for (x0, y0), (x1, y1) in zip(flat, flat[1:] + flat[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside
