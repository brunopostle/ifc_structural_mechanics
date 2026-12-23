"""The surfaces of an analysis model as CFD geometry.

The surface members and load-transfer surfaces are written as one solid of an
ASCII STL, so the CFD sees one surface and its cells need not follow the
members: a shell of hundreds of plates 80 mm wide meshes as one shell. The
surfaces are the members' mid-planes, of no thickness: snappyHexMesh keeps the
air connected to its location in the mesh, so a surface that no air reaches
gets no faces. Openings in the members (windows, doors) are closed in the STL,
as the codes take the envelope closed; the members keep them in
``members.json``, so the wind on an opening goes to the member round it.

``CfdSurface.to_json()`` keeps what the load mapping needs to share the CFD
pressures out among the members (``wind/mapping.py``): the GlobalId, the local
axes and the outline in those axes. Everything is turned about global z so that
the wind blows along +x. Locations and forces in a member's local axes are the
same in either frame. See ``docs/design/wind.md``.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence

import gmsh
import numpy as np

from ..domain.structural_member import LoadTransferSurface, SurfaceMember
from ..utils.error_handling import WindLoadError


@dataclass
class CfdSurface:
    """One member's surface, in the turned frame (wind along +x), metres.

    Attributes:
        name: Its key in ``members.json``, ``m<nnn>``.
        ifc_guid: The member's GlobalId.
        load_transfer: Whether it is a load-transfer surface.
        origin, x, y, z: The member's local axes.
        outline, holes: Its face in its local x and y, measured from origin.
        triangles: Triangles covering the outline, its holes closed, (n, 3, 3).
    """

    name: str
    ifc_guid: str
    load_transfer: bool
    origin: np.ndarray
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    outline: List[List[float]]
    holes: List[List[List[float]]] = field(default_factory=list)
    triangles: np.ndarray = field(default_factory=lambda: np.zeros((0, 3, 3)))

    def to_json(self) -> Dict[str, Any]:
        """What the load mapping reads back (``constant/members.json``)."""
        return {
            "ifc_guid": self.ifc_guid,
            "load_transfer": self.load_transfer,
            "origin": [float(v) for v in self.origin],
            "x": [float(v) for v in self.x],
            "y": [float(v) for v in self.y],
            "z": [float(v) for v in self.z],
            "outline": self.outline,
            "holes": self.holes,
        }


def turn_about_z(direction_deg: float) -> np.ndarray:
    """The rotation that makes wind blowing ``direction_deg`` blow along +x.

    The direction is the way the wind blows, anticlockwise from the model's
    +x, so the model is turned by minus that angle.
    """
    angle = np.radians(-direction_deg)
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def _triangulate(outline: Sequence, holes: Sequence) -> np.ndarray:
    """Triangles covering a plane outline less its holes, in global axes."""
    started = not gmsh.isInitialized()
    if started:
        gmsh.initialize()
        gmsh.option.setNumber("General.Terminal", 0)
    previous = gmsh.model.getCurrent() if not started else None
    gmsh.model.add("wind_face")
    try:
        occ = gmsh.model.occ

        def loop(corners):
            points = [occ.addPoint(*map(float, c)) for c in corners]
            lines = [
                occ.addLine(points[i], points[(i + 1) % len(points)])
                for i in range(len(points))
            ]
            return occ.addCurveLoop(lines)

        occ.addPlaneSurface([loop(outline)] + [loop(h) for h in holes])
        occ.synchronize()
        # One size larger than any face: the fewest triangles that fit it
        gmsh.option.setNumber("Mesh.MeshSizeMin", 1e6)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 1e6)
        gmsh.model.mesh.generate(2)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        xyz = dict(zip(tags, coords.reshape(-1, 3)))
        _, _, nodes = gmsh.model.mesh.getElements(2)
        triangles = np.array(
            [[xyz[n] for n in tri] for tri in nodes[0].reshape(-1, 3)], dtype=float
        )
    finally:
        gmsh.model.remove()
        if started:
            gmsh.finalize()
        elif previous:
            gmsh.model.setCurrent(previous)
    return triangles


def _local_2d(corners, origin, x_axis, y_axis) -> List[List[float]]:
    relative = np.asarray(corners, dtype=float) - origin
    return [[float(p @ x_axis), float(p @ y_axis)] for p in relative]


def cfd_surfaces(model: Any, direction_deg: float = 0.0) -> List[CfdSurface]:
    """The surface members and load-transfer surfaces of a model, for the CFD.

    Args:
        model: A ``StructuralModel`` from the ISM extractor.
        direction_deg: The way the wind blows, anticlockwise from the model's
            +x. The surfaces are turned so that it blows along +x.

    Raises:
        WindLoadError: ``E-WND-001`` when the model has no surface to load,
            ``E-WND-002`` for a surface whose local axes are not known.
    """
    turn = turn_about_z(direction_deg)
    members = [m for m in model.members if isinstance(m, SurfaceMember)]
    members += list(getattr(model, "load_transfer_surfaces", []))
    if not members:
        raise WindLoadError(
            "The analysis model has no surface members and no load-transfer "
            "surfaces. Wind acts on surfaces: model the cladding of a frame as "
            "load-transfer surfaces.",
            code="E-WND-001",
        )
    no_axes = [
        m.ifc_guid or m.id
        for m in members
        if m.origin is None or m.local_x is None or m.normal is None
    ]
    if no_axes:
        raise WindLoadError(
            f"{len(no_axes)} surfaces have no local axes, so their wind load "
            f"cannot be placed: {', '.join(no_axes[:5])}",
            code="E-WND-002",
            ifc_guids=no_axes,
        )
    surfaces = []
    for n, member in enumerate(members):
        origin = np.asarray(member.origin, dtype=float)
        x_axis = np.asarray(member.local_x, dtype=float)
        z_axis = np.asarray(member.normal, dtype=float)
        y_axis = np.cross(z_axis, x_axis)
        # Openings closed: the CFD sees the envelope shut (docs/design/wind.md)
        triangles = _triangulate(member.geometry, []) @ turn.T
        surfaces.append(
            CfdSurface(
                name=f"m{n:03d}",
                ifc_guid=member.ifc_guid,
                load_transfer=isinstance(member, LoadTransferSurface),
                origin=turn @ origin,
                x=turn @ x_axis,
                y=turn @ y_axis,
                z=turn @ z_axis,
                outline=_local_2d(member.geometry, origin, x_axis, y_axis),
                holes=[_local_2d(h, origin, x_axis, y_axis) for h in member.holes],
                triangles=triangles,
            )
        )
    return surfaces


def stl_text(surfaces: Sequence[CfdSurface], solid: str = "surfaces") -> str:
    """The surfaces as one solid of an ASCII STL."""
    lines = [f"solid {solid}"]
    for surface in surfaces:
        for a, b, c in surface.triangles:
            facet = np.cross(b - a, c - a)
            facet /= np.linalg.norm(facet)
            lines.append(f"  facet normal {facet[0]:.6g} {facet[1]:.6g} {facet[2]:.6g}")
            lines.append("    outer loop")
            for p in (a, b, c):
                lines.append(f"      vertex {p[0]:.6f} {p[1]:.6f} {p[2]:.6f}")
            lines.append("    endloop")
            lines.append("  endfacet")
    lines.append(f"endsolid {solid}")
    return "\n".join(lines) + "\n"
