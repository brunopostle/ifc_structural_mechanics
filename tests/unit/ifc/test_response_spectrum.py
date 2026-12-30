"""Reading an earthquake from a load case (``ifc/response_spectrum.py``)."""

import ifcopenshell
import pytest

from ifc_structural_mechanics.domain.response_spectrum import response_spectrum_of
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import ModelExtractionError
from tests.helpers import plane_model, response_spectrum

POINTS = [(0.0, 2.0), (0.5, 5.0), (2.0, 1.0)]


@pytest.fixture
def path(tmp_path):
    return plane_model(
        tmp_path / "c.ifc",
        {"A": (0, 0), "B": (0, 4)},
        [("A", "B")],
        {"A": (True,) * 6},
        {"B": (0, -1000.0)},
        hinged=False,
        density=7850.0,
    )


def _read(path):
    (found,) = [
        s
        for g in Extractor(str(path)).extract_model().load_groups
        for s in [response_spectrum_of(g)]
        if s is not None
    ]
    return found


def _error(path):
    with pytest.raises(ModelExtractionError) as error:
        Extractor(str(path)).extract_model()
    return error.value


def test_it_is_read(path):
    response_spectrum(path, "EQ", POINTS, direction="Y", damping=0.02)
    found = _read(path)
    assert [t for t, _ in found.points] == [0.0, 0.5, 2.0]
    assert [a for _, a in found.points] == pytest.approx([2.0, 5.0, 1.0])
    assert (found.direction, found.axis, found.rule) == ("Y", 1, "CQC")
    assert found.damping == 0.02 and not found.residual_mass
    assert found.acceleration(0.25) == pytest.approx(3.5)
    assert found.covers(2.0) and not found.covers(2.1)


@pytest.mark.parametrize(
    "settings, says",
    [
        ({"direction": "x"}, "Direction is 'x'"),
        ({"direction": None}, "Direction is missing"),
        ({"rule": "ABS"}, "CombinationRule is 'ABS'"),
        ({"damping": None}, "DampingRatio is missing"),
        ({"damping": 5.0}, "between 0 and 1"),
        ({"Damping": ("IfcRatioMeasure", 0.05)}, "Damping is not one of"),
        ({"ResidualMass": ("IfcLabel", "yes")}, "IfcBoolean"),
        ({"points": [(0.5, 1.0), (0.5, 2.0)]}, "must rise"),
        ({"points": [(0.0, 1.0)]}, "two at least"),
        ({"points": [(0.0, -1.0), (1.0, 2.0)]}, "0 or more"),
    ],
)
def test_what_is_wrong_with_it_is_said(path, settings, says):
    points = settings.pop("points", POINTS)
    guid = response_spectrum(path, "EQ", points, **settings)
    error = _error(path)
    assert error.code == "E-EQK-001" and says in str(error)
    assert guid in error.ifc_guids


def test_srss_needs_no_damping(path):
    response_spectrum(path, "EQ", POINTS, rule="SRSS", damping=None)
    assert _read(path).damping is None


def test_an_acceleration_without_a_unit_is_in_the_files_length_unit(path):
    response_spectrum(path, "EQ", POINTS)
    model = ifcopenshell.open(str(path))
    (table,) = model.by_type("IfcPropertyTableValue")
    table.DefinedUnit = None
    (unit,) = [
        u
        for u in model.by_type("IfcUnitAssignment")[0].Units
        if getattr(u, "UnitType", None) == "LENGTHUNIT"
    ]
    assert unit.Prefix is None
    model.write(str(path))
    assert _read(path).points[1][1] == pytest.approx(5.0)
