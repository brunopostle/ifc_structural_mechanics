"""The pressures of a CFD run as IFC structural loads, one load case per run.

The CFD sees the analysis model's surfaces as one surface (``wind/geometry.py``),
so its cells need not be smaller than the members: a shell can be hundreds of
plates 80 mm wide. Each CFD face carries a force: its pressure times its area
along its normal, which points out of the air into the surface. Faces on both
sides of a member add up to its net load.

Each face's force is shared among the members it overlaps, in their planes, in
proportion to the area of overlap. At a sharp fold a face is also over the plate
that leans back under its own; that plate gets none of it. The CFD surface has
the members' openings closed, so a face that lies in an opening goes to the
member round it, at the nearest point of its face: a window carries its wind to
its frame. A face that
overlaps no member's outline (it overhangs a free edge) goes to the nearest
member whose normal is within 60 degrees of its own, or the nearest of all when
that one is further than a cell. Thus every face's force goes to a
member, and the total is kept exactly.

Each member's share is summed over bins in its own long and short directions:
ceil(length / bin) along and ceil(width / bin) across, so a sliver gets one row
of points along its middle. A bin whose centre falls off the member's face
(in an opening, or past a re-entrant corner) is written as its pieces, each
where it is. Each bin becomes an
``IfcStructuralLoadSingleForce`` at the centroid of the area that carried it,
in an ``IfcStructuralLoadConfiguration`` of a DISCRETE
``IfcStructuralSurfaceAction`` in LOCAL_COORDS. The moment is off by at most
the force times half a bin. With ``uniform_loads()`` each member's force is
written instead as one constant planar force over its face less its openings
(``--uniform``), which a tool that reads no discrete loads reads too: the
totals stay exact, and each member's force moves to its centroid. See
``docs/design/wind.md``.
"""

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
from scipy.spatial import cKDTree

from ..utils.error_handling import WindLoadError
from ..utils.messages import warning

# Locations are moved this far inside a member's face, clear of the
# tolerance with which the extractor tests that a load is on its member
INSIDE_M = 1e-4
# A location moved further than this onto its face is reported
MOVE_REPORTED_M = 0.01
# A member narrower than this many CFD surface cells may get no CFD face
CELLS_ACROSS = 2.0
# The face forces must add up to the CFD's own force to this fraction
FORCE_TOLERANCE = 1e-3
# A face loads a member whose normal is within 60 degrees of its own
ALIGNED = 0.5
# At a sharp fold a face lies over both plates. The one whose normal is this many
# degrees further from the face's than the other's gets none of it, ...
FOLD_DEGREES = 10.0
# ... unless its plane is nearer to the face by more than this part of a cell
FOLD_NEARER = 0.1


@dataclass
class PatchForces:
    """CFD faces, in the CFD frame (wind along +x).

    Attributes:
        centres: Face centroids, (n, 3), metres.
        area: Face areas, (n,), square metres.
        forces: Pressure force on each face, (n, 3), newtons.
        polygons: Each face's corners, (k, 3) arrays, metres.
    """

    centres: np.ndarray
    area: np.ndarray
    forces: np.ndarray
    polygons: List[np.ndarray] = field(default_factory=list)

    @property
    def normals(self) -> np.ndarray:
        """Unit normals, from the forces' direction or the polygons."""
        normals = []
        for polygon in self.polygons:
            p = np.asarray(polygon, dtype=float)
            n = np.cross(p - p.mean(0), np.roll(p, -1, axis=0) - p.mean(0)).sum(0)
            normals.append(n / (np.linalg.norm(n) or 1.0))
        return np.array(normals).reshape(-1, 3)

    @staticmethod
    def join(patches: Sequence["PatchForces"]) -> "PatchForces":
        """Several patches as one."""
        patches = list(patches)
        if not patches:
            return PatchForces(np.zeros((0, 3)), np.zeros(0), np.zeros((0, 3)), [])
        return PatchForces(
            np.concatenate([p.centres for p in patches]),
            np.concatenate([p.area for p in patches]),
            np.concatenate([p.forces for p in patches]),
            [polygon for p in patches for polygon in p.polygons],
        )


@dataclass
class MemberLoad:
    """The binned wind load of one member, in its local axes.

    Attributes:
        ifc_guid: The member's GlobalId.
        name: Its name in ``members.json``.
        locations: Bin locations in local x and y, (k, 2), metres.
        forces: Bin forces in local x, y and z, (k, 3), newtons.
    """

    ifc_guid: str
    name: str
    locations: np.ndarray
    forces: np.ndarray


@dataclass
class WindLoads:
    """The loads of one CFD run, ready to write into the IFC file.

    Attributes:
        members: Each loaded member's load.
        total_force: The sum of the face forces, CFD frame, newtons, times the
            factor.
        warnings: Coded warnings (``utils.messages.warning``).
        sides: By member GlobalId, the area of the CFD faces that loaded it with
            the air on its local +z side and on its -z side, square metres: a
            member of a closed building's envelope has air on one side only
            (``wind/internal.py``).
    """

    members: List[MemberLoad]
    total_force: np.ndarray
    warnings: List[Dict[str, Any]] = field(default_factory=list)
    sides: Dict[str, Tuple[float, float]] = field(default_factory=dict)


