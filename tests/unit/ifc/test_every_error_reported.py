"""Extraction reports every member, connection and load it cannot use (94g.45).

A house model stopped at the first of 37 refused walls, with 72 members without
a profile and 150 connections off their members behind it: one error per run.
"""

import os

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.api.structural_analysis import (  # noqa: E402
    extraction_error_entries,
)
from ifc_structural_mechanics.ifc.extractor import Extractor  # noqa: E402
from ifc_structural_mechanics.utils.error_handling import (  # noqa: E402
    ModelExtractionError,
    several_cannot_be_analysed,
)

IFC_DIR = os.path.join("examples", "analysis-models", "ifcFiles")
_FILES = []  # An entity is only valid while its file is alive


def _portal():
    model = ifcopenshell.open(os.path.join(IFC_DIR, "portal_01.ifc"))
    _FILES.append(model)
    return model


def _refused(model):
    with pytest.raises(ModelExtractionError) as error:
        Extractor(model).extract_model()
    return error.value


def test_every_member_that_cannot_be_analysed_is_reported():
    model = _portal()
    first, second, third = model.by_type("IfcStructuralCurveMember")
    first.Representation = None
    second.Representation = None
    third.PredefinedType = "CABLE"
    error = _refused(model)
    assert error.code == "E-IFC-012"
    assert len(error.errors) == 3
    assert {e.ifc_guids[0] for e in error.errors} == {
        first.GlobalId,
        second.GlobalId,
        third.GlobalId,
    }
    assert {first.GlobalId, second.GlobalId, third.GlobalId} <= set(error.ifc_guids)
    message = str(error)
    assert "3 entities cannot be analysed, under 2 code(s)" in message
    assert "[E-IFC-007]" in message and "CABLE" in message
    # Two of one code: the first's reason, the other by its GlobalId
    assert f"2 x [{error.errors[0].code}] Member {first.GlobalId}" in message
    assert f"Also 1 more: {second.GlobalId}." in message


def test_loads_are_reported_with_the_members():
    model = _portal()
    member = model.by_type("IfcStructuralCurveMember")[0]
    member.PredefinedType = "CABLE"
    action = model.by_type("IfcStructuralAction")[0]
    action.AppliedLoad = None
    error = _refused(model)
    assert error.code == "E-IFC-012"
    assert {e.ifc_guids[0] for e in error.errors} == {
        member.GlobalId,
        action.GlobalId,
    }


def test_a_load_alone_is_its_own_error():
    model = _portal()
    action = model.by_type("IfcStructuralAction")[0]
    action.AppliedLoad = None
    error = _refused(model)
    assert error.code != "E-IFC-012"
    assert error.errors == []
    assert error.ifc_guids[0] == action.GlobalId


def test_one_member_alone_is_its_own_error():
    model = _portal()
    member = model.by_type("IfcStructuralCurveMember")[0]
    member.PredefinedType = "CABLE"
    error = _refused(model)
    assert error.code == "E-IFC-007"
    assert error.errors == []


def test_the_same_error_twice_is_one():
    """A load in two load groups is refused twice."""
    error = ModelExtractionError("Load A cannot be analysed.", code="E-LOD-001")
    again = ModelExtractionError("Load A cannot be analysed.", code="E-LOD-001")
    assert several_cannot_be_analysed([error, again]) is error


def test_results_have_an_entry_for_each_code():
    errors = [
        ModelExtractionError(
            "Member A cannot be analysed.", code="E-SEC-001", ifc_guids=["A"]
        ),
        ModelExtractionError(
            "Member B cannot be analysed.", code="E-SEC-001", ifc_guids=["B"]
        ),
        ModelExtractionError(
            "Member C cannot be analysed.", code="E-IFC-007", ifc_guids=["C", "J"]
        ),
    ]
    entries = extraction_error_entries(several_cannot_be_analysed(errors))
    assert [(e["code"], e["ifc_guids"]) for e in entries] == [
        ("E-SEC-001", ["A", "B"]),
        ("E-IFC-007", ["C", "J"]),
    ]
    assert "and 1 more like it" in entries[0]["message"]
    assert "more like it" not in entries[1]["message"]
    single = extraction_error_entries(errors[2])
    assert [(e["code"], e["ifc_guids"]) for e in single] == [("E-IFC-007", ["C", "J"])]
