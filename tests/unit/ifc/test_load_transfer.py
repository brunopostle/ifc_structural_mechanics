"""Load-transfer surfaces pass their loads to the members along their edges.

An ``IfcStructuralSurfaceMember`` USERDEFINED with ObjectType LOAD_TRANSFER
(IfcOpenShell/analysis-models issue 9) has no stiffness, and each point's load
goes to its bearing edges: by the lever rule between two parallel lines, else
between the nearest and the one opposite (``ifc/load_transfer.py``). The surfaces are
written by ``tests.helpers.load_transfer_panel()``: 4 m along x by 2 m along y
unless said, with beams or walls along some sides.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from ifc_structural_mechanics.domain.load import LineLoad
from ifc_structural_mechanics.domain.structural_member import (
    BearingEdge,
    LoadTransferSurface,
    SurfaceMember,
)
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.ifc.load_transfer import (
    _check_in_plane_moments,
    _lever_shares,
    _two_lines,
)
from ifc_structural_mechanics.utils.error_handling import ModelExtractionError
from tests.helpers import load_transfer_panel

DOWN = (0.0, 0.0, -1000.0)


def _extract(tmp_path, **kwargs):
    return Extractor(
        load_transfer_panel(tmp_path / "panel.ifc", **kwargs)
    ).extract_model()


def _integral(samples) -> np.ndarray:
    return sum(
        (b - a) * (np.asarray(p) + np.asarray(q)) / 2
        for (a, p), (b, q) in zip(samples, samples[1:])
    )


def _beam_loads(model) -> dict:
    """The line loads of the only load case, by their beam's ends."""
    (group,) = model.load_groups
    totals = {}
    for load in group.loads:
        assert isinstance(load, LineLoad)
        key = (
            tuple(np.round(load.start_position, 3)),
            tuple(np.round(load.end_position, 3)),
        )
        totals[key] = load
    return totals


