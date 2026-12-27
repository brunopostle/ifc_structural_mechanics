"""Wind load cases from CFD, one per direction, into a copy of an IFC file.

``wind_load_cases()`` is what ``ifc-analysis wind`` does. For each direction
it writes an OpenFOAM case into a directory of its own (``wind/case.py``),
runs it (``wind/backends.py``), checks that it converged, shares the
pressures out among the members (``wind/mapping.py``) and writes a WIND_W load
case into the copy, which is written when every direction has its loads.
Before the copy takes its name it is read back the way an analysis reads it
(``ifc/load_totals.py``), and each load case's force and moment are compared
with the CFD's own (``check_written()``, ``E-WND-014``); ``analyze`` then
compares the file with what the solver is given (``W-LOD-014``).
The input file is never changed. A case directory that
holds a finished run of the same geometry and settings is used again without
running it, whatever the number of processes it ran on. With ``mesh_check``
the direction of the largest force is run again on surface cells half the
size, and a force that moves by more than ``MESH_CHANGE_LIMIT`` is
``W-WND-006``. A modal analysis before the CFD says whether the building is
flexible along each direction (``wind/dynamics.py``, ``W-WND-007``). With
a design code, internal pressure load cases go on the envelope
(``wind/internal.py``). With ``uniform`` each member's wind force is one
constant planar force over it (``mapping.uniform_loads()``), and how far
that moves the moment is ``W-WND-011``. See ``docs/design/wind.md``.
"""

import logging
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..utils.error_handling import WindLoadError
from ..utils.messages import warning
from .backends import Backend, check_convergence, completed
from .case import (
    DEFAULT_ROUGHNESS,
    WindSettings,
    case_record,
    model_direction,
    plan_width,
    read_record,
    same_case,
    same_members,
    site_locations,
    true_north,
    write_case,
)

logger = logging.getLogger(__name__)

DEFAULT_BIN_M = 0.5
# The file's force may differ from the CFD's by this fraction of its largest
# component (as the faces from the CFD force, E-WND-004)
FORCE_TOLERANCE = 1e-3
# and its moment by the largest force times this fraction of the bin size:
# a bin's force is at the centroid of the area that carried it, which moves
# it less than half a bin. Measured on harbor-house: 0.004 m in 0.5 m bins
MOMENT_ARM_TOLERANCE = 0.5
# The mesh check (--mesh-check): the governing direction's CFD force may
# change by this fraction of itself when the surface cells are halved once
# more before it is W-WND-006. Proposed, not measured; openfoam-wind found
# +12% between 0.42 m and 0.21 m cells on UWO
MESH_CHANGE_LIMIT = 0.05


@dataclass
class DirectionResult:
    """What one direction gave.

    Attributes:
        bearing: The way the wind comes from, clockwise from true north.
        model_direction: The way it blows, anticlockwise from the model's +x.
        case: The case directory.
        load_case: The load case's Name.
        total_force: The wind force on the building in the model's axes,
            newtons, times the factor.
        converged: How far the force moved over the last iterations, as a
            fraction of its final value.
        reused: Whether the case had been run before.
        warnings: Coded warnings of the load mapping.
        total_moment: The CFD's moment about the model's origin, newton
            metres, times the factor; None when the case has none.
        ifc_force: The load case's force as the written file states it.
        ifc_moment: Its moment about the origin, as the file states it.
        design: What the design code gave, when the file names one.
        record: The CFD case's ``wind_case.json``.
        roughness: The z0 of the CFD's inlet, metres.
        pictures: The report's pictures of this direction (``Picture``).
        mesh_check: This direction run again on finer cells (``MeshCheck``),
            when it was the one checked.
        along_wind: The building's natural frequency along this wind
            (``dynamics.AlongWind``).
        uniform: The loads as written, a uniform pressure on each member
            (``mapping.UniformLoads``), when they are not the binned ones.
    """

    bearing: float
    model_direction: float
    case: Path
    load_case: str
    total_force: List[float]
    converged: float
    reused: bool
    warnings: List[Dict[str, Any]] = field(default_factory=list)
    total_moment: Optional[List[float]] = None
    ifc_force: Optional[List[float]] = None
    ifc_moment: Optional[List[float]] = None
    design: Optional[Any] = None
    record: Optional[Dict[str, Any]] = None
    roughness: Optional[float] = None
    pictures: List[Any] = field(default_factory=list)
    mesh_check: Optional["MeshCheck"] = None
    along_wind: Optional[Any] = None
    uniform: Optional[Any] = None


