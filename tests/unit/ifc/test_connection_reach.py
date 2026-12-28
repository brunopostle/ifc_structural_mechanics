"""Connections that do not lie on their members are found as the file is read
(94g.46): every pair with its distance, in one error (E-JNT-011).

A house model had 150 connections off their members (floors 171 mm above the
walls they bear on), found by the writer after Gmsh, for curve members only,
one at a time.
"""

import os

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.domain.structural_connection import (  # noqa: E402
    PointConnection,
    RigidConnection,
)
from ifc_structural_mechanics.domain.structural_member import (  # noqa: E402
    CurveMember,
    SurfaceMember,
)
from ifc_structural_mechanics.domain.structural_model import (  # noqa: E402
    StructuralModel,
)
from ifc_structural_mechanics.ifc.connection_reach import (  # noqa: E402
    connections_off_members,
)
from ifc_structural_mechanics.ifc.extractor import Extractor  # noqa: E402
from ifc_structural_mechanics.utils.error_handling import (  # noqa: E402
    ModelExtractionError,
)

IFC_DIR = os.path.join("examples", "analysis-models", "ifcFiles")
_FILES = []  # An entity is only valid while its file is alive
INCH = 0.0254  # portal_01's length unit


def _portal():
    model = ifcopenshell.open(os.path.join(IFC_DIR, "portal_01.ifc"))
    _FILES.append(model)
    return model


def _move(connection, by):
    """Move a point connection by (dx, dy, dz) in file units, with a vertex of
    its own: its members' edges share the one it has."""
    representation = connection.Representation.Representations[0]
    x, y, z = representation.Items[0].VertexGeometry.Coordinates
    point = connection.file.createIfcCartesianPoint((x + by[0], y + by[1], z + by[2]))
    representation.Items = [connection.file.createIfcVertexPoint(point)]


def _joint(model, name):
    (connection,) = [
        c for c in model.by_type("IfcStructuralPointConnection") if c.Name == name
    ]
    return connection


def _refused(model):
    with pytest.raises(ModelExtractionError) as error:
        Extractor(model).extract_model()
    return error.value


def test_a_joint_above_its_members_names_each_with_its_distance():
    model = _portal()
    joint = _joint(model, "Point Connection #2")
    _move(joint, (0.0, 0.0, 0.171 / INCH))
    error = _refused(model)
    assert error.code == "E-JNT-011"
    message = str(error)
    assert "2 connection(s) lie further than 20 mm" in message
    for relation in joint.ConnectsStructuralMembers:
        member = relation.RelatingStructuralMember.GlobalId
        assert f"{joint.GlobalId} from {member} (0.171 m)" in message
        assert member in error.ifc_guids
    assert joint.GlobalId in error.ifc_guids


def test_every_connection_off_its_members_is_in_one_error():
    model = _portal()
    _move(_joint(model, "Point Connection #2"), (0.0, 0.0, 0.3 / INCH))
    _move(_joint(model, "Point Connection #3"), (0.0, 0.5 / INCH, 0.0))
    error = _refused(model)
    assert error.code == "E-JNT-011"
    message = str(error)
    assert "3 connection(s)" in message
    # Farthest first
    assert message.index("(0.500 m)") < message.index("(0.300 m)")


def test_with_members_that_cannot_be_analysed_too():
    model = _portal()
    _move(_joint(model, "Point Connection #2"), (0.0, 0.0, 0.3 / INCH))
    model.by_type("IfcStructuralCurveMember")[0].PredefinedType = "CABLE"
    error = _refused(model)
    assert error.code == "E-IFC-012"
    assert {"E-JNT-011", "E-IFC-007"} <= {e.code for e in error.errors}


def test_a_joint_within_the_tolerance_is_read():
    model = _portal()
    _move(_joint(model, "Point Connection #2"), (0.0, 0.0, 0.015 / INCH))
    Extractor(model).extract_model()


def test_a_stated_eccentricity_is_not_measured():
    """building_01's columns stop 0.6 m short of their joints, as stated."""
    Extractor(os.path.join(IFC_DIR, "building_01.ifc")).extract_model()


def test_a_downstand_beam_along_its_line_joint_is_read():
    """The line joint takes the beam's 0.32 m offset from the geometry."""
    path = os.path.join("tests", "test_data", "eccentric_downstand_beam.ifc")
    Extractor(path).extract_model()


# The geometry, on domain models


def _slab(model):
    slab = SurfaceMember(
        "slab",
        [[0.0, 0.0, 3.0], [4.0, 0.0, 3.0], [4.0, 2.0, 3.0], [2.0, 2.0, 3.0],
         [2.0, 4.0, 3.0], [0.0, 4.0, 3.0]],  # fmt: skip
        None,
        None,
        allow_none_props=True,
    )
    model.add_member(slab)
    return slab


