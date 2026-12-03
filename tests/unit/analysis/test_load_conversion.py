"""The loads given to the solver against the file's own (7fo, W-LOD-014).

Every results.json a test writes is checked by ``tests/conftest.py``: these
tests show that the check finds a load that is not the file's.
"""

from pathlib import Path

import pytest

from ifc_structural_mechanics.analysis.boundary_condition_handling import (
    check_load_conversion,
    load_conversion,
)
from ifc_structural_mechanics.domain.load import LoadGroup
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.ifc.loads_extractor import LoadsExtractor

BEAM_01 = (
    Path(__file__).parents[3]
    / "examples"
    / "analysis-models"
    / "ifcFiles"
    / "beam_01.ifc"
)
DEAD = "08tKSyf3fFlx_x4dJiiQcU"


def _model(written, stated_force, not_counted=()):
    model = StructuralModel("m", "m")
    model.add_load_group(LoadGroup(id="case", name="Dead", is_load_case=True))
    model.step_load_cases = ["case"]
    model.applied_action_totals = [written]
    model.ifc_load_totals = {
        "case": {
            "force_N": stated_force,
            "moment_Nm": [0.0, 0.0, 0.0],
            "scale_N": 1000.0,
            "point_force_N": 0.0,
            "not_counted": list(not_counted),
        }
    }
    return model


def _codes(model):
    return [w["code"] for w in getattr(model, "analysis_warnings", [])]


def test_loads_as_the_file_states_them_are_not_warned_about():
    model = _model([0.0, 0.0, -1000.0, 0.0, 0.0, 0.0], [0.0, 0.0, -1000.0])
    check_load_conversion(model)
    assert load_conversion(model, 0)["within_tolerance"]
    assert "W-LOD-014" not in _codes(model)


def test_a_load_lost_on_the_way_is_warned_about():
    model = _model([0.0, 0.0, -600.0, 0.0, 0.0, 0.0], [0.0, 0.0, -1000.0])
    check_load_conversion(model)
    entry = load_conversion(model, 0)
    assert not entry["within_tolerance"]
    assert entry["difference_N"] == pytest.approx(400.0)
    assert _codes(model) == ["W-LOD-014"]
    assert "Dead" in model.analysis_warnings[0]["message"]


def test_a_load_case_with_an_action_not_counted_is_not_compared():
    model = _model(
        [0.0, 0.0, -600.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, -1000.0],
        not_counted=[("guid", "it is an IfcStructuralSurfaceAction")],
    )
    check_load_conversion(model)
    assert load_conversion(model, 0) is None
    assert "W-LOD-014" not in _codes(model)


def test_the_file_states_beam_01s_load_and_where_it_acts():
    """20 kN down at the middle of the beam from (0, 4, 4) to (4, 4, 4)."""
    model = Extractor(str(BEAM_01)).extract_model()
    stated = model.ifc_load_totals[DEAD]
    assert stated["force_N"] == pytest.approx([0.0, 0.0, -20000.0])
    # At the middle, (2, 4, 4): r × F
    assert stated["moment_Nm"] == pytest.approx([-80000.0, 40000.0, 0.0])
    assert stated["not_counted"] == []


@pytest.mark.loads_differ
def test_a_load_read_twice_its_size_is_found(tmp_path, monkeypatch):
    """The check is apart from LoadsExtractor: a load it gets wrong shows."""
    from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

    made = LoadsExtractor.__init__

    def twice(self, *args, **kwargs):
        made(self, *args, **kwargs)
        self.force_scale *= 2.0

    monkeypatch.setattr(LoadsExtractor, "__init__", twice)
    result = analyze_ifc(str(BEAM_01), str(tmp_path), mesh_size=0.5)
    assert result["status"] == "success"
    found = [w for w in result["warnings"] if w["code"] == "W-LOD-014"]
    assert len(found) == 1
    assert found[0]["ifc_guids"] == [DEAD]
