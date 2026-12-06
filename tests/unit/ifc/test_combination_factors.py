"""A load combination's factors read again, apart from LoadsExtractor (hhi).

``load_combination_factors()`` goes up from each load case to the combinations
above it; ``LoadsExtractor.extract_load_combinations()`` down from each
combination. They must agree on every way a file gives a factor, and a factor
read wrongly must show (``W-LOD-017``, ``load_conversion`` of a combination).
"""

import os
from types import SimpleNamespace

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.analysis.boundary_condition_handling import (  # noqa: E402
    combination_conversion,
)
from ifc_structural_mechanics.domain.load import (  # noqa: E402
    LoadCombination,
    LoadGroup,
)
from ifc_structural_mechanics.domain.structural_model import (  # noqa: E402
    StructuralModel,
)
from ifc_structural_mechanics.ifc.extractor import Extractor  # noqa: E402
from ifc_structural_mechanics.ifc.load_totals import (  # noqa: E402
    load_combination_factors,
)
from ifc_structural_mechanics.ifc.loads_extractor import LoadsExtractor  # noqa: E402

IFC_DIR = os.path.join("examples", "analysis-models", "ifcFiles")

# An entity is only valid while its file is alive
_FILES = []


def _open(name):
    model = ifcopenshell.open(os.path.join(IFC_DIR, f"{name}.ifc"))
    _FILES.append(model)
    return model


def _group(model, name):
    (group,) = [g for g in model.by_type("IfcStructuralLoadGroup") if g.Name == name]
    return group


def _case(model, name):
    (case,) = [c for c in model.by_type("IfcStructuralLoadCase") if c.Name == name]
    return case


def _assign(model, objects, group, factor=None):
    arguments = [ifcopenshell.guid.new(), None, None, None, objects, None, group]
    if factor is None:
        return model.create_entity("IfcRelAssignsToGroup", *arguments)
    return model.create_entity("IfcRelAssignsToGroupByFactor", *arguments, factor)


def _new_group(model, kind, coefficient=None):
    return model.create_entity(
        "IfcStructuralLoadGroup",
        GlobalId=ifcopenshell.guid.new(),
        PredefinedType=kind,
        ActionType="NOTDEFINED",
        ActionSource="NOTDEFINED",
        Coefficient=coefficient,
    )


def _both(ifc):
    """The extracted model, and each combination's factors both ways."""
    model = Extractor(ifc).extract_model()
    used = {c.id: dict(c.load_groups) for c in model.load_combinations}
    return model, used, load_combination_factors(ifc, model)


def _same(read, used):
    assert read.keys() == used.keys()
    for key in used:
        assert read[key] == pytest.approx(used[key]), key


def _codes(model):
    return [w["code"] for w in model.analysis_warnings]


