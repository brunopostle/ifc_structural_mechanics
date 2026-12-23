"""Wind load cases from CFD, one per direction, into a copy of an IFC file.

``wind_load_cases()`` is what ``ifc-analysis wind`` does. For each direction
it writes an OpenFOAM case into a directory of its own (``wind/case.py``),
runs it (``wind/backends.py``), checks that it converged, shares the
pressures out among the members (``wind/mapping.py``) and writes a WIND_W load
case into the copy, which is written when every direction has its loads.
The input file is never changed. A case directory that
holds a finished run of the same geometry and settings is used again without
running it. See ``docs/design/wind.md``.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np

from ..utils.error_handling import WindLoadError
from .backends import Backend, check_convergence, completed
from .case import (
    WindSettings,
    case_record,
    model_direction,
    read_record,
    true_north,
    write_case,
)

logger = logging.getLogger(__name__)

DEFAULT_BIN_M = 0.5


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
    """

    bearing: float
    model_direction: float
    case: Path
    load_case: str
    total_force: List[float]
    converged: float
    reused: bool
    warnings: List[Dict[str, Any]] = field(default_factory=list)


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
    from .geometry import cfd_surfaces
    from .mapping import cfd_force, read_case, turned_back, wind_loads, write_load_case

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
    model = Extractor(ifc).extract_model(analysis_model=chosen.GlobalId)
    # The copy is written once every direction has its loads
    out = open_ifc(str(source))
    out_model = out.by_guid(chosen.GlobalId)

    results = []
    for bearing in bearings:
        direction = model_direction(bearing, north)
        name = load_case_name(bearing)
        case = _case_directory(work_dir, chosen.Name or chosen.GlobalId, bearing)
        surfaces = cfd_surfaces(model, direction)
        wanted = case_record(
            surfaces, settings, bearing, direction, source.name, chosen.GlobalId
        )
        reused = completed(case) and read_record(case) == wanted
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
        loads = wind_loads(
            members,
            faces,
            wanted["surface_cell"],
            bin_size=bin_size,
            factor=factor,
            cfd_total=cfd_force(case),
            surface=np.concatenate([s.triangles for s in surfaces]),
        )
        write_load_case(
            out,
            out_model,
            loads,
            name=name,
            direction=direction,
            factor=factor,
            bin_size=bin_size,
            description=(
                f"Wind from {bearing:g} degrees (clockwise from true north): mean "
                f"CFD pressures for {settings.speed:g} m/s at "
                f"{settings.reference_height:g} m, z0 {settings.roughness:g} m, "
                f"times {factor:g}"
            ),
            bearing=bearing,
        )
        results.append(
            DirectionResult(
                bearing=float(bearing),
                model_direction=direction,
                case=case,
                load_case=name,
                total_force=[
                    float(v) for v in turned_back(loads.total_force, direction)
                ],
                converged=moved,
                reused=reused,
                warnings=loads.warnings,
            )
        )
    out.write(str(target))
    return results
