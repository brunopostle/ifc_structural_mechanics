"""Each step names its equation solver (g0h).

A CalculiX built with PaStiX uses it for a step that names no solver, and the
PaStiX of a Windows build took over half an hour on the second step of a
model it solved in 16 s by itself. The steps name SPOOLES, which the analysis
is tested with, unless ``--solver`` chooses another.
"""

import io
import re

import pytest

from ifc_structural_mechanics.analysis.boundary_condition_handling import (
    write_analysis_steps,
)
from ifc_structural_mechanics.analysis.calculix_runner import CalculixRunner
from ifc_structural_mechanics.config.analysis_config import AnalysisConfig
from ifc_structural_mechanics.utils.error_handling import AnalysisError
from tests.unit.analysis.test_buckling_step_writing import _buckling_model
from tests.unit.analysis.test_multi_step_writing import (
    NODES,
    _make_model_with_load_cases,
)

PROCEDURES = re.compile(r"^\*(STATIC|BUCKLE|FREQUENCY)\b.*$", re.MULTILINE)


def _procedures(analysis_type, **kwargs):
    if analysis_type == "linear_static":
        model, nodes = _make_model_with_load_cases(2), NODES
    else:
        model, nodes = _buckling_model(), {1: (0.0, 0.0, 0.0), 2: (0.0, 0.0, 2.0)}
    buf = io.StringIO()
    write_analysis_steps(
        buf, model, analysis_type=analysis_type, node_coords=nodes, **kwargs
    )
    return [m.group(0) for m in PROCEDURES.finditer(buf.getvalue())]


@pytest.mark.parametrize(
    "analysis_type,procedure",
    [
        ("linear_static", "*STATIC"),
        ("linear_buckling", "*BUCKLE"),
        ("modal", "*FREQUENCY"),
    ],
)
class TestEachStepNamesItsSolver:
    def test_spooles_unless_asked_otherwise(self, analysis_type, procedure):
        lines = _procedures(analysis_type)
        assert lines and all(line == f"{procedure}, SOLVER=SPOOLES" for line in lines)

    def test_the_solver_asked_for(self, analysis_type, procedure):
        lines = _procedures(analysis_type, solver="pastix")
        assert lines and all(line == f"{procedure}, SOLVER=PASTIX" for line in lines)

    def test_default_names_none(self, analysis_type, procedure):
        """The build's own default solver, as before g0h."""
        lines = _procedures(analysis_type, solver="default")
        assert lines and all(line == procedure for line in lines)


class TestTheSolverSetting:
    def test_spooles_by_default(self):
        assert AnalysisConfig().get_solver() == "spooles"

    def test_an_unknown_solver_is_refused(self):
        with pytest.raises(ValueError, match="Invalid solver"):
            AnalysisConfig().set_solver("taucs")


class TestASolverTheBuildLacks:
    def test_is_named_with_what_to_do(self):
        output = (
            " Factoring the system of equations using the symmetric pastix "
            "solver\n *ERROR in linstatic: the PASTIX library is not linked\n\n"
        )
        with pytest.raises(AnalysisError) as exc_info:
            CalculixRunner._raise_if_solver_not_linked(output)
        assert exc_info.value.code == "E-SLV-008"
        assert "PASTIX" in str(exc_info.value)
        assert "--solver" in str(exc_info.value)

    def test_other_errors_are_left_alone(self):
        CalculixRunner._raise_if_solver_not_linked(" *ERROR reading *STATIC\n")