def read_patch(vtp: Path) -> PatchForces:
    """A patch's faces from a foamToVTK ``.vtp`` file with cell data pStatic.

    Raises:
        WindLoadError: ``E-WND-005`` without PyVista (the ``wind`` extra) or
            without pStatic in the file.
    """
    try:
        import pyvista as pv
    except ImportError as error:
        raise WindLoadError(
            "Reading the CFD output needs PyVista: pip install "
            "'ifc-structural-mechanics[wind]'",
            code="E-WND-005",
        ) from error
    surface = pv.read(str(vtp))
    if "pStatic" not in surface.cell_data:
        raise WindLoadError(
            f"{vtp} has no cell data pStatic (static pressure, Pa).",
            code="E-WND-005",
        )
    pressure = np.asarray(surface.cell_data["pStatic"], dtype=float)
    points = np.asarray(surface.points, dtype=float)
    faces, polygons, i = np.asarray(surface.faces), [], 0
    while i < len(faces):
        polygons.append(points[faces[i + 1 : i + 1 + faces[i]]])
        i += faces[i] + 1
    # The area vector of each face, as OpenFOAM's Sf: snapped faces are not
    # quite planar, and VTK's area and normal of such a polygon put the sum
    # 0.6% off the CFD's own force (E-WND-004)
    vectors = np.array(
        [0.5 * np.cross(q, np.roll(q, -1, axis=0)).sum(axis=0) for q in polygons]
    ).reshape(-1, 3)
    return PatchForces(
        centres=np.asarray(surface.cell_centers().points, dtype=float),
        area=np.linalg.norm(vectors, axis=1),
        forces=pressure[:, None] * vectors,
        polygons=polygons,
    )


def vtk_step(case: Path, time: Optional[str] = None) -> Path:
    """The foamToVTK directory of a time, the latest when none is given.

    Raises:
        WindLoadError: ``E-WND-005`` when the case has none.
    """
    steps = sorted(
        (p for p in (case / "VTK").glob("*_*") if p.is_dir()),
        key=lambda p: float(p.name.rsplit("_", 1)[1]),
    )
    if time is not None:
        steps = [p for p in steps if p.name.endswith(f"_{time}")]
    if not steps:
        raise WindLoadError(
            f"{case / 'VTK'} has no foamToVTK output"
            + (f" for time {time}" if time is not None else "")
            + ".",
            code="E-WND-005",
        )
    return steps[-1]


def read_case(
    case: Path, time: Optional[str] = None
) -> Tuple[Dict[str, Any], PatchForces]:
    """``members.json`` and the faces of every building patch of a case."""
    members_file = case / "constant" / "members.json"
    if not members_file.exists():
        raise WindLoadError(
            f"{members_file} is missing: the case was not made from an IFC file.",
            code="E-WND-005",
        )
    members = json.loads(members_file.read_text())
    boundary = vtk_step(case, time) / "boundary"
    vtps = sorted(boundary.glob("buildings*.vtp"))
    if not vtps:
        raise WindLoadError(
            f"{boundary} has no building patches (buildings*.vtp).",
            code="E-WND-005",
        )
    return members, PatchForces.join(read_patch(v) for v in vtps)


def cfd_force(case: Path) -> Optional[np.ndarray]:
    """The pressure force of the forces function object's last iteration.

    None when the case has no ``postProcessing/buildingForces``.
    """
    return _last_pressure(case, "force.dat")


def cfd_moment(case: Path) -> Optional[np.ndarray]:
    """The pressure moment about the origin of the last iteration, CFD frame.

    The forces function object's CofR is the origin, and the frame is the
    model's turned about z through it, so the moment turns back as a vector.
    None when the case has no ``moment.dat``.
    """
    return _last_pressure(case, "moment.dat")


