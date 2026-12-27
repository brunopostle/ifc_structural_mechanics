"""The envelope that internal pressure loads, from the sides the CFD loaded."""

import numpy as np
import pytest

from ifc_structural_mechanics.wind.internal import ONE_SIDED, envelope, net_area


def _member(guid, origin=(0.0, 0.0, 0.0), z=(0.0, 0.0, 1.0), holes=()):
    """A 4 x 2 m rectangle in its local x, y."""
    x = (1.0, 0.0, 0.0) if abs(z[2]) > 0.5 else (0.0, 0.0, 1.0)
    y = tuple(np.cross(z, x))
    return {
        "ifc_guid": guid,
        "origin": list(origin),
        "x": list(x),
        "y": list(y),
        "z": list(z),
        "outline": [[0, 0], [4, 0], [4, 2], [0, 2]],
        "holes": [list(h) for h in holes],
    }


def test_net_area_takes_the_openings_away():
    member = _member("a", holes=[[[1, 0.5], [1, 1.5], [2, 1.5], [2, 0.5]]])
    area, centroid = net_area(member)
    assert area == pytest.approx(7.0)
    # 8 m2 at x 2, less 1 m2 at x 1.5
    assert centroid == pytest.approx([(16.0 - 1.5) / 7.0, 1.0])


def test_a_window_s_internal_pressure_stays_on_its_wall():
    """The CFD closes the opening and gives its wind to the wall round it,
    so the internal pressure is on the whole face, spread over the rest."""
    hole = [[1, 0.5], [1, 1.5], [2, 1.5], [2, 0.5]]
    members = {"m000": _member("wall", holes=[hole])}
    (wall,), _ = envelope(members, {"wall": (8.0, 0.0)}, 0.0)
    assert wall.area == pytest.approx(8.0)
    assert wall.net_area == pytest.approx(7.0)
    # Written over the 7 m2 left, the planar force carries the 8 m2's load
    assert wall.scale * wall.net_area == pytest.approx(wall.area)
    assert wall.centroid[:2] == pytest.approx([(16.0 - 1.5) / 7.0, 1.0])


def test_a_member_with_air_on_one_side_is_envelope_and_faces_that_way():
    members = {"m000": _member("roof", origin=(0.0, 0.0, 3.0))}
    # Air above (+z): the outside is up
    inside, both = envelope(members, {"roof": (8.0, 0.0)}, 0.0)
    (roof,) = inside
    assert roof.outward == pytest.approx([0.0, 0.0, 1.0])
    assert roof.area == pytest.approx(8.0)
    assert roof.centroid == pytest.approx([2.0, 1.0, 3.0])
    assert both == []
    # Air below: the outside is down
    (roof,), _ = envelope(members, {"roof": (0.0, 8.0)}, 0.0)
    assert roof.outward == pytest.approx([0.0, 0.0, -1.0])


def test_air_on_both_sides_is_no_envelope():
    members = {"m000": _member("canopy")}
    inside, both = envelope(members, {"canopy": (8.0, 7.0)}, 0.0)
    assert inside == [] and both == ["canopy"]


def test_a_little_air_on_the_other_side_is_still_envelope():
    """An eave's overhang: faces under it too."""
    members = {"m000": _member("roof")}
    small = ONE_SIDED * 0.9
    inside, both = envelope(members, {"roof": (1.0 - small, small)}, 0.0)
    assert len(inside) == 1 and both == []


def test_a_member_the_wind_did_not_reach_is_neither():
    members = {"m000": _member("inner")}
    assert envelope(members, {}, 0.0) == ([], [])


def test_the_case_s_axes_turn_back_to_the_model_s():
    """A case turned 90 degrees: its +x is the model's +y."""
    members = {"m000": _member("wall", origin=(5.0, 0.0, 0.0), z=(1.0, 0.0, 0.0))}
    (wall,), _ = envelope(members, {"wall": (8.0, 0.0)}, 90.0)
    assert wall.outward == pytest.approx([0.0, 1.0, 0.0])
    # Its middle is at (5, -1, 2) in the case: 2 m up its local x (the
    # model's z) and 1 m along its local y (-y)
    assert wall.centroid == pytest.approx([1.0, 5.0, 2.0])