class TestLoadTransferSurface:
    def test_it_is_not_a_member_and_its_edges_join_nothing(self, tmp_path):
        model = _extract(tmp_path, idle=("E", "W"), load={"force": DOWN})
        assert len(model.members) == 2  # the beams
        (surface,) = model.load_transfer_surfaces
        assert surface.material is None
        assert sorted(len(e.member_ids) for e in surface.bearing_edges) == [1, 1]
        # The edge connections join only the surface and a beam: nothing to mesh
        edges = {e.connection_id for e in surface.bearing_edges}
        assert not edges & {c.id for c in model.connections}
        assert {m for c in model.connections for m in c.connected_members} <= {
            m.id for m in model.members
        }

    def test_one_way_to_two_opposite_edges(self, tmp_path):
        model = _extract(tmp_path, idle=("E", "W"), load={"force": DOWN})
        loads = list(_beam_loads(model).values())
        assert len(loads) == 2
        for load in loads:
            assert _integral(load.samples) == pytest.approx([0, 0, -4000.0])
            steps = [v[2] for _, v in load.samples[1::4]]
            assert steps == pytest.approx([-1000.0] * len(steps))
            assert not load.mesh_nodes_at_samples
            assert load.moment_samples is None
        # The load case's whole load is where the file puts it
        assert sum(model.load_transfer_moment_Nm.values()) == pytest.approx(0, abs=1e-6)

    def test_two_way_to_four_edges(self, tmp_path):
        # Trapezoids on the long sides, triangles on the short ones
        model = _extract(tmp_path, beams=("S", "E", "N", "W"), load={"force": DOWN})
        totals = sorted(
            _integral(load.samples)[2] for load in _beam_loads(model).values()
        )
        assert totals == pytest.approx([-3000.0, -3000.0, -1000.0, -1000.0])
        for load in _beam_loads(model).values():
            length = np.linalg.norm(np.subtract(load.end_position, load.start_position))
            peak = max(-v[2] for _, v in load.samples)
            assert peak == pytest.approx(1000.0, rel=0.03)
            if length == pytest.approx(2.0):
                # The steps follow the triangle, rising 1000 N/m per metre
                middles = [
                    (a + b) / 2
                    for (a, _), (b, _) in zip(load.samples[1::4], load.samples[2::4])
                ]
                values = [-v[2] for _, v in load.samples[1::4]]
                expected = [1000.0 * min(x, 2.0 - x) for x in middles]
                assert values == pytest.approx(expected, abs=5.0)

    def test_two_way_when_square_cells_do_not_fit(self, tmp_path):
        # 5 m x 7.5 m (balrobs, analysis-models#9): 5 m is not a whole number
        # of the 0.0375 m square cells, which left a strip along one long side
        # bare, and the long sides took 37.13 and 37.69 kN of 37.5. Cells that
        # fit but are not square then put the line between two edges' shares
        # through their middles, and the long sides took 37.69 kN each.
        model = _extract(
            tmp_path,
            length=5.0,
            width=7.5,
            beams=("S", "E", "N", "W"),
            load={"force": (0.0, 0.0, -3000.0)},
        )
        totals = {
            key: _integral(load.samples)[2] for key, load in _beam_loads(model).items()
        }
        by_length = sorted(
            (round(float(np.linalg.norm(np.subtract(*key))), 3), total)
            for key, total in totals.items()
        )
        expected = [(5.0, -18750.0)] * 2 + [(7.5, -37500.0)] * 2
        assert [k for k, _ in by_length] == [k for k, _ in expected]
        assert [t for _, t in by_length] == pytest.approx(
            [t for _, t in expected], rel=1e-4
        )

    def test_a_cantilever_takes_the_moment_about_its_edge(self, tmp_path):
        model = _extract(
            tmp_path,
            width=1.5,
            beams=("S",),
            supports={(0, 0): (True,) * 6, (1, 0): (True,) * 6},
            load={"force": DOWN},
        )
        (load,) = _beam_loads(model).values()
        assert _integral(load.samples) == pytest.approx([0, 0, -6000.0])
        # 1000 N/m² over 1.5 m at 0.75 m from the edge, about -x
        assert _integral(load.moment_samples) == pytest.approx([-4500.0, 0, 0])
        assert not model.load_transfer_moment_Nm

    def _by_beam(self, model) -> dict:
        return {
            tuple(np.round(np.add(*key) / 2, 3)[:2]): _integral(load.samples)[2]
            for key, load in _beam_loads(model).items()
        }

    def test_a_point_force_is_shared_with_the_edge_opposite(self, tmp_path):
        # Three bearing edges, no one way to span: 1 kN at 0.5 m of 2 m
        # (Jesusbill, analysis-models#9)
        model = _extract(
            tmp_path, beams=("S", "N", "E"), load={"point": ((1.0, 0.5), DOWN)}
        )
        totals = self._by_beam(model)
        assert totals == pytest.approx({(2.0, 0.0): -750.0, (2.0, 2.0): -250.0})
        assert sum(model.load_transfer_moment_Nm.values()) == pytest.approx(0, abs=1e-6)
        assert not [w for w in model.analysis_warnings if w["code"] == "W-LOD-019"]

    def test_a_force_with_no_edge_opposite_loses_its_moment(self, tmp_path):
        # Nearest the beam at x = 4, and nothing bears at x = 0
        model = _extract(
            tmp_path, beams=("S", "N", "E"), load={"point": ((3.5, 1.0), DOWN)}
        )
        assert self._by_beam(model) == pytest.approx({(4.0, 1.0): -1000.0})
        assert sum(model.load_transfer_moment_Nm.values()) == pytest.approx(500.0)
        (found,) = [w for w in model.analysis_warnings if w["code"] == "W-LOD-019"]
        assert "500 N·m in Load" in found["message"]
        assert model.load_transfer_surfaces[0].id in found["ifc_guids"]

    def test_on_four_edges_a_load_that_varies_keeps_its_moment(self, tmp_path):
        # 0 at x = 0 to 2000 N/m² at x = 4, 8 kN at x = 8/3
        model = _extract(
            tmp_path,
            beams=("S", "E", "N", "W"),
            load={
                "bilinear": [
                    ((0, 0), (0.0, 0.0, 0.0)),
                    ((4, 0), (0.0, 0.0, -2000.0)),
                    ((0, 2), (0.0, 0.0, 0.0)),
                ]
            },
        )
        force, about_y = 0.0, 0.0
        for load in _beam_loads(model).values():
            start = np.array(load.start_position, dtype=float)
            unit = np.subtract(load.end_position, start)
            unit /= np.linalg.norm(unit)
            for (a, p), (b, q) in zip(load.samples, load.samples[1:]):
                part = (b - a) * (p[2] + q[2]) / 2
                force += part
                about_y += part * (start + (a + b) / 2 * unit)[0]
        assert force == pytest.approx(-8000.0, rel=1e-4)
        assert about_y / force == pytest.approx(8.0 / 3, rel=1e-3)
        assert not [w for w in model.analysis_warnings if w["code"] == "W-LOD-019"]

    def test_the_moment_of_its_weight_lost_is_warned_of(self, tmp_path):
        model = _extract(
            tmp_path,
            beams=("S", "N", "E"),
            panel_density=2000.0,
            thickness=0.05,
            self_weight=True,
        )
        (found,) = [w for w in model.analysis_warnings if w["code"] == "W-LOD-019"]
        # The triangle at x = 4: 1 m² of 981 N/m², its middle at 1/3 m
        assert "own weight: 32" in found["message"]

    def test_one_way_a_point_force_is_shared_by_the_lever_rule(self, tmp_path):
        model = _extract(tmp_path, load={"point": ((1.0, 0.5), DOWN)})
        loads = {
            round(load.start_position[1], 3): load
            for load in _beam_loads(model).values()
        }
        for y, share in ((0.0, 0.75), (2.0, 0.25)):
            samples = loads[y].samples
            along = abs(1.0 - loads[y].start_position[0])
            assert _integral(samples) == pytest.approx([0, 0, -1000.0 * share])
            at = [a for a, v in samples if v[2]]
            assert min(at) <= along <= max(at) and max(at) - min(at) < 0.11
        assert sum(model.load_transfer_moment_Nm.values()) == pytest.approx(0, abs=1e-6)

    def test_one_way_as_rfem_x_stripes(self, tmp_path):
        # balrobs, analysis-models#9: 4 kN at 1 m of a 4 m span, 3.0 and 1.0 kN
        model = _extract(
            tmp_path,
            beams=("E", "W"),
            idle=("S", "N"),
            load={"point": ((1.0, 1.0), (0.0, 0.0, -4000.0))},
        )
        totals = {
            round(load.start_position[0], 3): _integral(load.samples)[2]
            for load in _beam_loads(model).values()
        }
        assert totals == pytest.approx({0.0: -3000.0, 4.0: -1000.0})

    def test_a_force_on_a_bearing_edge_is_that_edges(self, tmp_path):
        model = _extract(tmp_path, load={"point": ((1.0, 2.0), DOWN)})
        (load,) = _beam_loads(model).values()
        assert load.start_position[1] == pytest.approx(2.0)

    def test_a_bilinear_load_one_way(self, tmp_path):
        # 0 at y = 0 to 2000 N/m² at y = 2: a third to the near edge
        model = _extract(
            tmp_path,
            load={
                "bilinear": [
                    ((0, 0), (0.0, 0.0, 0.0)),
                    ((4, 0), (0.0, 0.0, 0.0)),
                    ((0, 2), (0.0, 0.0, -2000.0)),
                ]
            },
        )
        totals = {
            round(load.start_position[1], 3): _integral(load.samples)[2]
            for load in _beam_loads(model).values()
        }
        assert totals == pytest.approx({0.0: -8000.0 / 3, 2.0: -16000.0 / 3}, rel=1e-4)
        assert sum(model.load_transfer_moment_Nm.values()) < 1.0

    def test_walls_take_the_load_along_their_tops(self, tmp_path):
        model = _extract(
            tmp_path, beams=(), walls=("S", "N"), idle=("E", "W"), load={"force": DOWN}
        )
        walls = {m.id: m for m in model.members}
        loads = list(_beam_loads(model).values())
        assert len(loads) == 2
        for load in loads:
            assert load.along_surface
            assert load.member_reference in walls
            # Along the edge itself, at the wall's top
            assert load.start_position[2] == pytest.approx(0.0)
            assert _integral(load.samples) == pytest.approx([0, 0, -4000.0])
        # The edge connections join the surface and a wall: nothing to mesh
        (surface,) = model.load_transfer_surfaces
        edges = {e.connection_id for e in surface.bearing_edges}
        assert len(edges) == 2
        assert not edges & {c.id for c in model.connections}

    def test_an_edge_across_a_wall(self, tmp_path):
        # The walls go on 1 m over the surface: its edges cross their faces
        model = _extract(
            tmp_path,
            beams=(),
            walls=("S", "N"),
            wall_above=1.0,
            idle=("E", "W"),
            load={"force": DOWN},
        )
        loads = list(_beam_loads(model).values())
        assert [load.along_surface for load in loads] == [True, True]
        for load in loads:
            assert _integral(load.samples) == pytest.approx([0, 0, -4000.0])

    def test_a_balcony_on_a_wall_passes_its_moment(self, tmp_path):
        model = _extract(
            tmp_path, width=1.5, beams=(), walls=("S",), load={"force": DOWN}
        )
        (load,) = _beam_loads(model).values()
        assert load.along_surface
        assert _integral(load.samples) == pytest.approx([0, 0, -6000.0])
        # About the wall's top, in its plane
        assert _integral(load.moment_samples) == pytest.approx([-4500.0, 0, 0])

    def test_a_surface_with_no_load_needs_no_edges(self, tmp_path):
        model = _extract(tmp_path, beams=("S",), idle=("N",))
        assert len(model.load_transfer_surfaces) == 1


