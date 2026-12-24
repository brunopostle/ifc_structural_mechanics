"""Whether the building is flexible: its natural frequency along each wind.

The wind loads are static: EN 1991-1-4 takes cs cd = 1 and ASCE 7-22 the
gust effect factor of a rigid building (0.85, or the file's
``GustEffectFactor``). Both codes ask for more when the fundamental frequency
n1 is under 1 Hz: EN 1991-1-4 6.3 (cs cd by Annex B or C, in the UK by the
National Annex) and ASCE 7-22 26.11.5 (Gf of a flexible building). So
``ifc-analysis wind`` runs a modal analysis of the analysis model before the
CFD (``modal_analysis()``), with the mass of its materials. The building's
n1 (``fundamental()``) is the lowest mode that moves at least
``SWAY_MASS_FRACTION`` of the model's mass sideways, and says whether it is
flexible: ASCE 7-22 defines a flexible building by it, whatever the wind's
direction. EN 1991-1-4's cs cd needs n1 along each wind (``along_wind()``,
the lowest mode with that share of the mass along it). The lowest mode of all
is often a floor or roof moving up and down, which the wind along the ground
does not excite. See ``docs/design/wind.md``.
"""

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from ..utils.error_handling import StructuralAnalysisError

# A building is flexible below this n1, in both codes
FLEXIBLE_HZ = 1.0
# The share of the model's mass a mode moves along the wind to be its sway
SWAY_MASS_FRACTION = 0.1
# The modes found, lowest first
MODES = 10


@dataclass
class Modes:
    """The modal analysis of the analysis model.

    Attributes:
        results: Its ``results.json``.
        mass: The mass given to the solver, kilograms.
        modes: Each mode's ``mode``, ``frequency_Hz``, ``mechanism`` and
            ``participation_factors`` from ``results.json``, lowest first.
        warnings: The analysis's warnings that bear on the modes: a
            mechanism (``W-CHK-003``).
    """

    results: Path
    mass: float
    modes: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class AlongWind:
    """The natural frequency of the sway along a wind, or of any sway.

    Attributes:
        mode: The lowest mode with ``SWAY_MASS_FRACTION`` of the mass along
            the wind (or sideways); None when none of the modes found has it.
        frequency: Its frequency, Hz; None with no such mode.
        mass_fraction: The share of the mass it moves so.
        above: With no such mode, the highest frequency found: n1 is above it.
    """

    mode: Optional[int]
    frequency: Optional[float]
    mass_fraction: Optional[float]
    above: Optional[float] = None

    @property
    def flexible(self) -> Optional[bool]:
        """Under ``FLEXIBLE_HZ``; None when not known (no sway mode found and
        the modes found go no higher than ``FLEXIBLE_HZ``)."""
        if self.frequency is not None:
            return self.frequency < FLEXIBLE_HZ
        if self.above is not None and self.above >= FLEXIBLE_HZ:
            return False
        return None


def modal_analysis(
    ifc_path: str, analysis_model: str, directory: Path, modes: int = MODES
) -> Union[Modes, str]:
    """Run a modal analysis of the analysis model into ``directory``.

    The mesh is the analysis model's (``BBIM_Meshing``), else the defaults of
    ``analyze_ifc()``; the mass is that of the materials. A model in
    development often cannot be analysed yet, and its wind loads are wanted
    all the same, so a failure is returned, not raised: the run warns
    (``W-WND-008``) and goes on.

    Returns:
        The modes, or why there are none.
    """
    from ..api.structural_analysis import analyze_ifc

    directory = Path(directory)
    try:
        result = analyze_ifc(
            ifc_path,
            str(directory),
            analysis_type="modal",
            num_modes=modes,
            analysis_model=analysis_model,
        )
    except StructuralAnalysisError as error:
        return f"the modal analysis failed: {error}"
    path = directory / "results.json"
    if result.get("status") == "failed" or not path.exists():
        why = "; ".join(e.get("message", "") for e in result.get("errors", []))
        return (
            f"the modal analysis failed: {why or 'it wrote no results'} "
            f"(its output is in {directory})"
        )
    modal = json.loads(path.read_text()).get("modal") or {}
    found = modal.get("modes") or []
    if not found:
        return f"the modal analysis in {directory} found no mode"
    mass = float((modal.get("mass_conversion") or {}).get("written_mass_kg") or 0.0)
    if mass <= 0.0:
        return f"the modal analysis in {directory} has no mass"
    passed_on = [w for w in result.get("warnings", []) if w.get("code") == "W-CHK-003"]
    return Modes(results=path, mass=mass, modes=found, warnings=passed_on)


def along_wind(modes: Modes, direction: float) -> AlongWind:
    """n1 for a wind blowing ``direction`` degrees anticlockwise from +x.

    A mode's effective mass along the wind is the square of its participation
    factor along it, ``Gx cos + Gy sin`` (``results.json`` gives the
    effective masses along x and y as ``Gx^2`` and ``Gy^2``). A mechanism's
    values mean nothing, and it is passed over (``Modes.warnings`` has it).
    """
    a = math.radians(direction)

    def fraction(g: Dict[str, Any]) -> float:
        along = float(g.get("x", 0.0)) * math.cos(a) + float(g.get("y", 0.0)) * (
            math.sin(a)
        )
        return along * along / modes.mass

    return _lowest(modes, fraction)


def fundamental(modes: Modes) -> AlongWind:
    """The building's n1: the lowest mode with ``SWAY_MASS_FRACTION`` of the
    mass sideways, ``(Gx^2 + Gy^2) / mass``, the most along any wind."""

    def fraction(g: Dict[str, Any]) -> float:
        x, y = float(g.get("x", 0.0)), float(g.get("y", 0.0))
        return (x * x + y * y) / modes.mass

    return _lowest(modes, fraction)


def _lowest(modes: Modes, share) -> AlongWind:
    for mode in modes.modes:
        if mode.get("mechanism"):
            continue
        fraction = share(mode.get("participation_factors") or {})
        if fraction >= SWAY_MASS_FRACTION:
            return AlongWind(
                mode=int(mode["mode"]),
                frequency=float(mode["frequency_Hz"]),
                mass_fraction=fraction,
            )
    return AlongWind(
        mode=None,
        frequency=None,
        mass_fraction=None,
        above=float(modes.modes[-1]["frequency_Hz"]),
    )
