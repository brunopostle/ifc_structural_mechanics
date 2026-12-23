"""An OpenFOAM case for one wind direction, from an analysis model's surfaces.

The case is the templates in ``wind/templates`` (package data) filled in for
the model and the wind, written into a new directory with the surfaces as
``constant/triSurface/building.stl`` (``wind/geometry.py``), ``members.json``
for the load mapping and ``wind_case.json``, which records what the case was
made from. The model is turned so that the wind blows along +x.

The domain is sized by the height H of the surfaces: 5 H upstream, 15 H
downstream, 5 H to each side and 6 H high, in background cells of H / 3. A box
from H upstream to 3 H downstream is refined twice, the surfaces four times
and their edges three times, so the surface cells are H / 48. See
``docs/design/wind.md``.

Wind directions are bearings: the way the wind comes from, clockwise from true
north, as in both codes. ``model_direction()`` turns a bearing into the way
the wind blows in the model's axes, by the ``TrueNorth`` of the model's
geometric representation context.
"""

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

import numpy as np

from ..utils.error_handling import WindLoadError
from .geometry import CfdSurface, stl_text

# Refinement levels of snappyHexMeshDict: the surface cells are the background
# cells halved this many times
SURFACE_LEVEL = 4
# The background cells are this fraction of the height
BACKGROUND_PER_HEIGHT = 1.0 / 3.0
# The point in the air is off the background cell faces by this fraction of a
# cell: snappyHexMesh fails when it lies on a face
NUDGE = 0.0371
# The templates' k and epsilon at the inlet are for this reference speed
TEMPLATE_SPEED = 25.0
TEMPLATE_K = 12.0
TEMPLATE_EPSILON = 1.8


@dataclass(frozen=True)
class WindSettings:
    """What the CFD of each direction is run with.

    Attributes:
        speed: The mean wind speed at ``reference_height``, m/s.
        reference_height: Metres above the ground.
        roughness: The roughness length z0 of the terrain, metres.
        iterations: The most iterations of simpleFoam.
        processes: The processes simpleFoam runs on.
    """

    speed: float = 25.0
    reference_height: float = 10.0
    roughness: float = 0.05
    iterations: int = 400
    processes: int = 1


@dataclass(frozen=True)
class Domain:
    """The CFD domain and its cells, in the turned frame (wind along +x)."""

    height: float
    lower: tuple
    upper: tuple
    cells: tuple
    box_min: tuple
    box_max: tuple
    outside_point: tuple
    probe_point: tuple

    @property
    def background_cell(self) -> float:
        """The size of the background cells, metres."""
        return self.height * BACKGROUND_PER_HEIGHT

    @property
    def surface_cell(self) -> float:
        """The size of the cells at the surfaces, metres."""
        return self.background_cell / 2**SURFACE_LEVEL


def domain_for(surfaces: Sequence[CfdSurface]) -> Domain:
    """The domain around the surfaces, sized by their height.

    Raises:
        WindLoadError: ``E-WND-001`` when there are no surfaces.
    """
    points = np.concatenate([s.triangles.reshape(-1, 3) for s in surfaces] or [[]])
    if not len(points):
        raise WindLoadError(
            "The analysis model has no surfaces for the CFD.", code="E-WND-001"
        )
    lo, hi = points.min(axis=0), points.max(axis=0)
    ground = min(float(lo[2]), 0.0)
    height = max(float(hi[2]) - ground, 1.0)
    lower = np.array([lo[0] - 5 * height, lo[1] - 5 * height, ground])
    upper = np.array([hi[0] + 15 * height, hi[1] + 5 * height, ground + 6 * height])
    base = height * BACKGROUND_PER_HEIGHT
    cells = tuple(max(1, round(float(v) / base)) for v in upper - lower)
    box_min = lo - height
    box_max = hi + np.array([3 * height, height, height])
    nudge = NUDGE * base
    middle = (lo[1] + hi[1]) / 2
    outside = (lo[0] - 2 * height + nudge, middle + nudge, hi[2] + height + nudge)
    probe = (lo[0] - 2 * height, middle, hi[2])
    return Domain(
        height=height,
        lower=tuple(float(v) for v in lower),
        upper=tuple(float(v) for v in upper),
        cells=cells,
        box_min=tuple(float(v) for v in box_min),
        box_max=tuple(float(v) for v in box_max),
        outside_point=tuple(float(v) for v in outside),
        probe_point=tuple(float(v) for v in probe),
    )


def _vector(v) -> str:
    return "(" + " ".join(f"{x:.6g}" for x in v) + ")"


def domain_text(domain: Domain, note: str) -> str:
    """``system/buildingDomain``, read by blockMeshDict and snappyHexMeshDict."""
    names = ("x", "y", "z")
    lines = [f"// {note}"]
    lines += [f"{n}Min {v:.6g};" for n, v in zip(names, domain.lower)]
    lines += [f"{n}Max {v:.6g};" for n, v in zip(names, domain.upper)]
    lines += [f"{n}Cells {v};" for n, v in zip(names, domain.cells)]
    lines.append(f"boxMin {_vector(domain.box_min)};")
    lines.append(f"boxMax {_vector(domain.box_max)};")
    lines.append(f"outsidePoint {_vector(domain.outside_point)};")
    lines.append(f"probePoint {_vector(domain.probe_point)};")
    return "\n".join(lines) + "\n"


def _fill(text: str, values: Dict[str, Any]) -> str:
    for key, value in values.items():
        text = text.replace(f"@@{key}@@", str(value))
    left = re.findall(r"@@[A-Z_]+@@", text)
    if left:
        raise ValueError(f"Template placeholders not filled in: {left}")
    return text


