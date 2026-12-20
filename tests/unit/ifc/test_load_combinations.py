"""Load combinations are read with the factor the file gives each load case.

A combination is an ``IfcStructuralLoadGroup`` of type ``LOAD_COMBINATION``;
the relations that fill it carry the factors. One that cannot be formed is
left out and reported, never read as something else.
"""

import os

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.ifc.extractor import Extractor  # noqa: E402
from ifc_structural_mechanics.ifc.loads_extractor import LoadsExtractor  # noqa: E402

IFC_DIR = os.path.join("examples", "analysis-models", "ifcFiles")

# An entity is only valid while its file is alive
_FILES = []


def _open(name):
    model = ifcopenshell.open(os.path.join(IFC_DIR, f"{name}.ifc"))
    _FILES.append(model)
    return model


def _extract(model):
    """Return ``{combination name: {case name: factor}}`` and the warnings."""
    domain_model = Extractor(model).extract_model()
    names = {
        case.GlobalId: case.Name for case in model.by_type("IfcStructuralLoadCase")
    }
    combinations = {
        combination.name: {
            names[group_id]: factor
            for group_id, factor in combination.load_groups.items()
        }
        for combination in domain_model.load_combinations
    }
    return combinations, [w["message"] for w in domain_model.analysis_warnings]


def _group(model, name):
    (group,) = [g for g in model.by_type("IfcStructuralLoadGroup") if g.Name == name]
    return group


def _assign(model, objects, group, factor=None):
    arguments = [ifcopenshell.guid.new(), None, None, None, objects, None, group]
    if factor is None:
        return model.create_entity("IfcRelAssignsToGroup", *arguments)
    return model.create_entity("IfcRelAssignsToGroupByFactor", *arguments, factor)


class TestExampleFiles:
    def test_beam_01(self):
        combinations, warnings = _extract(_open("beam_01"))
        assert combinations == {
            "DCon1": {"Dead": 1.5},
            "DCon2": {"Dead": 1.5, "Live": 1.5},
        }
        assert not [w for w in warnings if "no results" in w]

    def test_building_02(self):
        combinations, _ = _extract(_open("building_02"))
        assert len(combinations) == 17
        assert combinations["1.4D+1.6L"] == {
            "Dead": 1.4,
            "Extra_dead": 1.4,
            "Live": 1.6,
        }
        assert combinations["1.2(D+L-W)"] == {
            "Dead": 1.2,
            "Live": 1.2,
            "Extra_dead": 1.2,
            "WIND": -1.2,
        }
        # Filled by a relation without a factor
        assert combinations["FOUNDATIONS"] == {"Dead": 1.0, "Extra_dead": 1.0}


class TestSelfWeightOfALoadCase:
    """``SelfWeightCoefficients`` makes the members' weight part of the case."""

    def test_coefficients_are_kept_on_the_load_case(self):
        model = Extractor(_open("beam_01")).extract_model()
        by_name = {group.name: group for group in model.load_groups}
        assert by_name["Dead"].self_weight_coefficients == [0.0, 0.0, -1.0]
        assert by_name["Dead"].includes_self_weight

    def test_case_with_nothing_but_self_weight_is_a_load_case_of_the_model(self):
        """It has no loads, and it loads the structure all the same."""
        ifc = _open("beam_01")
        for action in list(ifc.by_type("IfcStructuralAction")):
            ifc.remove(action)
        model = Extractor(ifc).extract_model()
        (dead,) = [group for group in model.load_groups if group.name == "Dead"]
        assert dead.loads == []
        assert dead.has_actions

    def test_all_zero_coefficients_are_no_self_weight(self):
        model = Extractor(_open("beam_01")).extract_model()
        assert [g.name for g in model.load_groups if g.includes_self_weight] == ["Dead"]

    def test_nothing_is_said_about_it(self):
        """It is applied, so there is nothing to warn about."""
        _, warnings = _extract(_open("beam_01"))
        assert not [w for w in warnings if "weight" in w]


