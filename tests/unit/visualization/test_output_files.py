"""Reading an analysis for drawing (vi9, aiz.102)."""

import os

import numpy as np
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.visualization.output_files import (
    VTK_LINE,
    VTK_QUADRATIC_EDGE,
    VTK_QUADRATIC_TRIANGLE,
    VTK_TRIANGLE,
    AnalysisOutput,
    InputMesh,
)

EXAMPLES = os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "examples", "analysis-models"
)
BEAM_01 = os.path.join(EXAMPLES, "ifcFiles", "beam_01.ifc")
SLAB_01 = os.path.join(EXAMPLES, "ifcFiles", "slab_01.ifc")
CANTILEVER_01 = os.path.join(EXAMPLES, "ifcFiles", "cantilever_01.ifc")
BUILDING_01 = os.path.join(EXAMPLES, "ifcFiles", "building_01.ifc")
TWO_SPAN = os.path.join(
    os.path.dirname(__file__), "..", "..", "test_data", "two_span_beam_combinations.ifc"
)
CANTILEVER_II = os.path.join(
    os.path.dirname(__file__),
    "..",
    "..",
    "test_data",
    "cantilever_II_order_analysis.ifc",
)

INPUT = """** a hand-written input
*NODE
10, 0., 0., 0.
20, 2., 0., 0.
15, 1., 0., 0.
30, 0., 1., 0.
40, 1., 1., 0.
45, 1., 0.5, 0.
35, 0., 0.5, 0.
*ELEMENT, TYPE=B32R, ELSET=BEAMS
1, 10, 15, 20
*ELEMENT, TYPE=S6, ELSET=SHELLS
2, 10, 15, 40, 30,
45, 35
*ELEMENT, TYPE=B31, ELSET=LINK
3, 20, 40
*ELEMENT, TYPE=SPRING1, ELSET=SPRING
4, 30
** Member beam-guid
*ELSET, ELSET=MEMBER_M1
1
** Member slab-guid
*ELSET, ELSET=MEMBER_M2
2
*ELSET, ELSET=EALL
1, 2
*NSET, NSET=BC_support-guid
10, 30
*STEP
*STATIC
*CLOAD
20, 3, -100.
20, 3, -50.
15, 1, 10.
15, 5, 999.
*END STEP
*STEP
*STATIC
*CLOAD, OP=NEW
BC_support-guid, 2, 7.
*END STEP
"""


@pytest.fixture
def input_mesh(tmp_path):
    path = tmp_path / "analysis.inp"
    path.write_text(INPUT)
    return InputMesh(str(path))


class TestInputMesh:
    def test_nodes_in_the_order_of_their_numbers(self, input_mesh):
        assert list(input_mesh.node_ids) == [10, 15, 20, 30, 35, 40, 45]
        assert input_mesh.points[input_mesh.index(15)] == pytest.approx([1, 0, 0])

    def test_cells_in_vtk_order(self, input_mesh):
        """CalculiX lists a beam (start, middle, end), VTK (start, end, middle)."""
        assert input_mesh.elements[1] == (VTK_QUADRATIC_EDGE, [10, 20, 15])
        assert input_mesh.elements[2] == (
            VTK_QUADRATIC_TRIANGLE,
            [10, 15, 40, 30, 45, 35],
        )
        assert input_mesh.elements[3] == (VTK_LINE, [20, 40])
        assert 4 not in input_mesh.elements

    def test_members_by_the_comment_before_their_set(self, input_mesh):
        assert input_mesh.member_elements == {"beam-guid": [1], "slab-guid": [2]}
        assert input_mesh.node_sets["BC_support-guid"] == [10, 30]

    def test_nodal_forces_per_step(self, input_mesh):
        """Forces only, added up per node; a set name stands for its nodes."""
        first, second = input_mesh.step_loads
        assert first[20] == pytest.approx([0, 0, -150])
        assert first[15] == pytest.approx([10, 0, 0])
        assert sorted(second) == [10, 30]
        assert second[30] == pytest.approx([0, 7, 0])

    def test_element_with_no_cell_is_refused(self, tmp_path):
        path = tmp_path / "analysis.inp"
        path.write_text(INPUT.replace("TYPE=B31", "TYPE=C3D8"))
        with pytest.raises(ValueError, match="C3D8"):
            InputMesh(str(path))


def _analyse(path, directory, **kwargs) -> AnalysisOutput:
    result = analyze_ifc(ifc_path=path, output_dir=str(directory), **kwargs)
    assert result["status"] == "success", result.get("errors")
    return AnalysisOutput(str(directory))


@pytest.fixture(scope="module")
def beam_01(tmp_path_factory):
    return _analyse(BEAM_01, tmp_path_factory.mktemp("beam_01"), mesh_size=0.5)


@pytest.fixture(scope="module")
def slab_01(tmp_path_factory):
    return _analyse(SLAB_01, tmp_path_factory.mktemp("slab_01"), mesh_size=0.5)


def _drawn_nodes(output: AnalysisOutput) -> set:
    return {
        output.mesh.index(n)
        for elements in output.mesh.member_elements.values()
        for e in elements
        for n in output.mesh.elements[e][1]
    }


def _check_displacements(output: AnalysisOutput, case: str) -> None:
    """Every node drawn has results, and the largest movement is that of
    results.json, which reads it on the faces of the sections: a little
    more than on the axis."""
    assert _drawn_nodes(output) <= set(output._pairs[0])
    largest = float(np.linalg.norm(output.displacement(case), axis=1).max())
    expected = output.results["global_displacements"]["by_load_case"][case][
        "max_displacement_m"
    ]
    assert largest == pytest.approx(expected, rel=0.02)
    assert largest <= expected * (1 + 1e-6)


