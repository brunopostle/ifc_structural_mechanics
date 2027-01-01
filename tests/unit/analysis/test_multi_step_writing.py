"""Tests for multi-step *STEP-per-load-case writing in write_analysis_steps()."""

import io

import pytest

from ifc_structural_mechanics.analysis.boundary_condition_handling import (
    write_analysis_steps,
)
from ifc_structural_mechanics.analysis.buckling_loads import BUCKLING_LOAD_SCALE
from ifc_structural_mechanics.domain.load import LoadGroup, PointLoad
from ifc_structural_mechanics.domain.property import Material, Section
from ifc_structural_mechanics.domain.structural_member import CurveMember
from ifc_structural_mechanics.domain.structural_model import StructuralModel

# A mesh for the point loads to land on; they are never sent to a default node
NODES = {1: (0.0, 0.0, 3.0), 2: (1.0, 0.0, 3.0), 3: (0.5, 0.0, 0.0)}


def _make_model_with_load_cases(n_cases: int = 2, gravity: bool = False):
    """Build a minimal StructuralModel with n_cases load cases, each having one PointLoad."""
    model = StructuralModel(id="test_model")

    # Add a minimal curve member so material validation passes
    mat = Material(
        id="mat1",
        name="Steel",
        density=7850.0,
        elastic_modulus=210e9,
        poisson_ratio=0.3,
    )
    sec = Section.create_rectangular_section(
        id="sec1", name="Rect", width=0.1, height=0.2
    )
    member = CurveMember(
        id="m1",
        geometry=[[0, 0, 0], [1, 0, 0]],
        material=mat,
        section=sec,
    )
    model.add_member(member)

    for i in range(n_cases):
        load = PointLoad(
            id=f"load_{i}",
            magnitude=float((i + 1) * 1000),
            direction=[0, 0, -1],
            position=[float(i), 0.0, 3.0],
        )
        case = LoadGroup(id=f"lc_{i}", name=f"Case {i}", is_load_case=True)
        case.add_load(load)
        model.load_groups.append(case)

    return model


class TestMultiStepWriting:
    """write_analysis_steps() one-step-per-load-case behaviour."""

    def test_two_load_cases_produce_two_steps(self):
        """Two load cases → exactly two *STEP/*END STEP pairs."""
        model = _make_model_with_load_cases(2)
        buf = io.StringIO()
        node_coords = {1: (0.0, 0.0, 3.0), 2: (1.0, 0.0, 3.0)}
        write_analysis_steps(buf, model, node_coords=node_coords)
        text = buf.getvalue()

        assert text.count("*STEP") == 2
        assert text.count("*END STEP") == 2
        assert text.count("*STATIC") == 2

    def test_each_step_has_correct_load_comment(self):
        """Each step is annotated with its load case name."""
        model = _make_model_with_load_cases(2)
        buf = io.StringIO()
        write_analysis_steps(buf, model, node_coords=NODES)
        text = buf.getvalue()

        assert "** Load Case: Case 0" in text
        assert "** Load Case: Case 1" in text

    def test_gravity_adds_extra_step(self):
        """When gravity=True and load cases exist, a third gravity step is written."""
        model = _make_model_with_load_cases(2)
        buf = io.StringIO()
        write_analysis_steps(buf, model, gravity=True, node_coords=NODES)
        text = buf.getvalue()

        assert text.count("*STEP") == 3
        assert text.count("*END STEP") == 3
        assert "** Gravity (self-weight)" in text
        assert "GRAV" in text

    def test_gravity_step_has_no_cload(self):
        """The gravity step must not repeat *CLOAD loads."""
        model = _make_model_with_load_cases(1)
        buf = io.StringIO()
        write_analysis_steps(buf, model, gravity=True, node_coords=NODES)
        text = buf.getvalue()

        # Split on steps
        steps = text.split("*END STEP")
        gravity_step = steps[-2]  # last step before final empty fragment
        assert "*CLOAD" not in gravity_step.replace("*CLOAD, OP=NEW", "")
        assert "GRAV" in gravity_step

    def test_every_step_clears_earlier_loads(self):
        """Each step starts by removing loads carried over from earlier steps.

        CalculiX keeps loads active from step to step, so without the reset a
        load case would be reported as the sum of itself and those before it.
        """
        model = _make_model_with_load_cases(2)
        buf = io.StringIO()
        write_analysis_steps(buf, model, gravity=True, node_coords=NODES)
        steps = buf.getvalue().split("*END STEP")[:-1]

        assert len(steps) == 3
        for step in steps:
            body = step[step.index("*STATIC") :]
            reset = body.index("*CLOAD, OP=NEW")
            assert "*DLOAD, OP=NEW" in body
            # No load data line may come before the reset
            assert "GRAV" not in body[:reset]

    def test_no_load_cases_falls_back_to_single_step(self):
        """Without load cases, a single combined step is written (backward compat)."""
        model = StructuralModel(id="test_model")
        mat = Material(
            id="mat1",
            name="Steel",
            density=7850.0,
            elastic_modulus=210e9,
            poisson_ratio=0.3,
        )
        sec = Section.create_rectangular_section(
            id="s1", name="R", width=0.1, height=0.2
        )
        member = CurveMember(
            id="m1", geometry=[[0, 0, 0], [1, 0, 0]], material=mat, section=sec
        )
        model.add_member(member)

        # Add a non-load-case group
        sub = LoadGroup(id="sg1", name="Sub-group", is_load_case=False)
        load = PointLoad(
            id="p1", magnitude=500.0, direction=[0, 0, -1], position=[0.5, 0, 0]
        )
        sub.add_load(load)
        model.load_groups.append(sub)

        buf = io.StringIO()
        write_analysis_steps(buf, model, node_coords=NODES)
        text = buf.getvalue()

        assert text.count("*STEP") == 1
        assert text.count("*END STEP") == 1

    def test_gravity_only_single_step(self):
        """gravity=True with no load cases → single step with GRAV."""
        model = StructuralModel(id="test_model")
        mat = Material(
            id="m1", name="S", density=7850.0, elastic_modulus=210e9, poisson_ratio=0.3
        )
        sec = Section.create_rectangular_section(
            id="s1", name="R", width=0.1, height=0.2
        )
        model.add_member(
            CurveMember(
                id="c1", geometry=[[0, 0, 0], [1, 0, 0]], material=mat, section=sec
            )
        )

        buf = io.StringIO()
        write_analysis_steps(buf, model, gravity=True, node_coords=NODES)
        text = buf.getvalue()

        assert text.count("*STEP") == 1
        assert "GRAV" in text