class TestReadAgainAsTheExtractorReadsThem:
    def test_beam_01(self):
        model, used, read = _both(_open("beam_01"))
        _same(read, used)
        assert len(read) == 2
        assert "W-LOD-017" not in _codes(model)

    def test_building_02(self):
        """17 combinations, a negative factor, one filled without a factor."""
        model, used, read = _both(_open("building_02"))
        assert len(read) == 17
        _same(read, used)
        assert "W-LOD-017" not in _codes(model)

    def test_coefficient_of_the_combination(self):
        ifc = _open("beam_01")
        _group(ifc, "DCon2").Coefficient = 2.0
        model, used, read = _both(ifc)
        _same(read, used)
        assert sorted(read[_group(ifc, "DCon2").GlobalId].values()) == [3.0, 3.0]

    def test_case_assigned_twice_and_without_a_factor(self):
        ifc = _open("beam_01")
        dead = _case(ifc, "Dead")
        _assign(ifc, [dead], _group(ifc, "DCon1"), 0.25)
        _assign(ifc, [dead], _group(ifc, "DCon1"))
        model, used, read = _both(ifc)
        _same(read, used)
        assert read[_group(ifc, "DCon1").GlobalId] == {dead.GlobalId: 2.75}

    def test_nested_groups_rfem(self):
        """RFEM writes each term as a LOAD_GROUP with the factor as Coefficient."""
        ifc = _open("beam_01")
        live = _new_group(ifc, "LOAD_GROUP", 2.0)
        _assign(ifc, [_case(ifc, "Live")], live)
        outer = _new_group(ifc, "LOAD_GROUP", 0.5)
        _assign(ifc, [live], outer)
        _assign(ifc, [outer], _group(ifc, "DCon1"), 3.0)
        model, used, read = _both(ifc)
        _same(read, used)
        assert read[_group(ifc, "DCon1").GlobalId][_case(ifc, "Live").GlobalId] == (
            pytest.approx(3.0)
        )

    def test_ifc2x3_load_combination_group(self):
        ifc = ifcopenshell.file(schema="IFC2X3")
        _FILES.append(ifc)
        dead, live = _new_group(ifc, "LOAD_CASE"), _new_group(ifc, "LOAD_CASE")
        combination = _new_group(ifc, "LOAD_COMBINATION", 2.0)
        _assign(
            ifc, [dead], group_dead := _new_group(ifc, "LOAD_COMBINATION_GROUP", 1.35)
        )
        _assign(
            ifc, [live], group_live := _new_group(ifc, "LOAD_COMBINATION_GROUP", 1.5)
        )
        _assign(ifc, [group_dead, group_live], combination)
        extractor = LoadsExtractor(ifc)
        combinations = extractor.extract_load_combinations()
        model = SimpleNamespace(
            load_groups=extractor.extract_load_groups(),
            load_combinations=combinations,
        )
        read = load_combination_factors(ifc, model)
        assert read == {combination.GlobalId: {dead.GlobalId: 2.7, live.GlobalId: 3.0}}
        assert read[combination.GlobalId] == pytest.approx(combinations[0].load_groups)

    def test_a_load_case_grouped_by_another_is_not_passed_through(self):
        """The extractor stops at a load case, and so does the way up."""
        ifc = _open("beam_01")
        _assign(ifc, [_case(ifc, "Live")], _case(ifc, "Dead"), 4.0)
        model, used, read = _both(ifc)
        _same(read, used)


def test_a_factor_read_wrongly_is_warned_about(monkeypatch):
    made = LoadsExtractor.extract_load_combinations

    def wrong(self):
        combinations = made(self)
        for combination in combinations:
            if combination.name == "DCon2":
                case = sorted(combination.load_groups)[0]
                combination.load_groups[case] *= 2.0
        return combinations

    monkeypatch.setattr(LoadsExtractor, "extract_load_combinations", wrong)
    ifc = _open("beam_01")
    model, used, read = _both(ifc)
    found = [w for w in model.analysis_warnings if w["code"] == "W-LOD-017"]
    assert len(found) == 1
    assert "1 load combination(s)" in found[0]["message"]
    assert "DCon2" in found[0]["message"]
    assert _group(ifc, "DCon2").GlobalId in found[0]["ifc_guids"]


def _conversion_model(used, read, self_weight=False):
    """Two load cases, a step each: Dead 1 kN down and Live 2 kN down."""
    model = StructuralModel("m", "m")
    weight = {"dead": [0.0, 0.0, -9.80665], "live": [0.0, 0.0, 0.0]}
    for key, name, force in (("dead", "Dead", -1000.0), ("live", "Live", -2000.0)):
        model.add_load_group(LoadGroup(id=key, name=name, is_load_case=True))
        model.ifc_load_totals[key] = {
            "force_N": [0.0, 0.0, 0.0 if self_weight else force],
            "moment_Nm": [0.0, 0.0, 0.0],
            "scale_N": 0.0 if self_weight else abs(force),
            "point_force_N": 0.0,
            "not_counted": [],
            "self_weight_acceleration": weight[key] if self_weight else [0.0] * 3,
        }
    model.step_load_cases = ["dead", "live"]
    model.applied_action_totals = [
        [0.0, 0.0, 0.0 if self_weight else f, 0.0, 0.0, 0.0] for f in (-1000.0, -2000.0)
    ]
    if self_weight:
        model.ifc_member_masses = {"beam": 100.0}
        model.written_mass = {"by_gravity_kg": 100.0}
        model.step_self_weight = [
            {"gravity": weight[key], "user_weight": None, "nodal_N": [0.0] * 3}
            for key in ("dead", "live")
        ]
    combination = LoadCombination(id="c", name="ULS")
    for case, factor in used.items():
        combination.add_load_group(case, factor)
    model.ifc_combination_factors = {"c": read}
    return model, combination


