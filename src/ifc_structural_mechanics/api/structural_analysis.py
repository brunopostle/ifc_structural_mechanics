"""
Updated structural analysis API using the unified CalculiX writer.

This module provides the simplified public API for performing structural analysis
on IFC models using the unified workflow that eliminates dual element writing.
"""

import copy
import hashlib
import logging
import os
import re
import shutil
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

import numpy as np

from .. import __version__
from ..analysis import slack_members
from ..analysis.buckling_loads import buckling_load_sets, governing_set
from ..analysis.calculix_runner import CalculixRunner, find_calculix
from ..analysis.load_mass import MASS_MATERIAL_WARNING, load_mass_cases
from ..analysis.membranes import (
    check_membranes,
    loads_across_membranes,
    refuse_nonlinear_membranes,
)
from ..analysis.one_way_members import (
    check_one_way_members,
    modal_warnings,
    one_way_members,
)
from ..analysis.output_parser import solver_warnings
from ..analysis.plausibility import plausibility_warnings
from ..analysis.response_spectrum import (
    Earthquakes,
    add_step_records,
    case_record,
    combine,
    combine_displacements,
    combine_stresses,
    earthquake_cases,
    plan,
    prepare_residual_run,
    read_modes,
    record_mode_forces,
    spectrum_warnings,
    times,
    tree,
)
from ..analysis.results_parser import ResultsParser
from ..analysis.second_order import (
    buckling_mode_shape,
    load_movement_moment,
    second_order_sets,
    support_movement_moment,
)
from ..config.analysis_config import AnalysisConfig
from ..config.meshing_config import MeshingConfig
from ..config.system_config import SystemConfig
from ..domain.structural_model import StructuralModel
from ..export.results_exporter import ResultsExporter, combination_factors
from ..ifc.extractor import Extractor
from ..ifc.second_order import BUCKLING_MODES
from ..meshing.unified_calculix_writer import run_complete_analysis_workflow
from ..utils.error_handling import (
    AnalysisError,
    MeshingError,
    ModelExtractionError,
    ResultProcessingError,
    StructuralAnalysisError,
    several_cannot_be_analysed,
)
from ..utils.file_utils import ensure_directory
from ..utils.messages import guids_of, warning

# Set up logger
logger = logging.getLogger(__name__)

# The mesh when neither the command line nor the analysis model gives one
DEFAULT_MESH_SIZE = 1.0
DEFAULT_ELEMENT_ORDER = 2


