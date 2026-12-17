"""A file with several analysis models: one is chosen, with its own loads (cw6).

Two cantilevers side by side, each its own ``IfcStructuralAnalysisModel``
with a load case of its own. Each analysed alone gives what the same
cantilever gives in a file of its own.
"""

import json
import os

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
element = pytest.importorskip("ifcopenshell.util.element")

from click.testing import CliRunner  # noqa: E402

from ifc_structural_mechanics.api.structural_analysis import (  # noqa: E402
    analysis_models,
    analyze_ifc,
)
from ifc_structural_mechanics.cli.commands import cli  # noqa: E402
from ifc_structural_mechanics.ifc.extractor import Extractor  # noqa: E402
from ifc_structural_mechanics.utils.error_handling import (  # noqa: E402
    ModelExtractionError,
)
from tests.helpers import PLANE_FIXED, plane_model  # noqa: E402

FIRST, SECOND = 1000.0, 3000.0

# An entity is only valid while its file is alive
_FILES = []


def _two_models(tmp_path, loaded_by=True, name="two.ifc") -> str:
    """Cantilevers AB (model First, case Load) and CD (model Second, case
    Other). With ``loaded_by`` False neither model lists its load cases."""
    path = plane_model(
        str(tmp_path / name),
        nodes={"A": (0, 0, 0), "B": (2, 0, 0), "C": (0, 3, 0), "D": (2, 3, 0)},
        members=[("A", "B"), ("C", "D")],
        supports={"A": PLANE_FIXED, "C": PLANE_FIXED},
        loads={"B": (0.0, -FIRST), "D": (0.0, -SECOND)},
        hinged=False,
        cases={"Other": ["PD"]},
    )
    model = ifcopenshell.open(path)
    (first,) = model.by_type("IfcStructuralAnalysisModel")
    first.Name = "First"
    second = element.copy(model, first)
    second.Name = "Second"
    (rel,) = first.IsGroupedBy
    moved = [o for o in rel.RelatedObjects if o.Name in ("C", "D", "CD")]
    rel.RelatedObjects = [o for o in rel.RelatedObjects if o not in moved]
    model.create_entity(
        "IfcRelAssignsToGroup",
        ifcopenshell.guid.new(),
        RelatedObjects=moved,
        RelatingGroup=second,
    )
    cases = {c.Name: c for c in model.by_type("IfcStructuralLoadCase")}
    first.LoadedBy = [cases["Load"]] if loaded_by else None
    second.LoadedBy = [cases["Other"]] if loaded_by else None
    model.write(path)
    return path


def _one_model(tmp_path, load) -> str:
    return plane_model(
        str(tmp_path / "one.ifc"),
        nodes={"A": (0, 0, 0), "B": (2, 0, 0)},
        members=[("A", "B")],
        supports={"A": PLANE_FIXED},
        loads={"B": (0.0, -load)},
        hinged=False,
    )


def _extract(path, analysis_model):
    ifc = ifcopenshell.open(path)
    _FILES.append(ifc)
    return Extractor(ifc).extract_model(analysis_model=analysis_model)


def _members(model):
    return sorted(m.ifc_guid for m in model.members)


class TestChoosingAModel:
    def test_several_and_none_chosen_is_an_error_listing_them(self, tmp_path):
        with pytest.raises(ModelExtractionError) as raised:
            _extract(_two_models(tmp_path), None)
        assert raised.value.code == "E-IFC-008"
        assert "First" in str(raised.value) and "Second" in str(raised.value)

    def test_by_name_and_by_globalid(self, tmp_path):
        path = _two_models(tmp_path)
        ifc = ifcopenshell.open(path)
        second = [
            m for m in ifc.by_type("IfcStructuralAnalysisModel") if m.Name == "Second"
        ][0]
        by_name = _extract(path, "Second")
        by_id = _extract(path, second.GlobalId)
        assert by_name.id == by_id.id == second.GlobalId
        assert [m.id for m in by_name.members] == [m.id for m in by_id.members]
        assert len(by_name.members) == 1

    def test_a_name_the_file_does_not_have(self, tmp_path):
        with pytest.raises(ModelExtractionError) as raised:
            _extract(_two_models(tmp_path), "Third")
        assert raised.value.code == "E-IFC-008"
        assert "'Third'" in str(raised.value)

    def test_one_model_needs_no_choice(self, tmp_path):
        model = _extract(_one_model(tmp_path, FIRST), None)
        assert [g.name for g in model.load_groups] == ["Load"]


