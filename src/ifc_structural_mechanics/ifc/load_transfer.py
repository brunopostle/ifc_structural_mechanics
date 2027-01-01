"""Loads on load-transfer surfaces, passed to the members along their edges.

A load-transfer surface (an ``IfcStructuralSurfaceMember`` USERDEFINED with
ObjectType LOAD_TRANSFER, as agreed on IfcOpenShell/analysis-models issue 9)
has no stiffness: cladding, a deck that is not modelled, a wind envelope. Its
load goes to its bearing edges, those of its
``IfcStructuralCurveConnection`` s that also join a member or have an
AppliedCondition, by where they are:

* On two parallel lines, it spans one way between them, and each point's load
  is shared by the lever rule, as a simply supported strip across them shares
  it. That holds the moment of the load, and is right only where the other
  edges bear nothing, which is what the file says of an edge that joins no
  member. A point between the lines whose nearest point is the end of an edge,
  where only a part of a side bears, is shared with the edge opposite as below
  where there is one.
* On one line, as at a balcony, each point's load goes to the nearest edge
  with its moment about it, or the surface would turn about the line.
* Otherwise each point's load is shared by the lever rule between its nearest
  edge and the edge opposite: the next bearing edge the line from the nearest
  point of the nearest edge through the point meets. Both shares are then on
  one line with the load, which holds its moment whatever the outline. A
  uniform load on a rectangle with four bearing edges is the usual two-way
  split into trapezoids and triangles. Where no bearing edge is opposite, the
  nearest takes the whole of it, and the moment lost is reported
  (``W-LOD-019``).

The surface's local axes never say which way it spans: they are the
exporter's.

The load is integrated over the surface on a fine grid, each part of it given
to its edges where the rule puts it, and summed
along each edge in short steps: a line load that is constant over each step,
whose total is the surface's load. Each step goes to the first curve member
joined to the edge that runs along it there (``LineLoad.samples``), else to a
surface member joined to it whose face it lies in (the top of a wall, a line
across a slab: ``LineLoad.along_surface``, meshed into the surface); a step
with load and no such member is an error (``E-LOD-014``). The edge loads are
worked out here, when the file is analysed, and never written to it: the
file states each load once.

Away from one line, the edges take no moment: a part of the load that the
nearest edge takes alone is moved to it, and unless such parts balance over
the surface the moment of the whole load about any point changes. So it does
where the surface spans one way and an edge is shorter than the surface beside
it, unless the line through the load meets both edges. How much is recorded (``StructuralModel.load_transfer_moment_Nm``), warned
of, and allowed in the check of the loads written against the file's
(``W-LOD-014``).

A surface with a material and a thickness weighs, and its weight goes to its
edges in the same way (``transfer_weight()``), kept apart from the load groups
and written with the members' self-weight.
"""

from typing import Dict, List, Optional, Tuple

import numpy as np

from ..analysis.boundary_condition_handling import (
    STANDARD_GRAVITY,
    _linear_field,
    _surface_axes,
)
from ..domain.load import AreaLoad, LineLoad, PointLoad
from ..domain.structural_member import BearingEdge, CurveMember, SurfaceMember
from ..domain.structural_model import StructuralModel
from ..utils.error_handling import ModelExtractionError
from ..utils.messages import record_warning
from .entity_identifier import get_representation, is_load_transfer_surface

# Grid cells along the longer side of a surface's outline, at least
SAMPLES_ACROSS = 200
# Grid cells at most, whatever the steps along its edges would want
MOST_SAMPLES = 250_000
# Steps of the line load along each bearing edge
STEPS_PER_EDGE = 40
# How far, in metres, a member may lie from a bearing edge and run along it
ALONG_TOLERANCE = 1.0e-3
# The sine of the angle up to which two bearing lines are parallel (1 degree)
PARALLEL_TOLERANCE = 0.0175
# A share of a force under this is rounding
LEAST_SHARE = 1.0e-9
# The moment lost over the load times the longest edge under which it is the
# grid's, and not warned of
LEAST_MOMENT_LOST = 1.0e-3


def read_bearing_edges(ifc_file, model: StructuralModel, connections_extractor) -> None:
    """Give each load-transfer surface of the model its bearing edges.

    Those are the curve connections joined to it that also join a member
    other than a load-transfer surface, or have an AppliedCondition.

    Raises:
        ModelExtractionError: If the edge of such a connection cannot be read.
    """
    for surface in model.load_transfer_surfaces:
        entity = ifc_file.by_guid(surface.id)
        surface.bearing_edges = []
        for rel in getattr(entity, "ConnectedBy", None) or []:
            connection = getattr(rel, "RelatedStructuralConnection", None)
            if connection is None or not connection.is_a(
                "IfcStructuralCurveConnection"
            ):
                continue
            members = [
                r.RelatingStructuralMember.GlobalId
                for r in connection.ConnectsStructuralMembers or []
                if r.RelatingStructuralMember is not None
                and not is_load_transfer_surface(r.RelatingStructuralMember)
            ]
            supported = connection.AppliedCondition is not None
            if not members and not supported:
                continue
            edge = _connection_edge(connection, connections_extractor)
            surface.bearing_edges.append(
                BearingEdge(connection.GlobalId, edge[0], edge[-1], members, supported)
            )


