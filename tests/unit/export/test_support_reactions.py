"""The reaction at each support in results.json."""

import numpy as np
import pytest

from ifc_structural_mechanics.analysis.plausibility import balance_warnings
from ifc_structural_mechanics.domain.property import Material, Section, Thickness
from ifc_structural_mechanics.domain.result import ReactionForceResult
from ifc_structural_mechanics.domain.structural_connection import PointConnection
from ifc_structural_mechanics.domain.structural_member import (
    CurveMember,
    SurfaceMember,
)
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from ifc_structural_mechanics.export.results_exporter import ResultsExporter

RIGID = 1e20
LENGTH = 5.0


def _material():
    return Material(
        id="m", name="Steel", density=7850.0, elastic_modulus=210e9, poisson_ratio=0.3
    )


def _beam(member_id="beam", start=(0, 0, 0), end=(LENGTH, 0, 0)):
    member = CurveMember(
        id=member_id,
        geometry=[list(start), list(end)],
        material=_material(),
        section=Section.create_rectangular_section("s", "r", width=0.2, height=0.3),
    )
    return member


def _support(connection_id, position, members=("beam",)):
    support = PointConnection(connection_id, [float(c) for c in position])
    support.ifc_guid = f"guid-{connection_id}"
    for member_id in members:
        support.connect_member(member_id)
    return support


def _record(element_id, distance, centre, force, moment, case="Dead"):
    return {
        "element_id": element_id,
        "load_case": case,
        "position": 0.0,
        "distance": distance,
        "centre": list(centre),
        "force": list(force),
        "moment": list(moment),
    }


def _export(model, node_forces, section_forces=(), case="Dead", node_moments=None):
    steps = [{"load_case": case, "forces": node_forces}]
    results = {
        "displacement": [],
        "stress": [],
        "reaction": [],
        "section_forces": list(section_forces),
        "support_node_forces": steps,
    }
    if node_moments is not None:
        results["support_node_moments"] = [{"load_case": case, "moments": node_moments}]
    return ResultsExporter(model, results)._supports()


def _global(model, node_forces, node_moments=None, case="Dead"):
    """The whole reaction of one load case, as the exporter gives it."""
    total = ReactionForceResult(reference_element="TOTAL")
    whole = sum((np.array(f, dtype=float) for f in node_forces.values()), np.zeros(3))
    total.set_forces([float(v) for v in whole])
    total.add_metadata("load_case", case)
    results = {
        "displacement": [],
        "stress": [],
        "reaction": [total],
        "section_forces": [],
        "support_node_forces": [{"load_case": case, "forces": node_forces}],
    }
    if node_moments is not None:
        results["support_node_moments"] = [{"load_case": case, "moments": node_moments}]
    return ResultsExporter(model, results)._global_reactions()["total"]


def _model(*supports, members=None):
    model = StructuralModel(id="model")
    for member in members if members is not None else [_beam()]:
        model.add_member(member)
    for support, _ in supports:
        model.add_connection(support)
    model.support_nodes = {
        support.id: record for support, record in supports if record is not None
    }
    return model