def _codes(model, code):
    return [w for w in model.analysis_warnings if w["code"] == code]


class TestItemsInNoModel:
    """An item no model groups is left out, and said so (W-IFC-009); an item
    of another model is that model's, and is not reported."""

    def test_items_of_another_model_are_not_reported(self, tmp_path):
        assert not _codes(_extract(_two_models(tmp_path), "First"), "W-IFC-009")

    def test_a_member_in_no_model_is_left_out_with_a_warning(self, tmp_path):
        path = _one_model(tmp_path, FIRST)
        ifc = ifcopenshell.open(path)
        (rel,) = ifc.by_type("IfcStructuralAnalysisModel")[0].IsGroupedBy
        (member,) = ifc.by_type("IfcStructuralCurveMember")
        (support,) = [
            c for c in ifc.by_type("IfcStructuralPointConnection") if c.Name == "A"
        ]
        # A second member beside the first, taken out of the model as Bonsai
        # leaves a member deactivated while testing
        spare = element.copy(ifc, member)
        assert spare not in rel.RelatedObjects
        ifc.write(path)

        model = _extract(path, None)
        assert _members(model) == [member.GlobalId]
        (found,) = _codes(model, "W-IFC-009")
        assert found["ifc_guids"] == [spare.GlobalId]
        assert spare.GlobalId in found["message"]

        # A support in no model is left out too, and named with it
        rel.RelatedObjects = [o for o in rel.RelatedObjects if o != support]
        ifc.write(path)
        (found,) = _codes(_extract(path, None), "W-IFC-009")
        assert set(found["ifc_guids"]) == {spare.GlobalId, support.GlobalId}


class TestLoadsOfTheModel:
    @pytest.mark.parametrize("loaded_by", [True, False])
    def test_only_its_load_cases(self, tmp_path, loaded_by):
        """From LoadedBy, or where it is empty, from the items loaded."""
        path = _two_models(tmp_path, loaded_by)
        first, second = _extract(path, "First"), _extract(path, "Second")
        assert [g.name for g in first.load_groups] == ["Load"]
        assert [g.name for g in second.load_groups] == ["Other"]
        assert not [w for w in first.analysis_warnings if w["code"] == "W-LOD-002"]

    def test_a_load_on_an_item_of_another_model_is_an_error(self, tmp_path):
        path = _two_models(tmp_path)
        ifc = ifcopenshell.open(path)
        cases = {c.Name: c for c in ifc.by_type("IfcStructuralLoadCase")}
        (action,) = [a for a in ifc.by_type("IfcStructuralAction") if a.Name == "PD"]
        (rel,) = [r for r in action.HasAssignments if r.RelatingGroup.Name == "Other"]
        rel.RelatingGroup = cases["Load"]
        ifc.write(path)
        with pytest.raises(ModelExtractionError) as raised:
            _extract(path, "First")
        assert raised.value.code == "E-LOD-011"
        assert action.GlobalId in str(raised.value)
        assert action.GlobalId in raised.value.ifc_guids


class TestAnalysedAlone:
    def test_as_in_a_file_of_its_own(self, tmp_path):
        two = _two_models(tmp_path, loaded_by=False)
        results = {}
        for name, path, model in (
            ("first", two, "First"),
            ("second", two, "Second"),
            ("own", _one_model(tmp_path, SECOND), None),
        ):
            output_dir = str(tmp_path / name)
            result = analyze_ifc(
                ifc_path=path,
                output_dir=output_dir,
                mesh_size=0.5,
                analysis_model=model,
            )
            assert result["status"] == "success", result.get("errors")
            with open(os.path.join(output_dir, "results.json")) as fh:
                results[name] = json.load(fh)
        second, own = results["second"], results["own"]
        assert second["load_cases"] == ["Other"]
        assert results["first"]["load_cases"] == ["Load"]
        assert second["run"]["settings"]["analysis_model"] == "Second"
        assert "analysis_model" not in own["run"]["settings"]
        assert second["global_displacements"]["envelope"]["max_tz_m"] == (
            pytest.approx(own["global_displacements"]["envelope"]["max_tz_m"])
        )
        assert results["first"]["global_displacements"]["envelope"]["max_tz_m"] == (
            pytest.approx(
                FIRST / SECOND * own["global_displacements"]["envelope"]["max_tz_m"]
            )
        )