class TestElementTypes:
    def test_quadratic_beams(self, beam_01):
        cell_types = {
            beam_01.mesh.elements[e][0]
            for e in beam_01.mesh.member_elements[beam_01.members()[0]["id"]]
        }
        assert cell_types == {VTK_QUADRATIC_EDGE}
        _check_displacements(beam_01, "Dead")

    def test_linear_beams(self, tmp_path):
        output = _analyse(BEAM_01, tmp_path, mesh_size=0.5, element_order=1)
        assert {cell for cell, _ in output.mesh.elements.values()} == {VTK_LINE}
        _check_displacements(output, "Dead")

    @pytest.mark.parametrize(
        "order, cell", [(2, VTK_QUADRATIC_TRIANGLE), (1, VTK_TRIANGLE)]
    )
    def test_shells(self, tmp_path, order, cell):
        output = _analyse(SLAB_01, tmp_path, mesh_size=0.5, element_order=order)
        (member,) = output.members("surface")
        cells = {
            output.mesh.elements[e][0]
            for e in output.mesh.member_elements[member["id"]]
        }
        assert cells == {cell}
        _check_displacements(output, "Dead")

    def test_user_elements(self, tmp_path):
        """U1 elements are not expanded: their nodes keep their numbers."""
        from tests.validation.test_pipeline_benchmarks import (
            _beam_01,
            _give_beam_01_an_i_profile,
        )

        model = _beam_01()
        _give_beam_01_an_i_profile(model)
        path = str(tmp_path / "i_beam.ifc")
        model.write(path)
        output = _analyse(
            path, tmp_path / "out", mesh_size=0.5, open_sections="user_element"
        )
        _check_displacements(output, "Dead")


class TestFields:
    def test_combination_is_its_cases_times_their_factors(self, beam_01):
        (name, factors), *_ = beam_01.load_combinations.items()
        expected = sum(f * beam_01.displacement(case) for case, f in factors.items())
        combined = beam_01.displacement(combination=name)
        assert combined == pytest.approx(expected)
        largest = float(np.linalg.norm(combined, axis=1).max())
        assert largest == pytest.approx(
            beam_01.results["global_displacements"]["by_load_combination"][name][
                "max_displacement_m"
            ],
            rel=0.02,
        )

    def test_von_mises_is_the_largest_over_the_section(self, beam_01):
        stress = beam_01.von_mises("Dead")
        assert stress.max() > 0
        assert set(np.nonzero(stress)[0]) <= set(beam_01._pairs[0])

    def test_applied_loads_and_self_weight(self, beam_01):
        loads = beam_01.applied_loads("Dead")
        total = np.sum(list(loads.values()), axis=0)
        assert total == pytest.approx([0, 0, -20000])
        assert beam_01.self_weight("Dead", None)

    def test_unknown_case_is_refused(self, beam_01):
        with pytest.raises(ValueError, match="Live"):
            beam_01.displacement("Live")
        with pytest.raises(ValueError, match="mode"):
            beam_01.displacement(mode=1)

    def test_diagrams_start_at_the_first_point_of_the_member(self, beam_01):
        (member,) = beam_01.members("curve")
        start = beam_01.member_start(member)
        assert start == pytest.approx([0.0, 4.0, 4.0])

    def test_surface_forces_are_those_of_results_json(self, slab_01):
        """nc9: per unit width, from each surface member's surface_fields;
        a combination is its cases' times their factors."""
        ((member, points, triangles, values),) = slab_01.surface_forces(
            "mx_Nm_per_m", "Dead"
        )
        assert values.tolist() == member["surface_fields"]["Dead"]["mx_Nm_per_m"]
        assert points.shape == (len(values), 3)
        assert triangles.max() < len(points)
        slab_01.results["load_combinations"] = [
            {"name": "Twice", "factors": {"Dead": 2.0}}
        ]
        try:
            ((_, _, _, doubled),) = slab_01.surface_forces(
                "mx_Nm_per_m", combination="Twice"
            )
        finally:
            del slab_01.results["load_combinations"]
        assert doubled == pytest.approx(2 * values)

    def test_no_surface_forces_without_surface_members(self, beam_01):
        with pytest.raises(ValueError, match="No surface member has mx_Nm_per_m"):
            beam_01.surface_forces("mx_Nm_per_m", "Dead")

    def test_supports_by_their_node_sets(self, beam_01):
        found = beam_01.support_nodes()
        assert len(found) == 2
        positions = sorted(
            tuple(beam_01.mesh.points[rows[0]]) for rows in found.values()
        )
        assert positions == [(0.0, 4.0, 4.0), (4.0, 4.0, 4.0)]


def test_mode_shapes(tmp_path):
    output = _analyse(
        CANTILEVER_01, tmp_path, mesh_size=0.5, analysis_type="modal", num_modes=3
    )
    assert len(output.modes) == 3
    first, second = output.displacement(mode=1), output.displacement(mode=2)
    assert np.abs(first).max() > 0
    assert not np.allclose(first, second)
    with pytest.raises(ValueError, match="No mode 4"):
        output.displacement(mode=4)


class TestBucklingSets:
    """Each combination of a buckling analysis is a step with modes of its
    own. `--combination X --mode n` drew the governing set's mode with its
    factor whatever X was, and `--combination X` alone was refused
    (reported 2026-11-28 on a portal with two combinations)."""

    @pytest.fixture(scope="class")
    def column(self, tmp_path_factory):
        from tests.helpers import PLANE_PIN, plane_model

        directory = tmp_path_factory.mktemp("buckling_sets")
        path = plane_model(
            str(directory / "column.ifc"),
            {"A": (0, 0), "B": (0, 3.0)},
            [("A", "B")],
            {"A": PLANE_PIN, "B": (True, True, False, False, False, False)},
            {"B": (0.0, -10000.0)},
            combinations={"ULS": {"Load": 1.35}, "SLS": {"Load": 0.5}},
            hinged=False,
        )
        return _analyse(
            path, directory / "out", mesh_size=0.5, analysis_type="linear_buckling"
        )

    def test_a_combination_names_its_own_set(self, column):
        assert column.buckling_set()["name"] == "ULS"  # the governing one
        sls = column.buckling_set(combination="SLS")
        assert sls["name"] == "SLS"
        assert sls["modes"][0]["factor"] == pytest.approx(
            column.buckling_set()["modes"][0]["factor"] * 1.35 / 0.5, rel=1e-3
        )
        with pytest.raises(ValueError, match="No buckling loads 'ULS 9'"):
            column.buckling_set(combination="ULS 9")

    def test_a_mode_is_of_the_set_named(self, column):
        assert column._block_index(None, 1, "SLS") != column._block_index(
            None, 1, "ULS"
        )

    def test_the_loads_of_a_combination_are_drawn(self, column):
        uls = column.displacement(combination="ULS")
        sls = column.displacement(combination="SLS")
        assert np.abs(uls).max() > 0
        np.testing.assert_allclose(sls, uls * 0.5 / 1.35, rtol=1e-3, atol=1e-12)

    def test_the_loads_are_those_given(self, column):
        """The solver has them times a scale (slbo): the top of the column
        sinks by P L / E A under what is drawn as its load."""
        (load,) = column.applied_loads(combination="SLS").values()
        assert load == pytest.approx([0.0, 0.0, -5000.0], abs=1e-6)
        sinks = -column.displacement(combination="SLS")[:, 2].min()
        assert sinks == pytest.approx(5000.0 * 3.0 / (2.1e11 * 0.1**2), rel=0.01)

    def test_the_caption_names_the_set_and_its_factor(self, column):
        from ifc_structural_mechanics.visualization.plot import _case_label

        factor = column.buckling_set(combination="SLS")["modes"][0]["factor"]
        assert _case_label(None, "SLS", 1, column) == (
            f"Buckling mode 1 of load combination SLS: load factor {factor:.4g}"
        )
        assert _case_label(None, "SLS", None, column) == (
            "Loads of the buckling analysis: load combination SLS = 0.5 × Load"
        )

    def test_a_combination_draws_its_first_mode(self, column):
        """``plot --combination SLS`` of a buckling analysis drew the
        displacements its step finds the buckling from (ISM #5): it draws
        the set's first mode, and its loads with ``--loads``."""
        from ifc_structural_mechanics.visualization.plot import _default_case

        assert _default_case(column, None, "SLS", None) == (None, "SLS", 1)
        assert _default_case(column, None, "SLS", None, loads=True) == (
            None,
            "SLS",
            None,
        )
        assert _default_case(column, None, "SLS", 2) == (None, "SLS", 2)


