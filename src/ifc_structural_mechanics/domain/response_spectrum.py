"""An earthquake as a response spectrum, on a load case (40dt.1, ISM #6).

A load case with a response spectrum has no loads of its own: its results are
worked out from the modes of the structure and the acceleration the spectrum
gives at each mode's period (``analysis/response_spectrum.py``). They are
magnitudes, with no sign.
"""

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

DIRECTIONS = ("X", "Y", "Z")
RULES = ("CQC", "SRSS")


@dataclass
class ResponseSpectrum:
    """What a load case says of its earthquake.

    Attributes:
        points: ``(period s, acceleration m/s²)``, by rising period, with
            straight lines between them.
        direction: The global axis the ground moves along, ``X``, ``Y`` or
            ``Z``.
        rule: How the modes are combined: ``CQC`` or ``SRSS``.
        damping: The damping ratio of every mode, for ``CQC``.
        residual_mass: Whether the mass the modes found do not move is added,
            as a static load at the acceleration of the shortest period.
    """

    points: List[Tuple[float, float]]
    direction: str
    rule: str
    damping: Optional[float] = None
    residual_mass: bool = False

    @property
    def axis(self) -> int:
        """0, 1 or 2 for the direction."""
        return DIRECTIONS.index(self.direction)

    def covers(self, period: float) -> bool:
        """Whether the spectrum says anything at this period."""
        return self.points[0][0] <= period <= self.points[-1][0]

    def acceleration(self, period: float) -> float:
        """The acceleration at a period, m/s²."""
        periods, values = zip(*self.points)
        return float(np.interp(period, periods, values))


def response_spectrum_of(group: object) -> Optional[ResponseSpectrum]:
    """The response spectrum of a load case, or None."""
    found = getattr(group, "response_spectrum", None)
    return found if isinstance(found, ResponseSpectrum) else None
