"""The OpenFOAM case of a wind direction, and directions from true north."""

import json
import os
from pathlib import Path

import ifcopenshell
import ifcopenshell.api.context
import ifcopenshell.api.root
import ifcopenshell.api.unit
import numpy as np
import pytest

from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import WindLoadError
from ifc_structural_mechanics.wind.case import (
    WindSettings,
    domain_for,
    model_direction,
    read_record,
    true_north,
    write_case,
)
from ifc_structural_mechanics.wind.geometry import cfd_surfaces
from tests.helpers import slab_off_the_ground

MODELS = Path(__file__).resolve().parents[3] / "examples" / "analysis-models"
SLAB = MODELS / "ifcFiles" / "slab_01.ifc"


@pytest.fixture(scope="module")
def raised_slab(tmp_path_factory):
    """slab_01 off the ground, which the CFD would leave out."""
    return slab_off_the_ground(SLAB, tmp_path_factory.mktemp("slab") / "slab.ifc")


@pytest.fixture(scope="module")
def slab_surfaces(raised_slab):
    return cfd_surfaces(Extractor(str(raised_slab)).extract_model())


def test_the_domain_is_sized_by_the_height(slab_surfaces):
    points = np.concatenate([s.triangles.reshape(-1, 3) for s in slab_surfaces])
    lo, hi = points.min(0), points.max(0)
    domain = domain_for(slab_surfaces)
    h = domain.height
    assert h == pytest.approx(max(hi[2] - min(lo[2], 0.0), 1.0))
    # A flat slab presents nothing to the wind: the least margins
    assert domain.frontal_area == 0.0
    assert domain.lower[0] == pytest.approx(lo[0] - 5 * h)
    assert domain.upper[0] >= hi[0] + 15 * h
    assert domain.lower[1] <= lo[1] - 5 * h
    assert domain.upper[1] >= hi[1] + 5 * h
    assert domain.upper[2] - domain.lower[2] == pytest.approx(6 * h)
    # Lower than half its width: the cells are H / 48, the background H / 3
    assert domain.length == pytest.approx(h)
    assert domain.surface_cell == pytest.approx(h / 48)
    assert domain.background_cell == pytest.approx(h / 3)
    assert domain.surface_level == 4


def _box(lx, ly, lz, turn=0.0):
    """The four walls and the roof of a box on the ground, as CFD surfaces."""
    from ifc_structural_mechanics.wind.geometry import CfdSurface, turn_about_z

    quads = [
        [(0, 0, 0), (lx, 0, 0), (lx, 0, lz), (0, 0, lz)],
        [(0, ly, 0), (lx, ly, 0), (lx, ly, lz), (0, ly, lz)],
        [(0, 0, 0), (0, ly, 0), (0, ly, lz), (0, 0, lz)],
        [(lx, 0, 0), (lx, ly, 0), (lx, ly, lz), (lx, 0, lz)],
        [(0, 0, lz), (lx, 0, lz), (lx, ly, lz), (0, ly, lz)],
    ]
    rotation = turn_about_z(turn)
    surfaces = []
    for i, quad in enumerate(quads):
        q = np.array(quad, dtype=float) @ rotation.T
        surfaces.append(
            CfdSurface(
                name=f"m{i}",
                ifc_guid=f"g{i}",
                load_transfer=False,
                origin=q[0],
                x=np.zeros(3),
                y=np.zeros(3),
                z=np.zeros(3),
                outline=[],
                triangles=np.array([[q[0], q[1], q[2]], [q[0], q[2], q[3]]]),
            )
        )
    return surfaces


def _check_grid(domain):
    """Whole background cells, and the point in the air off every cell face."""
    base = domain.background_cell
    for axis in range(3):
        extent = domain.upper[axis] - domain.lower[axis]
        assert extent == pytest.approx(domain.cells[axis] * base)
        offset = (domain.outside_point[axis] - domain.lower[axis]) / base
        # Off the faces of the background cells and of every refined cell
        fraction = offset * 2**domain.surface_level
        assert abs(fraction - round(fraction)) > 0.01


@pytest.mark.parametrize("turn", [0.0, 30.0, 45.0, 90.0, 135.0])
@pytest.mark.parametrize(
    "size",
    [(10.0, 100.0, 5.0), (10.0, 10.0, 100.0), (10.0, 20.0, 10.0), (3.0, 60.0, 40.0)],
    ids=["long-low", "tower", "box", "slab-block"],
)
def test_the_building_blocks_at_most_three_percent(size, turn):
    domain = domain_for(_box(*size, turn=turn))
    assert domain.blockage <= 0.03 + 1e-9
    # Never under the least margins
    h = domain.height
    assert domain.upper[2] - domain.lower[2] >= 6 * h - 1e-9
    _check_grid(domain)


