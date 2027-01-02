"""
Command-line interface for IFC Structural Mechanics.

This module provides the CLI: analysis of an IFC file, with boundary condition
and load handling for structural analysis of IFC files.
"""

import json
import logging
import os
import sys
from typing import Dict, List, Optional, Tuple

import click

from ifc_structural_mechanics.api.structural_analysis import (
    analysis_models,
    analyze_each_model,
    analyze_ifc,
    extraction_error_entries,
)
from ifc_structural_mechanics.utils.error_handling import (
    AnalysisError,
    MeshingError,
    ModelExtractionError,
    StructuralAnalysisError,
)
from ifc_structural_mechanics.utils.temp_dir import set_keep_temp_files

# Configure logger
logger = logging.getLogger(__name__)


@click.group()
@click.version_option()
def cli():
    """IFC Structural Analysis - Command Line Interface.

    Run structural analysis on IFC building models with improved boundary condition
    and load handling.

    Examples:
        ifc-analysis analyze path/to/model.ifc --output ./results

        ifc-analysis analyze path/to/model.ifc --output ./results --mesh-size 0.2

        ifc-analysis plot ./results --field Mf1 --reactions

        ifc-analysis check path/to/model.ifc
    """
    pass


@cli.command()
@click.argument(
    "ifc_file",
    type=click.Path(exists=True, file_okay=True, dir_okay=False, readable=True),
)
@click.option(
    "--output",
    "-o",
    "output_dir",
    type=click.Path(file_okay=False, dir_okay=True, writable=True),
    help="Directory for analysis output files",
    required=True,
)
@click.option(
    "--analysis-type",
    "-t",
    type=click.Choice(["linear_static", "linear_buckling", "modal"]),
    default="linear_static",
    show_default=True,
    help="Type of structural analysis to perform",
)
@click.option(
    "--mesh-size",
    "-m",
    type=float,
    default=None,
    help="Size of the mesh elements (in meters). Default: the analysis "
    "model's BBIM_Meshing.MeshSize, else 1",
)
@click.option(
    "--mesh-size-at",
    "local_mesh_sizes",
    multiple=True,
    callback=lambda ctx, param, value: _parse_local_mesh_sizes(value),
    metavar="GLOBALID:SIZE",
    help="A finer element size (in meters) at the structural member or "
    "connection with this GlobalId, growing to --mesh-size around it, and "
    "instead of one the file gives it (BBIM_Meshing). Repeatable",
)
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose output")
@click.option("--json-output", "-j", is_flag=True, help="Output results in JSON format")
@click.option(
    "--map-entities/--no-map-entities",
    default=True,
    show_default=True,
    help="Map errors back to original IFC entities",
)
@click.option(
    "--gravity",
    is_flag=True,
    default=False,
    help=(
        "Add self-weight as a load case of its own, Gravity. For files with no "
        "load case: a load case that includes self-weight has it without this"
    ),
)
@click.option(
    "--timeout",
    type=int,
    default=0,
    show_default=True,
    help="CalculiX solver timeout in seconds (0 = no limit)",
)
@click.option(
    "--element-order",
    type=click.Choice(["1", "2"]),
    default=None,
    help="2 = quadratic elements (B32R, S6); 1 = linear (B31, S3), which is "
    "faster but needs a much finer mesh for shells. Default: the analysis "
    "model's BBIM_Meshing.ElementOrder, else 2",
)
@click.option(
    "--strict-connections",
    is_flag=True,
    default=False,
    help="Analyse only the connections in the IFC file. By default a beam or "
    "column lying in a slab or wall is also tied to it along its length",
)
@click.option(
    "--open-sections",
    type=click.Choice(["equivalent", "user-element"]),
    default="equivalent",
    show_default=True,
    help="How sections other than solid rectangles are analysed: as a "
    "rectangle of the same axial, bending and shear stiffness, or with "
    "CalculiX U1 elements, which stock CalculiX cannot mix with other beams "
    "or shells",
)
@click.option(
    "--modes",
    "num_modes",
    type=click.IntRange(min=1),
    default=10,
    show_default=True,
    help="How many modes a modal analysis finds, lowest frequency first, or a "
    "buckling analysis for each set of loads, lowest factor first; also for "
    "the earthquakes of the file",
)
@click.option(
    "--mass-from",
    "mass_from",
    multiple=True,
    callback=lambda ctx, param, value: _parse_mass_from(value),
    metavar="NAME[:FACTOR]",
    help="In a modal analysis, or for the earthquakes of the file, take this "
    "load case's weight as mass as well "
    "as the members', times FACTOR (default 1), for example 'Finishes' or "
    "'Live:0.3' (repeatable)",
)
@click.option(
    "--solver",
    type=click.Choice(["spooles", "pardiso", "pastix", "default"]),
    default="spooles",
    show_default=True,
    help="The equation solver CalculiX uses: SPOOLES, which the analysis is "
    "tested with, PARDISO or PaStiX, which only some builds have, or "
    "'default' for the build's own default",
)
@click.option(
    "--combination",
    "combinations",
    multiple=True,
    metavar="NAME",
    help="A buckling analysis of this load combination (repeatable). By "
    "default every combination is analysed, each by itself, or every load "
    "case when the file has no combination",
)
@click.option(
    "--case",
    "load_cases",
    multiple=True,
    metavar="NAME",
    help="A buckling analysis of this load case by itself (repeatable); with "
    "--combination or alone, only those named are analysed",
)
@click.option(
    "--model",
    "analysis_model",
    metavar="GLOBALID|NAME",
    help="The structural analysis model to analyse, with its own load cases; "
    "by default each model of the file, into a subdirectory of its own when "
    "there are several",
)
@click.option(
    "--no-report",
    "no_report",
    is_flag=True,
    help="Do not write the report (<output>/report/report.md, with pictures "
    "when PyVista can draw)",
)
def analyze(
    ifc_file: str,
    output_dir: str,
    analysis_type: str = "linear_static",
    mesh_size: Optional[float] = None,
    verbose: bool = False,
    json_output: bool = False,
    map_entities: bool = True,
    gravity: bool = False,
    timeout: int = 0,
    element_order: Optional[str] = None,
    strict_connections: bool = False,
    open_sections: str = "equivalent",
    num_modes: int = 10,
    solver: str = "spooles",
    local_mesh_sizes: Optional[Dict[str, float]] = None,
    combinations: Tuple[str, ...] = (),
    load_cases: Tuple[str, ...] = (),
    analysis_model: Optional[str] = None,
    mass_from: Optional[Dict[str, float]] = None,
    no_report: bool = False,
):
    """
    Run structural analysis on an IFC file.

    IFC_FILE is the path to the IFC file to analyze. A report of the results
    is written to <output>/report/report.md (Markdown, for pandoc), with
    pictures when PyVista can draw (the viz extra).
    """
    if (combinations or load_cases) and analysis_type != "linear_buckling":
        raise click.UsageError(
            "--combination and --case are for --analysis-type linear_buckling: "
            "a linear static analysis gives results for every load case and "
            "combination."
        )
    if mass_from and analysis_type == "linear_buckling":
        raise click.UsageError(
            "--mass-from is for --analysis-type modal, and for a file with an "
            "earthquake (BBIM_ResponseSpectrum)."
        )
    exit_code = run_analyze(
        ifc_file,
        output_dir,
        analysis_type,
        mesh_size,
        verbose,
        json_output,
        map_entities,
        gravity,
        timeout,
        int(element_order) if element_order is not None else None,
        strict_connections,
        open_sections.replace("-", "_"),
        num_modes,
        local_mesh_sizes,
        list(combinations) or None,
        list(load_cases) or None,
        analysis_model,
        solver=solver,
        mass_from=mass_from or None,
        report=not no_report,
    )
    set_keep_temp_files(keep_files=True)
    sys.exit(exit_code)


