"""CFD pressures as IFC structural loads (wind/mapping.py, 4co.2)."""

from pathlib import Path

import ifcopenshell
import ifcopenshell.api.root
import ifcopenshell.util.element
import numpy as np
import pytest

from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import WindLoadError
from ifc_structural_mechanics.wind.geometry import cfd_surfaces
from ifc_structural_mechanics.wind.internal import envelope
from ifc_structural_mechanics.wind.mapping import (
    PatchForces,
    _anticlockwise,
    _clip,
    _overlap,
    enclosed,
    on_face,
    read_case,
    read_patch,
    turned_back,
    uniform_loads,
    wind_loads,
    write_load_case,
)
from tests.helpers import slab_off_the_ground

MODELS = Path(__file__).resolve().parents[3] / "examples" / "analysis-models"
SLAB = MODELS / "ifcFiles" / "slab_01.ifc"


def _member(guid="plate", outline=((0, 0), (2, 0), (2, 2), (0, 2)), **axes):
    member = {
        "ifc_guid": guid,
        "load_transfer": False,
        "origin": [0.0, 0.0, 0.0],
        "x": [1.0, 0.0, 0.0],
        "y": [0.0, 1.0, 0.0],
        "z": [0.0, 0.0, 1.0],
        "outline": [list(map(float, p)) for p in outline],
        "holes": [],
    }
    member.update(axes)
    return member


def _faces(member, pressure, cell=0.25, lo=None, hi=None, side=1.0) -> PatchForces:
    """Square CFD faces over a rectangle of a member's plane.

    ``pressure`` is a number or a function of local (x, y). The faces' normals
    point out of the air into the surface: ``side`` +1 is air on the member's
    +z side, so a positive pressure pushes along -z.
    """
    outline = np.array(member["outline"], dtype=float)
    lo = outline.min(0) if lo is None else np.asarray(lo, dtype=float)
    hi = outline.max(0) if hi is None else np.asarray(hi, dtype=float)
    nx, ny = (np.round((hi - lo) / cell)).astype(int)
    xs, ys = np.linspace(lo[0], hi[0], nx + 1), np.linspace(lo[1], hi[1], ny + 1)
    axes = np.array([member["x"], member["y"], member["z"]], dtype=float)
    origin = np.array(member["origin"], dtype=float)
    centres, areas, forces, polygons = [], [], [], []
    for a, b in zip(xs, xs[1:]):
        for c, d in zip(ys, ys[1:]):
            corners = np.array([[a, c], [b, c], [b, d], [a, d]])
            if side > 0:  # wound so that the normal points into the surface
                corners = corners[::-1]
            xyz = origin + corners @ axes[:2]
            centre = origin + np.array([(a + b) / 2, (c + d) / 2]) @ axes[:2]
            p = pressure((a + b) / 2, (c + d) / 2) if callable(pressure) else pressure
            area = (b - a) * (d - c)
            centres.append(centre)
            areas.append(area)
            forces.append(-side * p * area * axes[2])
            polygons.append(xyz)
    return PatchForces(np.array(centres), np.array(areas), np.array(forces), polygons)


def test_one_plate_keeps_its_total_in_bins_along_its_axes():
    loads = wind_loads({"m000": _member()}, _faces(_member(), 100.0), 0.25, 1.0)
    (load,) = loads.members
    assert load.forces.sum(0) == pytest.approx([0, 0, -400])
    assert sorted(map(tuple, np.round(load.locations, 9))) == [
        (0.5, 0.5),
        (0.5, 1.5),
        (1.5, 0.5),
        (1.5, 1.5),
    ]
    assert loads.warnings == []


def test_loads_are_in_local_axes_times_the_factor():
    tilted = _member(
        origin=[1.0, 2.0, 3.0], x=[0, 1.0, 0], y=[0, 0, 1.0], z=[1.0, 0, 0]
    )
    loads = wind_loads({"m000": tilted}, _faces(tilted, 100.0), 0.25, 1.0, factor=1.5)
    (load,) = loads.members
    assert load.forces.sum(0) == pytest.approx([0, 0, -600])
    assert loads.total_force == pytest.approx([-600, 0, 0])


