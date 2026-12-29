"""MEMBRANE_ELEMENT surface members: a thin shell in their place (94g.48)."""

import json
import os

import ifcopenshell
import ifcopenshell.guid
import numpy as np
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.ifc.extractor import Extractor, extraction_findings
from ifc_structural_mechanics.utils.error_handling import ModelExtractionError
from ifc_structural_mechanics.visualization.output_files import AnalysisOutput
from tests.helpers import second_order

STRUCTURE = "examples/analysis-models/ifcFiles/structure_01.ifc"


def _model(kind="MEMBRANE_ELEMENT", weight=(0.0, -1.0, -1.0), alone=True):
    """structure_01, whose wall is at x = 5 in the yz plane, 4 m long and 3 m
    high, held along its foot; the wall alone, or under its slab."""
    model = ifcopenshell.open(STRUCTURE)
    wall = _wall(model)
    wall.PredefinedType = kind
    (case,) = model.by_type("IfcStructuralLoadCase")
    case.SelfWeightCoefficients = weight
    if alone:
        kept = {wall.Name, "Connection_01", "Connection_02"}
        for relation in model.by_type("IfcRelConnectsStructuralMember"):
            if relation.RelatingStructuralMember != wall:
                model.remove(relation)
        for item in model.by_type("IfcStructuralItem"):
            if item.Name not in kept:
                model.remove(item)
    return model


def _wall(model):
    (wall,) = [
        m for m in model.by_type("IfcStructuralSurfaceMember") if m.Name == "Wall_01"
    ]
    return wall


def _load(model, item, activity, load, **values):
    """An action of the file's load case on a structural item."""
    applied = model.create_entity(load, **values)
    action = model.create_entity(
        activity,
        GlobalId=ifcopenshell.guid.new(),
        AppliedLoad=applied,
        GlobalOrLocal="GLOBAL_COORDS",
        PredefinedType="CONST",
    )
    model.create_entity(
        "IfcRelConnectsStructuralActivity",
        GlobalId=ifcopenshell.guid.new(),
        RelatingElement=item,
        RelatedStructuralActivity=action,
    )
    model.create_entity(
        "IfcRelAssignsToGroup",
        GlobalId=ifcopenshell.guid.new(),
        RelatedObjects=[action],
        RelatingGroup=model.by_type("IfcStructuralLoadCase")[0],
    )
    return action


def _run(model, directory, **kwargs):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "model.ifc")
    model.write(path)
    kwargs.setdefault("mesh_size", 0.5)
    result = analyze_ifc(path, os.path.join(directory, "out"), **kwargs)
    assert result["status"] == "success", result["errors"]
    with open(os.path.join(directory, "out", "results.json")) as file:
        return result, json.load(file)


def _wall_results(model, data):
    guid = _wall(model).GlobalId
    (entry,) = [m for m in data["members"] if m["ifc_guid"] == guid]
    return entry


@pytest.fixture(scope="module")
def alone(tmp_path_factory):
    """The wall alone, racked by its weight, as a shell and as a membrane."""
    runs = {}
    for kind in ("SHELL", "MEMBRANE_ELEMENT"):
        directory = str(tmp_path_factory.mktemp(kind))
        model = _model(kind)
        result, data = _run(model, directory)
        runs[kind] = result, data, _wall_results(model, data), directory
    return runs


class TestInItsPlane:
    def test_it_is_as_stiff_as_the_shell(self, alone):
        shell, membrane = (
            alone[k][2]["surface_fields"]["Dead"] for k in ("SHELL", "MEMBRANE_ELEMENT")
        )
        for key in ("uy_m", "uz_m", "nx_N_per_m", "ny_N_per_m", "nxy_N_per_m"):
            size = np.abs(shell[key]).max()
            assert size > 0
            assert np.allclose(membrane[key], shell[key], rtol=0, atol=0.01 * size), key

    def test_its_mass_and_stress_are_its_own(self, alone):
        (_, shell, own, _), (_, thin, membrane, directory) = alone.values()
        name = "max_von_mises_Pa"
        stress = membrane["by_load_case"]["Dead"][name]
        assert stress == pytest.approx(own["by_load_case"]["Dead"][name], rel=0.02)
        for key in ("fy_N", "fz_N"):
            assert thin["global_reactions"]["by_load_case"]["Dead"][
                key
            ] == pytest.approx(
                shell["global_reactions"]["by_load_case"]["Dead"][key], rel=1e-4
            )
        drawn = AnalysisOutput(os.path.join(directory, "out")).von_mises("Dead")
        assert drawn.max() == pytest.approx(stress, rel=1e-4)

    def test_it_says_what_it_is(self, alone):
        assert "section_model" not in alone["SHELL"][2]
        assert alone["MEMBRANE_ELEMENT"][2]["section_model"] == "membrane"
        for result, *_ in alone.values():
            assert "W-RES-009" not in {w["code"] for w in result["warnings"]}


def test_a_slab_on_it(tmp_path):
    model = _model(weight=(0.0, 0.0, -1.0), alone=False)
    result, data = _run(model, str(tmp_path))
    total = data["global_reactions"]["by_load_case"]["Dead"]
    assert total["imbalance_N"] < 1e-3 * total["fz_N"]
    assert "W-RES-009" not in {w["code"] for w in result["warnings"]}