class TestSecondOrder:
    """A load combination analysed to second order is drawn from its own
    run, not as the sum of its load cases (ISM #4: balrobs's sway frame drew
    its first-order sum). balrobs's cantilever: P = 246 kN, about half its
    Euler load, and Q = 2 kN at its top, whose 10 mm in first order become
    20 mm."""

    @pytest.fixture(scope="class")
    def cantilever(self, tmp_path_factory):
        import shutil

        from tests.helpers import second_order

        directory = tmp_path_factory.mktemp("second_order")
        path = str(directory / "cantilever.ifc")
        shutil.copy(CANTILEVER_II, path)
        second_order(path, "Loads (P+Q)")
        return _analyse(path, directory / "out", mesh_size=1.0)

    def test_the_run_s_displacements(self, cantilever):
        name = "Loads (P+Q)"
        assert cantilever.second_order_run(name)["converged"]
        across = np.abs(cantilever.displacement(combination=name)[:, :2]).max()
        first = sum(
            np.abs(cantilever.displacement(case=c)[:, :2]).max()
            for c in cantilever.load_combinations[name]
        )
        assert first == pytest.approx(0.01004, rel=0.01)
        assert across == pytest.approx(0.01999, rel=0.01)

    def test_the_run_s_deflected_shapes(self, cantilever):
        name = "Loads (P+Q)"
        ((member, distances, values),) = [
            entry
            for key in ("ux_m", "uy_m")
            for entry in cantilever.deflections(key, combination=name)
            if np.abs(entry[2]).max() > 1e-3
        ]
        assert np.abs(values).max() == pytest.approx(0.01999, rel=0.01)
        assert member["deflected_shapes_by_combination"][name]["distance_m"] == list(
            distances
        )

    def test_the_run_s_loads_and_caption(self, cantilever):
        from ifc_structural_mechanics.visualization.plot import _case_label

        name = "Loads (P+Q)"
        total = sum(cantilever.applied_loads(combination=name).values())
        assert total == pytest.approx(
            sum(
                sum(cantilever.applied_loads(case=c).values())
                for c in cantilever.load_combinations[name]
            )
        )
        assert _case_label(None, name, None, cantilever).startswith(
            "Load combination, second order: Loads (P+Q) = "
        )


class TestPurpose:
    """The combination of a Purpose that governs a field (ISM issue 3)."""

    @pytest.fixture(scope="class")
    def beam(self, tmp_path_factory):
        import ifcopenshell

        directory = tmp_path_factory.mktemp("purposes")
        model = ifcopenshell.open(BEAM_01)
        for group in model.by_type("IfcStructuralLoadGroup"):
            if group.Name in ("DCon1", "DCon2"):
                group.Purpose = "ULS"
            if group.Name == "DCon2":  # 3 x Dead (its Live has no loads)
                group.Coefficient = 2.0
        path = str(directory / "beam_01.ifc")
        model.write(path)
        return _analyse(path, directory / "out", mesh_size=0.5)

    def test_the_larger_combination_governs(self, beam):
        """DCon2 is 3 x Dead, DCon1 1.5 x Dead."""
        assert beam.purposes == ["ULS"]
        assert beam.governing_combination("ULS", "max_displacement_m") == "DCon2"
        assert beam.governing_combination("ULS", "max_Mf1_Nm") == "DCon2"

    def test_an_unknown_purpose_is_refused(self, beam, beam_01):
        with pytest.raises(ValueError, match=r"'SLS'.*\['ULS'\]"):
            beam.governing_combination("SLS", "max_displacement_m")
        with pytest.raises(ValueError, match="none has one"):
            beam_01.governing_combination("ULS", "max_displacement_m")

    def test_render_refuses_what_a_purpose_cannot_choose(self, beam):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        with pytest.raises(ValueError, match="no envelope of mx"):
            render(beam, field="mx", purpose="ULS", off_screen=True)
        with pytest.raises(ValueError, match="chooses the load combination"):
            render(beam, combination="DCon1", purpose="ULS", off_screen=True)

    def test_the_caption_names_the_purpose(self, beam):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        plotter = render(
            beam, field="Mf1", purpose="ULS", off_screen=True, window_size=(64, 64)
        )
        text = "\n".join(
            actor.GetText(2)
            for actor in plotter.actors.values()
            if hasattr(actor, "GetText")
        )
        plotter.close()
        assert "Load combination: DCon2 = " in text
        assert "Governs Mf1 of Purpose ULS" in text


def _text(plotter) -> str:
    return "\n".join(
        actor.GetText(2)
        for actor in plotter.actors.values()
        if hasattr(actor, "GetText")
    )