class TestTheEdgeOpposite:
    """A force shared between its nearest edge and the next on the line from
    it through the force."""

    def _taken(self, ends, point) -> dict:
        from ifc_structural_mechanics.ifc.load_transfer import _share_with_opposite

        points = np.array([point], dtype=float)
        starts, stops = (np.array(e, dtype=float) for e in zip(*ends))
        lengths = np.linalg.norm(stops - starts, axis=1)
        units = (stops - starts) / lengths[:, None]
        along = np.einsum("nej,ej->ne", points[:, None] - starts, units)
        nearest = starts + np.clip(along, 0, lengths)[..., None] * units
        distance = np.linalg.norm(points[:, None] - nearest, axis=2)
        shares = np.zeros_like(distance)
        shares[0, distance[0].argmin()] = 1.0
        taken = [[] for _ in ends]
        kept = _share_with_opposite(
            points, starts, units, lengths, nearest, distance, shares, taken
        )
        found = {i: (kept[0, i], nearest[0, i]) for i in range(len(ends)) if kept[0, i]}
        for i, parts in enumerate(taken):
            for _, share, at in parts:
                found[i] = (share[0], starts[i] + at[0] * units[i])
        return found

    def test_edges_that_are_not_parallel_keep_the_moment(self):
        # A trapezoid 1 m deep at x = 0 and 3 m at x = 4
        ends = [
            ((0, 0, 0), (4, 0, 0)),
            ((4, 0, 0), (4, 3, 0)),
            ((4, 3, 0), (0, 1, 0)),
            ((0, 1, 0), (0, 0, 0)),
        ]
        point = np.array([2.0, 0.5, 0.0])
        found = self._taken(ends, point)
        assert set(found) == {0, 2}
        assert found[0][0] == pytest.approx(0.75)
        # Where the line meets the slope, not the slope's own nearest point
        assert found[2][1] == pytest.approx([2.0, 2.0, 0.0])
        assert sum(share for share, _ in found.values()) == pytest.approx(1.0)
        assert sum(share * at for share, at in found.values()) == pytest.approx(point)

    def test_the_next_edge_is_the_opposite_one(self):
        # A beam under the middle of the panel bears before the far side does
        ends = [((0, y, 0), (4, y, 0)) for y in (0, 2, 4)] + [((0, 0, 0), (0, 4, 0))]
        found = self._taken(ends, (2.0, 0.5, 0.0))
        assert {i: share for i, (share, _) in found.items()} == pytest.approx(
            {0: 0.75, 1: 0.25}
        )

    def test_two_edges_that_meet_opposite_share(self):
        ends = [
            ((0, 0, 0), (4, 0, 0)),
            ((0, 2, 0), (2, 2, 0)),
            ((2, 2, 0), (4, 2, 0)),
            ((4, 0, 0), (4, 2, 0)),
        ]
        found = self._taken(ends, (2.0, 0.5, 0.0))
        assert {i: share for i, (share, _) in found.items()} == pytest.approx(
            {0: 0.75, 1: 0.125, 2: 0.125}
        )

    def test_a_force_on_its_edge_stays_there(self):
        ends = [((0, 0, 0), (4, 0, 0)), ((0, 2, 0), (4, 2, 0))]
        assert set(self._taken(ends, (1.0, 0.0, 0.0))) == {0}