class TestForces:
    def test_forces_of_a_supports_nodes_are_summed(self):
        """A beam and a shell node at one point are one support."""
        support = _support("a", (0, 0, 0))
        model = _model((support, {"nodes": {1: (0, 0, 0), 7: (0, 0, 0)}, "dofs": [3]}))

        (entry,) = _export(
            model, {1: [1.0, 2.0, 30.0], 7: [0.0, 0.0, 12.0], 9: [5, 5, 5]}
        )

        assert entry["ifc_guid"] == "guid-a"
        assert entry["type"] == "point"
        assert entry["position_m"] == [0.0, 0.0, 0.0]
        assert entry["restrained"] == ["tz"]
        reaction = entry["by_load_case"]["Dead"]
        assert (reaction["fx_N"], reaction["fy_N"], reaction["fz_N"]) == (1, 2, 42)
        assert reaction["resultant_N"] == pytest.approx(np.sqrt(1 + 4 + 42**2))

    def test_skew_support_names_what_it_holds_in_its_own_axes(self):
        """A roller on a 3:4 incline holds its normal, which is no global axis."""
        support = _support("a", (0, 0, 0))
        support.local_axes = [[0.8, 0.0, 0.6], [0.0, 1.0, 0.0], [-0.6, 0.0, 0.8]]
        record = {
            "nodes": {1: (0, 0, 0)},
            "dofs": [2],
            "translations": [[0.0, 1.0, 0.0], [-0.75, 0.0, 1.0]],
            "rotations": [],
        }

        (entry,) = _export(_model((support, record)), {1: [-60.0, 0.0, 80.0]})

        assert entry["restrained"] == ["ty"]
        assert entry["restrained_in_axes"] == ["ty", "tz"]
        in_axes = entry["by_load_case_in_axes"]["Dead"]
        assert in_axes["fz_N"] == pytest.approx(100.0)
        assert in_axes["fx_N"] == pytest.approx(0.0)

    def test_load_applied_at_the_node_is_taken_off(self):
        """The solver gives the force in the structure, not the reaction.

        Measured: 100 N down on a node held vertically reads as no force
        there, and 70 N along a free direction reads as 70 N.
        """
        support = _support("a", (0, 0, 0))
        model = _model((support, {"nodes": {5: (0, 0, 0)}, "dofs": [2, 3]}))
        model.support_node_loads = [{5: [70.0, 0.0, -100.0]}]

        (entry,) = _export(model, {5: [70.0, 0.0, 0.0]})

        reaction = entry["by_load_case"]["Dead"]
        assert reaction["fx_N"] == pytest.approx(0.0)
        assert reaction["fz_N"] == pytest.approx(100.0)

    def test_global_total_is_corrected_the_same_way(self):
        support = _support("a", (0, 0, 0))
        model = _model((support, {"nodes": {5: (0, 0, 0)}, "dofs": [3]}))
        model.support_node_loads = [{5: [0.0, 0.0, -100.0]}]
        total = ReactionForceResult(reference_element="TOTAL")
        total.set_forces([0.0, 0.0, 900.0])
        total.set_moments([0.0, 0.0, 0.0])
        total.add_metadata("load_case", "Dead")
        exporter = ResultsExporter(
            model,
            {"displacement": [], "stress": [], "reaction": [total]},
        )

        for _ in range(2):  # building twice must not correct twice
            reactions = exporter._global_reactions()
        assert reactions["total"]["fz_N"] == pytest.approx(1000.0)
        assert reactions["by_load_case"]["Dead"]["fz_N"] == pytest.approx(1000.0)

    def test_global_moment_is_that_of_the_supports_about_the_origin(self):
        """Each support's force at its position; the solver has no such total."""
        left, right = _support("a", (1, 0, 0)), _support("b", (1 + LENGTH, 2, 0))
        model = _model(
            (left, {"nodes": {1: (1, 0, 0)}, "dofs": [1, 2, 3]}),
            (right, {"nodes": {2: (1 + LENGTH, 2, 0)}, "dofs": [3]}),
        )
        model.applied_load_totals = [[0.0, 0.0, -40.0]]
        model.applied_load_moments = [[-60.0, 190.0, 0.0]]

        entry = _global(model, {1: [0.0, 0.0, 10.0], 2: [0.0, 0.0, 30.0]})

        moment = (entry["mx_Nm"], entry["my_Nm"], entry["mz_Nm"])
        assert moment == pytest.approx((60.0, -10.0 - 30.0 * (1 + LENGTH), 0.0))
        assert entry["applied_moment_Nm"] == [-60.0, 190.0, 0.0]
        assert entry["moment_imbalance_Nm"] == pytest.approx(0.0, abs=1e-9)

    def test_global_moment_includes_the_moments_of_the_supports(self):
        support = _support("a", (0, 0, 0))
        model = _model((support, {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}))

        entry = _global(
            model, {1: [0.0, 0.0, 10.0]}, node_moments={1: [0.0, -25.0, 0.0]}
        )

        assert entry["my_Nm"] == pytest.approx(-25.0)
        # Nothing was recorded of the loads: there is nothing to compare with
        assert "applied_moment_Nm" not in entry
        assert "moment_imbalance_Nm" not in entry

    def test_no_global_moment_when_a_support_has_none(self):
        """A total with a support's moment missing would read as a result."""
        clamp, pin = _support("a", (0, 0, 0)), _support("b", (LENGTH, 0, 0))
        model = _model(
            (clamp, {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}),
            (pin, {"nodes": {2: (LENGTH, 0, 0)}, "dofs": [3]}),
        )
        model.applied_load_moments = [[0.0, 100.0, 0.0]]

        entry = _global(model, {1: [0.0, 0.0, 10.0], 2: [0.0, 0.0, 10.0]})

        assert entry["fz_N"] == pytest.approx(20.0)
        for key in ("mx_Nm", "my_Nm", "mz_Nm", "moment_imbalance_Nm"):
            assert key not in entry

    def test_no_global_moment_without_supports(self):
        model = _model()
        entry = _global(model, {})
        assert "mx_Nm" not in entry

    def test_node_shared_by_two_supports_is_shared_equally(self):
        # 3rm: given to the first support in the file, a symmetric slab's
        # reactions came out point-symmetric
        first, second = _support("a", (0, 0, 0)), _support("b", (0, 0, 0))
        record = {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3]}
        model = _model((first, record), (second, dict(record)))

        entries = _export(model, {1: [4.0, 0.0, 10.0]})

        assert [e["by_load_case"]["Dead"]["fz_N"] for e in entries] == [5.0, 5.0]
        assert [e["by_load_case"]["Dead"]["fx_N"] for e in entries] == [2.0, 2.0]

    def test_direction_one_support_holds_is_that_supports_alone(self):
        first, second = _support("a", (0, 0, 0)), _support("b", (0, 0, 0))
        model = _model(
            (first, {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3]}),
            (second, {"nodes": {1: (0, 0, 0)}, "dofs": [3]}),
        )

        entries = _export(model, {1: [4.0, 0.0, 10.0]})

        forces = [
            (e["by_load_case"]["Dead"]["fx_N"], e["by_load_case"]["Dead"]["fz_N"])
            for e in entries
        ]
        assert forces == [(pytest.approx(4.0), pytest.approx(5.0)), (0.0, 5.0)]

    def test_shared_node_leaves_the_other_nodes_whole(self):
        first, second = _support("a", (0, 0, 0)), _support("b", (0, 0, 0))
        model = _model(
            (first, {"nodes": {1: (0, 0, 0), 2: (1, 0, 0)}, "dofs": [1, 2, 3]}),
            (second, {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3]}),
        )

        entries = _export(model, {1: [0.0, 0.0, 10.0], 2: [0.0, 0.0, 6.0]})

        assert [e["by_load_case"]["Dead"]["fz_N"] for e in entries] == [
            pytest.approx(11.0),
            pytest.approx(5.0),
        ]

    def test_connection_that_is_not_a_support_is_left_out(self):
        support, joint = _support("a", (0, 0, 0)), _support("j", (LENGTH, 0, 0))
        model = _model(
            (support, {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3]}), (joint, None)
        )

        assert [e["id"] for e in _export(model, {1: [0.0, 0.0, 1.0]})] == ["a"]

    def test_no_supports_block_without_nodal_forces(self):
        support = _support("a", (0, 0, 0))
        model = _model((support, {"nodes": {1: (0, 0, 0)}, "dofs": [3]}))
        exporter = ResultsExporter(model, {"displacement": [], "stress": []})

        assert exporter._supports() == []