def test_sliver_plates_narrower_than_the_cells_each_get_their_share():
    # 25 plates 80 mm x 2 m side by side under 0.25 m CFD cells; the pressure
    # rises across them
    plates = {
        f"m{n:03d}": _member(
            f"p{n}",
            [(0.08 * n, 0), (0.08 * (n + 1), 0), (0.08 * (n + 1), 2), (0.08 * n, 2)],
        )
        for n in range(25)
    }
    faces = _faces(_member(), lambda x, y: 100.0 + 50 * x, lo=(0, 0), hi=(2, 2))
    loads = wind_loads(plates, faces, cell_size=0.25, bin_size=0.5)
    assert len(loads.members) == 25 and loads.warnings == []
    assert sum(m.forces.sum(0) for m in loads.members) == pytest.approx(
        faces.forces.sum(0), rel=1e-12
    )
    for n, load in enumerate(loads.members):
        # One row of four points along the middle of the plate
        assert load.locations[:, 0] == pytest.approx(np.full(4, 0.08 * n + 0.04))
        assert sorted(load.locations[:, 1]) == pytest.approx([0.25, 0.75, 1.25, 1.75])
        # Its share is the pressure of the faces over it times its area
        x = 0.08 * n + 0.04
        cell_centre = (np.floor(x / 0.25) + 0.5) * 0.25
        expected = -(100 + 50 * cell_centre) * 0.16
        straddles = np.floor(0.08 * n / 0.25) != np.floor(0.08 * (n + 1) / 0.25 - 1e-12)
        if not straddles:
            assert load.forces.sum(0)[2] == pytest.approx(expected)


def test_a_sliver_at_an_angle_to_its_local_axes_gets_points_on_its_middle():
    a = np.radians(30)
    along, across = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
    start = np.array([0.5, 0.2])
    outline = [
        start,
        start + 2 * along,
        start + 2 * along + 0.08 * across,
        start + 0.08 * across,
    ]
    plate = _member("sliver", outline)
    grid = _faces(plate, 100.0, cell=0.05, lo=(0, 0), hi=(3, 2))
    # Only the faces of the plane that touch the sliver, as the CFD would have
    rings = [np.array(outline)]
    touch = [i for i, p in enumerate(grid.polygons) if _overlap(rings, p[:, :2])[0] > 0]
    faces = PatchForces(
        grid.centres[touch],
        grid.area[touch],
        grid.forces[touch],
        [grid.polygons[i] for i in touch],
    )
    loads = wind_loads({"m000": plate}, faces, cell_size=0.05, bin_size=0.5)
    assert loads.warnings == []
    (load,) = loads.members
    assert len(load.locations) == 4
    middle = start + 0.04 * across
    offsets = (load.locations - middle) @ across
    assert offsets == pytest.approx(np.zeros(4), abs=2e-3)
    assert sorted((load.locations - middle) @ along) == pytest.approx(
        [0.25, 0.75, 1.25, 1.75], abs=0.02
    )


def test_faces_on_both_sides_add_up_to_the_net_load():
    member = _member()
    top = _faces(member, -80.0)  # suction above
    bottom = _faces(member, 30.0, side=-1.0)  # pressure below, pushing up
    loads = wind_loads({"m000": member}, PatchForces.join([top, bottom]), 0.25)
    (load,) = loads.members
    assert load.forces.sum(0) == pytest.approx([0, 0, 4 * 110])


def test_a_face_overhanging_a_free_edge_goes_to_the_member():
    member = _member()
    faces = _faces(member, 100.0, lo=(0, 0), hi=(2.25, 2))  # one column overhangs
    loads = wind_loads({"m000": member}, faces, 0.25)
    (load,) = loads.members
    assert load.forces.sum(0) == pytest.approx([0, 0, -450])
    assert load.locations[:, 0].max() < 2.0
    assert loads.warnings == []


def test_faces_half_over_the_edge_bring_all_their_force():
    member = _member()
    faces = _faces(member, 100.0, lo=(-0.125, -0.125), hi=(2.125, 2.125))
    loads = wind_loads({"m000": member}, faces, 0.25)
    assert loads.members[0].forces.sum(0) == pytest.approx([0, 0, -100 * 2.25**2])