class TestFactors:
    def test_relation_without_a_factor_counts_once(self):
        model = _open("beam_01")
        combination = _group(model, "DCon1")
        for relation in model.by_type("IfcRelAssignsToGroupByFactor"):
            if relation.RelatingGroup == combination:
                model.remove(relation)
        _assign(model, [_group_case(model, "Dead")], combination)
        combinations, _ = _extract(model)
        assert combinations["DCon1"] == {"Dead": 1.0}

    def test_coefficient_of_the_combination_multiplies(self):
        model = _open("beam_01")
        _group(model, "DCon2").Coefficient = 2.0
        combinations, _ = _extract(model)
        assert combinations["DCon2"] == {"Dead": 3.0, "Live": 3.0}
        assert combinations["DCon1"] == {"Dead": 1.5}

    def test_case_assigned_twice_is_added(self):
        model = _open("beam_01")
        _assign(model, [_group_case(model, "Dead")], _group(model, "DCon1"), 0.25)
        combinations, _ = _extract(model)
        assert combinations["DCon1"] == {"Dead": 1.75}

    def test_negative_factor(self):
        model = _open("beam_01")
        _assign(model, [_group_case(model, "Live")], _group(model, "DCon1"), -1.0)
        combinations, _ = _extract(model)
        assert combinations["DCon1"] == {"Dead": 1.5, "Live": -1.0}


class TestPurpose:
    """The Purpose of a combination, its design situation (ISM issue 3)."""

    def test_purpose_is_read_as_written(self):
        model = _open("beam_01")
        _group(model, "DCon1").Purpose = "ULS-STR"
        _group(model, "DCon2").Purpose = "   "
        purposes = {
            c.name: c.purpose
            for c in Extractor(model).extract_model().load_combinations
        }
        assert purposes == {"DCon1": "ULS-STR", "DCon2": None}

    def test_no_purpose_is_none(self):
        combinations = Extractor(_open("beam_01")).extract_model().load_combinations
        assert [c.purpose for c in combinations] == [None, None]


class TestFactorGroups:
    """A load group of load cases in a combination stands for them (RFEM)."""

    def _factor_group(self, model, cases, coefficient, kind="LOAD_GROUP"):
        group = model.create_entity(
            "IfcStructuralLoadGroup",
            GlobalId=ifcopenshell.guid.new(),
            PredefinedType=kind,
            ActionType="NOTDEFINED",
            ActionSource="NOTDEFINED",
            Coefficient=coefficient,
        )
        _assign(model, cases, group)
        return group

    def test_coefficients_multiply(self):
        model = _open("beam_01")
        live = self._factor_group(model, [_group_case(model, "Live")], 2.0)
        outer = self._factor_group(model, [live], 0.5)
        _assign(model, [outer], _group(model, "DCon1"), 3.0)
        combinations, warnings = _extract(model)
        assert combinations["DCon1"] == {"Dead": 1.5, "Live": 3.0}
        assert not [w for w in warnings if "not a load case" in w]

    def test_ifc2x3_load_combination_group(self):
        """IFC2X3 has no IfcRelAssignsToGroupByFactor: the group gives the factor."""
        model = ifcopenshell.file(schema="IFC2X3")
        _FILES.append(model)

        def group(kind, coefficient=None):
            return model.create_entity(
                "IfcStructuralLoadGroup",
                GlobalId=ifcopenshell.guid.new(),
                PredefinedType=kind,
                ActionType="NOTDEFINED",
                ActionSource="NOTDEFINED",
                Coefficient=coefficient,
            )

        dead, live = group("LOAD_CASE"), group("LOAD_CASE")
        combination = group("LOAD_COMBINATION")
        _assign(model, [dead], group_dead := group("LOAD_COMBINATION_GROUP", 1.35))
        _assign(model, [live], group_live := group("LOAD_COMBINATION_GROUP", 1.5))
        _assign(model, [group_dead, group_live], combination)
        extractor = LoadsExtractor(model)
        (found,) = extractor.extract_load_combinations()
        assert found.load_groups == {dead.GlobalId: 1.35, live.GlobalId: 1.5}

    def test_group_without_a_coefficient_counts_once(self):
        model = _open("beam_01")
        live = self._factor_group(model, [_group_case(model, "Live")], None)
        _assign(model, [live], _group(model, "DCon1"))
        combinations, _ = _extract(model)
        assert combinations["DCon1"] == {"Dead": 1.5, "Live": 1.0}

    def test_group_of_a_case_and_an_action_is_not_formed(self):
        model = _open("beam_01")
        action = model.by_type("IfcStructuralAction")[0]
        mixed = self._factor_group(model, [_group_case(model, "Live"), action], 2.0)
        _assign(model, [mixed], _group(model, "DCon1"))
        combinations, warnings = _extract(model)
        assert "DCon1" not in combinations
        assert any(mixed.GlobalId in w and "not a load case" in w for w in warnings)


