"""The mass of a modal analysis against the file's members (gkd, W-LOD-016).

Every results.json a test writes is checked by ``tests/conftest.py``; these
tests show that the check finds a mass that is not the file's, and a member
whose own mass is not, and that a modal analysis reports it.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ifc_structural_mechanics.analysis.boundary_condition_handling import (
    check_mass_conversion,
    check_self_weight_conversion,
    mass_conversion,
)
from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from tests.unit.analysis.test_self_weight_conversion import INPUT

STRUCTURE_01 = (
    Path(__file__).parents[3]
    / "examples"
    / "analysis-models"
    / "ifcFiles"
    / "structure_01.ifc"
)

# INPUT's members: a beam, a U1 member, a slab and a slab of nodal thickness
FILE_MASSES = {"beam": 40.0, "user": 50.0, "slab": 200.0, "thin": 200.0}


@pytest.fixture
def input_file(tmp_path):
    path = tmp_path / "analysis.inp"
    path.write_text(INPUT)
    return str(path)


def _weighed(masses, input_file, overlapping=()):
    """A model with ``masses`` as the file's, its input file weighed."""
    model = StructuralModel("m", "m")
    for member_id in masses:
        model.members.append(SimpleNamespace(id=member_id, ifc_guid=member_id))
    model.ifc_member_masses = dict(masses)
    model.overlapping_members = list(overlapping)
    check_self_weight_conversion(model, input_file)
    return model


def _codes(model):
    return [w["code"] for w in getattr(model, "analysis_warnings", [])]


def test_the_mass_of_the_files_members_is_not_warned_about(input_file):
    model = _weighed(FILE_MASSES, input_file)
    check_mass_conversion(model)
    entry = mass_conversion(model)
    assert entry["within_tolerance"]
    # Every element, U1 included: the mass the solver has, not GRAV's
    assert entry["ifc_mass_kg"] == pytest.approx(490.0)
    assert entry["written_mass_kg"] == pytest.approx(490.0)
    assert _codes(model) == []


def test_a_mass_that_is_not_the_files_is_warned_about(input_file):
    model = _weighed({**FILE_MASSES, "slab": 100.0}, input_file)
    check_mass_conversion(model)
    assert not mass_conversion(model)["within_tolerance"]
    assert _codes(model) == ["W-LOD-016"]
    message = model.analysis_warnings[0]["message"]
    assert "490 kg" in message and "390 kg" in message
    assert "slab 200 kg for 100 kg" in message
    assert model.analysis_warnings[0]["ifc_guids"] == ["slab"]


def test_a_member_off_is_named_though_the_total_is_close(input_file):
    # 1% of the beam is under 0.1% of the whole
    model = _weighed({**FILE_MASSES, "beam": 39.6}, input_file)
    check_mass_conversion(model)
    assert mass_conversion(model)["within_tolerance"]
    assert _codes(model) == ["W-LOD-016"]
    assert "beam 40 kg for 39.6 kg" in model.analysis_warnings[0]["message"]


def test_a_member_that_overlaps_another_is_left_to_w_msh_001(input_file):
    model = _weighed({**FILE_MASSES, "beam": 39.6}, input_file, ["beam"])
    check_mass_conversion(model)
    assert _codes(model) == []


def test_a_member_that_cannot_be_weighed_leaves_it_unchecked(input_file):
    model = _weighed({**FILE_MASSES, "slab": None}, input_file)
    check_mass_conversion(model)
    assert mass_conversion(model) is None
    assert _codes(model) == []


def test_structure_01s_mass_is_compared_in_a_modal_analysis(tmp_path):
    """Two slabs and two columns of rectangular section, vibrating."""
    result = analyze_ifc(
        str(STRUCTURE_01), str(tmp_path), analysis_type="modal", num_modes=2
    )
    assert result["status"] == "success", result.get("errors")
    data = json.loads((tmp_path / "results.json").read_text())
    entry = data["modal"]["mass_conversion"]
    assert entry["within_tolerance"]
    # 18.72 + 46.8 kg of slabs, 2 x 0.889 kg of columns, at 7.8 kg/m³
    assert entry["ifc_mass_kg"] == pytest.approx(67.30, rel=1e-3)
    assert not any(w["code"] == "W-LOD-016" for w in data["warnings"])
