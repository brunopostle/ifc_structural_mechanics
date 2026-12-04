"""The mesh an analysis model asks for in BBIM_Meshing (45d).

On a real file, portal_01 (inches), with the property sets written by
``ifcopenshell.api`` as Bonsai writes them.
"""

import json
from pathlib import Path

import ifcopenshell
import ifcopenshell.api as api
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.ifc.mesh_settings import read_mesh_settings
from ifc_structural_mechanics.utils.error_handling import ModelExtractionError

PORTAL_01 = (
    Path(__file__).parents[3]
    / "examples"
    / "analysis-models"
    / "ifcFiles"
    / "portal_01.ifc"
)
INCH = 0.0254
BEAM = "3eXlZ8csrAvfIIXVwC_gVP"
COLUMN = "3jULd7ui93JOXl5trkpgTT"
SUPPORT = "3539fAVu96i8mFr0cgUqeI"


@pytest.fixture
def ifc():
    return ifcopenshell.open(str(PORTAL_01))


def _model(ifc):
    return ifc.by_type("IfcStructuralAnalysisModel")[0]


def _meshing(ifc, entity, **properties):
    pset = api.run("pset.add_pset", ifc, product=entity, name="BBIM_Meshing")
    api.run("pset.edit_pset", ifc, pset=pset, properties=properties)


def _length(ifc, value):
    return ifc.createIfcPositiveLengthMeasure(value)


def _group(ifc, items, size, model=None):
    """A group with a MeshSize (inches) at items, in ``model``."""
    group = api.run("group.add_group", ifc, name="Fine")
    api.run("group.assign_group", ifc, products=items, group=group)
    if model is not None:
        api.run("group.assign_group", ifc, products=[group], group=model)
    _meshing(ifc, group, MeshSize=_length(ifc, size))
    return group


def test_a_file_with_no_meshing_settings_gives_none(ifc):
    assert read_mesh_settings(ifc, _model(ifc), INCH) == ({}, [])


def test_the_analysis_models_size_and_order_in_metres(ifc):
    _meshing(ifc, _model(ifc), MeshSize=_length(ifc, 20.0), ElementOrder=1)
    settings, warnings = read_mesh_settings(ifc, _model(ifc), INCH)
    assert settings == {"mesh_size_m": pytest.approx(0.508), "element_order": 1}
    assert warnings == []


def test_a_groups_size_holds_at_its_items_and_the_smaller_wins(ifc):
    model = _model(ifc)
    _group(ifc, [ifc.by_guid(BEAM), ifc.by_guid(SUPPORT)], 5.0, model)
    _group(ifc, [ifc.by_guid(BEAM)], 2.0, model)
    settings, _ = read_mesh_settings(ifc, model, INCH)
    assert settings["local_mesh_sizes_m"] == {
        BEAM: pytest.approx(2.0 * INCH),
        SUPPORT: pytest.approx(5.0 * INCH),
    }


def test_a_group_of_another_model_is_that_models(ifc):
    other = api.run(
        "root.create_entity", ifc, ifc_class="IfcStructuralAnalysisModel", name="B"
    )
    _group(ifc, [ifc.by_guid(BEAM)], 2.0, other)
    assert read_mesh_settings(ifc, _model(ifc), INCH) == ({}, [])
    settings, _ = read_mesh_settings(ifc, other, INCH)
    assert list(settings["local_mesh_sizes_m"]) == [BEAM]


def test_a_group_of_no_model_is_said_and_not_used(ifc):
    group = _group(ifc, [ifc.by_guid(BEAM)], 2.0)
    settings, warnings = read_mesh_settings(ifc, _model(ifc), INCH)
    assert settings == {}
    assert [w["code"] for w in warnings] == ["W-MSH-004"]
    assert warnings[0]["ifc_guids"] == [group.GlobalId]


