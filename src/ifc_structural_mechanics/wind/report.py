"""The report of an ``ifc-analysis wind`` run: Markdown, pictures and JSON.

``write_report()`` writes ``report.md`` with its pictures in ``pictures/``,
and ``wind.json`` with the same numbers (``results_json()``, which is also
what ``--json-output`` prints). Markdown turns into PDF or Word with any
converter (pandoc). What the report must say is in ``docs/design/wind.md``:
the site data and where each value came from, the CFD of each direction, the
checks, the pictures, and what the loads do not include.
"""

import datetime
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from ..report.markdown import front_matter
from ..utils.messages import KINDS, warning
from .dynamics import FLEXIBLE_HZ, SWAY_MASS_FRACTION, fundamental
from .run import MESH_CHANGE_LIMIT

logger = logging.getLogger(__name__)

PICTURES = "pictures"


@dataclass
class WindRun:
    """What one run of ``wind_load_cases()`` was made from and gave.

    Attributes:
        source: The IFC file read.
        output: The copy written with the load cases.
        analysis_model: The analysis model's Name, else GlobalId.
        analysis_model_guid: Its GlobalId.
        backend: How OpenFOAM was run.
        settings: The CFD settings as given (``WindSettings``).
        factor: The factor on every force.
        bin_size: The largest side of the load bins, metres.
        north: True north, degrees anticlockwise from the model's +x.
        code: ``BBIM_Wind.Code``, None for the mean CFD pressures.
        peak_factor: k, when a code is named.
        peak_factor_basis: Where k comes from, which the report declares.
        pressure_factor: The code's factor on its velocity pressure besides
            k (ASCE 7-22: Kd G; 1 for EN).
        velocity_symbol: How the code names the basic velocity.
        pressure_symbol: How it names the velocity pressure.
        site: Each site value and where it came from (``codes.describe()``).
        locations: Where each ``IfcSite`` is (``case.site_locations()``).
        results: Each direction's ``DirectionResult``.
        modes: The modal analysis of the building (``dynamics.Modes``).
        modal_failure: Why there are no modes, when the analysis failed.
        internal: The internal pressure load cases
            (``internal.InternalPressure``), None without a design code.
        warnings: Coded warnings of the run as a whole, not of a direction.
    """

    source: Path
    output: Path
    analysis_model: str
    analysis_model_guid: str
    backend: str
    settings: Any
    factor: float
    bin_size: float
    north: float
    code: Optional[str] = None
    peak_factor: Optional[float] = None
    peak_factor_basis: Optional[str] = None
    pressure_factor: float = 1.0
    velocity_symbol: str = "vb"
    pressure_symbol: str = "qp"
    site: List[str] = field(default_factory=list)
    locations: List[Dict[str, Any]] = field(default_factory=list)
    results: List[Any] = field(default_factory=list)
    modes: Optional[Any] = None
    modal_failure: Optional[str] = None
    internal: Optional[Any] = None
    warnings: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def mesh_check(self) -> Optional[Any]:
        """The direction run again on finer cells (``run.MeshCheck``), if any."""
        return next((r.mesh_check for r in self.results if r.mesh_check), None)


