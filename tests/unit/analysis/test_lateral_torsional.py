"""Lateral-torsional buckling of I members by formula (1b2)."""

import math

import pytest

from ifc_structural_mechanics.analysis.lateral_torsional import (
    MAX_MOMENT_FACTOR,
    LateralTorsionalMember,
    critical_moment,
    lateral_torsional_scope,
    moment_factor,
)
from ifc_structural_mechanics.domain.property import Material, Section
from ifc_structural_mechanics.domain.structural_connection import PointConnection
from ifc_structural_mechanics.domain.structural_member import (
    CurveMember,
    SurfaceMember,
)
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from tests.helpers import fixed_support, i_section, t_section

E, G = 210e9, 81e9


class TestCriticalMoment:
    def test_without_warping_is_timoshenkos(self):
        """Iw = 0: pi / L sqrt(E Iz G It), the narrow rectangle's."""
        member = LateralTorsionalMember(E, G, 6e-6, 2e-7, 0.0, 5.0)
        assert critical_moment(member, 1.0) == pytest.approx(
            math.pi / 5.0 * math.sqrt(E * 6e-6 * G * 2e-7), rel=1e-12
        )

    def test_without_torsion_is_warping_alone(self):
        """It = 0: pi^2 / L^2 sqrt(E Iz E Iw)."""
        member = LateralTorsionalMember(E, G, 6e-6, 0.0, 1.2e-7, 5.0)
        assert critical_moment(member, 1.0) == pytest.approx(
            math.pi**2 / 25.0 * math.sqrt(E * 6e-6 * E * 1.2e-7), rel=1e-12
        )

    def test_c1_multiplies_it(self):
        member = LateralTorsionalMember(E, G, 6e-6, 2e-7, 1.2e-7, 5.0)
        assert critical_moment(member, 1.5) == pytest.approx(
            1.5 * critical_moment(member, 1.0), rel=1e-12
        )


class TestMomentFactor:
    def test_uniform_moment(self):
        assert moment_factor([0.0, 4.0], [10.0, 10.0]) == pytest.approx(1.0)

    def test_uniform_load(self):
        """A parabola: 12.5 / 11, EN's C1 1.13."""
        x = [i * 0.1 for i in range(41)]
        m = [xi * (4.0 - xi) for xi in x]
        assert moment_factor(x, m) == pytest.approx(12.5 / 11.0, rel=1e-9)

    def test_end_moments_of_opposite_sign(self):
        assert moment_factor([0.0, 4.0], [-1.0, 1.0]) == pytest.approx(12.5 / 5.5)

    def test_held_to_the_limit(self):
        """Nothing at the quarter points would give 5; it is held to 2.3."""
        assert moment_factor([0, 1, 2, 3, 4], [1, 0, 0, 0, 1]) == MAX_MOMENT_FACTOR

    def test_a_jump_listed_twice(self):
        """A distance listed twice, before and after, is read as it comes."""
        value = moment_factor([0.0, 2.0, 2.0, 4.0], [0.0, 1.0, 1.0, 0.0])
        assert value == pytest.approx(12.5 / (2.5 + 1.5 + 4.0 + 1.5))

    def test_no_moment_or_no_length(self):
        assert moment_factor([0.0, 4.0], [0.0, 0.0]) is None
        assert moment_factor([1.0, 1.0], [1.0, 1.0]) is None
        assert moment_factor([0.0], [1.0]) is None


def _steel():
    return Material("steel", "S355", 7850.0, E, 0.3, yield_strength=355e6)


def _member(member_id, start, end, section=None):
    section = section or i_section(f"sec_{member_id}", "IPE", 0.15, 0.3, 0.0071, 0.0107)
    return CurveMember(member_id, [list(start), list(end)], _steel(), section)


def _support(connection_id, position, member_id):
    return fixed_support(position, member_id, connection_id)


def _model(members, connections=()):
    model = StructuralModel("m", "m")
    for member in members:
        model.add_member(member)
    for connection in connections:
        model.add_connection(connection)
    return model


class TestScope:
    def test_beam_on_two_supports_is_checked(self):
        model = _model(
            [_member("b", (0, 0, 0), (6, 0, 0))],
            [_support("s1", (0, 0, 0), "b"), _support("s2", (6, 0, 0), "b")],
        )
        scope = lateral_torsional_scope(model)
        assert list(scope.checked) == ["b"]
        properties = scope.checked["b"]
        assert properties.length == pytest.approx(6.0)
        assert properties.warping_constant == pytest.approx(
            0.0107 * 0.15**3 * (0.3 - 0.0107) ** 2 / 24
        )
        assert properties.shear_modulus == pytest.approx(E / 2.6)

    def test_cantilever_is_not(self):
        model = _model(
            [_member("b", (0, 0, 0), (3, 0, 0))], [_support("s1", (0, 0, 0), "b")]
        )
        scope = lateral_torsional_scope(model)
        assert scope.checked == {} and scope.free_ends == ["b"]

    def test_end_on_another_member_is_held(self):
        """A beam framing into the middle of another, and that one on supports."""
        model = _model(
            [
                _member("main", (0, 0, 0), (6, 0, 0)),
                _member("sec", (3, 0, 0), (3, 4, 0)),
            ],
            [
                _support("s1", (0, 0, 0), "main"),
                _support("s2", (6, 0, 0), "main"),
                _support("s3", (3, 4, 0), "sec"),
            ],
        )
        assert sorted(lateral_torsional_scope(model).checked) == ["main", "sec"]

    def test_connection_of_nothing_at_an_end_does_not_hold_it(self):
        """cantilever_01 has a point connection at its free tip (``wfk``)."""
        tip = PointConnection("tip", [3.0, 0.0, 0.0])
        tip.connect_member("b")
        model = _model(
            [_member("b", (0, 0, 0), (3, 0, 0))],
            [_support("s1", (0, 0, 0), "b"), tip],
        )
        scope = lateral_torsional_scope(model)
        assert scope.checked == {} and scope.free_ends == ["b"]

    def test_end_on_a_slab_is_held(self):
        slab = SurfaceMember(
            "slab",
            [[0, -1, 0], [0, 1, 0], [0, 1, 3], [0, -1, 3]],
            _steel(),
            0.2,
        )
        model = _model(
            [_member("b", (0, 0, 1), (5, 0, 1)), slab],
            [_support("s1", (5, 0, 1), "b")],
        )
        assert list(lateral_torsional_scope(model).checked) == ["b"]

    def test_other_sections_are_named(self):
        tee = t_section("t", "T", 0.15, 0.3, 0.01, 0.015)
        asymmetric = i_section("a", "A", 0.15, 0.3, 0.01, 0.015)
        asymmetric.doubly_symmetric = False
        rectangle = Section.create_rectangular_section("r", "R", 0.2, 0.4)
        model = _model(
            [
                _member("t", (0, 0, 0), (5, 0, 0), tee),
                _member("a", (0, 1, 0), (5, 1, 0), asymmetric),
                _member("r", (0, 2, 0), (5, 2, 0), rectangle),
            ],
            [
                _support(f"s{i}{j}", (x, i, 0), m)
                for i, m in enumerate("tar")
                for j, x in enumerate((0, 5))
            ],
        )
        scope = lateral_torsional_scope(model)
        assert scope.checked == {}
        assert sorted(scope.other_sections) == ["a", "t"]
        assert scope.free_ends == []
