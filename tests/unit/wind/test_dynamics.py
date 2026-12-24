"""The natural frequency along each wind, from a modal analysis's modes."""

import math
from pathlib import Path

import pytest

from ifc_structural_mechanics.wind.dynamics import Modes, along_wind, fundamental


def _mode(n, hz, x=0.0, y=0.0, mechanism=False):
    return {
        "mode": n,
        "frequency_Hz": hz,
        "mechanism": mechanism,
        "participation_factors": {"x": x, "y": y, "z": 0.0},
    }


def _modes(*modes, mass=100.0):
    return Modes(results=Path("modal/results.json"), mass=mass, modes=list(modes))


def test_the_lowest_mode_that_sways_along_the_wind():
    # A roof bouncing (no mass along x or y), then a sway along y, then x
    modes = _modes(_mode(1, 0.5), _mode(2, 0.8, y=8.0), _mode(3, 1.5, x=6.0))
    along_y = along_wind(modes, 90.0)
    assert (along_y.mode, along_y.frequency) == (2, 0.8)
    assert along_y.mass_fraction == pytest.approx(0.64)
    assert along_y.flexible
    along_x = along_wind(modes, 0.0)
    assert (along_x.mode, along_x.frequency) == (3, 1.5)
    assert along_x.flexible is False
    # A wind blowing the other way excites the same modes
    assert along_wind(modes, 180.0).mode == 3


def test_a_skew_wind_takes_the_participation_along_it():
    # Under 10% of the mass along x or y alone, but 0.18 along the diagonal
    g = math.sqrt(9.0)
    modes = _modes(_mode(1, 0.7, x=g, y=g), mass=100.0)
    assert along_wind(modes, 0.0).mode is None
    diagonal = along_wind(modes, 45.0)
    assert diagonal.mode == 1
    assert diagonal.mass_fraction == pytest.approx(0.18)
    # Along the other diagonal the two cancel
    assert along_wind(modes, 135.0).mode is None


def test_a_mechanism_is_passed_over():
    modes = _modes(_mode(1, 0.0, x=9.0, mechanism=True), _mode(2, 3.0, x=9.0))
    assert along_wind(modes, 0.0).mode == 2


def test_no_sway_among_the_modes_found():
    # Every mode found is above 1 Hz: the sway is higher still, so not flexible
    above = along_wind(_modes(_mode(1, 2.0), _mode(2, 4.0)), 0.0)
    assert above.mode is None and above.above == 4.0
    assert above.flexible is False
    # The modes found are all under 1 Hz: not known
    under = along_wind(_modes(_mode(1, 0.2), _mode(2, 0.6)), 0.0)
    assert under.flexible is None


def test_the_building_s_n1_is_its_lowest_sway_whatever_the_wind():
    # A sway along y at 0.4 Hz: a wind along x does not move it, but the
    # building is flexible all the same (ASCE 7-22 26.2)
    modes = _modes(_mode(1, 0.3), _mode(2, 0.4, y=5.0), _mode(3, 2.0, x=8.0))
    assert along_wind(modes, 0.0).mode == 3
    building = fundamental(modes)
    assert (building.mode, building.frequency) == (2, 0.4)
    assert building.mass_fraction == pytest.approx(0.25)
    assert building.flexible
    # Two components under 10% each that add up to more
    skew = fundamental(_modes(_mode(1, 0.5, x=2.5, y=2.5)))
    assert skew.mode == 1 and skew.mass_fraction == pytest.approx(0.125)