def _connection_edge(connection, connections_extractor) -> List[List[float]]:
    """The ends of a curve connection, in metres in global axes."""
    representation = get_representation(connection, "Edge")
    geometry = None
    if representation:
        geometry = connections_extractor._extract_geometry(representation)
        geometry = connections_extractor._apply_transformations(geometry, connection)
    if not (
        isinstance(geometry, list)
        and len(geometry) >= 2
        and all(isinstance(g, list) and len(g) == 3 for g in geometry)
    ):
        raise ModelExtractionError(
            f"Connection {connection.GlobalId} cannot be analysed. It is an edge "
            "of a load-transfer surface, and the ends of its edge cannot be read.",
            code="E-SUP-005",
            ifc_guids=[connection.GlobalId],
        )
    return geometry


def transfer_loads(model: StructuralModel) -> None:
    """Replace each load on a load-transfer surface with line loads on the
    members along its bearing edges.

    A load in several load groups is the same object in each, and so are the
    line loads it becomes.

    Raises:
        ModelExtractionError: ``E-LOD-013`` for a surface with a load and no
            bearing edge, ``E-LOD-014`` for load on an edge where no member
            takes it, ``E-LOD-001`` for an action on a surface
            that is not a force over it or at a point of it, ``E-LOD-004``
            for a load in local axes or at locations of a surface that has no
            local axes.
    """
    if not model.load_transfer_surfaces:
        return
    surfaces = {s.id: s for s in model.load_transfer_surfaces}
    done: Dict[int, Tuple[List[LineLoad], float, float]] = {}
    lost: List[Tuple[str, float]] = []
    losing: Dict[str, None] = {}
    for group in model.load_groups:
        loads = []
        moved = warned = 0.0
        for load in group.loads:
            surface = surfaces.get(getattr(load, "acts_on", None))
            if surface is None:
                loads.append(load)
                continue
            if id(load) not in done:
                done[id(load)] = _transfer(model, surface, load)
            line_loads, shift, least = done[id(load)]
            loads.extend(line_loads)
            moved += shift
            if shift > least:
                warned += shift
                losing[surface.id] = None
        group.loads = loads
        for action in (*group.temperature_loads, *group.support_displacements):
            item = getattr(action, "member_id", None) or getattr(
                action, "connection_id", None
            )
            if item in surfaces:
                raise ModelExtractionError(
                    f"Load {action.action_id or '?'} cannot be analysed. It acts "
                    f"on the load-transfer surface {item}, which has no "
                    "stiffness: only forces over it or at points of it are "
                    "passed to its edges.",
                    code="E-LOD-001",
                    ifc_guids=[action.action_id or "?", item],
                )
        factor = abs(float(getattr(group, "coefficient", 1.0)))
        if moved > 0.0:
            model.load_transfer_moment_Nm[group.id] = (
                model.load_transfer_moment_Nm.get(group.id, 0.0) + factor * moved
            )
        if factor * warned > 0.0:
            lost.append((group.id, factor * warned))
    if lost:
        names = {group.id: group.name for group in model.load_groups}
        listed = ", ".join(
            f"{moment:.4g} N·m in {names[group] or group}" for group, moment in lost[:3]
        )
        more = f" and {len(lost) - 3} more load case(s)" if len(lost) > 3 else ""
        _warn_of_moment_lost(
            model, f"loads: {listed}{more}", losing, [group for group, _ in lost]
        )


def _warn_of_moment_lost(model, what: str, surfaces, others=()) -> None:
    """Warn that edges with none opposite took ``what`` without its moment."""
    ids = list(surfaces)
    more = f" and {len(ids) - 3} more" if len(ids) > 3 else ""
    record_warning(
        model,
        "W-LOD-019",
        f"Part of the moment is lost where {len(ids)} load-transfer surface(s) "
        f"({', '.join(ids[:3])}{more}) pass their load to one edge with no "
        f"bearing edge opposite. Of the {what}.",
        ifc_guids=[*ids, *others],
    )