class TestLocationEnvelopes:
    """Envelopes point by point over the combinations (ISM issue 3).

    The two-span beam (balrobs) has spans of 4.25 m, Dead on both and Live
    on each alone, in four ULS and four SLS combinations: the span moment
    comes from Live on its own span, the support moment from Live on both.
    """

    @pytest.fixture(scope="class")
    def two_span(self, tmp_path_factory):
        directory = tmp_path_factory.mktemp("two_span")
        return _analyse(TWO_SPAN, directory / "out", mesh_size=0.5)

    @pytest.fixture(scope="class")
    def slab(self, tmp_path_factory):
        """slab_01 with Dead twice over and Dead upwards as combinations."""
        import ifcopenshell
        import ifcopenshell.guid

        directory = tmp_path_factory.mktemp("slab_envelope")
        model = ifcopenshell.open(SLAB_01)
        (dead,) = model.by_type("IfcStructuralLoadCase")
        for name, factor in (("Down", 2.0), ("Up", -1.0)):
            combination = model.createIfcStructuralLoadGroup(
                ifcopenshell.guid.new(),
                Name=name,
                PredefinedType="LOAD_COMBINATION",
                ActionType="NOTDEFINED",
                ActionSource="NOTDEFINED",
                Purpose="ULS",
            )
            model.createIfcRelAssignsToGroupByFactor(
                ifcopenshell.guid.new(),
                RelatedObjects=[dead],
                RelatingGroup=combination,
                Factor=factor,
            )
        path = str(directory / "slab.ifc")
        model.write(path)
        return _analyse(path, directory / "out", mesh_size=0.5)

    def test_each_span_moment_from_live_on_that_span(self, two_span):
        left = two_span.members("curve")[0]
        moments = two_span.location_envelope(left, "ULS")["section_forces"]["Mf1_Nm"]
        span = int(np.argmin(moments["min"]))
        support = int(np.argmax(moments["max"]))
        names = two_span.combination_names
        assert names([moments["min_from"][span]]) == ["ULS-2"]
        assert names([moments["max_from"][support]]) == ["ULS-4"]
        # The span moment and the support moment of one combination are less
        assert moments["min"][span] < 0 < moments["max"][support]

    def test_both_spans_alike(self, two_span):
        left, right = two_span.members("curve")
        for key in ("section_forces", "deflected_shapes"):
            field = "Mf1_Nm" if key == "section_forces" else "uz_m"
            a = two_span.location_envelope(left, "SLS")[key][field]
            b = two_span.location_envelope(right, "SLS")[key][field]
            # At the end supports, a moment of noise (a tenth of a N·m)
            noise = 1e-4 * max(abs(v) for v in a["min"])
            assert a["min"] == pytest.approx(b["min"][::-1], rel=1e-3, abs=noise)

    def test_deflection_envelope_is_the_combinations(self, two_span):
        """Its smallest uz is SLS-2's along the left span, worked out from
        the cases."""
        (left, _) = two_span.members("curve")
        envelope = two_span.location_envelope(left, "SLS")["deflected_shapes"]["uz_m"]
        (_, _, values) = two_span.deflections("uz_m", combination="SLS-2")[0]
        middle = len(values) // 2
        assert envelope["min"][middle] == pytest.approx(values[middle], rel=1e-5)
        assert two_span.combination_names([envelope["min_from"][middle]]) == ["SLS-2"]

    def test_surface_fields(self, slab):
        ((member, _, _, dead),) = slab.surface_forces("mx_Nm_per_m", "Dead")
        ((_, _, _, largest, names),) = slab.surface_envelope("mx_Nm_per_m", "max")
        k = int(np.argmax(dead))
        assert largest[k] == pytest.approx(2.0 * dead[k], rel=1e-5)
        assert names[k] == "Down"
        ((_, _, _, smallest, names),) = slab.surface_envelope(
            "mx_Nm_per_m", "min", "ULS"
        )
        assert smallest[k] == pytest.approx(-dead[k], rel=1e-5)
        assert names[k] == "Up"

    def test_reactions(self, two_span):
        middle = max(
            two_span.results["supports"],
            key=lambda s: s["by_load_combination"]["ULS-4"]["fz_N"],
        )
        fz = middle["location_envelopes"]["by_purpose"]["ULS"]["reactions"]["fz_N"]
        assert two_span.combination_names([fz["max_from"]]) == ["ULS-4"]
        assert fz["max"] == pytest.approx(
            middle["by_load_combination"]["ULS-4"]["fz_N"]
        )

    def test_render_refuses_what_an_envelope_cannot_draw(self, two_span, slab):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        for options, message in (
            ({"field": "Mf1", "combination": "ULS-1"}, "give no load case"),
            ({"field": "displacement"}, r"the reactions \(--reactions\)"),
            ({"field": "Mf1", "loads": True}, "no one combination"),
        ):
            with pytest.raises(ValueError, match=message):
                render(two_span, envelope="both", off_screen=True, **options)
        with pytest.raises(ValueError, match="max or min"):
            render(slab, field="mx", envelope="both", off_screen=True)
        with pytest.raises(ValueError, match="'QP'"):
            render(two_span, field="Mf1", envelope="max", purpose="QP", off_screen=True)

    def test_the_caption_and_curves_name_the_combinations(self, two_span):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import (
            _envelope_curves,
            _value_label,
            render,
        )

        plotter = render(
            two_span,
            field="Mf1",
            envelope="both",
            purpose="ULS",
            off_screen=True,
            window_size=(64, 64),
        )
        text = _text(plotter)
        plotter.close()
        assert "Largest and smallest at each point" in text
        assert "Purpose ULS" in text
        curves = _envelope_curves(two_span, "Mf1", "both", "ULS")
        assert [c[6][0] for c in curves] == ["max", "min", "max", "min"]
        values, (_, names) = curves[1][5], curves[1][6]
        k = int(np.argmin(values))
        assert _value_label(values[k] * 1e-3, names, k).endswith("(ULS-2)")

    def test_reaction_envelope(self, two_span):
        """balrobs (2026-12-21): plot --reactions --envelope both --purpose
        SLS. The middle support takes most with Live on both spans."""
        from ifc_structural_mechanics.visualization.plot import _reaction_envelope

        forces, moments = _reaction_envelope(two_span.results, "both", "SLS", None)
        middle = max(forces, key=lambda f: f[5])
        assert (middle[2], middle[3], middle[4]) == ("Fz", "max", "SLS-4")
        supports = two_span.results["supports"]
        assert middle[5] == pytest.approx(
            max(s["by_load_combination"]["SLS-4"]["fz_N"] for s in supports)
        )
        assert {f[3] for f in forces} == {"max", "min"}
        # Pinned: no moments, and none of round-off size
        assert moments == []
        (only_max, _) = _reaction_envelope(two_span.results, "max", None, None)
        assert {f[3] for f in only_max} == {"max"}

    def test_reactions_alone_are_drawn(self, two_span):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        plotter = render(
            two_span,
            reactions=True,
            envelope="both",
            purpose="SLS",
            off_screen=True,
            window_size=(64, 64),
        )
        text = _text(plotter)
        plotter.close()
        assert "Reaction components (green) in global axes" in text
        assert "largest and smallest of each" in text

    def test_a_deflection_of_one_combination(self, two_span):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        plotter = render(
            two_span,
            field="uz",
            combination="SLS-4",
            off_screen=True,
            window_size=(64, 64),
        )
        text = _text(plotter)
        plotter.close()
        assert "Displacement uz" in text and "along global Z" in text


