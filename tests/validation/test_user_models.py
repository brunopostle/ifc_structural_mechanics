"""Validation tests: models a user drew in Bonsai, against RFEM 6 and hand calculations.

Robert (``balrobs`` on the OSArch forum) drew these models in Bonsai, ran them in
RFEM 6 or worked them by hand, and posted the files and his figures in the thread
"Structural analysis in Bonsai" (community.osarch.org/thread/3699, October to
December 2026). The files are in ``tests/test_data`` as he sent them. The
references are his RFEM figures, his hand calculations, or Timoshenko's beam
where the hand calculation leaves out shear deformation.

``docs/validation_report.md`` gives the figures beside each reference, with his
pictures.

The HEB 160 beams: E = 210 GPa, I = 2490 cm^4 as the files state (2492 cm^4 from
the dimensions, where a file's value is in the wrong unit), and the web's shear
area h t_w = 160 x 8 mm.
"""

import json
import math
import os

import pytest

pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc  # noqa: E402

DATA = os.path.join("tests", "test_data")
E = 210e9
I_HEB160 = 2490e-8  # m4, as the files state
A_HEB160 = 54.3e-4  # m2
AS_HEB160 = 0.160 * 0.008  # m2, the web


def _run(name: str, tmp_path_factory, path=None, **kwargs) -> dict:
    """Analyse a model and return its results.json."""
    output = str(tmp_path_factory.mktemp(name))
    result = analyze_ifc(
        ifc_path=path or os.path.join(DATA, f"{name}.ifc"),
        output_dir=output,
        **kwargs,
    )
    assert result["status"] == "success", result.get("errors")
    with open(os.path.join(output, "results.json")) as fh:
        return json.load(fh)


def _support_at(data: dict, x: float, y: float = 0.0) -> dict:
    """The support at plan position (x, y)."""
    (support,) = [
        s
        for s in data["supports"]
        if abs(s["position_m"][0] - x) < 1e-3 and abs(s["position_m"][1] - y) < 1e-3
    ]
    return support


def _only_case(by_load_case: dict) -> dict:
    (case,) = by_load_case.values()
    return case


def _codes(data: dict) -> set:
    return {w["code"] for w in data["warnings"]}


class TestSimplySupportedBeamAgainstRfem:
    """HEB 160 on 4 m, 25 kN/m (2026-11-09). RFEM 6: 16.5 mm and 50 kN m."""

    W, L = 25000.0, 4.0

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("simply_supported_beam_line_load", tmp_path_factory, mesh_size=0.25)

    def test_deflection_is_timoshenkos_and_rfems(self, data):
        G = 81e9
        bending = 5 * self.W * self.L**4 / (384 * E * I_HEB160)
        shear = self.W * self.L**2 / (8 * G * AS_HEB160)
        deflection = data["global_displacements"]["envelope"]["max_tz_m"]
        assert deflection == pytest.approx(bending + shear, rel=1e-3)
        assert deflection == pytest.approx(0.0165, rel=0.01)

    def test_reactions_and_moment(self, data):
        for x in (0.0, 4.0):
            case = _only_case(_support_at(data, x)["by_load_case"])
            assert case["fz_N"] == pytest.approx(self.W * self.L / 2, rel=1e-6)
        (member,) = data["members"]
        moment = member["envelope"]["section_forces"]["max_Mf1_Nm"]
        assert moment == pytest.approx(self.W * self.L**2 / 8, rel=1e-3)


class TestCantileverPointLoad:
    """HEB 160, 2 m, 25 kN at the tip (2026-10-28), RFEM's model drawn in Bonsai.

    The file states the inertias in m4 under a unit of mm4: W-SEC-005 says so
    and the dimensions' 2492 cm4 is used.
    """

    P, L = 25000.0, 2.0

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("cantilever_point_load", tmp_path_factory, mesh_size=0.25)

    def test_tip_deflection_is_timoshenkos(self, data):
        G = 80.769e9
        inertia = 2492e-8
        expected = self.P * self.L**3 / (3 * E * inertia) + self.P * self.L / (
            G * AS_HEB160
        )
        tip = data["global_displacements"]["envelope"]["max_tz_m"]
        assert tip == pytest.approx(expected, rel=2e-3)
        assert "W-SEC-005" in _codes(data)

    def test_clamp_takes_the_load_and_its_moment(self, data):
        # CalculiX 2.21 has a clamped support wrong; its forces are then those
        # of the member end, 4e-5 short
        case = _only_case(_support_at(data, 0.0)["by_load_case"])
        assert case["fz_N"] == pytest.approx(self.P, rel=1e-4)
        assert abs(case["my_Nm"]) == pytest.approx(self.P * self.L, rel=1e-4)