class TestLineSupport:
    def test_position_is_mid_edge_and_forces_have_a_moment_about_it(self):
        support = _support("line", (0, 0, 0))
        support.edge = [[0.0, 0.0, 0.0], [0.0, 4.0, 0.0]]
        nodes = {1: (0.0, 0.0, 0.0), 2: (0.0, 2.0, 0.0), 3: (0.0, 4.0, 0.0)}
        model = _model((support, {"nodes": nodes, "dofs": [1, 2, 3]}))

        (entry,) = _export(model, {1: [0, 0, 10.0], 2: [0, 0, 40.0], 3: [0, 0, 30.0]})

        assert entry["type"] == "line"
        assert entry["position_m"] == [0.0, 2.0, 0.0]
        assert entry["moments"] == "none_restrained"
        reaction = entry["by_load_case"]["Dead"]
        assert reaction["fz_N"] == 80.0
        # 30 N at +2 m and 10 N at -2 m along Y, both upwards
        assert reaction["mx_Nm"] == pytest.approx(2.0 * 30.0 - 2.0 * 10.0)
        assert reaction["my_Nm"] == pytest.approx(0.0)

    def test_reaction_is_also_given_in_the_supports_own_axes(self):
        support = _support("line", (0, 0, 0))
        support.edge = [[0.0, 0.0, 0.0], [0.0, 4.0, 0.0]]
        support.local_axes = [[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]]
        model = _model((support, {"nodes": {1: (0.0, 2.0, 0.0)}, "dofs": [1, 2, 3]}))

        (entry,) = _export(model, {1: [3.0, 5.0, 7.0]})

        assert entry["axes"]["x"] == [0.0, 1.0, 0.0]
        local = entry["by_load_case_in_axes"]["Dead"]
        assert (local["fx_N"], local["fy_N"], local["fz_N"]) == (5.0, 7.0, 3.0)
        assert "resultant_N" not in local