def _beam(model, start, end, name="beam"):
    beam = CurveMember(name, [start, end], None, None, allow_none_props=True)
    model.add_member(beam)
    return beam


def _point(model, position, members, name="joint"):
    connection = PointConnection(name, [float(v) for v in position])
    for member in members:
        connection.connect_member(member)
    model.add_connection(connection)
    return connection


def _line(model, start, end, members, name="line"):
    connection = RigidConnection(name, [(a + b) / 2 for a, b in zip(start, end)])
    connection.edge = [list(start), list(end)]
    for member in members:
        connection.connect_member(member)
    model.add_connection(connection)
    return connection


def _off(model):
    return connections_off_members(model, ifcopenshell.file())


def test_a_point_in_a_slab_lies_on_it():
    model = StructuralModel("m")
    _slab(model)
    _point(model, (1.0, 3.0, 3.0), ["slab"])
    assert _off(model) is None


def test_a_point_over_a_slab_lies_off_it():
    model = StructuralModel("m")
    _slab(model)
    _point(model, (1.0, 1.0, 3.171), ["slab"])
    assert "(0.171 m)" in str(_off(model))


def test_a_point_in_the_plane_outside_an_l_shaped_slab():
    """In the notch of the L, inside its convex hull."""
    model = StructuralModel("m")
    _slab(model)
    _point(model, (3.0, 3.0, 3.0), ["slab"])
    assert "(1.000 m)" in str(_off(model))


def test_a_wall_top_line_under_a_floor():
    """A floor drawn at its top, joined along the wall's own top 171 mm under."""
    model = StructuralModel("m")
    _slab(model)
    _line(model, (0.0, 0.0, 2.829), (0.0, 4.0, 2.829), ["slab"])
    assert "(0.171 m)" in str(_off(model))


def test_a_line_along_a_slab_edge_lies_on_it():
    model = StructuralModel("m")
    _slab(model)
    _line(model, (0.0, 0.0, 3.0), (0.0, 4.0, 3.0), ["slab"])
    assert _off(model) is None


def test_a_line_across_a_beam_off_it():
    """Not along the beam: not a downstand beam's line joint."""
    model = StructuralModel("m")
    _beam(model, [0.0, -1.0, 2.7], [0.0, 1.0, 2.7])
    _line(model, (-1.0, 0.0, 3.0), (1.0, 0.0, 3.0), ["beam"])
    assert "(0.300 m)" in str(_off(model))


def test_a_beam_along_a_line_joint_far_away():
    model = StructuralModel("m")
    _beam(model, [0.0, 0.0, 0.5], [0.0, 4.0, 0.5])
    _line(model, (0.0, 0.0, 3.0), (0.0, 4.0, 3.0), ["beam"])
    assert "(2.500 m)" in str(_off(model))


# ifc-analysis check lists what analyze would stop on (94g.51)


def _check(model, tmp_path, *options):
    import json

    from click.testing import CliRunner

    from ifc_structural_mechanics.cli.commands import cli

    path = tmp_path / "model.ifc"
    model.write(str(path))
    run = CliRunner().invoke(cli, ["check", str(path), *options])
    return run, (json.loads(run.output) if "--json-output" in options else None)


def test_check_lists_each_error_extraction_finds(tmp_path):
    model = _portal()
    _move(_joint(model, "Point Connection #2"), (0.0, 0.0, 0.3 / INCH))
    cable = model.by_type("IfcStructuralCurveMember")[0]
    cable.PredefinedType = "CABLE"
    run, output = _check(model, tmp_path, "--json-output")
    assert run.exit_code == 1, run.output
    errors = {e["code"]: e for e in output["errors"]}
    assert set(errors) == {"E-JNT-011", "E-IFC-007"}
    assert cable.GlobalId in errors["E-IFC-007"]["ifc_guids"]
    assert all(e["analysis_model"] for e in output["errors"])
    # Its member type is in the errors already
    assert "W-BLD-013" not in {f["code"] for f in output["findings"]}


def test_check_prints_them_before_the_findings(tmp_path):
    model = _portal()
    _move(_joint(model, "Point Connection #2"), (0.0, 0.0, 0.3 / INCH))
    run, _ = _check(model, tmp_path)
    assert run.exit_code == 1
    first, second = run.output.splitlines()[:2]
    assert first.startswith("1. ") and "[E-JNT-011]" in first
    assert second.startswith("2. [W-BLD-001]")


def test_check_of_an_analysable_file_has_no_errors(tmp_path):
    run, output = _check(_portal(), tmp_path, "--json-output")
    assert output["errors"] == []
    # portal_01 links no member to a building element
    assert [f["code"] for f in output["findings"]] == ["W-BLD-001"]