class TestTwoSpanBeamAgainstRfem:
    """HEB 160, 4 + 4 m, 25 kN/m on the second span only (2026-11-10).

    The first span is two members meeting rigidly at 3.2 m. RFEM 6: reactions
    -6.18, 62.36 and 43.82 kN, moment over the middle support -24.72 kN m,
    deflection 11.8 mm. The file holds nothing along the beam (W-SUP-008).
    """

    W = 25000.0

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("two_span_beam_one_span_loaded", tmp_path_factory, mesh_size=0.25)

    @pytest.mark.parametrize(
        "x, rfem", [(0.0, -6180.0), (4.0, 62360.0), (8.0, 43820.0)]
    )
    def test_reactions_are_rfems(self, data, x, rfem):
        case = _only_case(_support_at(data, x)["by_load_case"])
        assert case["fz_N"] == pytest.approx(rfem, rel=0.005)

    def test_moments(self, data):
        moments = [
            m["envelope"]["section_forces"]["max_Mf1_Nm"] for m in data["members"]
        ]
        assert max(moments) == pytest.approx(
            _only_case(_support_at(data, 8.0)["by_load_case"])["fz_N"] ** 2
            / (2 * self.W),
            rel=1e-3,
        )
        assert sorted(moments)[1] == pytest.approx(24720.0, rel=0.005)

    def test_deflection_is_rfems(self, data):
        deflection = data["global_displacements"]["envelope"]["max_tz_m"]
        assert deflection == pytest.approx(0.0118, rel=0.01)
        assert "W-RES-001" not in _codes(data)


class TestFixedBeamTemperatureGradient:
    """HEB 160 clamped at both ends over 5 m, +25 K on top and +5 K below (2026-11-12).

    Robert's hand calculation: N = E A alpha 15 K = -205.25 kN, M = E I alpha
    20 K / h = 7.84 kN m, no displacement. The file is his IFC4X3 one, with
    the temperature load wired to the member by hand.
    """

    ALPHA = 1.2e-5

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("fixed_beam_temperature_gradient", tmp_path_factory, mesh_size=0.25)

    def test_axial_force_and_moment(self, data):
        (member,) = data["members"]
        forces = member["envelope"]["section_forces"]
        assert forces["max_compression_N"] == pytest.approx(
            E * A_HEB160 * self.ALPHA * 15.0, rel=1e-3
        )
        assert forces["max_Mf1_Nm"] == pytest.approx(
            E * I_HEB160 * self.ALPHA * 20.0 / 0.160, rel=1e-3
        )

    def test_nothing_moves(self, data):
        assert data["global_displacements"]["envelope"]["max_displacement_m"] < 1e-9


class TestTwoSpanBeamSettlement:
    """HEB 160, 4 + 4 m, the middle support settled 10 mm (2026-11-13).

    Robert's Euler-Bernoulli hand calculation: M_B = 3 E I d / L^2 = 9.80 kN m.
    His Timoshenko FE, shear area the web: -9.71 kN m, 2.428 and -4.856 kN.
    """

    DELTA, L = 0.010, 4.0

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("two_span_beam_settlement", tmp_path_factory, mesh_size=0.25)

    def test_moment_is_timoshenkos(self, data):
        euler = 3 * E * I_HEB160 * self.DELTA / self.L**2
        phi = 3 * E * I_HEB160 / (81e9 * AS_HEB160 * self.L**2)
        moment = max(
            m["envelope"]["section_forces"]["max_Mf1_Nm"] for m in data["members"]
        )
        assert moment == pytest.approx(euler / (1 + phi), rel=1e-3)
        assert moment == pytest.approx(9710.0, rel=1e-3)

    def test_reactions(self, data):
        middle = _only_case(_support_at(data, 4.0)["by_load_case"])["fz_N"]
        ends = [
            _only_case(_support_at(data, x)["by_load_case"])["fz_N"] for x in (0, 8)
        ]
        assert middle == pytest.approx(-4856.0, rel=1e-3)
        for end in ends:
            assert end == pytest.approx(2428.0, rel=1e-3)
        assert data["global_displacements"]["envelope"]["max_tz_m"] == pytest.approx(
            self.DELTA, rel=1e-6
        )


class TestRotatedSupportComponents:
    """A cantilever clamped in axes turned 20 degrees (2026-12-05).

    10 kN down at the tip: along the support's axes 10 sin 20 = 3.42 kN and
    10 cos 20 = 9.40 kN. The support's RefDirection points down, so its x
    component is negative.
    """

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("cantilever_rotated_support", tmp_path_factory, mesh_size=0.25)

    def test_components_in_the_supports_axes(self, data):
        (support,) = data["supports"]
        local = _only_case(support["by_load_case_in_axes"])
        angle = math.radians(20.0)
        assert local["fx_N"] == pytest.approx(-10000 * math.sin(angle), rel=1e-4)
        assert local["fz_N"] == pytest.approx(10000 * math.cos(angle), rel=1e-4)
        assert _only_case(support["by_load_case"])["fz_N"] == pytest.approx(10000.0)