def test_a_face_of_a_sharp_fold_stays_on_its_own_plate():
    # The second plate leans back over the first from its edge at x = 2, 70
    # degrees up: its lowest faces are within a cell of the first plate's plane
    flat = _member("flat")
    a = np.radians(70)
    leaning = _member(
        "leaning",
        [(0, 0), (2, 0), (2, 2), (0, 2)],
        origin=[2.0, 0, 0],
        x=[-np.cos(a), 0, np.sin(a)],
        y=[0, 1.0, 0],
        z=[-np.sin(a), 0, -np.cos(a)],
    )
    faces = PatchForces.join([_faces(flat, 100.0), _faces(leaning, 10.0)])
    loads = wind_loads({"m000": flat, "m001": leaning}, faces, 0.25)
    by_guid = {m.ifc_guid: m.forces.sum(0) for m in loads.members}
    assert by_guid["flat"] == pytest.approx([0, 0, -400])
    assert by_guid["leaning"] == pytest.approx([0, 0, -40])


def _prism(angle, length=3.0, holes=(), holed=(0,)):
    """The walls of a closed upright prism, its plan an isosceles triangle.

    Two walls of 1 m meet at ``angle`` degrees. Every other wall has its local
    z inwards, as the members' own normals say nothing of where the air is.
    """
    a = np.radians(angle)
    plan = np.array([[0, 0], [np.cos(a), np.sin(a)], [1.0, 0]])
    members, outward = {}, {}
    for n in range(3):
        p, q = plan[n], plan[(n + 1) % 3]
        width = float(np.linalg.norm(q - p))
        x = np.array([*(q - p) / width, 0.0])
        out = np.cross(x, [0, 0, 1.0]) * -1  # the plan is clockwise
        y = np.array([0, 0, 1.0])
        origin = np.array([*p, 0.0])
        if n == 1:
            x, origin = -x, np.array([*q, 0.0])
        members[f"m{n:03d}"] = _member(
            f"wall{n}",
            [(0, 0), (width, 0), (width, length), (0, length)],
            origin=origin.tolist(),
            x=x.tolist(),
            y=y.tolist(),
            z=np.cross(x, y).tolist(),
            holes=[list(map(list, h)) for h in holes] if n in holed else [],
        )
        outward[f"wall{n}"] = out
    return members, outward


@pytest.mark.parametrize("angle", [60, 50, 30, 15])
@pytest.mark.parametrize("holed", [(), (0,), (0, 2)])
def test_a_sharp_edge_gives_no_wall_the_pressure_on_the_next(angle, holed):
    # A face near the edge is also over the wall that leans back behind its own,
    # and so is one on a window there, in one wall or in both (wall 2 runs
    # towards the edge, so its window is at its far end)
    windows = [
        ((0.05, 1.0), (0.3, 1.0), (0.3, 2.0), (0.05, 2.0)),
        ((0.7, 1.0), (0.95, 1.0), (0.95, 2.0), (0.7, 2.0)),
    ]
    members, outward = _prism(angle, holes=windows, holed=holed)
    pressures = {"m000": 100.0, "m001": 10.0, "m002": -50.0}
    faces = PatchForces.join(
        [
            _faces(
                m,
                pressures[name],
                cell=0.1,
                side=float(np.sign(np.dot(m["z"], outward[m["ifc_guid"]]))),
            )
            for name, m in members.items()
        ]
    )
    loads = wind_loads(members, faces, 0.23)
    for load in loads.members:
        m = members[load.name]
        area = m["outline"][2][0] * m["outline"][2][1]
        force = load.forces.sum(0) @ np.array([m["x"], m["y"], m["z"]])
        assert force == pytest.approx(
            -pressures[load.name] * area * outward[load.ifc_guid], abs=1e-9
        )
        assert min(loads.sides[load.ifc_guid]) == 0.0
    # So the whole prism is the envelope, and its internal pressure adds up to 0
    walls, open_members = envelope(members, loads.sides, 0.0)
    assert len(walls) == 3 and open_members == []
    for wall in walls:
        assert wall.outward == pytest.approx(outward[wall.ifc_guid])
    assert sum(w.area * w.outward for w in walls) == pytest.approx(np.zeros(3))


