"""Axes of support conditions and member-side releases, read from structure_01."""

import os

import numpy as np
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.analysis.boundary_condition_handling import (  # noqa: E402
    get_constrained_dofs,
)
from ifc_structural_mechanics.ifc.connections_extractor import (  # noqa: E402
    ConnectionsExtractor,
)
from tests.helpers import all_connections  # noqa: E402

STRUCTURE = os.path.join("examples", "analysis-models", "ifcFiles", "structure_01.ifc")

pytestmark = pytest.mark.skipif(
    not os.path.exists(STRUCTURE), reason="example models submodule missing"
)

WALL_BASE = "23RzRvjKn8ShwJhkKFN1Ew"
SLAB_ON_WALL = "0ZaxF2PWvBXhifWDnUHnLy"
COLUMN_01_BASE = "3WBDi6os95XhE$8EzpwpbI"
COLUMN_02_BASE = "1jYp7Sgz9FXxB_e1tB9r7v"
SLAB = "1$jJrOdiH0nvjT6U$k3$lL"
COLUMN_01 = "3T5bCykkv89wwlZFZHhR1M"


@pytest.fixture(scope="module")
def connections():
    extractor = ConnectionsExtractor(ifcopenshell.open(STRUCTURE))
    return {c.id: c for c in all_connections(extractor)}


def test_line_support_axes_follow_its_edge(connections):
    """Local x runs along the edge (global Y); Axis (global X) is local z."""
    assert connections[WALL_BASE].local_axes == [
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
        [1.0, 0.0, 0.0],
    ]


def test_point_support_axes_come_from_its_coordinate_system(connections):
    """RefDirection (global Y) is local x; Axis (global X) is local z."""
    support = connections[COLUMN_02_BASE]
    assert support.local_axes == [[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]]
    assert get_constrained_dofs(support) == [1, 2, 3, 4, 5, 6]


def test_wall_base_is_held_about_its_own_edge(connections):
    """T,T,T,T,F,F in the edge's axes: rotation about global Y, not X."""
    assert get_constrained_dofs(connections[WALL_BASE]) == [1, 2, 3, 5]


def test_edge_condition_releases_are_read(connections):
    """IfcBoundaryEdgeCondition names its stiffnesses ...ByLengthX."""
    joint = connections[SLAB_ON_WALL]
    assert joint.released_dofs_by_member == {SLAB: [4, 5, 6]}


def test_column_release_is_in_the_axes_of_its_relation(connections):
    """Relation x is the column axis (global Z): dry and drz are global X and Y."""
    base = connections[COLUMN_01_BASE]
    assert base.released_dofs_by_member == {COLUMN_01: [5, 6]}
    assert base.release_axes_by_member[COLUMN_01][0] == [0.0, 0.0, 1.0]
    assert get_constrained_dofs(base) == [1, 2, 3, 6]


# ---------------------------------------------------------------------------
# A curve connection whose Axis does not give its axes (chq)
# ---------------------------------------------------------------------------


def _structure_with_wall_base_axis(axis):
    """structure_01 with the wall base's Axis replaced (None: removed)."""
    model = ifcopenshell.open(STRUCTURE)
    support = model.by_guid(WALL_BASE)
    support.Axis = model.createIfcDirection(axis) if axis else None
    return model, support


def test_axis_along_the_edge_is_an_error():
    """balrobs' Bonsai exports: Axis along the edge, T,T,T,T,F,F (#10419)."""
    from ifc_structural_mechanics.utils.error_handling import ModelExtractionError

    model, _ = _structure_with_wall_base_axis((0.0, 1.0, 0.0))
    with pytest.raises(ModelExtractionError) as error:
        all_connections(ConnectionsExtractor(model))
    assert error.value.code == "E-SUP-010"
    assert WALL_BASE in error.value.ifc_guids
    assert "along its edge" in str(error.value)


def test_axis_along_the_edge_does_not_matter_when_held_alike():
    model, support = _structure_with_wall_base_axis((0.0, 1.0, 0.0))
    held = model.createIfcBoolean(True)
    condition = support.AppliedCondition
    condition.RotationalStiffnessByLengthY = held
    condition.RotationalStiffnessByLengthZ = held
    extractor = ConnectionsExtractor(model)
    found = {c.id: c for c in all_connections(extractor)}
    assert found[WALL_BASE].local_axes is None
    assert get_constrained_dofs(found[WALL_BASE]) == [1, 2, 3, 4, 5, 6]


def test_no_axis_is_read_in_the_placement_axes_with_a_warning():
    """RFEM writes no Axis, which IFC4 requires: read as IFC2X3 is."""
    model, _ = _structure_with_wall_base_axis(None)
    extractor = ConnectionsExtractor(model)
    found = {c.id: c for c in all_connections(extractor)}
    assert found[WALL_BASE].local_axes is None  # its placement is not turned
    assert get_constrained_dofs(found[WALL_BASE]) == [1, 2, 3, 4]
    (warned,) = [w for w in extractor.warnings if w["code"] == "W-SUP-010"]
    assert warned["ifc_guids"] == [WALL_BASE]


def test_ifc2x3_curve_connection_is_in_its_placement_axes():
    """IFC2X3 has no Axis: "a coordinate system which is derived from the
    local coordinate system defined by this instance", its placement."""
    model = ifcopenshell.file(schema="IFC2X3")
    placement = model.createIfcLocalPlacement(
        None,
        model.createIfcAxis2Placement3D(
            model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
            model.createIfcDirection((1.0, 0.0, 0.0)),
            model.createIfcDirection((0.0, 1.0, 0.0)),
        ),
    )
    connection = model.create_entity(
        "IfcStructuralCurveConnection",
        GlobalId=ifcopenshell.guid.new(),
        ObjectPlacement=placement,
    )
    extractor = ConnectionsExtractor.__new__(ConnectionsExtractor)
    extractor._curves_without_axis = []
    extractor.warnings = []
    axes = extractor._extract_local_axes(
        connection,
        [[0.0, 0.0, 0.0], [0.0, 0.0, 4.0]],
        {"dx": 1e20, "dy": 1e20, "dz": 1e20, "drx": 1e20, "dry": 0.0, "drz": 0.0},
    )
    assert np.allclose(axes, [[0, 1, 0], [0, 0, 1], [1, 0, 0]])
    assert extractor.warnings == []


# ---------------------------------------------------------------------------
# A relation's axes are in the member's own axes (wfk)
# ---------------------------------------------------------------------------

HINGED_WALL = os.path.join("tests", "test_data", "hinged_wall_without_footing.ifc")


def test_walls_are_hinged_about_their_joints():
    """Homemaker's masonry hinges: released about the line of each joint.

    IFC puts a relation's ConditionCoordinateSystem relative to the local
    coordinate system of the member; this file has them in each wall's axes,
    as Homemaker writes them since it was fixed to. As Homemaker wrote them
    before, in global axes, four of the eight are about a vertical line.
    """
    extractor = ConnectionsExtractor(ifcopenshell.open(HINGED_WALL))
    hinges = 0
    for connection in all_connections(extractor):
        edge = getattr(connection, "edge", None)
        for member, released in connection.released_dofs_by_member.items():
            if released != [4]:
                continue
            line = np.subtract(edge[-1], edge[0])
            axis = connection.release_axes_by_member[member][0]
            assert np.linalg.norm(np.cross(axis, line)) < 1e-9 * np.linalg.norm(line)
            hinges += 1
    assert hinges == 8