def transfer_weight(model: StructuralModel) -> None:
    """Pass the weight of each load-transfer surface that has one to its
    edges, as its loads are passed (``pro.2``).

    A surface with a material with a density and a thickness weighs its
    density times its thickness per area. That goes to its edges under an
    acceleration of 1 m/s² along each axis some load case's
    ``SelfWeightCoefficients`` use, and along z, gravity's (``--gravity``, a
    modal analysis's mass): ``model.load_transfer_weight``, which the writer
    scales by each step's acceleration and writes with the members' weight.
    It is not put in the load groups, which hold what the file states as
    actions. Its mass is ``model.load_transfer_masses``.

    Raises:
        ModelExtractionError: ``E-LOD-013`` for a surface with a weight and
            no bearing edge, ``E-LOD-014`` for weight on an edge where no
            member takes it.
    """
    model.load_transfer_weight = {}
    model.load_transfer_masses = {}
    heavy = [s for s in model.load_transfer_surfaces if s.mass_per_area]
    if not heavy:
        return
    axes = {2}
    for group in model.load_groups:
        coefficients = getattr(group, "self_weight_coefficients", None) or ()
        axes |= {i for i, c in enumerate(coefficients) if float(c) != 0.0}
    lost: Dict[str, float] = {}
    for surface in heavy:
        for axis in sorted(axes):
            direction = np.zeros(3)
            direction[axis] = 1.0
            load = AreaLoad(
                id=f"weight_{surface.id}_{'xyz'[axis]}",
                magnitude=surface.mass_per_area * direction,
                direction=direction,
                surface_reference=surface.id,
            )
            try:
                points, forces, cell = _forces_on(surface, load, _cell_size(surface))
                if not surface.bearing_edges:
                    raise ModelExtractionError(
                        "It has a weight, and no edge to pass it to: none of "
                        "the curve connections joined to the surface also "
                        "joins a member or has an AppliedCondition.",
                        code="E-LOD-013",
                        ifc_guids=[surface.id],
                    )
                line_loads, shift, least = _to_edges(
                    model, surface, load, points, forces, cell
                )
            except ModelExtractionError as error:
                raise ModelExtractionError(
                    f"The weight of the load-transfer surface {surface.id} cannot "
                    f"be analysed. {error.message}",
                    code=error.code,
                    ifc_guids=[surface.id, *error.ifc_guids],
                ) from error
            model.load_transfer_weight.setdefault(axis, []).extend(line_loads)
            model.load_transfer_masses[surface.id] = float(forces.sum(axis=0)[axis])
            if axis == 2 and shift > least:
                lost[surface.id] = STANDARD_GRAVITY * shift
    if lost:
        _warn_of_moment_lost(
            model, f"surfaces' own weight: {sum(lost.values()):.4g} N·m", lost
        )


def _transfer(
    model: StructuralModel, surface, load
) -> Tuple[List[LineLoad], float, float]:
    """The line loads one load on a surface becomes, the moment that loses,
    in N·m, and the moment under which that is rounding."""
    load_id = getattr(load, "action_id", None) or load.id
    try:
        points, forces, cell = _forces_on(surface, load, _cell_size(surface))
        if not surface.bearing_edges:
            raise ModelExtractionError(
                f"It acts on the load-transfer surface {surface.id}, which has no "
                "edge to pass it to: none of the curve connections joined to the "
                "surface also joins a member or has an AppliedCondition.",
                code="E-LOD-013",
                ifc_guids=[surface.id],
            )
        return _to_edges(model, surface, load, points, forces, cell)
    except ModelExtractionError as error:
        raise ModelExtractionError(
            f"Load {load_id} cannot be analysed. {error.message}",
            code=error.code,
            ifc_guids=[load_id, *error.ifc_guids],
        ) from error


def _frame(surface) -> Tuple[np.ndarray, np.ndarray, bool]:
    """The origin and local axes (rows) of a surface, where locations on it are
    measured, and whether they are its own: without them, its first corner
    and axes in the plane of its outline, to lay a grid over it."""
    outline = _outline(surface)
    axes = _surface_axes(surface)
    own = axes is not None and getattr(surface, "origin", None) is not None
    if axes is None:
        normal = np.cross(outline, np.roll(outline, -1, axis=0)).sum(axis=0)
        x_axis = outline[1] - outline[0]
        normal = normal / np.linalg.norm(normal)
        x_axis = x_axis - (x_axis @ normal) * normal
        x_axis = x_axis / np.linalg.norm(x_axis)
        axes = np.array([x_axis, np.cross(normal, x_axis), normal])
    origin = getattr(surface, "origin", None)
    origin = outline[0] if origin is None else np.array(origin, dtype=float)
    return origin, np.array(axes, dtype=float), own


def _outline(surface) -> np.ndarray:
    geometry = surface.geometry
    if isinstance(geometry, dict):
        boundaries = geometry.get("boundaries") or []
        geometry = boundaries[0] if boundaries else []
    return np.array(geometry, dtype=float)


def _in_global(load, vector, axes: np.ndarray) -> np.ndarray:
    vector = np.array(vector, dtype=float)
    if getattr(load, "coordinate_system", "global") == "local":
        return axes.T @ vector
    return vector


def _cell_size(surface) -> float:
    """The side of the grid cells a surface's loads are integrated on: at
    most half a step along its shortest bearing edge, so that each step
    takes a share of the cells in proportion to its length."""
    outline = _outline(surface)
    longest = float(max(np.ptp(outline, axis=0)))
    size = longest / SAMPLES_ACROSS
    lengths = [
        float(np.linalg.norm(np.subtract(e.end, e.start)))
        for e in surface.bearing_edges
    ]
    if lengths and min(lengths) > 1e-9:
        size = min(size, min(lengths) / STEPS_PER_EDGE / 2)
    normal = np.cross(outline, np.roll(outline, -1, axis=0)).sum(axis=0)
    area = 0.5 * float(np.linalg.norm(normal))
    return max(size, (area / MOST_SAMPLES) ** 0.5)