def results_json(run: WindRun, report: Optional[Path] = None) -> Dict[str, Any]:
    """What each direction gave, as ``wind.json`` and ``--json-output``."""
    from .. import __version__

    return {
        "tool_version": __version__,
        "output": str(run.output),
        "report": None if report is None else str(report),
        "analysis_model": run.analysis_model_guid,
        "code": run.code,
        "peak_factor": run.peak_factor,
        "peak_factor_basis": run.peak_factor_basis,
        "factor": run.factor,
        "true_north_deg": run.north,
        "sites": run.locations,
        "directions": [
            {
                "bearing": r.bearing,
                "model_direction": r.model_direction,
                "load_case": r.load_case,
                "case": str(r.case),
                "total_force_N": r.total_force,
                "total_moment_Nm": r.total_moment,
                "ifc_force_N": r.ifc_force,
                "ifc_moment_Nm": r.ifc_moment,
                "distribution": "discrete" if r.uniform is None else "uniform",
                "uniform": _uniform_json(r.uniform),
                "roughness_m": r.roughness,
                "cfd": r.record,
                "design": (
                    None
                    if r.design is None
                    else {
                        "basic_velocity_m_s": r.design.basic_velocity,
                        "peak_velocity_pressure_at_height_Pa": (
                            r.design.peak_pressure_at_height
                        ),
                        "height_m": r.design.height,
                        "width_m": r.design.width,
                        "windward_faces": r.design.windward_faces,
                        "factors_at_height": dict(r.design.terms),
                    }
                ),
                "along_wind": _along(r.along_wind),
                "force_change_at_end": r.converged,
                "reused": r.reused,
                "warnings": r.warnings,
                "pictures": [
                    str(Path(PICTURES) / p.path.name) for p in (r.pictures or [])
                ],
            }
            for r in run.results
        ],
        "modal": (
            {"failed": run.modal_failure}
            if run.modes is None
            else {
                "results": str(run.modes.results),
                "mass_kg": run.modes.mass,
                "frequencies_Hz": [m["frequency_Hz"] for m in run.modes.modes],
                "fundamental": _along(fundamental(run.modes)),
                "flexible_below_Hz": FLEXIBLE_HZ,
                "sway_mass_fraction": SWAY_MASS_FRACTION,
            }
        ),
        "mesh_check": (
            None
            if run.mesh_check is None
            else {
                "bearing": run.mesh_check.bearing,
                "load_case": run.mesh_check.load_case,
                "case": str(run.mesh_check.case),
                "refine": run.mesh_check.refine,
                "surface_cell_m": run.mesh_check.surface_cell,
                "finer_surface_cell_m": run.mesh_check.finer_surface_cell,
                "cfd_force_N": run.mesh_check.force,
                "finer_cfd_force_N": run.mesh_check.finer_force,
                "change": run.mesh_check.change,
                "limit": MESH_CHANGE_LIMIT,
                "force_change_at_end": run.mesh_check.converged,
                "reused": run.mesh_check.reused,
            }
        ),
        "internal_pressure": _internal_json(run.internal),
        "warnings": run.warnings,
    }


def _uniform_json(uniform: Optional[Any]) -> Optional[Dict[str, Any]]:
    if uniform is None:
        return None
    return {
        "force_N": [float(v) for v in uniform.force],
        "moment_Nm": [float(v) for v in uniform.moment],
        "binned_moment_Nm": [float(v) for v in uniform.binned_moment],
        "members": [
            {
                "guid": m.ifc_guid,
                "pressure_Pa": [float(v) for v in m.pressure],
                "area_m2": m.area,
                "centroid_m": [float(v) for v in m.centroid],
                "own_moment_Nm": m.own_moment,
            }
            for m in uniform.members
        ],
    }


def _internal_json(internal: Optional[Any]) -> Optional[Dict[str, Any]]:
    if internal is None:
        return None
    return {
        "symbol": internal.symbol,
        "basis": internal.basis,
        "velocity_pressure_Pa": internal.velocity_pressure,
        "bearing": internal.bearing,
        "pressure_factor": internal.pressure_factor,
        "factor": internal.factor,
        "members": [
            {
                "ifc_guid": m.ifc_guid,
                "area_m2": m.area,
                "net_area_m2": m.net_area,
                "outward": [float(v) for v in m.outward],
            }
            for m in internal.members
        ],
        "open_members": internal.open_members,
        "load_cases": [
            {
                "load_case": c.load_case,
                "coefficient": c.coefficient,
                "pressure_Pa": c.pressure,
                "force_N": c.force,
                "moment_Nm": c.moment,
                "file_force_N": c.ifc_force,
                "file_moment_Nm": c.ifc_moment,
            }
            for c in internal.cases
        ],
    }