def _parse_mass_from(values) -> Dict[str, float]:
    """``NAME[:FACTOR]`` values of --mass-from, as a dict of factors.

    What follows the last colon is the factor when it is a number; otherwise
    the whole value is the name, with a factor of 1.

    Raises:
        click.BadParameter: If a factor is not positive or a load case is
            given twice.
    """
    factors: Dict[str, float] = {}
    for value in values:
        name, sep, factor_text = value.rpartition(":")
        try:
            factor = float(factor_text) if sep else None
        except ValueError:
            factor = None
        if factor is None:
            name, factor = value, 1.0
        if not name:
            raise click.BadParameter(
                f"{value!r} names no load case", param_hint="--mass-from"
            )
        if not factor > 0:
            raise click.BadParameter(
                f"the factor in {value!r} must be positive", param_hint="--mass-from"
            )
        if name in factors:
            raise click.BadParameter(
                f"{name} is given more than once", param_hint="--mass-from"
            )
        factors[name] = factor
    return factors


def _parse_local_mesh_sizes(values) -> Dict[str, float]:
    """``GLOBALID:SIZE`` values of --mesh-size-at, as a dict.

    A GlobalId has no colon, so the size is what follows the last one.

    Raises:
        click.BadParameter: If a value is not GLOBALID:SIZE with a positive
            size, or a GlobalId is given twice.
    """
    sizes: Dict[str, float] = {}
    for value in values:
        ifc_guid, sep, size_text = value.rpartition(":")
        try:
            size = float(size_text)
        except ValueError:
            size = None
        if not sep or not ifc_guid or size is None:
            raise click.BadParameter(
                f"{value!r} is not GLOBALID:SIZE", param_hint="--mesh-size-at"
            )
        if not size > 0:
            raise click.BadParameter(
                f"the size in {value!r} must be positive",
                param_hint="--mesh-size-at",
            )
        if ifc_guid in sizes:
            raise click.BadParameter(
                f"{ifc_guid} is given more than once", param_hint="--mesh-size-at"
            )
        sizes[ifc_guid] = size
    return sizes


