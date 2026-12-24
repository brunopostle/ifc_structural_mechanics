"""
Test configuration for pytest.

This file is automatically loaded by pytest and contains configuration and fixtures
for the test suite.
"""

import faulthandler
import os
import shutil
import sys
from pathlib import Path

import pytest

# Add the src directory to the Python path so that we can import our package
src_dir = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_dir))


# Where a crash of the test process is reported: the real stderr, kept apart
# from pytest's capture as pytest's own faulthandler plugin keeps it
_CRASH_REPORT = None


def _report_crashes_after_gmsh():
    """Keep the Python traceback of a segmentation fault.

    gmsh 4.10, the lowest version allowed (CI's test-lowest-versions job),
    puts its own handler on SIGSEGV in gmsh.initialize(): a crash of the
    test process then printed only "Segmentation fault" and exit code 139,
    with no test or line (2026-11-30, 2026-12-01). faulthandler is put back
    after each gmsh.initialize(), which gives them again.
    """
    try:
        import gmsh
    except ImportError:
        return
    initialize = gmsh.initialize

    def initialize_and_report_crashes(*args, **kwargs):
        initialize(*args, **kwargs)
        if faulthandler.is_enabled():
            faulthandler.disable()
            faulthandler.enable(file=_CRASH_REPORT, all_threads=True)

    gmsh.initialize = initialize_and_report_crashes


def pytest_configure(config):
    """Register custom pytest markers."""
    global _CRASH_REPORT
    _CRASH_REPORT = os.fdopen(os.dup(sys.__stderr__.fileno()), "w")
    _report_crashes_after_gmsh()
    config.addinivalue_line(
        "markers", "integration: mark a test as an integration test"
    )
    config.addinivalue_line(
        "markers", "slow: marks tests as slow (deselect with '-m \"not slow\"')"
    )
    config.addinivalue_line(
        "markers", "openfoam: runs OpenFOAM v2606 (installed or by podman)"
    )


@pytest.fixture(autouse=True)
def results_match_their_schema(monkeypatch, request):
    """Validate every results.json a test writes against the JSON Schema.

    The schema is part of the contract with other tools, so a key added to
    the results without it fails here. Each load case's loads as given to
    the solver must also be the file's (``load_conversion``, 7fo, and
    ``self_weight_conversion``, h0j, each load combination's with its
    factors read again, hhi, and a modal analysis's
    ``mass_conversion``, gkd), so every
    model a test analyses checks the loads it has; a test that makes them
    differ on purpose is marked ``loads_differ``.
    """
    loads_differ = request.node.get_closest_marker("loads_differ") is not None
    from ifc_structural_mechanics.export import results_exporter
    from tests.helpers import check_results_schema

    write = results_exporter.ResultsExporter.write

    def checked(data, output_path):
        check_results_schema(data)
        reactions = data.get("global_reactions") or {}
        cases = {
            **(reactions.get("by_load_case") or {}),
            # Its factors read again too (hhi)
            **(reactions.get("by_load_combination") or {}),
        }
        for case, entry in cases.items():
            conversion = entry.get("load_conversion")
            assert (
                loads_differ or conversion is None or conversion["within_tolerance"]
            ), (
                f"The loads of {case} given to the solver are not the file's: "
                f"{conversion}"
            )
            weight = entry.get("self_weight_conversion")
            assert loads_differ or weight is None or weight["within_tolerance"], (
                f"The self-weight of {case} given to the solver is not the "
                f"file's members': {weight}"
            )
        mass = (data.get("modal") or {}).get("mass_conversion")
        assert (
            loads_differ or mass is None or mass["within_tolerance"]
        ), f"The mass given to the solver is not the file's members': {mass}"
        write(data, output_path)

    monkeypatch.setattr(
        results_exporter.ResultsExporter, "write", staticmethod(checked)
    )


BUILDING_02_IFC = (
    Path(__file__).parent.parent
    / "examples"
    / "analysis-models"
    / "ifcFiles"
    / "building_02.ifc"
)


@pytest.fixture(scope="session")
def building_02_run(tmp_path_factory):
    """Run building_02 through the full pipeline once for the whole session.

    The run takes over a minute, so every slow test shares it. Returns
    ``(result, output_dir)`` from ``analyze_ifc`` with a 2 m mesh. The file's
    ``Dead`` case is the self-weight; none is added.
    """
    if not BUILDING_02_IFC.exists():
        pytest.skip(f"IFC file not found: {BUILDING_02_IFC}")
    if shutil.which("ccx") is None:
        pytest.skip("CalculiX (ccx) not installed")

    from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

    output_dir = str(tmp_path_factory.mktemp("building_02"))
    result = analyze_ifc(
        ifc_path=str(BUILDING_02_IFC),
        output_dir=output_dir,
        mesh_size=2.0,
    )
    # Session fixtures run before the function fixture that checks every
    # results.json, so this one is checked here, on a sample: the whole
    # file (57 MB) took longer to validate than its analysis took to grow
    # with the fields of schema 1.13 (95 s for 45 MB, measured). Every
    # member has the same keys, so ten of each kind miss nothing
    results_path = Path(output_dir) / "results.json"
    if results_path.exists():
        import json

        from tests.helpers import check_results_schema

        data = json.loads(results_path.read_text())
        sample = dict(data)
        sample["members"] = [
            member
            for kind in ("curve", "surface")
            for member in [m for m in data["members"] if m["type"] == kind][:10]
        ]
        for key in ("connections", "supports"):
            if key in data:
                sample[key] = data[key][:10]
        check_results_schema(sample)
    return result, output_dir


@pytest.fixture(scope="session")
def building_02_model():
    """Domain model extracted from building_02, shared across the session."""
    if not BUILDING_02_IFC.exists():
        pytest.skip(f"IFC file not found: {BUILDING_02_IFC}")

    from ifc_structural_mechanics.ifc.extractor import Extractor

    return Extractor(str(BUILDING_02_IFC)).extract_model()


# Define a consistent temp directory
PERSISTENT_TEST_DIR = Path("/tmp/ifc_structural_analysis_tests")


@pytest.fixture(scope="function")
def persistent_temp_dir():
    """
    Fixture that provides a consistent temporary directory.
    The directory is cleared at the start of each test but preserved at the end.
    """
    # Create the directory if it doesn't exist
    PERSISTENT_TEST_DIR.mkdir(exist_ok=True)

    # Clear the directory contents but keep the directory itself
    for item in PERSISTENT_TEST_DIR.iterdir():
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()

    # Return the directory path for the test to use
    yield PERSISTENT_TEST_DIR

    # No cleanup code here - we want to preserve files after the test
    # Print message about where to find the artifacts
    print(f"\nTest artifacts preserved at: {PERSISTENT_TEST_DIR}")