def test_a_wide_building_widens_and_raises_the_domain():
    # 100 m across the wind and 5 m high: 11% in the least domain
    domain = domain_for(_box(10.0, 100.0, 5.0))
    assert domain.frontal_area == pytest.approx(500.0, rel=0.01)
    assert domain.blockage == pytest.approx(0.03, rel=0.05)
    assert domain.upper[2] - domain.lower[2] > 6 * 5.0 * 1.4
    assert domain.upper[1] - domain.lower[1] > (100.0 + 10 * 5.0) * 1.4


def test_the_frontal_area_is_the_union_seen_along_the_wind():
    from ifc_structural_mechanics.wind.case import frontal_area

    # Front and back walls overlap; the roof and the sides are edge-on
    assert frontal_area(_box(10.0, 20.0, 10.0)) == pytest.approx(200.0, rel=0.01)
    turned = frontal_area(_box(10.0, 20.0, 10.0, turn=45.0))
    assert turned == pytest.approx(30.0 / np.sqrt(2.0) * 10.0, rel=0.01)


def test_a_tower_has_its_cells_from_its_width():
    domain = domain_for(_box(10.0, 10.0, 100.0))
    assert domain.length == pytest.approx(20.0)
    # 24 cells across the narrowest face, not 5 as from the height
    assert 10.0 / domain.surface_cell == pytest.approx(24.0)
    # Background cells still near H / 3, halved more times to the surface
    assert domain.surface_level == 6
    assert domain.background_cell == pytest.approx(10.0 / 24.0 * 64)
    # The box round the building and its wake follows the width too
    assert domain.box_min[0] == pytest.approx(-20.0)
    assert domain.box_max[0] == pytest.approx(10.0 + 60.0)


def test_a_turned_tower_has_the_same_cells():
    cells = {
        round(domain_for(_box(10.0, 10.0, 100.0, turn=t)).surface_cell, 9)
        for t in (0.0, 20.0, 45.0)
    }
    assert len(cells) == 1


def test_a_free_standing_wall_is_sized_by_its_height():
    from ifc_structural_mechanics.wind.case import plan_width

    wall = _box(1e-3, 20.0, 3.0)[2:3]
    points = wall[0].triangles.reshape(-1, 3)
    assert plan_width(points, 3.0) is None
    domain = domain_for(wall)
    assert domain.length == pytest.approx(3.0)
    assert domain.frontal_area == pytest.approx(60.0, rel=0.01)


def test_a_case_is_every_template_filled_in(tmp_path, slab_surfaces):
    case = tmp_path / "case"
    settings = WindSettings(speed=30.0, roughness=0.3, iterations=250, processes=3)
    record = write_case(case, slab_surfaces, settings, 270.0, 0.0, "slab_01.ifc", "G")
    for name in (
        "Allrun",
        "0.orig/U",
        "0.orig/include/ABLConditions",
        "constant/turbulenceProperties",
        "constant/triSurface/building.stl",
        "constant/members.json",
        "system/buildingDomain",
        "system/snappyHexMeshDict",
        "wind_case.json",
    ):
        assert (case / name).is_file(), name
    for path in case.rglob("*"):
        if path.is_file():
            assert "@@" not in path.read_text(), path
    assert os.access(case / "Allrun", os.X_OK)
    abl = (case / "0.orig/include/ABLConditions").read_text()
    assert "Uref                 30;" in abl and "uniform 0.3;" in abl
    # k and epsilon at the inlet follow the speed
    assert "kStart               17.28;" in abl
    assert "endTime         250;" in (case / "system/controlDict").read_text()
    assert "numberOfSubdomains 3;" in (case / "system/decomposeParDict").read_text()
    assert "UInf            (30 0 0)" in (case / "system/buildingPressure").read_text()
    members = json.loads((case / "constant/members.json").read_text())
    assert [m["ifc_guid"] for m in members.values()] == [
        s.ifc_guid for s in slab_surfaces
    ]
    assert read_record(case) == record
    assert record["bearing"] == 270.0 and record["settings"]["processes"] == 3
    for key in ("characteristic_length", "blockage", "frontal_area", "surface_level"):
        assert key in record, key
    snappy = (case / "system/snappyHexMeshDict").read_text()
    assert "level (4 4);" in snappy and "levels ((1E15 2));" in snappy
    assert '"building.eMesh"; level 3;' in snappy