def test_a_face_across_the_seam_of_a_bend_is_still_shared():
    # Two plates 20 degrees apart, side by side: a face flat on the first that
    # reaches over the second keeps giving it the part over it
    a = np.radians(20)
    first = _member("first")
    second = _member(
        "second",
        origin=[2.0, 0, 0],
        x=[np.cos(a), 0, -np.sin(a)],
        z=[np.sin(a), 0, np.cos(a)],
    )
    faces = _faces(first, 100.0, lo=(1.9, 0), hi=(2.1, 2))
    loads = wind_loads({"m000": first, "m001": second}, faces, 0.25)
    assert {m.ifc_guid for m in loads.members} == {"first", "second"}


def test_a_face_leaning_off_its_plate_at_an_edge_stays_on_that_plate():
    # A face 2 mm past the plate's edge at x = 2, leaning 80 degrees from it;
    # a plate parallel to the face, about 3 m away, is the nearest aligned member
    plate = _member("plate")
    a = np.radians(80)
    far = _member(
        "far",
        [(0, 0), (2, 0), (2, 2), (0, 2)],
        origin=[5.0, 0, 0],
        x=[-np.cos(a), 0, np.sin(a)],
        y=[0, 1.0, 0],
        z=[-np.sin(a), 0, -np.cos(a)],
    )
    normal = np.array(far["z"])  # the face's, 80 degrees from the plate's
    along = np.cross([0, 1.0, 0], normal)
    corner = np.array([2.002, 0.9, 0])
    polygon = np.array(
        [corner, corner + 0.02 * along, corner + [0, 0.2, 0] + 0.02 * along]
        + [corner + [0, 0.2, 0]]
    )
    area = 0.02 * 0.2
    edge = PatchForces(
        polygon.mean(0)[None], np.array([area]), -normal[None] * area, [polygon]
    )
    faces = PatchForces.join([_faces(plate, 100.0), _faces(far, 10.0), edge])
    loads = wind_loads({"m000": plate, "m001": far}, faces, 0.25)
    by_guid = {m.ifc_guid: m.forces.sum(0) for m in loads.members}
    assert by_guid["far"] == pytest.approx([0, 0, -40])
    assert by_guid["plate"] == pytest.approx([0, 0, -400] - normal * area)
    assert loads.warnings == []


def test_faces_far_from_every_member_are_reported():
    member = _member()
    faces = _faces(member, 100.0, lo=(0, 0), hi=(3, 2))
    loads = wind_loads({"m000": member}, faces, 0.25)
    (w,) = loads.warnings
    assert w["code"] == "W-WND-002" and w["ifc_guids"] == ["plate"]
    assert loads.members[0].forces.sum(0) == pytest.approx([0, 0, -600])


def test_a_face_loads_only_a_member_in_its_plane_and_direction():
    wall = _member(
        "wall",
        [(0, 0), (2, 0), (2, 2), (0, 2)],
        x=[1.0, 0, 0],
        y=[0, 0, 1.0],
        z=[0, -1.0, 0],
    )
    roof = _member("roof", [(0, 0), (2, 0), (2, 2), (0, 2)], origin=[0, 0, 2.0])
    faces = _faces(roof, 100.0)
    loads = wind_loads({"m000": wall, "m001": roof}, faces, 0.25)
    assert [m.ifc_guid for m in loads.members] == ["roof"]
    assert loads.warnings[0]["code"] == "W-WND-001"


def test_a_location_off_the_face_is_moved_onto_it():
    outline = _member()["outline"]
    point, move = on_face(outline, [], np.array([2.05, 1.0]))
    assert point == pytest.approx([2.0 - 1e-4, 1.0])
    assert move == pytest.approx(0.0501)
    hole = [[0.5, 0.5], [1.5, 0.5], [1.5, 1.5], [0.5, 1.5]]
    point, move = on_face(outline, [hole], np.array([1.0, 0.6]))
    assert point == pytest.approx([1.0, 0.5 - 1e-4])
    point, move = on_face(outline, [hole], np.array([0.2, 0.2]))
    assert move == 0.0