def test_missing_files_are_reported(tmp_path):
    with pytest.raises(FileNotFoundError, match="analysis.inp"):
        AnalysisOutput(str(tmp_path))


def test_the_directory_of_several_analysis_models_names_them(tmp_path):
    for name in ("Second", "First"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "results.json").write_text("{}")
    (tmp_path / "intermediate").mkdir()
    with pytest.raises(FileNotFoundError, match="each of: First, Second$"):
        AnalysisOutput(str(tmp_path))


class TestPicture:
    """Drawn off screen; skipped where PyVista cannot render."""

    @pytest.fixture(autouse=True)
    def _can_render(self):
        pv = pytest.importorskip("pyvista")
        try:
            plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
            plotter.screenshot()
            plotter.close()
        except Exception as error:  # noqa: BLE001 - any failure means no rendering
            pytest.skip(f"PyVista cannot render here: {error}")

    @pytest.mark.parametrize(
        "options",
        [
            {},
            {"field": "von_mises", "edges": True},
            {"field": "Mf1", "reactions": True, "loads": True},
            {"reaction_components": "global"},
            {"combination": "DCon1", "field": "Vf1"},
            {"axes": True},
        ],
    )
    def test_writes_a_png(self, beam_01, tmp_path, options):
        from ifc_structural_mechanics.visualization.plot import plot

        path = str(tmp_path / "picture.png")
        assert (
            plot(beam_01.directory, screenshot=path, window_size=(400, 300), **options)
            == path
        )
        with open(path, "rb") as fh:
            assert fh.read(8) == b"\x89PNG\r\n\x1a\n"

    def test_loads_are_drawn_on_the_undeformed_model(self, slab_01):
        """A deformed shape moved away from the loads and hid them (p3q)."""
        from ifc_structural_mechanics.visualization.plot import render

        plotter = render(slab_01, loads=True, off_screen=True, window_size=(64, 64))
        datasets = [
            actor.mapper.dataset
            for actor in plotter.actors.values()
            if getattr(getattr(actor, "mapper", None), "dataset", None) is not None
        ]
        text = _text(plotter)
        plotter.close()
        mesh = slab_01.mesh.points
        (shells,) = [
            d
            for d in datasets
            if getattr(d, "n_faces_strict", 0) and d.n_points == len(mesh)
        ]
        assert "value" not in shells.point_data
        assert shells.points == pytest.approx(mesh)
        assert "Model drawn undeformed, with the loads" in text
        assert "Deformation drawn" not in text

    @pytest.mark.parametrize("field", ["mx", "nxy", "vy"])
    def test_surface_forces(self, slab_01, tmp_path, field):
        from ifc_structural_mechanics.visualization.plot import plot

        path = str(tmp_path / "picture.png")
        assert (
            plot(
                slab_01.directory,
                screenshot=path,
                window_size=(400, 300),
                field=field,
                edges=True,
            )
            == path
        )

    def test_surface_moment_caption(self, slab_01):
        """slab_01 is clamped along one edge: hogging there, the top (z) side
        in tension, so mx is largest there and positive; sagging between."""
        import pyvista as pv

        from ifc_structural_mechanics.visualization.plot import _draw_surface_forces

        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        caption = _draw_surface_forces(plotter, slab_01, "mx", "Dead", None, False)
        plotter.close()
        ((member, _, _, values),) = slab_01.surface_forces("mx_Nm_per_m", "Dead")
        assert values.max() > -values.min() > 0
        assert caption[:2] == [
            f"Largest mx {values.max() * 1e-3:.4g} kN·m/m ({member['id']})",
            f"Smallest mx {values.min() * 1e-3:.4g} kN·m/m ({member['id']})",
        ]
        assert "positive when the z side is in tension" in caption[2]

    def test_a_mode_has_no_surface_forces(self, slab_01):
        from ifc_structural_mechanics.visualization.plot import render

        with pytest.raises(ValueError, match="per unit width"):
            render(slab_01, field="mx", mode=1, off_screen=True)

    @pytest.mark.loads_differ  # building_01: W-LOD-015
    def test_shells_are_not_shaded_across_their_corners(self, tmp_path):
        """A node where a wall meets a slab is lit as part of each, not with
        the mean of their normals, which drew a band like a crack along the
        joint (er0). Not structure_01: its wall and slab share no node."""
        from ifc_structural_mechanics.visualization.plot import render

        output = _analyse(BUILDING_01, tmp_path, mesh_size=2.0)
        plotter = render(output, off_screen=True, window_size=(400, 300))
        (shells,) = [
            actor.mapper.dataset
            for actor in plotter.actors.values()
            if getattr(getattr(actor, "mapper", None), "dataset", None) is not None
            and getattr(actor.mapper.dataset, "n_faces_strict", 0)
            and "value" in actor.mapper.dataset.point_data
        ]
        plotter.close()
        triangles = shells.faces.reshape(-1, 4)[:, 1:]
        corners = shells.points[triangles]
        faces = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        faces /= np.linalg.norm(faces, axis=1)[:, None]
        normals = shells.point_data["Normals"][triangles]
        alignment = np.abs(np.einsum("tij,tj->ti", normals, faces))
        assert alignment.min() > np.cos(np.radians(30))

    @pytest.mark.loads_differ  # building_01: W-LOD-015
    def test_local_axes_of_curve_and_surface_members(self, tmp_path):
        """At the middle of each member, in the axes results.json gives:
        to tell which side of a symmetric model is which (balrobs)."""
        from ifc_structural_mechanics.visualization.plot import (
            _draw_member_axes,
            _member_middle,
        )

        pv = pytest.importorskip("pyvista")
        output = _analyse(BUILDING_01, tmp_path, mesh_size=2.0)
        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        caption = _draw_member_axes(plotter, output, 10.0)
        plotter.close()
        assert caption == [
            "Local axes: x, 1, 2 of curve members and x, y, z of surface "
            "members (red, green, blue)"
        ]
        slab = next(
            m
            for m in output.members("surface")
            if abs(m["surface_axes"]["z"][2]) > 0.99
        )
        middle = _member_middle(output, slab)
        assert any(np.allclose(middle, p) for p in output.mesh.points)

    def test_command(self, beam_01, tmp_path):
        from click.testing import CliRunner

        from ifc_structural_mechanics.cli.commands import cli

        path = str(tmp_path / "picture.png")
        result = CliRunner().invoke(
            cli,
            [
                "plot",
                beam_01.directory,
                "--field",
                "Mf1",
                "--reactions",
                "--axes",
                "--screenshot",
                path,
                "--size",
                "400x300",
            ],
        )
        assert result.exit_code == 0, result.output
        assert os.path.getsize(path) > 0

    def test_command_draws_reaction_components(self, beam_01, tmp_path):
        from click.testing import CliRunner

        from ifc_structural_mechanics.cli.commands import cli

        path = str(tmp_path / "components.png")
        result = CliRunner().invoke(
            cli,
            [
                "plot",
                beam_01.directory,
                "--reaction-components",
                "support",
                "--screenshot",
                path,
                "--size",
                "400x300",
            ],
        )
        assert result.exit_code == 0, result.output
        assert os.path.getsize(path) > 0

    def test_command_reports_a_case_it_does_not_have(self, beam_01):
        from click.testing import CliRunner

        from ifc_structural_mechanics.cli.commands import cli

        result = CliRunner().invoke(
            cli, ["plot", beam_01.directory, "--case", "Live", "--screenshot", "x.png"]
        )
        assert result.exit_code != 0
        assert "No load case 'Live'" in result.output


