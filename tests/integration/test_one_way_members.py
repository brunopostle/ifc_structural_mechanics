"""TENSION_MEMBER and COMPRESSION_MEMBER: bars whose axial sign is checked (94g.47)."""

import json
import os
import re

import ifcopenshell
import numpy as np
import pytest

from ifc_structural_mechanics.analysis.slack_members import lemke
from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.report.structural import Results, report_text
from ifc_structural_mechanics.visualization.output_files import AnalysisOutput
from tests.helpers import PLANE_PIN, PLANE_ROLLER, plane_model, second_order

NODES = {"A": (0, 0), "B": (4, 0), "C": (4, 3), "D": (0, 3)}
BARS = [("A", "B"), ("B", "C"), ("C", "D"), ("A", "D"), ("A", "C")]


def _frame(tmp_path, kinds, loads, **options):
    """A pin-jointed square braced by AC; a push of P at C along +X puts
    5/4 P in the brace as tension and 3/4 P in the post BC as compression."""
    path = plane_model(
        str(tmp_path / "frame.ifc"),
        NODES,
        BARS,
        {"A": PLANE_PIN, "B": PLANE_ROLLER},
        loads,
        **options,
    )
    model = ifcopenshell.open(path)
    guids = {}
    for bar in model.by_type("IfcStructuralCurveMember"):
        guids[bar.Name] = bar.GlobalId
        bar.PredefinedType = kinds.get(bar.Name, "PIN_JOINED_MEMBER")
    model.write(path)
    return path, guids


def _analyze(tmp_path, path, **options):
    return analyze_ifc(path, str(tmp_path / "out"), mesh_size=1.0, **options)


BRACE = {"AC": "TENSION_MEMBER", "BC": "COMPRESSION_MEMBER"}


def test_members_with_the_sign_they_carry_are_analysed(tmp_path):
    path, guids = _frame(tmp_path, BRACE, {"C": (10e3, 0)})
    result = _analyze(tmp_path, path)
    assert result["status"] == "success", result["errors"]
    with open(tmp_path / "out" / "results.json") as file:
        members = {m["ifc_guid"]: m for m in json.load(file)["members"]}
    forces = {
        name: members[guids[name]]["by_load_case"]["Load"]["section_forces"]
        for name in ("AC", "BC")
    }
    assert forces["AC"]["max_tension_N"] == pytest.approx(12.5e3, rel=1e-3)
    assert forces["BC"]["max_compression_N"] == pytest.approx(7.5e3, rel=1e-3)


def test_a_member_with_no_force_is_not_refused(tmp_path):
    """AD has none, whichever sign the rounding gives it."""
    for kind in ("TENSION_MEMBER", "COMPRESSION_MEMBER"):
        path, _ = _frame(tmp_path, {"AD": kind}, {"C": (10e3, 0)})
        assert _analyze(tmp_path, path)["status"] == "success"


def test_every_member_with_the_wrong_sign_is_named(tmp_path):
    path, guids = _frame(tmp_path, BRACE, {"C": (-10e3, 0)})
    result = _analyze(tmp_path, path)
    assert result["status"] == "failed"
    (error,) = result["errors"]
    assert error["code"] == "E-RES-009"
    assert set(error["ifc_guids"]) == {guids["AC"], guids["BC"]}
    assert f"{guids['AC']}: compression up to 12.5 kN" in error["message"]
    assert f"{guids['BC']}: tension up to 7.5 kN" in error["message"]
    assert "load case 'Load'" in error["message"]
    assert not os.path.exists(tmp_path / "out" / "results.json")


def test_a_combination_that_reverses_the_force_is_refused(tmp_path):
    """The load case by itself is in order: only the combination is named."""
    path, guids = _frame(
        tmp_path,
        {"AC": "TENSION_MEMBER"},
        {"C": (10e3, 0)},
        combinations={"Pull": {"Load": -1.0}, "Push": {"Load": 1.5}},
    )
    (error,) = _analyze(tmp_path, path)["errors"]
    assert error["code"] == "E-RES-009"
    assert error["ifc_guids"] == [guids["AC"]]
    assert "combination 'Pull'" in error["message"]
    assert "Push" not in error["message"] and "load case" not in error["message"]


