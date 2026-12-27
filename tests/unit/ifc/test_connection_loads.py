"""Loads along curve connections, put on the members along them
(``ifc/connection_loads.py``; balrobs's TC 4b, ISM #4)."""

import numpy as np
import pytest

from ifc_structural_mechanics.domain.load import LineLoad, LoadGroup, PointLoad
from ifc_structural_mechanics.domain.structural_connection import RigidConnection
from ifc_structural_mechanics.domain.structural_member import (
    CurveMember,
    SurfaceMember,
)
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from ifc_structural_mechanics.ifc.connection_loads import place_connection_loads
from ifc_structural_mechanics.utils.error_handling import ModelExtractionError


def _plate(id="Plate"):
    return SurfaceMember(
        id,
        [[0, 0, 0], [4, 0, 0], [4, 2, 0], [0, 2, 0]],
        None,
        None,
        allow_none_props=True,
    )


def _beam(id, start, end):
    return CurveMember(id, [list(start), list(end)], None, None, allow_none_props=True)


def _connection(members, start=(0, 0, 0), end=(4, 0, 0)):
    connection = RigidConnection("Edge", [2.0, 0.0, 0.0])
    connection.edge = [list(start), list(end)]
    connection.local_axes = [[1, 0, 0], [0, 0, 1], [0, -1, 0]]
    for member in members:
        connection.connect_member(member)
    return connection


def _model(members, connection, load):
    model = StructuralModel("m")
    for member in members:
        model.add_member(member)
    model.add_connection(connection)
    group = LoadGroup(id="LC", name="LC", is_load_case=True)
    group.add_load(load)
    model.add_load_group(group)
    return model


def _load(force=(0.0, -1000.0, 0.0), samples=None, local=False, length=4.0):
    load = LineLoad(
        id="Q",
        magnitude=np.array(force, dtype=float),
        direction=np.array(force, dtype=float) / np.linalg.norm(force),
        start_position=[0.0, 0.0, 0.0],
        end_position=[length, 0.0, 0.0],
    )
    load.samples = samples
    load.member_reference = "Edge"
    load.acts_on = "Edge"
    load.coordinate_system = "local" if local else "global"
    return load


def _total(load) -> np.ndarray:
    total = np.zeros(3)
    for (a, va), (b, vb) in zip(load.samples, load.samples[1:]):
        total += 0.5 * (np.array(va) + np.array(vb)) * (b - a)
    return total


class TestPlaceConnectionLoads:
    def test_along_the_edge_of_a_plate(self):
        connection = _connection(["Plate"])
        model = _model([_plate()], connection, _load())
        place_connection_loads(model)
        (load,) = model.load_groups[0].loads
        assert load.id == "Q"
        assert load.member_reference == "Plate"
        assert load.along_surface
        assert load.coordinate_system == "global"
        assert _total(load) == pytest.approx([0.0, -4000.0, 0.0])

    def test_a_beam_along_part_of_it_takes_that_part(self):
        # The beam runs from 1 to 3 m along the edge, the other way round
        beam = _beam("Beam", (3, 0, 0), (1, 0, 0))
        connection = _connection(["Plate", "Beam"])
        model = _model([_plate(), beam], connection, _load())
        place_connection_loads(model)
        loads = {load.member_reference: load for load in model.load_groups[0].loads}
        assert set(loads) == {"Plate", "Beam"}
        assert not loads["Beam"].along_surface
        assert _total(loads["Beam"]) == pytest.approx([0.0, -2000.0, 0.0])
        assert _total(loads["Plate"]) == pytest.approx([0.0, -2000.0, 0.0])
        # Measured from the beam's own start, all of it
        assert loads["Beam"].start_position == pytest.approx((3.0, 0.0, 0.0))
        places = [at for at, _ in loads["Beam"].samples]
        assert min(places) == pytest.approx(0.0) and max(places) == pytest.approx(2.0)

    def test_a_varying_load_keeps_its_shape(self):
        samples = [
            (0.0, np.array([0.0, 0.0, 0.0])),
            (4.0, np.array([0.0, -2000.0, 0.0])),
        ]
        beam = _beam("Beam", (0, 0, 0), (2, 0, 0))
        connection = _connection(["Plate", "Beam"])
        model = _model([_plate(), beam], connection, _load(samples=samples))
        place_connection_loads(model)
        loads = {load.member_reference: load for load in model.load_groups[0].loads}
        # 0 to 1000 N/m over the first 2 m, 1000 to 2000 over the rest
        assert _total(loads["Beam"]) == pytest.approx([0.0, -1000.0, 0.0])
        assert _total(loads["Plate"]) == pytest.approx([0.0, -3000.0, 0.0])

    def test_local_axes_are_the_connections(self):
        # Local y of the connection is global z
        connection = _connection(["Plate"])
        model = _model([_plate()], connection, _load((0.0, -1000.0, 0.0), local=True))
        place_connection_loads(model)
        (load,) = model.load_groups[0].loads
        assert _total(load) == pytest.approx([0.0, 0.0, -4000.0])

    def test_a_connection_that_joins_nothing_is_refused(self):
        connection = _connection([])
        model = _model([_plate()], connection, _load())
        with pytest.raises(ModelExtractionError) as error:
            place_connection_loads(model)
        assert error.value.code == "E-LOD-018"
        assert "joins no member" in str(error.value)
        assert "Q" in error.value.ifc_guids and "Edge" in error.value.ifc_guids

    def test_a_member_across_it_does_not_take_it(self):
        beam = _beam("Post", (2, 0, 0), (2, 0, 3))
        connection = _connection(["Post"])
        model = _model([beam], connection, _load())
        with pytest.raises(ModelExtractionError) as error:
            place_connection_loads(model)
        assert error.value.code == "E-LOD-018"
        assert "Post" in str(error.value)

    def test_past_the_end_of_a_plate_is_refused(self):
        connection = _connection(["Plate"], end=(6, 0, 0))
        model = _model([_plate()], connection, _load(length=6.0))
        with pytest.raises(ModelExtractionError) as error:
            place_connection_loads(model)
        assert error.value.code == "E-LOD-018"

    def test_point_forces_are_refused(self):
        load = PointLoad(
            id="Q#1", position=[1.0, 0.0, 0.0], magnitude=1.0, direction=[0, -1, 0]
        )
        load.member_reference = "Edge"
        load.action_id = "Q"
        model = _model([_plate()], _connection(["Plate"]), load)
        with pytest.raises(ModelExtractionError) as error:
            place_connection_loads(model)
        assert error.value.code == "E-LOD-002"

    def test_a_moment_about_the_plates_normal_is_refused(self):
        load = _load()
        load.moment = np.array([0.0, 0.0, 10.0])
        model = _model([_plate()], _connection(["Plate"]), load)
        with pytest.raises(ModelExtractionError) as error:
            place_connection_loads(model)
        assert error.value.code == "E-LOD-005"

    def test_across_an_opening_is_refused(self):
        plate = _plate()
        plate.holes = [[[1.5, -0.5, 0], [2.5, -0.5, 0], [2.5, 0.5, 0], [1.5, 0.5, 0]]]
        model = _model([plate], _connection(["Plate"]), _load())
        with pytest.raises(ModelExtractionError) as error:
            place_connection_loads(model)
        assert error.value.code == "E-LOD-018"
        assert "1.500 to 2.500" in str(error.value)
