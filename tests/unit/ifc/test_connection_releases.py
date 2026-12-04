"""Tests for partial end-release extraction in ConnectionsExtractor.

Replaces the old _has_rotational_releases() tests with the new
_extract_end_releases() API which returns per-member released DOF lists.
"""

from unittest.mock import MagicMock

import numpy as np
import pytest

from ifc_structural_mechanics.domain.structural_connection import StructuralConnection
from ifc_structural_mechanics.ifc.connections_extractor import ConnectionsExtractor
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import ModelExtractionError
from tests.helpers import PLANE_PIN, PLANE_ROLLER, plane_model


def _extractor():
    """Minimal ConnectionsExtractor stub."""
    mock_ifc = MagicMock()
    mock_ifc.by_type.return_value = []
    extractor = ConnectionsExtractor.__new__(ConnectionsExtractor)
    extractor.ifc = mock_ifc
    extractor.logger = MagicMock()
    extractor.length_scale = 1.0
    extractor.force_scale = 1.0
    return extractor


def _stiffness(value):
    """Wrap a value as IfcOpenShell does for stiffness attributes."""
    attr = MagicMock()
    attr.wrappedValue = value
    return attr


def _make_rel(member_id, rot_x=None, rot_y=None, rot_z=None):
    """Build a mock IfcRelConnectsStructuralMember with AppliedCondition."""
    member = MagicMock()
    member.GlobalId = member_id

    condition = MagicMock(
        spec=["RotationalStiffnessX", "RotationalStiffnessY", "RotationalStiffnessZ"]
    )
    condition.RotationalStiffnessX = _stiffness(rot_x) if rot_x is not None else None
    condition.RotationalStiffnessY = _stiffness(rot_y) if rot_y is not None else None
    condition.RotationalStiffnessZ = _stiffness(rot_z) if rot_z is not None else None

    rel = MagicMock()
    rel.RelatingStructuralMember = member
    rel.AppliedCondition = condition
    return rel


def _make_connection(*rels):
    """Build a mock IfcStructuralPointConnection containing the given rels."""
    conn = MagicMock()
    conn.is_a.side_effect = lambda kind=None: (
        "IfcStructuralPointConnection"
        if kind is None
        else kind
        in (
            "IfcStructuralPointConnection",
            "IfcStructuralConnection",
        )
    )
    conn.ConnectsStructuralMembers = list(rels)
    return conn


# ---------------------------------------------------------------------------
# _extract_end_releases — basic behaviour
# ---------------------------------------------------------------------------


