"""An OpenFOAM case for one wind direction, from an analysis model's surfaces.

The case is the templates in ``wind/templates`` (package data) filled in for
the model and the wind, written into a new directory with the surfaces as
``constant/triSurface/building.stl`` (``wind/geometry.py``), ``members.json``
for the load mapping and ``wind_case.json``, which records what the case was
made from. The model is turned so that the wind blows along +x.

The domain is sized by the height H of the surfaces: at least 5 H upstream,
15 H downstream, 5 H to each side and 6 H high, the sides and top widened
together until the building blocks at most 3% of its cross-section. The
cells are sized by a characteristic length L, the smaller of H and twice the
narrowest width of the plan: the surface cells are L / 48 (H / 48 for a
building no taller than half its width, 24 cells across a tower), a box from
L upstream to 3 L downstream has cells of L / 12, and the background cells
are those halved as many times as brings them nearest H / 3. See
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
from dataclasses import asdict, dataclass, replace
from importlib import resources
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from ..utils.error_handling import WindLoadError
from .geometry import CfdSurface, stl_text

# Surface cells per characteristic length
CELLS_PER_LENGTH = 48
# The background cells are near this fraction of the height
BACKGROUND_PER_HEIGHT = 1.0 / 3.0
# The fewest times the background cells are halved to the surface cells
MIN_SURFACE_LEVEL = 4
# The most the building may block of the domain's cross-section (COST 732,
# Franke et al. 2007)
MAX_BLOCKAGE = 0.03
# A plan narrower than this fraction of its height and length is a sheet (a
# free-standing wall), whose width does not size the cells
SHEET = 0.1
# The point in the air is off the background cell faces by this fraction of a
# cell: snappyHexMesh fails when it lies on a face
NUDGE = 0.0371
# The templates' k and epsilon at the inlet are for this reference speed
TEMPLATE_SPEED = 25.0
TEMPLATE_K = 12.0
TEMPLATE_EPSILON = 1.8
# z0 of the CFD when neither the command nor the file gives one (terrain
# category II)
DEFAULT_ROUGHNESS = 0.05


@dataclass(frozen=True)
class WindSettings:
    """What the CFD of each direction is run with.

    Attributes:
        speed: The mean wind speed at ``reference_height``, m/s.
        reference_height: Metres above the ground.
        roughness: The roughness length z0 of the terrain, metres; None for
            the site's terrain category (``BBIM_Wind``), else
            ``DEFAULT_ROUGHNESS``.
        iterations: The most iterations of simpleFoam.
        processes: The processes simpleFoam runs on.
        refine: How many times more the cells at the surfaces and their
            edges are halved, for members too narrow for the usual cells
            (``E-WND-003``); the box and the background cells stay.
    """

    speed: float = 25.0
    reference_height: float = 10.0
    roughness: Optional[float] = None
    iterations: int = 800
    processes: int = 1
    refine: int = 0


@dataclass(frozen=True)
class Domain:
    """The CFD domain and its cells, in the turned frame (wind along +x).

    Attributes:
        height: H, from the ground (or the lowest surface below it) to the
            top, at least 1 m.
        length: The characteristic length L that sizes the cells.
        surface_level: How many times the background cells are halved to
            the surface cells; the edges are halved once fewer.
        background_cell: The size of the background cells, metres.
        frontal_area: The area the surfaces present to the wind, m².
        blockage: ``frontal_area`` over the domain's cross-section.
        refine: The halvings of the surface cells past those L gives
            (``WindSettings.refine``); the box is halved two fewer times
            than the surface without them.
    """

    height: float
    length: float
    surface_level: int
    background_cell: float
    frontal_area: float
    blockage: float
    lower: tuple
    upper: tuple
    cells: tuple
    box_min: tuple
    box_max: tuple
    outside_point: tuple
    probe_point: tuple
    refine: int = 0

    @property
    def surface_cell(self) -> float:
        """The size of the cells at the surfaces, metres."""
        return self.background_cell / 2**self.surface_level

    @property
    def feature_level(self) -> int:
        """The refinement level of the surfaces' edges."""
        return self.surface_level - 1

    @property
    def box_level(self) -> int:
        """The refinement level of the box round the building and its wake."""
        return self.surface_level - self.refine - 2


def plan_width(points: np.ndarray, height: float) -> Optional[float]:
    """The narrowest width of the plan, None for a sheet.

    The width is the least extent of the points in plan over directions a
    degree apart. A plan narrower than ``SHEET`` of the height and of its own
    length across is a sheet, such as a free-standing wall, and has no width
    that would size the cells.
    """
    xy = np.asarray(points, dtype=float)[:, :2]
    angles = np.radians(np.arange(180.0))
    directions = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    projected = xy @ directions.T
    extents = projected.max(axis=0) - projected.min(axis=0)
    narrowest = int(np.argmin(extents))
    width = float(extents[narrowest])
    across = float(extents[(narrowest + 90) % 180])
    if width < SHEET * max(height, across):
        return None
    return width