def analyze_ifc(
    ifc_path: str,
    output_dir: str,
    analysis_type: str = "linear_static",
    mesh_size: Optional[float] = None,
    verbose: bool = False,
    gravity: bool = False,
    calculix_timeout: Optional[int] = None,
    element_order: Optional[int] = None,
    strict_connections: bool = False,
    open_sections: str = "equivalent",
    num_modes: int = 10,
    solver: str = "spooles",
    local_mesh_sizes: Optional[Dict[str, float]] = None,
    combinations: Optional[List[str]] = None,
    load_cases: Optional[List[str]] = None,
    analysis_model: Optional[str] = None,
    mass_from: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """
    Run a structural analysis on an IFC file using the unified workflow.

    This function performs the complete workflow from IFC model extraction
    to structural analysis with CalculiX, using the new unified approach that
    eliminates dual element writing conflicts.

    Args:
        ifc_path (str): Path to the IFC file to analyze.
        output_dir (str): Directory where the output files will be written.
        analysis_type (str, optional): Type of analysis to perform.
            Currently supported: "linear_static", "linear_buckling" and
            "modal" (natural frequencies and mode shapes).
            Defaults to "linear_static".
        mesh_size (float, optional): The size of the elements, in metres.
            Defaults to the analysis model's ``BBIM_Meshing.MeshSize``, else
            1.0 (``ifc/mesh_settings.py``).
        verbose (bool, optional): Whether to enable verbose logging.
            Defaults to False.
        element_order (int, optional): 2 for quadratic beam and shell elements
            (B32R, S6), 1 for linear ones (B31, S3). Linear shells need a much
            finer mesh for the same accuracy; they are only worth using when a
            model is too large to solve otherwise. Defaults to the analysis
            model's ``BBIM_Meshing.ElementOrder``, else 2.
        strict_connections (bool, optional): Analyse only the connections in
            the IFC file. By default a beam or column lying in a slab or wall
            is also tied to it along its length. Defaults to False.
        open_sections (str, optional): How sections other than solid
            rectangles are analysed. "equivalent" (default): a native beam
            element with a rectangle of the same axial, bending and shear
            stiffness. "user_element": CalculiX's U1 element, which stock
            CalculiX cannot mix with other beam or shell elements.
        num_modes (int, optional): How many modes a modal analysis finds,
            lowest frequency first, or a buckling analysis for each set of
            loads, lowest factor first. Defaults to 10.
        solver (str, optional): The equation solver each step names:
            "spooles" (default), which the analysis is tested with,
            "pardiso" or "pastix", which only some CalculiX builds have, or
            "default" to name none and use the build's own default. A solver
            the build lacks fails the analysis (``E-SLV-008``).
        local_mesh_sizes (Dict[str, float], optional): A finer element size,
            in metres, at members or connections of the analysis model, by
            their GlobalId. The mesh grows from it to ``mesh_size`` around.
            A GlobalId that is not a member or connection of the model, or a
            size no smaller than that of the members it lies on, fails the
            analysis. Added to those of the analysis model's groups with
            ``BBIM_Meshing.MeshSize``, and used instead of theirs at the same
            GlobalId; one of the file's that would change nothing is a
            warning (``W-MSH-005``). Defaults to none.
        combinations (List[str], optional): For a buckling analysis, the
            names of the load combinations to find the buckling factors of,
            each by itself. By default every combination of the file is, or
            every load case when it has no combination.
        load_cases (List[str], optional): For a buckling analysis, the names
            of load cases to find the buckling factors of by themselves
            (``Gravity`` for ``gravity``). Given with or without
            ``combinations``, only those named are analysed. A name the file
            does not have fails the analysis.
        analysis_model (str, optional): The GlobalId or Name of the
            ``IfcStructuralAnalysisModel`` to analyse, with its own members,
            connections, load cases and combinations. Needed when the file
            has several; ``ModelExtractionError`` (``E-IFC-008``) otherwise.
            ``analyze_each_model()`` analyses each of them.
        mass_from (Dict[str, float], optional): For a modal analysis, load
            cases whose weight is mass as well as the members', by name,
            each with the share of it that is (``analysis/load_mass.py``).
            A name the model has no load case with loads by fails the
            analysis (``E-LOD-012``). For a linear static analysis as well,
            of a file with an earthquake: what it shakes
            (``analysis/response_spectrum.py``).

    Returns:
        Dict[str, Any]: Dictionary with analysis results, containing:
            - status (str): "success" or "failed"
            - warnings (List[Dict]): List of warning messages with details
            - errors (List[Dict]): List of error messages with details
            - output_files (Dict[str, str]): Dictionary of output file paths
            - mesh_statistics (Dict): Statistics about the generated mesh

    Raises:
        ModelExtractionError: If the model extraction from IFC fails.
        MeshingError: If the meshing process fails.
        AnalysisError: If the analysis process fails.
        StructuralAnalysisError: For general errors in the analysis workflow.
        ValueError: If the analysis type is not supported.
    """
    # Configure logging level if verbose
    if verbose:
        logging.basicConfig(level=logging.DEBUG)
        logger.setLevel(logging.DEBUG)
    else:
        logging.basicConfig(level=logging.INFO)
        logger.setLevel(logging.INFO)

    # Validate analysis type early to fail fast
    if analysis_type not in AnalysisConfig.ANALYSIS_TYPES:
        raise ValueError(
            f"Unsupported analysis type: {analysis_type}. "
            f"Supported types: {list(AnalysisConfig.ANALYSIS_TYPES.keys())}"
        )
    if (combinations or load_cases) and analysis_type != "linear_buckling":
        raise ValueError(
            "Load combinations and load cases are chosen for a buckling "
            f"analysis only, not for {analysis_type}: a linear static "
            "analysis gives results for all of them."
        )
    if mass_from and analysis_type == "linear_buckling":
        raise ValueError("Load cases are not taken as mass in a buckling analysis.")

    # Initialize result dictionary
    result = {
        "status": "failed",
        "warnings": [],
        "errors": [],
        "output_files": {},
        "mesh_statistics": {},
        "model": None,
    }

    # Ensure output directory exists
    output_dir = ensure_directory(output_dir)

    try:
        # Step 1: Extract the structural model from the IFC file
        logger.info(f"Extracting structural model from {ifc_path}")
        domain_model = extract_model(ifc_path, analysis_model)

        # Store the model in results for later access
        result["model"] = domain_model

        # Check if the model has any members
        if not domain_model.members:
            logger.error("No structural members found in the IFC file")
            raise ModelExtractionError(
                "No structural members found in the IFC file", code="E-IFC-001"
            )

        logger.info(
            f"Extracted structural model with {len(domain_model.members)} members"
        )

        # Self-weight cannot be worked out for a material with no density
        weighed = [
            g.name
            for g in domain_model.load_groups
            if g.is_load_case and g.includes_self_weight
        ]
        modal = analysis_type == "modal"
        # Load cases that are an earthquake, which shakes the members' mass
        earthquakes = earthquake_cases(domain_model)
        shaken = bool(earthquakes) and analysis_type == "linear_static"
        if mass_from and not modal and not shaken:
            raise AnalysisError(
                "Load cases were named as mass (--mass-from), and nothing in this "
                "analysis has any use for mass: it is not modal, and the file "
                "has no load case with a response spectrum.",
                code="E-LOD-012",
            )
        if earthquakes and not shaken:
            result["warnings"].append(
                warning(
                    "W-EQK-003",
                    f"{len(earthquakes)} load case(s) are an earthquake given as a "
                    "response spectrum, and are not part of a "
                    f"{analysis_type} analysis: "
                    + ", ".join(g.name for g in earthquakes[:3])
                    + (" ..." if len(earthquakes) > 3 else "")
                    + ".",
                    ifc_guids=[g.id for g in earthquakes],
                )
            )
        if gravity or weighed or modal or shaken:
            weightless = sorted(
                {
                    member.material.name
                    for member in domain_model.members
                    if member.material is not None and member.material.density is None
                }
                | {
                    surface.weightless_material
                    for surface in domain_model.load_transfer_surfaces
                    if surface.weightless_material is not None
                }
            )
            if weightless:
                if modal:
                    asked = "A modal analysis takes its mass from the materials"
                elif shaken:
                    asked = (
                        f"The earthquake {earthquakes[0].name} shakes the mass of "
                        "the materials"
                    )
                elif weighed:
                    asked = (
                        "Load case " + ", ".join(weighed[:3]) + " includes self-weight"
                    )
                else:
                    asked = "Self-weight was asked for (--gravity)"
                raise ModelExtractionError(
                    f"{asked}, but these materials have no mass density "
                    "(Pset_MaterialCommon.MassDensity): " + ", ".join(weightless) + ".",
                    code="E-MAT-003",
                )
        if modal:
            domain_model.load_mass_cases = load_mass_cases(domain_model, mass_from)
            result["warnings"].extend(_loads_are_not_mass(domain_model, gravity))
        elif gravity and weighed:
            result["warnings"].append(
                warning(
                    "W-LOD-003",
                    "Self-weight was asked for (--gravity) and "
                    f"{len(weighed)} load case(s) of the file already include "
                    f"it: {', '.join(weighed[:3])}"
                    + (" ..." if len(weighed) > 3 else "")
                    + ". It is analysed again as a load case of its own, "
                    "Gravity, which no combination includes.",
                )
            )

        refuse_nonlinear_membranes(
            domain_model,
            analysis_type,
            analysis_type == "linear_static" and bool(second_order_sets(domain_model)),
        )
        if shaken:
            # Its modes are a modal analysis's
            refuse_nonlinear_membranes(domain_model, "modal", False)
        across = loads_across_membranes(domain_model, gravity)
        if across:
            raise several_cannot_be_analysed(across)

        # Step 1b: Pre-analysis model validation
        validation_warnings = _validate_model(domain_model, gravity, modal=modal)
        result["warnings"].extend(validation_warnings)

        # The loads of each step of a buckling analysis
        if analysis_type == "linear_buckling":
            sets, set_warnings = buckling_load_sets(
                domain_model, gravity, combinations, load_cases
            )
            domain_model.buckling_load_sets = sets
            result["warnings"].extend(set_warnings)

        # Step 2: Create configurations
        analysis_config = create_analysis_config(
            analysis_type,
            gravity=gravity,
            strict_connections=strict_connections,
            open_sections=open_sections,
            num_modes=num_modes,
            solver=solver,
        )
        # The command line's settings, else the file's, else the defaults
        mesh_from_file = _mesh_from_file(
            domain_model.mesh_settings, mesh_size, element_order, local_mesh_sizes
        )
        if mesh_size is None:
            mesh_size = mesh_from_file.get("mesh_size_m", DEFAULT_MESH_SIZE)
        if element_order is None:
            element_order = mesh_from_file.get("element_order", DEFAULT_ELEMENT_ORDER)
        file_local = mesh_from_file.get("local_mesh_sizes_m", {})
        local_mesh_sizes = {**file_local, **(local_mesh_sizes or {})}
        meshing_config = create_meshing_config(
            mesh_size, element_order, local_mesh_sizes, from_file=set(file_local)
        )
        system_config = SystemConfig()
        # Before the meshing, which can take minutes: without a solver there
        # is nothing to mesh for (ctg.7)
        find_calculix(system_config)

        # Load combinations analysed to second order, each a run of its own on
        # the model as it is before the first-order run meshes it
        second_order = (
            second_order_sets(domain_model) if analysis_type == "linear_static" else []
        )
        # and one for the slack members, if there turn out to be any
        may_go_slack = analysis_type == "linear_static" and bool(
            one_way_members(domain_model)
        )
        unmeshed = (
            copy.deepcopy(domain_model)
            if second_order or may_go_slack or shaken
            else None
        )

        # Step 3: Define output file paths
        intermediate_files_dir = os.path.join(output_dir, "intermediate")
        final_inp_file = os.path.join(output_dir, "analysis.inp")

        # Step 4: Run the unified workflow (Domain Model → Gmsh → CalculiX Input)
        logger.info("Running unified analysis workflow...")

        unified_inp_file = run_complete_analysis_workflow(
            domain_model=domain_model,
            output_inp_file=final_inp_file,
            analysis_config=analysis_config,
            meshing_config=meshing_config,
            system_config=system_config,
            intermediate_files_dir=intermediate_files_dir,
        )

        logger.info(f"Generated unified CalculiX input file: {unified_inp_file}")
        model_warnings = getattr(domain_model, "analysis_warnings", [])
        result["warnings"].extend(model_warnings)
        warnings_passed_on = len(model_warnings)

        # Step 5: Run the CalculiX analysis
        logger.info("Running CalculiX analysis...")
        calculix_runner = CalculixRunner(
            input_file_path=unified_inp_file,
            system_config=system_config,
            analysis_config=analysis_config,
            working_dir=output_dir,
        )

        calculix_output_files = calculix_runner.run_analysis(timeout=calculix_timeout)
        logger.info(f"CalculiX analysis completed: {calculix_output_files}")

        # Step 6: What the solver had to say, then its results
        result["warnings"].extend(
            solver_warnings(
                calculix_runner.solver_output,
                (
                    (MASS_MATERIAL_WARNING,)
                    if getattr(domain_model, "load_masses", None)
                    else ()
                ),
            )
        )

        # Parse result files for detailed results. An analysis whose results
        # cannot be read or written has not succeeded: that is an error, not
        # a warning beside a "success".
        results_json_path = None
        if calculix_output_files:
            try:
                solved_cases = [
                    g
                    for g in domain_model.load_groups
                    if g.is_load_case and g.has_actions
                ]
                load_case_names = [g.name for g in solved_cases]
                if gravity:
                    load_case_names.append("Gravity")
                if not load_case_names:
                    load_case_names = None
                buckling_names = None
                if analysis_type == "linear_buckling":
                    # A step per set of loads, with a set of results under
                    # the loads and one per mode
                    load_case_names = None
                    buckling_names = [s.name for s in domain_model.buckling_load_sets]
                elif modal:
                    # One step, its results are modes
                    load_case_names = None
                results_parser = ResultsParser(
                    domain_model,
                    load_case_names=load_case_names,
                    buckling_load_sets=buckling_names,
                )
                parsed_results = results_parser.parse_results(calculix_output_files)
                result["parsed_results"] = parsed_results
                # Warnings raised while reading the results
                result["warnings"].extend(
                    getattr(domain_model, "analysis_warnings", [])[warnings_passed_on:]
                )
                logger.info("Successfully parsed analysis results")
                if analysis_type == "linear_buckling":
                    result["warnings"].extend(
                        _reversed_buckling(
                            domain_model.buckling_load_sets,
                            parsed_results.get("buckling") or [],
                        )
                    )

                # Export GlobalId-keyed JSON results
                results_json_path = os.path.join(output_dir, "results.json")
                # A combination is the sum of its load cases' results, which
                # needs a step per case and a linear analysis. A buckling
                # analysis has a step per combination instead
                file_combinations = list(domain_model.load_combinations)
                if file_combinations and modal:
                    result["warnings"].append(
                        warning(
                            "W-LOD-006",
                            f"{len(file_combinations)} load combination(s) of "
                            "the file have no results: combinations are "
                            "only formed in a linear static analysis.",
                        )
                    )
                if analysis_type != "linear_static":
                    file_combinations = []
                second_order_runs, second_order_warnings = _second_order_runs(
                    unmeshed,
                    second_order,
                    output_dir,
                    analysis_config,
                    meshing_config,
                    system_config,
                    calculix_timeout,
                )
                result["warnings"].extend(second_order_warnings)
                slack = (
                    _slack_run(
                        unmeshed,
                        domain_model,
                        results_parser,
                        parsed_results,
                        set(second_order_runs),
                        output_dir,
                        analysis_config,
                        meshing_config,
                        system_config,
                        calculix_timeout,
                    )
                    if may_go_slack and open_sections != "user_element"
                    else _SlackResults(parsed_results)
                )
                result["parsed_results"] = parsed_results = slack.parsed_results
                spectra = None
                if shaken:
                    spectra, spectrum_messages = _response_spectrum_run(
                        unmeshed,
                        results_parser,
                        mass_from,
                        num_modes,
                        output_dir,
                        analysis_config,
                        meshing_config,
                        system_config,
                        calculix_timeout,
                    )
                    result["warnings"].extend(spectrum_messages)
                exporter = ResultsExporter(
                    domain_model,
                    parsed_results,
                    element_nodes=results_parser.element_nodes,
                    load_combinations=file_combinations,
                    earthquakes=spectra,
                    analysis_type=analysis_type,
                    node_coordinates=results_parser.node_coordinates,
                    second_order=second_order_runs,
                    slack_members=slack.record,
                    slack_results=slack.combinations,
                )
                exported = exporter.build()
                if modal:
                    result["warnings"].extend(modal_warnings(domain_model))
                else:
                    result["warnings"].extend(
                        check_one_way_members(exported, domain_model, slack.relieved)
                    )
                    result["warnings"].extend(check_membranes(exported, domain_model))
                version = _solver_version(calculix_runner.solver_output)
                if version is not None and version not in TESTED_CALCULIX:
                    result["warnings"].append(
                        warning(
                            "W-SLV-003",
                            f"CalculiX {version} ran the analysis; the "
                            "analysis is tested with "
                            + " and ".join(TESTED_CALCULIX)
                            + ".",
                        )
                    )
                result["warnings"].extend(
                    plausibility_warnings(exported, domain_model, version)
                )
                exported = _with_run_record(
                    exported,
                    run=_run_record(
                        ifc_path,
                        calculix_runner.solver_output,
                        analysis_type=analysis_type,
                        mesh_size_m=mesh_size,
                        element_order=element_order,
                        strict_connections=strict_connections,
                        open_sections=open_sections,
                        gravity=gravity,
                        solver=solver,
                        **(
                            {"num_modes": num_modes}
                            if modal or analysis_type == "linear_buckling" or shaken
                            else {}
                        ),
                        **(
                            {"buckling_combinations": list(combinations)}
                            if combinations
                            else {}
                        ),
                        **(
                            {"buckling_load_cases": list(load_cases)}
                            if load_cases
                            else {}
                        ),
                        **(
                            {"analysis_model": analysis_model}
                            if analysis_model is not None
                            else {}
                        ),
                        **({"mass_from": dict(mass_from)} if mass_from else {}),
                        **(
                            {"local_mesh_sizes_m": dict(local_mesh_sizes)}
                            if local_mesh_sizes
                            else {}
                        ),
                        **(
                            {"mesh_from_file": mesh_from_file} if mesh_from_file else {}
                        ),
                    ),
                    warnings=result["warnings"],
                )
                ResultsExporter.write(exported, results_json_path)
            except StructuralAnalysisError:
                raise
            except Exception as e:
                raise ResultProcessingError(
                    f"The analysis ran but its results could not be read: "
                    f"{type(e).__name__}: {e}",
                    code="E-RES-001",
                ) from e

        # Step 7: Copy output files to output directory and organize them
        organized_output_files = {}

        # Copy CalculiX result files
        for file_type, file_path in calculix_output_files.items():
            if os.path.exists(file_path):
                target_filename = f"calculix_output.{file_type}"
                target_path = os.path.join(output_dir, target_filename)
                shutil.copy2(file_path, target_path)
                organized_output_files[file_type] = target_path
                logger.debug(f"Copied {file_type} file to {target_path}")

        # Copy the main input file if it's not already in output_dir
        if unified_inp_file != final_inp_file and os.path.exists(unified_inp_file):
            shutil.copy2(unified_inp_file, final_inp_file)
        organized_output_files["input"] = final_inp_file

        # Copy intermediate files if they exist
        if os.path.exists(intermediate_files_dir):
            for filename in os.listdir(intermediate_files_dir):
                if filename.endswith((".msh", ".geo", ".map.json")):
                    src_path = os.path.join(intermediate_files_dir, filename)
                    dst_path = os.path.join(output_dir, filename)
                    shutil.copy2(src_path, dst_path)
                    organized_output_files[f"intermediate_{filename}"] = dst_path

        if results_json_path:
            organized_output_files["results_json"] = results_json_path

        # Add organized output files to result
        result["output_files"] = organized_output_files

        # Step 8: Add mesh statistics if available
        # Note: In future versions, this could be extracted from the unified writer
        result["mesh_statistics"] = {
            "mesh_file_size": _get_file_size(
                organized_output_files.get("intermediate_mesh.msh")
            ),
            "input_file_size": _get_file_size(final_inp_file),
            "analysis_type": analysis_type,
            "mesh_size": mesh_size,
        }

        # Step 9: Determine final status
        if result["errors"]:
            # Check if errors are critical
            critical_errors = [
                e for e in result["errors"] if e.get("severity") == "critical"
            ]
            if critical_errors:
                result["status"] = "failed"
                logger.error(
                    f"Analysis failed with {len(critical_errors)} critical errors"
                )
            else:
                result["status"] = "completed_with_errors"
                logger.warning(
                    f"Analysis completed with {len(result['errors'])} non-critical errors"
                )
        else:
            result["status"] = "success"
            logger.info("Analysis completed successfully")

        return result

    except ModelExtractionError:
        # Re-raise model extraction errors
        raise

    except (MeshingError, AnalysisError, ResultProcessingError) as e:
        # Handle known analysis errors
        logger.error(f"Analysis workflow error: {str(e)}")
        result["errors"].append(
            {
                "code": e.code,
                "message": str(e),
                "ifc_guids": list(e.ifc_guids),
                "severity": "critical",
                "entity_type": None,
                "ccx_id": None,
                "domain_id": None,
            }
        )
        result["status"] = "failed"
        return result

    except Exception as e:
        # Handle unexpected errors
        logger.error(f"Unexpected error in analysis workflow: {str(e)}")
        raise StructuralAnalysisError(
            f"Analysis workflow failed: {str(e)}", code="E-GEN-001"
        ) from e


def _reversed_buckling(sets, steps) -> List[Dict[str, Any]]:
    """A warning for the sets of loads that buckle only reversed.

    A negative factor is a buckling under the loads pulling the other way,
    which is not what a combination stands for; a set with none positive
    among the modes found does not buckle as it is, in those modes.
    """
    names = [
        load_set.name
        for load_set, step in zip(sets, steps)
        if step and governing_set([step]) is None
    ]
    if not names:
        return []
    return [
        warning(
            "W-RES-006",
            f"{len(names)} set(s) of loads of the buckling analysis have no "
            "positive buckling factor among the modes found, only negative "
            "ones: they buckle only with their loads reversed. "
            + ", ".join(names[:5])
            + (" ..." if len(names) > 5 else "")
            + ".",
            ifc_guids=[
                load_set.ifc_guid
                for load_set in sets
                if load_set.name in names and load_set.ifc_guid
            ],
        )
    ]


def analysis_models(ifc_path: str) -> List[Dict[str, Any]]:
    """The file's ``IfcStructuralAnalysisModel``, in the order of the file.

    Args:
        ifc_path (str): Path to the IFC file.

    Returns:
        List[Dict[str, Any]]: For each, its ``global_id``, its ``name``
        (None when it has none) and ``directory``, the name of the output
        subdirectory ``analyze_each_model()`` gives it: its Name made safe
        for a file name, else its GlobalId when it has no Name or another
        model's comes to the same.

    Raises:
        ModelExtractionError: If the file cannot be read.
    """
    from ..ifc.reading import open_ifc

    ifc = open_ifc(ifc_path)  # an entity is only valid while its file is
    models = [
        {"global_id": m.GlobalId, "name": m.Name or None}
        for m in ifc.by_type("IfcStructuralAnalysisModel")
    ]
    safe = [re.sub(r"[^\w.-]+", "_", m["name"] or "").strip("._") for m in models]
    for model, directory in zip(models, safe):
        unique = directory and safe.count(directory) == 1
        model["directory"] = directory if unique else model["global_id"]
    return models


def analyze_each_model(
    ifc_path: str, output_dir: str, **kwargs: Any
) -> List[Dict[str, Any]]:
    """Analyse each structural analysis model of a file by itself.

    As analysing a model with no load case named analyses every load case,
    a file with several models and none named has each analysed, with its
    own members, connections, load cases and combinations, into a
    subdirectory of ``output_dir`` of its own (``analysis_models()``). A
    file with one model, or none, is analysed into ``output_dir`` itself.

    Args:
        ifc_path (str): Path to the IFC file.
        output_dir (str): Directory the results are written under.
        **kwargs: The other arguments of ``analyze_ifc()``, except
            ``analysis_model``.

    Returns:
        List[Dict[str, Any]]: For each model analysed, ``global_id``,
        ``name`` and ``output_dir``, and ``result``, what ``analyze_ifc()``
        returned. A model that cannot be extracted (a load on an item of
        another model, say) has a failed result with the error in its
        ``errors``, and the others are analysed all the same; with one
        model the error is raised, as by ``analyze_ifc()``.

    Raises:
        ModelExtractionError: If the file cannot be read, or its one model
            cannot be extracted.
    """
    if "analysis_model" in kwargs:
        raise TypeError("analyze_each_model() analyses every model of the file")
    models = analysis_models(ifc_path)
    if len(models) < 2:
        model = models[0] if models else {"global_id": None, "name": None}
        return [
            {
                "global_id": model["global_id"],
                "name": model["name"],
                "output_dir": output_dir,
                "result": analyze_ifc(ifc_path, output_dir, **kwargs),
            }
        ]
    analysed = []
    for model in models:
        model_dir = os.path.join(output_dir, model["directory"])
        logger.info(
            f"Analysing structural analysis model "
            f"{model['name'] or ''} ({model['global_id']}) into {model_dir}"
        )
        try:
            result = analyze_ifc(
                ifc_path, model_dir, analysis_model=model["global_id"], **kwargs
            )
        except ModelExtractionError as e:
            result = {
                "status": "failed",
                "warnings": [],
                "errors": extraction_error_entries(e),
                "output_files": {},
                "mesh_statistics": {},
                "model": None,
            }
        analysed.append(
            {
                "global_id": model["global_id"],
                "name": model["name"],
                "output_dir": model_dir,
                "result": result,
            }
        )
    return analysed


def extraction_error_entries(error: ModelExtractionError) -> List[Dict[str, Any]]:
    """The entries of ``result["errors"]`` for an error of extraction.

    One for each code of the errors an ``E-IFC-012`` gathers, with every
    GlobalId under that code; one for any other error.
    """
    by_code: Dict[Optional[str], List[ModelExtractionError]] = {}
    for part in error.errors or [error]:
        by_code.setdefault(part.code, []).append(part)
    return [
        {
            "code": code,
            "message": (
                str(parts[0])
                if len(parts) == 1
                else f"{str(parts[0])} | and {len(parts) - 1} more like it"
            ),
            "ifc_guids": list(
                dict.fromkeys(guid for part in parts for guid in part.ifc_guids)
            ),
            "severity": "critical",
            "entity_type": None,
            "ccx_id": None,
            "domain_id": None,
        }
        for code, parts in by_code.items()
    ]


def extract_model(
    ifc_path: str, analysis_model: Optional[str] = None
) -> StructuralModel:
    """
    Extract a structural model from an IFC file.

    Args:
        ifc_path (str): Path to the IFC file.
        analysis_model (str, optional): The GlobalId or Name of the analysis
            model to extract, when the file has several.

    Returns:
        StructuralModel: The extracted structural model.

    Raises:
        ModelExtractionError: If the model extraction fails.
    """
    try:
        # Create an extractor for the IFC file
        extractor = Extractor(ifc_path)

        # Extract the structural model
        model = extractor.extract_model(analysis_model=analysis_model)

        return model
    except ModelExtractionError:
        raise
    except Exception as e:
        raise ModelExtractionError(
            f"The model cannot be extracted from the IFC file: "
            f"{type(e).__name__}: {e}",
            code="E-IFC-005",
        ) from e


def create_analysis_config(
    analysis_type: str,
    gravity: bool = False,
    strict_connections: bool = False,
    open_sections: str = "equivalent",
    num_modes: int = 10,
    solver: str = "spooles",
) -> AnalysisConfig:
    """
    Create an analysis configuration for the specified analysis type.

    Args:
        analysis_type (str): Type of analysis to perform.
        gravity (bool): Whether to include self-weight gravity loads.
        strict_connections (bool): Analyse only the connections in the file.
        open_sections (str): "equivalent" or "user_element".
        num_modes (int): How many modes a modal or buckling analysis finds.
        solver (str): The equation solver the steps name.

    Returns:
        AnalysisConfig: The analysis configuration.

    Raises:
        ValueError: If the analysis type is not supported.
    """
    # Check if the analysis type is supported before creating the config
    if analysis_type not in AnalysisConfig.ANALYSIS_TYPES:
        raise ValueError(
            f"Unsupported analysis type: {analysis_type}. "
            f"Supported types: {list(AnalysisConfig.ANALYSIS_TYPES.keys())}"
        )

    config = AnalysisConfig()
    config.set_analysis_type(analysis_type)
    config.set_gravity(gravity)
    config.set_strict_connections(strict_connections)
    config.set_open_sections(open_sections)
    config.set_solver(solver)
    if analysis_type in ("modal", "linear_buckling"):
        config.set_num_modes(num_modes)
    return config


def _mesh_from_file(
    in_file: Dict[str, Any],
    mesh_size: Optional[float],
    element_order: Optional[int],
    local_mesh_sizes: Optional[Dict[str, float]],
) -> Dict[str, Any]:
    """The meshing settings of the file that are used: those of
    ``StructuralModel.mesh_settings`` not given to ``analyze_ifc``."""
    used: Dict[str, Any] = {}
    if mesh_size is None and "mesh_size_m" in in_file:
        used["mesh_size_m"] = in_file["mesh_size_m"]
    if element_order is None and "element_order" in in_file:
        used["element_order"] = in_file["element_order"]
    local = {
        guid: size
        for guid, size in in_file.get("local_mesh_sizes_m", {}).items()
        if guid not in (local_mesh_sizes or {})
    }
    if local:
        used["local_mesh_sizes_m"] = local
    return used


def create_meshing_config(
    mesh_size: float,
    element_order: int = 2,
    local_mesh_sizes: Optional[Dict[str, float]] = None,
    from_file: Iterable[str] = (),
) -> MeshingConfig:
    """
    Create a meshing configuration with the specified mesh size.

    Args:
        mesh_size (float): Default mesh size.
        element_order (int): 2 for quadratic elements, 1 for linear ones.
        local_mesh_sizes (Dict[str, float], optional): Finer sizes at members
            or connections, by GlobalId.
        from_file: The GlobalIds of ``local_mesh_sizes`` the file gave
            (``BBIM_Meshing``), which are left out with a warning where they
            would change nothing.

    Returns:
        MeshingConfig: The meshing configuration.

    Raises:
        ValueError: If element_order is neither 1 nor 2, or a local size is
            not positive.
    """
    config = MeshingConfig()
    config.set_default_mesh_size(mesh_size)
    config.set_element_order(element_order)
    from_file = set(from_file)
    for ifc_guid, size in (local_mesh_sizes or {}).items():
        config.set_local_element_size(ifc_guid, size, from_file=ifc_guid in from_file)
    return config


def _first_ids(members, count: int = 5) -> str:
    """The ids of the first few members, and how many more there are."""
    ids = ", ".join(str(m.id) for m in members[:count])
    if len(members) > count:
        ids += f" (and {len(members) - count} more)"
    return ids


def _validate_model(domain_model, gravity: bool, modal: bool = False) -> list:
    """
    Validate the extracted structural model and return a list of warnings.

    Checks that members have materials/sections (an error if not), that
    boundary conditions exist,
    and that loads are present (warning when gravity is the only likely source
    but --gravity was not passed).

    Args:
        domain_model: The extracted StructuralModel.
        gravity: Whether gravity self-weight was requested.
        modal: Whether the analysis is modal, which applies no load.

    Returns:
        List of warning dicts (same format as result["warnings"]).

    Raises:
        ModelExtractionError: If a member has no material, or a curve member
            no section.
    """
    warnings = []

    def _warn(code, msg, members=()):
        warnings.append(
            warning(
                code, msg, ifc_guids=guids_of(domain_model, [m.id for m in members])
            )
        )

    # The extractor refuses these; a model built by hand may still lack them
    without_material = [
        m for m in domain_model.members if not getattr(m, "material", None)
    ]
    if without_material:
        raise ModelExtractionError(
            f"{len(without_material)} member(s) have no material, so they cannot "
            f"be analysed. The first are {_first_ids(without_material)}.",
            code="E-MAT-001",
            ifc_guids=[getattr(m, "ifc_guid", None) for m in without_material],
        )
    without_section = [
        m
        for m in domain_model.members
        if getattr(m, "entity_type", None) == "curve"
        and not getattr(m, "section", None)
    ]
    if without_section:
        raise ModelExtractionError(
            f"{len(without_section)} curve member(s) have no section, so they "
            f"cannot be analysed. The first are {_first_ids(without_section)}.",
            code="E-SEC-001",
            ifc_guids=[getattr(m, "ifc_guid", None) for m in without_section],
        )

    # Warn about section approximations that affect analysis fidelity
    for member in domain_model.members:
        section = getattr(member, "section", None)
        if not section:
            continue
        for approx in getattr(section, "approximations", []):
            ifc_guid = getattr(member, "ifc_guid", None)
            guid_part = f" (IFC {ifc_guid})" if ifc_guid else ""
            warnings.append(
                warning(
                    "W-SEC-004",
                    f"Member {member.id}{guid_part}: {approx}",
                    domain_id=member.id,
                    entity_type="StructuralMember",
                    ifc_guids=[ifc_guid or member.id],
                )
            )

    # Check that at least one boundary condition (support) exists
    if not domain_model.connections:
        _warn(
            "W-SUP-007",
            "No structural connections found — the model has no supports and CalculiX "
            "will produce a singular stiffness matrix.",
        )

    # Check that loads exist; warn when gravity is the likely missing ingredient
    load_groups = getattr(domain_model, "load_groups", [])
    has_explicit_loads = any(
        getattr(g, "loads", [])
        or getattr(g, "includes_self_weight", False) is True
        or isinstance(getattr(g, "support_displacements", None), list)
        and bool(g.support_displacements)
        or isinstance(getattr(g, "temperature_loads", None), list)
        and bool(g.temperature_loads)
        for g in load_groups
    )
    # A modal analysis applies no load
    if not has_explicit_loads and not gravity and not modal:
        _warn(
            "W-LOD-001",
            "No explicit loads found in the model and --gravity was not requested. "
            "The analysis will run with zero applied loads. "
            "If self-weight is the intended load, rerun with --gravity.",
        )

    return warnings


def _loads_are_not_mass(domain_model, gravity: bool) -> List[Dict[str, Any]]:
    """The warning that a modal analysis leaves the loads of the file out.

    The mass of a modal analysis is that of the members, from the density
    of their materials. A load may stand for mass (finishes, partitions, a
    share of the imposed load), but nothing in IFC says which, so none is
    counted.
    """
    mass = {case.id for case, _ in getattr(domain_model, "load_mass_cases", [])}
    loaded = [
        g.name
        for g in domain_model.load_groups
        if g.is_load_case and g.has_actions and g.id not in mass
    ]
    if gravity:
        loaded.append("Gravity (--gravity)")
    if not loaded:
        return []
    return [
        warning(
            "W-LOD-011",
            f"{len(loaded)} load case(s) are not part of the modal analysis: "
            + ", ".join(loaded[:3])
            + (" ..." if len(loaded) > 3 else "")
            + (
                ". The mass is that of the members' materials"
                + (" and the load cases named as mass." if mass else " alone.")
            ),
        )
    ]


#: The CalculiX versions CI runs the tests with (stock Ubuntu, conda-forge)
TESTED_CALCULIX = ("2.21", "2.23")


def _solver_version(solver_output: str) -> Optional[str]:
    """The version of CalculiX named in what it printed, if it did."""
    found = re.search(r"CalculiX Version (\d[^,\s]*)", solver_output)
    return found.group(1) if found else None


class _SlackResults(NamedTuple):
    """What the slack members change in an analysis's results."""

    parsed_results: Dict[str, Any]
    #: ``ResultsExporter``'s ``slack_members`` and ``slack_results``
    record: Optional[Dict[str, Any]] = None
    combinations: Optional[Dict[str, Dict[str, Any]]] = None
    #: ``check_one_way_members()``'s ``slack``
    relieved: Optional[Dict[str, Dict[str, float]]] = None


def _slack_run(
    unmeshed: StructuralModel,
    model: StructuralModel,
    parser: ResultsParser,
    parsed: Dict[str, Any],
    second_order: Set[str],
    output_dir: str,
    analysis_config: AnalysisConfig,
    meshing_config: MeshingConfig,
    system_config: SystemConfig,
    timeout: Optional[int],
) -> _SlackResults:
    """The results with the one-way members slack that the loads leave so.

    For each first-order load combination, or each load case in a file with
    none, whose linear results have an axial force a member cannot carry
    (``analysis/slack_members.py``). The run it takes, in ``slack`` of the
    output directory, is made only when there is one. What cannot be solved
    is left as it is, and ``check_one_way_members()`` refuses it.

    Args:
        unmeshed: The model as it was before the main run meshed it.
        model, parser, parsed: The main run's model, parser and results.
        second_order: The names of the combinations with a run of their own.
    """
    nothing = _SlackResults(parsed)
    exporter = ResultsExporter(
        model,
        parsed,
        element_nodes=parser.element_nodes,
        node_coordinates=parser.node_coordinates,
    )
    cases = exporter.axial_forces(model.members)
    members = one_way_members(model)
    if any(member.id not in cases for member in members):
        return nothing
    solved = {case for by_case in cases.values() for case in by_case}
    # What is designed for: the combinations, else the load cases
    sets: Dict[str, Tuple[Optional[str], Dict[str, float]]] = {}
    combinations = bool(model.load_combinations)
    # A combination with an earthquake has a largest and a smallest force, not
    # one that a member goes slack under: check_one_way_members() refuses it
    earthquakes = {g.name for g in earthquake_cases(model)}
    if combinations:
        for name, guid, factors in combination_factors(model):
            active = {c: f for c, f in factors.items() if c in solved}
            if active and name not in second_order and not earthquakes & set(factors):
                sets[name] = (guid, active)
    else:
        guids = {g.name: g.id for g in model.load_groups if g.is_load_case}
        sets = {case: (guids.get(case), {case: 1.0}) for case in sorted(solved)}

    def forces(member_id: str, factors: Dict[str, float]) -> np.ndarray:
        by_case = cases[member_id]
        return sum(f * by_case[c] for c, f in factors.items())  # type: ignore

    linear = {
        name: {m.id: forces(m.id, factors) for m in model.members if m.id in cases}
        for name, (_, factors) in sets.items()
    }
    largest = {
        name: max(float(np.abs(v).max()) for v in by_member.values())
        for name, by_member in linear.items()
    }
    # With no unit steps yet: only whether any force has the wrong sign
    if not any(
        slack_members.wrong_forces(members, linear[name], largest[name])
        for name in sets
    ):
        return nothing

    run_dir = ensure_directory(os.path.join(output_dir, "slack"))
    run_model = slack_members.prepare_run(unmeshed)
    input_file = run_complete_analysis_workflow(
        domain_model=run_model,
        output_inp_file=os.path.join(run_dir, "analysis.inp"),
        analysis_config=analysis_config,
        meshing_config=meshing_config,
        system_config=system_config,
        intermediate_files_dir=os.path.join(run_dir, "intermediate"),
    )
    files = CalculixRunner(
        input_file_path=input_file,
        system_config=system_config,
        analysis_config=analysis_config,
        working_dir=run_dir,
    ).run_analysis(timeout=timeout)
    unit_parser = ResultsParser(
        run_model, load_case_names=[g.name for g in run_model.unit_slack_steps]
    )
    unit_results = unit_parser.parse_results(files)
    slack_members.same_mesh(parser, unit_parser)
    in_units = ResultsExporter(
        run_model,
        unit_results,
        element_nodes=unit_parser.element_nodes,
        node_coordinates=unit_parser.node_coordinates,
    ).axial_forces(one_way_members(run_model))
    units = {
        m.id: {
            other.id: in_units[other.id][slack_members.step_name(m.id)]
            for other in members
        }
        for m in members
    }

    found: Dict[str, Tuple[Optional[str], Any]] = {}
    for name, (guid, _) in sets.items():
        slack = slack_members.solve(members, linear[name], units, largest[name])
        if slack is not None and slack.amounts:
            found[name] = (guid, slack)
    if not found:
        return nothing
    merged = slack_members.merged_results(parsed, unit_results)
    results: Dict[str, Dict[str, Any]] = {}
    if combinations:
        adding = ResultsExporter(
            model,
            merged,
            element_nodes=parser.element_nodes,
            node_coordinates=parser.node_coordinates,
        )
        adding.append_steps(run_model)
        for name, (_, slack) in found.items():
            factors = {**sets[name][1], **slack_members.unit_factors(slack)}
            results[name] = adding.combined(name, factors)
    else:
        for name, (_, slack) in found.items():
            parsed = slack_members.replace_case(parsed, merged, name, slack)
    return _SlackResults(
        parsed,
        slack_members.record(
            model,
            os.path.relpath(input_file, output_dir),
            "load_combination" if combinations else "load_case",
            found,
        ),
        results,
        {name: slack.relieved for name, (_, slack) in found.items()},
    )


def _response_spectrum_run(
    unmeshed: Optional[StructuralModel],
    parser: ResultsParser,
    mass_from: Optional[Dict[str, float]],
    num_modes: int,
    output_dir: str,
    analysis_config: AnalysisConfig,
    meshing_config: MeshingConfig,
    system_config: SystemConfig,
    timeout: Optional[int],
) -> "tuple[Earthquakes, List[Dict[str, Any]]]":
    """The earthquakes of the file, by modal response spectrum analysis
    (``analysis/response_spectrum.py``): a modal run, and a static run for the
    mass its modes do not move where the file asks for it, in
    ``response_spectrum`` of the output directory.

    Args:
        unmeshed: The model as it was before the main run meshed it.
        parser: The main run's, for its mesh.
        mass_from: Load cases that are mass as well.
        num_modes: How many modes to find.

    Returns:
        What ``ResultsExporter`` takes, and the warnings.
    """

    def run(model: Any, config: AnalysisConfig, directory: str) -> "tuple[str, Dict]":
        ensure_directory(directory)
        input_file = run_complete_analysis_workflow(
            domain_model=model,
            output_inp_file=os.path.join(directory, "analysis.inp"),
            analysis_config=config,
            meshing_config=meshing_config,
            system_config=system_config,
            intermediate_files_dir=os.path.join(directory, "intermediate"),
        )
        files = CalculixRunner(
            input_file_path=input_file,
            system_config=system_config,
            analysis_config=config,
            working_dir=directory,
        ).run_analysis(timeout=timeout)
        return input_file, files

    run_dir = os.path.join(output_dir, "response_spectrum")
    static_config = copy.deepcopy(analysis_config)
    static_config.set_gravity(False)
    modal_config = copy.deepcopy(static_config)
    modal_config.set_analysis_type("modal")
    modal_config.set_num_modes(num_modes)
    modal_model = copy.deepcopy(unmeshed)
    modal_model.load_mass_cases = load_mass_cases(modal_model, mass_from)
    modal_model.mode_results = True
    modal_input, files = run(modal_model, modal_config, os.path.join(run_dir, "modal"))
    modes = read_modes(
        modal_input, files["results"], ResultsParser().parse_frequencies(files["data"])
    )
    plans, amplitudes, residual = plan(modes, earthquake_cases(modal_model))

    names = [mode.name for mode in modes.modes]
    modal_parser = ResultsParser(modal_model, load_case_names=names, node_fields=True)
    parsed = modal_parser.parse_results(files)
    slack_members.same_mesh(parser, modal_parser, "the modes of an earthquake")
    record_mode_forces(modal_model, modes)
    fields = modal_parser.node_fields
    residual_input = None
    if residual:
        model = prepare_residual_run(unmeshed, residual)
        residual_input, files = run(
            model, static_config, os.path.join(run_dir, "residual_mass")
        )
        residual_parser = ResultsParser(
            model, load_case_names=list(residual), node_fields=True
        )
        parsed = slack_members.merged_results(
            parsed, residual_parser.parse_results(files)
        )
        slack_members.same_mesh(
            parser, residual_parser, "the residual mass of an earthquake"
        )
        add_step_records(modal_model, model)
        for kind, found in residual_parser.node_fields.items():
            fields[kind].update(found)
        amplitudes.update(dict.fromkeys(residual, 1.0))
    exporter = ResultsExporter(
        modal_model,
        parsed,
        element_nodes=modal_parser.element_nodes,
        node_coordinates=modal_parser.node_coordinates,
        node_fields=fields,
    )
    trees = {
        name: tree(exporter.combined(name, {name: amplitude}), name)
        for name, amplitude in amplitudes.items()
    }
    displacements = times(fields["displacement"], amplitudes)
    stresses = times(fields["stress"], amplitudes)
    record: Dict[str, Any] = {
        "input_file": os.path.relpath(modal_input, output_dir),
        "modal_input_file": os.path.relpath(modal_input, output_dir),
        "steps": names,
        **(
            {"residual_mass_input_file": os.path.relpath(residual_input, output_dir)}
            if residual_input
            else {}
        ),
        "load_masses": [
            {"load_case": m.load_case, "factor": m.factor, "mass_kg": m.mass_kg}
            for m in getattr(modal_model, "load_masses", None) or []
        ],
        "load_cases": [case_record(p, modes) for p in plans],
    }
    combined_stresses = {
        p.case.name: field
        for p in plans
        for field in [combine_stresses(stresses, p)]
        if field is not None
    }
    mass = {case.id for case, _ in modal_model.load_mass_cases}
    not_mass = [
        g.name
        for g in modal_model.load_groups
        if g.is_load_case and g.loads and g.id not in mass
    ]
    left_out = [
        w
        for w in getattr(modal_model, "analysis_warnings", None) or []
        if w.get("code") == "W-LOD-018"
    ]
    return (
        Earthquakes(
            record,
            {p.case.name: combine(trees, p) for p in plans},
            {p.case.name: combine_displacements(displacements, p) for p in plans},
            combined_stresses,
        ),
        left_out + spectrum_warnings(plans, not_mass, num_modes),
    )


def _second_order_runs(
    model: Optional[StructuralModel],
    sets: List[Any],
    output_dir: str,
    analysis_config: AnalysisConfig,
    meshing_config: MeshingConfig,
    system_config: SystemConfig,
    timeout: Optional[int],
) -> "tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]":
    """Run each load combination analysed to second order.

    Each is the model meshed again, its nodes moved by its imperfections and
    one ``*STEP, NLGEOM`` of its loads, in ``second_order/<n>`` of the output
    directory (``analysis/second_order.py``). The warnings of the model are
    those of the first-order run and are not repeated.

    Returns:
        ``{name: {"ifc_guid", "record", "results"}}`` for
        ``ResultsExporter``, and the warnings: ``W-SLV-004`` for a run that
        did not converge, which has ``results`` None.
    """
    runs: Dict[str, Dict[str, Any]] = {}
    unconverged: List[Any] = []
    for number, (load_set, settings) in enumerate(sets, start=1):
        run_model = copy.deepcopy(model)
        run_model.second_order_run = (load_set, settings)
        run_dir = ensure_directory(
            os.path.join(output_dir, "second_order", f"{number:02d}")
        )
        if settings.buckling_amplitude:
            run_model.second_order_mode = _buckling_mode_run(
                model,
                load_set,
                settings,
                os.path.join(run_dir, "buckling"),
                output_dir,
                analysis_config,
                meshing_config,
                system_config,
                timeout,
            )
        input_file = run_complete_analysis_workflow(
            domain_model=run_model,
            output_inp_file=os.path.join(run_dir, "analysis.inp"),
            analysis_config=analysis_config,
            meshing_config=meshing_config,
            system_config=system_config,
            intermediate_files_dir=os.path.join(run_dir, "intermediate"),
        )
        record: Dict[str, Any] = {
            "input_file": os.path.relpath(input_file, output_dir),
            "imperfections": getattr(run_model, "imperfections", None)
            or {"sway": [float(v) for v in settings.sway], "largest_offset_m": 0.0},
        }
        runs[load_set.name] = {
            "ifc_guid": load_set.ifc_guid,
            "record": record,
            "results": None,
        }
        runner = CalculixRunner(
            input_file_path=input_file,
            system_config=system_config,
            analysis_config=analysis_config,
            working_dir=run_dir,
        )
        try:
            files = runner.run_analysis(timeout=timeout)
        except AnalysisError as error:
            if error.code != "E-SLV-004":
                raise
            unconverged.append(load_set)
            continue
        parser = ResultsParser(run_model, load_case_names=[load_set.name])
        parsed = parser.parse_results(files)
        results = ResultsExporter(
            run_model,
            parsed,
            element_nodes=parser.element_nodes,
            node_coordinates=parser.node_coordinates,
        ).build()
        # The reactions balance the loads about where both have moved to:
        # the moments of the loads' and the supports' movements are added to
        # those where the file puts them, and without them no imbalance is
        # given
        entry = results["global_reactions"].get("by_load_case", {}).get(load_set.name)
        if entry is not None and "moment_imbalance_Nm" in entry:
            loads = getattr(run_model, "loaded_node_forces", None) or []
            movement = (
                load_movement_moment(input_file, files["results"], loads[0])
                if len(loads) == 1 and "results" in files
                else None
            )
            supports_moved = support_movement_moment(
                run_model, load_set, results.get("supports") or []
            )
            if movement is None or supports_moved is None:
                del entry["moment_imbalance_Nm"]
            else:
                applied = np.array(entry["applied_moment_Nm"]) + movement
                reaction = np.array([entry[f"m{a}_Nm"] for a in "xyz"])
                reaction = reaction + supports_moved
                entry.update({f"m{a}_Nm": float(v) for a, v in zip("xyz", reaction)})
                entry["applied_moment_Nm"] = [float(v) for v in applied]
                entry["moment_imbalance_Nm"] = float(np.linalg.norm(reaction + applied))
        runs[load_set.name]["results"] = results
    warnings = []
    if unconverged:
        warnings.append(
            warning(
                "W-SLV-004",
                f"{len(unconverged)} load combination(s) analysed to second "
                "order did not converge and have no results: "
                + ", ".join(s.name for s in unconverged[:3])
                + (" ..." if len(unconverged) > 3 else "")
                + ".",
                ifc_guids=[s.ifc_guid for s in unconverged if s.ifc_guid],
            )
        )
    return runs, warnings


def _buckling_mode_run(
    model: Optional[StructuralModel],
    load_set: Any,
    settings: Any,
    run_dir: str,
    output_dir: str,
    analysis_config: AnalysisConfig,
    meshing_config: MeshingConfig,
    system_config: SystemConfig,
    timeout: Optional[int],
) -> Any:
    """The buckling mode a second-order run takes as its imperfection: a
    buckling analysis of the combination's loads alone, in ``run_dir``, on
    the mesh the second-order run is meshed to again
    (``analysis.second_order.buckling_mode_shape()``).

    Raises:
        AnalysisError: ``E-SLV-009`` when it has no such mode, and the
            solver's errors.
    """
    buckling_model = copy.deepcopy(model)
    buckling_model.buckling_load_sets = [load_set]
    buckling_config = copy.deepcopy(analysis_config)
    buckling_config.set_analysis_type("linear_buckling")
    # The modes BucklingMode may name, whatever the analysis asked for
    buckling_config.set_num_modes(BUCKLING_MODES)
    ensure_directory(run_dir)
    input_file = run_complete_analysis_workflow(
        domain_model=buckling_model,
        output_inp_file=os.path.join(run_dir, "analysis.inp"),
        analysis_config=buckling_config,
        meshing_config=meshing_config,
        system_config=system_config,
        intermediate_files_dir=os.path.join(run_dir, "intermediate"),
    )
    files = CalculixRunner(
        input_file_path=input_file,
        system_config=system_config,
        analysis_config=buckling_config,
        working_dir=run_dir,
    ).run_analysis(timeout=timeout)
    return buckling_mode_shape(
        input_file,
        files["results"],
        files["data"],
        settings,
        load_set.name,
        os.path.relpath(input_file, output_dir),
        load_set.ifc_guid,
    )


def _run_record(ifc_path: str, solver_output: str, **settings) -> Dict[str, Any]:
    """How the results were made, for the ``run`` of ``results.json``.

    Args:
        ifc_path: The IFC file analysed.
        solver_output: What CalculiX printed, which names its version.
        **settings: The options of ``analyze_ifc()`` that change the results.
    """
    sha256 = hashlib.sha256()
    with open(ifc_path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            sha256.update(block)
    return {
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "library": {"name": "ifc_structural_mechanics", "version": __version__},
        "solver": {"name": "CalculiX", "version": _solver_version(solver_output)},
        "input_file": {
            "name": os.path.basename(ifc_path),
            "sha256": sha256.hexdigest(),
        },
        "settings": settings,
    }


def _with_run_record(
    data: Dict[str, Any], run: Dict[str, Any], warnings: list
) -> Dict[str, Any]:
    """The results with ``run`` after ``model`` and every warning at the end."""
    ordered: Dict[str, Any] = {}
    for key, value in data.items():
        ordered[key] = value
        if key == "model":
            ordered["run"] = run
    ordered.setdefault("run", run)
    ordered["warnings"] = [dict(w) for w in warnings]
    return ordered


def _get_file_size(file_path: Optional[str]) -> Optional[int]:
    """
    Get the size of a file in bytes.

    Args:
        file_path: Path to the file

    Returns:
        File size in bytes, or None if file doesn't exist
    """
    if not file_path:
        return None

    try:
        if os.path.exists(file_path):
            return os.path.getsize(file_path)
    except (OSError, FileNotFoundError):
        # File might have been moved or deleted, return None
        pass

    return None