def _along(a: Optional[Any]) -> Optional[Dict[str, Any]]:
    if a is None:
        return None
    return {
        "mode": a.mode,
        "frequency_Hz": a.frequency,
        "mass_fraction": a.mass_fraction,
        "above_Hz": a.above,
        "flexible": a.flexible,
    }


def picture_prefix(load_case: str) -> str:
    """``wind_090`` for load case ``Wind 090``: starts its pictures' names."""
    return "".join(c if c.isalnum() else "_" for c in load_case.lower())


def _kn(values: Optional[Sequence[float]], digits: int = 1) -> str:
    if values is None:
        return "-"
    return ", ".join(f"{v / 1000.0:.{digits}f}" for v in values)


def _percent(value: float) -> str:
    return f"{100.0 * value:.2g}%"


def _escape(text: str) -> str:
    return str(text).replace("|", "\\|")


def _summary(run: WindRun) -> List[str]:
    lines = [
        "## Summary",
        "",
        "| Wind from | Load case | Force Fx, Fy, Fz (kN) | Moment Mx, My, Mz "
        "(kNm) | Force change at end | CFD |",
        "|---|---|---|---|---|---|",
    ]
    for r in run.results:
        moment = r.ifc_moment if r.ifc_moment is not None else r.total_moment
        force = r.ifc_force if r.ifc_force is not None else r.total_force
        lines.append(
            f"| {r.bearing:g}° | {r.load_case} | {_kn(force)} | {_kn(moment)} | "
            f"{_percent(r.converged)} | {'reused' if r.reused else 'run'} |"
        )
    for c in [] if run.internal is None else run.internal.cases:
        force = c.ifc_force if c.ifc_force is not None else c.force
        moment = c.ifc_moment if c.ifc_moment is not None else c.moment
        lines.append(
            f"| inside | {c.load_case} | {_kn(force)} | {_kn(moment)} | n/a | " "none |"
        )
    lines += [
        "",
        "Forces and moments are in the model's axes, the moments about its "
        "origin, as the written file states them. Directions are bearings the "
        "wind comes from, clockwise from true north. The force change is how "
        "far the force on the building moved over the last quarter of the "
        "iterations.",
        "",
    ]
    return lines


def _north(north: float) -> str:
    """Where the model's +y points, from true north, in words."""
    # +y's bearing: true north is ``north`` degrees anticlockwise from +x
    bearing = (north - 90.0 + 180.0) % 360.0 - 180.0
    if abs(bearing) < 0.05:
        return "The model's +y points to true north."
    side = "east" if bearing > 0 else "west"
    return f"The model's +y points {abs(bearing):.4g}° {side} of true north."


def _location(run: WindRun) -> List[str]:
    lines = []
    for site in run.locations:
        name = f"Site {_escape(site['name'] or '(no name)')} (`{site['guid']}`)"
        what = []
        lat, lon = site["latitude"], site["longitude"]
        if lat is not None and lon is not None:
            what.append(
                f"is at {abs(lat):.5f}° {'N' if lat >= 0 else 'S'}, "
                f"{abs(lon):.5f}° {'E' if lon >= 0 else 'W'}"
            )
        if site["ref_elevation_m"] is not None:
            what.append(f"has its datum {site['ref_elevation_m']:g} m above sea level")
        if not what:
            what.append("gives no latitude, longitude or elevation")
        lines.append(f"{name} " + " and ".join(what) + ".")
    if not run.locations:
        lines.append("The file has no site (`IfcSite`).")
    lines.append(_north(run.north))
    return [" ".join(lines), ""]