class TestReactionNoise:
    """A support that carries nothing is not drawn with its round-off (hmy)."""

    @staticmethod
    def _results(key, name, forces):
        return {
            "supports": [
                {
                    "position_m": [4.0 * i, 0.0, 0.0],
                    key: {name: {"fx_N": f[0], "fy_N": f[1], "fz_N": f[2]}},
                }
                for i, f in enumerate(forces)
            ]
        }

    def test_round_off_is_left_out(self):
        """Robert's Gerber beam, Dead Load: the support at x = 0 carries
        nothing and reported 5.8e-9 kN, which was drawn and labelled."""
        from ifc_structural_mechanics.visualization.plot import _carried_reactions

        results = self._results(
            "by_load_case",
            "Dead Load",
            [
                (-5.237656e-06, -1.793673e-06, 1.574091e-06),
                (-2.086531e-09, -1.191895e-05, 50000.003),
                (-2.69608e-09, -2.95353e-08, 50000.003),
            ],
        )
        tails, vectors, idle = _carried_reactions(results, "Dead Load", None)
        assert [tuple(p) for p in tails] == [(4.0, 0.0, 0.0), (8.0, 0.0, 0.0)]
        assert [v[2] for v in vectors] == [50000.003, 50000.003]
        assert idle == 1

    def test_small_reactions_that_are_results_are_kept(self):
        from ifc_structural_mechanics.visualization.plot import _carried_reactions

        results = self._results(
            "by_load_combination", "ULS", [(0.0, 0.0, 1.0), (0.0, 0.0, 1e5)]
        )
        tails, vectors, idle = _carried_reactions(results, None, "ULS")
        assert len(vectors) == 2 and idle == 0

    def test_no_load_draws_nothing(self):
        from ifc_structural_mechanics.visualization.plot import _carried_reactions

        results = self._results("by_load_case", "Empty", [(0.0, 0.0, 0.0)] * 2)
        assert _carried_reactions(results, "Empty", None) == ([], [], 2)


class TestReactionComponents:
    """Reactions split along axes (Robert, 2026-12-03): how much a support
    takes in its sliding and normal directions."""

    # A slab edge sloping at 30 degrees about global x: the support's z is the
    # slab's normal, its y runs up the slope and is free to slide
    _C, _S = np.cos(np.radians(30.0)), np.sin(np.radians(30.0))

    def _results(self):
        axes = {"x": [1.0, 0.0, 0.0], "y": [0.0, self._C, self._S]}
        axes["z"] = list(np.cross(axes["x"], axes["y"]))
        normal = 1000.0
        force = normal * np.array(axes["z"])
        return {
            "supports": [
                {
                    "position_m": [0.0, 0.0, 0.0],
                    "axes": axes,
                    "by_load_case": {
                        "Dead": dict(zip(("fx_N", "fy_N", "fz_N"), force))
                    },
                    "by_load_case_in_axes": {
                        "Dead": {"fx_N": 0.0, "fy_N": 3e-10, "fz_N": normal}
                    },
                },
                {
                    "position_m": [4.0, 0.0, 0.0],
                    "by_load_case": {
                        "Dead": {"fx_N": 200.0, "fy_N": 0.0, "fz_N": 500.0}
                    },
                },
            ]
        }

    def test_in_the_supports_axes_the_freed_direction_carries_nothing(self):
        from ifc_structural_mechanics.visualization.plot import _reaction_components

        points, parts, names, idle = _reaction_components(
            self._results(), "Dead", None, "support"
        )
        assert names == ["Fz", "Fx", "Fz"]
        assert parts[0] == pytest.approx([0.0, -500.0, 1000.0 * self._C])
        # The support with no axes of its own is split along the global ones
        assert parts[1] == pytest.approx([200.0, 0.0, 0.0])
        assert [tuple(p) for p in points] == [(0, 0, 0), (4, 0, 0), (4, 0, 0)]
        assert idle == 0

    def test_in_global_axes(self):
        from ifc_structural_mechanics.visualization.plot import _reaction_components

        _, parts, names, _ = _reaction_components(
            self._results(), "Dead", None, "global"
        )
        assert names == ["Fy", "Fz", "Fx", "Fz"]
        assert sum(parts[:2]) == pytest.approx([0.0, -500.0, 1000.0 * self._C])

    def test_a_combination_uses_its_own_values(self):
        from ifc_structural_mechanics.visualization.plot import _reaction_components

        results = self._results()
        for support in results["supports"]:
            for key in [k for k in support if k.startswith("by_load_case")]:
                support[key.replace("load_case", "load_combination")] = {
                    "ULS": support.pop(key)["Dead"]
                }
        _, _, names, _ = _reaction_components(results, None, "ULS", "support")
        assert names == ["Fz", "Fx", "Fz"]