@dataclass
class MeshCheck:
    """The governing direction's CFD run again with its surface cells halved.

    Attributes:
        bearing: The direction checked, the one of the largest wind force.
        load_case: Its load case's Name.
        case: The finer case's directory.
        refine: The finer case's ``WindSettings.refine``.
        surface_cell: The surface cells of the direction's case, metres.
        finer_surface_cell: Those of the finer case.
        force: The mean CFD pressure force of the direction's case, newtons,
            in the model's axes, with no factor.
        finer_force: That of the finer case.
        change: How far the force moved, as a fraction of ``force``.
        converged: How far the finer case's force moved at the end.
        reused: Whether the finer case had been run before.
    """

    bearing: float
    load_case: str
    case: Path
    refine: int
    surface_cell: float
    finer_surface_cell: float
    force: List[float]
    finer_force: List[float]
    change: float
    converged: float
    reused: bool


def report_directory(output: str, report: Optional[str] = None) -> Path:
    """Where the report of a run goes: the output's name with ``_report``."""
    if report:
        return Path(report)
    target = Path(output).resolve()
    return target.with_name(target.stem + "_report")


def directions_from_file(ifc: Any, analysis_model: Any) -> List[float]:
    """``BBIM_Wind.Directions`` of the analysis model, else of the site.

    The value is a list of bearings, degrees clockwise from true north, or a
    text of them separated by commas. An empty list when neither has it.

    Raises:
        WindLoadError: ``E-WND-010`` for a value that is not bearings.
    """
    import ifcopenshell.util.element

    holders = [analysis_model] + list(ifc.by_type("IfcSite"))
    for holder in holders:
        pset = ifcopenshell.util.element.get_pset(holder, "BBIM_Wind") or {}
        value = pset.get("Directions")
        if value is None:
            continue
        items = value.split(",") if isinstance(value, str) else list(value)
        try:
            return [float(v) % 360.0 for v in items if str(v).strip()]
        except ValueError as error:
            raise WindLoadError(
                f"BBIM_Wind.Directions of {holder.is_a()} {holder.GlobalId} is "
                f"{value!r}: it must be bearings in degrees, clockwise from "
                "true north.",
                code="E-WND-010",
                ifc_guids=[holder.GlobalId],
            ) from error
    return []


def load_case_name(bearing: float) -> str:
    """``Wind 090`` for wind from 90 degrees."""
    return f"Wind {bearing:03.0f}" if bearing == round(bearing) else f"Wind {bearing:g}"


def _case_directory(work: Path, model_name: str, bearing: float) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in model_name)
    return work / f"{safe or 'model'}_{load_case_name(bearing)[5:].replace('.', '_')}"


