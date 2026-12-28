"""Warnings for meshes too coarse to give a plate or a buckling mode.

Measured on balrobs's mixed frame (ISM #4, TC 5; ``docs/design/known_limitations.md``,
"Mesh density"): a quadratic beam element is exact under end loads, so a
static analysis needs no more elements along a beam than its loads and joints
give it, but a plate needs several elements across the span it bends over,
and a buckling or vibration mode needs several along each member it bends.

A plate's span is measured over a *face*: the surface members' pieces in the
mesh, joined across the edges they share unless something holds the plate
there (a curve member or a curve connection along the edge, or a corner where
the plate turns). Facets of a curved shell are one face; a deck plate split by
the beam that carries it is two.
"""

import logging
from typing import Any, Dict, List, Optional, Sequence

import gmsh
import numpy as np

from ..domain.structural_member import CurveMember, SurfaceMember
from ..domain.structural_model import StructuralModel
from ..utils.messages import record_warning

logger = logging.getLogger(__name__)

#: Fewer elements than this across a face, or along a curve member in a
#: buckling, modal or second-order analysis, is warned of
FEWEST_ELEMENTS = 4

#: A face's elements across are its width over the mean length of its
#: elements' sides, the diagonals of right triangles among them, so a face of
#: 4 across measures a little under 4 (3.98 on a 1 m plate at 0.25 m)
ACROSS_MEASURED = 0.95

#: Pieces whose planes turn more than this at an edge they share meet at a
#: corner, which holds each of them in bending (degrees)
CORNER_ANGLE = 30.0

#: Distance within which an edge lies along a curve member or connection (m)
ALONG_TOLERANCE = 0.01

#: Faces or members named in a warning
SHOWN = 5


def coarse_mesh_warnings(
    domain_model: StructuralModel,
    converter: Any,
    modes_matter: bool,
) -> None:
    """Warn of faces and, where it matters, curve members of few elements.

    Runs on the mesh Gmsh has just made, before it is written.

    Args:
        domain_model: The model meshed, which takes the warnings.
        converter: The ``GmshGeometryConverter`` that built the geometry,
            for each member's Gmsh entities.
        modes_matter: True for a buckling or modal analysis or one with
            combinations analysed to second order: curve members are then
            counted too (``W-MSH-007``).
    """
    lookup = _NodeLookup()
    holding = _holding_segments(domain_model, converter)
    faces = _faces(domain_model, converter, lookup, holding)
    coarse = [
        face for face in faces if face["across"] < FEWEST_ELEMENTS * ACROSS_MEASURED
    ]
    if coarse:
        coarse.sort(key=lambda face: face["across"])
        shown = [
            f"{'+'.join(face['guids'][:3])}"
            f"{'+...' if len(face['guids']) > 3 else ''} "
            f"({face['across']:.1f} across {face['width']:.2f} m, "
            f"elements of {face['size']:.2f} m)"
            for face in coarse[:SHOWN]
        ]
        guids = sorted({guid for face in coarse for guid in face["guids"]})
        record_warning(
            domain_model,
            "W-MSH-006",
            f"{len(coarse)} face(s) of surface members have fewer than "
            f"{FEWEST_ELEMENTS} elements across: "
            + ", ".join(shown)
            + (", ..." if len(coarse) > SHOWN else "")
            + ". Their bending is too stiff; give them a smaller mesh size.",
            ifc_guids=guids,
        )
    if not modes_matter:
        return
    few = []
    for member in domain_model.members:
        if not isinstance(member, CurveMember):
            continue
        count = sum(
            len(tags)
            for curve in converter._member_curve_tags.get(member.id, [])
            for tags in gmsh.model.mesh.getElements(1, curve)[1]
        )
        if count < FEWEST_ELEMENTS:
            few.append((count, member))
    if few:
        few.sort(key=lambda item: item[0])
        record_warning(
            domain_model,
            "W-MSH-007",
            f"{len(few)} curve member(s) have fewer than {FEWEST_ELEMENTS} "
            "elements along them, too few for the buckling or vibration modes "
            "they bend in: "
            + ", ".join(
                f"{member.ifc_guid or member.id} ({count})"
                for count, member in few[:SHOWN]
            )
            + (", ..." if len(few) > SHOWN else "")
            + ". Give them a smaller mesh size.",
            ifc_guids=[m.ifc_guid for _, m in few if m.ifc_guid],
        )


class _NodeLookup:
    """Coordinates of the mesh nodes by their tags."""

    def __init__(self) -> None:
        tags, coords, _ = gmsh.model.mesh.getNodes()
        order = np.argsort(tags)
        self.tags = np.asarray(tags)[order]
        self.coords = np.asarray(coords).reshape(-1, 3)[order]

    def __call__(self, tags: Sequence[int]) -> np.ndarray:
        return self.coords[np.searchsorted(self.tags, np.asarray(tags))]


def _holding_segments(domain_model: StructuralModel, converter: Any) -> np.ndarray:
    """The straight lines along which something holds a plate: the curve
    members, and the curve connections that are supports or join a curve
    member (one that joins plates alone continues the plate), as an array of
    (start, end) rows."""
    segments = []
    for member in domain_model.members:
        if not isinstance(member, CurveMember):
            continue
        try:
            points = [
                np.asarray(p, dtype=float)
                for p in converter._convert_curve(member.geometry)
            ]
        except (TypeError, ValueError, KeyError, NotImplementedError):
            continue
        segments += list(zip(points[:-1], points[1:]))
    for connection in domain_model.connections:
        edge = getattr(connection, "edge", None)
        if edge is None:
            continue
        joins_a_beam = any(
            isinstance(domain_model.get_member(m), CurveMember)
            for m in connection.connected_members
        )
        if not (connection.has_stiffness_properties() or joins_a_beam):
            continue
        try:
            start, end = (np.asarray(p, dtype=float) for p in edge)
        except (TypeError, ValueError):
            continue
        segments.append((start, end))
    return np.array(segments, dtype=float).reshape(-1, 2, 3)