NAMES = {"dead": "Dead", "live": "Live"}


def test_a_combination_whose_factors_agree_is_within_tolerance():
    factors = {"dead": 1.35, "live": 1.5}
    model, combination = _conversion_model(factors, factors)
    entry = combination_conversion(model, combination, NAMES)["load_conversion"]
    assert entry["within_tolerance"]
    assert entry["written_force_N"][2] == pytest.approx(-1350.0 - 3000.0)
    assert entry["factors"] == entry["ifc_factors"] == {"Dead": 1.35, "Live": 1.5}


def test_a_combination_with_a_wrong_factor_is_not():
    model, combination = _conversion_model(
        {"dead": 1.35, "live": 1.0}, {"dead": 1.35, "live": 1.5}
    )
    entry = combination_conversion(model, combination, NAMES)["load_conversion"]
    assert not entry["within_tolerance"]
    assert entry["difference_N"] == pytest.approx(1000.0)
    assert entry["ifc_factors"]["Live"] == 1.5


def test_a_factor_of_a_case_of_self_weight_alone_shows_in_its_weight():
    """Its actions are nothing, so only its weight tells the factor apart."""
    model, combination = _conversion_model(
        {"dead": 1.0}, {"dead": 1.35}, self_weight=True
    )
    found = combination_conversion(model, combination, NAMES)
    assert not found["load_conversion"]["within_tolerance"]
    weight = found["self_weight_conversion"]
    assert not weight["within_tolerance"]
    assert weight["written_weight_N"][2] == pytest.approx(-980.665)
    assert weight["ifc_weight_N"][2] == pytest.approx(-1.35 * 980.665)


def test_a_case_with_an_action_not_counted_leaves_the_loads_uncompared():
    factors = {"dead": 1.0, "live": 1.0}
    model, combination = _conversion_model(factors, factors)
    model.ifc_load_totals["live"]["not_counted"] = [("guid", "why")]
    assert "load_conversion" not in combination_conversion(model, combination, NAMES)


@pytest.mark.loads_differ
def test_a_wrong_factor_shows_in_results_json(tmp_path, monkeypatch):
    from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

    made = LoadsExtractor.extract_load_combinations

    def wrong(self):
        combinations = made(self)
        for combination in combinations:
            if combination.name == "DCon1":
                for case in combination.load_groups:
                    combination.load_groups[case] = 1.0
        return combinations

    monkeypatch.setattr(LoadsExtractor, "extract_load_combinations", wrong)
    path = os.path.join(IFC_DIR, "beam_01.ifc")
    result = analyze_ifc(path, str(tmp_path), mesh_size=0.5)
    assert result["status"] == "success"
    assert [w["code"] for w in result["warnings"]].count("W-LOD-017") == 1
    import json

    with open(tmp_path / "results.json") as handle:
        data = json.load(handle)
    combinations = data["global_reactions"]["by_load_combination"]
    wrong_one = combinations["DCon1"]
    assert not wrong_one["load_conversion"]["within_tolerance"]
    assert wrong_one["load_conversion"]["factors"] == {"Dead": 1.0}
    assert wrong_one["load_conversion"]["ifc_factors"] == {"Dead": 1.5}
    assert not wrong_one["self_weight_conversion"]["within_tolerance"]
    assert combinations["DCon2"]["load_conversion"]["within_tolerance"]