def check_written(
    path: Path,
    analysis_model: str,
    results: Sequence[DirectionResult],
    case_ids: Sequence[str],
    bin_size: float,
    internal: Optional[Any] = None,
) -> None:
    """Read the written file back and compare each load case with the CFD.

    The file is read as an analysis reads it, and each wind load case's force
    and moment about the origin are worked out from its actions by
    ``load_case_totals()``, a route apart from the writer. They are set on
    each result.

    Args:
        path: The written file.
        analysis_model: Its analysis model's GlobalId.
        results: Each direction's result, with the CFD's force and moment.
        case_ids: Each direction's load case GlobalId, in the same order.
        bin_size: The bin size the loads were written with, metres.
        internal: The internal pressure load cases (``InternalPressure``),
            whose loads are uniform: their force and moment must agree to
            ``FORCE_TOLERANCE`` of the pressure times the envelope's area
            (and its distance from the origin).

    Raises:
        WindLoadError: ``E-WND-014`` for a load case whose force or moment
            differs from the CFD's, or that the file does not let be counted.
    """
    from ..ifc.extractor import Extractor
    from ..ifc.reading import open_ifc

    ifc = open_ifc(str(path))
    model = Extractor(ifc).extract_model(analysis_model=analysis_model)
    totals = getattr(model, "ifc_load_totals", None) or {}

    def counted(name: str, guid: str) -> Dict[str, Any]:
        total = totals.get(guid)
        if total is None or total.get("not_counted"):
            why = "is not one" if total is None else "has actions that cannot be"
            raise WindLoadError(
                f"Load case {name} of the written file {why} counted "
                "as an analysis counts them.",
                code="E-WND-014",
                ifc_guids=[guid],
            )
        return total

    for item in [] if internal is None else internal.cases:
        total = counted(item.load_case, item.guid)
        force = np.asarray(total["force_N"], dtype=float)
        moment = np.asarray(total["moment_Nm"], dtype=float)
        item.ifc_force = [float(v) for v in force]
        item.ifc_moment = [float(v) for v in moment]
        scale = abs(item.pressure) * sum(m.area for m in internal.members)
        reach = max(float(np.linalg.norm(m.centroid)) for m in internal.members)
        if float(np.abs(force - item.force).max()) > FORCE_TOLERANCE * scale or float(
            np.abs(moment - item.moment).max()
        ) > FORCE_TOLERANCE * scale * max(reach, 1.0):
            raise WindLoadError(
                f"Load case {item.load_case} of the written file adds up to "
                f"{np.round(force, 1).tolist()} N and "
                f"{np.round(moment).tolist()} Nm about the origin, but its "
                f"pressure on the envelope gives {np.round(item.force, 1).tolist()} "
                f"N and {np.round(item.moment).tolist()} Nm.",
                code="E-WND-014",
                ifc_guids=[item.guid],
            )
    for result, guid in zip(results, case_ids):
        total = counted(result.load_case, guid)
        force = np.asarray(total["force_N"], dtype=float)
        moment = np.asarray(total["moment_Nm"], dtype=float)
        result.ifc_force = [float(v) for v in force]
        result.ifc_moment = [float(v) for v in moment]
        wanted = np.asarray(result.total_force, dtype=float)
        largest = max(float(np.abs(wanted).max()), 1e-9)
        if float(np.abs(force - wanted).max()) > FORCE_TOLERANCE * largest:
            raise WindLoadError(
                f"Load case {result.load_case} of the written file adds up to "
                f"{np.round(force, 1).tolist()} N, but the CFD force is "
                f"{np.round(wanted, 1).tolist()} N.",
                code="E-WND-014",
                ifc_guids=[guid],
            )
        if result.uniform is not None:
            # Uniform loads: their own moment, to the force tolerance
            wanted = np.asarray(result.uniform.moment, dtype=float)
            allowed = FORCE_TOLERANCE * largest * max(result.uniform.reach, 1.0)
            if float(np.abs(moment - wanted).max()) > allowed:
                raise WindLoadError(
                    f"Load case {result.load_case} of the written file has a "
                    f"moment of {np.round(moment).tolist()} Nm about the origin, "
                    f"but its uniform loads give {np.round(wanted).tolist()} Nm.",
                    code="E-WND-014",
                    ifc_guids=[guid],
                )
            continue
        if result.total_moment is None:
            continue
        wanted = np.asarray(result.total_moment, dtype=float)
        allowed = MOMENT_ARM_TOLERANCE * bin_size * largest
        if float(np.abs(moment - wanted).max()) > allowed:
            raise WindLoadError(
                f"Load case {result.load_case} of the written file has a moment "
                f"of {np.round(moment).tolist()} Nm about the origin, but the "
                f"CFD's is {np.round(wanted).tolist()} Nm: the loads are not "
                "where the pressures were.",
                code="E-WND-014",
                ifc_guids=[guid],
            )


