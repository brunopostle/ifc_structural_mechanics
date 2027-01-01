"""Earthquakes by modal response spectrum analysis, IFC to results (40dt.1).

A column with nearly all its mass at the top has one mode, and the results of
the earthquake are those of a static force of the mass times the acceleration;
a uniform cantilever has the effective masses of beam theory, and a building is
compared with RFEM. The rest is how modes, directions and signs are put together.
"""

import json
import os
import shutil

import numpy as np
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.utils.error_handling import (
    ModelExtractionError,
    StructuralAnalysisError,
)
from tests.helpers import plane_model, response_spectrum, second_order

FLAT = [(0.0, 3.0), (10.0, 3.0)]
SLOPE = [(0.0, 2.0), (0.2, 5.0), (0.5, 5.0), (2.0, 1.0)]
G = 9.81  # what a load's mass is worked out with
HEIGHT, SIDE, E = 4.0, 0.2, 2.1e11


def column(path, density=1.0, top=(0.0, -10000.0 * G), **kwargs):
    """A square column fixed at its foot, with a load at its top."""
    kwargs.setdefault("combinations", {"SEIS": {"Load": 1.0}})
    return plane_model(
        path,
        {"A": (0, 0), "B": (0, HEIGHT)},
        [("A", "B")],
        {"A": (True,) * 6},
        {"B": top},
        hinged=False,
        side=SIDE,
        density=density,
        **kwargs,
    )


def run(path, tmp_path, **kwargs):
    kwargs.setdefault("mesh_size", 0.5)
    out = tmp_path / "out"
    result = analyze_ifc(str(path), str(out), **kwargs)
    assert result["status"] == "success", result["errors"]
    return json.loads((out / "results.json").read_text())


def codes(data):
    return [w["code"] for w in data["warnings"]]


class TestOneMass:
    """10 t at the top of a column of next to no mass."""

    @pytest.fixture(scope="class")
    def one_mass_dir(self, tmp_path_factory):
        return tmp_path_factory.mktemp("one_mass")

    @pytest.fixture(scope="class")
    def one_mass_output(self, one_mass_dir):
        return one_mass_dir / "out"

    @pytest.fixture(scope="class")
    def data(self, one_mass_dir):
        tmp_path = one_mass_dir
        path = column(tmp_path / "c.ifc")
        response_spectrum(path, "EQ_X", SLOPE, combinations={"SEIS": 1.0})
        response_spectrum(
            path, "EQ_Y", FLAT, direction="Y", combinations={"SEIS": -0.3}
        )
        return run(path, tmp_path, mass_from={"Load": 1.0}, num_modes=4)

    def test_its_mode(self, data):
        case = data["response_spectrum"]["load_cases"][0]
        (mode,) = [m for m in case["modes"] if m["mass_fraction"] > 0.01]
        stiffness = 3.0 * E * SIDE**4 / 12.0 / HEIGHT**3
        period = 2.0 * np.pi * np.sqrt(10000.0 / stiffness)
        assert mode["period_s"] == pytest.approx(period, rel=0.01)
        assert mode["effective_mass_kg"] == pytest.approx(10000.0, rel=1e-3)
        # Straight lines between the points of the spectrum
        expected = np.interp(mode["period_s"], *zip(*SLOPE))
        assert mode["acceleration_m_s2"] == pytest.approx(expected, rel=1e-6)
        (mass,) = data["response_spectrum"]["load_masses"]
        assert mass["mass_kg"] == pytest.approx(10000.0, rel=1e-6)

    def test_it_is_a_static_force_of_mass_times_acceleration(self, data):
        case = data["response_spectrum"]["load_cases"][0]
        (mode,) = [m for m in case["modes"] if m["mass_fraction"] > 0.01]
        shear = 10000.0 * mode["acceleration_m_s2"]
        assert case["global_reactions"]["fx_N"] == pytest.approx(shear, rel=2e-3)
        stiffness = 3.0 * E * SIDE**4 / 12.0 / HEIGHT**3
        assert case["global_displacements"]["max_tx_m"] == pytest.approx(
            shear / stiffness, rel=0.01
        )
        (member,) = data["members"]
        shaken = member["by_response_spectrum"]["EQ_X"]
        forces = shaken["envelope"]["section_forces"]
        assert max(forces["max_Mf1_Nm"], forces["max_Mf2_Nm"]) == pytest.approx(
            shear * HEIGHT, rel=5e-3
        )

    def test_a_combination_has_two_results(self, data):
        assert [
            (c["name"], c["analysis"], c["earthquake"])
            for c in data["load_combinations"]
        ] == [
            ("SEIS +E", "response_spectrum", "+"),
            ("SEIS -E", "response_spectrum", "-"),
        ]
        x, y = (
            case["global_reactions"] for case in data["response_spectrum"]["load_cases"]
        )
        both = data["global_reactions"]["by_load_combination"]
        for name, sign in (("SEIS +E", 1.0), ("SEIS -E", -1.0)):
            assert both[name]["fx_N"] == pytest.approx(sign * x["fx_N"], rel=1e-3)
            # The sign of the factor -0.3 means nothing
            assert both[name]["fy_N"] == pytest.approx(sign * 0.3 * y["fy_N"], rel=1e-3)
            assert both[name]["fz_N"] == pytest.approx(10000.0 * G, rel=1e-4)
            assert "imbalance_N" not in both[name]

    def test_the_matrix_is_factorised_once(self, data, one_mass_output):
        # The results of a mode are its shape's: no static step for each,
        # which would factorise it again (40dt.5)
        spectrum = data["response_spectrum"]
        assert spectrum["input_file"] == spectrum["modal_input_file"]
        assert "residual_mass_input_file" not in spectrum
        decks = list((one_mass_output / "response_spectrum").rglob("*.inp"))
        assert [d.relative_to(one_mass_output).as_posix() for d in decks] == [
            spectrum["input_file"]
        ]
        assert decks[0].read_text().count("*STEP") == 1

    def test_the_mass_was_named(self, data):
        assert not {"W-EQK-001", "W-EQK-002", "W-EQK-004"} & set(codes(data))
        assert "EQ_X" not in json.dumps(data["load_cases"])


