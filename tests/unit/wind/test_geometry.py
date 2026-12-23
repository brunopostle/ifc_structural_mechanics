"""The analysis model's surfaces as CFD geometry (wind/geometry.py, 4co.2)."""

from pathlib import Path

import numpy as np
import pytest

from ifc_structural_mechanics.domain.structural_member import (
    LoadTransferSurface,
    SurfaceMember,
)
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import MeshingError, WindLoadError
from ifc_structural_mechanics.wind.geometry import (
    _triangulate,
    cfd_surfaces,
    on_the_ground,
    stl_text,
    turn_about_z,
)
from tests.helpers import slab_off_the_ground

MODELS = Path(__file__).resolve().parents[3] / "examples" / "analysis-models"
SLAB = MODELS / "ifcFiles" / "slab_01.ifc"
BUILDING = MODELS / "ifcFiles" / "building_01.ifc"
# A plate of examples/blender/sliver_shell.ifc, 1 um out of plane (gxp)
BLENDER_PLATE = [
    [5.919998, 2.1337726, 3.460153],
    [6.5888844, 2.889857, 3.7629082],
    [6.411539, 2.9372737, 3.4537523],
    [5.7869864, 2.1693351, 3.2282867],
]


def _area(triangles: np.ndarray) -> float:
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    return float(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum())


def test_a_slab_is_one_patch_of_its_own_area(tmp_path):
    model = Extractor(
        str(slab_off_the_ground(SLAB, tmp_path / "s.ifc"))
    ).extract_model()
    (surface,) = cfd_surfaces(model)
    assert surface.name == "m000"
    assert surface.ifc_guid == model.members[0].ifc_guid
    assert _area(surface.triangles) == pytest.approx(15.0)
    assert surface.outline == [[0, 0], [5, 0], [5, 3], [0, 3]]
    assert surface.to_json()["z"] == [0.0, 0.0, 1.0]


def test_the_wind_is_turned_to_blow_along_x(tmp_path):
    model = Extractor(
        str(slab_off_the_ground(SLAB, tmp_path / "s.ifc"))
    ).extract_model()
    (surface,) = cfd_surfaces(model, direction_deg=90)
    # Wind blowing along +y: the model turns by -90 degrees, so its +y is +x
    assert surface.x == pytest.approx([0, -1, 0], abs=1e-12)
    assert turn_about_z(90) @ np.array([0, 1, 0]) == pytest.approx([1, 0, 0])
    assert surface.triangles[..., 1].min() == pytest.approx(-5.0)
    # The outline in local axes does not turn
    assert surface.outline == [[0, 0], [5, 0], [5, 3], [0, 3]]


def _wall_with_a_window_and_cladding() -> StructuralModel:
    model = StructuralModel("wall")
    wall = SurfaceMember(
        "wall",
        [[0, 0, 0], [4, 0, 0], [4, 0, 3], [0, 0, 3]],
        None,
        None,
        allow_none_props=True,
        ifc_guid="wall",
    )
    wall.holes = [[[1, 0, 1], [2, 0, 1], [2, 0, 2], [1, 0, 2]]]
    wall.origin, wall.local_x, wall.normal = [0, 0, 0], [1, 0, 0], [0, -1, 0]
    model.add_member(wall)
    cladding = LoadTransferSurface(
        "cladding", [[0, 5, 0], [4, 5, 0], [4, 5, 3], [0, 5, 3]], ifc_guid="cladding"
    )
    cladding.origin, cladding.local_x, cladding.normal = [0, 5, 0], [1, 0, 0], [0, 1, 0]
    model.add_load_transfer_surface(cladding)
    return model


def test_openings_are_closed_for_the_cfd_and_load_transfer_surfaces_are_in():
    # The CFD sees the envelope shut; the member keeps its opening for the map
    wall, cladding = cfd_surfaces(_wall_with_a_window_and_cladding())
    assert _area(wall.triangles) == pytest.approx(12.0)
    assert wall.holes == [[[1, 1], [2, 1], [2, 2], [1, 2]]]
    assert not wall.load_transfer
    assert cladding.load_transfer and _area(cladding.triangles) == pytest.approx(12)
    # local y = z x x
    assert wall.y == pytest.approx([0, 0, 1])


def test_a_surface_with_no_axes_is_an_error():
    model = _wall_with_a_window_and_cladding()
    model.members[0].normal = None
    with pytest.raises(WindLoadError) as error:
        cfd_surfaces(model)
    assert error.value.code == "E-WND-002"
    assert error.value.ifc_guids == ["wall"]


def test_building_01_patches_cover_its_surfaces():
    model = Extractor(str(BUILDING)).extract_model()
    surfaces = cfd_surfaces(model)
    members = [m for m in model.members if isinstance(m, SurfaceMember)]
    assert len(surfaces) == len(members) + len(model.load_transfer_surfaces) > 1
    assert [s.name for s in surfaces] == [f"m{n:03d}" for n in range(len(surfaces))]


def test_stl_is_one_solid_of_every_surface():
    surfaces = cfd_surfaces(_wall_with_a_window_and_cladding())
    text = stl_text(surfaces)
    assert text.startswith("solid surfaces\n")
    assert text.rstrip().endswith("endsolid surfaces")
    assert text.count("solid ") == 2  # solid and endsolid
    triangles = sum(len(s.triangles) for s in surfaces)
    assert text.count("facet normal") == text.count("endfacet") == triangles


def test_a_model_with_no_surface_is_an_error():
    with pytest.raises(WindLoadError) as error:
        cfd_surfaces(StructuralModel("empty"))
    assert error.value.code == "E-WND-001"


def test_a_plate_a_micrometre_out_of_plane_is_triangulated():
    """OpenCASCADE made no plane through it, as for the mesh (gxp)."""
    corners = np.array(BLENDER_PLATE)
    area = 0.5 * np.linalg.norm(
        np.cross(corners[2] - corners[0], corners[3] - corners[1])
    )
    assert _area(_triangulate(BLENDER_PLATE, [])) == pytest.approx(area, rel=1e-6)


def test_a_plate_out_of_plane_by_two_millimetres_is_an_error():
    plate = [[0, 0, 0], [1, 0, 0], [1, 1, 0.008], [0, 1, 0]]
    with pytest.raises(MeshingError) as raised:
        _triangulate(plate, [], "Surface member p", "guid")
    assert raised.value.code == "E-MSH-009"
    assert raised.value.ifc_guids == ["guid"]


def test_a_slab_on_the_ground_is_left_out_of_the_cfd():
    """It lies in the CFD domain's floor: no air under it (W-WND-003)."""
    model = _wall_with_a_window_and_cladding()
    floor = SurfaceMember(
        "floor",
        [[0, 0, 0], [4, 0, 0], [4, 5, 0], [0, 5, 0]],
        None,
        None,
        allow_none_props=True,
        ifc_guid="floor",
    )
    floor.origin, floor.local_x, floor.normal = [0, 0, 0], [1, 0, 0], [0, 0, 1]
    model.add_member(floor)
    assert [m.ifc_guid for m in on_the_ground(model)] == ["floor"]
    assert [s.ifc_guid for s in cfd_surfaces(model)] == ["wall", "cladding"]


def test_a_model_all_on_the_ground_is_an_error():
    with pytest.raises(WindLoadError) as error:
        cfd_surfaces(Extractor(str(SLAB)).extract_model())
    assert error.value.code == "E-WND-001"
    assert "on the ground" in str(error.value)