class TestWhatCannotBeFormed:
    def test_combination_of_nothing_is_left_out_and_reported(self):
        model = _open("beam_01")
        combination = _group(model, "DCon1")
        for relation in model.by_type("IfcRelAssignsToGroupByFactor"):
            if relation.RelatingGroup == combination:
                model.remove(relation)
        combinations, warnings = _extract(model)
        assert list(combinations) == ["DCon2"]
        (warning,) = [w for w in warnings if "name no load case" in w]
        assert "1 load combination(s) name no load case" in warning
        assert "DCon1" in warning

    def test_combination_of_a_load_group_is_left_out_and_reported(self):
        """Only load cases are solved, so only they can be added up."""
        model = _open("beam_01")
        plain_group = [
            g
            for g in model.by_type("IfcStructuralLoadGroup")
            if g.PredefinedType == "LOAD_GROUP" and g.Name == "Dead"
        ][0]
        _assign(model, [plain_group], _group(model, "DCon1"), 1.2)
        combinations, warnings = _extract(model)
        assert list(combinations) == ["DCon2"]
        (warning,) = [w for w in warnings if "not a load case" in w]
        assert "1 load combination(s) include something that is not a load" in warning
        assert "DCon1" in warning
        assert plain_group.GlobalId in warning

    def test_combination_of_a_combination_is_left_out_and_reported(self):
        model = _open("beam_01")
        _assign(model, [_group(model, "DCon1")], _group(model, "DCon2"), 1.0)
        combinations, warnings = _extract(model)
        assert list(combinations) == ["DCon1"]
        assert any("DCon2" in w and "not a load case" in w for w in warnings)


def _group_case(model, name):
    (case,) = [c for c in model.by_type("IfcStructuralLoadCase") if c.Name == name]
    return case


class TestCoefficientOfALoadCase:
    """A load case's own Coefficient is the factor of everything in it (r37)."""

    def test_it_is_kept_on_the_load_case(self):
        ifc = _open("beam_01")
        _group_case(ifc, "Dead").Coefficient = 1.35
        model = Extractor(ifc).extract_model()
        by_name = {group.name: group for group in model.load_groups}
        assert by_name["Dead"].coefficient == 1.35
        assert by_name["Live"].coefficient == 1.0

    def test_combination_factors_are_unchanged(self):
        """The case's results have it already; a warning says both apply."""
        ifc = _open("beam_01")
        dead = _group_case(ifc, "Dead")
        dead.Coefficient = 1.35
        combinations, warnings = _extract(ifc)
        assert combinations["DCon1"] == {"Dead": 1.5}
        (warning,) = [w for w in warnings if "Coefficient of its own" in w]
        assert warning.startswith("2 time(s)")
        assert dead.GlobalId in warning

    def test_no_warning_for_a_factor_of_one(self):
        ifc = _open("beam_01")
        _group_case(ifc, "Dead").Coefficient = 1.35
        for relation in ifc.by_type("IfcRelAssignsToGroupByFactor"):
            relation.Factor = 1.0
        _, warnings = _extract(ifc)
        assert not [w for w in warnings if "Coefficient of its own" in w]

    def test_load_group_of_loads_with_a_coefficient_is_an_error(self):
        """Its loads are among those of the load case, with no factor apart."""
        from ifc_structural_mechanics.utils.error_handling import (
            ModelExtractionError,
        )

        ifc = _open("beam_01")
        (group,) = [
            g
            for g in ifc.by_type("IfcStructuralLoadGroup")
            if g.PredefinedType == "LOAD_GROUP" and g.Name == "Dead"
        ]
        group.Coefficient = 1.35
        with pytest.raises(ModelExtractionError) as raised:
            Extractor(ifc).extract_model()
        assert raised.value.code == "E-LOD-010"
        assert group.GlobalId in str(raised.value)