def test_refine_halves_only_the_surface_cells(tmp_path, slab_surfaces):
    usual = domain_for(slab_surfaces)
    finer = domain_for(slab_surfaces, refine=2)
    assert finer.surface_cell == pytest.approx(usual.surface_cell / 4)
    assert finer.background_cell == usual.background_cell
    assert finer.cells == usual.cells
    assert finer.box_level == usual.box_level
    assert finer.feature_level == usual.feature_level + 2
    case = tmp_path / "case"
    record = write_case(case, slab_surfaces, WindSettings(refine=2), 270.0, 0.0)
    assert record["surface_cell"] == pytest.approx(finer.surface_cell)
    snappy = (case / "system/snappyHexMeshDict").read_text()
    assert "level (6 6);" in snappy and "levels ((1E15 2));" in snappy
    assert '"building.eMesh"; level 5;' in snappy


def test_a_case_is_never_written_over(tmp_path, slab_surfaces):
    case = tmp_path / "case"
    case.mkdir()
    (case / "something").write_text("kept")
    with pytest.raises(WindLoadError) as error:
        write_case(case, slab_surfaces, WindSettings(), 0.0, 270.0)
    assert error.value.code == "E-WND-011"
    assert (case / "something").read_text() == "kept"


def test_the_record_changes_with_the_geometry_and_the_settings(
    tmp_path, slab_surfaces, raised_slab
):
    from ifc_structural_mechanics.wind.case import case_record

    one = case_record(slab_surfaces, WindSettings(), 0.0, 270.0, "a", "G")
    assert one == case_record(slab_surfaces, WindSettings(), 0.0, 270.0, "a", "G")
    assert one != case_record(
        slab_surfaces, WindSettings(speed=20), 0.0, 270.0, "a", "G"
    )
    turned = cfd_surfaces(Extractor(str(raised_slab)).extract_model(), 90.0)
    assert (
        one["geometry_sha256"]
        != case_record(turned, WindSettings(), 0.0, 270.0, "a", "G")["geometry_sha256"]
    )


@pytest.mark.parametrize(
    "north, bearing, blows",
    [
        (90.0, 0.0, 270.0),  # north wind blows to -y when north is +y
        (90.0, 270.0, 0.0),  # west wind blows to +x
        (90.0, 90.0, 180.0),
        (0.0, 0.0, 180.0),  # north along +x: a north wind blows to -x
        (60.0, 30.0, 210.0),
    ],
)
def test_bearings_become_model_directions(north, bearing, blows):
    assert model_direction(bearing, north) == pytest.approx(blows)


def _file_with_contexts(*norths):
    ifc = ifcopenshell.file(schema="IFC4")
    ifcopenshell.api.root.create_entity(ifc, ifc_class="IfcProject")
    for north in norths:
        context = ifcopenshell.api.context.add_context(ifc, context_type="Model")
        if north is not None:
            context.TrueNorth = ifc.createIfcDirection(north)
        ifcopenshell.api.context.add_context(
            ifc,
            context_type="Model",
            context_identifier="Body",
            target_view="MODEL_VIEW",
            parent=context,
        )
    return ifc


def test_true_north_is_y_when_the_file_gives_none():
    assert true_north(_file_with_contexts(None)) == 90.0


def test_true_north_from_the_model_context():
    assert true_north(_file_with_contexts((1.0, 1.0))) == pytest.approx(45.0)
    assert true_north(_file_with_contexts((1.0, 0.0, 0.0))) == pytest.approx(0.0)


def test_contexts_that_disagree_on_true_north_are_an_error():
    with pytest.raises(WindLoadError) as error:
        true_north(_file_with_contexts((1.0, 0.0), (0.0, 1.0)))
    assert error.value.code == "E-WND-012"


def test_a_case_from_before_refine_is_read_as_not_refined(tmp_path, slab_surfaces):
    case = tmp_path / "case"
    record = write_case(case, slab_surfaces, WindSettings(), 270.0, 0.0)
    old = json.loads((case / "wind_case.json").read_text())
    del old["settings"]["refine"]
    (case / "wind_case.json").write_text(json.dumps(old))
    assert read_record(case) == record
