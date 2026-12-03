"""The self-weight given to the solver against the file's members (h0j, W-LOD-015).

Every results.json a test writes is checked by ``tests/conftest.py``: these
tests show that the input file is weighed as CalculiX weighs it, and that the
check finds a member that does not weigh what the file says.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ifc_structural_mechanics.analysis.boundary_condition_handling import (
    check_self_weight_conversion,
    self_weight_conversion,
)
from ifc_structural_mechanics.analysis.input_mass import (
    InputMassError,
    read_input_mass,
)
from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.domain.load import LoadGroup
from ifc_structural_mechanics.domain.structural_model import StructuralModel

STRUCTURE_01 = (
    Path(__file__).parents[3]
    / "examples"
    / "analysis-models"
    / "ifcFiles"
    / "structure_01.ifc"
)

# A beam 2 m long of 0.1 x 0.2 at 1000 kg/m³ (40 kg) in two B32R elements; a U1
# beam 1 m long of area 0.05 at 1000 kg/m³ (50 kg); a slab of two S6 elements
# 1 m x 1 m, 0.1 thick at 2000 kg/m³ (200 kg), its nodal thickness ignored; and
# a slab of one S6 element taking its nodes' thicknesses
INPUT = """*NODE
1, 0., 0., 0.
2, 0.5, 0., 0.
3, 1., 0., 0.
4, 1.5, 0., 0.
5, 2., 0., 0.
6, 0., 1., 0.
7, 1., 1., 0.
8, 0., 0., 1.
9, 1., 0., 1.
10, 0., 1., 1.
11, 0.5, 0., 1.
12, 0.5, 0.5, 1.
13, 0., 0.5, 1.
14, 0.5, 0.5, 0.
15, 0.5, 1., 0.
16, 0., 0.5, 0.
17, 1., 0.5, 0.
**
*NODAL THICKNESS
1, 9.
3, 9.
6, 9.
7, 9.
11, 0.2
12, 0.2
13, 0.2
*ELEMENT, TYPE=B32R, ELSET=EB
1, 1, 2, 3
2, 3, 4, 5
*ELEMENT, TYPE=U1, ELSET=EU
3, 6, 7
*ELEMENT, TYPE=S6
4, 1, 3, 7, 2, 17, 14
5, 1, 7, 6,
14, 15, 16
6, 8, 9, 10, 11, 12, 13
** Member beam
*ELSET, ELSET=MEMBER_M1
1, 2
** Member user
*ELSET, ELSET=MEMBER_M2
3
** Member slab
*ELSET, ELSET=MEMBER_M3
4, 5
** Member thin
*ELSET, ELSET=MEMBER_M4, GENERATE
6, 6
*ELSET, ELSET=EALL
1, 2, 3, 4, 5, 6
*MATERIAL, NAME=LIGHT
*ELASTIC
1.e9, 0.
*DENSITY
1000.
*MATERIAL, NAME=HEAVY
*ELASTIC
1.e9, 0.
*DENSITY
2000.
*BEAM SECTION, ELSET=MEMBER_M1, MATERIAL=LIGHT, SECTION=RECT
1.000000e-01, 2.000000e-01
0., 1., 0.
*BEAM SECTION, SECTION=GENERAL, ELSET=MEMBER_M2, MATERIAL=LIGHT
5.000000e-02, 1.e-5, 0.0, 1.e-5, 1.
0., 0., 1.
*SHELL SECTION, ELSET=MEMBER_M3, MATERIAL=HEAVY
1.000000e-01
*SHELL SECTION, ELSET=MEMBER_M4, MATERIAL=HEAVY, NODAL THICKNESS
1.000000e-01
*STEP
*STATIC
*DLOAD
EALL, GRAV, 9.81, 0., 0., -1.
*END STEP
"""


@pytest.fixture
def input_file(tmp_path):
    path = tmp_path / "analysis.inp"
    path.write_text(INPUT)
    return str(path)


def test_each_member_is_weighed_as_calculix_weighs_it(input_file):
    read = read_input_mass(input_file)
    assert read.member_mass("beam") == pytest.approx(40.0)
    assert read.member_mass("user") == pytest.approx(50.0)
    # The section's thickness: the nodes' 9 m is not taken without the
    # section's NODAL THICKNESS
    assert read.member_mass("slab") == pytest.approx(200.0)
    # Half of 1 m² at 0.2 m, the middle nodes' (the corners' share nothing)
    assert read.member_mass("thin") == pytest.approx(200.0)
    # GRAV does not weigh U1 elements: their weight is written on their nodes
    assert read.weighed_by_gravity() == pytest.approx(440.0)


def test_an_input_file_it_cannot_weigh_is_said(tmp_path):
    path = tmp_path / "analysis.inp"
    path.write_text(INPUT.replace("SECTION=RECT", "SECTION=PIPE"))
    with pytest.raises(InputMassError, match="PIPE"):
        read_input_mass(str(path))


def _model(masses, acceleration=(0.0, 0.0, -9.81), overlapping=()):
    model = StructuralModel("m", "m")
    for member_id in masses:
        model.members.append(SimpleNamespace(id=member_id, ifc_guid=member_id))
    model.add_load_group(LoadGroup(id="case", name="Dead", is_load_case=True))
    model.step_load_cases = ["case"]
    model.ifc_load_totals = {"case": {"self_weight_acceleration": list(acceleration)}}
    model.ifc_member_masses = dict(masses)
    model.step_self_weight = [{"gravity": [0.0, 0.0, -9.81], "nodal_N": [0, 0, 0]}]
    model.overlapping_members = list(overlapping)
    return model


def _codes(model):
    return [w["code"] for w in getattr(model, "analysis_warnings", [])]


FILE_MASSES = {"beam": 40.0, "slab": 200.0, "thin": 200.0}


def test_the_weight_of_the_files_members_is_not_warned_about(input_file):
    model = _model(FILE_MASSES)
    check_self_weight_conversion(model, input_file)
    entry = self_weight_conversion(model, 0)
    assert entry["within_tolerance"]
    assert entry["ifc_weight_N"] == pytest.approx([0.0, 0.0, -440.0 * 9.81])
    assert entry["written_weight_N"] == pytest.approx([0.0, 0.0, -440.0 * 9.81])
    assert "W-LOD-015" not in _codes(model)


def test_a_load_case_with_other_self_weight_is_warned_about(input_file):
    # SelfWeightCoefficients of (0, 0, -1) and a Coefficient of 1.35
    model = _model(FILE_MASSES, acceleration=(0.0, 0.0, -9.81 * 1.35))
    check_self_weight_conversion(model, input_file)
    assert not self_weight_conversion(model, 0)["within_tolerance"]
    assert _codes(model) == ["W-LOD-015"]
    assert "Dead" in model.analysis_warnings[0]["message"]


def test_a_member_weighed_wrongly_is_named_though_the_total_is_close(input_file):
    # 1% of the beam is 0.1% of the whole: within the total's tolerance
    model = _model({**FILE_MASSES, "beam": 39.6})
    check_self_weight_conversion(model, input_file)
    assert self_weight_conversion(model, 0)["within_tolerance"]
    assert _codes(model) == ["W-LOD-015"]
    message = model.analysis_warnings[0]["message"]
    assert "beam 40 kg for 39.6 kg" in message
    assert "beam" in model.analysis_warnings[0]["ifc_guids"]


def test_a_member_that_overlaps_another_is_left_to_w_msh_001(input_file):
    model = _model({**FILE_MASSES, "beam": 39.6}, overlapping=["beam"])
    check_self_weight_conversion(model, input_file)
    assert "W-LOD-015" not in _codes(model)


def test_a_step_with_no_self_weight_is_not_compared(input_file):
    model = _model(FILE_MASSES, acceleration=(0.0, 0.0, 0.0))
    model.step_self_weight = [{"gravity": None, "nodal_N": [0, 0, 0]}]
    check_self_weight_conversion(model, input_file)
    assert self_weight_conversion(model, 0) is None
    assert "W-LOD-015" not in _codes(model)


def test_structure_01s_weight_is_compared_end_to_end(tmp_path):
    """Two slabs and two columns of rectangular section under --gravity."""
    result = analyze_ifc(str(STRUCTURE_01), str(tmp_path), gravity=True)
    assert result["status"] == "success", result.get("errors")
    data = json.loads((tmp_path / "results.json").read_text())
    entry = data["global_reactions"]["by_load_case"]["Gravity"][
        "self_weight_conversion"
    ]
    assert entry["within_tolerance"]
    # 18.72 + 46.8 kg of slabs, 2 x 0.889 kg of columns, at 7.8 kg/m³
    assert entry["ifc_weight_N"][2] == pytest.approx(-67.30 * 9.81, rel=1e-3)


def test_user_element_weight_on_nodes_under_gravity_asked_for(input_file):
    """U1 elements take no *DLOAD GRAV: their weight is forces on their nodes."""
    model = _model({"user": 50.0})
    model.step_load_cases = [None]
    model.step_self_weight = [
        {
            "gravity": None,
            "user_weight": [0.0, 0.0, -9.81],
            "nodal_N": [0.0, 0.0, -50.0 * 9.81],
        }
    ]
    check_self_weight_conversion(model, input_file)
    entry = self_weight_conversion(model, 0)
    assert entry["within_tolerance"]
    assert entry["ifc_weight_N"] == pytest.approx([0.0, 0.0, -50.0 * 9.81])
    assert "W-LOD-015" not in _codes(model)