class TestTwoParallelLines:
    """Which bearing edges span one way, and how a force is shared there."""

    def _edges(self, *ends):
        return [
            BearingEdge(str(i), a, b, ["m"], False) for i, (a, b) in enumerate(ends)
        ]

    def _shares(self, edges, *points):
        points = np.array(points, dtype=float)
        starts = np.array([e.start for e in edges])
        spans = np.array([e.end for e in edges]) - starts
        lengths = np.linalg.norm(spans, axis=1)
        units = spans / lengths[:, None]
        along = np.einsum("nej,ej->ne", points[:, None] - starts, units)
        nearest = starts + np.clip(along, 0, lengths)[..., None] * units
        distance = np.linalg.norm(points[:, None] - nearest, axis=2)
        lines = _two_lines(edges)
        assert lines is not None
        return _lever_shares(
            points, starts, units, nearest, distance, np.zeros((2, 3)), 4.0, lines
        )

    def test_past_a_line_the_far_one_is_lifted(self):
        # Bearing at y = 0 and 2, one of them drawn the other way: a force at
        # 0.5 m beyond the second
        edges = self._edges(((0, 0, 0), (4, 0, 0)), ((4, 2, 0), (0, 2, 0)))
        shares = self._shares(edges, (1, 2.5, 0), (1, -0.5, 0), (1, 0.5, 0))
        assert shares == pytest.approx(
            np.array([[-0.25, 1.25], [1.25, -0.25], [0.75, 0.25]])
        )

    def test_a_line_of_several_edges(self):
        # Two walls in a row along y = 0, one beam along y = 2
        edges = self._edges(
            ((0, 0, 0), (2, 0, 0)), ((0, 2, 0), (4, 2, 0)), ((2, 0, 0), (4, 0, 0))
        )
        assert _two_lines(edges) == ([0, 2], [1])
        shares = self._shares(edges, (1, 0.5, 0), (3, 0.5, 0), (2, 0.5, 0))
        assert shares == pytest.approx(
            np.array([[0.75, 0.25, 0], [0, 0.25, 0.75], [0.375, 0.25, 0.375]])
        )

    @pytest.mark.parametrize(
        "point, expected, lost",
        [
            # Nearest the short edge's end: the line through it keeps the moment
            ((1.2, 1.5), {0: (0.25, 1.8), 1: (0.75, 1.0)}, 0.0),
            # Its line misses the long edge, or the long one is nearer: as before
            ((1.5, 1.95), {0: (0.025, 1.5), 1: (0.975, 1.0)}, 0.4875),
            ((1.2, 0.5), {0: (0.75, 1.2), 1: (0.25, 1.0)}, 0.05),
            # Beside both edges
            ((0.5, 1.5), {0: (0.25, 0.5), 1: (0.75, 0.5)}, 0.0),
        ],
    )
    def test_past_the_end_of_an_edge(self, monkeypatch, point, expected, lost):
        # Jesusbill, analysis-models#9: 1 m of the side at y = 2 bears
        from types import SimpleNamespace

        from ifc_structural_mechanics.ifc import load_transfer

        found = {}

        def record(model, surface, load, edge, start, unit, length, forces, moments):
            steps = forces[:, 2] * length / len(forces)
            at = (np.arange(len(steps)) + 0.5) * length / len(steps)
            if steps.any():
                found[int(edge.connection_id)] = (
                    -steps.sum(),
                    at @ steps / steps.sum(),
                )
            return []

        monkeypatch.setattr(load_transfer, "_edge_line_loads", record)
        edges = self._edges(((0, 0, 0), (4, 0, 0)), ((0, 2, 0), (1, 2, 0)))
        for edge in edges:
            edge.start, edge.end = (list(map(float, e)) for e in (edge.start, edge.end))
        _, moved, _ = load_transfer._to_edges(
            None,
            SimpleNamespace(id="panel", bearing_edges=edges),
            None,
            np.array([[*point, 0.0]]),
            np.array([[0.0, 0.0, -1.0]]),
            np.zeros((2, 3)),
        )
        assert moved == pytest.approx(lost, abs=1e-9)
        assert set(found) == set(expected)
        for index, (share, at) in expected.items():
            assert found[index][0] == pytest.approx(share)
            assert found[index][1] == pytest.approx(at, abs=0.06)

    def test_edges_that_do_not_span_one_way(self):
        south, north = ((0, 0, 0), (4, 0, 0)), ((0, 2, 0), (4, 2, 0))
        assert _two_lines(self._edges(south)) is None
        assert _two_lines(self._edges(south, ((4, 0, 0), (4, 2, 0)))) is None
        assert _two_lines(self._edges(south, ((0, 2, 0), (4, 2.5, 0)))) is None
        middle = ((0, 1, 0), (4, 1, 0))
        assert _two_lines(self._edges(south, middle, north)) is None

    def test_a_roof_that_overhangs_its_walls_keeps_its_moment(self, tmp_path):
        # The panel hangs 0.5 m over the beam at y = 1.5
        model = _extract(tmp_path, beams=("S", "N"))
        surface = model.load_transfer_surfaces[0]
        assert isinstance(surface, LoadTransferSurface)
        from ifc_structural_mechanics.domain.load import AreaLoad
        from ifc_structural_mechanics.ifc.load_transfer import _transfer

        far = next(e for e in surface.bearing_edges if e.start[1] > 1.0)
        far.start[1] = far.end[1] = 1.5
        member = model.get_member(far.member_ids[0])
        member.geometry = [far.start, far.end]
        load = AreaLoad(
            id="q",
            magnitude=1000.0,
            direction=[0.0, 0.0, -1.0],
            surface_reference=surface.id,
        )
        loads, moved, _ = _transfer(model, surface, load)
        totals = {round(x.start_position[1], 3): _integral(x.samples)[2] for x in loads}
        # 8000 N at y = 1 on 0 and 1.5
        assert totals == pytest.approx({0.0: -8000.0 / 3, 1.5: -16000.0 / 3})
        assert moved < 1.0


