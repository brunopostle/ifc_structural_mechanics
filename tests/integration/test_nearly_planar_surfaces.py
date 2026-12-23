"""Surface members whose corners are a micrometre out of plane are meshed.

Single-precision coordinates, as Blender keeps them, leave a quadrilateral out
of plane by up to a unit in the last place, half a micrometre at 6 m.
OpenCASCADE makes a plane through no corners further out than that, so 64 of
the 420 plates of a shell exported from Blender could not be meshed (E-MSH-001).
They get a surface filled through their outline instead; a member further out
of plane, by more than a millimetre as for a plain IfcFace, is E-MSH-009.
"""

import gmsh
import numpy as np
import pytest

from ifc_structural_mechanics.config.meshing_config import MeshingConfig
from ifc_structural_mechanics.domain.property import Material
from ifc_structural_mechanics.domain.structural_member import SurfaceMember
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from ifc_structural_mechanics.meshing.gmsh_geometry import GmshGeometryConverter
from ifc_structural_mechanics.utils.error_handling import MeshingError

MATERIAL = Material(
    id="m", name="Steel", elastic_modulus=200e9, poisson_ratio=0.3, density=7800
)

# A plate of that shell, its corners as the file gives them: 1 um out of plane.
BLENDER_PLATE = [
    [5.919998, 2.1337726, 3.460153],
    [6.5888844, 2.889857, 3.7629082],
    [6.411539, 2.9372737, 3.4537523],
    [5.7869864, 2.1693351, 3.2282867],
]


@pytest.fixture(autouse=True)
def gmsh_session():
    if gmsh.isInitialized():
        gmsh.finalize()
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    yield
    if gmsh.isInitialized():
        gmsh.finalize()


def _out_of_plane(corners) -> float:
    corners = np.asarray(corners, dtype=float)
    centre = corners.mean(axis=0)
    normal = np.linalg.svd(corners - centre)[2][-1]
    return float(np.abs((corners - centre) @ normal).max())


def _plane_surface_fails(corners) -> bool:
    """Whether OpenCASCADE refuses a plane through these corners."""
    points = [gmsh.model.occ.addPoint(*map(float, c)) for c in corners]
    lines = [
        gmsh.model.occ.addLine(points[i], points[(i + 1) % len(points)])
        for i in range(len(points))
    ]
    loop = gmsh.model.occ.addCurveLoop(lines)
    try:
        gmsh.model.occ.addPlaneSurface([loop])
    except Exception:
        return True
    finally:
        gmsh.model.occ.remove(gmsh.model.occ.getEntities(), recursive=True)
    return False


def _two_plates(nudge: float):
    """Two 1 m plates side by side in a sloping plane 6 m out, sharing an edge.

    The far corner of the second is moved ``nudge`` across the plane.
    """
    origin = np.array([6.0, 2.0, 3.0])
    u = np.array([1.0, 0.0, 0.0])
    v = np.array([0.0, 0.8, 0.6])
    normal = np.cross(u, v)

    def at(a, b):
        return origin + a * u + b * v

    first = [at(0, 0), at(1, 0), at(1, 1), at(0, 1)]
    second = [at(1, 0), at(2, 0), at(2, 1) + nudge * normal, at(1, 1)]
    return [c.tolist() for c in first], [c.tolist() for c in second]


def _model(*outlines, holes=()) -> StructuralModel:
    model = StructuralModel(id="model", name="Plates")
    for index, outline in enumerate(outlines):
        plate = SurfaceMember(
            id=f"plate{index}",
            geometry=outline,
            material=MATERIAL,
            thickness=0.01,
            ifc_guid=f"guid{index}",
        )
        if index == len(outlines) - 1:
            plate.holes = list(holes)
        model.add_member(plate)
    return model


def _convert(model) -> None:
    converter = GmshGeometryConverter(
        meshing_config=MeshingConfig(), domain_model=model
    )
    converter._we_initialized_gmsh = False
    converter.convert_model(model)


def test_the_blender_plate_is_meshed():
    assert _out_of_plane(BLENDER_PLATE) < 2e-6
    assert _plane_surface_fails(BLENDER_PLATE)
    _convert(_model(BLENDER_PLATE))
    gmsh.model.mesh.generate(2)
    (surface,) = gmsh.model.getEntities(2)
    corners = np.array(BLENDER_PLATE)
    area = 0.5 * np.linalg.norm(
        np.cross(corners[2] - corners[0], corners[3] - corners[1])
    )
    assert gmsh.model.occ.getMass(*surface) == pytest.approx(area, rel=1e-6)


def test_a_filled_plate_shares_nodes_with_its_neighbour():
    first, second = _two_plates(nudge=3e-6)
    assert not _plane_surface_fails(first)
    assert _plane_surface_fails(second)
    _convert(_model(first, second))
    gmsh.model.mesh.generate(2)
    tags, coordinates, _ = gmsh.model.mesh.getNodes()
    coordinates = coordinates.reshape(-1, 3)
    edge_start, edge_end = np.array(first[1]), np.array(first[2])
    along = (edge_end - edge_start) / np.linalg.norm(edge_end - edge_start)
    offset = coordinates - edge_start
    on_edge = np.linalg.norm(offset - np.outer(offset @ along, along), axis=1) < 1e-6
    shared = set(tags[on_edge].tolist())
    nodes = []
    for surface in gmsh.model.getEntities(2):
        _, _, connectivity = gmsh.model.mesh.getElements(*surface)
        nodes.append(set(np.concatenate(connectivity).tolist()) & shared)
    assert len(shared) > 2
    assert nodes[0] == nodes[1] == shared


def test_a_plate_out_of_plane_by_half_a_millimetre_is_meshed():
    first, second = _two_plates(nudge=2e-3)
    _convert(_model(first, second))
    gmsh.model.mesh.generate(2)
    assert len(gmsh.model.getEntities(2)) == 2


def test_a_plate_out_of_plane_by_two_millimetres_is_refused():
    first, second = _two_plates(nudge=8e-3)
    with pytest.raises(MeshingError) as raised:
        _convert(_model(first, second))
    assert raised.value.code == "E-MSH-009"
    assert raised.value.ifc_guids == ["guid1"]
    assert "2 mm from the plane" in str(raised.value)


def test_a_plate_with_an_opening_is_meshed():
    first, _ = _two_plates(nudge=0.0)
    corner = np.array(first[0])
    hole = [
        (corner + offset).tolist()
        for offset in (
            [0.25, 0.2, 0.15],
            [0.75, 0.2, 0.15],
            [0.75, 0.6, 0.45],
            [0.25, 0.6, 0.45],
        )
    ]
    _convert(_model(first, holes=[hole]))
    (surface,) = gmsh.model.getEntities(2)
    assert gmsh.model.occ.getMass(*surface) == pytest.approx(0.75, rel=1e-9)


def test_an_opening_in_a_plate_out_of_plane_is_refused():
    """OpenCASCADE crashed on it rather than raising (a segmentation fault)."""
    _, second = _two_plates(nudge=3e-6)
    corner = np.array(second[0])
    hole = [
        (corner + offset).tolist()
        for offset in (
            [0.25, 0.2, 0.15],
            [0.75, 0.2, 0.15],
            [0.75, 0.6, 0.45],
            [0.25, 0.6, 0.45],
        )
    ]
    with pytest.raises(MeshingError) as raised:
        _convert(_model(second, holes=[hole]))
    assert raised.value.code == "E-MSH-009"
    assert "openings" in str(raised.value)