class TestMoments:
    """The solver's forces on the expanded nodes, or else member end forces."""

    FIXED = {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}

    def _cantilever(self, support_at_start=True):
        beam = _beam()
        beam.analysis_element_ids = [1, 2]
        position = (0, 0, 0) if support_at_start else (LENGTH, 0, 0)
        return beam, _support("a", position)

    def test_support_at_the_start_of_a_member(self):
        """A tip load of 100 N down on a 5 m cantilever: +100 and -500 about Y.

        The record at the root is what the beam exerts on the support there:
        100 N down and a moment of +500 about Y.
        """
        beam, support = self._cantilever()
        model = _model((support, self.FIXED), members=[beam])
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, -100.0), (0, 500.0, 0)),
            _record(2, LENGTH, (LENGTH, 0, 0), (0, 0, -100.0), (0, 0, 0)),
        ]

        (entry,) = _export(model, {1: [0.0, 0.0, 100.0]}, records)

        assert entry["moments"] == "member_end_forces"
        reaction = entry["by_load_case"]["Dead"]
        assert reaction["my_Nm"] == pytest.approx(-500.0)
        assert reaction["mx_Nm"] == reaction["mz_Nm"] == 0.0

    def test_support_at_the_end_of_a_member(self):
        """The same cantilever drawn from its tip to its root."""
        beam, support = self._cantilever(support_at_start=False)
        model = _model(
            (support, {"nodes": {1: (LENGTH, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}),
            members=[beam],
        )
        # At the root the part beyond is the support: it pushes up 100 N and
        # turns the beam by +500 about Y (the load is at x = 0, behind it)
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, 100.0), (0, 0, 0)),
            _record(2, LENGTH, (LENGTH, 0, 0), (0, 0, 100.0), (0, 500.0, 0)),
        ]

        (entry,) = _export(model, {1: [0.0, 0.0, 100.0]}, records)

        assert entry["by_load_case"]["Dead"]["my_Nm"] == pytest.approx(500.0)

    def test_end_forces_are_moved_to_the_support(self):
        """An end 0.2 m above the support: its shear has a lever arm."""
        beam = _beam(start=(0, 0, 0.2), end=(LENGTH, 0, 0.2))
        beam.analysis_element_ids = [1]
        support = _support("a", (0, 0, 0))
        model = _model((support, self.FIXED), members=[beam])
        records = [
            _record(1, 0.0, (0, 0, 0.2), (-50.0, 0, 0), (0, 0, 0)),
            _record(1, LENGTH, (LENGTH, 0, 0.2), (-50.0, 0, 0), (0, 0, 0)),
        ]

        (entry,) = _export(model, {1: [50.0, 0.0, 0.0]}, records)

        # 50 N along +X acting 0.2 m up: (0, 0, 0.2) x (50, 0, 0) = +10 about Y
        assert entry["by_load_case"]["Dead"]["my_Nm"] == pytest.approx(10.0)

    def test_only_restrained_rotations_carry_a_moment(self):
        beam, support = self._cantilever()
        model = _model(
            (support, {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3, 4]}), members=[beam]
        )
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, 0), (-7.0, 1e-3, 0)),
            _record(2, LENGTH, (LENGTH, 0, 0), (0, 0, 0), (0, 0, 0)),
        ]

        (entry,) = _export(model, {1: [0.0, 0.0, 0.0]}, records)

        assert entry["restrained"] == ["tx", "ty", "tz", "rx"]
        reaction = entry["by_load_case"]["Dead"]
        assert reaction["mx_Nm"] == pytest.approx(7.0)
        assert reaction["my_Nm"] == 0.0

    def test_two_members_ending_at_a_support_add_up(self):
        left = _beam("left", (-LENGTH, 0, 0), (0, 0, 0))
        right = _beam("right", (0, 0, 0), (LENGTH, 0, 0))
        left.analysis_element_ids, right.analysis_element_ids = [1], [2]
        support = _support("a", (0, 0, 0), members=("left", "right"))
        model = _model((support, self.FIXED), members=[left, right])
        records = [
            _record(1, 0.0, (-LENGTH, 0, 0), (0, 0, 0), (0, 0, 0)),
            _record(1, LENGTH, (0, 0, 0), (0, 0, 0), (0, 30.0, 0)),
            _record(2, 0.0, (0, 0, 0), (0, 0, 0), (0, 100.0, 0)),
            _record(2, LENGTH, (LENGTH, 0, 0), (0, 0, 0), (0, 0, 0)),
        ]

        (entry,) = _export(model, {1: [0.0, 0.0, 0.0]}, records)

        assert entry["by_load_case"]["Dead"]["my_Nm"] == pytest.approx(30.0 - 100.0)

    def _not_computed(self, model, records=()):
        (entry,) = _export(model, {1: [0.0, 0.0, 9.0]}, records)
        assert entry["moments"] == "not_computed"
        reaction = entry["by_load_case"]["Dead"]
        assert reaction["fz_N"] == 9.0
        assert not {"mx_Nm", "my_Nm", "mz_Nm"} & set(reaction)

    def test_member_running_on_past_the_support(self):
        """Its end forces are those of a free end, not the support's."""
        beam = _beam()
        beam.analysis_element_ids = [1]
        support = _support("a", (0.1, 0, 0))
        model = _model(
            (support, {"nodes": {1: (0.1, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}),
            members=[beam],
        )
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, 0), (0, 0, 0)),
            _record(1, LENGTH, (LENGTH, 0, 0), (0, 0, 0), (0, 0, 0)),
        ]
        self._not_computed(model, records)

    def test_member_tied_to_a_surface_along_its_length(self):
        """Its end has its share of the force; the surface has the rest."""
        beam = _beam()
        beam.analysis_element_ids = [1]
        beam.tied_to_surface_members = ["slab"]
        support = _support("a", (0, 0, 0))
        model = _model((support, self.FIXED), members=[beam])
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, -60.0), (0, 80.0, 0)),
            _record(1, LENGTH, (LENGTH, 0, 0), (0, 0, 0), (0, 0, 0)),
        ]
        self._not_computed(model, records)

    def test_surface_member_at_the_support(self):
        slab = SurfaceMember(
            id="slab",
            geometry={"boundaries": [[[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]]},
            thickness=Thickness("t", "t", 0.2),
            material=_material(),
        )
        support = _support("a", (0, 0, 0), members=("slab",))
        self._not_computed(_model((support, self.FIXED), members=[slab]))

    def test_member_without_section_forces(self):
        beam, support = self._cantilever()
        self._not_computed(_model((support, self.FIXED), members=[beam]))

    def test_support_that_names_no_member(self):
        support = _support("a", (0, 0, 0), members=())
        self._not_computed(_model((support, self.FIXED)))

    def test_solver_forces_at_the_node_need_no_member(self):
        """A slab edge, or a member running on: the node's own forces say."""
        support = _support("a", (0, 0, 0), members=())
        model = _model((support, self.FIXED))

        (entry,) = _export(
            model, {1: [0.0, 0.0, 9.0]}, node_moments={1: [0.0, -40.0, 2.0]}
        )

        assert entry["moments"] == "solver"
        reaction = entry["by_load_case"]["Dead"]
        assert (reaction["mx_Nm"], reaction["my_Nm"], reaction["mz_Nm"]) == (
            0.0,
            -40.0,
            2.0,
        )

    def test_solver_forces_are_preferred_to_member_ends(self):
        """They are exact; the member ends are integrated stresses."""
        beam, support = self._cantilever()
        model = _model((support, self.FIXED), members=[beam])
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, -100.0), (0, 497.0, 0)),
            _record(2, LENGTH, (LENGTH, 0, 0), (0, 0, -100.0), (0, 0, 0)),
        ]

        (entry,) = _export(
            model, {1: [0.0, 0.0, 100.0]}, records, node_moments={1: [0, -500.0, 0]}
        )

        assert entry["moments"] == "solver"
        assert entry["by_load_case"]["Dead"]["my_Nm"] == -500.0

    def test_member_ends_where_the_solver_force_is_wrong(self):
        """Its moment is then wrong with it (CalculiX 2.21)."""
        beam, support = self._cantilever()
        model = _model((support, self.FIXED), members=[beam])
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, -100.0), (0, 500.0, 0)),
            _record(2, LENGTH, (LENGTH, 0, 0), (0, 0, -100.0), (0, 0, 0)),
        ]

        (entry,) = _export(
            model, {1: [60.0, 0.0, 100.0]}, records, node_moments={1: [0, -470.0, 0]}
        )

        assert entry["forces"] == entry["moments"] == "member_end_forces"
        assert entry["by_load_case"]["Dead"]["my_Nm"] == pytest.approx(-500.0)

    def test_every_node_of_the_support_has_to_have_a_moment(self):
        support = _support("a", (0, 0, 0), members=())
        record = {"nodes": {1: (0, 0, 0), 2: (0, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}
        model = _model((support, record))

        (entry,) = _export(
            model,
            {1: [0.0, 0.0, 9.0], 2: [0.0, 0.0, 1.0]},
            node_moments={1: [0.0, -40.0, 0.0]},
        )

        assert entry["moments"] == "not_computed"
        assert "my_Nm" not in entry["by_load_case"]["Dead"]

    def test_line_support_adds_the_lever_arms_of_its_forces(self):
        """A clamped edge along y: its moment is about the middle of the edge."""
        support = _support("line", (0, 0, 0), members=())
        support.edge = [[0.0, 0.0, 0.0], [0.0, 4.0, 0.0]]
        record = {
            "nodes": {1: (0.0, 0.0, 0.0), 2: (0.0, 4.0, 0.0)},
            "dofs": [1, 2, 3, 5],
        }
        model = _model((support, record))

        (entry,) = _export(
            model,
            {1: [0.0, 0.0, 10.0], 2: [0.0, 0.0, 30.0]},
            node_moments={1: [0.0, -5.0, 0.0], 2: [0.0, -7.0, 0.0]},
        )

        reaction = entry["by_load_case"]["Dead"]
        assert reaction["mx_Nm"] == pytest.approx(2.0 * 30.0 - 2.0 * 10.0)
        assert reaction["my_Nm"] == pytest.approx(-12.0)

    def test_moments_applied_at_the_node_are_taken_off(self):
        """A point moment and the node's share of a moment per length."""
        support = _support("a", (0, 0, 0), members=())
        model = _model((support, self.FIXED))
        model.support_node_loads = [{1: [0, 0, 0, 0, 30.0, 0, 0, 4.0, 0]}]

        (entry,) = _export(
            model, {1: [0.0, 0.0, 9.0]}, node_moments={1: [0.0, -40.0, 0.0]}
        )

        assert entry["by_load_case"]["Dead"]["my_Nm"] == pytest.approx(-74.0)

    def test_no_rotation_held_needs_no_member(self):
        support = _support("a", (0, 0, 0), members=())
        model = _model((support, {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3]}))

        (entry,) = _export(model, {1: [0.0, 0.0, 9.0]})

        assert entry["moments"] == "none_restrained"
        assert entry["by_load_case"]["Dead"]["my_Nm"] == 0.0


def _total(fz, case="Dead"):
    total = ReactionForceResult(reference_element="TOTAL")
    total.set_forces([0.0, 0.0, fz])
    total.set_moments([0.0, 0.0, 0.0])
    total.add_metadata("load_case", case)
    return total


class TestSolverThatMisreportsReactions:
    """CalculiX 2.21 at a support that holds a rotation.

    Measured on a clamped column carrying 1000 N: 2.21 reports 1077 N along
    it, 2.23 reports 1000 N, and the displacements are the same.
    """

    FIXED = {"nodes": {1: (0, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}

    def _column(self, solver_fz, total_fz, applied=1000.0, with_records=True):
        column = _beam("beam", (0, 0, 0), (0, 0, LENGTH))
        column.analysis_element_ids = [1]
        support = _support("a", (0, 0, 0))
        model = _model((support, self.FIXED), members=[column])
        model.applied_load_totals = [[0.0, 0.0, -applied]]
        records = [
            _record(1, 0.0, (0, 0, 0), (0, 0, -1000.0), (0, 0, 0)),
            _record(1, LENGTH, (0, 0, LENGTH), (0, 0, -1000.0), (0, 0, 0)),
        ]
        exporter = ResultsExporter(
            model,
            {
                "displacement": [],
                "stress": [],
                "reaction": [_total(total_fz)],
                "section_forces": records if with_records else [],
                "support_node_forces": [
                    {"load_case": "Dead", "forces": {1: [0.0, 0.0, solver_fz]}}
                ],
            },
        )
        return exporter

    def test_solver_that_agrees_with_the_member_ends_is_used(self):
        (entry,) = self._column(1000.5, 1000.5)._supports()

        assert entry["forces"] == "solver"
        assert entry["by_load_case"]["Dead"]["fz_N"] == 1000.5

    def test_force_far_from_the_member_ends_is_replaced(self):
        """Even when the total balances: two supports' errors can cancel."""
        (entry,) = self._column(1076.6, 1000.0)._supports()

        assert entry["forces"] == "member_end_forces"
        assert entry["by_load_case"]["Dead"]["fz_N"] == pytest.approx(1000.0)

    @pytest.mark.parametrize("solver_fz", [1000.0, 1100.0])
    def test_member_end_under_a_load_that_varies(self, solver_fz):
        """The end's force is the node's by the element's shape functions.

        1000 N on the support, 250 N of it applied at its own node: the
        element puts 750 N there, 600 at its middle and 825 at its end. That
        825 N is 17% from the solver's right answer, and once replaced it
        (``94g.55``).
        """
        exporter = self._column(solver_fz, solver_fz)
        exporter.model.support_node_elements = {1: ((0, 0, 0), {1: []})}
        exporter._support_node_loads = [{1: [0.0, 0.0, -250.0] + [0.0] * 9}]
        exporter.parsed_results["support_node_forces"][0]["forces"][1][2] -= 250.0
        exporter.parsed_results["reaction"] = [_total(solver_fz - 250.0)]
        exporter.parsed_results["section_forces"] = [
            {**_record(1, at, (0, 0, at), (0, 0, -force), (0, 0, 0)), "position": xi}
            for at, xi, force in (
                (0.0, -1.0, 825.0),
                (LENGTH / 2, 0.0, 600.0),
                (LENGTH, 1.0, 375.0),
            )
        ]

        (entry,) = exporter._supports()

        assert entry["by_load_case"]["Dead"]["fz_N"] == pytest.approx(1000.0)
        assert entry["forces"] == (
            "solver" if solver_fz == 1000.0 else "member_end_forces"
        )

    def test_member_end_linked_to_the_support(self):
        """An eccentric member: its end's loads are on a node of its own.

        They are not among the loads on the support's node, so the element's
        force on its end node would leave them out of the reaction.
        """
        exporter = self._column(1100.0, 1100.0)
        exporter.model.support_node_elements = {1: ((0, 0, 0), {9: []})}
        exporter.parsed_results["section_forces"] = [
            {**_record(1, at, (0, 0, at), (0, 0, -force), (0, 0, 0)), "position": xi}
            for at, xi, force in (
                (0.0, -1.0, 1000.0),
                (LENGTH / 2, 0.0, 700.0),
                (LENGTH, 1.0, 400.0),
            )
        ]

        (entry,) = exporter._supports()

        assert entry["forces"] == "member_end_forces"
        assert entry["by_load_case"]["Dead"]["fz_N"] == pytest.approx(1000.0)

    def test_total_that_does_not_balance_replaces_it_too(self):
        (entry,) = self._column(1010.0, 1010.0)._supports()

        assert entry["forces"] == "member_end_forces"

    def test_nothing_to_replace_it_with_is_said(self):
        exporter = self._column(1076.6, 1076.6, with_records=False)

        (entry,) = exporter._supports()

        assert entry["forces"] == "unreliable"
        assert entry["by_load_case"]["Dead"]["fz_N"] == 1076.6

    def test_global_reactions_give_the_load_and_the_imbalance(self):
        exporter = self._column(1076.6, 1076.6, with_records=False)

        entry = exporter._global_reactions()["by_load_case"]["Dead"]

        assert entry["forces"] == "solver"
        assert entry["applied_load_N"] == [0.0, 0.0, -1000.0]
        assert entry["imbalance_N"] == pytest.approx(76.6)

    def test_total_is_that_of_the_supports_where_they_were_replaced(self):
        entry = self._column(1076.6, 1076.6)._global_reactions()["total"]

        assert entry["forces"] == "supports"
        assert entry["fz_N"] == pytest.approx(1000.0)
        assert entry["imbalance_N"] == pytest.approx(0.0, abs=1e-9)

    def _column_and_wall(self, wall_fz):
        """A column and a wall foot share 3000 N; the column's is misreported."""
        exporter = self._column(1076.6, 1076.6 + wall_fz, applied=3000.0)
        model = exporter.model
        wall = SurfaceMember(
            id="wall",
            geometry=[[2, 0, 0], [4, 0, 0], [4, 0, 3], [2, 0, 3]],
            material=_material(),
            thickness=Thickness(id="t", name="t", value=0.2),
        )
        model.add_member(wall)
        foot = _support("w", (3, 0, 0), members=("wall",))
        model.add_connection(foot)
        model.support_nodes["w"] = {"nodes": {2: (3, 0, 0)}, "dofs": [1, 2, 3, 4, 5, 6]}
        exporter.parsed_results["support_node_forces"][0]["forces"][2] = [
            0.0,
            0.0,
            wall_fz,
        ]
        exporter.parsed_results["support_node_moments"] = [
            {"load_case": "Dead", "moments": {1: [0.0] * 3, 2: [0.0, 5.0, 0.0]}}
        ]
        return exporter

    def test_other_supports_are_right_when_the_whole_then_balances(self):
        """A wall foot has no member end to check it against.

        Measured on 2.21: its forces are those of 2.23. With the column's
        replaced the loads are balanced, so nothing else is wrong.
        """
        exporter = self._column_and_wall(2000.0)

        column, wall = exporter._supports()

        assert column["forces"] == "member_end_forces"
        assert wall["forces"] == "solver"
        assert wall["moments"] == "solver"
        assert wall["by_load_case"]["Dead"]["my_Nm"] == pytest.approx(5.0)
        total = exporter._global_reactions()["total"]
        assert total["forces"] == "supports"
        assert total["fz_N"] == pytest.approx(3000.0)

    def test_other_supports_are_not_when_it_still_does_not(self):
        exporter = self._column_and_wall(2100.0)

        column, wall = exporter._supports()

        assert column["forces"] == "member_end_forces"
        assert wall["forces"] == "unreliable"
        assert wall["moments"] == "not_computed"
        total = exporter._global_reactions()["total"]
        assert total["forces"] == "solver"
        assert total["imbalance_N"] == pytest.approx(176.6)

    def test_point_load_at_the_support_is_not_in_the_member_end(self):
        """700 N on the clamped node itself goes into the support.

        The member end has 1000 N, the solver 1700 N less the 700 applied
        there... which is the reaction: 1700 N. The two once differed by
        the load, and the member end was taken, 700 N short.
        """
        exporter = self._column(1000.0, 1000.0, applied=1700.0)
        exporter._support_node_loads = [
            {1: [0, 0, -700.0] + [0.0] * 6 + [0, 0, -700.0]}
        ]

        (entry,) = exporter._supports()

        assert entry["forces"] == "solver"
        assert entry["by_load_case"]["Dead"]["fz_N"] == pytest.approx(1700.0)

    def test_warning_says_what_was_done(self):
        exporter = self._column(1076.6, 1076.6)
        results = {
            "global_reactions": exporter._global_reactions(),
            "supports": exporter._supports(),
        }

        (warning,) = balance_warnings(results)

        message = warning["message"]
        assert "do not balance" not in message
        assert "At 1 support(s) that hold a rotation the forces are taken" in message
        assert "the total given is that of the supports" in message
        assert "CalculiX 2.21 and earlier" in message

    def test_warning_when_the_total_does_not_balance(self):
        exporter = self._column(1076.6, 1076.6, with_records=False)
        results = {
            "global_reactions": exporter._global_reactions(),
            "supports": exporter._supports(),
        }

        (warning,) = balance_warnings(results)

        message = warning["message"]
        assert "do not balance the applied loads in 1 load case(s)" in message
        assert "Dead (off by 76.6 N of 1000 N)" in message

    def test_warning_for_supports_nothing_could_replace(self):
        exporter = self._column(1076.6, 1076.6, with_records=False)
        results = {
            "global_reactions": exporter._global_reactions(),
            "supports": exporter._supports(),
        }

        (warning,) = balance_warnings(results)

        assert "nothing to take them from" in warning["message"]

    def test_a_version_without_the_fault_is_not_blamed(self):
        """`uda`: it once named 2.21 while running on 2.23."""
        exporter = self._column(1076.6, 1076.6)
        results = {
            "global_reactions": exporter._global_reactions(),
            "supports": exporter._supports(),
        }

        (warning,) = balance_warnings(results, solver_version="2.23")

        message = warning["message"]
        assert "2.21" not in message
        assert "Displacements and member forces are not affected" not in message
        assert "No known fault of the solver explains this" in message

    def test_the_fault_is_named_for_a_version_that_has_it(self):
        exporter = self._column(1076.6, 1076.6)
        results = {
            "global_reactions": exporter._global_reactions(),
            "supports": exporter._supports(),
        }

        (warning,) = balance_warnings(results, solver_version="2.21")

        assert "CalculiX 2.21 and earlier" in warning["message"]
        assert "are not affected" in warning["message"]

    def test_no_such_support_is_no_explanation(self):
        """Forces short with no support replaced: nothing has been checked."""
        results = {
            "global_reactions": {
                "by_load_case": {
                    "Dead": {
                        "applied_load_N": [0.0, 0.0, -1000.0],
                        "resultant_N": 970.0,
                        "imbalance_N": 30.0,
                    }
                }
            },
            "supports": [{"forces": "solver"}],
        }

        (warning,) = balance_warnings(results, solver_version="2.21")

        message = warning["message"]
        assert "Dead (off by 30 N of 1000 N)" in message
        assert "2.21" not in message
        assert "may be wrong as well" in message

    def test_no_warning_when_everything_agrees(self):
        exporter = self._column(1000.0, 1000.0)
        results = {
            "global_reactions": exporter._global_reactions(),
            "supports": exporter._supports(),
        }

        assert balance_warnings(results) == []

    def test_results_without_recorded_loads_are_not_judged(self):
        assert balance_warnings({"global_reactions": {"by_load_case": {}}}) == []