class TestEachModel:
    """With several models and none chosen, each is analysed by itself, as
    every load case is when none is chosen."""

    def test_the_command_analyses_each_into_a_directory_of_its_own(self, tmp_path):
        two = _two_models(tmp_path, loaded_by=False)
        out = tmp_path / "out"
        run = CliRunner().invoke(
            cli,
            ["analyze", two, "--output", str(out), "--mesh-size", "0.5", "-j"],
        )
        assert run.exit_code == 0, run.output
        summary = json.loads(run.stdout)
        assert summary["status"] == "success"
        assert [m["name"] for m in summary["analysis_models"]] == [
            "First",
            "Second",
        ]
        cases = {}
        for name in ("First", "Second"):
            with open(out / name / "results.json") as fh:
                results = json.load(fh)
            cases[name] = results["load_cases"]
            assert results["run"]["settings"]["analysis_model"] == (
                results["model"]["id"]
            )
        assert cases == {"First": ["Load"], "Second": ["Other"]}
        assert not (out / "results.json").exists()

    def test_one_that_cannot_be_extracted_leaves_the_others(self, tmp_path):
        path = _two_models(tmp_path)
        ifc = ifcopenshell.open(path)
        first, second = ifc.by_type("IfcStructuralAnalysisModel")
        other = [c for c in ifc.by_type("IfcStructuralLoadCase") if c.Name == "Other"]
        first.LoadedBy = list(first.LoadedBy) + other  # a load on CD, not First's
        ifc.write(path)
        out = tmp_path / "out"
        run = CliRunner().invoke(
            cli, ["analyze", path, "--output", str(out), "--mesh-size", "0.5", "-j"]
        )
        assert run.exit_code == 1, run.output
        summary = json.loads(run.stdout)
        first_run, second_run = summary["analysis_models"]
        assert first_run["status"] == "failed"
        assert first_run["errors"][0]["code"] == "E-LOD-011"
        assert second_run["status"] == "success"
        assert (out / "Second" / "results.json").exists()

    def test_directories_by_name_else_globalid(self, tmp_path):
        path = _two_models(tmp_path)
        ifc = ifcopenshell.open(path)
        first, second = ifc.by_type("IfcStructuralAnalysisModel")
        first.Name = "Frame A/B"
        ifc.write(path)
        assert [m["directory"] for m in analysis_models(path)] == [
            "Frame_A_B",
            "Second",
        ]
        second.Name = "Frame A:B"
        ifc.write(path)
        assert [m["directory"] for m in analysis_models(path)] == [
            first.GlobalId,
            second.GlobalId,
        ]
        first.Name = None
        second.Name = "Second"
        ifc.write(path)
        assert [m["directory"] for m in analysis_models(path)] == [
            first.GlobalId,
            "Second",
        ]


def _without_a_model(path) -> str:
    """The file with its analysis model and the relations to it taken out."""
    ifc = ifcopenshell.open(path)
    (analysis_model,) = ifc.by_type("IfcStructuralAnalysisModel")
    for rel in ifc.get_inverse(analysis_model):
        ifc.remove(rel)
    ifc.remove(analysis_model)
    out = path.replace(".ifc", "_no_model.ifc")
    ifc.write(out)
    return out


class TestNoAnalysisModel:
    """Every structural item of the file is analysed, with W-IFC-010."""

    def test_the_items_of_the_file_with_a_warning(self, tmp_path):
        path = _one_model(tmp_path, FIRST)
        with_model = _extract(path, None)
        without = _extract(_without_a_model(path), None)
        assert _members(without) == _members(with_model)
        assert sorted(c.ifc_guid for c in without.connections) == sorted(
            c.ifc_guid for c in with_model.connections
        )
        assert [g.name for g in without.load_groups] == ["Load"]
        (found,) = _codes(without, "W-IFC-010")
        assert "no structural analysis model" in found["message"]
        assert not _codes(with_model, "W-IFC-010")

    def test_analysed_as_with_one(self, tmp_path):
        path = _one_model(tmp_path, FIRST)
        tips = {}
        for name, source in (("with", path), ("without", _without_a_model(path))):
            output_dir = str(tmp_path / name)
            result = analyze_ifc(ifc_path=source, output_dir=output_dir, mesh_size=0.5)
            assert result["status"] == "success", result.get("errors")
            with open(os.path.join(output_dir, "results.json")) as fh:
                data = json.load(fh)
            tips[name] = data["global_displacements"]["envelope"]
            codes = [w["code"] for w in result["warnings"]]
            assert ("W-IFC-010" in codes) == (name == "without")
        assert tips["without"] == pytest.approx(tips["with"])