class TestCantileverOnRotatedColumn:
    """A 1.26 m arm on a column turned 20 degrees, clamped in the column's axes.

    3 kN sideways and 10 kN down at the tip (2026-12-05). Robert's hand
    calculation: 2.82, 1.03 and 10 kN, 11.84, 4.31 and 3.78 kN m.
    """

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("cantilever_on_rotated_column", tmp_path_factory, mesh_size=0.25)

    def test_components_are_the_hand_calculations(self, data):
        (support,) = data["supports"]
        local = _only_case(support["by_load_case_in_axes"])
        c, s, arm = math.cos(math.radians(20)), math.sin(math.radians(20)), 1.26
        expected = {
            "fx_N": 3000 * c,
            "fy_N": 3000 * s,
            "fz_N": 10000.0,
            "mx_Nm": 10000 * arm * c,
            "my_Nm": 10000 * arm * s,
            "mz_Nm": 3000 * arm,
        }
        for key, value in expected.items():
            assert abs(local[key]) == pytest.approx(value, rel=1e-3), key


class TestInclinedSlabHingedEdges:
    """A 3 x 5 m slab rising 1.2 m, 250 mm C25/30, on its two 3 m edges (2026-12-02).

    Both edges hinged about themselves; in the second file one is rolled so
    that it is free to slide in the slab's plane. RFEM 6.15: 1.84 mm in both,
    5 q L^4 / 384 E I = 1.83 mm.
    """

    @pytest.fixture(scope="class")
    def hinged(self, tmp_path_factory):
        return _run("inclined_slab_hinged_edges", tmp_path_factory, mesh_size=0.25)

    @pytest.fixture(scope="class")
    def rolled(self, tmp_path_factory):
        return _run("inclined_slab_rolled_edge", tmp_path_factory, mesh_size=0.25)

    def test_deflection_is_rfems(self, hinged, rolled):
        for data in (hinged, rolled):
            dead = data["global_displacements"]["by_load_case"]["Dead Load"]
            assert dead["max_displacement_m"] == pytest.approx(0.00184, rel=0.01)

    def test_hinged_edges_carry_no_moment(self, hinged):
        for support in hinged["supports"]:
            dead = support["by_load_case"]["Dead Load"]
            assert abs(dead["mx_Nm"]) < 1.0
            assert dead["fz_N"] == pytest.approx(62716.0, rel=1e-3)

    def test_rolled_edge_takes_only_the_normal_force(self, rolled):
        upper = _support_at(rolled, 1.5, 5.0)
        local = upper["by_load_case_in_axes"]["Dead Load"]
        assert abs(local.get("fy_N", 0.0)) < 1.0
        assert local["fz_N"] == pytest.approx(60984.0, rel=1e-3)