def _last_pressure(case: Path, name: str) -> Optional[np.ndarray]:
    path = Path(case) / "postProcessing" / "buildingForces" / "0" / name
    if not path.exists():
        return None
    rows = [
        line.split()
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    return np.array([float(v) for v in rows[-1][4:7]])


def _rings(outline, holes) -> List[np.ndarray]:
    return [np.asarray(r, dtype=float) for r in [outline, *holes]]


def _inside_ring(ring: np.ndarray, point: np.ndarray) -> bool:
    """Even-odd test of a point against a closed ring."""
    x, y = point
    a, b = ring, np.roll(ring, -1, axis=0)
    crosses = (a[:, 1] > y) != (b[:, 1] > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        at = a[:, 0] + (y - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
    return bool(np.count_nonzero(crosses & (x < at)) % 2)


def _nearest_on_rings(rings, point) -> Tuple[np.ndarray, np.ndarray, float]:
    """The nearest point on the rings' edges, its edge direction, distance."""
    best = (None, None, np.inf)
    for ring in rings:
        a, b = ring, np.roll(ring, -1, axis=0)
        d = b - a
        length2 = (d * d).sum(1)
        t = np.clip(((point - a) * d).sum(1) / np.where(length2, length2, 1), 0, 1)
        q = a + t[:, None] * d
        dist = np.linalg.norm(q - point, axis=1)
        i = int(np.argmin(dist))
        if dist[i] < best[2]:
            best = (q[i], d[i] / np.sqrt(length2[i]), float(dist[i]))
    return best


def on_face(outline, holes, point: np.ndarray) -> Tuple[np.ndarray, float]:
    """The point, or the nearest point at least ``INSIDE_M`` inside the face.

    Returns the point and how far it was moved.
    """
    rings = _rings(outline, holes)
    inside = _inside_ring(rings[0], point) and not any(
        _inside_ring(r, point) for r in rings[1:]
    )
    nearest, edge, distance = _nearest_on_rings(rings, point)
    if inside and distance >= INSIDE_M:
        return point, 0.0
    normal = np.array([-edge[1], edge[0]])
    for step in (INSIDE_M, -INSIDE_M, 2 * INSIDE_M, -2 * INSIDE_M):
        moved = nearest + step * normal
        ok = _inside_ring(rings[0], moved) and not any(
            _inside_ring(r, moved) for r in rings[1:]
        )
        if ok:
            return moved, float(np.linalg.norm(moved - point))
    return nearest, float(np.linalg.norm(nearest - point))


def _width(outline, holes) -> float:
    """A member's narrowest width: its outline's narrower extent, or 4 A / P."""
    ring = np.asarray(outline, dtype=float)
    extent = ring.max(0) - ring.min(0)
    x, y = ring[:, 0], ring[:, 1]
    area = 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
    perimeter = np.linalg.norm(np.roll(ring, -1, axis=0) - ring, axis=1).sum()
    return float(min(extent.min(), 4 * area / perimeter if perimeter else 0.0))


def _signed_area_centroid(ring: np.ndarray) -> Tuple[float, np.ndarray]:
    """The signed area (anticlockwise positive) and the centroid of a ring."""
    if len(ring) < 3:
        return 0.0, np.zeros(2)
    x, y = ring[:, 0], ring[:, 1]
    xn, yn = np.roll(x, -1), np.roll(y, -1)
    cross = x * yn - xn * y
    area = 0.5 * float(cross.sum())
    if abs(area) < 1e-15:
        return 0.0, ring.mean(0)
    cx = float(((x + xn) * cross).sum()) / (6 * area)
    cy = float(((y + yn) * cross).sum()) / (6 * area)
    return area, np.array([cx, cy])


def _anticlockwise(ring: np.ndarray) -> np.ndarray:
    return ring if _signed_area_centroid(ring)[0] >= 0 else ring[::-1]


def _clip(subject: np.ndarray, window: np.ndarray) -> np.ndarray:
    """Sutherland-Hodgman: a ring cut to a convex anticlockwise window."""
    output = subject
    for a, b in zip(window, np.roll(window, -1, axis=0)):
        if len(output) == 0:
            break
        edge = b - a

        def side(p):
            return edge[0] * (p[1] - a[1]) - edge[1] * (p[0] - a[0])

        points = []
        for p, q in zip(output, np.roll(output, -1, axis=0)):
            sp, sq = side(p), side(q)
            # The cut from the two sides: finite whenever they differ, even
            # for a point on the window's edge to rounding and parallel to it
            if sq >= 0:
                if sp < 0:
                    points.append(p + sp / (sp - sq) * (q - p))
                points.append(q)
            elif sp >= 0:
                points.append(p + sp / (sp - sq) * (q - p))
        output = np.array(points).reshape(-1, 2)
    return output


def _overlap(rings: Sequence[np.ndarray], face: np.ndarray) -> Tuple[float, np.ndarray]:
    """Area and centroid of a convex face over an outline less its holes."""
    window = _anticlockwise(face)
    total, moment = 0.0, np.zeros(2)
    for k, ring in enumerate(rings):
        area, centroid = _signed_area_centroid(_clip(_anticlockwise(ring), window))
        sign = 1.0 if k == 0 else -1.0
        total += sign * area
        moment += sign * area * centroid
    if total <= 1e-12:
        return 0.0, np.zeros(2)
    return total, moment / total


def _principal_axes(outline: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """A ring's centroid and its long direction (unit), from its second moments."""
    area, c = _signed_area_centroid(_anticlockwise(outline))
    p = outline - c
    x, y = p[:, 0], p[:, 1]
    xn, yn = np.roll(x, -1), np.roll(y, -1)
    cross = x * yn - xn * y
    ixx = (cross * (y * y + y * yn + yn * yn)).sum() / 12  # about x: y^2
    iyy = (cross * (x * x + x * xn + xn * xn)).sum() / 12
    ixy = (cross * (x * yn + 2 * x * y + 2 * xn * yn + xn * y)).sum() / 24
    # The long direction has the smallest moment of the area about it
    values, vectors = np.linalg.eigh(np.array([[iyy, ixy], [ixy, ixx]]))
    long = vectors[:, int(np.argmax(values))]
    return c, long / np.linalg.norm(long)


def _bins(outline, pieces, size: float):
    """Pieces (centroid, area, force) summed over bins along a member's axes.

    Returns:
        (centroid, force, pieces) for each bin, with the bin's own pieces.
    """
    ring = np.asarray(outline, dtype=float)
    c, long = _principal_axes(ring)
    short = np.array([-long[1], long[0]])
    corners = np.c_[(ring - c) @ long, (ring - c) @ short]
    lo, hi = corners.min(0), corners.max(0)
    counts = np.maximum(1, np.ceil((hi - lo) / size - 1e-9)).astype(int)
    sums: Dict[Tuple[int, int], List[Any]] = {}
    for centroid, area, force in pieces:
        uv = np.array([(centroid - c) @ long, (centroid - c) @ short])
        k = np.clip(((uv - lo) / (hi - lo) * counts).astype(int), 0, counts - 1)
        entry = sums.setdefault(
            (int(k[0]), int(k[1])), [0.0, np.zeros(2), np.zeros(3), []]
        )
        entry[0] += area
        entry[1] += area * centroid
        entry[2] += force
        entry[3].append((centroid, area, force))
    return [(m / a, f, p) for a, m, f, p in (sums[k] for k in sorted(sums))]


def _member_frames(members: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    frames = []
    for name, m in members.items():
        outline = np.asarray(m["outline"], dtype=float)
        rings = [outline] + [np.asarray(h, dtype=float) for h in m["holes"]]
        origin = np.asarray(m["origin"], dtype=float)
        axes = np.array([m["x"], m["y"], m["z"]], dtype=float)
        corners = origin + outline @ axes[:2]
        centre = corners.mean(0)
        frames.append(
            {
                "name": name,
                "member": m,
                "rings": rings,
                "origin": origin,
                "axes": axes,
                "centre": centre,
                "radius": float(np.linalg.norm(corners - centre, axis=1).max()),
            }
        )
    return frames


def _distance_to(frame, point: np.ndarray) -> float:
    """From a point to a member's face, metres."""
    local = (point - frame["origin"]) @ frame["axes"].T
    plane = abs(local[2])
    m = frame["member"]
    p, move = on_face(m["outline"], m["holes"], local[:2])
    return math.hypot(plane, move)


def _across_a_fold(
    candidates: Sequence[Tuple[int, float, np.ndarray]],
    frames: Sequence[Mapping[str, Any]],
    centre: np.ndarray,
    normal: np.ndarray,
    cell_size: float,
) -> set:
    """The members a face lies over only because they fold back under its own.

    Where two plates meet at a sharp edge, a face on one is within a cell of the
    other's plane too, and over its outline, but the air is not on that side of
    it (mc4h). Such a member has another one between it and the face: under the
    same part of the face, no further from it, and with a normal nearer the
    face's. Members side by side under a face lie under different parts of it,
    so each keeps its share.

    Args:
        candidates: Each member's index, and the area and centroid (in its
            plane) of the part of the face over it or its openings.
        frames: The members' frames.
        centre: The face's centre.
        normal: The face's unit normal.
        cell_size: The CFD surface cell size, metres.

    Returns:
        The indices of the members to leave out, never all of them.
    """
    if len(candidates) < 2:
        return set()
    angles, distances = {}, {}
    for j, _, _ in candidates:
        z = frames[j]["axes"][2]
        angles[j] = np.degrees(np.arccos(min(1.0, abs(float(normal @ z)))))
        distances[j] = abs(float((centre - frames[j]["origin"]) @ z))
    behind = set()
    for j, _, centroid in candidates:
        axes = frames[j]["axes"]
        # The middle of the part over this member, on the face itself
        point = frames[j]["origin"] + centroid @ axes[:2]
        point = point + axes[2] * (((centre - point) @ normal) / (axes[2] @ normal))
        for k, _, _ in candidates:
            if (
                angles[j] - angles[k] > FOLD_DEGREES
                and distances[k] <= distances[j] + FOLD_NEARER * cell_size
                and _inside_ring(
                    frames[k]["rings"][0],
                    (point - frames[k]["origin"]) @ frames[k]["axes"][:2].T,
                )
            ):
                behind.add(j)
                break
    return behind


# Directions of the rays that test whether a member is enclosed
RAYS = 64


def _ray_directions(count: int = RAYS) -> np.ndarray:
    """Unit vectors spread evenly over the sphere (a Fibonacci lattice)."""
    k = np.arange(count) + 0.5
    z = 1.0 - 2.0 * k / count
    r = np.sqrt(1.0 - z * z)
    phi = np.pi * (1.0 + 5**0.5) * k
    return np.c_[r * np.cos(phi), r * np.sin(phi), z]


def _blocked(point: np.ndarray, direction: np.ndarray, triangles: np.ndarray) -> bool:
    """Whether a ray from the point meets a triangle (Moller-Trumbore)."""
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    e1, e2 = b - a, c - a
    h = np.cross(direction, e2)
    det = (e1 * h).sum(1)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = point - a
    u = (s * h).sum(1) * inv
    q = np.cross(s, e1)
    v = (q @ direction) * inv
    t = (e2 * q).sum(1) * inv
    tol = 1e-9
    hit = ok & (u >= -tol) & (v >= -tol) & (u + v <= 1 + tol) & (t > 1e-6)
    return bool(hit.any())


def enclosed(
    members: Mapping[str, Mapping[str, Any]],
    triangles: np.ndarray,
    names: Optional[Sequence[str]] = None,
) -> List[str]:
    """The members that other surfaces and the ground close in on every side.

    A ray from the middle of the member's face in each of ``RAYS``
    directions must meet a triangle of the CFD surface; a ray pointing down
    meets the ground. Such a member is inside the building: no air reaches
    it, whatever its size.
    """
    triangles = np.asarray(triangles, dtype=float).reshape(-1, 3, 3)
    directions = _ray_directions()
    inside = []
    for name in names if names is not None else list(members):
        m = members[name]
        outline = np.asarray(m["outline"], dtype=float)
        _, centroid = _signed_area_centroid(_anticlockwise(outline))
        local, _ = on_face(m["outline"], m["holes"], centroid)
        axes = np.array([m["x"], m["y"]], dtype=float)
        point = np.asarray(m["origin"], dtype=float) + local @ axes
        if all(d[2] < 0 or _blocked(point, d, triangles) for d in directions):
            inside.append(name)
    return inside


def wind_loads(
    members: Mapping[str, Mapping[str, Any]],
    faces: PatchForces,
    cell_size: float,
    bin_size: float = 0.5,
    factor: float = 1.0,
    cfd_total: Optional[np.ndarray] = None,
    surface: Optional[np.ndarray] = None,
    face_factors: Optional[np.ndarray] = None,
) -> WindLoads:
    """Each member's binned load from the CFD faces over it.

    Args:
        members: ``members.json`` of the case, by name.
        faces: The faces of the CFD surface.
        cell_size: The CFD surface cell size, metres. A face loads a member
            whose plane is within this distance. A member with no face and
            narrower than ``CELLS_ACROSS`` cells is an error.
        bin_size: The largest side of the bins, metres.
        factor: Multiplies every force (the code's design factor).
        cfd_total: The CFD's own pressure force on the building, if known.
        surface: The triangles of the CFD surface, (n, 3, 3). A member with
            no face that they close in on every side (``enclosed()``) is
            inside the building and only a warning, however narrow.
        face_factors: Multiplies each face's force, (n,): a design code's
            peak velocity pressure at the face's reference height over the
            CFD's mean one (``wind/codes.py``). The faces are checked against
            ``cfd_total`` before it.

    Raises:
        WindLoadError: ``E-WND-003`` for members too small for the CFD mesh,
            ``E-WND-004`` when the faces do not add up to ``cfd_total``.
    """
    # The CFD's own faces add up to its force (E-WND-004); the design is theirs
    # times each face's factor
    raw_total = faces.forces.sum(0) if len(faces.area) else np.zeros(3)
    if face_factors is not None:
        faces = PatchForces(
            faces.centres,
            faces.area,
            faces.forces * np.asarray(face_factors, dtype=float)[:, None],
            faces.polygons,
        )
    frames = _member_frames(members)
    normals = faces.normals
    reach = max(
        (
            float(np.linalg.norm(np.asarray(p) - c, axis=1).max())
            for p, c in zip(faces.polygons, faces.centres)
        ),
        default=0.0,
    )
    tree = cKDTree(faces.centres) if len(faces.area) else None
    overlaps: Dict[int, List[Tuple[int, float, np.ndarray]]] = {}
    in_openings: Dict[int, List[Tuple[int, float, np.ndarray]]] = {}
    for j, frame in enumerate(frames):
        if tree is None:
            break
        near = tree.query_ball_point(frame["centre"], frame["radius"] + reach)
        for i in near:
            local = (faces.centres[i] - frame["origin"]) @ frame["axes"].T
            if abs(local[2]) > cell_size:
                continue
            if abs(normals[i] @ frame["axes"][2]) < ALIGNED:
                continue
            face_2d = (np.asarray(faces.polygons[i]) - frame["origin"]) @ frame["axes"][
                :2
            ].T
            area, centroid = _overlap(frame["rings"], face_2d)
            if area > 0:
                overlaps.setdefault(i, []).append((j, area, centroid))
            elif len(frame["rings"]) > 1:
                area, centroid = _overlap(frame["rings"][:1], face_2d)
                if area > 0:
                    in_openings.setdefault(i, []).append((j, area, centroid))

    for i in {*overlaps, *in_openings}:
        shares, openings = overlaps.get(i, []), in_openings.get(i, [])
        behind = _across_a_fold(
            shares + openings, frames, faces.centres[i], normals[i], cell_size
        )
        if behind:
            overlaps[i] = [s for s in shares if s[0] not in behind]
            in_openings[i] = [s for s in openings if s[0] not in behind]

    pieces: Dict[int, List[Tuple[np.ndarray, float, np.ndarray]]] = {}
    # Each member's face area with the air on its +z and on its -z side: a
    # face's normal points out of the air into the surface
    sides: Dict[int, List[float]] = {}

    def air_side(j: int, i: int, area: float) -> None:
        on = sides.setdefault(j, [0.0, 0.0])
        on[1 if normals[i] @ frames[j]["axes"][2] > 0 else 0] += float(area)

    off_every_member, furthest = 0, (0.0, None)
    for i in range(len(faces.area)):
        shares = overlaps.get(i)
        if shares:
            covered = sum(a for _, a, _ in shares)
            for j, area, centroid in shares:
                air_side(j, i, area)
                force = faces.forces[i] * area / covered
                pieces.setdefault(j, []).append(
                    (centroid, area, force @ frames[j]["axes"].T)
                )
            continue
        shares = in_openings.get(i)
        if shares:
            # In an opening: the member round it, at the opening's edge
            covered = sum(a for _, a, _ in shares)
            for j, area, centroid in shares:
                air_side(j, i, area)
                m = frames[j]["member"]
                point, _ = on_face(m["outline"], m["holes"], centroid)
                force = faces.forces[i] * area / covered
                pieces.setdefault(j, []).append(
                    (point, area, force @ frames[j]["axes"].T)
                )
            continue
        # Overhanging a free edge: the nearest member whose normal is near the
        # face's, at the nearest point; if that is further than a cell, the
        # nearest member whatever its normal (a face on a shell's edge can lean
        # far from the plate it lies on, and the next aligned one be metres off)
        distances = np.array([_distance_to(f, faces.centres[i]) for f in frames])
        aligned = np.abs(np.array([f["axes"][2] for f in frames]) @ normals[i])
        candidates = np.flatnonzero(aligned >= ALIGNED)
        if len(candidates) == 0 or distances[candidates].min() > cell_size:
            candidates = np.arange(len(frames))
        j = int(candidates[np.argmin(distances[candidates])])
        distance = float(distances[j])
        frame = frames[j]
        local = (faces.centres[i] - frame["origin"]) @ frame["axes"].T
        point, _ = on_face(
            frame["member"]["outline"], frame["member"]["holes"], local[:2]
        )
        pieces.setdefault(j, []).append(
            (point, faces.area[i], faces.forces[i] @ frame["axes"].T)
        )
        air_side(j, i, faces.area[i])
        if distance > cell_size:
            off_every_member += 1
            if distance > furthest[0]:
                furthest = (distance, frame["member"]["ifc_guid"])

    too_small, no_air, loads = [], [], []
    moved, largest_move = 0, (0.0, None)
    narrow = [
        f["name"]
        for j, f in enumerate(frames)
        if j not in pieces
        and _width(f["member"]["outline"], f["member"]["holes"])
        < CELLS_ACROSS * cell_size
    ]
    inside = set(enclosed(members, surface, narrow)) if surface is not None else set()
    for j, frame in enumerate(frames):
        m = frame["member"]
        if j not in pieces:
            if frame["name"] in narrow and frame["name"] not in inside:
                too_small.append(m["ifc_guid"])
            else:
                no_air.append(m["ifc_guid"])
            continue
        locations, forces = [], []
        points = []
        for location, force, own in _bins(m["outline"], pieces[j], bin_size):
            if on_face(m["outline"], m["holes"], location)[1] > MOVE_REPORTED_M:
                # The bin's centre is off the face (in an opening, or past a
                # re-entrant corner): its pieces each at their own place
                points.extend((p, f) for p, _, f in own)
            else:
                points.append((location, force))
        for location, force in points:
            location, move = on_face(m["outline"], m["holes"], location)
            if move > MOVE_REPORTED_M:
                moved += 1
                if move > largest_move[0]:
                    largest_move = (move, m["ifc_guid"])
            locations.append(location)
            forces.append(force * factor)
        loads.append(
            MemberLoad(
                m["ifc_guid"], frame["name"], np.array(locations), np.array(forces)
            )
        )

    total = faces.forces.sum(0) if len(faces.area) else np.zeros(3)
    if too_small:
        raise WindLoadError(
            f"{len(too_small)} members are narrower than {CELLS_ACROSS:g} CFD "
            f"surface cells ({cell_size:g} m) and no CFD face lies on them, so "
            f"the CFD gives them no load: {', '.join(too_small[:5])}. Make the "
            "surface cells smaller (--refine).",
            code="E-WND-003",
            ifc_guids=too_small,
        )
    if cfd_total is not None:
        largest = max(float(np.abs(cfd_total).max()), 1e-9)
        if float(np.abs(raw_total - cfd_total).max()) > FORCE_TOLERANCE * largest:
            raise WindLoadError(
                f"The CFD faces add up to {np.round(raw_total, 1).tolist()} N, but "
                f"the CFD force on the building is "
                f"{np.round(cfd_total, 1).tolist()} N.",
                code="E-WND-004",
            )
    warnings = []
    if no_air:
        warnings.append(
            warning(
                "W-WND-001",
                f"{len(no_air)} members have no CFD face on them: no air reaches "
                f"them, so they get no wind load: {', '.join(no_air[:5])}",
                ifc_guids=no_air,
            )
        )
    if moved or off_every_member:
        guids = [g for g in (largest_move[1], furthest[1]) if g]
        text = []
        if off_every_member:
            text.append(
                f"{off_every_member} CFD faces lay further than a cell from every "
                f"member and went to the nearest, the furthest {furthest[0]:.3f} m "
                f"({furthest[1]})"
            )
        if moved:
            text.append(
                f"{moved} load locations lay off their member's face and were "
                f"moved onto it, the furthest {largest_move[0]:.3f} m "
                f"({largest_move[1]})"
            )
        warnings.append(warning("W-WND-002", "; ".join(text), ifc_guids=guids))
    return WindLoads(
        loads,
        total * factor,
        warnings,
        {frames[j]["member"]["ifc_guid"]: (on[0], on[1]) for j, on in sides.items()},
    )


@dataclass
class UniformMember:
    """One member's wind force as a uniform pressure, in the model's axes.

    Attributes:
        ifc_guid: The member's GlobalId.
        name: Its name in ``members.json``.
        pressure: The force per unit area, Pa, a vector in the model's axes.
        area: Its face less its openings, square metres.
        centroid: The centroid of that area, metres.
        own_moment: The size of the binned loads' moment about the centroid,
            newton metres: what the uniform load leaves out.
    """

    ifc_guid: str
    name: str
    pressure: np.ndarray
    area: float
    centroid: np.ndarray
    own_moment: float


@dataclass
class UniformLoads:
    """The loads of one CFD run as a uniform pressure on each member.

    Attributes:
        members: Each loaded member's pressure.
        force: Their force, newtons, in the model's axes.
        moment: Their moment about the model's origin, newton metres.
        binned_moment: The moment of the binned loads they replace.
        reach: The furthest centroid from the origin, metres.
    """

    members: List[UniformMember]
    force: np.ndarray
    moment: np.ndarray
    binned_moment: np.ndarray
    reach: float

    def largest_own_moments(self, count: int = 3) -> List[UniformMember]:
        """The members whose own moment the uniform loads leave out most."""
        return sorted(self.members, key=lambda m: -m.own_moment)[:count]


def uniform_loads(
    loads: WindLoads, members: Mapping[str, Mapping[str, Any]], direction: float
) -> UniformLoads:
    """Each member's binned wind force as one uniform pressure on its face.

    The pressure is the member's force over its face less its openings, so
    the force of each member, and the total, are the binned loads' exactly;
    the force acts at the centroid of that area instead of where the CFD put
    it.

    Args:
        loads: From ``wind_loads()``.
        members: ``members.json`` of the case, by name.
        direction: The case's model direction, to turn its axes back.
    """
    from .internal import net_area

    uniform, binned = [], np.zeros(3)
    for load in loads.members:
        m = members[load.name]
        axes = np.array([m["x"], m["y"], m["z"]], dtype=float)
        origin = np.asarray(m["origin"], dtype=float)
        area, local = net_area(m)
        forces = np.asarray(load.forces, dtype=float).reshape(-1, 3)
        points = np.zeros((len(forces), 3))
        points[:, :2] = np.asarray(load.locations, dtype=float).reshape(-1, 2)
        total = forces.sum(0)
        about = np.array([local[0], local[1], 0.0])
        own = np.cross(points - about, forces).sum(0)
        binned = binned + turned_back(
            np.cross(origin + points @ axes, forces @ axes).sum(0), direction
        )
        uniform.append(
            UniformMember(
                ifc_guid=load.ifc_guid,
                name=load.name,
                pressure=turned_back(total @ axes, direction) / area,
                area=float(area),
                centroid=turned_back(origin + about @ axes, direction),
                own_moment=float(np.linalg.norm(own)),
            )
        )
    forces = [m.pressure * m.area for m in uniform]
    return UniformLoads(
        members=uniform,
        force=np.sum(forces, axis=0) if forces else np.zeros(3),
        moment=(
            np.sum([np.cross(m.centroid, f) for m, f in zip(uniform, forces)], axis=0)
            if forces
            else np.zeros(3)
        ),
        binned_moment=binned,
        reach=max((float(np.linalg.norm(m.centroid)) for m in uniform), default=0.0),
    )


def planar_force_scale(ifc: Any) -> float:
    """Pascals in the file's planar force unit."""
    import ifcopenshell.util.unit

    from ..utils.units import unit_to_si

    unit = ifcopenshell.util.unit.get_project_unit(ifc, "PLANARFORCEUNIT")
    if unit is not None:
        return unit_to_si(unit)
    return ifcopenshell.util.unit.calculate_unit_scale(ifc, "FORCEUNIT") / (
        ifcopenshell.util.unit.calculate_unit_scale(ifc, "LENGTHUNIT") ** 2
    )


def wind_load_cases_of(analysis_model: Any) -> List[Tuple[Any, Dict[str, Any]]]:
    """The load cases of the analysis model with ``BBIM_Wind``, and its values."""
    import ifcopenshell.util.element

    found = []
    for rel in getattr(analysis_model, "LoadedBy", None) or []:
        if not rel.is_a("IfcStructuralLoadCase"):
            continue
        pset = ifcopenshell.util.element.get_pset(rel, "BBIM_Wind")
        if pset:
            found.append((rel, pset))
    return found


def _find_load_case(ifc: Any, analysis_model: Any, direction: float) -> Any:
    """The load case this tool wrote for a direction before, else None."""
    for rel, pset in wind_load_cases_of(analysis_model):
        if pset.get("Source") == "CFD" and pset.get("ModelDirection") == direction:
            return rel
    return None


def remove_actions(ifc: Any, case: Any) -> None:
    """Take away a load case's structural actions and their loads."""
    import ifcopenshell.api.root

    for rel in list(case.IsGroupedBy or []):
        for activity in list(rel.RelatedObjects):
            if activity.is_a("IfcStructuralActivity"):
                configuration = activity.AppliedLoad
                # As remove_structural_activity(), not in 0.9.0
                ifcopenshell.api.root.remove_product(ifc, product=activity)
                _remove_configuration(ifc, configuration)


def wind_load_case(ifc: Any, analysis_model: Any, case: Any, name: str) -> Any:
    """A WIND_W load case of the analysis model and its ``BBIM_Wind`` pset.

    ``case``, one this tool wrote before, keeps its place in combinations and
    loses its actions; with None a new one is added.
    """
    import ifcopenshell.api.pset
    import ifcopenshell.api.structural

    if case is None:
        case = ifcopenshell.api.structural.add_structural_load_case(
            ifc, name=name, action_type="VARIABLE_Q", action_source="WIND_W"
        )
        # assign_structural_load_group() is not in IfcOpenShell 0.9.0
        analysis_model.LoadedBy = list(analysis_model.LoadedBy or []) + [case]
        return case, ifcopenshell.api.pset.add_pset(ifc, product=case, name="BBIM_Wind")
    case.Name = name
    remove_actions(ifc, case)
    pset = next(
        d.RelatingPropertyDefinition
        for d in case.IsDefinedBy
        if d.is_a("IfcRelDefinesByProperties")
        and d.RelatingPropertyDefinition.Name == "BBIM_Wind"
    )
    return case, pset


def write_load_case(
    ifc: Any,
    analysis_model: Any,
    loads: WindLoads,
    name: str,
    direction: float,
    factor: float,
    bin_size: float,
    description: str,
    bearing: Optional[float] = None,
    code: Optional[str] = None,
    peak_factor: Optional[float] = None,
    uniform: Optional[UniformLoads] = None,
) -> Any:
    """Write the loads as a WIND_W load case of the analysis model.

    A load case this tool wrote before for the same direction is reused: its
    actions are replaced, so combinations that refer to it stay right.

    Args:
        ifc: The ifcopenshell file.
        analysis_model: Its ``IfcStructuralAnalysisModel``.
        loads: From ``wind_loads()``.
        name: The load case name.
        direction: The way the wind blows, degrees anticlockwise from the
            model's +x.
        factor: The factor the forces were multiplied by.
        bin_size: The bin size, metres.
        description: The load case's Description.
        bearing: The way the wind comes from, degrees clockwise from true
            north, when known.
        code: The design code and annex the pressures are by, when any.
        peak_factor: The peak factor on the CFD's pressures by the code.
        uniform: The loads as a uniform pressure on each member
            (``uniform_loads()``), to write in place of the binned ones: a
            CONST ``IfcStructuralLoadPlanarForce`` in GLOBAL_COORDS each.

    Returns:
        The ``IfcStructuralLoadCase``.

    Raises:
        WindLoadError: ``E-WND-006`` for a member the file does not have.
    """
    import ifcopenshell.api.group
    import ifcopenshell.api.pset
    import ifcopenshell.api.structural
    import ifcopenshell.util.unit

    from .. import __version__

    length = ifcopenshell.util.unit.calculate_unit_scale(ifc, "LENGTHUNIT")
    force_unit = ifcopenshell.util.unit.calculate_unit_scale(ifc, "FORCEUNIT")
    missing = []
    for load in loads.members:
        try:
            ifc.by_guid(load.ifc_guid)
        except RuntimeError:
            missing.append(load.ifc_guid)
    if missing:
        raise WindLoadError(
            f"{len(missing)} members of the CFD case are not in the IFC file: "
            f"{', '.join(missing[:5])}",
            code="E-WND-006",
            ifc_guids=missing,
        )

    case, pset = wind_load_case(
        ifc, analysis_model, _find_load_case(ifc, analysis_model, direction), name
    )
    case.Description = description
    ifcopenshell.api.pset.edit_pset(
        ifc,
        pset=pset,
        properties={
            "Source": "CFD",
            "ModelDirection": float(direction),
            **({} if bearing is None else {"Direction": float(bearing)}),
            "Factor": float(factor),
            "Distribution": "DISCRETE" if uniform is None else "UNIFORM",
            "BinSize": float(bin_size),
            # None takes away a value a run by another code left
            "Code": code,
            "PeakFactor": None if peak_factor is None else float(peak_factor),
            "Tool": f"ifc_structural_mechanics {__version__}",
        },
    )

    if uniform is not None:
        scale = planar_force_scale(ifc)
        for member in uniform.members:
            value = ifc.createIfcStructuralLoadPlanarForce(
                f"{name} {member.name}", *(float(v) for v in member.pressure / scale)
            )
            activity = ifcopenshell.api.structural.add_structural_activity(
                ifc,
                applied_load=value,
                structural_member=ifc.by_guid(member.ifc_guid),
                ifc_class="IfcStructuralSurfaceAction",
                predefined_type="CONST",
                global_or_local="GLOBAL_COORDS",
            )
            activity.Name = name
            activity.ProjectedOrTrue = "TRUE_LENGTH"
            ifcopenshell.api.group.assign_group(ifc, products=[activity], group=case)
        return case
    for load in loads.members:
        values = [
            ifc.createIfcStructuralLoadSingleForce(
                None, *(float(v) for v in f / force_unit), None, None, None
            )
            for f in load.forces
        ]
        locations = [[float(v / length) for v in p] for p in load.locations]
        configuration = ifc.createIfcStructuralLoadConfiguration(
            f"{name} {load.name}", values, locations
        )
        activity = ifcopenshell.api.structural.add_structural_activity(
            ifc,
            applied_load=configuration,
            structural_member=ifc.by_guid(load.ifc_guid),
            ifc_class="IfcStructuralSurfaceAction",
            predefined_type="DISCRETE",
            global_or_local="LOCAL_COORDS",
        )
        activity.Name = name
        ifcopenshell.api.group.assign_group(ifc, products=[activity], group=case)
    return case


def _remove_configuration(ifc: Any, configuration: Any) -> None:
    """Remove a load configuration and its loads, when nothing else uses them."""
    if configuration is None or ifc.get_total_inverses(configuration):
        return
    values = (
        list(configuration.Values or [])
        if configuration.is_a("IfcStructuralLoadConfiguration")
        else []
    )
    ifc.remove(configuration)
    for value in values:
        if not ifc.get_total_inverses(value):
            ifc.remove(value)


def turned_back(vector: Sequence[float], direction: float) -> np.ndarray:
    """A CFD-frame vector in the model's axes (turned back by +direction)."""
    a = np.radians(direction)
    x, y, z = vector
    return np.array([x * np.cos(a) - y * np.sin(a), x * np.sin(a) + y * np.cos(a), z])