def run_analyze(
    ifc_file: str,
    output_dir: str,
    analysis_type: str = "linear_static",
    mesh_size: Optional[float] = None,
    verbose: bool = False,
    json_output: bool = False,
    map_entities: bool = True,
    gravity: bool = False,
    timeout: int = 0,
    element_order: Optional[int] = None,
    strict_connections: bool = False,
    open_sections: str = "equivalent",
    num_modes: int = 10,
    local_mesh_sizes: Optional[Dict[str, float]] = None,
    combinations: Optional[List[str]] = None,
    load_cases: Optional[List[str]] = None,
    analysis_model: Optional[str] = None,
    solver: str = "spooles",
    mass_from: Optional[Dict[str, float]] = None,
    report: bool = True,
) -> int:
    """
    Run the analysis and return the appropriate exit code.

    Args:
        ifc_file (str): Path to the IFC file to analyze.
        output_dir (str): Directory for analysis output files.
        analysis_type (str): Type of structural analysis to perform.
        mesh_size (float): Size of the mesh elements (in meters); None for
            the file's, else 1.
        verbose (bool): Enable verbose output.
        json_output (bool): Output results in JSON format.
        map_entities (bool): Map errors back to original IFC entities.
        gravity (bool): Include self-weight gravity loads.
        timeout (int): CalculiX solver timeout in seconds (0 = no limit).
        element_order (int): 2 for quadratic elements, 1 for linear ones;
            None for the file's, else 2.
        strict_connections (bool): Analyse only the connections in the file.
        open_sections (str): "equivalent" or "user_element".
        num_modes (int): How many modes a modal or buckling analysis finds.
        local_mesh_sizes (Dict[str, float]): Finer sizes by GlobalId.
        combinations (List[str]): Combinations a buckling analysis is of.
        load_cases (List[str]): Load cases a buckling analysis is of.
        analysis_model (str): GlobalId or Name of the analysis model.
        solver (str): The equation solver the steps name.
        mass_from (Dict[str, float]): Load cases taken as mass in a modal
            analysis, with their factors.
        report (bool): Write the report of each successful analysis.

    Returns:
        int: Exit code indicating success (0) or failure (non-zero).
    """
    # Configure logging based on verbosity
    log_level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=log_level, format="%(levelname)-8s %(message)s", stream=sys.stderr
    )

    # Print welcome message
    if not json_output:
        click.echo(click.style("IFC Structural Analysis", fg="blue", bold=True))
        click.echo(click.style(f"{'=' * 50}", fg="blue"))
        click.echo(f"Input file:    {ifc_file}")
        click.echo(f"Output directory: {output_dir}")
        if analysis_model is not None:
            click.echo(f"Analysis model: {analysis_model}")
        click.echo(f"Analysis type: {analysis_type}")
        if solver != "spooles":
            click.echo(f"Solver:        {solver}")
        click.echo(
            f"Mesh size:     {mesh_size if mesh_size is not None else 'from the file, else 1'}"
        )
        for ifc_guid, size in (local_mesh_sizes or {}).items():
            click.echo(f"  at {ifc_guid}: {size}")
        for name in combinations or ():
            click.echo(f"Combination:   {name}")
        for name in load_cases or ():
            click.echo(f"Load case:     {name}")
        click.echo(click.style(f"{'=' * 50}", fg="blue"))
        click.echo("Starting analysis...")

    # Ensure output directory exists
    os.makedirs(output_dir, exist_ok=True)

    # Initialize Gmsh if available
    gmsh_initialized = False
    try:
        import gmsh

        if not gmsh.isInitialized():
            gmsh.initialize()
            gmsh_initialized = True
            if json_output:
                # Standard output is the JSON document and nothing else
                gmsh.option.setNumber("General.Terminal", 0)
            logger.info("Successfully initialized Gmsh")
    except ImportError:
        logger.warning("Gmsh Python API not found. Ensure Gmsh is properly installed.")
    except Exception as e:
        logger.warning(f"Failed to initialize Gmsh: {e}")

    settings = dict(
        output_dir=output_dir,
        analysis_type=analysis_type,
        mesh_size=mesh_size,
        verbose=verbose,
        gravity=gravity,
        calculix_timeout=timeout or None,
        element_order=element_order,
        strict_connections=strict_connections,
        open_sections=open_sections,
        num_modes=num_modes,
        solver=solver,
        local_mesh_sizes=local_mesh_sizes or None,
        combinations=combinations or None,
        load_cases=load_cases or None,
        mass_from=mass_from or None,
    )
    try:
        several = analysis_model is None and len(analysis_models(ifc_file)) > 1
        if several:
            analysed = analyze_each_model(ifc_file, **settings)
        else:
            analysed = [
                {
                    "output_dir": output_dir,
                    "result": analyze_ifc(
                        ifc_path=ifc_file, analysis_model=analysis_model, **settings
                    ),
                }
            ]

        if len(analysed) == 1:
            result = analysed[0]["result"]
            if json_output:
                click.echo(json.dumps(_make_serializable(result), indent=2))
            else:
                _display_result(result, map_entities)
            reported = (
                _write_reports(analysed, ifc_file, json_output) if report else True
            )
            if result["status"] != "success":
                return 1
            return 0 if reported else 6

        # Several analysis models, each analysed into a directory of its own
        if json_output:
            click.echo(
                json.dumps(
                    {
                        "status": _overall_status(analysed),
                        "analysis_models": [
                            {
                                "global_id": each["global_id"],
                                "name": each["name"],
                                "output_dir": each["output_dir"],
                                **_make_serializable(each["result"]),
                            }
                            for each in analysed
                        ],
                    },
                    indent=2,
                )
            )
        else:
            for each in analysed:
                click.echo(
                    click.style(
                        f"\nAnalysis model {each['name'] or ''} "
                        f"({each['global_id']}): {each['output_dir']}",
                        fg="blue",
                        bold=True,
                    )
                )
                _display_result(each["result"], map_entities)
        reported = _write_reports(analysed, ifc_file, json_output) if report else True
        if _overall_status(analysed) != "success":
            return 1
        return 0 if reported else 6

    except ModelExtractionError as e:
        _handle_error("Model Extraction Error", e, json_output)
        return 2
    except MeshingError as e:
        _handle_error("Meshing Error", e, json_output)
        return 3
    except AnalysisError as e:
        _handle_error("Analysis Error", e, json_output)
        return 4
    except StructuralAnalysisError as e:
        _handle_error("Structural Analysis Error", e, json_output)
        return 5
    except Exception as e:
        _handle_error("Unexpected Error", e, json_output)
        return 99
    finally:
        # Clean up Gmsh if we initialized it
        if gmsh_initialized:
            try:
                import gmsh

                if gmsh.isInitialized():
                    gmsh.finalize()
                    logger.info("Finalized Gmsh")
            except Exception as e:
                logger.warning(f"Error during Gmsh cleanup: {e}")


