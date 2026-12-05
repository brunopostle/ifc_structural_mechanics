"""cross3 gives what np.cross gives, to the last bit (1i3.3)."""

import numpy as np

from ifc_structural_mechanics.utils.vectors import cross3


def test_the_same_as_np_cross_to_the_last_bit():
    rng = np.random.default_rng(3)
    for _ in range(1000):
        a, b = rng.normal(size=(2, 3)) * 10.0 ** rng.integers(-6, 6, size=2)[:, None]
        assert cross3(a, b).tobytes() == np.cross(a, b).tobytes()


def test_lists_tuples_and_integers():
    assert cross3([1, 0, 0], (0, 1, 0)).tolist() == [0.0, 0.0, 1.0]
    assert cross3(np.array([0, 0, 2]), [1, 0, 0]).dtype == float