def test_an_opening_takes_no_load():
    # The opening cuts faces: the area that carries each bin's load leaves it out
    member = _member()
    member["holes"] = [[[0.4, 0.4], [1.6, 0.4], [1.6, 1.6], [0.4, 1.6]]]
    grid = _faces(member, 100.0)
    keep = [
        i
        for i, c in enumerate(grid.centres)
        if not (0.4 < c[0] < 1.6 and 0.4 < c[1] < 1.6)
    ]
    faces = PatchForces(
        grid.centres[keep],
        grid.area[keep],
        grid.forces[keep],
        [grid.polygons[i] for i in keep],
    )
    loads = wind_loads({"m000": member}, faces, 0.25, bin_size=1.0)
    (load,) = loads.members
    assert load.forces.sum(0) == pytest.approx(faces.forces.sum(0))
    # The bin at the origin: [0, 1] square less [0.4, 1] square
    corner = min(load.locations, key=lambda p: p.sum())
    assert corner == pytest.approx([0.3875, 0.3875])
    assert loads.warnings == []


def test_the_wind_on_a_closed_opening_goes_to_its_edge():
    # The CFD surface has the window shut: its faces go to the wall round it,
    # at the window's edge, without a warning
    wall = _member("wall", [(0, 0), (4, 0), (4, 4), (0, 4)])
    wall["holes"] = [[[1.0, 1.0], [3.0, 1.0], [3.0, 3.0], [1.0, 3.0]]]
    inner = _faces(wall, 100.0, lo=(1.0, 1.0), hi=(3.0, 3.0))
    loads = wind_loads({"m000": wall}, inner, 0.25, bin_size=0.5)
    assert loads.warnings == []
    (load,) = loads.members
    assert load.forces.sum(0) == pytest.approx([0, 0, -400])
    edge = np.abs(load.locations - 2.0).max(1)
    assert edge == pytest.approx(np.full(len(edge), 1.0 + 1e-4), abs=1e-3)


def test_a_bin_with_its_centre_in_an_opening_is_written_as_its_pieces():
    # One bin over the whole wall: its centre is in the window, so its pieces
    # are written where they are, on the wall, and none is moved
    wall = _member("wall", [(0, 0), (4, 0), (4, 4), (0, 4)])
    wall["holes"] = [[[1.0, 1.0], [3.0, 1.0], [3.0, 3.0], [1.0, 3.0]]]
    loads = wind_loads({"m000": wall}, _faces(wall, 100.0), 0.25, bin_size=4.0)
    assert loads.warnings == []
    (load,) = loads.members
    assert len(load.locations) > 1
    assert not any(
        1.0 < x < 3.0 and 1.0 < y < 3.0 for x, y in load.locations
    )  # all on the wall
    assert load.forces.sum(0) == pytest.approx([0, 0, -1600])
    moment = (load.forces[:, 2:] * load.locations).sum(0) / load.forces[:, 2].sum()
    # Faces on the window's diagonals are as near two edges and take one
    assert moment == pytest.approx([2.0, 2.0], abs=0.01)


def test_a_face_on_a_window_edge_to_rounding_is_clipped_without_dividing_by_zero():
    # A side of the face runs along a side of the window, and one of its ends
    # falls on the far side by rounding (found in programme-house's mapping)
    window = np.array(
        [
            [0.10973466400669674, 0.2032415440873966],
            [-0.10645884704917219, 0.01737543968969879],
            [0.18750401287646007, -0.10588501916732124],
        ]
    )
    face = np.array(
        [
            [0.042055748279892446, 0.1450565580784943],
            [-0.014944072474952316, 0.09605261442020271],
            [-0.07070390379426165, 0.1609106677369634],
            [-0.013704083039416892, 0.20991461139525497],
        ]
    )
    with np.errstate(all="raise"):
        clipped = _clip(face, _anticlockwise(window))
    assert np.isfinite(clipped).all()


def test_a_member_no_air_reaches_is_a_warning():
    members = {"m000": _member(), "m001": _member("inner", origin=[0, 0, 5.0])}
    loads = wind_loads(members, _faces(_member(), 1.0), 0.25)
    assert [m.ifc_guid for m in loads.members] == ["plate"]
    (w,) = loads.warnings
    assert w["code"] == "W-WND-001" and w["ifc_guids"] == ["inner"]


def test_a_lone_member_smaller_than_the_cells_is_an_error():
    small = _member(
        "small", [(0, 0), (0.2, 0), (0.2, 0.1), (0, 0.1)], origin=[0, 0, 5.0]
    )
    with pytest.raises(WindLoadError) as error:
        wind_loads({"m000": _member(), "m001": small}, _faces(_member(), 1.0), 0.25)
    assert error.value.code == "E-WND-003"
    assert error.value.ifc_guids == ["small"]


