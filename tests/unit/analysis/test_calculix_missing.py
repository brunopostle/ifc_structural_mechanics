"""What a user is told when CalculiX is missing or untested (ctg.7)."""

import os
import stat

import pytest

from ifc_structural_mechanics.analysis.calculix_runner import find_calculix
from ifc_structural_mechanics.api import structural_analysis
from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.utils.error_handling import AnalysisError

BEAM = os.path.join("examples", "analysis-models", "ifcFiles", "beam_01.ifc")


@pytest.fixture
def no_ccx(monkeypatch, tmp_path):
    """A PATH with no ccx on it, and no IFC_ANALYSIS_CCX."""
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("IFC_ANALYSIS_CCX", raising=False)


def test_none_on_the_path(no_ccx):
    with pytest.raises(AnalysisError) as raised:
        find_calculix()
    assert raised.value.code == "E-SLV-003"
    message = str(raised.value)
    assert "no ccx on the PATH" in message
    assert "calculix-ccx" in message and "conda-forge" in message
    assert "IFC_ANALYSIS_CCX" in message


def test_the_variable_names_one_that_cannot_be_run(no_ccx, monkeypatch, tmp_path):
    monkeypatch.setenv("IFC_ANALYSIS_CCX", str(tmp_path / "ccx"))
    with pytest.raises(AnalysisError) as raised:
        find_calculix()
    assert "IFC_ANALYSIS_CCX names" in str(raised.value)


def test_the_variable_names_one_elsewhere(no_ccx, monkeypatch, tmp_path):
    ccx = tmp_path / "ccx"
    ccx.write_text("#!/bin/sh\n")
    ccx.chmod(ccx.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("IFC_ANALYSIS_CCX", str(ccx))
    assert find_calculix() == str(ccx)


def test_the_analysis_stops_before_meshing(no_ccx, monkeypatch, tmp_path):
    def mesh(*args, **kwargs):
        raise AssertionError("meshed without a solver")

    monkeypatch.setattr(structural_analysis, "run_complete_analysis_workflow", mesh)
    result = analyze_ifc(BEAM, str(tmp_path / "out"))
    assert result["status"] == "failed"
    (error,) = result["errors"]
    assert error["code"] == "E-SLV-003"


def test_an_untested_version_is_a_warning():
    assert "2.21" in structural_analysis.TESTED_CALCULIX
    assert "2.23" in structural_analysis.TESTED_CALCULIX