class TestReactionMoments:
    """Reaction moments at supports that hold or spring a rotation, as curved
    arrows (Robert, 2026-12-05), or straight ones for their components."""

    @staticmethod
    def _results(key="by_load_case", name="Dead"):
        def values(force, moment):
            names = ("fx_N", "fy_N", "fz_N", "mx_Nm", "my_Nm", "mz_Nm")
            return {name: dict(zip(names, list(force) + list(moment)))}

        return {
            "supports": [
                # Clamped end of a beam along x: a moment about y
                {
                    "position_m": [0.0, 0.0, 0.0],
                    "restrained": ["tx", "ty", "tz", "rx", "ry", "rz"],
                    "moments": "solver",
                    key: values((1e-9, 0.0, 14414.5), (-4.9e-10, -12943.0, 1e-10)),
                },
                # Pinned line support: the moment of its forces about its middle
                {
                    "position_m": [6.0, 0.0, 0.0],
                    "restrained": ["tx", "ty", "tz"],
                    "moments": "none_restrained",
                    key: values((0.0, 0.0, 14414.5), (500.0, 0.0, 0.0)),
                },
                # Rotational spring
                {
                    "position_m": [3.0, 4.0, 0.0],
                    "restrained": ["tx", "ty", "tz"],
                    "springs": [{"kind": "rotation", "direction": [1, 0, 0]}],
                    "moments": "springs",
                    "axes": {
                        "x": [0.0, 1.0, 0.0],
                        "y": [-1.0, 0.0, 0.0],
                        "z": [0.0, 0.0, 1.0],
                    },
                    key: values((0.0, 0.0, 100.0), (2000.0, 0.0, 0.0)),
                    key + "_in_axes": values((0.0, 0.0, 100.0), (0.0, -2000.0, 0.0)),
                },
                # Clamped, but its moments could not be had
                {
                    "position_m": [0.0, 4.0, 0.0],
                    "restrained": ["tx", "ty", "tz", "ry"],
                    "moments": "not_computed",
                    key: {name: {"fx_N": 0.0, "fy_N": 0.0, "fz_N": 10.0}},
                },
            ]
        }

    def test_moments_of_supports_holding_a_rotation(self):
        from ifc_structural_mechanics.visualization.plot import _reaction_moments

        points, moments, names, unknown = _reaction_moments(
            self._results(), "Dead", None
        )
        assert [tuple(p) for p in points] == [(0, 0, 0), (3, 4, 0)]
        assert moments[0] == pytest.approx([-4.9e-10, -12943.0, 1e-10])
        assert moments[1] == pytest.approx([2000.0, 0.0, 0.0])
        assert names == ["M", "M"]
        assert unknown == 1

    def test_components_leave_out_round_off(self):
        from ifc_structural_mechanics.visualization.plot import _reaction_moments

        _, moments, names, _ = _reaction_moments(
            self._results(), "Dead", None, "global"
        )
        assert names == ["My", "Mx"]
        assert moments[0] == pytest.approx([0.0, -12943.0, 0.0])

    def test_components_in_the_supports_axes(self):
        from ifc_structural_mechanics.visualization.plot import _reaction_moments

        _, moments, names, _ = _reaction_moments(
            self._results("by_load_combination", "ULS"), None, "ULS", "support"
        )
        assert names == ["My", "My"]
        # -2000 along the support's y, which is global -x
        assert moments[1] == pytest.approx([2000.0, 0.0, 0.0])

    def test_components_are_straight_double_headed_arrows(self):
        """0li: with --reaction-components a moment is an arrow along each
        component, by the right-hand rule, shorter and thinner than the
        forces; arcs about three axes at a support crowded it."""
        from types import SimpleNamespace

        pv = pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization import plot

        # The supports lie in z = 0: the moments about x and y are not
        # along the axis the model is flat in
        results = self._results()
        places = [s["position_m"] for s in results["supports"]]
        output = SimpleNamespace(
            results=results, mesh=SimpleNamespace(points=np.array(places, float))
        )
        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        caption = plot._draw_reaction_moments(
            plotter, output, "Dead", None, "global", 10.0
        )
        meshes = [
            actor.mapper.dataset
            for actor in plotter.actors.values()
            if getattr(getattr(actor, "mapper", None), "dataset", None) is not None
        ]
        plotter.close()
        assert caption == [
            "Reaction moment components (green, double-headed, right-hand rule), "
            "largest 12.94 kN·m",
            "Moments not known at 1 support holding a rotation",
        ]
        (shafts,) = [m for m in meshes if m.n_lines]
        ends = shafts.points.reshape(2, -1, 3)
        along = ends[1] - ends[0]
        # My -12943 at the origin points along -y; Mx 2000 at (3, 4, 0) along +x
        assert along[0] / np.linalg.norm(along[0]) == pytest.approx([0, -1, 0])
        assert along[1] / np.linalg.norm(along[1]) == pytest.approx([1, 0, 0])
        longest = plot._MOMENT_VECTOR_SHARE * plot._ARROW_SHARE * 10.0
        assert np.linalg.norm(along, axis=1).max() < longest
        # Two heads on each
        (heads,) = [m for m in meshes if m.n_cells and not m.n_lines]
        assert heads.n_cells == 4 * pv.Cone().n_cells

    def test_a_component_across_a_plane_model_stays_an_arc(self):
        """A frame in the xz plane, seen across it: My would point at the
        viewer as a vector (portal_01), so it is an arc; Mx is a vector."""
        from types import SimpleNamespace

        pv = pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization import plot

        plane = np.array([[0.0, 0.0, 0.0], [6.0, 0.0, 0.0], [0.0, 0.0, 3.0]])
        output = SimpleNamespace(
            results=self._results(), mesh=SimpleNamespace(points=plane)
        )
        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        caption = plot._draw_reaction_moments(
            plotter, output, "Dead", None, "global", 10.0
        )
        plotter.close()
        assert caption[0] == (
            "Reaction moment components (green, curved and double-headed, "
            "right-hand rule), largest 12.94 kN·m"
        )

    def test_the_arc_turns_by_the_right_hand_rule(self):
        from ifc_structural_mechanics.visualization.plot import _moment_arc

        moment = np.array([0.0, -5.0, 0.0])
        arc, end, direction, _ = _moment_arc(np.zeros(3), moment, 1.0, 10.0)
        assert np.linalg.norm(arc, axis=1) == pytest.approx(1.0)
        turning = np.cross(arc[:-1], arc[1:]).sum(axis=0)
        assert turning @ moment > 0
        assert np.cross(end, direction) @ moment > 0

    def test_the_label_keeps_clear_of_a_force_in_its_way(self):
        """Robert's cantilever on a support turned by 20 degrees: the Fx
        label at the tail of its arrow and the My label fell on each other."""
        from ifc_structural_mechanics.visualization.plot import _moment_arc

        moment = np.array([0.0, -20000.0, 0.0])
        _, _, _, usual = _moment_arc(np.zeros(3), moment, 1.0, 10.0)
        tail = usual / np.linalg.norm(usual)
        arc, _, _, label = _moment_arc(np.zeros(3), moment, 1.0, 10.0, [tail])
        assert np.linalg.norm(arc, axis=1) == pytest.approx(1.0)
        assert label @ tail < 0
        # Nothing in the way: the label stays where it was
        _, _, _, same = _moment_arc(
            np.zeros(3), moment, 1.0, 10.0, [np.array([0.0, 0.0, 1.0])]
        )
        assert same == pytest.approx(usual)


