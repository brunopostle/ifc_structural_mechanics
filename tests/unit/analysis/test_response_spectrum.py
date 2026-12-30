"""Putting modes and directions together (``analysis/response_spectrum.py``)."""

import numpy as np
import pytest

from ifc_structural_mechanics.analysis.response_spectrum import (
    CasePlan,
    add_up,
    combine,
    combine_stresses,
    correlation,
    with_earthquake,
)
from ifc_structural_mechanics.domain.response_spectrum import ResponseSpectrum
from ifc_structural_mechanics.export.results_exporter import NodeField


def _plan(factors, periods, rule="SRSS", damping=None):
    spectrum = ResponseSpectrum([(0.0, 1.0), (9.0, 1.0)], "X", rule, damping)
    return CasePlan(None, spectrum, dict(factors), list(periods))


def _tree(fx, fz, moment, stations=(0.0, 1.0)):
    return {
        "members": [
            {
                "by_load_case": {"max_displacement_m": abs(fx)},
                "section_force_diagrams": {
                    "distance_m": np.array(stations),
                    "Mf1_Nm": np.array(moment, dtype=float),
                },
            }
        ],
        "supports": [{"by_load_case": {"fx_N": fx, "fy_N": 0.0, "fz_N": fz}}],
        "connections": [],
        "global_reactions": {
            "forces": "solver",
            "fx_N": fx,
            "fy_N": 0.0,
            "fz_N": fz,
            "resultant_N": float(np.hypot(fx, fz)),
        },
    }


def test_cqc():
    rho = correlation([1.0, 0.9, 0.1], "CQC", 0.05)
    assert np.diag(rho) == pytest.approx([1.0, 1.0, 1.0])
    assert rho == pytest.approx(rho.T)
    assert rho[0, 1] == pytest.approx(0.473, abs=1e-3)  # Der Kiureghian
    assert rho[0, 2] < 0.01
    assert correlation([1.0, 0.9], "SRSS", None) == pytest.approx(np.eye(2))


def test_the_residual_mass_is_with_no_mode():
    rho = _plan({"a": 1, "b": 1, "r": 1}, [1.0, 1.0, None], "CQC", 0.05).correlation()
    assert rho == pytest.approx(np.array([[1, 1, 0], [1, 1, 0], [0, 0, 1]]))


def test_modes_are_combined_value_by_value():
    trees = {"a": _tree(3.0, 1.0, [3.0, 0.0]), "b": _tree(-4.0, 0.0, [4.0, 2.0])}
    found = combine(trees, _plan({"a": 1.0, "b": 1.0}, [1.0, 0.1]))
    assert found["global_reactions"]["fx_N"] == pytest.approx(5.0)
    assert found["global_reactions"]["resultant_N"] == pytest.approx(np.sqrt(26.0))
    diagram = found["members"][0]["section_force_diagrams"]
    assert diagram["Mf1_Nm"] == pytest.approx([5.0, 2.0])
    assert diagram["distance_m"] == pytest.approx([0.0, 1.0])
    # Two modes at one period of opposite sign cancel by CQC
    together = combine(trees, _plan({"a": 4.0, "b": 3.0}, [1.0, 1.0], "CQC", 0.05))
    assert together["global_reactions"]["fx_N"] == pytest.approx(0.0, abs=1e-6)


def test_diagrams_with_other_stations_are_combined_where_either_has_one():
    trees = {
        "a": _tree(1.0, 0.0, [3.0, 3.0]),
        "b": _tree(1.0, 0.0, [0.0, 4.0, 0.0], (0.0, 0.5, 1.0)),
    }
    diagram = combine(trees, _plan({"a": 1.0, "b": 1.0}, [1.0, 0.1]))["members"][0][
        "section_force_diagrams"
    ]
    assert diagram["distance_m"] == pytest.approx([0.0, 0.5, 1.0])
    assert diagram["Mf1_Nm"] == pytest.approx([3.0, 5.0, 3.0])


def test_directions_add_as_sizes_and_the_combination_has_both_signs():
    x, y = _tree(10.0, 0.0, [5.0, 0.0]), _tree(1.0, 2.0, [1.0, 1.0])
    earthquake = add_up([(1.0, x), (-0.3, y)])
    assert earthquake["global_reactions"]["fx_N"] == pytest.approx(10.3)
    others = _tree(-1.0, 7.0, [-2.0, 0.0])
    plus = with_earthquake(others, earthquake, 1.0)
    minus = with_earthquake(others, earthquake, -1.0)
    assert plus["global_reactions"]["fx_N"] == pytest.approx(9.3)
    assert minus["global_reactions"]["fx_N"] == pytest.approx(-11.3)
    for whole in (plus, minus):
        # Sizes add in both, and the resultant is the largest of any signs
        assert whole["members"][0]["by_load_case"][
            "max_displacement_m"
        ] == pytest.approx(11.3)
        assert whole["global_reactions"]["resultant_N"] == pytest.approx(
            np.hypot(11.3, 7.6)
        )
    alone = with_earthquake(None, earthquake, -1.0)
    assert alone["global_reactions"]["fx_N"] == pytest.approx(-10.3)


def test_von_mises_is_combined_as_a_square():
    # One mode in tension, one in pure shear: sqrt(s² + 3 t²)
    fields = {
        name: NodeField({1: 0}, np.array([1]), np.array([stress]), np.zeros(1))
        for name, stress in (
            ("a", [100.0, 0, 0, 0, 0, 0]),
            ("b", [0.0, 0, 0, 50.0, 0, 0]),
        )
    }
    found = combine_stresses(fields, _plan({"a": 1.0, "b": 1.0}, [1.0, 0.1]))
    assert found.scalar == pytest.approx([np.sqrt(100.0**2 + 3 * 50.0**2)])