def test_a_load_case_wrong_only_by_itself_is_a_warning(tmp_path):
    path, guids = _frame(
        tmp_path,
        BRACE,
        {"C": (-10e3, 0)},
        combinations={"Push": {"Load": -1.0}},
    )
    result = _analyze(tmp_path, path)
    assert result["status"] == "success", result["errors"]
    (found,) = [w for w in result["warnings"] if w["code"] == "W-RES-008"]
    assert set(found["ifc_guids"]) == {guids["AC"], guids["BC"]}
    assert "load case 'Load'" in found["message"]
    assert "Push" not in found["message"]


def test_a_combination_analysed_to_second_order_is_checked(tmp_path):
    path, _ = _frame(
        tmp_path,
        {"AC": "TENSION_MEMBER"},
        {"C": (10e3, 0)},
        combinations={"Pull": {"Load": -1.0}},
    )
    second_order(path, "Pull")
    (error,) = _analyze(tmp_path, path)["errors"]
    assert error["code"] == "E-RES-009"
    assert "combination 'Pull'" in error["message"]


@pytest.mark.parametrize("push, status", [(10e3, "success"), (-10e3, "failed")])
def test_the_loads_of_a_buckling_analysis_are_checked(tmp_path, push, status):
    path, _ = _frame(tmp_path, BRACE, {"C": (push, 0)})
    result = _analyze(tmp_path, path, analysis_type="linear_buckling")
    assert result["status"] == status, result["errors"]
    assert [e["code"] for e in result["errors"]] == ["E-RES-009"] * (push < 0)
    if push < 0:
        # From the bars' stretch, a buckling step having no stresses, which
        # is a few per cent out near a hinged end
        message = result["errors"][0]["message"]
        brace = re.search(r"compression up to ([\d.]+) kN", message)
        post = re.search(r"tension up to ([\d.]+) kN", message)
        assert float(brace[1]) == pytest.approx(12.5, rel=0.04)
        assert float(post[1]) == pytest.approx(7.5, rel=0.04)


def test_a_modal_analysis_says_they_are_stiff_both_ways(tmp_path):
    path, guids = _frame(tmp_path, BRACE, {"C": (10e3, 0)}, density=7850.0)
    result = _analyze(tmp_path, path, analysis_type="modal")
    assert result["status"] == "success", result["errors"]
    (found,) = [w for w in result["warnings"] if w["code"] == "W-RES-007"]
    assert set(found["ifc_guids"]) == {guids["AC"], guids["BC"]}


def test_no_warning_without_such_members(tmp_path):
    path, _ = _frame(tmp_path, {}, {"C": (10e3, 0)}, density=7850.0)
    result = _analyze(tmp_path, path, analysis_type="modal")
    assert "W-RES-007" not in {w["code"] for w in result["warnings"]}