def test_a_material_with_its_own_shear_modulus(tmp_path):
    """Timber: a tenth of the shear modulus racks as a shell of it does."""
    moved = []
    for kind in ("SHELL", "MEMBRANE_ELEMENT"):
        model = _model(kind)
        (properties,) = [
            p
            for p in model.by_type("IfcMaterialProperties")
            if "YoungModulus" in {v.Name for v in p.Properties}
        ]
        (young,) = [v for v in properties.Properties if v.Name == "YoungModulus"]
        shear = model.create_entity(
            "IfcPropertySingleValue",
            "ShearModulus",
            None,
            model.create_entity(
                "IfcModulusOfElasticityMeasure", young.NominalValue.wrappedValue / 24
            ),
        )
        properties.Properties = [*properties.Properties, shear]
        _, data = _run(model, str(tmp_path / kind))
        fields = _wall_results(model, data)["surface_fields"]["Dead"]
        moved.append(np.abs(fields["uy_m"]).max())
        with open(tmp_path / kind / "out" / "analysis.inp") as file:
            assert ("_SH_MB" in file.read()) is (kind == "MEMBRANE_ELEMENT")
    assert moved[1] == pytest.approx(moved[0], rel=0.01)


def test_linear_elements(tmp_path):
    model = _model()
    _, data = _run(model, str(tmp_path), element_order=1)
    assert _wall_results(model, data)["section_model"] == "membrane"


class TestLoadAcross:
    def _refused(self, model, *guids):
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-LOD-019"
        assert error.value.ifc_guids == [_wall(model).GlobalId, *guids]
        assert [f["code"] for f in extraction_findings(model)] == ["E-LOD-019"]

    def test_wind_on_it(self):
        model = _model()
        action = _load(
            model,
            _wall(model),
            "IfcStructuralSurfaceAction",
            "IfcStructuralLoadPlanarForce",
            PlanarForceX=500.0,
        )
        self._refused(model, action.GlobalId)

    def test_a_load_in_its_plane_is_taken(self):
        model = _model()
        _load(
            model,
            _wall(model),
            "IfcStructuralSurfaceAction",
            "IfcStructuralLoadPlanarForce",
            PlanarForceY=500.0,
        )
        Extractor(model).extract_model()

    def test_its_own_weight(self):
        self._refused(_model(weight=(0.3, 0.0, -1.0)))

    def test_a_temperature_difference(self):
        model = _model()
        action = _load(
            model,
            _wall(model),
            "IfcStructuralSurfaceAction",
            "IfcStructuralLoadTemperature",
            DeltaTConstant=0.0,
            DeltaTY=0.0,
            DeltaTZ=10.0,
        )
        for material in model.by_type("IfcMaterial"):
            pset = model.create_entity(
                "IfcPropertySingleValue",
                "ThermalExpansionCoefficient",
                None,
                model.create_entity("IfcThermalExpansionCoefficientMeasure", 1.2e-5),
            )
            model.create_entity(
                "IfcMaterialProperties",
                Name="Pset_MaterialThermal",
                Properties=[pset],
                Material=material,
            )
        self._refused(model, action.GlobalId)

    def test_an_edge_that_nothing_holds_is_a_warning(self, tmp_path):
        model = _model()
        (top,) = [
            c
            for c in model.by_type("IfcStructuralCurveConnection")
            if c.Name == "Connection_02"
        ]
        _load(
            model,
            top,
            "IfcStructuralCurveAction",
            "IfcStructuralLoadLinearForce",
            LinearForceX=100.0,
        )
        result, _ = _run(model, str(tmp_path))
        (found,) = [w for w in result["warnings"] if w["code"] == "W-RES-009"]
        assert found["ifc_guids"] == [_wall(model).GlobalId]


class TestOtherAnalyses:
    @pytest.mark.parametrize("kind", ["modal", "linear_buckling"])
    def test_modes_are_refused(self, tmp_path, kind):
        path = str(tmp_path / "model.ifc")
        _model().write(path)
        with pytest.raises(ModelExtractionError) as error:
            analyze_ifc(path, str(tmp_path / "out"), analysis_type=kind)
        assert error.value.code == "E-IFC-007"

    def test_second_order_is_refused(self, tmp_path):
        path = str(tmp_path / "model.ifc")
        model = _model()
        combination = model.create_entity(
            "IfcStructuralLoadGroup",
            GlobalId=ifcopenshell.guid.new(),
            Name="ULS",
            PredefinedType="LOAD_COMBINATION",
            ActionType="NOTDEFINED",
            ActionSource="NOTDEFINED",
        )
        model.create_entity(
            "IfcRelAssignsToGroup",
            GlobalId=ifcopenshell.guid.new(),
            RelatedObjects=model.by_type("IfcStructuralLoadCase"),
            RelatingGroup=combination,
        )
        model.write(path)
        second_order(path, "ULS")
        with pytest.raises(ModelExtractionError) as error:
            analyze_ifc(path, str(tmp_path / "out"))
        assert error.value.code == "E-IFC-007"

    def test_gravity_across_it(self, tmp_path):
        """A flat roof as a membrane, with --gravity in place of its case."""
        model = _model(weight=None, alone=False)
        (slab,) = [
            m
            for m in model.by_type("IfcStructuralSurfaceMember")
            if m.Name == "Slab_01"
        ]
        slab.PredefinedType = "MEMBRANE_ELEMENT"
        path = str(tmp_path / "model.ifc")
        model.write(path)
        with pytest.raises(ModelExtractionError) as error:
            analyze_ifc(path, str(tmp_path / "out"), gravity=True)
        assert error.value.code == "E-LOD-019"
        assert error.value.ifc_guids == [slab.GlobalId]