class TestColourRange:
    """--clim: a range of colours of one's own (o34). sliver_shell's 644 MPa at
    its base plate left the shell one colour on a 0-644 scale."""

    @staticmethod
    def _colours(plotter):
        """The scalar range and lookup table of each mesh coloured by value."""
        import pyvista

        found = []
        for actor in plotter.actors.values():
            # A 2D actor's mapper (PyVista 0.49 lists it) shows scalars by default
            mapper = getattr(actor, "mapper", None)
            if not isinstance(mapper, pyvista.DataSetMapper):
                continue
            if not mapper.GetScalarVisibility():
                continue
            found.append((tuple(mapper.scalar_range), mapper.lookup_table))
        return found

    def test_von_mises_up_to_a_value_of_one_s_own(self, beam_01):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        largest = float(beam_01.von_mises("Dead").max()) / 1e6
        high = largest / 2
        plotter = render(
            beam_01,
            case="Dead",
            field="von_mises",
            clim=(None, high),
            off_screen=True,
            window_size=(64, 64),
        )
        ((scalar_range, table),) = self._colours(plotter)
        text = _text(plotter)
        plotter.close()
        assert scalar_range == pytest.approx((0.0, high))
        assert table.GetUseAboveRangeColor()
        assert not table.GetUseBelowRangeColor()
        assert f"Colours from 0 to {high:.4g} MPa" in text
        assert f"to {largest:.4g} MPa; above in magenta" in text

    def test_without_it_the_whole_range(self, beam_01):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        plotter = render(
            beam_01,
            case="Dead",
            field="von_mises",
            off_screen=True,
            window_size=(64, 64),
        )
        ((scalar_range, table),) = self._colours(plotter)
        text = _text(plotter)
        plotter.close()
        largest = float(beam_01.von_mises("Dead").max()) / 1e6
        assert scalar_range == pytest.approx((0.0, largest))
        assert not table.GetUseAboveRangeColor()
        assert "Colours from" not in text

    def test_a_field_of_either_sign_about_zero(self, slab_01):
        """One value is the high end, and its negative the low."""
        pytest.importorskip("pyvista")
        import pyvista as pv

        from ifc_structural_mechanics.visualization.plot import _draw_surface_forces

        ((_, _, _, values),) = slab_01.surface_forces("mx_Nm_per_m", "Dead")
        high = float(-values.min()) * 1e-3 / 2
        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        caption = _draw_surface_forces(
            plotter, slab_01, "mx", "Dead", None, False, clim=(None, high)
        )
        ((scalar_range, table),) = self._colours(plotter)
        plotter.close()
        assert scalar_range == pytest.approx((-high, high))
        assert table.GetUseAboveRangeColor() and table.GetUseBelowRangeColor()
        assert caption[-1].endswith("above in magenta and below in green")

    def test_a_diagram_between_two_values(self, beam_01):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        plotter = render(
            beam_01,
            case="Dead",
            field="Mf1",
            clim=(-1.0, 2.0),
            off_screen=True,
            window_size=(64, 64),
        )
        ranges = [r for r, _ in self._colours(plotter)]
        text = _text(plotter)
        plotter.close()
        assert (-1.0, 2.0) in [pytest.approx(r) for r in ranges]
        assert "Colours from -1 to 2 kN·m" in text

    def test_a_picture_with_no_field_is_refused(self, beam_01):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        with pytest.raises(ValueError, match="no"):
            render(beam_01, loads=True, clim=(None, 1.0), off_screen=True)

    def test_a_range_upside_down_is_refused(self, beam_01):
        pytest.importorskip("pyvista")
        from ifc_structural_mechanics.visualization.plot import render

        with pytest.raises(ValueError, match="below the high"):
            render(beam_01, clim=(2.0, 1.0), off_screen=True, window_size=(64, 64))

    @pytest.mark.parametrize("value", ["", "a", "1,2,3"])
    def test_the_command_refuses_what_is_not_one_or_two_numbers(self, beam_01, value):
        from click.testing import CliRunner

        from ifc_structural_mechanics.cli.commands import cli

        run = CliRunner().invoke(cli, ["plot", beam_01.directory, "--clim", value])
        assert run.exit_code == 2
        assert "MAX or MIN,MAX" in run.output