class TestSlackMembers:
    """The results with one-way members slack (94g.52), against the same frame
    with the slack ones deleted from the file."""

    NODES = {
        "A": (0, 0),
        "B": (4, 0),
        "C": (4, 3),
        "D": (0, 3),
        "E": (0, 6),
        "F": (4, 6),
    }
    FRAME = [("A", "D"), ("B", "C"), ("D", "C"), ("D", "E"), ("C", "F"), ("E", "F")]
    BRACES = [("A", "C"), ("B", "D"), ("D", "F"), ("C", "E")]
    LOADS = {"F": (10e3, -20e3), "E": (0, -20e3), "D": (5e3, 0)}
    CASES = {"Dead": ["PE"], "Push": ["PF", "PD"]}

    def analyze(self, tmp_path, braces, combinations=None, rigid=False, **options):
        kind = options.pop("kind", "TENSION_MEMBER")
        """The braced frame's results, and its bars' names by GlobalId."""
        tmp_path.mkdir(exist_ok=True)
        path = plane_model(
            str(tmp_path / "frame.ifc"),
            self.NODES,
            self.FRAME + braces,
            {"A": PLANE_PIN, "B": PLANE_PIN},
            self.LOADS,
            combinations=combinations,
            **{"cases": self.CASES, **options},
        )
        model = ifcopenshell.open(path)
        names = {}
        for bar in model.by_type("IfcStructuralCurveMember"):
            names[bar.GlobalId] = bar.Name
            brace = tuple(bar.Name) in braces
            bar.PredefinedType = kind if brace else "PIN_JOINED_MEMBER"
            if rigid and not brace:
                bar.PredefinedType = "RIGID_JOINED_MEMBER"
                for joint in bar.ConnectedBy:
                    joint.AppliedCondition = None
        model.write(path)
        result = analyze_ifc(path, str(tmp_path / "out"), mesh_size=0.5)
        assert result["status"] == "success", result["errors"]
        with open(tmp_path / "out" / "results.json") as file:
            return json.load(file), names

    @staticmethod
    def slack(data, names):
        return {
            entry["name"]: {names[m["ifc_guid"]] for m in entry["members"]}
            for entry in data["slack_members"]["sets"]
        }

    @staticmethod
    def compare(first, second, name, block="by_load_combination"):
        """Every member of the second has the forces and movement of the first."""
        (data, names), (other, other_names) = first, second
        own = {names[m["ifc_guid"]]: m for m in data["members"]}
        for member in other["members"]:
            expected = member[block][name]
            found = own[other_names[member["ifc_guid"]]][block][name]
            for key in ("max_tension_N", "max_compression_N"):
                assert found["section_forces"][key] == pytest.approx(
                    expected["section_forces"][key], rel=1e-4, abs=1.0
                )
            assert found["max_displacement_m"] == pytest.approx(
                expected["max_displacement_m"], rel=1e-3
            )

    @pytest.mark.parametrize("rigid", [False, True])
    def test_each_combination_has_its_own_slack_braces(self, tmp_path, rigid):
        combinations = {
            "Right": {"Push": 1.0, "Dead": 1.0},
            "Left": {"Push": -1.0, "Dead": 1.0},
        }
        whole = self.analyze(tmp_path / "all", self.BRACES, combinations, rigid)
        data, names = whole
        assert self.slack(data, names) == {
            "Right": {"BD", "CE"},
            "Left": {"AC", "DF"},
        }
        assert {c["analysis"] for c in data["load_combinations"]} == {"slack_members"}
        reactions = data["global_reactions"]["by_load_combination"]
        for name, slack in self.slack(data, names).items():
            taut = [b for b in self.BRACES if "".join(b) not in slack]
            alone = self.analyze(
                tmp_path / name, taut, {name: combinations[name]}, rigid
            )
            assert "slack_members" not in alone[0]
            self.compare(whole, alone, name)
            assert reactions[name]["imbalance_N"] < 0.1
            assert reactions[name]["moment_imbalance_Nm"] < 0.5

    def test_both_of_a_pair_may_be_in_compression(self, tmp_path):
        """Under a load on the columns alone both braces of a pair shorten.
        Without both the hinged frame is a mechanism; one slack is enough."""
        data, names = self.analyze(
            tmp_path,
            self.BRACES,
            {"Down": {"Down": 1.0}},
            cases={"Down": ["PF", "PE"], "Push": ["PD"]},
        )
        assert "AC" in self.slack(data, names)["Down"] or (
            "BD" in self.slack(data, names)["Down"]
        )
        for member in data["members"]:
            if names[member["ifc_guid"]] in {"AC", "BD", "DF", "CE"}:
                forces = member["by_load_combination"]["Down"]["section_forces"]
                assert forces["max_compression_N"] < 1.0

    def test_without_combinations_each_load_case_has_its_own(self, tmp_path):
        whole = self.analyze(tmp_path / "all", self.BRACES)
        data, names = whole
        slack = self.slack(data, names)["Push"]
        assert data["slack_members"]["of"] == "load_case"
        assert data["ifc_result_group"]["is_linear"] is False
        assert slack == {"BD", "CE"}
        taut = [b for b in self.BRACES if "".join(b) not in slack]
        alone = self.analyze(tmp_path / "taut", taut)
        self.compare(whole, alone, "Push", "by_load_case")

    def test_the_plot_and_the_report_have_them_slack(self, tmp_path):
        name = "Right"
        data, names = self.analyze(
            tmp_path, self.BRACES, {name: {"Push": 1.0, "Dead": 1.0}}
        )
        output = AnalysisOutput(str(tmp_path / "out"))
        moved = np.linalg.norm(output.displacement(combination=name), axis=1).max()
        largest = data["global_displacements"]["by_load_combination"][name]
        assert moved == pytest.approx(largest["max_displacement_m"], rel=0.02)
        summed = sum(
            np.array(output.displacement(case=case)) for case in ("Push", "Dead")
        )
        assert np.linalg.norm(summed, axis=1).max() < 0.95 * moved
        assert len(output.slack_members(combination=name)) == 2
        assert output.slack_members(case=name) == []
        for member, _, along in output.deflections("ux_m", combination=name):
            shape = member["deflected_shapes_by_combination"][name]
            assert list(along) == shape["ux_m"]
        text = report_text(Results(data, names))
        assert "### Slack members" in text
        assert "| BD" in text

    def test_struts_that_would_be_in_tension_come_off(self, tmp_path):
        """Braces that only push: the other one of each pair."""
        name = "Right"
        combination = {name: {"Push": 1.0, "Dead": 1.0}}
        kind = "COMPRESSION_MEMBER"
        whole = self.analyze(tmp_path / "all", self.BRACES, combination, kind=kind)
        slack = self.slack(*whole)[name]
        assert {"AC", "DF"} <= slack
        bearing = [b for b in self.BRACES if "".join(b) not in slack]
        alone = self.analyze(tmp_path / "bearing", bearing, combination, kind=kind)
        self.compare(whole, alone, name)

    def test_a_slack_strap_hangs_from_its_upper_end(self, tmp_path):
        """Its weight along it, 0.01 m2 x 3 m x 7850 x g, stays in tension."""
        path = plane_model(
            str(tmp_path / "frame.ifc"),
            self.NODES,
            self.FRAME + self.BRACES,
            {"A": PLANE_PIN, "B": PLANE_PIN},
            self.LOADS,
            density=7850.0,
        )
        model = ifcopenshell.open(path)
        names = {}
        for bar in model.by_type("IfcStructuralCurveMember"):
            names[bar.GlobalId] = bar.Name
            brace = tuple(bar.Name) in self.BRACES
            bar.PredefinedType = "TENSION_MEMBER" if brace else "PIN_JOINED_MEMBER"
        model.by_type("IfcStructuralLoadCase")[0].SelfWeightCoefficients = (0, 0, -1)
        model.write(path)
        result = _analyze(tmp_path, path)
        assert result["status"] == "success", result["errors"]
        with open(tmp_path / "out" / "results.json") as file:
            data = json.load(file)
        assert "BD" in self.slack(data, names)["Load"]
        (strap,) = [m for m in data["members"] if names[m["ifc_guid"]] == "BD"]
        forces = strap["by_load_case"]["Load"]["section_forces"]
        weight = 0.01 * 3.0 * 7850.0 * 9.80665
        assert forces["max_tension_N"] == pytest.approx(weight, rel=2e-3)
        assert forces["max_compression_N"] < 0.01 * weight
        reactions = data["global_reactions"]["by_load_case"]["Load"]
        assert reactions["imbalance_N"] < 1.0


class TestLemke:
    def test_it_solves_what_has_a_solution(self):
        rng = np.random.default_rng(1)
        for size in (1, 3, 8, 30):
            for _ in range(20):
                # Singular, as when some members are statically determinate
                half = rng.normal(size=(size, max(1, size - 1)))
                matrix = half @ half.T
                # One for which there is a solution
                constant = rng.uniform(size=size) - matrix @ rng.uniform(size=size)
                z = lemke(matrix, constant)
                assert z is not None
                w = matrix @ z + constant
                scale = np.abs(constant).max()
                assert z.min() >= 0.0 and w.min() > -1e-6 * scale
                assert abs(z @ w) < 1e-6 * scale * max(1.0, np.abs(z).max())

    def test_none_where_nothing_resists(self):
        assert lemke(np.zeros((1, 1)), np.array([-1.0])) is None
        assert lemke(np.diag([1.0, 0.0]), np.array([1.0, -1.0])) is None

    def test_nothing_to_do(self):
        assert not lemke(np.eye(2), np.array([1.0, 0.0])).any()