class TestLoadTransferSurfaceErrors:
    def _error(self, tmp_path, **kwargs) -> ModelExtractionError:
        with pytest.raises(ModelExtractionError) as caught:
            _extract(tmp_path, **kwargs)
        return caught.value

    def test_no_edge_to_pass_the_load_to(self, tmp_path):
        # Edge connections joined to the surface alone, as RFEM writes them
        error = self._error(
            tmp_path, beams=(), idle=("S", "N"), supports={}, load={"force": DOWN}
        )
        assert error.code == "E-LOD-013"

    def test_a_supported_edge_with_no_member(self, tmp_path):
        error = self._error(
            tmp_path,
            beams=("S",),
            bearing={"N": (True, True, True, False, False, False)},
            load={"force": DOWN},
        )
        assert error.code == "E-LOD-014"
        assert "supported" in error.message

    def test_a_moment_about_the_normal_of_the_wall(self):
        # A surface in the plane of the wall it rests on, pushed along the edge
        wall = SurfaceMember(
            "Wall",
            [[0, 0, -3], [4, 0, -3], [4, 0, 0], [0, 0, 0]],
            None,
            None,
            allow_none_props=True,
        )
        edge = BearingEdge("Edge", [0, 0, 0], [4, 0, 0], ["Wall"], False)
        surface = SimpleNamespace(id="Panel")
        with pytest.raises(ModelExtractionError) as caught:
            _check_in_plane_moments(
                surface, edge, wall, [(0.0, np.array([0.0, 100.0, 0.0]))]
            )
        assert caught.value.code == "E-LOD-005"
        # About the edge is in the wall's plane
        _check_in_plane_moments(
            surface, edge, wall, [(0.0, np.array([100.0, 0.0, 0.0]))]
        )

    def test_another_userdefined_type_is_still_refused(self, tmp_path):
        error = self._error(tmp_path, object_type="CLADDING", load={"force": DOWN})
        assert error.code == "E-IFC-007"