class TestBonsaiFrameAgainstRfem:
    """The Bonsai example frame, built again by hand in RFEM 6.15 (2026-11-17).

    RFEM: reaction sums as the hand checks, F1 under G (8.29, 4.60, 63.43) kN,
    largest displacement under G 1.33 mm, Mf1 at the middle of B6 34.24 kN m
    under G, and the first four frequencies 4.902, 5.303, 7.327 and 15.660 Hz
    with 81.5% of the mass in x in the first.
    """

    MODEL = os.path.join("examples", "bonsai", "bonsai_frame_3d.ifc")

    @pytest.fixture(scope="class")
    def data(self, tmp_path_factory):
        return _run("frame", tmp_path_factory, path=self.MODEL, mesh_size=0.25)

    @pytest.fixture(scope="class")
    def modal(self, tmp_path_factory):
        return _run(
            "frame_modal",
            tmp_path_factory,
            path=self.MODEL,
            mesh_size=0.25,
            analysis_type="modal",
            num_modes=4,
        )

    @pytest.mark.parametrize(
        "case, component, rfem",
        [
            ("G", "fz_N", 520180.0),
            ("Q", "fz_N", 90000.0),
            ("Wx", "fx_N", -14000.0),
            ("Wy", "fy_N", -30000.0),
        ],
    )
    def test_reaction_sums_are_rfems(self, data, case, component, rfem):
        total = data["global_reactions"]["by_load_case"][case]
        assert total[component] == pytest.approx(rfem, rel=1e-4)

    def test_base_f1_under_self_weight(self, data):
        """fy is 2.9 % above RFEM's at any mesh (4731, 4733 and 4734 N at a
        0.5, 0.25 and 0.125 m mesh). With no knot at the three pinned bases
        (mc1m) their columns were too soft along their length, more so the
        finer the mesh, and fy came down with it: 4705, 4690 and 4685 N."""
        f1 = _support_at(data, 0.0, 0.0)["by_load_case"]["G"]
        for key, rfem, tolerance in (
            ("fx_N", 8290.0, 0.025),
            ("fy_N", 4600.0, 0.03),
            ("fz_N", 63430.0, 0.025),
        ):
            assert f1[key] == pytest.approx(rfem, rel=tolerance), key

    def test_displacement_and_moment_under_self_weight(self, data):
        largest = data["global_displacements"]["by_load_case"]["G"]
        assert largest["max_displacement_m"] == pytest.approx(0.00133, rel=0.03)
        (b6,) = [m for m in data["members"] if m["ifc_guid"] == self._b6_guid()]
        diagram = b6["section_force_diagrams"]["G"]
        (middle,) = [
            mf
            for s, mf in zip(diagram["distance_m"], diagram["Mf1_Nm"])
            if abs(s - 2.5) < 1e-3
        ]
        assert abs(middle) == pytest.approx(34240.0, rel=0.02)

    def test_frequencies_are_rfems(self, modal):
        modes = modal["modal"]["modes"]
        for mode, rfem in zip(modes, (4.902, 5.303, 7.327, 15.660)):
            assert mode["frequency_Hz"] == pytest.approx(rfem, rel=0.005)
        mass = modal["modal"]["mass_conversion"]["written_mass_kg"]
        assert modes[0]["effective_mass_kg"]["x"] / mass == pytest.approx(
            0.815, abs=0.005
        )

    def _b6_guid(self) -> str:
        import ifcopenshell

        model = ifcopenshell.open(self.MODEL)
        (b6,) = [m for m in model.by_type("IfcStructuralCurveMember") if m.Name == "B6"]
        return b6.GlobalId


class TestPortalFrameBuckling:
    """A pitched steel portal of IPE 300 (2026-11-28), as beams and as shells.

    No independent reference: these are regression figures. As beams the
    first factor of ULS-1 is 10.15, as shells (each flange and web a surface
    member, 2026-12-01) 2.36 at a 0.1 m mesh and 2.32 at 0.05 m. The shells
    find the column buckling sideways and twisting; the beams' equivalent
    rectangles are far too stiff in torsion, and W-SEC-006 says the factor
    comes out too high.
    """

    @pytest.fixture(scope="class")
    def beams(self, tmp_path_factory):
        return _run("portal_frame", tmp_path_factory, analysis_type="linear_buckling")

    @pytest.fixture(scope="class")
    def shells(self, tmp_path_factory):
        return _run(
            "portal_frame_shells",
            tmp_path_factory,
            mesh_size=0.1,
            analysis_type="linear_buckling",
            combinations=["ULS-1"],
        )

    @staticmethod
    def _first(data: dict, name: str) -> float:
        (load_set,) = [s for s in data["buckling"]["load_sets"] if s["name"] == name]
        return load_set["modes"][0]["factor"]

    def test_beam_model_warns_that_its_factor_is_too_high(self, beams):
        assert self._first(beams, "ULS-1") == pytest.approx(10.15, rel=0.02)
        assert self._first(beams, "ULS-2") == pytest.approx(11.73, rel=0.02)
        assert "W-SEC-006" in _codes(beams)

    def test_shell_model(self, shells):
        assert self._first(shells, "ULS-1") == pytest.approx(2.36, rel=0.02)
        assert "W-SEC-006" not in _codes(shells)


class TestBuilding01AgainstRfem:
    """building_01's modes at a 0.5 m mesh, the file with its Masonry corrected.

    RFEM 6 (Robert, 2026-11-15): 4.25, 4.48, 5.39 and, with vertical
    oscillations on, 25.65 Hz. Mode 4 is a vertical mode of the slabs, 11%
    below RFEM here: its figure is a regression baseline.
    """

    MODEL = os.path.join("examples", "analysis-models", "ifcFiles", "building_01.ifc")

    @pytest.fixture(scope="class")
    def modes(self, tmp_path_factory):
        data = _run(
            "building_01_modal",
            tmp_path_factory,
            path=self.MODEL,
            mesh_size=0.5,
            analysis_type="modal",
            num_modes=4,
        )
        return [m["frequency_Hz"] for m in data["modal"]["modes"]]

    def test_first_three_modes_are_rfems(self, modes):
        for frequency, rfem in zip(modes, (4.25, 4.48, 5.39)):
            assert frequency == pytest.approx(rfem, rel=0.02)

    def test_vertical_mode(self, modes):
        assert modes[3] == pytest.approx(22.72, rel=0.02)