def _write_reports(analysed: List[dict], ifc_file: str, json_output: bool) -> bool:
    """Write the report of each analysis that gave results.

    What is said goes to standard error with --json-output, whose standard
    output is the JSON document alone.

    Returns:
        False when a report could not be written.
    """
    from ifc_structural_mechanics.report import write_report
    from ifc_structural_mechanics.utils.error_handling import ReportError

    def say(text: str, **style) -> None:
        click.echo(click.style(text, **style), err=json_output)

    written = True
    for each in analysed:
        result = each["result"]
        if not (result.get("output_files") or {}).get("results_json"):
            continue
        try:
            build = write_report(each["output_dir"], ifc_path=ifc_file)
        except ReportError as error:
            say(f"Report not written: {error}", fg="red")
            written = False
            continue
        for item in build.warnings:
            say(f"[{item['code']}] {item['message']}", fg="yellow")
        say(f"Report: {build.path}")
    return written


def _overall_status(analysed: List[dict]) -> str:
    """``success`` when every analysis model was analysed successfully."""
    statuses = {each["result"]["status"] for each in analysed}
    return "success" if statuses == {"success"} else "failed"


def _make_serializable(result: dict) -> dict:
    """
    Convert a result dictionary to a JSON-serializable format.

    The domain model and the parsed result objects are left out: they are
    Python objects for callers of the API. What they hold is in results.json.

    Args:
        result: The analysis result dictionary.

    Returns:
        A JSON-serializable version of the result.
    """
    serializable = {}

    for key, value in result.items():
        if key in ("model", "parsed_results"):
            continue
        if key == "output_files":
            # Convert file paths to strings
            serializable[key] = {k: str(v) for k, v in value.items()}
        else:
            serializable[key] = value

    return serializable


def _display_result(result: dict, map_entities: bool = True) -> None:
    """
    Display the analysis result in human-readable format.

    Args:
        result: The analysis result dictionary.
        map_entities: Whether to display mapped entity references.
    """
    status = result["status"]
    status_color = "green" if status == "success" else "red"

    click.echo("\nAnalysis Results:")
    click.echo(click.style(f"Status: {status}", fg=status_color, bold=True))

    # Display notes if available
    if "notes" in result and result["notes"]:
        click.echo("\nNotes:")
        for note in result["notes"]:
            click.echo(f"  • {note}")

    # Display warnings
    if result.get("warnings"):
        click.echo("\nWarnings:")
        for i, warning in enumerate(result["warnings"], 1):
            message = warning.get("message", "Unknown warning")
            code = f"[{warning['code']}] " if warning.get("code") else ""
            click.echo(click.style(f"  {i}. {code}{message}", fg="yellow"))

            # Add entity reference if available and mapping is enabled
            if map_entities and warning.get("domain_id"):
                entity_type = warning.get("entity_type") or "entity"
                domain_id = warning.get("domain_id")
                click.echo(f"     Reference: {entity_type} {domain_id}")

    # Display errors
    if result.get("errors"):
        click.echo("\nErrors:")
        for i, error in enumerate(result["errors"], 1):
            message = error.get("message", "Unknown error")
            click.echo(click.style(f"  {i}. {message}", fg="red"))

            # Add entity reference if available and mapping is enabled
            if map_entities and error.get("domain_id"):
                entity_type = error.get("entity_type") or "entity"
                domain_id = error.get("domain_id")
                click.echo(f"     Reference: {entity_type} {domain_id}")

    if any(
        found.get("code")
        for found in result.get("warnings", []) + result.get("errors", [])
    ):
        click.echo("\nWhat each code means: docs/messages.md")

    _display_eigenvalues(result)

    # Display output files
    if result.get("output_files"):
        click.echo("\nOutput Files:")
        for file_type, file_path in result["output_files"].items():
            click.echo(f"  {file_type}: {file_path}")


# How many buckling factors or frequencies are printed of each set
_SHOWN_MODES = 3


def _display_eigenvalues(result: dict) -> None:
    """The first buckling factors of each set of loads, or the first
    frequencies, from ``results.json`` (i8z).

    One line per set of loads, the governing one marked: ``building_02``
    has 17 combinations. Nothing for a static analysis or a failed one.
    """
    path = (result.get("output_files") or {}).get("results_json")
    if result.get("status") != "success" or not path:
        return
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return
    sets = (data.get("buckling") or {}).get("load_sets")
    if sets:
        click.echo("\nBuckling factors (the first of each set of loads):")
        width = max(len(s["name"]) for s in sets)
        for load_set in sets:
            factors = ", ".join(
                f"{mode['factor']:.4g}" for mode in load_set["modes"][:_SHOWN_MODES]
            )
            mark = "  (governing)" if load_set.get("governing") else ""
            click.echo(f"  {load_set['name']:<{width}}  {factors}{mark}")
    modes = (data.get("modal") or {}).get("modes")
    if modes:
        click.echo("\nNatural frequencies (lowest first):")
        for mode in modes[: 2 * _SHOWN_MODES]:
            click.echo(f"  mode {mode['mode']}: {mode['frequency_Hz']:.4g} Hz")
        if len(modes) > 2 * _SHOWN_MODES:
            click.echo(f"  ... {len(modes)} modes in results.json")