def _box_triangles(lo, hi):
    """The six faces of a box, two triangles each."""
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    c = np.array(
        [[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], float
    )
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4)]
    quads.append((1, 3, 7, 5))
    return np.array(
        [[c[a], c[b], c[d]] for a, b, _, d in quads]
        + [[c[b], c[e], c[d]] for _, b, e, d in quads]
    )


def _upright(guid, x, width, origin_y=0.0):
    # A wall in the plane x = const, its outline width along y, 2 m high
    return _member(
        guid,
        [(0, 0), (width, 0), (width, 2), (0, 2)],
        origin=[x, origin_y, 0.0],
        x=[0, 1.0, 0],
        y=[0, 0, 1.0],
        z=[1.0, 0, 0],
    )


def test_a_member_closed_in_on_every_side_is_enclosed():
    box = _box_triangles((0, 0, 0), (4, 4, 3))
    members = {
        "m000": _upright("stub", 2.0, 0.1, origin_y=1.0),  # inside the box
        "m001": _upright("wall", 0.0, 4.0),  # the box's own side
        "m002": _upright("outside", 6.0, 0.1),  # in the open
    }
    assert enclosed(members, box) == ["m000"]


def test_a_narrow_member_inside_the_building_is_a_warning_not_an_error():
    # No CFD face on the stub: too narrow to tell by size, but closed in
    box = _box_triangles((0, 0, 0), (4, 4, 3))
    roof = _member("roof", [(0, 0), (4, 0), (4, 4), (0, 4)], origin=[0, 0, 3.0])
    members = {"m000": roof, "m001": _upright("stub", 2.0, 0.1, origin_y=1.0)}
    faces = _faces(roof, 100.0)
    with pytest.raises(WindLoadError, match="E-WND-003"):
        wind_loads(members, faces, 0.25)
    loads = wind_loads(members, faces, 0.25, surface=box)
    (w,) = loads.warnings
    assert w["code"] == "W-WND-001" and w["ifc_guids"] == ["stub"]


def test_faces_must_add_up_to_the_cfd_force():
    faces = _faces(_member(), 100.0)
    wind_loads({"m000": _member()}, faces, 0.25, cfd_total=np.array([0, 0, -400.2]))
    with pytest.raises(WindLoadError) as error:
        wind_loads({"m000": _member()}, faces, 0.25, cfd_total=np.array([0, 0, -420]))
    assert error.value.code == "E-WND-004"


def test_turned_back_into_the_model_axes():
    assert turned_back([1, 0, 0], 90) == pytest.approx([0, 1, 0])


def test_a_case_without_output_is_an_error(tmp_path):
    with pytest.raises(WindLoadError) as error:
        read_case(tmp_path)
    assert error.value.code == "E-WND-005"


def _slab_case(tmp_path, pressure=100.0):
    """slab_01 with a uniform CFD pressure on its top: the file and the loads."""
    path = slab_off_the_ground(SLAB, tmp_path / "slab.ifc")
    (surface,) = cfd_surfaces(Extractor(str(path)).extract_model())
    member = surface.to_json()
    loads = wind_loads(
        {"m000": member},
        _faces(member, pressure),
        cell_size=0.25,
        bin_size=1.0,
    )
    return path, loads


def _written_totals(path):
    model = Extractor(str(path)).extract_model()
    return {
        g.name: model.ifc_load_totals[g.id]["force_N"]
        for g in model.load_groups
        if g.is_load_case
    }


def test_written_load_case_carries_the_whole_force(tmp_path):
    path, loads = _slab_case(tmp_path)
    ifc = ifcopenshell.open(str(path))
    (analysis_model,) = ifc.by_type("IfcStructuralAnalysisModel")
    case = write_load_case(
        ifc, analysis_model, loads, "Wind 000", 0.0, 1.0, 1.0, "test"
    )
    assert case.ActionSource == "WIND_W" and case.ActionType == "VARIABLE_Q"
    ifc.write(str(path))
    assert _written_totals(path)["Wind 000"] == pytest.approx([0, 0, -1500], rel=1e-9)