class TestExtractEndReleases:
    def test_no_connects_attr_returns_empty(self):
        ext = _extractor()
        conn = MagicMock(spec=[])  # no attributes
        assert ext._extract_end_releases(conn) == {}

    def test_no_condition_returns_empty(self):
        ext = _extractor()
        rel = _make_rel("m1")
        rel.AppliedCondition = None
        conn = _make_connection(rel)
        assert ext._extract_end_releases(conn) == {}

    def test_all_fixed_returns_empty(self):
        """True stiffness → not released → empty dict."""
        ext = _extractor()
        conn = _make_connection(_make_rel("m1", rot_x=True, rot_y=True, rot_z=True))
        assert ext._extract_end_releases(conn) == {}

    def test_nonzero_spring_at_a_support_of_one_member_is_an_error(self):
        """A spring at a support of one member is not taken as rigid (xo3)."""
        ext = _extractor()
        conn = _make_connection(_make_rel("m1", rot_y=1e6))
        with pytest.raises(ModelExtractionError) as error:
            ext._extract_end_releases(conn)
        assert error.value.code == "E-JNT-007"
        assert error.value.ifc_guids == ["m1"]

    def test_spring_at_a_joint_of_members_is_a_spring(self):
        """A finite stiffness between members is a semi-rigid joint (3ic)."""
        ext = _extractor()
        conn = _make_connection(
            _make_rel("m_beam", rot_x=False, rot_z=2.5e6), _make_rel("m_column")
        )
        springs: dict = {}
        result = ext._extract_end_releases(conn, springs_by_member=springs)
        assert result == {"m_beam": [4]}
        assert springs == {"m_beam": {6: 2.5e6}}

    def test_huge_stiffness_is_rigid(self):
        ext = _extractor()
        conn = _make_connection(_make_rel("m_beam", rot_z=1e15), _make_rel("m_column"))
        springs: dict = {}
        assert ext._extract_end_releases(conn, springs_by_member=springs) == {}
        assert springs == {}

    def test_negative_stiffness_is_an_error(self):
        ext = _extractor()
        conn = _make_connection(_make_rel("m_beam", rot_z=-1e6), _make_rel("m_column"))
        with pytest.raises(ModelExtractionError) as error:
            ext._extract_end_releases(conn)
        assert error.value.code == "E-JNT-007"

    # --- single axis releases ---

    def test_rot_x_false_releases_dof4(self):
        """RotationalStiffnessX=False → DOF 4 released."""
        ext = _extractor()
        conn = _make_connection(_make_rel("m1", rot_x=False))
        result = ext._extract_end_releases(conn)
        assert "m1" in result
        assert 4 in result["m1"]
        assert 5 not in result["m1"]
        assert 6 not in result["m1"]

    def test_rot_y_zero_releases_dof5(self):
        """RotationalStiffnessY=0.0 → DOF 5 released."""
        ext = _extractor()
        conn = _make_connection(_make_rel("m1", rot_y=0.0))
        result = ext._extract_end_releases(conn)
        assert 5 in result["m1"]

    def test_rot_z_false_releases_dof6(self):
        ext = _extractor()
        conn = _make_connection(_make_rel("m1", rot_z=False))
        result = ext._extract_end_releases(conn)
        assert 6 in result["m1"]

    def test_full_pin_releases_all_three(self):
        """All three rotational DOFs free → [4, 5, 6]."""
        ext = _extractor()
        conn = _make_connection(_make_rel("m1", rot_x=False, rot_y=False, rot_z=False))
        result = ext._extract_end_releases(conn)
        assert sorted(result["m1"]) == [4, 5, 6]

    # --- multiple members ---

    def test_partial_release_only_for_one_member(self):
        """One member has a release, the other is rigid."""
        ext = _extractor()
        rel_released = _make_rel("m_beam", rot_x=False)
        rel_rigid = _make_rel("m_column", rot_x=True, rot_y=True, rot_z=True)
        conn = _make_connection(rel_released, rel_rigid)
        result = ext._extract_end_releases(conn)
        assert "m_beam" in result
        assert 4 in result["m_beam"]
        assert "m_column" not in result

    def test_two_members_different_releases(self):
        """Each member has a different axis released."""
        ext = _extractor()
        rel_a = _make_rel("m_a", rot_x=False)  # releases DOF 4
        rel_b = _make_rel("m_b", rot_z=0.0)  # releases DOF 6
        conn = _make_connection(rel_a, rel_b)
        result = ext._extract_end_releases(conn)
        assert result["m_a"] == [4]
        assert result["m_b"] == [6]

    def test_missing_member_on_rel_is_skipped(self):
        """RelatingStructuralMember = None → relationship skipped."""
        ext = _extractor()
        rel = _make_rel("m1", rot_x=False)
        rel.RelatingStructuralMember = None
        conn = _make_connection(rel)
        assert ext._extract_end_releases(conn) == {}


# ---------------------------------------------------------------------------
# StructuralConnection.released_dofs_by_member and has_end_releases property
# ---------------------------------------------------------------------------


class TestConnectionDomainModel:
    def _make_conn(self):
        return StructuralConnection.__new__(StructuralConnection)

    def test_empty_by_default(self):
        c = StructuralConnection("c1", "point")
        assert c.released_dofs_by_member == {}

    def test_partial_releases_stored_correctly(self):
        c = StructuralConnection("c1", "point")
        c.released_dofs_by_member = {"m_beam": [4, 5], "m_col": [6]}
        assert sorted(c.released_dofs_by_member["m_beam"]) == [4, 5]
        assert c.released_dofs_by_member["m_col"] == [6]


# ---------------------------------------------------------------------------
# Member-side values that cannot be modelled, in a real file (xo3)
# ---------------------------------------------------------------------------


