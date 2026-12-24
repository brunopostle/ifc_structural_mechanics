"""Loads on surface members drawn as load per unit area (the sliver shell's
9,160 arrows, one a node, hid it)."""

from types import SimpleNamespace

import numpy as np
import pytest

from ifc_structural_mechanics.visualization.output_files import VTK_QUADRATIC_TRIANGLE
from ifc_structural_mechanics.visualization.plot import (
    _summed_over_cells,
    _surface_load_intensity,
)

# A 2 m by 1 m plate of two six-node triangles, corners first (as Gmsh and
# CalculiX number them), then the middles of their sides
POINTS = np.array(
    [
        [0.0, 0.0, 0.0],  # 0
        [2.0, 0.0, 0.0],  # 1
        [2.0, 1.0, 0.0],  # 2
        [0.0, 1.0, 0.0],  # 3
        [1.0, 0.0, 0.0],  # 4: 0-1
        [2.0, 0.5, 0.0],  # 5: 1-2
        [1.0, 0.5, 0.0],  # 6: 2-0, 0-2
        [1.0, 1.0, 0.0],  # 7: 2-3
        [0.0, 0.5, 0.0],  # 8: 3-0
    ]
)
CELLS = {
    "plate": [
        (VTK_QUADRATIC_TRIANGLE, [0, 1, 2, 4, 5, 6]),
        (VTK_QUADRATIC_TRIANGLE, [0, 2, 3, 6, 7, 8]),
    ],
    "beam": [(21, [9, 10, 11])],  # a curve member: not a surface
}


def _output():
    points = np.vstack([POINTS, [[0, 0, 1], [1, 0, 1], [0.5, 0, 1]]])
    return SimpleNamespace(
        mesh=SimpleNamespace(points=points), member_cells=lambda: CELLS
    )


def _uniform(pressure):
    """A pressure along -z as consistent nodal loads: each triangle's corners
    none, its middles a third of its load each."""
    loads = {}
    for _, nodes in CELLS["plate"]:
        for node in nodes[3:]:
            loads[node] = loads.get(node, np.zeros(3)) + [0, 0, -pressure / 3]
    return loads  # each triangle's area is 1 m²


def test_no_load_on_a_surface_member():
    assert _surface_load_intensity(_output(), {10: np.array([0, 0, -5.0])}) is None


def test_a_uniform_pressure_comes_back_as_itself():
    intensity = _surface_load_intensity(_output(), _uniform(3000.0))
    _, mean = intensity["members"]["plate"]
    assert mean == pytest.approx([0, 0, -3000.0])
    middles, areas, shares = intensity["elements"]
    assert areas == pytest.approx([1.0, 1.0])
    # Each triangle's share is its load: the middle on the diagonal is split
    assert shares[:, 2] == pytest.approx([-3000.0, -3000.0])
    _, per_area, _ = _summed_over_cells(middles, shares, areas, 12)
    assert per_area[:, 2] == pytest.approx([-3000.0, -3000.0])


def test_a_point_load_on_a_corner_is_kept_and_shared():
    """The wind's point actions land on corners too: none of it is lost."""
    loads = {0: np.array([0, 0, -1000.0]), 10: np.array([5.0, 0, 0])}
    intensity = _surface_load_intensity(_output(), loads)
    assert intensity["on_shells"] == [0]
    _, mean = intensity["members"]["plate"]
    assert mean == pytest.approx([0, 0, -500.0])  # 1 kN over 2 m²
    _, _, shares = intensity["elements"]
    assert shares.sum(axis=0) == pytest.approx([0, 0, -1000.0])


def test_cells_no_smaller_than_asked():
    middles = np.array([[0.0, 0, 0], [0.5, 0, 0], [3.0, 0, 0]])
    forces = np.array([[0, 0, -1.0], [0, 0, -1.0], [0, 0, -4.0]])
    areas = np.array([1.0, 1.0, 2.0])
    centres, per_area, side = _summed_over_cells(middles, forces, areas, 12, 1.0)
    assert side == 1.0
    assert sorted(per_area[:, 2]) == pytest.approx([-2.0, -1.0])
    assert sorted(centres[:, 0]) == pytest.approx([0.25, 3.0])