def test_a_second_run_replaces_the_first_and_keeps_combinations(tmp_path):
    path, loads = _slab_case(tmp_path)
    ifc = ifcopenshell.open(str(path))
    (analysis_model,) = ifc.by_type("IfcStructuralAnalysisModel")
    case = write_load_case(ifc, analysis_model, loads, "Wind 000", 0.0, 1.0, 1.0, "a")
    # The entities themselves: IfcOpenShell 0.9.0 has no API for combinations
    combination = ifcopenshell.api.root.create_entity(
        ifc, ifc_class="IfcStructuralLoadGroup", predefined_type="LOAD_COMBINATION"
    )
    combination.Name = "ULS"
    combination.ActionType = "NOTDEFINED"
    combination.ActionSource = "NOTDEFINED"
    rel = ifcopenshell.api.root.create_entity(
        ifc, ifc_class="IfcRelAssignsToGroupByFactor"
    )
    rel.RelatedObjects, rel.RelatingGroup, rel.Factor = [case], combination, 1.5
    analysis_model.LoadedBy = list(analysis_model.LoadedBy or []) + [combination]
    forces = len(ifc.by_type("IfcStructuralLoadSingleForce"))
    (tmp_path / "b").mkdir()
    _, doubled = _slab_case(tmp_path / "b", pressure=200.0)
    again = write_load_case(
        ifc, analysis_model, doubled, "Wind 000", 0.0, 1.0, 1.0, "b"
    )
    assert again == case
    assert len(ifc.by_type("IfcStructuralLoadSingleForce")) == forces
    cases = ifc.by_type("IfcStructuralLoadCase")
    assert [c.Name for c in cases if c.ActionSource == "WIND_W"] == ["Wind 000"]
    ifc.write(str(path))
    assert _written_totals(path)["Wind 000"] == pytest.approx([0, 0, -3000], rel=1e-9)
    ifc = ifcopenshell.open(str(path))
    (combination,) = [
        g for g in ifc.by_type("IfcStructuralLoadGroup") if g.Name == "ULS"
    ]
    grouped = [o for rel in combination.IsGroupedBy for o in rel.RelatedObjects]
    assert [o.Name for o in grouped] == ["Wind 000"]


def test_a_member_not_in_the_file_is_an_error(tmp_path):
    path, loads = _slab_case(tmp_path)
    loads.members[0].ifc_guid = "0000000000000000000000"
    ifc = ifcopenshell.open(str(path))
    (analysis_model,) = ifc.by_type("IfcStructuralAnalysisModel")
    with pytest.raises(WindLoadError) as error:
        write_load_case(ifc, analysis_model, loads, "Wind 000", 0.0, 1.0, 1.0, "")
    assert error.value.code == "E-WND-006"


def test_a_face_not_quite_planar_pushes_by_its_area_vector(tmp_path):
    """As OpenFOAM's Sf, which its own force adds up (E-WND-004).

    VTK's area and normal of a snapped face that is not planar put the faces
    of a shell of sliver plates 0.6% off the CFD's force (gxp).
    """
    pv = pytest.importorskip("pyvista")
    # A face of that CFD: VTK made its area 10% larger than its area vector
    face = np.array(
        [
            [-5.3065, -2.9648, 2.2935],
            [-5.1328, -2.8944, 2.2159],
            [-5.0537, -2.9752, 2.0951],
            [-5.0509, -3.1650, 1.9967],
            [-5.2976, -3.1297, 2.0489],
            [-5.3584, -3.1341, 2.2348],
        ]
    )
    surface = pv.PolyData(face, faces=[6, 0, 1, 2, 3, 4, 5])
    surface.cell_data["pStatic"] = [100.0]
    path = tmp_path / "buildings.vtp"
    surface.save(str(path))
    patch = read_patch(path)
    vector = 0.5 * np.cross(face, np.roll(face, -1, axis=0)).sum(axis=0)
    assert patch.forces[0] == pytest.approx(100.0 * vector)
    assert patch.area[0] == pytest.approx(np.linalg.norm(vector))