class TestMemberSideConditions:
    """A member-side value is rigid, free where that can be made, or an error."""

    def _frame(self, tmp_path, at, release=PLANE_PIN, **values):
        """Two bars A-B-C, supported at A and C; *values* set at joint *at*."""
        import ifcopenshell

        path = plane_model(
            str(tmp_path / "frame.ifc"),
            {"A": (0.0, 0.0), "B": (4.0, 0.0), "C": (8.0, 0.0)},
            [("A", "B"), ("B", "C")],
            {"A": PLANE_PIN, "C": PLANE_ROLLER},
            {},
            release=release,
        )
        model = ifcopenshell.open(path)
        relation = next(
            r
            for r in model.by_type("IfcRelConnectsStructuralMember")
            if r.RelatedStructuralConnection.Name == at
        )
        for name, given in values.items():
            setattr(relation.AppliedCondition, name, given(model))
        model.write(path)
        return path, relation.GlobalId, relation.RelatingStructuralMember.GlobalId

    def _error(self, path):
        with pytest.raises(ModelExtractionError) as error:
            Extractor(path).extract_model()
        return error.value

    def test_semi_rigid_rotation_at_a_support_is_an_error(self, tmp_path):
        path, relation, member = self._frame(
            tmp_path,
            "A",
            RotationalStiffnessY=lambda m: m.create_entity(
                "IfcRotationalStiffnessMeasure", 1.0e6
            ),
        )
        error = self._error(path)
        assert error.code == "E-JNT-007"
        assert "semi-rigid" in str(error)
        assert relation in str(error)
        assert member in error.ifc_guids

    def test_semi_rigid_rotation_between_members_is_a_spring(self, tmp_path):
        import ifcopenshell

        path, _, member = self._frame(
            tmp_path,
            "B",
            RotationalStiffnessY=lambda m: m.create_entity(
                "IfcRotationalStiffnessMeasure", 1.0e6
            ),
        )
        # A spring holds the bar in bending, which a PIN_JOINED_MEMBER refuses
        ifc = ifcopenshell.open(path)
        ifc.by_guid(member).PredefinedType = "RIGID_JOINED_MEMBER"
        ifc.write(path)
        model = Extractor(path).extract_model()
        (joint,) = [c for c in model.connections if c.rotational_stiffness_by_member]
        assert joint.rotational_stiffness_by_member == {member: {5: 1.0e6}}
        # Its other rotations stay released (PLANE_PIN)
        assert joint.released_dofs_by_member[member] == [4, 6]

    def test_sliding_between_members_is_an_error(self, tmp_path):
        path, _, member = self._frame(
            tmp_path,
            "B",
            TranslationalStiffnessX=lambda m: m.create_entity("IfcBoolean", False),
        )
        error = self._error(path)
        assert error.code == "E-JNT-007"
        assert "slides" in str(error)
        assert member in error.ifc_guids

    def test_translational_spring_is_an_error(self, tmp_path):
        path, _, member = self._frame(
            tmp_path,
            "A",
            TranslationalStiffnessX=lambda m: m.create_entity(
                "IfcLinearStiffnessMeasure", 1.0e5
            ),
        )
        error = self._error(path)
        assert error.code == "E-JNT-007"
        assert member in error.ifc_guids

    def test_zero_rotational_stiffness_is_a_release(self, tmp_path):
        def zero(m):
            return m.create_entity("IfcRotationalStiffnessMeasure", 0.0)

        path, _, member = self._frame(
            tmp_path, "A", RotationalStiffnessY=zero, RotationalStiffnessZ=zero
        )
        model = Extractor(path).extract_model()
        released = [c.released_dofs_by_member.get(member) for c in model.connections]
        assert released.count([4, 5, 6]) == 2

    def test_sliding_at_a_support_of_one_member_frees_the_support(self, tmp_path):
        from ifc_structural_mechanics.analysis.boundary_condition_handling import (
            support_restraint,
        )

        path, _, member = self._frame(
            tmp_path,
            "A",
            TranslationalStiffnessX=lambda m: m.create_entity("IfcBoolean", False),
        )
        model = Extractor(path).extract_model()
        (support,) = [c for c in model.connections if c.released_translations_by_member]
        assert support.released_translations_by_member == {member: [1]}
        held, _ = support_restraint(support)
        # Along the bar (global X) the support holds nothing now
        assert np.allclose(held @ [1.0, 0.0, 0.0], 0.0)
        assert len(held) == 2