def _handle_error(error_type: str, error: Exception, json_output: bool = False) -> None:
    """
    Handle an exception with appropriate output.

    Args:
        error_type: Type of error that occurred.
        error: The exception instance.
        json_output: Whether to output in JSON format.
    """
    if json_output:
        error_data = {
            "status": "failed",
            "error_type": error_type,
            "code": getattr(error, "code", None),
            "message": str(error),
        }

        # Add context information for structural analysis errors
        if isinstance(error, StructuralAnalysisError) and hasattr(error, "context"):
            error_data["context"] = error.context

        # Add error details for analysis errors
        if isinstance(error, AnalysisError) and hasattr(error, "error_details"):
            error_data["error_details"] = error.error_details

        # Each code of the entities that cannot be analysed (E-IFC-012)
        if isinstance(error, ModelExtractionError) and error.errors:
            error_data["errors"] = extraction_error_entries(error)

        click.echo(json.dumps(error_data, indent=2))
    else:
        click.echo(click.style(f"\n{error_type}:", fg="red", bold=True))
        click.echo(click.style(f"  {str(error)}", fg="red"))
        if getattr(error, "code", None):
            click.echo("  What the code means: docs/messages.md")

        # Add context information for structural analysis errors
        if (
            isinstance(error, StructuralAnalysisError)
            and hasattr(error, "context")
            and error.context
        ):
            click.echo("\nContext:")
            for key, value in error.context.items():
                click.echo(f"  {key}: {value}")

        # Add error details for analysis errors
        if (
            isinstance(error, AnalysisError)
            and hasattr(error, "error_details")
            and error.error_details
        ):
            click.echo("\nError Details:")
            for i, detail in enumerate(error.error_details, 1):
                click.echo(
                    click.style(
                        f"  {i}. {detail.get('message', 'Unknown error')}", fg="red"
                    )
                )

                # Add entity reference if available
                if detail.get("domain_id"):
                    entity_type = detail.get("entity_type") or "entity"
                    domain_id = detail.get("domain_id")
                    click.echo(f"     Reference: {entity_type} {domain_id}")


@cli.command()
@click.argument(
    "output_dir",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, readable=True),
)
@click.option("--case", "-c", help="Load case to draw (default: the first)")
@click.option("--combination", help="Load combination to draw")
@click.option(
    "--purpose",
    help="Draw the load combination of this Purpose (ULS, SLS-QP, ...) that "
    "governs --field: the one whose largest value of it is largest; with "
    "--envelope, the envelope over the combinations of this Purpose",
)
@click.option(
    "--envelope",
    type=click.Choice(["both", "max", "min"]),
    help="Draw the envelope over the load combinations at each point, "
    "labelled with the combination of each extreme: both the largest and "
    "smallest of a section force or translation, or max or min (the only "
    "choices for a surface field); with --reactions, of each reaction "
    "component (alone when no --field is given)",
)
@click.option(
    "--mode",
    type=click.IntRange(min=1),
    help=(
        "Mode shape to draw, of a modal or buckling analysis (default: 1); of "
        "a buckling analysis, of the combination or load case given, else of "
        "the governing one"
    ),
)
@click.option(
    "--field",
    "-f",
    type=click.Choice(
        ["displacement", "von-mises", "N", "Vf1", "Vf2", "T", "Mf1", "Mf2"]
        + ["ux", "uy", "uz"]
        + ["nx", "ny", "nxy", "mx", "my", "mxy", "vx", "vy"]
    ),
    default="displacement",
    show_default=True,
    help="Colour a deformed shape by displacement or von Mises stress, draw "
    "a section force diagram or a translation along the curve members, or "
    "colour the surface members by a force or moment per unit width in their "
    "own axes",
)
@click.option(
    "--scale",
    "-s",
    type=float,
    help="Deformation scale factor, or diagram length per unit force "
    "(default: automatic, stated on the picture)",
)
@click.option(
    "--reactions",
    is_flag=True,
    help="Draw the support reactions: forces, and moments where a support holds "
    "or springs a rotation (curved arrows)",
)
@click.option(
    "--reaction-components",
    type=click.Choice(["global", "support"]),
    help="Draw each reaction force and moment as its components, along the global axes "
    "or along each support's own axes (implies --reactions); moments as straight "
    "double-headed arrows",
)
@click.option(
    "--loads",
    is_flag=True,
    help="Draw the nodal loads, on the undeformed model instead of a deformed shape",
)
@click.option("--edges", is_flag=True, help="Draw the edges of shell elements")
@click.option(
    "--axes",
    is_flag=True,
    help="Draw each member's local axes at its middle (x, 1, 2 of a curve "
    "member, x, y, z of a surface member: red, green, blue)",
)
@click.option(
    "--no-supports", "no_supports", is_flag=True, help="Leave the supports out"
)
@click.option(
    "--view",
    type=click.Choice(["auto", "iso", "xy", "xz", "yz"]),
    default="auto",
    show_default=True,
    help="Direction of view; auto looks across a plane model",
)
@click.option(
    "--screenshot",
    type=click.Path(dir_okay=False, writable=True),
    help="Save a PNG instead of opening a window",
)
@click.option(
    "--html",
    type=click.Path(dir_okay=False, writable=True),
    help="Save an interactive HTML page (needs trame)",
)
@click.option(
    "--size",
    default="1600x1000",
    show_default=True,
    help="Picture size in pixels, WIDTHxHEIGHT",
)
@click.option(
    "--clim",
    metavar="[MIN,]MAX",
    help="The range of the field's colours, in the units of its colour bar, "
    "instead of its whole range (values beyond are magenta above, green "
    "below); MIN defaults to 0, or -MAX for a field of either sign",
)
def plot(
    output_dir: str,
    case,
    combination,
    purpose,
    envelope,
    mode,
    field,
    scale,
    reactions,
    reaction_components,
    loads,
    edges,
    axes,
    no_supports,
    view,
    screenshot,
    html,
    size,
    clim,
):
    """Draw the results of an analysis.

    OUTPUT_DIR is the --output directory of `ifc-analysis analyze`. Needs
    PyVista: pip install 'ifc_structural_mechanics[viz]'.

    Examples:
        ifc-analysis plot ./results --reactions --loads

        ifc-analysis plot ./results --reaction-components support

        ifc-analysis plot ./results --field Mf1 --combination ULS

        ifc-analysis plot ./results --field mx --axes

        ifc-analysis plot ./results --field Mf1 --purpose ULS

        ifc-analysis plot ./results --field Mf1 --envelope both --purpose ULS

        ifc-analysis plot ./results --field uz --envelope min --purpose SLS

        ifc-analysis plot ./results --reactions --envelope both --purpose SLS

        ifc-analysis plot ./results --mode 2 --screenshot mode_2.png

        ifc-analysis plot ./results --field von-mises --clim 70
    """
    try:
        from ifc_structural_mechanics.visualization.plot import plot as draw
    except ImportError as error:  # pragma: no cover - depends on the environment
        raise click.ClickException(str(error))
    try:
        width, height = (int(v) for v in size.lower().split("x"))
    except ValueError:
        raise click.BadParameter("WIDTHxHEIGHT, such as 1600x1000", param_hint="--size")
    colour_range = None
    if clim is not None:
        try:
            ends = [float(v) for v in clim.split(",")]
        except ValueError:
            ends = []
        if len(ends) not in (1, 2):
            raise click.BadParameter(
                "MAX or MIN,MAX, such as 70 or -50,50", param_hint="--clim"
            )
        colour_range = (None, ends[0]) if len(ends) == 1 else (ends[0], ends[1])
    try:
        written = draw(
            output_dir,
            screenshot=screenshot,
            html=html,
            case=case,
            combination=combination,
            purpose=purpose,
            envelope=envelope,
            mode=mode,
            field=field.replace("-", "_"),
            scale=scale,
            supports=not no_supports,
            reactions=reactions,
            reaction_components=reaction_components,
            loads=loads,
            edges=edges,
            axes=axes,
            view=view,
            window_size=(width, height),
            clim=colour_range,
        )
    except (FileNotFoundError, ValueError, ImportError) as error:
        raise click.ClickException(str(error))
    if written:
        click.echo(f"Written: {written}")