def _templates():
    return resources.files("ifc_structural_mechanics.wind").joinpath("templates")


def _template_files(folder=None, prefix: str = ""):
    """(relative path, template) of every template file."""
    folder = folder or _templates()
    for item in sorted(folder.iterdir(), key=lambda i: i.name):
        if item.name == "__pycache__":
            continue
        if item.is_dir():
            yield from _template_files(item, f"{prefix}{item.name}/")
        else:
            yield f"{prefix}{item.name}", item


def case_record(
    surfaces: Sequence[CfdSurface],
    settings: WindSettings,
    bearing: float,
    direction: float,
    source: str,
    analysis_model: str,
) -> Dict[str, Any]:
    """What a case is made from, as ``wind_case.json`` records it."""
    domain = domain_for(surfaces)
    stl = stl_text(surfaces)
    return {
        "source": source,
        "analysis_model": analysis_model,
        "bearing": float(bearing),
        "model_direction": float(direction),
        "settings": asdict(settings),
        "height": domain.height,
        "surface_cell": domain.surface_cell,
        "geometry_sha256": hashlib.sha256(stl.encode()).hexdigest(),
    }


def write_case(
    case: Path,
    surfaces: Sequence[CfdSurface],
    settings: WindSettings,
    bearing: float,
    direction: float,
    source: str = "",
    analysis_model: str = "",
) -> Dict[str, Any]:
    """Write the OpenFOAM case of one direction into a new directory.

    Args:
        case: The case directory. It must not exist, or be empty.
        surfaces: From ``cfd_surfaces()``, turned for ``direction``.
        settings: The wind and the solver.
        bearing: The way the wind comes from, clockwise from true north.
        direction: The way it blows, anticlockwise from the model's +x.
        source: The IFC file's name, for the record.
        analysis_model: Its analysis model's GlobalId, for the record.

    Returns:
        The record written to ``wind_case.json``.

    Raises:
        WindLoadError: ``E-WND-011`` when the directory holds anything.
    """
    case = Path(case)
    if case.exists() and any(case.iterdir()):
        raise WindLoadError(
            f"{case} is not empty. Each CFD case is written into a new "
            "directory: remove it, or choose another work directory.",
            code="E-WND-011",
        )
    record = case_record(surfaces, settings, bearing, direction, source, analysis_model)
    domain = domain_for(surfaces)
    speed = settings.speed
    values = {
        "UREF": f"{speed:.6g}",
        "ZREF": f"{settings.reference_height:.6g}",
        "Z0": f"{settings.roughness:.6g}",
        "KSTART": f"{TEMPLATE_K * (speed / TEMPLATE_SPEED) ** 2:.6g}",
        "EPSILONSTART": f"{TEMPLATE_EPSILON * (speed / TEMPLATE_SPEED) ** 3:.6g}",
        "ITERATIONS": int(settings.iterations),
        "PROCESSES": int(settings.processes),
    }
    for relative, template in _template_files():
        target = case / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_fill(template.read_text(), values))
    (case / "Allrun").chmod(0o755)
    note = (
        f"Written by ifc_structural_mechanics.wind from {source or 'an IFC file'}: "
        f"wind from {bearing:g} degrees, blowing {direction:g} degrees from the "
        "model's +x, turned to blow along +x"
    )
    (case / "system" / "buildingDomain").write_text(domain_text(domain, note))
    (case / "constant" / "triSurface").mkdir(parents=True, exist_ok=True)
    (case / "constant" / "triSurface" / "building.stl").write_text(stl_text(surfaces))
    members = {s.name: s.to_json() for s in surfaces}
    (case / "constant" / "members.json").write_text(
        json.dumps(members, indent=1) + "\n"
    )
    (case / "wind_case.json").write_text(json.dumps(record, indent=1) + "\n")
    return record


def read_record(case: Path) -> Optional[Dict[str, Any]]:
    """A case's ``wind_case.json``, None when it has none."""
    path = Path(case) / "wind_case.json"
    if not path.exists():
        return None
    return json.loads(path.read_text())


def true_north(ifc: Any) -> float:
    """The angle of true north, degrees anticlockwise from the model's +x.

    It is the ``TrueNorth`` of the model's geometric representation context;
    when that has none, north is the model's +y, as the IFC schema says.

    Raises:
        WindLoadError: ``E-WND-012`` when the model contexts disagree.
    """
    angles = set()
    for context in ifc.by_type("IfcGeometricRepresentationContext"):
        if context.is_a("IfcGeometricRepresentationSubContext"):
            continue
        if context.ContextType not in (None, "Model"):
            continue
        north = context.TrueNorth
        if north is None:
            angles.add(90.0)
            continue
        x, y = north.DirectionRatios[:2]
        angles.add(round(math.degrees(math.atan2(y, x)) % 360.0, 6))
    if len(angles) > 1:
        raise WindLoadError(
            "The model's geometric representation contexts give different "
            f"directions of true north: {sorted(angles)} degrees from +x. "
            "Wind directions are from true north: give the contexts one "
            "TrueNorth.",
            code="E-WND-012",
        )
    return angles.pop() if angles else 90.0


def model_direction(bearing: float, north: float) -> float:
    """The way wind from ``bearing`` blows, anticlockwise from the model's +x.

    Args:
        bearing: The way the wind comes from, degrees clockwise from true
            north (0 is a north wind, which blows towards the south).
        north: ``true_north()``.
    """
    return round((north - bearing + 180.0) % 360.0, 9)