def test_uniform_loads_keep_each_member_s_force_over_its_net_area():
    """4co.24: one pressure a member, the force at the centroid of its face."""
    wall = _member(
        origin=[1.0, 2.0, 3.0],
        x=[0, 1.0, 0],
        y=[0, 0, 1.0],
        z=[1.0, 0, 0],
        outline=((0, 0), (4, 0), (4, 2), (0, 2)),
        holes=[[[1.0, 0.5], [2.0, 0.5], [2.0, 1.5], [1.0, 1.5]]],
    )
    # Pressure growing with height, as a wall's
    loads = wind_loads(
        {"m000": wall}, _faces(wall, lambda x, y: 100.0 * (1 + y)), 0.25, 0.5
    )
    # Turned back from a case whose wind blew along the model's +y
    uniform = uniform_loads(loads, {"m000": wall}, 90.0)
    (member,) = uniform.members
    total = turned_back(loads.total_force, 90.0)
    assert member.area == pytest.approx(7.0)
    assert member.pressure * member.area == pytest.approx(total)
    assert uniform.force == pytest.approx(total)
    # The opening is off the middle, so the centroid is too: x = (16 - 1.5) / 7
    local_centroid = np.array([1.0, 2.0, 3.0]) + [0, 14.5 / 7, 1.0]
    assert member.centroid == pytest.approx(turned_back(local_centroid, 90.0))
    assert uniform.moment == pytest.approx(np.cross(member.centroid, total))
    # The binned loads' moment, from their points in the wall's axes
    (load,) = loads.members
    axes = np.array([wall["x"], wall["y"], wall["z"]])
    points = np.array([1.0, 2.0, 3.0]) + load.locations @ axes[:2]
    assert uniform.binned_moment == pytest.approx(
        turned_back(np.cross(points, load.forces @ axes).sum(0), 90.0)
    )
    # What the uniform pressure leaves out: the pressure's change up the wall
    assert member.own_moment > 0.05 * np.linalg.norm(total)
    assert uniform.largest_own_moments() == [member]


def test_a_uniform_pressure_leaves_no_moment_out():
    loads = wind_loads({"m000": _member()}, _faces(_member(), 100.0), 0.25, 1.0)
    uniform = uniform_loads(loads, {"m000": _member()}, 0.0)
    assert uniform.members[0].own_moment == pytest.approx(0.0, abs=1e-9)
    assert uniform.moment == pytest.approx(uniform.binned_moment)


def test_uniform_loads_are_written_as_constant_planar_forces(tmp_path):
    path, loads = _slab_case(tmp_path)
    (surface,) = cfd_surfaces(Extractor(str(path)).extract_model())
    uniform = uniform_loads(loads, {"m000": surface.to_json()}, 0.0)
    ifc = ifcopenshell.open(str(path))
    (analysis_model,) = ifc.by_type("IfcStructuralAnalysisModel")
    case = write_load_case(
        ifc, analysis_model, loads, "Wind 000", 0.0, 1.0, 1.0, "a", uniform=uniform
    )
    (action,) = [
        o
        for rel in case.IsGroupedBy
        for o in rel.RelatedObjects
        if o.is_a("IfcStructuralSurfaceAction")
    ]
    assert action.PredefinedType == "CONST"
    assert action.GlobalOrLocal == "GLOBAL_COORDS"
    assert action.ProjectedOrTrue == "TRUE_LENGTH"
    assert action.AppliedLoad.is_a("IfcStructuralLoadPlanarForce")
    assert not ifc.by_type("IfcStructuralLoadSingleForce")
    pset = ifcopenshell.util.element.get_pset(case, "BBIM_Wind")
    assert pset["Distribution"] == "UNIFORM"
    ifc.write(str(path))
    assert _written_totals(path)["Wind 000"] == pytest.approx([0, 0, -1500], rel=1e-9)
    # Run again binned: the planar forces go
    ifc = ifcopenshell.open(str(path))
    (analysis_model,) = ifc.by_type("IfcStructuralAnalysisModel")
    write_load_case(ifc, analysis_model, loads, "Wind 000", 0.0, 1.0, 1.0, "b")
    assert not ifc.by_type("IfcStructuralLoadPlanarForce")
    (case,) = [c for c in ifc.by_type("IfcStructuralLoadCase") if c.Name == "Wind 000"]
    pset = ifcopenshell.util.element.get_pset(case, "BBIM_Wind")
    assert pset["Distribution"] == "DISCRETE"