class TestUniformCantilever:
    """7850 kg/m³ along the column: 1256 kg."""

    MASS = 7850.0 * SIDE**2 * HEIGHT

    def _case(self, tmp_path, points=FLAT, **kwargs):
        modes = kwargs.pop("num_modes", 12)
        path = column(tmp_path / "c.ifc", density=7850.0)
        response_spectrum(path, "EQ_X", points, combinations={"SEIS": 1.0}, **kwargs)
        data = run(path, tmp_path, num_modes=modes, mesh_size=0.25)
        return data, data["response_spectrum"]["load_cases"][0]

    def test_effective_masses_and_srss(self, tmp_path):
        data, case = self._case(tmp_path, rule="SRSS", damping=None)
        big = [m for m in case["modes"] if m["mass_fraction"] > 0.05]
        # Beam theory, without shear strain and rotary inertia
        assert [m["mass_fraction"] for m in big[:3]] == pytest.approx(
            [0.613, 0.188, 0.065], abs=0.015
        )
        shears = [m["base_shear_N"] for m in case["modes"]]
        assert case["global_reactions"]["fx_N"] == pytest.approx(
            np.linalg.norm(shears), rel=5e-3
        )
        assert "W-EQK-002" in codes(data)

    def test_the_mass_the_modes_miss(self, tmp_path):
        data, case = self._case(
            tmp_path,
            rule="SRSS",
            damping=None,
            num_modes=2,
            ResidualMass=("IfcBoolean", True),
        )
        assert case["mass_fraction"] < 0.7
        assert "W-EQK-001" not in codes(data)
        shears = [m["base_shear_N"] for m in case["modes"]]
        # The foot's own mass is among it: no mode moves that
        moved = sum(m["effective_mass_kg"] for m in case["modes"])
        rest = (self.MASS - moved) * 3.0
        assert case["global_reactions"]["fx_N"] == pytest.approx(
            np.linalg.norm([*shears, rest]), rel=5e-3
        )

    def test_too_few_modes_say_so(self, tmp_path):
        data, _ = self._case(tmp_path, num_modes=2)
        assert "W-EQK-001" in codes(data)