def _terms(run: WindRun) -> List[str]:
    """The code's factors at h of each direction, as a table."""
    rows = [r for r in run.results if r.design is not None and r.design.terms]
    if not rows:
        return []
    names = [name for name, _ in rows[0].design.terms]
    lines = [
        f"The factors at h of {run.velocity_symbol} and "
        f"{run.pressure_symbol}(h) in each direction:",
        "",
        "| Wind from | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
    ]
    for r in rows:
        values = dict(r.design.terms)
        lines.append(
            f"| {r.bearing:g}° | "
            + " | ".join(f"{values[n]:.4g}" for n in names)
            + " |"
        )
    lines.append("")
    return lines


def _design(run: WindRun) -> List[str]:
    lines = ["## Design wind", ""] + _location(run)
    if run.code is None:
        s = run.settings
        lines += [
            "The file names no design code (`BBIM_Wind.Code`). The loads are "
            f"the mean CFD pressures for {s.speed:g} m/s at "
            f"{s.reference_height:g} m above the ground, times {run.factor:g}. "
            "They are not design loads unless that factor makes them so.",
            "",
        ]
        return lines
    extra = "" if run.pressure_factor == 1 else f" x {run.pressure_factor:.4g}"
    lines += [
        f"Code: **{run.code}**. Each CFD face's design pressure is "
        f"{run.peak_factor:g}{extra} x {run.pressure_symbol}(ze) / "
        f"qm,CFD(ze) x its mean CFD pressure, where qm,CFD is the CFD inlet's "
        f"mean velocity pressure at the face's reference height ze. "
        f"{run.peak_factor:g} is the peak factor that turns mean pressure "
        "coefficients into peak ones."
        + (f" {run.peak_factor_basis}" if run.peak_factor_basis else "")
        + (f" Every force is also times {run.factor:g}." if run.factor != 1 else ""),
        "",
        "The site and design situation, from `BBIM_Wind` on the analysis model, "
        "else the site:",
        "",
    ]
    lines += [f"- {_escape(line)}" for line in run.site] or ["- (none)"]
    lines += [
        "",
        f"| Wind from | {run.velocity_symbol} (m/s) | {run.pressure_symbol}(h) "
        "(Pa) | h (m) | b (m) | Windward faces | CFD z0 (m) |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in run.results:
        d = r.design
        if d is None:
            continue
        lines.append(
            f"| {r.bearing:g}° | {d.basic_velocity:.3g} | "
            f"{d.peak_pressure_at_height:.4g} | {d.height:.3g} | {d.width:.3g} | "
            f"{d.windward_faces} | {r.roughness:g} |"
        )
    lines.append("")
    return lines + _terms(run)


def _internal(run: WindRun) -> List[str]:
    lines = ["## Internal pressure", ""]
    i = run.internal
    if i is None:
        return lines + [
            "None: the file names no design code (`BBIM_Wind.Code`), so there "
            "is no velocity pressure for the internal pressure coefficients.",
            "",
        ]
    factors = ("" if i.pressure_factor == 1 else f" x Kd {i.pressure_factor:g}") + (
        "" if i.factor == 1 else f" x {i.factor:g}"
    )
    lines += [
        f"The CFD has the air outside the building only, so internal pressure "
        f"is load cases of its own: {i.symbol} x {run.pressure_symbol}(h)"
        f"{factors}, on the inside of the envelope, positive outwards. "
        f"{run.pressure_symbol}(h) is {i.velocity_pressure:.4g} Pa, the largest "
        f"of the directions (wind from {i.bearing:g}°). The coefficients are by "
        f"{_escape(i.basis)}. Each member of the envelope has one uniform load "
        "per area along its normal (`IfcStructuralLoadPlanarForce`, global "
        "axes), which any program that reads uniform area loads takes the "
        "same way.",
        "",
    ]
    if i.cases:
        lines += [
            f"| Load case | {i.symbol} | Pressure (Pa) |",
            "|---|---|---|",
        ]
        lines += [
            f"| {c.load_case} | {c.coefficient:+g} | {c.pressure:.4g} |"
            for c in i.cases
        ]
        lines.append("")
    area = sum(m.area for m in i.members)
    lines.append(
        f"The envelope is the {len(i.members)} members the CFD loaded from "
        f"one side, {area:.4g} m² with their openings: the pressure inside a "
        "window pushes on the member round it, which the planar force spreads "
        "over the rest of its face. "
        + (
            f"{len(i.open_members)} members have air on both sides (a canopy, a "
            "parapet) and take no internal pressure."
            if i.open_members
            else "No member has air on both sides."
        )
    )
    return lines + [""]


def _cfd(run: WindRun) -> List[str]:
    s = run.settings
    lines = [
        "## CFD",
        "",
        f"OpenFOAM v2606 ({run.backend}), steady RANS (simpleFoam, realizable "
        f"k-epsilon), at most {s.iterations} iterations on {s.processes} "
        f"processes. The inlet is an atmospheric boundary layer of "
        f"{s.speed:g} m/s at {s.reference_height:g} m; its roughness length is "
        "the site's for each direction (CFD z0 below). The CFD sees the analysis "
        "model's surface members and load-transfer surfaces as one surface"
        + (
            f", its cells at the surfaces halved {s.refine} more times " "(`--refine`)."
            if s.refine
            else "."
        ),
        "",
        "| Wind from | H (m) | L (m) | Frontal area (m²) | Blockage | "
        "Background cell (m) | Surface cell (m) | CFD z0 (m) | Case |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in run.results:
        c = r.record or {}
        lines.append(
            f"| {r.bearing:g}° | {c.get('height', 0):.3g} | "
            f"{c.get('characteristic_length', 0):.3g} | "
            f"{c.get('frontal_area', 0):.4g} | {_percent(c.get('blockage', 0))} | "
            f"{c.get('background_cell', 0):.3g} | {c.get('surface_cell', 0):.3g} | "
            f"{r.roughness:g} | `{r.case.name}` |"
        )
    folders = sorted({str(r.case.parent) for r in run.results})
    lines += [
        "",
        f"The cases are in `{'`, `'.join(folders)}`. "
        "H is the height of the surfaces, L the length that sizes the cells "
        "(the smaller of H and twice the narrowest plan width). The domain is "
        "widened until the blockage is at most 3%.",
        "",
    ]
    return lines


def _checks(run: WindRun) -> List[str]:
    lines = [
        "## Checks",
        "",
        "The written file was read back as an analysis reads it, and each load "
        "case's force and moment were added up from its actions by a route "
        "apart from the writer. They agree with the CFD (`E-WND-014` would "
        "have stopped the run): the force to 0.1% of its largest component, "
        f"the moment to the largest force times half a bin ({run.bin_size:g} m "
        "bins).",
        "",
        "| Wind from | CFD force (kN) | File force (kN) | CFD moment (kNm) | "
        "File moment (kNm) |",
        "|---|---|---|---|---|",
    ]
    for r in run.results:
        lines.append(
            f"| {r.bearing:g}° | {_kn(r.total_force, 3)} | {_kn(r.ifc_force, 3)} "
            f"| {_kn(r.total_moment, 3)} | {_kn(r.ifc_moment, 3)} |"
        )
    for c in [] if run.internal is None else run.internal.cases:
        lines.append(
            f"| {c.load_case} | {_kn(c.force, 3)} | {_kn(c.ifc_force, 3)} "
            f"| {_kn(c.moment, 3)} | {_kn(c.ifc_moment, 3)} |"
        )
    uniform = [r for r in run.results if r.uniform is not None]
    if uniform:
        lines += [
            "",
            "The wind load cases are a uniform pressure on each member "
            "(`--uniform`): each member's force is the CFD's, at the centroid "
            "of its face less its openings. Their file moment was checked "
            "against the uniform loads' own, to 0.1%; how far it is from the "
            "CFD's is `W-WND-011`.",
            "",
            "| Wind from | Uniform moment (kNm) | Moment moved (kNm) | Largest own "
            "moment left out (kNm) |",
            "|---|---|---|---|",
        ]
        for r in uniform:
            wanted = (
                r.uniform.binned_moment if r.total_moment is None else (r.total_moment)
            )
            largest = r.uniform.largest_own_moments(1)
            lines.append(
                f"| {r.bearing:g}° | {_kn(r.uniform.moment, 3)} | "
                f"{_kn([a - b for a, b in zip(r.uniform.moment, wanted)], 3)} | "
                + (
                    f"{largest[0].own_moment / 1000.0:.3f} (`{largest[0].ifc_guid}`)"
                    if largest
                    else "-"
                )
                + " |"
            )
    if run.internal is not None and run.internal.cases:
        lines += [
            "",
            'The internal pressure load cases are uniform: their "CFD" columns '
            "are the pressure times each member's area, which a closed envelope "
            "sums to nearly nothing.",
        ]
    lines += [""] + _frequencies(run) + _mesh_check(run) + ["### Warnings", ""]
    found: Dict[tuple, List[str]] = {}
    for item in run.warnings:
        found.setdefault((item["code"], item["message"]), [])
    for r in run.results:
        for item in r.warnings:
            found.setdefault((item["code"], item["message"]), []).append(
                f"{r.bearing:g}°"
            )
    if not found:
        lines += ["None.", ""]
        return lines
    for (code, message), where in found.items():
        when = f" (wind from {', '.join(where)})" if where else ""
        title = KINDS[code].title if code in KINDS else ""
        lines.append(f"- **{code}** {title}{when}: {_escape(message)}")
    lines += ["", "What each code means: `docs/messages.md`.", ""]
    return lines


def _frequencies(run: WindRun) -> List[str]:
    modes = run.modes
    if modes is None:
        if run.modal_failure is None:
            return []
        return [
            "### Natural frequency",
            "",
            f"No natural frequencies: {_escape(run.modal_failure)}. Whether the "
            "building is flexible is not known (`W-WND-008`); the wind loads do "
            "not depend on it.",
            "",
        ]
    building = fundamental(modes)
    if building.mode is None:
        n1 = f"no mode of the {len(modes.modes)} found moves as much"
    else:
        n1 = (
            f"mode {building.mode}, {building.frequency:.3g} Hz "
            f"({_percent(building.mass_fraction)} of the mass sideways)"
        )
    lines = [
        "### Natural frequency",
        "",
        f"A modal analysis of the analysis model, with the mass of its "
        f"materials ({modes.mass / 1000:.4g} t), found {len(modes.modes)} modes "
        f"from {modes.modes[0]['frequency_Hz']:.3g} Hz "
        f"(`{modes.results.parent.name}/`). The building's n1 is the lowest "
        f"mode that moves at least {SWAY_MASS_FRACTION:.0%} of the mass "
        f"sideways: {n1}. Flexible (n1 under {FLEXIBLE_HZ:g} Hz): "
        f"{_yes(building.flexible)}. Under {FLEXIBLE_HZ:g} Hz the static loads "
        "here are not enough (`W-WND-007`). Mass the materials do not have "
        "lowers n1.",
        "",
        "EN 1991-1-4's structural factor cs cd needs n1 along each wind: the "
        f"lowest mode that moves {SWAY_MASS_FRACTION:.0%} of the mass along it.",
        "",
        "| Wind from | Mode | n1 along the wind (Hz) | Mass along the wind |",
        "|---|---|---|---|",
    ]
    for r in run.results:
        a = r.along_wind
        if a is None:
            continue
        if a.mode is None:
            lines.append(
                f"| {r.bearing:g}° | none of {len(modes.modes)} | over "
                f"{a.above:.3g} | |"
            )
        else:
            lines.append(
                f"| {r.bearing:g}° | {a.mode} | {a.frequency:.3g} | "
                f"{_percent(a.mass_fraction)} |"
            )
    return lines + [""]


def _yes(flexible: Optional[bool]) -> str:
    return {True: "**yes**", False: "no", None: "not known"}[flexible]


def _mesh_check(run: WindRun) -> List[str]:
    m = run.mesh_check
    if m is None:
        return []
    verdict = (
        f"more than {MESH_CHANGE_LIMIT:.0%}: the loads depend on the mesh "
        "(`W-WND-006`)"
        if m.change > MESH_CHANGE_LIMIT
        else f"within {MESH_CHANGE_LIMIT:.0%}"
    )
    return [
        "### Mesh",
        "",
        f"The direction of the largest force, wind from {m.bearing:g}°, was run "
        f"again with its surface cells halved (`--mesh-check`, case "
        f"`{m.case.name}`). The mean CFD pressure force, with no factor, "
        f"moved by {_percent(m.change)}, {verdict}.",
        "",
        "| Surface cell (m) | CFD force (kN) |",
        "|---|---|",
        f"| {m.surface_cell:.3g} | {_kn(m.force, 3)} |",
        f"| {m.finer_surface_cell:.3g} | {_kn(m.finer_force, 3)} |",
        "",
    ]


def _pictures(run: WindRun) -> List[str]:
    lines = ["## Pictures", ""]
    drawn = [r for r in run.results if r.pictures]
    if not drawn:
        lines += ["No pictures (see the warnings).", ""]
        return lines
    lines += [
        "Each picture is in the model's axes, with an arrow for the wind and "
        "one for true north (N). Check that the surfaces are the building, and "
        "that the flow and the pressures look right.",
        "",
    ]
    for r in drawn:
        lines += [f"### Wind from {r.bearing:g}° ({r.load_case})", ""]
        for picture in r.pictures:
            name = Path(PICTURES) / picture.path.name
            lines += [f"![{picture.caption}]({name.as_posix()})", ""]
    return lines


# The validation the loads depend on, for a reader without the repository
VALIDATION_URL = (
    "https://github.com/brunopostle/ifc_structural_mechanics/blob/main/"
    "docs/wind_validation.md"
)


def _limits(run: WindRun) -> List[str]:
    k = "" if run.peak_factor is None else f" ({run.peak_factor:g} for {run.code})"
    return [
        "## Limits",
        "",
        "**What the loads depend on.** The method is validated in "
        f"[wind_validation.md]({VALIDATION_URL}). The loads arrive "
        "without loss: the file's force agrees with the CFD's. The approaching "
        "wind keeps its profile. The mean pressures agree with the UWO/NIST "
        "wind tunnel tests of a generic low building (Test 3, 40 ft eaves, "
        "open country): correlation 0.98 and 0.97 at 655 taps for two "
        "directions, rms difference 0.11 and 0.13. The peak factor" + k + " "
        "comes from the zone peaks of that building. On seven closed low "
        "buildings of the same database (up to 14.2 m to the ridge and 1.04 "
        "times their narrowest width, roofs of 1:12 or flatter) EN's k of 1.25 "
        "is enough in 94 of 98 zone cases and ASCE's 1.6 in 86 of 94; in the "
        "others the loads are up to 7% (EN; 16% in one zone) or 14% (ASCE) "
        "less than the measured peak. Outside that "
        "range it is `W-WND-005`.",
        "",
        "**Not included:**",
        "",
        "- Asymmetric and torsional load cases (EN 1991-1-4 7.1.2, ASCE 7-22 "
        "Figure 27.3-8): each direction is the full pressure field only (Case "
        "1).",
        "- Internal pressure from dominant openings: the internal pressure "
        "load cases are those of a building without one unless "
        "`BBIM_Wind.InternalPressureCoefficients` says otherwise.",
        "- Friction on long surfaces: the loads are pressure only.",
        "- Dynamic response: the loads are static. EN cs cd is 1; ASCE G is "
        "the file's or 0.85, a rigid building. Along-wind resonance and vortex "
        "shedding are not included; Checks give n1 along each wind.",
        "- Surrounding buildings and ground features: the site is open, as the "
        "codes require unless shielding is permanent.",
        "- Cladding and fixings: the peak factor is calibrated on whole zones; "
        "use the code's local coefficients for small areas.",
        (
            "- Mesh independence: no mesh study was made for this model "
            "(`--mesh-check` runs the governing direction on finer cells)."
            if run.mesh_check is None
            else "- Mesh independence: one direction was run on cells half the "
            "size (Checks); the other directions are taken to behave alike."
        ),
        "",
        "**The codes.** EN 1991-1-4 (1.5) permits proven or properly validated "
        "numerical methods. ASCE 7-22 does not list CFD as a procedure; its "
        "commentary on Chapter 31 asks for peer review, and verification and "
        "validation, of CFD loads.",
        "",
        "**The engineer must still check:** that the pictures show the building "
        "and a plausible flow; the site data above; n1 with all the mass the "
        "building carries (Checks); the load cases left out above; and that the "
        "load combinations use the wind load cases as intended.",
        "",
    ]


# Codes whose reports are on US Letter; every other is on A4
LETTER_CODES = ("ASCE 7-22",)


def _front_matter(run: WindRun) -> List[str]:
    """pandoc's metadata, on the paper of the code's country."""
    return front_matter(letter=run.code in LETTER_CODES)


def report_text(run: WindRun) -> str:
    """The Markdown of the report."""
    from .. import __version__

    when = datetime.date.today().isoformat()
    lines = _front_matter(run) + [
        f"# Wind loads from CFD: {run.source.name}",
        "",
        f"Analysis model {run.analysis_model} (`{run.analysis_model_guid}`). "
        f"The load cases are in `{run.output.name}`. Made on {when} by "
        f"ifc-structural-mechanics {__version__} with OpenFOAM v2606, both "
        "open source.",
        "",
    ]
    for part in (_summary, _design, _internal, _cfd, _checks, _pictures, _limits):
        lines += part(run)
    return "\n".join(lines).rstrip() + "\n"


def write_report(
    directory: Path,
    run: WindRun,
    design_pressures: Optional[Sequence[Optional[np.ndarray]]] = None,
    progress=logger.info,
) -> Path:
    """Draw the pictures and write ``report.md`` and ``wind.json``.

    A picture that cannot be drawn is a warning (``W-WND-004``) of its
    direction, not an error: the load cases are written already.

    Args:
        directory: The report's directory; made when missing. The report,
            ``wind.json`` and the pictures of an earlier run there are
            replaced.
        run: What the run was made from and gave.
        design_pressures: Each direction's per-face factor from mean CFD
            pressure to design pressure, or None for the factor alone.
        progress: Told what is being done.

    Returns:
        The path of ``report.md``.
    """
    from .pictures import cannot_render, direction_pictures

    directory = Path(directory)
    pictures_dir = directory / PICTURES
    pictures_dir.mkdir(parents=True, exist_ok=True)
    for old in pictures_dir.glob("*.png"):
        old.unlink()
    why = cannot_render()
    for i, r in enumerate(run.results):
        r.pictures = []
        if why is not None:
            r.warnings.append(warning("W-WND-004", f"No pictures: {why}."))
            continue
        factors = None if design_pressures is None else design_pressures[i]
        progress(f"{r.load_case}: pictures")
        try:
            r.pictures = direction_pictures(
                r.case,
                pictures_dir,
                picture_prefix(r.load_case),
                r.model_direction,
                run.north,
                r.load_case,
                pressure_factors=factors if factors is not None else run.factor,
            )
        except (FileNotFoundError, ValueError) as error:
            r.warnings.append(warning("W-WND-004", f"No pictures: {error}."))
    path = directory / "report.md"
    path.write_text(report_text(run))
    (directory / "wind.json").write_text(
        json.dumps(results_json(run, path), indent=2) + "\n"
    )
    return path
