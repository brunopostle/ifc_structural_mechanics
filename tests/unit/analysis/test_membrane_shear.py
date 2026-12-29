"""When a membrane's shear force across its plane is worth a warning."""

from types import SimpleNamespace

import pytest

from ifc_structural_mechanics.analysis.membranes import check_membranes


def _warned(**cases):
    """Whether a wall is warned of; each case is (across, in plane) in N/m."""
    fields = {
        case: {
            "vx_N_per_m": [0.0, -across],
            "vy_N_per_m": [0.0, 0.0],
            "nx_N_per_m": [0.0, 0.0],
            "ny_N_per_m": [-within, 0.0],
            "nxy_N_per_m": [0.0, 0.0],
        }
        for case, (across, within) in cases.items()
    }
    wall = SimpleNamespace(id="wall", ifc_guid="GUID", membrane=True)
    found = check_membranes(
        {"members": [{"id": "wall", "surface_fields": fields}]},
        SimpleNamespace(members=[wall]),
    )
    assert all(w["code"] == "W-RES-009" for w in found)
    return bool(found)


@pytest.mark.parametrize("dead", [(3681.0, 34611.0), (5596.0, 92357.0)])
def test_more_than_a_twentieth_of_the_force_in_its_plane(dead):
    assert _warned(dead=dead)


def test_less_than_a_twentieth():
    assert not _warned(dead=(429.0, 12666.0))


@pytest.mark.parametrize("wind", [(6.0, 0.0), (95.0, 1115.0)])
def test_a_load_case_that_leaves_it_nearly_unloaded(wind):
    """Noise beside what the wall carries in another load case."""
    assert not _warned(dead=(2.0, 5385.0 if wind[1] == 0 else 14860.0), wind=wind)


def test_a_push_in_another_load_case_is_not_hidden_by_gravity():
    assert _warned(dead=(0.0, 50000.0), wind=(2000.0, 1000.0))


def test_a_push_with_nothing_in_its_plane():
    assert _warned(wind=(50.0, 0.0))
