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

MODELS = Path(__file__).resolve().parents[3] / "examples" / "analysis-models"
SLAB = MODELS / "ifcFiles" / "slab_01.ifc"


@pytest.fixture(scope="module")
def slab_surfaces():
    return cfd_surfaces(Extractor(str(SLAB)).extract_model())


def test_the_domain_is_sized_by_the_height(slab_surfaces):
    points = np.concatenate([s.triangles.reshape(-1, 3) for s in slab_surfaces])
    lo, hi = points.min(0), points.max(0)
    domain = domain_for(slab_surfaces)
    h = domain.height
    assert h == pytest.approx(max(hi[2] - min(lo[2], 0.0), 1.0))
    assert domain.lower[0] == pytest.approx(lo[0] - 5 * h)
    assert domain.upper[0] == pytest.approx(hi[0] + 15 * h)
    assert domain.lower[1] == pytest.approx(lo[1] - 5 * h)
    assert domain.upper[1] == pytest.approx(hi[1] + 5 * h)
    assert domain.upper[2] - domain.lower[2] == pytest.approx(6 * h)
    assert domain.surface_cell == pytest.approx(h / 3 / 16)
    # The point in the air lies off every background cell face
    base = domain.background_cell
    for axis in range(3):
        offset = (domain.outside_point[axis] - domain.lower[axis]) / base
        assert abs(offset - round(offset)) > 0.01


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


def test_a_case_is_never_written_over(tmp_path, slab_surfaces):
    case = tmp_path / "case"
    case.mkdir()
    (case / "something").write_text("kept")
    with pytest.raises(WindLoadError) as error:
        write_case(case, slab_surfaces, WindSettings(), 0.0, 270.0)
    assert error.value.code == "E-WND-011"
    assert (case / "something").read_text() == "kept"


def test_the_record_changes_with_the_geometry_and_the_settings(tmp_path, slab_surfaces):
    from ifc_structural_mechanics.wind.case import case_record

    one = case_record(slab_surfaces, WindSettings(), 0.0, 270.0, "a", "G")
    assert one == case_record(slab_surfaces, WindSettings(), 0.0, 270.0, "a", "G")
    assert one != case_record(
        slab_surfaces, WindSettings(speed=20), 0.0, 270.0, "a", "G"
    )
    turned = cfd_surfaces(Extractor(str(SLAB)).extract_model(), 90.0)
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