class TestWhatStopsIt:
    def _codes(self, path, tmp_path, **kwargs):
        result = analyze_ifc(
            str(path), str(tmp_path / "out"), mesh_size=0.5, num_modes=4, **kwargs
        )
        return [e["code"] for e in result["errors"]]

    def test_a_mode_outside_the_spectrum(self, tmp_path):
        path = column(tmp_path / "c.ifc", density=7850.0)
        response_spectrum(path, "EQ", [(0.0, 1.0), (0.01, 2.0)])
        assert self._codes(path, tmp_path) == ["E-EQK-003"]

    def test_members_without_mass(self, tmp_path):
        path = column(tmp_path / "c.ifc", density=None)
        response_spectrum(path, "EQ", FLAT)
        with pytest.raises(StructuralAnalysisError) as error:
            self._codes(path, tmp_path)
        assert error.value.code == "E-MAT-003"

    def test_a_second_order_combination(self, tmp_path):
        path = column(tmp_path / "c.ifc", density=7850.0)
        response_spectrum(path, "EQ", FLAT, combinations={"SEIS": 1.0})
        second_order(path, "SEIS")
        with pytest.raises(ModelExtractionError) as error:
            self._codes(path, tmp_path)
        assert error.value.code == "E-EQK-002"

    def test_a_modal_analysis_leaves_it_out(self, tmp_path):
        path = column(tmp_path / "c.ifc", density=7850.0)
        response_spectrum(path, "EQ", FLAT)
        data = run(path, tmp_path, analysis_type="modal", num_modes=4)
        assert "W-EQK-003" in codes(data)
        assert "response_spectrum" not in data


class TestBuildingAgainstRfem:
    """balrobs's earthquake_01 (ISM #6, given 2027-01-01): three levels of
    slabs on columns and shear walls, unsymmetrical in plan, with the NTC 2018
    elastic spectrum along X and Y by CQC. RFEM 6.16 by balrobs, at 0.25 m with
    35 modes; here at 1 m with 8, which hold the three modes of the whole
    building. docs/validation_report.md has the comparison at 0.25 m."""

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        tmp_path = tmp_path_factory.mktemp("earthquake_01")
        path = tmp_path / "earthquake_01.ifc"
        shutil.copy(os.path.join("tests", "test_data", "earthquake_01.ifc"), path)
        return run(
            path,
            tmp_path,
            mesh_size=1.0,
            num_modes=8,
            mass_from={"Finishes": 1.0, "Live": 0.3},
        )

    @pytest.fixture(scope="class")
    def cases(self, data):
        return {c["name"]: c for c in data["response_spectrum"]["load_cases"]}

    def test_periods(self, cases):
        frequencies = [1.0 / m["period_s"] for m in cases["EQ_X"]["modes"][:3]]
        assert frequencies == pytest.approx([4.118, 5.022, 6.303], rel=0.015)

    def test_effective_masses(self, cases):
        for name, expected in (
            ("EQ_X", [130.0e3, 252.0e3, 15.8e3]),
            ("EQ_Y", [83.3e3, 106.6e3, 222.2e3]),
        ):
            masses = [m["effective_mass_kg"] for m in cases[name]["modes"][:3]]
            assert masses == pytest.approx(expected, rel=0.05)

    def test_base_shears(self, cases):
        shear_x = cases["EQ_X"]["global_reactions"]["fx_N"]
        shear_y = cases["EQ_Y"]["global_reactions"]["fy_N"]
        assert shear_x == pytest.approx(1833e3, rel=0.015)
        assert shear_y == pytest.approx(1687e3, rel=0.015)

    def test_displacements(self, cases):
        moved_x = cases["EQ_X"]["global_displacements"]["max_tx_m"]
        moved_y = cases["EQ_Y"]["global_displacements"]["max_ty_m"]
        assert moved_x == pytest.approx(9.9e-3, rel=0.02)
        assert moved_y == pytest.approx(8.3e-3, rel=0.02)

    def test_every_column_head_is_joined(self, data):
        # Eight had no relation to their slab in the first file, and were 3%
        # soft in the first mode: W-JNT-003
        assert "W-JNT-003" not in codes(data)
