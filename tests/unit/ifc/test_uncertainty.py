"""Pset_Uncertainty of what an analysis read (94g.50)."""

import os

import ifcopenshell
import ifcopenshell.api.pset
import pytest

from ifc_structural_mechanics.ifc.uncertainty import stated_uncertainty

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..")
BEAM_01 = os.path.join(ROOT, "examples", "analysis-models", "ifcFiles", "beam_01.ifc")

MODEL = "16GlpLAhr6UgLoZdff86vk"
MEMBER = "0ae5fB0sH3BQbUobwBTsv2"
SUPPORT = "3WO_dPG_D85e93$T8UVZYm"
ACTION = "0xBLt4MbjFCBD87EF6Ghl8"


def mark(ifc, guid, **properties):
    entity = ifc.by_guid(guid)
    pset = ifcopenshell.api.pset.add_pset(ifc, product=entity, name="Pset_Uncertainty")
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=properties)


def load_case_of(ifc, guid):
    """The load case (or load group) that groups the action."""
    action = ifc.by_guid(guid)
    for rel in action.HasAssignments:
        if rel.is_a("IfcRelAssignsToGroup"):
            return rel.RelatingGroup.GlobalId
    raise AssertionError("the action is in no load group")


@pytest.fixture
def ifc():
    ifc = ifcopenshell.open(BEAM_01)
    mark(
        ifc,
        MEMBER,
        UncertaintyBasis="ASSESSMENT",
        UncertaintyDescription="Joist size from the span tables",
        LinearUncertainty=25.0,
    )
    mark(ifc, SUPPORT, UncertaintyBasis="ESTIMATE")
    mark(ifc, ACTION, UncertaintyDescription="Load from the brief")
    return ifc


def test_nothing_stated():
    assert stated_uncertainty(ifcopenshell.open(BEAM_01), MODEL) == []


def test_members_connections_and_loads(ifc):
    stated = stated_uncertainty(ifc, MODEL)
    assert [(s.ifc_guid, s.kind) for s in stated] == [
        (MEMBER, "member"),
        (SUPPORT, "connection"),
        (ACTION, "load"),
    ]
    member, support, action = stated
    assert member.basis == "ASSESSMENT"
    assert member.description == "Joist size from the span tables"
    assert member.name == "1"
    assert member.ifc_class == "IfcStructuralCurveMember"
    # Millimetres in the file, metres here
    assert member.lengths_m == {"LinearUncertainty": pytest.approx(0.025)}
    assert support.basis == "ESTIMATE" and support.description is None
    assert action.basis is None and action.name is None


def test_loads_of_the_load_groups_analysed_only(ifc):
    case = load_case_of(ifc, ACTION)
    analysed = stated_uncertainty(ifc, MODEL, load_group_guids=[case])
    assert ACTION in [s.ifc_guid for s in analysed]
    other = stated_uncertainty(ifc, MODEL, load_group_guids=[])
    assert ACTION not in [s.ifc_guid for s in other]


def test_items_of_another_model_are_left_out(ifc):
    member = ifc.by_guid(MEMBER)
    for rel in list(member.HasAssignments):
        if rel.is_a("IfcRelAssignsToGroup"):
            rel.RelatedObjects = [o for o in rel.RelatedObjects if o != member]
    stated = stated_uncertainty(ifc, MODEL)
    assert MEMBER not in [s.ifc_guid for s in stated]
    # Without an analysis model named, every item of the file
    assert MEMBER in [s.ifc_guid for s in stated_uncertainty(ifc)]
