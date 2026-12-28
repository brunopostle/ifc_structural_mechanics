"""Connections that do not lie on the members they join (94g.46).

A connection joins members where it lies: a point connection at its vertex, a
curve connection along its edge, a surface connection over its face. A file
whose members are drawn at the levels of different faces of the building (a
floor 171 mm above the wall it bears on) relates connections to members they
are nowhere near. Gmsh finds this only after meshing, and for curve members
only (``E-JNT-001``, ``E-JNT-010``), one at a time; here every pair is
measured as the file is read, and all of them are reported at once
(``E-JNT-011``).

A gap stated with an ``IfcRelConnectsWithEccentricity`` is meant, and is not
measured: the writer bridges it with a rigid link (``eccentricity.py``). So is
a curve member running along a curve connection within ``MAX_LINE_OFFSET``,
with or without one: a downstand beam under the slab edge it is joined to,
whose offset the line joint takes from the geometry (``_line_joints()`` in the
writer, ``docs/design/connections.md``).
"""

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..domain.structural_member import CurveMember, SurfaceMember
from ..utils.error_handling import ModelExtractionError

# How far a connection may lie from a member it joins, in metres: well above
# the rounding of coordinates, well below any gap drawn on purpose.
TOLERANCE = 0.02

# How far a curve member running along a curve connection may lie from it:
# the writer's longest rigid link (UnifiedCalculixWriter._MAX_RIGID_LINK)
MAX_LINE_OFFSET = 2.0

# Sine of the largest angle between a curve member and a curve connection
# taken as running along it
_PARALLEL = 1e-3

# Points taken along a curve connection's edge
_EDGE_SAMPLES = 11


def eccentric_pairs(ifc_file) -> set:
    """The (member GlobalId, connection GlobalId) of each stated eccentricity."""
    pairs = set()
    for relation in ifc_file.by_type("IfcRelConnectsWithEccentricity"):
        member = relation.RelatingStructuralMember
        connection = relation.RelatedStructuralConnection
        if member is not None and connection is not None:
            pairs.add((member.GlobalId, connection.GlobalId))
    return pairs


def connections_off_members(model, ifc_file) -> Optional[ModelExtractionError]:
    """The error naming every connection further than ``TOLERANCE`` from a
    member it joins, or None when each lies on its members.

    Args:
        model: The structural model with the members and connections read.
        ifc_file: The IFC file, for the eccentricities it states.

    Returns:
        ``E-JNT-011`` listing each pair with its distance, else None.
    """
    stated = eccentric_pairs(ifc_file)
    off: List[Tuple[str, str, float]] = []
    for connection in model.connections:
        points = _connection_points(connection)
        if not points:
            continue
        for member_id in connection.connected_members:
            member = model.get_member(member_id)
            if member is None:
                continue
            if (member.ifc_guid or member.id, connection.ifc_guid or connection.id) in (
                stated
            ):
                continue
            if _runs_along(member, connection):
                continue
            distance = member_distance(member, points)
            if distance is not None and distance > TOLERANCE:
                off.append((connection.id, member_id, distance))
    if not off:
        return None
    off.sort(key=lambda item: -item[2])
    pairs = ", ".join(
        f"{connection} from {member} ({distance:.3f} m)"
        for connection, member, distance in off
    )
    guids: Dict[str, None] = {}
    for connection_id, member_id, _ in off:
        for item in (model.get_connection(connection_id), model.get_member(member_id)):
            guids[getattr(item, "ifc_guid", None) or getattr(item, "id")] = None
    return ModelExtractionError(
        f"{len(off)} connection(s) lie further than {TOLERANCE * 1000:.0f} mm "
        "from a member they are related to, so they cannot join it there: "
        f"{pairs}. Draw the member up to the connection, or the connection "
        "on the member; a gap meant as an offset is related with "
        "IfcRelConnectsWithEccentricity.",
        code="E-JNT-011",
        ifc_guids=list(guids),
    )