def _grav_lines(text: str):
    """The ``*DLOAD`` gravity lines: [(acceleration, direction)]."""
    lines = []
    for line in text.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 6 and parts[1] == "GRAV":
            lines.append((float(parts[2]), [float(value) for value in parts[3:]]))
    return lines


class TestSelfWeightOfALoadCase:
    """``SelfWeightCoefficients`` puts the members' weight in the case's own step."""

    def _steps(self, model, **kwargs):
        buf = io.StringIO()
        write_analysis_steps(buf, model, node_coords=NODES, **kwargs)
        return buf.getvalue().split("*END STEP")[:-1]

    def test_weight_is_written_in_the_step_of_its_case_only(self):
        model = _make_model_with_load_cases(2)
        model.load_groups[0].self_weight_coefficients = [0.0, 0.0, -1.0]
        first, second = self._steps(model)
        assert _grav_lines(first) == [(9.81, [0.0, 0.0, -1.0])]
        assert "*CLOAD\n" in first
        assert _grav_lines(second) == []

    def test_coefficients_scale_and_turn_it(self):
        model = _make_model_with_load_cases(1)
        model.load_groups[0].self_weight_coefficients = [0.0, -0.3, -0.4]
        ((size, direction),) = _grav_lines(self._steps(model)[0])
        assert size == 9.81 * 0.5
        assert direction == [0.0, -0.6, -0.8]

    def test_case_with_nothing_but_self_weight_has_a_step(self):
        model = _make_model_with_load_cases(1)
        only_weight = LoadGroup(id="dead", name="Dead", is_load_case=True)
        only_weight.self_weight_coefficients = [0.0, 0.0, -1.0]
        model.load_groups.append(only_weight)
        steps = self._steps(model)
        assert len(steps) == 2
        assert "** Load Case: Dead" in steps[1]
        assert _grav_lines(steps[1]) == [(9.81, [0.0, 0.0, -1.0])]
        assert "WARNING: No loads written" not in steps[1]

    def test_zero_coefficients_are_no_self_weight(self):
        model = _make_model_with_load_cases(1)
        model.load_groups[0].self_weight_coefficients = [0.0, 0.0, 0.0]
        empty = LoadGroup(id="none", name="None", is_load_case=True)
        empty.self_weight_coefficients = [0.0, 0.0, 0.0]
        model.load_groups.append(empty)
        steps = self._steps(model)
        assert len(steps) == 1
        assert _grav_lines(steps[0]) == []

    def test_gravity_asked_for_stays_a_case_of_its_own(self):
        model = _make_model_with_load_cases(1)
        model.load_groups[0].self_weight_coefficients = [0.0, 0.0, -1.0]
        steps = self._steps(model, gravity=True)
        assert len(steps) == 2
        assert "** Gravity (self-weight)" in steps[1]
        assert [_grav_lines(step) for step in steps] == [[(9.81, [0.0, 0.0, -1.0])]] * 2

    def test_buckling_step_has_the_weight_of_its_case(self):
        """A buckling step per load case, with its own weight (bqj)."""
        model = _make_model_with_load_cases(2)
        model.load_groups[0].self_weight_coefficients = [0.0, 0.0, -1.0]
        model.load_groups[1].self_weight_coefficients = [0.0, 0.0, -0.5]
        steps = self._steps(model, analysis_type="linear_buckling")
        assert [_grav_lines(step) for step in steps] == [
            [(pytest.approx(9.81 * BUCKLING_LOAD_SCALE), [0.0, 0.0, -1.0])],
            [(pytest.approx(9.81 / 2 * BUCKLING_LOAD_SCALE), [0.0, 0.0, -1.0])],
        ]

    def test_weight_on_support_nodes_is_recorded(self):
        """The reactions need what each step puts on the support nodes."""
        model = _make_model_with_load_cases(1)
        model.load_groups[0].self_weight_coefficients = [0.0, 0.0, -1.0]
        model.support_nodes = {"s": {"nodes": [1]}}
        model.analysis_element_to_member = {1: "m1"}
        buf = io.StringIO()
        write_analysis_steps(
            buf,
            model,
            node_coords=NODES,
            elements_data={1: {"type": "B31", "nodes": [1, 2]}},
        )
        weight = 7850.0 * 0.1 * 0.2 * 9.81
        (total,) = model.applied_load_totals
        assert total[2] == pytest.approx(-1000.0 - weight)
        # The point load is at node 1, with half of the one element's weight
        (on_supports,) = model.support_node_loads
        assert on_supports[1][2] == pytest.approx(-1000.0 - weight / 2)