@cli.command()
@click.argument(
    "output_dir",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, readable=True),
)
@click.option(
    "--ifc",
    "ifc_file",
    type=click.Path(exists=True, dir_okay=False, readable=True),
    help="The IFC file analysed, to name the members and supports and list "
    "what it marks uncertain (Pset_Uncertainty); GlobalIds without it; "
    "refused if it is not the file the results are of",
)
@click.option(
    "--report-dir",
    type=click.Path(file_okay=False, writable=True),
    help="Where to write the report (default: OUTPUT_DIR/report)",
)
@click.option("--no-pictures", is_flag=True, help="Build the report without pictures")
def report(output_dir: str, ifc_file, report_dir, no_pictures: bool):
    """Write the report of an analysis again from its output directory.

    OUTPUT_DIR is the --output directory of `ifc-analysis analyze`, which
    writes the report itself: report.md (Markdown, for pandoc), its pictures
    in pictures/ (with PyVista, the viz extra) and its long tables as CSV in
    tables/.

    Examples:
        ifc-analysis report ./results --ifc model.ifc

        pandoc ./results/report/report.md -o report.pdf --pdf-engine=xelatex
    """
    from ifc_structural_mechanics.report import write_report
    from ifc_structural_mechanics.utils.error_handling import ReportError

    try:
        build = write_report(
            output_dir,
            ifc_path=ifc_file,
            report_dir=report_dir,
            draw_pictures=not no_pictures,
            progress=lambda text: click.echo(text, err=True),
        )
    except ReportError as error:
        raise click.ClickException(str(error))
    for item in build.warnings:
        click.echo(click.style(f"[{item['code']}] {item['message']}", fg="yellow"))
    click.echo(f"Written: {build.path}")