def test_a_file_with_no_analysis_model_takes_every_group(ifc):
    _group(ifc, [ifc.by_guid(COLUMN)], 2.0)
    settings, warnings = read_mesh_settings(ifc, None, INCH)
    assert list(settings["local_mesh_sizes_m"]) == [COLUMN]
    assert warnings == []


@pytest.mark.parametrize(
    "properties, said",
    [
        (lambda f: {"MeshSize": 0.5}, "IfcReal"),
        (lambda f: {"MeshSize": _length(f, 20.0), "ElementOrder": 3}, "IfcInteger"),
        (
            lambda f: {"MeshSize": _length(f, 20.0), "Algorithm": "Delaunay"},
            "Algorithm",
        ),
    ],
    ids=["size-not-a-length", "order-not-1-or-2", "unknown-property"],
)
def test_a_model_setting_that_cannot_be_read_stops(ifc, properties, said):
    _meshing(ifc, _model(ifc), **properties(ifc))
    with pytest.raises(ModelExtractionError, match=said) as raised:
        read_mesh_settings(ifc, _model(ifc), INCH)
    assert raised.value.code == "E-IFC-009"


def test_a_group_takes_no_element_order(ifc):
    group = _group(ifc, [ifc.by_guid(BEAM)], 2.0, _model(ifc))
    _meshing(ifc, group, ElementOrder=1)
    with pytest.raises(ModelExtractionError, match="one mesh has one order"):
        read_mesh_settings(ifc, _model(ifc), INCH)


def test_a_group_of_building_elements_has_no_mesh(ifc):
    wall = api.run("root.create_entity", ifc, ifc_class="IfcWall")
    _group(ifc, [ifc.by_guid(BEAM), wall], 2.0, _model(ifc))
    with pytest.raises(ModelExtractionError, match="IfcWall") as raised:
        read_mesh_settings(ifc, _model(ifc), INCH)
    assert wall.GlobalId in raised.value.ifc_guids


def _analyse(ifc, tmp_path, **options):
    path = tmp_path / "portal.ifc"
    ifc.write(str(path))
    result = analyze_ifc(str(path), str(tmp_path / "out"), **options)
    assert result["status"] == "success", result.get("errors")
    data = json.loads((tmp_path / "out" / "results.json").read_text())
    return result, data["run"]["settings"]


def test_the_file_meshes_the_analysis_and_the_command_line_wins(ifc, tmp_path):
    model = _model(ifc)
    _meshing(ifc, model, MeshSize=_length(ifc, 40.0), ElementOrder=1)
    _group(ifc, [ifc.by_guid(BEAM)], 10.0, model)

    _, settings = _analyse(ifc, tmp_path / "file")
    assert settings["mesh_size_m"] == pytest.approx(40.0 * INCH)
    assert settings["element_order"] == 1
    assert settings["local_mesh_sizes_m"] == {BEAM: pytest.approx(10.0 * INCH)}
    assert settings["mesh_from_file"] == {
        "mesh_size_m": pytest.approx(40.0 * INCH),
        "element_order": 1,
        "local_mesh_sizes_m": {BEAM: pytest.approx(10.0 * INCH)},
    }

    # The command line's size and order; the file's local size, now no finer
    # than the mesh around it, is left out with a warning
    result, settings = _analyse(
        ifc, tmp_path / "options", mesh_size=0.2, element_order=2
    )
    assert settings["mesh_size_m"] == 0.2
    assert settings["element_order"] == 2
    assert settings["mesh_from_file"] == {
        "local_mesh_sizes_m": {BEAM: pytest.approx(10.0 * INCH)}
    }
    assert "W-MSH-005" in [w["code"] for w in result["warnings"]]

    # A local size of the command line at the same member is used instead
    _, settings = _analyse(ifc, tmp_path / "local", local_mesh_sizes={BEAM: 0.1})
    assert settings["local_mesh_sizes_m"] == {BEAM: 0.1}
    assert "local_mesh_sizes_m" not in settings["mesh_from_file"]