def _uniform_moment(
    name: str, uniform: Any, reference: Optional[Sequence[float]], guid: str
) -> Dict[str, Any]:
    """``W-WND-011``: how far uniform loads move a load case's moment."""
    wanted = np.asarray(
        uniform.binned_moment if reference is None else reference, dtype=float
    )
    shift = uniform.moment - wanted
    size = float(np.linalg.norm(wanted))
    largest = [m for m in uniform.largest_own_moments() if m.own_moment > 0]
    own = (
        "; the members whose own moment about their centroid it leaves out most "
        "are "
        + ", ".join(f"{m.ifc_guid} ({m.own_moment / 1000.0:.3g} kNm)" for m in largest)
        if largest
        else ""
    )
    return warning(
        "W-WND-011",
        f"The loads of {name} are a uniform pressure on each member: their "
        f"moment about the origin differs from the CFD's by "
        f"{np.round(shift / 1000.0, 2).tolist()} kNm"
        + (f" ({np.linalg.norm(shift) / size:.1%} of it)" if size > 0 else "")
        + own
        + ".",
        ifc_guids=[guid] + [m.ifc_guid for m in largest],
    )


def _flexible(building: Any, site: Any, annex: Any, guid: str) -> List[Dict[str, Any]]:
    """``W-WND-007`` for a flexible building, ``W-WND-008`` for n1 not found."""
    from .dynamics import FLEXIBLE_HZ, MODES, SWAY_MASS_FRACTION

    if building.flexible is None:
        return [
            warning(
                "W-WND-008",
                "Whether the building is flexible is not known: none of the "
                f"first {MODES} modes (up to {building.above:.3g} Hz) moves "
                f"{SWAY_MASS_FRACTION:.0%} of the mass sideways.",
                ifc_guids=[guid],
            )
        ]
    if not building.flexible:
        return []
    code = None if site is None else site.code
    if code is not None and code.startswith("ASCE"):
        asks = (
            f"ASCE 7-22 26.11.5 asks for the gust effect factor Gf of a flexible "
            f"building in place of G {annex.gust_factor(site):g}"
        )
    elif code is not None:
        asks = (
            "EN 1991-1-4 6.3 asks for the structural factor cs cd by Annex B or "
            "C (in the UK, by the National Annex) in place of 1, with n1 along "
            "each wind (the report's Checks)"
        )
    else:
        asks = (
            "EN 1991-1-4 6.3 (cs cd) and ASCE 7-22 26.11.5 (Gf) ask for its "
            "dynamic response"
        )
    return [
        warning(
            "W-WND-007",
            f"The building's natural frequency is {building.frequency:.3g} Hz "
            f"(mode {building.mode}, {building.mass_fraction:.0%} of the mass "
            f"sideways), under {FLEXIBLE_HZ:g} Hz: {asks}. The loads are static.",
            ifc_guids=[guid],
        )
    ]


def _check_mesh(
    result: DirectionResult,
    made_from: Dict[str, Any],
    backend: Backend,
    source: str,
    analysis_model: str,
    progress: Callable[[str], None],
) -> MeshCheck:
    """Run a direction's case again one refinement level finer.

    The finer case goes beside the direction's, with ``_refine<N>`` after its
    name, and is used again when it has run with the same settings.

    Raises:
        WindLoadError: The errors of running and reading a case.
    """
    from .mapping import cfd_force, read_case, turned_back

    settings = replace(made_from["settings"], refine=made_from["settings"].refine + 1)
    surfaces = made_from["surfaces"]
    case = result.case.with_name(f"{result.case.name}_refine{settings.refine}")
    wanted = case_record(
        surfaces,
        settings,
        result.bearing,
        result.model_direction,
        source,
        analysis_model,
    )
    reused = (
        completed(case)
        and same_case(read_record(case), wanted)
        and same_members(case, surfaces)
    )
    if reused:
        progress(
            f"Mesh check of {result.load_case}: the case in {case} has run already"
        )
    else:
        progress(
            f"Mesh check of {result.load_case}: surface cells halved, case {case}, "
            f"{settings.processes} processes ({backend.name})"
        )
        write_case(
            case,
            surfaces,
            settings,
            result.bearing,
            result.model_direction,
            source,
            analysis_model,
        )
        backend.run(case)
    moved = check_convergence(case)
    finer = cfd_force(case)
    if finer is None:
        finer = read_case(case)[1].forces.sum(0)
    force = np.asarray(made_from["force"], dtype=float)
    change = float(np.linalg.norm(finer - force) / max(np.linalg.norm(force), 1e-9))
    return MeshCheck(
        bearing=result.bearing,
        load_case=result.load_case,
        case=case,
        refine=settings.refine,
        surface_cell=float((result.record or {})["surface_cell"]),
        finer_surface_cell=float(wanted["surface_cell"]),
        force=[float(v) for v in turned_back(force, result.model_direction)],
        finer_force=[float(v) for v in turned_back(finer, result.model_direction)],
        change=change,
        converged=moved,
        reused=reused,
    )