@cli.command("gtcx")
@click.argument(
    "ifc_file",
    type=click.Path(exists=True, file_okay=True, dir_okay=False, readable=True),
)
@click.option(
    "--output",
    "-o",
    type=click.Path(dir_okay=False),
    help="The GTCX file to write (default: beside the IFC file, with its name)",
)
@click.option(
    "--model",
    "analysis_model",
    help="The analysis model to write, by Name or GlobalId, when there are several",
)
@click.option(
    "--mesh-size",
    type=click.FloatRange(min=0.0, min_open=True),
    help="Mesh size to set on every plate, in metres (default: the analysis "
    "model's, else 1.0)",
)
@click.option(
    "--uniform",
    is_flag=True,
    help="Write the point forces on each surface (wind from CFD) as one uniform "
    "load over it, of the same total",
)
def ifc2gtcx(ifc_file: str, output, analysis_model, mesh_size, uniform: bool):
    """Write an analysis model as GTCX, for GRAITEC Advance Design.

    Plane shells, fixed supports, load cases with their loads and self-weight,
    and load combinations. Stops, with what it found, when the model has
    anything else. Prints the total of each load case, to compare with the
    reactions in Advance Design.

    Also installed as the command `ifc2gtcx`.

    Examples:
        ifc-analysis gtcx model.ifc

        ifc2gtcx model.ifc --output model.gtcx --uniform --mesh-size 0.25
    """
    from ifc_structural_mechanics.export.gtcx import ifc2gtcx as export
    from ifc_structural_mechanics.utils.error_handling import StructuralAnalysisError

    try:
        written = export(
            ifc_file,
            output or os.path.splitext(ifc_file)[0] + ".gtcx",
            analysis_model=analysis_model,
            mesh_size=mesh_size,
            uniform=uniform,
        )
    except (StructuralAnalysisError, OSError) as error:
        raise click.ClickException(str(error))
    for item in written.warnings:
        click.echo(click.style(f"[{item['code']}] {item['message']}", fg="yellow"))
    click.echo(
        f"{written.plates} plates, {written.mass:.0f} kg; {written.supports} supports; "
        f"{len(written.combinations)} combinations"
    )
    click.echo(
        "Load case: loads, force in kN (x, y, z), moment about the origin in kN m"
    )
    for case in written.cases:
        force, moment = (
            " ".join(f"{value / 1000:9.2f}" for value in vector)
            for vector in (case.force, case.moment)
        )
        click.echo(f"{case.number:4d} {case.name}: {case.loads}, {force}, {moment}")
    click.echo(f"Written: {written.path}")


@cli.command()
@click.argument(
    "ifc_file",
    type=click.Path(exists=True, file_okay=True, dir_okay=False, readable=True),
)
@click.option(
    "--tolerance",
    type=click.FloatRange(min=0.0),
    default=0.05,
    show_default=True,
    help="How far, in metres, a point well inside a member may lie outside its "
    "element's body",
)
@click.option("--json-output", "-j", is_flag=True, help="Output findings as JSON")
def check(ifc_file: str, tolerance: float, json_output: bool):
    """Check a file before analysing it, without meshing.

    Lists everything the analysis would stop on as it reads the file (E-
    codes: members, connections and loads it cannot use, connections off
    their members), each analysis model as analyze reads it. Then compares
    the structural members with the building elements they idealise, through
    the IfcRelAssignsToProduct links between them, and reports where they
    disagree: position, length or area, section, material, thickness, mass,
    and elements that carry load with no member (W-BLD codes).
    Exits with status 1 when there are findings.
    """
    from ifc_structural_mechanics.ifc.extractor import extraction_findings
    from ifc_structural_mechanics.ifc.idealisation import check_idealisation
    from ifc_structural_mechanics.ifc.reading import open_ifc

    try:
        ifc = open_ifc(ifc_file)
    except ModelExtractionError as error:
        raise click.ClickException(str(error))
    except (OSError, RuntimeError) as error:
        raise click.ClickException(f"Could not open {ifc_file}: {error}")
    errors = extraction_findings(ifc)
    try:
        findings = check_idealisation(ifc, tolerance=tolerance)
    except ModelExtractionError as error:
        raise click.ClickException(str(error))
    # A member type refused is in the errors already, as E-IFC-007
    refused = {g for e in errors if e["code"] == "E-IFC-007" for g in e["ifc_guids"]}
    findings = [
        found
        for found in findings
        if found["code"] != "W-BLD-013" or not set(found["ifc_guids"]) <= refused
    ]
    if json_output:
        click.echo(json.dumps({"errors": errors, "findings": findings}, indent=2))
    elif errors or findings:
        for i, found in enumerate(errors, 1):
            where = (
                f" (analysis model {found['analysis_model']})"
                if "analysis_model" in found
                else ""
            )
            click.echo(click.style(f"{i}. {found['message']}{where}", fg="red"))
        for i, found in enumerate(findings, len(errors) + 1):
            click.echo(
                click.style(f"{i}. [{found['code']}] {found['message']}", fg="yellow")
            )
        click.echo("\nWhat each code means: docs/messages.md")
    else:
        click.echo(
            "The file can be analysed, and its structural members agree with "
            "their building elements."
        )
    sys.exit(1 if errors or findings else 0)