def frontal_area(surfaces: Sequence[CfdSurface], resolution: int = 400) -> float:
    """The area the surfaces present to wind along +x, m².

    The union of the triangles seen along x, counted on a grid of
    ``resolution`` cells across the larger side of their outline in y and z.
    A surface parallel to the wind presents none.
    """
    triangles = np.concatenate([s.triangles for s in surfaces])[:, :, 1:]
    lo = triangles.reshape(-1, 2).min(axis=0)
    hi = triangles.reshape(-1, 2).max(axis=0)
    step = float(max(hi - lo)) / resolution
    if not step > 0:
        return 0.0
    shape = tuple(int(n) for n in np.ceil((hi - lo) / step).astype(int) + 1)
    covered = np.zeros(shape, dtype=bool)
    for a, b, c in triangles:
        twice = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if abs(twice) < 1e-12:
            continue
        first = np.floor((np.minimum(np.minimum(a, b), c) - lo) / step).astype(int)
        last = np.ceil((np.maximum(np.maximum(a, b), c) - lo) / step).astype(int)
        iy = np.arange(first[0], last[0] + 1)
        iz = np.arange(first[1], last[1] + 1)
        y = lo[0] + (iy[:, None] + 0.5) * step
        z = lo[1] + (iz[None, :] + 0.5) * step
        # Barycentric coordinates of the grid points' centres
        u = ((b[0] - y) * (c[1] - z) - (b[1] - z) * (c[0] - y)) / twice
        v = ((c[0] - y) * (a[1] - z) - (c[1] - z) * (a[0] - y)) / twice
        inside = (u >= 0) & (v >= 0) & (u + v <= 1)
        iy, iz = iy[iy < shape[0]], iz[iz < shape[1]]
        covered[np.ix_(iy, iz)] |= inside[: len(iy), : len(iz)]
    return float(covered.sum()) * step * step