def _left_from_earlier_runs(analysis_model: Any, written: Sequence[str]) -> list:
    """``W-WND-012``: CFD load cases of an earlier run this run did not replace.

    A rerun replaces the load case of each direction it runs again and leaves
    the others as they were, as combinations may use them; they may no
    longer match the model or the site.
    """
    from .mapping import wind_load_cases_of

    left = [
        (case, pset)
        for case, pset in wind_load_cases_of(analysis_model)
        if pset.get("Source") == "CFD" and case.GlobalId not in written
    ]
    if not left:
        return []
    combined = [
        case.Name
        for case, _ in left
        if any(
            rel.is_a("IfcRelAssignsToGroup")
            and rel.RelatingGroup.is_a("IfcStructuralLoadGroup")
            for rel in case.HasAssignments or []
        )
    ]
    names = ", ".join(
        f"{case.Name} ({pset.get('Tool') or 'an earlier run'})" for case, pset in left
    )
    return [
        warning(
            "W-WND-012",
            f"{len(left)} wind load cases from an earlier run were not run again "
            f"and are kept as they were: {names}"
            + (f"; in load combinations: {', '.join(combined)}" if combined else "")
            + ". Run their directions again, or remove them.",
            ifc_guids=[case.GlobalId for case, _ in left],
        )
    ]


