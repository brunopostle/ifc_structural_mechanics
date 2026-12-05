"""Small vector helpers for the hot paths of the pipeline."""

import numpy as np


def cross3(a, b) -> np.ndarray:
    """The cross product of two 3-vectors, as ``np.cross`` gives it.

    ``np.cross`` takes some 20 times as long on a single pair of vectors as
    this does (1i3.3), and it was called tens of thousands of times per
    analysis. Each component is worked out with the same two products and
    one subtraction, so the result is the same to the last bit. Use
    ``np.cross`` for arrays of vectors.

    Args:
        a: A 3-vector (array, list or tuple).
        b: A 3-vector.

    Returns:
        np.ndarray: ``a × b``, of floats.
    """
    ax, ay, az = a.tolist() if isinstance(a, np.ndarray) else a
    bx, by, bz = b.tolist() if isinstance(b, np.ndarray) else b
    return np.array(
        [ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx], dtype=float
    )
