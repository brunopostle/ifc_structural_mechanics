"""One value at the element ends of a member tied to a surface (``swo``)."""

import pytest

from ifc_structural_mechanics.domain.load import PointLoad
from ifc_structural_mechanics.domain.property import Material, Section
from ifc_structural_mechanics.domain.structural_member import CurveMember
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from ifc_structural_mechanics.export.results_exporter import ResultsExporter


def _curve(member_id, start, end):
    return CurveMember(
        id=member_id,
        geometry=[list(start), list(end)],
        material=Material(
            id="m", name="C30", density=2500.0, elastic_modulus=33e9, poisson_ratio=0.2
        ),
        section=Section.create_rectangular_section("s", "r", width=0.3, height=0.4),
    )


def _records():
    """Two elements of 1 m meeting at 1 m, one-sided there."""
    return [
        {"element_id": 1, "position": -1.0, "distance": 0.0, "Mf1": 0.0},
        {"element_id": 1, "position": 0.0, "distance": 0.5, "Mf1": -2.0},
        {"element_id": 1, "position": 1.0, "distance": 1.0, "Mf1": -8.0},
        {"element_id": 2, "position": -1.0, "distance": 1.0, "Mf1": 0.0},
        {"element_id": 2, "position": 0.0, "distance": 1.5, "Mf1": -2.0},
        {"element_id": 2, "position": 1.0, "distance": 2.0, "Mf1": 0.0},
    ]


def _join(model, beam):
    records = _records()
    exporter = ResultsExporter(model, {"displacement": [], "stress": []})
    exporter._join_tie_knots(records, beam, None)
    return [r["Mf1"] for r in records if r["distance"] == 1.0]


def _model(*members):
    model = StructuralModel(id="model")
    for member in members:
        model.add_member(member)
    return model


def test_a_knot_the_tie_alone_makes_has_the_mean():
    beam = _curve("beam", (0, 0, -0.32), (2, 0, -0.32))
    beam.tied_to_surface_members = ["slab"]

    assert _join(_model(beam), beam) == [-4.0, -4.0]


def test_a_column_under_the_knot_keeps_its_jump():
    beam = _curve("beam", (0, 0, -0.32), (2, 0, -0.32))
    beam.tied_to_surface_members = ["slab"]
    column = _curve("column", (1, 0, -3.0), (1, 0, -0.52))

    assert _join(_model(beam, column), beam) == [-8.0, 0.0]


def test_a_beam_crossing_at_the_knot_keeps_its_jump():
    beam = _curve("beam", (0, 0, -0.32), (2, 0, -0.32))
    beam.tied_to_surface_members = ["slab"]
    other = _curve("other", (1, -3, -0.32), (1, 3, -0.32))

    assert _join(_model(beam, other), beam) == [-8.0, 0.0]


def test_a_point_load_at_the_knot_keeps_its_jump():
    beam = _curve("beam", (0, 0, -0.32), (2, 0, -0.32))
    beam.tied_to_surface_members = ["slab"]
    beam.loads = [
        PointLoad(id="p", magnitude=1.0, direction=[0, 0, -1], position=[1, 0, 0])
    ]

    assert _join(_model(beam), beam) == [-8.0, 0.0]


def test_a_member_far_off_its_axis_does_not_count():
    beam = _curve("beam", (0, 0, -0.32), (2, 0, -0.32))
    beam.tied_to_surface_members = ["slab"]
    column = _curve("column", (1, 3, -3.0), (1, 3, 0.0))

    assert _join(_model(beam, column), beam) == [pytest.approx(-4.0)] * 2