def domain_for(surfaces: Sequence[CfdSurface], refine: int = 0) -> Domain:
    """The domain around the surfaces and its cells.

    Args:
        surfaces: From ``cfd_surfaces()``, turned for the direction.
        refine: Halvings of the surface cells past those L gives.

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

    width = plan_width(points, height)
    length = height if width is None else min(height, 2.0 * width)
    surface = length / CELLS_PER_LENGTH
    level = max(
        MIN_SURFACE_LEVEL,
        round(math.log2(height * BACKGROUND_PER_HEIGHT / surface)),
    )
    base = surface * 2**level

    # The sides and the top widened together until the blockage is met
    area = frontal_area(surfaces)
    across = float(hi[1] - lo[1])
    needed = area / MAX_BLOCKAGE
    # (across + 10 H k) * 6 H k = needed, for the factor k on the margins
    a, b = 60.0 * height**2, 6.0 * height * across
    k = max(1.0, (-b + math.sqrt(b * b + 4.0 * a * needed)) / (2.0 * a))
    lower = np.array([lo[0] - 5 * height, lo[1] - 5 * height * k, ground])
    upper = np.array(
        [hi[0] + 15 * height, hi[1] + 5 * height * k, ground + 6 * height * k]
    )
    # A whole number of background cells: longer downstream, wider on both
    # sides alike, higher at the top
    cells = tuple(int(math.ceil(float(v) / base - 1e-9)) for v in upper - lower)
    extra = np.array(cells) * base - (upper - lower)
    lower[1] -= extra[1] / 2
    upper = lower + np.array(cells) * base
    blockage = area / float((upper[1] - lower[1]) * (upper[2] - lower[2]))

    box_min = lo - length
    box_max = hi + np.array([3 * length, length, length])
    middle = (lo[1] + hi[1]) / 2
    probe = np.array([lo[0] - 2 * height, middle, hi[2]])
    # On the background grid, then off it by a fraction of a cell that no
    # halving of the cells lands on
    wanted = np.array([lo[0] - 2 * height, middle, hi[2] + height])
    outside = lower + (np.round((wanted - lower) / base) + NUDGE) * base
    return Domain(
        height=height,
        length=float(length),
        surface_level=int(level) + int(refine),
        background_cell=float(base),
        frontal_area=area,
        blockage=blockage,
        lower=tuple(float(v) for v in lower),
        upper=tuple(float(v) for v in upper),
        cells=cells,
        box_min=tuple(float(v) for v in box_min),
        box_max=tuple(float(v) for v in box_max),
        outside_point=tuple(float(v) for v in outside),
        probe_point=tuple(float(v) for v in probe),
        refine=int(refine),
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
    settings = resolved(settings)
    domain = domain_for(surfaces, settings.refine)
    stl = stl_text(surfaces)
    return {
        "source": source,
        "analysis_model": analysis_model,
        "bearing": float(bearing),
        "model_direction": float(direction),
        "settings": asdict(settings),
        "height": domain.height,
        "characteristic_length": domain.length,
        "frontal_area": domain.frontal_area,
        "blockage": domain.blockage,
        "background_cell": domain.background_cell,
        "surface_level": domain.surface_level,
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
    settings = resolved(settings)
    record = case_record(surfaces, settings, bearing, direction, source, analysis_model)
    domain = domain_for(surfaces, settings.refine)
    speed = settings.speed
    values = {
        "UREF": f"{speed:.6g}",
        "ZREF": f"{settings.reference_height:.6g}",
        "Z0": f"{settings.roughness:.6g}",
        "KSTART": f"{TEMPLATE_K * (speed / TEMPLATE_SPEED) ** 2:.6g}",
        "EPSILONSTART": f"{TEMPLATE_EPSILON * (speed / TEMPLATE_SPEED) ** 3:.6g}",
        "ITERATIONS": int(settings.iterations),
        "PROCESSES": int(settings.processes),
        "SURFACE_LEVEL": domain.surface_level,
        "FEATURE_LEVEL": domain.feature_level,
        "BOX_LEVEL": domain.box_level,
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


def resolved(settings: WindSettings) -> WindSettings:
    """The settings with ``DEFAULT_ROUGHNESS`` for a roughness not given."""
    if settings.roughness is None:
        return replace(settings, roughness=DEFAULT_ROUGHNESS)
    return settings


# Settings that change how a case is run, not what it gives
_HOW_RUN = ("processes",)
# What a record says for the report only: the file's name (4co.22)
_FOR_THE_RECORD = ("source",)


def same_case(record: Optional[Dict[str, Any]], wanted: Dict[str, Any]) -> bool:
    """Whether a case's record is of the case ``wanted`` describes.

    The process count decomposes the domain differently but gives the same
    answer, so a finished case is used again whatever it ran on (4co.14).
    The file's name is not compared: ``geometry_sha256`` says what the CFD
    saw, so a copy or a renamed file uses the case again (4co.22).
    """
    if record is None:
        return False

    def what(r: Dict[str, Any]) -> Dict[str, Any]:
        settings = {k: v for k, v in r.get("settings", {}).items() if k not in _HOW_RUN}
        kept = {k: v for k, v in r.items() if k not in _FOR_THE_RECORD}
        return {**kept, "settings": settings}

    return what(record) == what(wanted)


def same_members(case: Path, surfaces: Sequence[CfdSurface]) -> bool:
    """Whether a case's ``members.json`` is of these surfaces.

    The load mapping reads each member's GlobalId and axes from the case, and
    the geometry hash covers the triangles only: the same triangles from
    other members, or in other axes, would put the loads on the wrong ones.
    """
    path = Path(case) / "constant" / "members.json"
    if not path.exists():
        return False
    members = {s.name: s.to_json() for s in surfaces}
    return json.loads(path.read_text()) == json.loads(json.dumps(members))


def read_record(case: Path) -> Optional[Dict[str, Any]]:
    """A case's ``wind_case.json``, None when it has none."""
    path = Path(case) / "wind_case.json"
    if not path.exists():
        return None
    record = json.loads(path.read_text())
    # A case written before the setting existed was not refined
    record.get("settings", {}).setdefault("refine", 0)
    return record


def site_locations(ifc: Any) -> List[Dict[str, Any]]:
    """Where each ``IfcSite`` is, as the file states it, for the report.

    Each is its GlobalId and Name, latitude and longitude in decimal degrees
    (north and east positive) and ``RefElevation`` in metres, each None when
    the file does not give it.
    """
    import ifcopenshell.util.geolocation
    import ifcopenshell.util.unit

    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc)

    def degrees(angle: Any) -> Optional[float]:
        if angle is None:
            return None
        parts = list(angle) + [0] * (4 - len(angle))
        return float(ifcopenshell.util.geolocation.dms2dd(*parts[:4]))

    return [
        {
            "guid": site.GlobalId,
            "name": site.Name,
            "latitude": degrees(site.RefLatitude),
            "longitude": degrees(site.RefLongitude),
            "ref_elevation_m": (
                None if site.RefElevation is None else float(site.RefElevation) * scale
            ),
        }
        for site in ifc.by_type("IfcSite")
    ]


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