def wind_load_cases(
    ifc_path: str,
    output: str,
    backend: Backend,
    work: Optional[str] = None,
    bearings: Optional[Sequence[float]] = None,
    analysis_model: Optional[str] = None,
    settings: Optional[WindSettings] = None,
    factor: float = 1.0,
    bin_size: float = DEFAULT_BIN_M,
    progress: Callable[[str], None] = logger.info,
    report: Optional[str] = None,
    mesh_check: bool = False,
    uniform: bool = False,
) -> List[DirectionResult]:
    """Run the CFD for each direction and write the load cases into a copy.

    Args:
        ifc_path: The IFC file; it is not changed.
        output: The copy to write, which must not be ``ifc_path``.
        backend: How OpenFOAM is run (``find_backend()``).
        work: Where the case directories go; the output's name with ``_cfd``
            when None.
        bearings: The directions the wind comes from, degrees clockwise from
            true north; ``BBIM_Wind.Directions`` when None.
        analysis_model: Its GlobalId or Name, when the file has several.
        settings: The wind and the solver.
        factor: Multiplies every force.
        bin_size: The largest side of the load bins, metres.
        progress: Told what is being done.
        report: The report's directory (``report.md``, ``wind.json``,
            ``pictures/``); the output's name with ``_report`` when None.
        mesh_check: Run the direction of the largest force again with its
            surface cells halved once more, and warn (``W-WND-006``) when
            the CFD force moves by more than ``MESH_CHANGE_LIMIT``.
        uniform: Write each member's force as one constant planar force over
            its face less its openings, in place of the binned point loads;
            how far the moment moves is ``W-WND-011``.

    Returns:
        A ``DirectionResult`` per direction.

    Raises:
        WindLoadError: ``E-WND-010`` with no directions, and the errors of
            each stage.
        ModelExtractionError: For a file the extractor cannot read.
    """
    from ..ifc.analysis_models import choose_analysis_model
    from ..ifc.extractor import Extractor
    from ..ifc.reading import open_ifc
    from .codes import (
        annex_for,
        describe,
        design_factors,
        outside_calibration,
        read_site,
    )
    from .dynamics import along_wind, fundamental, modal_analysis
    from .geometry import cfd_surfaces, on_the_ground
    from .internal import internal_pressure, no_code, write_internal_cases
    from .mapping import (
        cfd_force,
        cfd_moment,
        read_case,
        turned_back,
        uniform_loads,
        wind_loads,
        write_load_case,
    )

    source, target = Path(ifc_path).resolve(), Path(output).resolve()
    if source == target:
        raise WindLoadError(
            "The wind loads are written into a copy: give an output file other "
            "than the input.",
            code="E-WND-013",
        )
    settings = settings or WindSettings()
    work_dir = Path(work) if work else target.with_name(target.stem + "_cfd")

    ifc = open_ifc(str(source))
    models = list(ifc.by_type("IfcStructuralAnalysisModel"))
    if not models:
        raise WindLoadError(
            "The file has no IfcStructuralAnalysisModel for the wind load cases.",
            code="E-WND-001",
        )
    chosen = choose_analysis_model(models, analysis_model)
    if bearings is None:
        bearings = directions_from_file(ifc, chosen)
    if not bearings:
        raise WindLoadError(
            "No wind directions: give BBIM_Wind.Directions on the analysis "
            "model or the site (bearings the wind comes from, degrees clockwise "
            "from true north), or --direction.",
            code="E-WND-010",
            ifc_guids=[chosen.GlobalId],
        )
    north = true_north(ifc)
    site = read_site(ifc, chosen)
    annex = annex_for(site) if site is not None else None
    given = settings
    model = Extractor(ifc).extract_model(analysis_model=chosen.GlobalId)
    if site is not None:
        # The CFD's ground, as in the design factors below; z is the same in
        # every direction
        everything = np.concatenate(
            [x.triangles.reshape(-1, 3) for x in cfd_surfaces(model, 0.0)]
        )
        ground = min(float(everything[:, 2].min()), 0.0)
        site = site.with_ground(ground)
        for line in describe(site):
            progress(line)
    grounded = [m.ifc_guid or m.id for m in on_the_ground(model)]
    # The building against those the peak factor was calibrated on, the same
    # in every direction (H and the narrowest width as case.domain_for())
    calibration = []
    if annex is not None:
        height = max(float(everything[:, 2].max()) - ground, 1.0)
        why = outside_calibration(
            height, plan_width(everything, height), annex.peak_factor
        )
        if why:
            calibration.append(warning("W-WND-005", why, ifc_guids=[chosen.GlobalId]))
    # Whether the building is flexible, before the CFD's long runs
    progress("Modal analysis: the natural frequencies of the building")
    modes = modal_analysis(
        str(source), chosen.GlobalId, report_directory(output, report) / "modal"
    )
    modal_failure = None
    if isinstance(modes, str):
        # The wind loads do not depend on it: say so, and go on
        modal_failure, modes = modes, None
        progress(f"No natural frequencies: {modal_failure}")
        flexible = [
            warning(
                "W-WND-008",
                f"Whether the building is flexible is not known: {modal_failure}.",
                ifc_guids=[chosen.GlobalId],
            )
        ]
    else:
        flexible = _flexible(fundamental(modes), site, annex, chosen.GlobalId)
    # The copy is written once every direction has its loads
    out = open_ifc(str(source))
    out_model = out.by_guid(chosen.GlobalId)

    results = []
    case_ids = []
    # Each direction's factor from mean CFD pressure to design pressure, for
    # the report's picture of the design pressures
    design_pressures: List[Any] = []
    # What each direction's case was made from, for the mesh check
    made_from: List[Dict[str, Any]] = []
    # Each member's CFD face area with the air on its +z and -z sides, over
    # the directions, and the first case's members, for the envelope
    sides: Dict[str, np.ndarray] = {}
    envelope_from: Optional[Tuple[Dict[str, Any], float]] = None
    for bearing in bearings:
        direction = model_direction(bearing, north)
        if given.roughness is None:
            # The CFD's inlet profile is the site's terrain upwind
            settings = replace(
                given,
                roughness=(
                    annex.roughness_length(site, bearing)
                    if annex
                    else DEFAULT_ROUGHNESS
                ),
            )
        name = load_case_name(bearing)
        sway = None if modes is None else along_wind(modes, direction)
        case = _case_directory(work_dir, chosen.Name or chosen.GlobalId, bearing)
        surfaces = cfd_surfaces(model, direction)
        wanted = case_record(
            surfaces, settings, bearing, direction, source.name, chosen.GlobalId
        )
        reused = (
            completed(case)
            and same_case(read_record(case), wanted)
            and same_members(case, surfaces)
        )
        if reused:
            progress(f"{name}: the case in {case} has run already")
        else:
            progress(
                f"{name}: wind blowing {direction:g} degrees from the model's +x, "
                f"case {case}, {settings.processes} processes ({backend.name})"
            )
            write_case(
                case,
                surfaces,
                settings,
                bearing,
                direction,
                source.name,
                chosen.GlobalId,
            )
            backend.run(case)
        moved = check_convergence(case)
        members, faces = read_case(case)
        cfd_total = cfd_force(case)
        made_from.append(
            {
                "settings": settings,
                "surfaces": surfaces,
                "force": faces.forces.sum(0) if cfd_total is None else cfd_total,
            }
        )
        moment = cfd_moment(case)
        design = None
        if annex is not None:
            points = np.concatenate([s.triangles.reshape(-1, 3) for s in surfaces])
            design = design_factors(
                annex,
                site,
                bearing,
                faces.centres,
                faces.forces,
                faces.normals,
                ground=min(float(points[:, 2].min()), 0.0),
                height=float(wanted["height"]),
                width=float(np.ptp(points[:, 1])),
                strip=bin_size,
                speed=settings.speed,
                reference_height=settings.reference_height,
                z0=settings.roughness,
            )
        loads = wind_loads(
            members,
            faces,
            wanted["surface_cell"],
            bin_size=bin_size,
            factor=factor,
            cfd_total=cfd_total,
            surface=np.concatenate([s.triangles for s in surfaces]),
            face_factors=None if design is None else design.factors,
        )
        for guid, on in loads.sides.items():
            sides[guid] = sides.get(guid, np.zeros(2)) + np.asarray(on)
        if envelope_from is None:
            envelope_from = (members, direction)
        if design is None:
            what = (
                f"mean CFD pressures for {settings.speed:g} m/s at "
                f"{settings.reference_height:g} m, z0 {settings.roughness:g} m, "
                f"times {factor:g}"
            )
        else:
            extra = annex.pressure_factor(site)
            what = (
                f"{site.code}: {annex.peak_factor:g}"
                + ("" if extra == 1 else f" x {extra:.4g}")
                + f" x CFD Cp x {annex.pressure_symbol}(ze), "
                f"{annex.velocity_symbol} {design.basic_velocity:.3g} m/s, "
                f"{annex.pressure_symbol}(h) "
                f"{design.peak_pressure_at_height:.4g} Pa"
                + ("" if factor == 1 else f", times {factor:g}")
            )
        as_uniform = uniform_loads(loads, members, direction) if uniform else None
        if as_uniform is not None:
            what += "; uniform on each member"
        load_case = write_load_case(
            out,
            out_model,
            loads,
            name=name,
            direction=direction,
            factor=factor,
            bin_size=bin_size,
            description=(
                f"Wind from {bearing:g} degrees (clockwise from true north): {what}"
            ),
            bearing=bearing,
            code=None if site is None else site.code,
            peak_factor=None if annex is None else annex.peak_factor,
            uniform=as_uniform,
        )
        case_ids.append(load_case.GlobalId)
        # The CFD's own force and moment where it has them (the faces add up
        # to them); a code's design pressures are the faces' times factors
        if design is not None:
            force = loads.total_force
            moment = (
                np.cross(faces.centres, faces.forces) * design.factors[:, None]
            ).sum(0)
        elif cfd_total is not None:
            force = cfd_total * factor
        else:
            force = loads.total_force
        total_moment = (
            None
            if moment is None
            else [float(v) for v in turned_back(moment * factor, direction)]
        )
        results.append(
            DirectionResult(
                bearing=float(bearing),
                model_direction=direction,
                case=case,
                load_case=name,
                total_force=[float(v) for v in turned_back(force, direction)],
                converged=moved,
                reused=reused,
                warnings=(
                    [
                        warning(
                            "W-WND-003",
                            f"{len(grounded)} surfaces lie on the ground, so they "
                            f"are left out of the CFD and get no wind load: "
                            f"{', '.join(grounded[:5])}",
                            ifc_guids=grounded,
                        )
                    ]
                    if grounded
                    else []
                )
                + calibration
                + flexible
                + ([] if modes is None else modes.warnings)
                + loads.warnings
                + (
                    []
                    if as_uniform is None
                    else [
                        _uniform_moment(name, as_uniform, total_moment, chosen.GlobalId)
                    ]
                ),
                total_moment=total_moment,
                design=design,
                record=wanted,
                roughness=settings.roughness,
                along_wind=sway,
                uniform=as_uniform,
            )
        )
        design_pressures.append(factor if design is None else design.factors * factor)
    if mesh_check:
        governing = max(
            range(len(results)),
            key=lambda i: float(np.linalg.norm(results[i].total_force)),
        )
        checked = _check_mesh(
            results[governing],
            made_from[governing],
            backend,
            source.name,
            chosen.GlobalId,
            progress,
        )
        results[governing].mesh_check = checked
        if checked.change > MESH_CHANGE_LIMIT:
            results[governing].warnings.append(
                warning(
                    "W-WND-006",
                    f"The CFD force of {checked.load_case} moved by "
                    f"{checked.change:.1%} when its surface cells were halved "
                    f"({checked.surface_cell:.3g} m to "
                    f"{checked.finer_surface_cell:.3g} m), more than "
                    f"{MESH_CHANGE_LIMIT:.0%}: the loads depend on the mesh.",
                    ifc_guids=[chosen.GlobalId],
                )
            )
    # Internal pressure, from the code's velocity pressure at h
    internal = None
    run_warnings = _left_from_earlier_runs(out_model, case_ids)
    if annex is None:
        run_warnings.append(no_code(chosen.GlobalId))
    else:
        internal = internal_pressure(
            annex,
            site,
            [(r.bearing, r.design.peak_pressure_at_height) for r in results],
            envelope_from[0],
            envelope_from[1],
            {guid: (float(on[0]), float(on[1])) for guid, on in sides.items()},
            factor,
            chosen.GlobalId,
        )
        run_warnings += internal.warnings
    write_internal_cases(out, out_model, internal, None if site is None else site.code)
    # Written under another name until it is checked, so a file that fails
    # the check is never taken for the output
    partial = target.with_name(target.stem + ".partial" + target.suffix)
    out.write(str(partial))
    try:
        check_written(partial, chosen.GlobalId, results, case_ids, bin_size, internal)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    os.replace(partial, target)

    from .report import WindRun, write_report

    run = WindRun(
        source=source,
        output=target,
        analysis_model=chosen.Name or chosen.GlobalId,
        analysis_model_guid=chosen.GlobalId,
        backend=backend.name,
        settings=given,
        factor=factor,
        bin_size=bin_size,
        north=north,
        code=None if site is None else site.code,
        peak_factor=None if annex is None else annex.peak_factor,
        peak_factor_basis=None if annex is None else annex.peak_factor_basis,
        pressure_factor=1.0 if annex is None else annex.pressure_factor(site),
        velocity_symbol="vb" if annex is None else annex.velocity_symbol,
        pressure_symbol="qp" if annex is None else annex.pressure_symbol,
        site=[] if site is None else describe(site),
        locations=site_locations(ifc),
        results=results,
        modes=modes,
        modal_failure=modal_failure,
        internal=internal,
        warnings=run_warnings,
    )
    path = write_report(
        report_directory(output, report), run, design_pressures, progress
    )
    progress(f"The report is {path}")
    return results