@cli.command()
@click.argument(
    "ifc_file",
    type=click.Path(exists=True, file_okay=True, dir_okay=False, readable=True),
)
@click.option(
    "--output",
    "-o",
    required=True,
    type=click.Path(dir_okay=False),
    help="The copy of the IFC file to write the wind load cases into",
)
@click.option(
    "--direction",
    "-d",
    "directions",
    multiple=True,
    type=float,
    help="A bearing the wind comes from, degrees clockwise from true north "
    "(repeatable; replaces BBIM_Wind.Directions)",
)
@click.option(
    "--model",
    "analysis_model",
    help="The IfcStructuralAnalysisModel to load, by GlobalId or Name",
)
@click.option(
    "--work",
    type=click.Path(file_okay=False),
    help="Where the CFD cases go (default: the output's name with _cfd)",
)
@click.option(
    "--backend",
    type=click.Choice(["auto", "local", "podman"]),
    default="auto",
    show_default=True,
    help="How OpenFOAM v2606 is run: installed here, or OpenCFD's podman image",
)
@click.option(
    "--processes",
    type=click.IntRange(min=1),
    default=lambda: (
        len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else (os.cpu_count() or 1)
    ),
    show_default="all available",
    help="Processes for each CFD run",
)
@click.option(
    "--iterations",
    type=click.IntRange(min=10),
    default=800,
    show_default=True,
    help="The most iterations of each CFD run",
)
@click.option(
    "--refine",
    type=click.IntRange(min=0, max=3),
    default=0,
    show_default=True,
    help="Halve the CFD cells at the surfaces this many times more, for "
    "members too narrow for them (E-WND-003); each roughly doubles the cells",
)
@click.option(
    "--mesh-check",
    is_flag=True,
    help="Run the direction of the largest force again with the surface cells "
    "halved, and warn (W-WND-006) when its force moves by more than 5%",
)
@click.option(
    "--uniform",
    is_flag=True,
    help="Each member's wind force as one constant planar force over it, for "
    "tools that read no point loads on surfaces (the moment moves, W-WND-011)",
)
@click.option(
    "--speed",
    type=click.FloatRange(min=0.0, min_open=True),
    default=25.0,
    show_default=True,
    help="The mean wind speed at 10 m, m/s",
)
@click.option(
    "--roughness",
    type=click.FloatRange(min=0.0, min_open=True),
    default=None,
    show_default="the terrain category's (BBIM_Wind), else 0.05",
    help="The roughness length z0 of the CFD's terrain, metres",
)
@click.option(
    "--factor",
    type=click.FloatRange(min=0.0, min_open=True),
    default=1.0,
    show_default=True,
    help="Multiplies every force: with no BBIM_Wind.Code, the loads are the "
    "mean CFD pressures times this factor",
)
@click.option(
    "--report",
    type=click.Path(file_okay=False),
    help="Where the report goes: report.md, wind.json and pictures/ (default: "
    "the output's name with _report)",
)
@click.option(
    "--json-output", "-j", is_flag=True, help="Output what each direction gave as JSON"
)
def wind(
    ifc_file: str,
    output: str,
    directions: Tuple[float, ...],
    analysis_model: Optional[str],
    work: Optional[str],
    backend: str,
    processes: int,
    iterations: int,
    refine: int,
    mesh_check: bool,
    uniform: bool,
    speed: float,
    roughness: Optional[float],
    factor: float,
    report: Optional[str],
    json_output: bool,
):
    """Wind load cases from CFD (OpenFOAM), one per direction.

    Runs a steady CFD calculation of the analysis model's surface members and
    load-transfer surfaces for each wind direction, shares the pressures out
    among the members and writes a WIND_W load case 'Wind <bearing>' for each
    into a copy of the IFC file. The input file is not changed. Writes a
    report (Markdown with pictures, and wind.json) beside the copy. Needs the
    wind extra and OpenFOAM v2606, installed or as a podman image.
    """
    from ifc_structural_mechanics.utils.error_handling import (
        MeshingError,
        WindLoadError,
    )
    from ifc_structural_mechanics.wind.backends import find_backend
    from ifc_structural_mechanics.wind.case import WindSettings
    from ifc_structural_mechanics.wind.run import report_directory, wind_load_cases

    settings = WindSettings(
        speed=speed,
        roughness=roughness,
        iterations=iterations,
        processes=processes,
        refine=refine,
    )
    try:
        results = wind_load_cases(
            ifc_file,
            output,
            backend=find_backend(backend),
            work=work,
            bearings=list(directions) or None,
            analysis_model=analysis_model,
            settings=settings,
            factor=factor,
            progress=lambda text: click.echo(text, err=json_output),
            report=report,
            mesh_check=mesh_check,
            uniform=uniform,
        )
    except (WindLoadError, ModelExtractionError, MeshingError) as error:
        raise click.ClickException(str(error))
    report_dir = report_directory(output, report)
    if json_output:
        click.echo((report_dir / "wind.json").read_text().rstrip())
        return
    for r in results:
        fx, fy, fz = r.total_force
        click.echo(
            f"{r.load_case}: force ({fx:.4g}, {fy:.4g}, {fz:.4g}) N in the model's "
            f"axes; it moved {r.converged:.2%} over the last iterations"
        )
        if r.design is not None:
            d = r.design
            click.echo(
                f"  {d.velocity_symbol} {d.basic_velocity:.3g} m/s, "
                f"{d.pressure_symbol}(h) "
                f"{d.peak_pressure_at_height:.4g} Pa at h {d.height:.3g} m, b "
                f"{d.width:.3g} m"
            )
        if r.along_wind is not None and r.along_wind.frequency is not None:
            click.echo(
                f"  n1 along the wind {r.along_wind.frequency:.3g} Hz (mode "
                f"{r.along_wind.mode})"
            )
        if r.ifc_force is not None:
            gx, gy, gz = r.ifc_force
            click.echo(f"  as the file states it ({gx:.4g}, {gy:.4g}, {gz:.4g}) N")
        for found in r.warnings:
            click.echo(
                click.style(f"  [{found['code']}] {found['message']}", fg="yellow")
            )
        if r.mesh_check is not None:
            m = r.mesh_check
            click.echo(
                f"  mesh check: the CFD force moved {m.change:.1%} with surface "
                f"cells of {m.finer_surface_cell:.3g} m instead of "
                f"{m.surface_cell:.3g} m"
            )
    click.echo(f"Wrote {len(results)} wind load cases to {output}")
    click.echo(f"The report is {report_dir / 'report.md'}")


if __name__ == "__main__":
    cli()
