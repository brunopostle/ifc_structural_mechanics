"""Second-order analysis of a load combination, and its imperfections.

A combination analysed to second order is solved by itself, as one
geometrically nonlinear run of its loads (CalculiX ``*STEP, NLGEOM``), on the
geometry moved by its imperfections. Its results are not the sum of its load
cases': they are those of its own run. The imperfections move the mesh
only, never the structure the file states (``analysis/second_order.py``).
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class MemberBow:
    """A bow of curve members, a half sine wave between their ends.

    Attributes:
        group: The GlobalId of the ``IfcGroup`` that states it.
        ratio: The bow at mid-length over the member's length, signed: the
            way it goes along ``axis``.
        axis: 1 or 2, the section axis it is along (``section_axes`` in
            results.json).
        members: The ids of the curve members it bows.
    """

    group: str
    ratio: float
    axis: int
    members: List[str] = field(default_factory=list)


@dataclass
class SecondOrder:
    """How a load combination is analysed to second order.

    Attributes:
        sway: The inclination of the structure along global x and y: each
            node moves by it times its height above the lowest support node.
        bows: Bows of curve members.
        buckling_mode: The mode of a buckling analysis of the same loads
            whose shape moves the nodes, when ``buckling_amplitude`` is not 0.
        buckling_amplitude: How far, in m, the node the mode moves most is
            moved, signed: the way the mode goes as CalculiX gives it, or
            the other way.
    """

    sway: Tuple[float, float] = (0.0, 0.0)
    bows: List[MemberBow] = field(default_factory=list)
    buckling_mode: int = 1
    buckling_amplitude: float = 0.0

    @property
    def imperfect(self) -> bool:
        """Whether the geometry is moved at all."""
        return any(self.sway) or bool(self.bows) or bool(self.buckling_amplitude)


def second_order_of(group: object) -> Optional[SecondOrder]:
    """The second-order settings of a load combination, or None."""
    return getattr(group, "second_order", None)