def _on_segments(points: np.ndarray, segments: np.ndarray) -> bool:
    """True when every point lies on one of the segments."""
    if not len(segments):
        return False
    start = segments[:, 0]
    along = segments[:, 1] - start
    length = np.einsum("ij,ij->i", along, along)
    length = np.where(length < 1e-18, np.inf, length)
    offset = points[:, None, :] - start[None, :, :]
    t = np.clip(np.einsum("psk,sk->ps", offset, along) / length, 0.0, 1.0)
    gaps = np.linalg.norm(offset - t[:, :, None] * along[None, :, :], axis=2)
    return bool(np.any(np.all(gaps < ALONG_TOLERANCE, axis=0)))


def _faces(
    domain_model: StructuralModel,
    converter: Any,
    lookup: _NodeLookup,
    holding: np.ndarray,
) -> List[Dict[str, Any]]:
    """Each face's width, element size and elements across."""
    pieces: Dict[int, Dict[str, Any]] = {}
    for member in domain_model.members:
        if not isinstance(member, SurfaceMember):
            continue
        for tag in converter._member_surface_tags.get(member.id, []):
            piece = pieces.get(tag) or _piece(tag, lookup)
            if piece is None:
                continue
            piece["guids"].append(member.ifc_guid or member.id)
            pieces[tag] = piece

    parent = {tag: tag for tag in pieces}

    def root(tag: int) -> int:
        while parent[tag] != tag:
            parent[tag] = parent[parent[tag]]
            tag = parent[tag]
        return tag

    by_edge: Dict[int, List[int]] = {}
    for tag, piece in pieces.items():
        for curve in piece["edges"]:
            by_edge.setdefault(curve, []).append(tag)
    corner = np.cos(np.radians(CORNER_ANGLE))
    for curve, tags in by_edge.items():
        if len(tags) < 2:
            continue
        nodes, coords, _ = gmsh.model.mesh.getNodes(1, curve, includeBoundary=True)
        if len(nodes) and _on_segments(np.asarray(coords).reshape(-1, 3), holding):
            continue
        for i, a in enumerate(tags):
            for b in tags[i + 1 :]:
                if abs(float(pieces[a]["normal"] @ pieces[b]["normal"])) >= corner:
                    parent[root(a)] = root(b)

    grouped: Dict[int, List[int]] = {}
    for tag in pieces:
        grouped.setdefault(root(tag), []).append(tag)
    faces = []
    for tags in grouped.values():
        points = np.vstack([pieces[t]["points"] for t in tags])
        lengths = np.concatenate([pieces[t]["lengths"] for t in tags])
        width = _width(points)
        if width is None or not len(lengths):
            continue
        size = float(np.mean(lengths))
        guids: List[str] = []
        for t in tags:
            guids += [g for g in pieces[t]["guids"] if g not in guids]
        faces.append(
            {"guids": guids, "width": width, "size": size, "across": width / size}
        )
    return faces


def _piece(tag: int, lookup: _NodeLookup) -> Optional[Dict[str, Any]]:
    """A surface entity's nodes, plane, edges and element edge lengths."""
    lengths = []
    used: List[np.ndarray] = []
    types, _, element_nodes = gmsh.model.mesh.getElements(2, tag)
    for element_type, nodes in zip(types, element_nodes):
        properties = gmsh.model.mesh.getElementProperties(element_type)
        per, corners = properties[3], properties[5]
        rows = np.asarray(nodes).reshape(-1, per)[:, :corners]
        used.append(rows.ravel())
        for i in range(corners):
            a = lookup(rows[:, i])
            b = lookup(rows[:, (i + 1) % corners])
            lengths.append(np.linalg.norm(a - b, axis=1))
    if not used:
        return None
    points = lookup(np.unique(np.concatenate(used)))
    if len(points) < 3:
        return None
    centred = points - points.mean(axis=0)
    normal = np.linalg.svd(centred, full_matrices=False)[2][2]
    edges = [
        abs(t)
        for dim, t in gmsh.model.getBoundary([(2, tag)], oriented=False)
        if dim == 1
    ]
    return {
        "points": points,
        "normal": normal,
        "edges": edges,
        "lengths": np.concatenate(lengths),
        "guids": [],
    }


def _width(points: np.ndarray) -> Optional[float]:
    """The narrowest width of the points' convex hull in their best plane.

    A face that is not convex (an L) is measured as its hull, wider than its
    arms, so a narrow arm is not warned of.
    """
    from scipy.spatial import ConvexHull

    try:
        from scipy.spatial import QhullError
    except ImportError:  # scipy before 1.11
        from scipy.spatial.qhull import QhullError

    centred = points - points.mean(axis=0)
    axes = np.linalg.svd(centred, full_matrices=False)[2]
    flat = centred @ axes[:2].T
    try:
        hull = flat[ConvexHull(flat).vertices]
    except (QhullError, ValueError):
        return None
    best = np.inf
    for i in range(len(hull)):
        edge = hull[(i + 1) % len(hull)] - hull[i]
        length = float(np.linalg.norm(edge))
        if length < 1e-12:
            continue
        normal = np.array([-edge[1], edge[0]]) / length
        best = min(best, float(np.max(np.abs((hull - hull[i]) @ normal))))
    return best if np.isfinite(best) else None
