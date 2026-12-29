"""TENSION_MEMBER and COMPRESSION_MEMBER: bars whose axial sign is checked (94g.47)."""

import json
import os
import re

import ifcopenshell
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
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