class TestLoadTransferSurfaceWeight:
    """A load-transfer surface with a material and a thickness (pro.2): its
    weight goes to its edges as its loads do, apart from the load groups."""

    DENSITY, THICKNESS = 500.0, 0.02  # 10 kg/m², on 4 m x 2 m

    def test_its_weight_goes_to_the_edges_as_a_load_would(self, tmp_path):
        model = _extract(
            tmp_path,
            idle=("E", "W"),
            panel_density=self.DENSITY,
            thickness=self.THICKNESS,
            self_weight=True,
        )
        (surface,) = model.load_transfer_surfaces
        assert surface.mass_per_area == pytest.approx(10.0)
        assert model.load_transfer_masses == {surface.id: pytest.approx(80.0)}
        # Not one of the file's actions
        (group,) = model.load_groups
        assert group.loads == []
        assert sorted(model.load_transfer_weight) == [2]
        loads = model.load_transfer_weight[2]
        assert len(loads) == 2
        for load in loads:
            # 1 m/s² upwards on 10 kg/m², 1 m either side of the beam
            assert _integral(load.samples) == pytest.approx([0, 0, 40.0])

    def test_along_each_axis_a_load_case_weighs_along(self, tmp_path):
        path = load_transfer_panel(
            tmp_path / "panel.ifc",
            idle=("E", "W"),
            panel_density=self.DENSITY,
            thickness=self.THICKNESS,
            self_weight=True,
        )
        import ifcopenshell

        ifc = ifcopenshell.open(path)
        (case,) = ifc.by_type("IfcStructuralLoadCase")
        case.SelfWeightCoefficients = (0.5, 0.0, -1.0)
        ifc.write(path)
        model = Extractor(path).extract_model()
        assert sorted(model.load_transfer_weight) == [0, 2]

    def test_without_a_density_it_weighs_nothing_and_says_so(self, tmp_path):
        path = load_transfer_panel(
            tmp_path / "panel.ifc",
            idle=("E", "W"),
            material=True,
            thickness=self.THICKNESS,
            load={"force": DOWN},
        )
        extractor = Extractor(path)
        model = extractor.extract_model()
        (surface,) = model.load_transfer_surfaces
        assert surface.mass_per_area is None
        assert surface.weightless_material == "Steel"
        assert model.load_transfer_weight == {}
        assert "W-MAT-001" in [w["code"] for w in model.analysis_warnings]

    def test_a_material_without_a_thickness_weighs_nothing(self, tmp_path):
        model = _extract(
            tmp_path, idle=("E", "W"), panel_density=self.DENSITY, self_weight=True
        )
        (surface,) = model.load_transfer_surfaces
        assert surface.mass_per_area is None
        assert model.load_transfer_weight == {}

    def test_a_weight_with_no_edge_to_pass_it_to(self, tmp_path):
        with pytest.raises(ModelExtractionError) as caught:
            _extract(
                tmp_path,
                beams=(),
                idle=("S", "N"),
                supports={},
                panel_density=self.DENSITY,
                thickness=self.THICKNESS,
                self_weight=True,
            )
        assert caught.value.code == "E-LOD-013"
        assert "weight" in caught.value.message