def _forces_on(surface, load, size: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A load on a surface as forces at points, in N in global axes, and the
    two sides of the cell each stands for, as vectors in global axes.

    A force over the surface is integrated on a grid of cells of side
    ``size`` at most, each a force at its middle; the cells' area is made
    that of the face less its openings, so the whole of a constant load is
    kept exactly. A force at a point stands for no cell (sides of zero).
    """
    origin, axes, own = _frame(surface)
    placed = isinstance(load, AreaLoad) and (
        isinstance(load.point_forces, list) or isinstance(load.bilinear, list)
    )
    if not own and (placed or getattr(load, "coordinate_system", "") == "local"):
        raise ModelExtractionError(
            f"It is given in the local axes of the load-transfer surface "
            f"{surface.id}, or at locations in them, and the surface has none "
            "(its face has no plane).",
            code="E-LOD-004",
            ifc_guids=[surface.id],
        )
    if isinstance(load, PointLoad):
        return (
            np.array([load.position], dtype=float),
            np.array([_in_global(load, load.get_force_vector(), axes)]),
            np.zeros((2, 3)),
        )
    if not isinstance(load, AreaLoad):
        raise ModelExtractionError(
            f"It is a {type(load).__name__} on the load-transfer surface "
            f"{surface.id}; only forces over the surface or at points of it are "
            "passed to its edges.",
            code="E-LOD-001",
            ifc_guids=[surface.id],
        )
    if isinstance(load.point_forces, list):
        return (
            np.array(
                [origin + x * axes[0] + y * axes[1] for (x, y), _ in load.point_forces]
            ),
            np.array([_in_global(load, f, axes) for _, f in load.point_forces]),
            np.zeros((2, 3)),
        )
    points, area, sides = _grid(surface, origin, axes, size)
    if isinstance(load.bilinear, list):
        field = _linear_field(
            origin,
            axes,
            [((x, y), _in_global(load, v, axes)) for (x, y), v in load.bilinear],
        )
        per_area = np.asarray(field(points), dtype=float)
    else:
        per_area = np.tile(
            _in_global(load, load.get_force_vector(), axes), (len(points), 1)
        )
    return points, per_area * area, sides[:, None] * axes[:2]


def _grid(
    surface, origin: np.ndarray, axes: np.ndarray, size: float
) -> Tuple[np.ndarray, float, np.ndarray]:
    """The middles of a grid of cells over a surface's face less its
    openings, in global axes, the area each stands for, and the two sides
    of a cell.

    Each side of the outline's bounding box is a whole number of cells, of
    side ``size`` at most, so that the grid covers it to its edges and is as
    symmetric as the face: square cells left a strip along one side bare
    (5 m in cells of 0.0375 m), and gave the edge opposite it more load.
    """

    def flat(loop) -> np.ndarray:
        return (np.array(loop, dtype=float) - origin) @ axes[:2].T

    outline = flat(_outline(surface))
    holes = [flat(h) for h in getattr(surface, "holes", None) or []]
    low, high = outline.min(axis=0), outline.max(axis=0)
    counts = np.maximum(np.ceil((high - low) / size - 1e-9), 1).astype(int)
    sides = (high - low) / counts
    xs, ys = (low[i] + (np.arange(counts[i]) + 0.5) * sides[i] for i in range(2))
    cells = np.array(np.meshgrid(xs, ys)).reshape(2, -1).T
    keep = _inside(cells, outline)
    for hole in holes:
        keep &= ~_inside(cells, hole)
    cells = cells[keep]
    area = abs(_area(outline)) - sum(abs(_area(h)) for h in holes)
    if not len(cells) or area <= 0.0:
        raise ModelExtractionError(
            "Its load-transfer surface has no area.", code="E-IFC-002"
        )
    points = origin + cells[:, :1] * axes[0] + cells[:, 1:] * axes[1]
    return points, area / len(cells), sides


def _inside(points: np.ndarray, loop: np.ndarray) -> np.ndarray:
    """Which of some 2D points are inside a polygon (even-odd)."""
    x, y = points[:, 0], points[:, 1]
    inside = np.zeros(len(points), dtype=bool)
    for (ax, ay), (bx, by) in zip(loop, np.roll(loop, -1, axis=0)):
        if ay == by:
            continue
        crosses = (ay > y) != (by > y)
        inside ^= crosses & (x < ax + (bx - ax) * (y - ay) / (by - ay))
    return inside


def _area(loop: np.ndarray) -> float:
    x, y = loop[:, 0], loop[:, 1]
    return 0.5 * float(x @ np.roll(y, -1) - y @ np.roll(x, -1))


def _on_one_line(edges: List[BearingEdge]) -> bool:
    """Whether every bearing edge lies on the line of the first."""
    start = np.array(edges[0].start)
    axis = np.array(edges[0].end) - start
    axis /= np.linalg.norm(axis)
    for edge in edges:
        for point in (edge.start, edge.end):
            offset = np.array(point) - start
            if np.linalg.norm(offset - (offset @ axis) * axis) > ALONG_TOLERANCE:
                return False
    return True


def _two_lines(edges: List[BearingEdge]) -> Optional[Tuple[List[int], List[int]]]:
    """The bearing edges on each of the two parallel lines they all lie on, by
    index, or None when they do not lie on two parallel lines."""
    first = [i for i, e in enumerate(edges) if _on_one_line([edges[0], e])]
    second = [i for i in range(len(edges)) if i not in first]
    if not second or not _on_one_line([edges[i] for i in second]):
        return None
    a, b = (np.subtract(edges[i].end, edges[i].start) for i in (0, second[0]))
    sine = np.linalg.norm(np.cross(a, b)) / np.linalg.norm(a) / np.linalg.norm(b)
    return (first, second) if sine <= PARALLEL_TOLERANCE else None


def _lever_shares(
    points: np.ndarray,
    starts: np.ndarray,
    units: np.ndarray,
    nearest: np.ndarray,
    distance: np.ndarray,
    cell: np.ndarray,
    longest: float,
    lines: Tuple[List[int], List[int]],
) -> np.ndarray:
    """Each point's share of each edge, by points and edges, of a surface that
    spans between two parallel lines.

    A line's share is the point's distance from the other line over the two
    distances. Past a line, where the surface hangs over it, that is more
    than the whole force on the near line and less than nothing on the far
    one, as at a beam that runs on over its support. Of several edges on a
    line the nearest takes its share.
    """
    a, b = (line[0] for line in lines)
    across = starts[b] - starts[a]
    inward = []
    for i, way in ((a, across), (b, -across)):
        way = way - (way @ units[i]) * units[i]
        inward.append((points - starts[i]) @ (way / np.linalg.norm(way)))
    span = inward[0] + inward[1]
    shares = np.zeros_like(distance)
    for line, opposite in zip(lines, reversed(inward)):
        taken = opposite / span
        taken[np.abs(taken) < LEAST_SHARE] = 0.0
        among = _shares(points, nearest[:, line], distance[:, line], cell, longest)
        shares[:, line] = taken[:, None] * among
    return shares


def _to_edges(
    model: StructuralModel,
    surface,
    load,
    points: np.ndarray,
    forces: np.ndarray,
    cell: np.ndarray,
) -> Tuple[List[LineLoad], float, float]:
    """Give each force to the bearing edges, by the lever rule between two
    parallel lines, else between the nearest edge and the one opposite, spread
    over its cell's width along each, and each edge's share to the members
    along it.

    ``cell`` is the two sides of the cell a force stands for (zero for a
    force at a point)."""
    edges = surface.bearing_edges
    starts = np.array([e.start for e in edges], dtype=float)
    spans = np.array([e.end for e in edges], dtype=float) - starts
    lengths = np.linalg.norm(spans, axis=1)
    if np.any(lengths < 1e-9):
        raise ModelExtractionError(
            f"A bearing edge of the load-transfer surface {surface.id} has no "
            "length.",
            code="E-LOD-014",
            ifc_guids=[surface.id],
        )
    units = spans / lengths[:, None]
    beside = np.einsum("nej,ej->ne", points[:, None, :] - starts[None], units)
    along = np.clip(beside, 0.0, lengths[None])
    nearest = starts[None] + along[..., None] * units[None]
    distance = np.linalg.norm(points[:, None, :] - nearest, axis=2)
    longest = float(lengths.max())
    cantilever = _on_one_line(edges)
    lines = None if cantilever else _two_lines(edges)
    # What each edge takes: which forces, their shares, and where along it
    taken: List[List[Tuple[np.ndarray, np.ndarray, np.ndarray]]] = [[] for _ in edges]
    shares = _shares(points, nearest, distance, cell, longest)
    if lines is not None:
        levered = _lever_shares(
            points, starts, units, nearest, distance, cell, longest, lines
        )
        # Between the lines but past the end of the nearest edge, the lever
        # rule moves the shares along the lines and loses moment; the line to
        # the edge opposite does not, where it meets one
        closest = distance.argmin(axis=1)[:, None]
        past_end = np.abs(beside - along) > ALONG_TOLERANCE
        oblique = np.take_along_axis(past_end, closest, axis=1)[:, 0]
        oblique &= (levered >= 0.0).all(axis=1)
        shares[~oblique] = 0.0
    if not cantilever:
        shares = _share_with_opposite(
            points, starts, units, lengths, nearest, distance, shares, taken
        )
    if lines is not None:
        met = oblique & (shares.sum(axis=1) < 1.0 - LEAST_SHARE)
        shares[~met] = levered[~met]
    for index in range(len(edges)):
        mine = np.flatnonzero(shares[:, index])
        if len(mine):
            taken[index].append((mine, shares[mine, index], along[mine, index]))
    lost = np.zeros(3)
    if not cantilever:
        for index, parts in enumerate(taken):
            for mine, share, at in parts:
                foot = starts[index] + at[:, None] * units[index]
                turned = np.cross(points[mine] - foot, forces[mine])
                lost += share @ turned
    shift = float(np.linalg.norm(lost))
    least = LEAST_MOMENT_LOST * longest * float(np.linalg.norm(forces, axis=1).sum())

    line_loads: List[LineLoad] = []
    for index, edge in enumerate(edges):
        if not taken[index]:
            continue
        length = float(lengths[index])
        step = length / STEPS_PER_EDGE
        force_steps = np.zeros((STEPS_PER_EDGE, 3))
        moment_steps = np.zeros((STEPS_PER_EDGE, 3))
        width = float(max(np.linalg.norm(cell, axis=1).max(), 0.0))
        for mine, share, at in taken[index]:
            arm = points[mine] - (starts[index] + at[:, None] * units[index])
            for bins, part in _spread(at, width, length, step):
                given = (share * part)[:, None] * forces[mine]
                np.add.at(force_steps, bins, given)
                if cantilever:
                    np.add.at(moment_steps, bins, np.cross(arm, given))
        line_loads.extend(
            _edge_line_loads(
                model,
                surface,
                load,
                edge,
                starts[index],
                units[index],
                length,
                force_steps / step,
                moment_steps / step if cantilever else None,
            )
        )
    return line_loads, shift, least


def _share_with_opposite(
    points: np.ndarray,
    starts: np.ndarray,
    units: np.ndarray,
    lengths: np.ndarray,
    nearest: np.ndarray,
    distance: np.ndarray,
    shares: np.ndarray,
    taken: List[List[Tuple[np.ndarray, np.ndarray, np.ndarray]]],
) -> np.ndarray:
    """What the nearest edges keep of their shares, when each force is shared
    by the lever rule with the edge opposite.

    The edge opposite is the next bearing edge on the line from the point of
    the nearest edge nearest to the force, through the force. What it takes is
    added to ``taken``, where the line meets it: not at its own nearest point,
    which would turn the load about it when the two edges are not parallel.
    Two edges that meet there share it. A force on its nearest edge, or with
    no edge opposite, stays with the nearest.
    """
    kept = shares.copy()
    for index in range(len(units)):
        mine = np.flatnonzero(
            (shares[:, index] != 0) & (distance[:, index] > ALONG_TOLERANCE)
        )
        if not len(mine):
            continue
        near = distance[mine, index]
        away = (points[mine] - nearest[mine, index]) / near[:, None]
        # Where each line meets each edge's: how far on, and how far along it
        offsets = starts[None] - points[mine][:, None]
        cosine = away @ units.T
        ahead = np.einsum("nej,nj->ne", offsets, away)
        beside = np.einsum("nej,ej->ne", offsets, units)
        sine2 = 1.0 - cosine**2
        crosses = sine2 > PARALLEL_TOLERANCE**2
        far = (ahead - cosine * beside) / np.where(crosses, sine2, 1.0)
        at = cosine * far - beside
        met = (
            crosses
            & (far > 0.0)
            & (at >= -ALONG_TOLERANCE)
            & (at <= lengths + ALONG_TOLERANCE)
        )
        met[:, index] = False
        far = np.where(met, far, np.inf)
        next_on = far.min(axis=1)
        opposite = np.isfinite(next_on)
        first = met & (far <= next_on[:, None] + ALONG_TOLERANCE)
        away_share = np.zeros(len(mine))
        away_share[opposite] = near[opposite] / (near + next_on)[opposite]
        for other in range(len(units)):
            some = np.flatnonzero(first[:, other])
            if not len(some):
                continue
            part = away_share[some] / first[some].sum(axis=1)
            taken[other].append(
                (
                    mine[some],
                    shares[mine[some], index] * part,
                    np.clip(at[some, other], 0.0, lengths[other]),
                )
            )
        kept[mine, index] *= 1.0 - away_share
    return kept


def _shares(
    points: np.ndarray,
    nearest: np.ndarray,
    distance: np.ndarray,
    cell: np.ndarray,
    longest: float,
) -> np.ndarray:
    """Each point's share of each edge as its nearest, by points and edges.

    A point goes to its nearest edge. A cell that the line between its two
    nearest edges crosses is split between them by the part of the cell on
    each side, taken as linear in how far its middle is from the line: giving
    the whole cell to the edge its middle is nearer put 1% of a 5 by 7.5 m
    panel's load on the wrong edges when its cells were not square. A point
    as near to two edges, as on the line between two that meet, is shared
    between them, which a force at a point (no cell) is as well.
    """
    count = distance.shape[1]
    rows = np.arange(len(points))
    shares = np.zeros_like(distance)
    if count == 1:
        shares[:, 0] = 1.0
        return shares
    order = np.argsort(distance, axis=1, kind="stable")
    first, second = order[:, 0], order[:, 1]
    d1, d2 = distance[rows, first], distance[rows, second]
    tolerance = 1e-9 * max(1.0, longest)
    # The distance to an edge grows along the direction from the edge's
    # nearest point; the difference of two grows along the difference of those
    with np.errstate(invalid="ignore", divide="ignore"):
        u1 = (points - nearest[rows, first]) / d1[:, None]
        u2 = (points - nearest[rows, second]) / d2[:, None]
    gradient = u1 - u2
    steep = np.linalg.norm(gradient, axis=1)
    across = np.abs(gradient @ cell[0]) + np.abs(gradient @ cell[1])
    with np.errstate(invalid="ignore", divide="ignore"):
        # (d2 - d1) / steep is how far the middle is from the line, and
        # across / steep the cell's width across it
        own = np.clip(0.5 + (d2 - d1) / across, 0.5, 1.0)
    tied = d2 - d1 <= tolerance
    plain = (d1 <= tolerance) | ~np.isfinite(own) | (steep <= 1e-9)
    own = np.where(plain, np.where(tied, 0.5, 1.0), own)
    shares[rows, first] = own
    shares[rows, second] += 1.0 - own
    # As near to three edges or more, as at the middle of a square: equally
    level = distance <= d1[:, None] + tolerance
    several = level.sum(axis=1) > 2
    shares[several] = level[several] / level[several].sum(axis=1, keepdims=True)
    return shares


def _spread(at: np.ndarray, width: float, length: float, step: float):
    """The steps along an edge that forces at ``at`` along it go to, each
    spread evenly over ``width`` (less than a step) within the edge.

    Yields:
        ``(steps, shares)`` twice: the step each force's start is in, then the
        next, and the share of each force in it.
    """
    count = int(round(length / step))
    low = np.clip(at - width / 2, 0.0, max(length - width, 0.0))
    first = np.minimum((low / step).astype(int), count - 1)
    if width <= 0.0:
        yield first, np.ones(len(at))
        return
    in_first = np.clip(((first + 1) * step - low) / width, 0.0, 1.0)
    yield first, in_first
    yield np.minimum(first + 1, count - 1), 1.0 - in_first


def _edge_line_loads(
    model: StructuralModel,
    surface,
    load,
    edge: BearingEdge,
    start: np.ndarray,
    unit: np.ndarray,
    length: float,
    force_steps: np.ndarray,
    moment_steps: Optional[np.ndarray],
) -> List[LineLoad]:
    """The line loads of one edge's steps, on the members along it: a curve
    member running along the edge, else a surface member the edge lies in."""
    runs = []  # (member, from, to) along the edge, in metres from its start
    faces = []  # surface members whose plane the edge lies in
    others = []
    for member_id in edge.member_ids:
        member = model.get_member(member_id)
        if isinstance(member, SurfaceMember):
            if _in_plane(member, start, start + length * unit):
                faces.append(member)
            else:
                others.append(member_id)
            continue
        if not isinstance(member, CurveMember):
            if member is not None:
                others.append(member_id)
            continue
        ends = np.array([member.geometry[0], member.geometry[-1]], dtype=float)
        offsets = ends - start
        across = offsets - np.outer(offsets @ unit, unit)
        if np.linalg.norm(across, axis=1).max() > ALONG_TOLERANCE:
            others.append(member_id)
            continue
        low, high = sorted(float(v) for v in offsets @ unit)
        if high - low > 1e-9:
            runs.append((member, low, high))

    step = length / STEPS_PER_EDGE
    pieces: Dict[str, List[Tuple[float, float, int]]] = {}
    members: Dict[str, object] = {}
    for k in range(STEPS_PER_EDGE):
        loaded = np.any(force_steps[k]) or (
            moment_steps is not None and np.any(moment_steps[k])
        )
        if not loaded:
            continue
        cuts = sorted(
            {k * step, (k + 1) * step}
            | {v for _, a, b in runs for v in (a, b) if k * step < v < (k + 1) * step}
        )
        for low, high in zip(cuts, cuts[1:]):
            owner = next(
                (
                    m
                    for m, a, b in runs
                    if a <= low + ALONG_TOLERANCE and b >= high - ALONG_TOLERANCE
                ),
                None,
            )
            if owner is None:
                middle = start + 0.5 * (low + high) * unit
                owner = next((f for f in faces if _on_face(f, middle)), None)
            if owner is None:
                raise _uncovered(surface, edge, others, low, high)
            pieces.setdefault(owner.id, []).append((low, high, k))
            members[owner.id] = owner

    load_id = getattr(load, "action_id", None) or load.id
    result = []
    for member_id, owned in pieces.items():
        member = members[member_id]
        along_surface = isinstance(member, SurfaceMember)
        if along_surface:
            # Along the edge itself, which the surface is meshed along
            ends = [start.tolist(), (start + length * unit).tolist()]
        else:
            ends = [member.geometry[0], member.geometry[-1]]
        origin = np.array(ends[0], dtype=float)
        axis = np.array(ends[-1], dtype=float) - origin
        member_length = float(np.linalg.norm(axis))
        axis /= member_length

        def distance(s: float) -> float:
            return float((start + s * unit - origin) @ axis)

        spans = sorted(
            (min(distance(a), distance(b)), max(distance(a), distance(b)), k)
            for a, b, k in owned
        )
        zero = np.zeros(3)
        samples, moment_samples = [], []
        total = np.zeros(3)
        for low, high, k in spans:
            samples += [
                (low, zero),
                (low, force_steps[k]),
                (high, force_steps[k]),
                (high, zero),
            ]
            total += force_steps[k] * (high - low)
            if moment_steps is not None:
                moment_samples += [
                    (low, zero),
                    (low, moment_steps[k]),
                    (high, moment_steps[k]),
                    (high, zero),
                ]
        if along_surface and moment_samples:
            _check_in_plane_moments(surface, edge, member, moment_samples)
        mean = total / member_length
        line_load = LineLoad(
            id=f"{load.id}>{member_id}",
            magnitude=mean,
            direction=mean if np.any(mean) else np.array([0.0, 0.0, -1.0]),
            start_position=ends[0],
            end_position=ends[-1],
        )
        line_load.samples = samples
        line_load.moment_samples = moment_samples or None
        line_load.member_reference = member_id
        line_load.acts_on = member_id
        line_load.action_id = load_id
        line_load.along_surface = along_surface
        # Steps, not changes of slope a node is wanted at
        line_load.mesh_nodes_at_samples = False
        result.append(line_load)
    return result


def _check_in_plane_moments(surface, edge: BearingEdge, member, moment_samples):
    """Refuse a moment about the normal of the surface member an edge rests
    on: shells have no stiffness against it."""
    normal = _face_frame(member)[1][2]
    moments = np.array([m for _, m in moment_samples], dtype=float)
    about_normal = np.abs(moments @ normal).max()
    if about_normal > 1e-6 * max(float(np.linalg.norm(moments, axis=1).max()), 1e-9):
        raise ModelExtractionError(
            f"The load-transfer surface {surface.id} rests on {member.id} along "
            f"its edge {edge.connection_id} alone, and the moment it passes to "
            f"that edge is in part about the normal of {member.id}, which its "
            "shells have no stiffness against.",
            code="E-LOD-005",
            ifc_guids=[surface.id, edge.connection_id, member.id],
        )


def _face_frame(member) -> Tuple[np.ndarray, np.ndarray]:
    """A point of a surface member's outline and axes (rows) with the third
    along its normal."""
    outline = _outline(member)
    normal = np.cross(outline, np.roll(outline, -1, axis=0)).sum(axis=0)
    normal = normal / np.linalg.norm(normal)
    x_axis = outline[1] - outline[0]
    x_axis = x_axis - (x_axis @ normal) * normal
    x_axis = x_axis / np.linalg.norm(x_axis)
    return outline[0], np.array([x_axis, np.cross(normal, x_axis), normal])


def _in_plane(member, *points) -> bool:
    """Whether points lie in the plane of a surface member's outline."""
    origin, axes = _face_frame(member)
    return all(
        abs(float((np.asarray(p, dtype=float) - origin) @ axes[2])) <= ALONG_TOLERANCE
        for p in points
    )


def _on_face(member, point) -> bool:
    """Whether a point in a surface member's plane is on its face: inside its
    outline or on it, and not inside an opening."""
    origin, axes = _face_frame(member)

    def flat(loop) -> np.ndarray:
        return (np.array(loop, dtype=float) - origin) @ axes[:2].T

    at = flat([point])
    outline = flat(_outline(member))
    if not (_inside(at, outline)[0] or _near_loop(at[0], outline)):
        return False
    for hole in getattr(member, "holes", None) or []:
        hole = flat(hole)
        if _inside(at, hole)[0] and not _near_loop(at[0], hole):
            return False
    return True


def _near_loop(point: np.ndarray, loop: np.ndarray) -> bool:
    """Whether a 2D point lies on a polygon's boundary."""
    for a, b in zip(loop, np.roll(loop, -1, axis=0)):
        span = b - a
        t = float(np.clip((point - a) @ span / max(float(span @ span), 1e-18), 0, 1))
        if np.linalg.norm(point - (a + t * span)) <= ALONG_TOLERANCE:
            return True
    return False


def _uncovered(surface, edge: BearingEdge, others, low: float, high: float):
    if others:
        why = (
            f"its connection joins {', '.join(others)}, which neither run along "
            "it as curve members nor have it in their face as surface members"
        )
    elif edge.supported:
        why = "it is supported, with no member along it to take the load"
    else:
        why = "no member joined to it runs along it there"
    return ModelExtractionError(
        f"The edge {edge.connection_id} of the load-transfer surface {surface.id} "
        f"takes load from {low:.3f} to {high:.3f} m along it, and {why}.",
        code="E-LOD-014",
        ifc_guids=[surface.id, edge.connection_id, *others],
    )