def _runs_along(member, connection) -> bool:
    """Whether a curve member runs along a curve connection, near enough to
    be joined to it by the writer's links (an eccentric line joint)."""
    edge = getattr(connection, "edge", None)
    if edge is None or not isinstance(member, CurveMember):
        return False
    outline = _member_points(member)
    if len(outline) != 2:
        return False
    try:
        start, end = (np.array(p[:3], dtype=float) for p in edge[:2])
    except (TypeError, ValueError, IndexError):
        return False
    line = end - start
    along = outline[1] - outline[0]
    sizes = float(np.linalg.norm(line)) * float(np.linalg.norm(along))
    if sizes == 0.0 or np.linalg.norm(np.cross(line, along)) / sizes > _PARALLEL:
        return False
    return _to_segment(outline[0], start - 1e3 * line, end + 1e3 * line) <= (
        MAX_LINE_OFFSET
    )


def _connection_points(connection) -> List[np.ndarray]:
    """Points where a connection lies: its vertex, along its edge, or the
    corners and centre of its face."""
    edge = getattr(connection, "edge", None)
    face = getattr(connection, "face", None)
    try:
        if edge is not None:
            start, end = (np.array(p[:3], dtype=float) for p in edge[:2])
            return [
                start + (end - start) * t for t in np.linspace(0.0, 1.0, _EDGE_SAMPLES)
            ]
        if face is not None:
            corners = [np.array(p[:3], dtype=float) for p in face]
            return corners + [np.mean(corners, axis=0)] if corners else []
        position = getattr(connection, "position", None)
        if position is None:
            return []
        return [np.array(position[:3], dtype=float)]
    except (TypeError, ValueError, IndexError):
        return []


def member_distance(member, points: Sequence[np.ndarray]) -> Optional[float]:
    """How near the nearest of *points* comes to the member, in metres.

    A curve member is its polyline; a surface member its plane, within the
    outline. None when the member's geometry cannot be read.
    """
    outline = _member_points(member)
    if len(outline) < 2:
        return None
    if isinstance(member, CurveMember):
        return min(_to_polyline(point, outline) for point in points)
    if isinstance(member, SurfaceMember) and len(outline) >= 3:
        return min(_to_face(point, outline) for point in points)
    return None


def _member_points(member) -> List[np.ndarray]:
    geometry = getattr(member, "geometry", None)
    if isinstance(geometry, dict):
        geometry = (geometry.get("boundaries") or [None])[0]
    if not isinstance(geometry, (list, tuple)):
        return []
    try:
        points = [np.array([float(v) for v in point[:3]]) for point in geometry]
    except (TypeError, ValueError, IndexError):
        return []
    return [point for point in points if point.shape == (3,)]


def _to_segment(point: np.ndarray, start: np.ndarray, end: np.ndarray) -> float:
    along = end - start
    length2 = float(along @ along)
    t = (
        0.0
        if length2 == 0.0
        else min(1.0, max(0.0, float((point - start) @ along) / length2))
    )
    return float(np.linalg.norm(point - (start + t * along)))


def _to_polyline(point: np.ndarray, points: List[np.ndarray]) -> float:
    return min(_to_segment(point, a, b) for a, b in zip(points, points[1:]))


def _to_face(point: np.ndarray, outline: List[np.ndarray]) -> float:
    """Distance from a point to a plane polygon: off its plane and, in the
    plane, outside its outline."""
    centre = np.mean(outline, axis=0)
    normal = np.zeros(3)
    for a, b in zip(outline, outline[1:] + outline[:1]):
        normal += np.cross(a - centre, b - centre)
    size = float(np.linalg.norm(normal))
    if size == 0.0:
        return _to_polyline(point, outline + outline[:1])
    normal /= size
    height = float((point - centre) @ normal)
    flat = point - height * normal
    if _inside(flat, outline, normal):
        return abs(height)
    return float(np.hypot(height, _to_polyline(flat, outline + outline[:1])))


def _inside(point: np.ndarray, outline: List[np.ndarray], normal: np.ndarray) -> bool:
    """Whether a point in the polygon's plane is inside it (even-odd rule)."""
    axis = int(np.argmax(np.abs(normal)))
    u, v = [i for i in range(3) if i != axis]
    x, y = point[u], point[v]
    inside = False
    for a, b in zip(outline, outline[1:] + outline[:1]):
        if (a[v] > y) != (b[v] > y):
            crossing = a[u] + (y - a[v]) * (b[u] - a[u]) / (b[v] - a[v])
            if x < crossing:
                inside = not inside
    return inside
