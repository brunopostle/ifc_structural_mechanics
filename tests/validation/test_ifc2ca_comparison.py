"""The example models against IfcOpenShell's ifc2ca, run with Code_Aster now.

``TestCodeAsterReferences`` compares with the Code_Aster results shipped with
the models, which are as old as the files. These tests run ifc2ca (Salome and
Code_Aster in containers) on the same files and compare, case by case, each
support's reaction and each member's largest displacement.

They need an ifc2ca source tree that can run its images (``--salome-image`` and
``--engine``, IfcOpenShell PR 10537) and are skipped without one::

    IFC2CA_SRC=~/src/IfcOpenShell/src/ifc2ca pytest tests/validation/test_ifc2ca_comparison.py

``IFC2CA_ENGINE`` (``docker`` or ``podman``) chooses the container engine;
ifc2ca's own default is docker, or podman where only it is installed. The
Code_Aster image needs an AVX2 processor. A model takes about 30 s.

Our displacements are larger, for two reasons, neither of them torsion:
ifc2ca's Euler beams (``POU_D_E``) and Kirchhoff shells (DKT) leave out shear
deformation, which our B32R beams and S6 shells have; and ours are read on the
faces of the expanded elements, which move more than the axis where a member
turns. Each limit below is the measured difference with some margin
(2026-12-14, 0.5 m meshes on both sides).
"""

import json
import os
import shutil
import subprocess
import sys

import ifcopenshell
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

IFC_DIR = os.path.join("examples", "analysis-models", "ifcFiles")
IFC2CA_SRC = os.environ.get("IFC2CA_SRC")
MESH_SIZE = 0.5

pytestmark = [
    pytest.mark.skipif(shutil.which("ccx") is None, reason="CalculiX not installed"),
    pytest.mark.skipif(
        not IFC2CA_SRC, reason="IFC2CA_SRC (an ifc2ca source tree) not set"
    ),
    pytest.mark.skipif(
        not os.path.exists(os.path.join(IFC_DIR, "cantilever_01.ifc")),
        reason="example models submodule missing",
    ),
]


def _ifc2ca(ifc_path: str, mesh_size: float, *arguments: str) -> str:
    """Run the ifc2ca command line on a file; its standard output."""
    engine = os.environ.get("IFC2CA_ENGINE")
    command = [sys.executable, "-m", "ifc2ca", ifc_path, *arguments]
    if engine and arguments[0] in ("mesh", "run"):
        command += ["--engine", engine]
    process = subprocess.run(
        command,
        env=dict(os.environ, PYTHONPATH=os.path.expanduser(IFC2CA_SRC)),
        cwd=os.path.expanduser(IFC2CA_SRC),
        capture_output=True,
        text=True,
    )
    assert process.returncode == 0, (process.stdout[-3000:], process.stderr[-3000:])
    return process.stdout


def _code_aster_results(ifc_path: str, mesh_size: float) -> dict:
    """ifc2ca's displacements and reactions, as its JSON nests them."""
    output = _ifc2ca(
        ifc_path, mesh_size, "mesh", "--mesh-size", str(mesh_size), "--salome-image"
    )
    mesh = json.loads(output[output.index("{") :])["name"]
    _ifc2ca(ifc_path, mesh_size, "run", "--mesh", mesh)
    path = os.path.join(os.path.dirname(ifc_path), "ifc2ca.json")
    fields = ["Displacements", "Reactions"]
    _ifc2ca(
        ifc_path,
        mesh_size,
        "results",
        "--mesh",
        mesh,
        "--fields",
        *fields,
        "--format",
        "json",
        "-o",
        path,
    )
    with open(path) as fh:
        return json.load(fh)


def _model_frame(model) -> tuple:
    """Length and force scales to SI, and the rotation of ifc2ca's axes.

    ifc2ca gives its results in the file's units and in the axes of the
    analysis model's SharedPlacement; ours are in SI and project axes.
    """
    length = ifcopenshell.util.unit.calculate_unit_scale(model, "LENGTHUNIT")
    force = ifcopenshell.util.unit.calculate_unit_scale(model, "FORCEUNIT")
    rotation = np.eye(3)
    (analysis_model,) = model.by_type("IfcStructuralAnalysisModel")
    if analysis_model.SharedPlacement:
        placement = getattr(
            ifcopenshell.util.placement,
            "get_placement",
            getattr(ifcopenshell.util.placement, "get_local_placement", None),
        )
        rotation = np.asarray(placement(analysis_model.SharedPlacement))[:3, :3]
    return length, force, rotation


@pytest.fixture(scope="module")
def compared(tmp_path_factory):
    """Both analyses of a model, run once a module: name -> (ours, theirs, frame)."""
    runs = {}

    def run(name: str):
        if name not in runs:
            work = tmp_path_factory.mktemp(name)
            ifc_path = shutil.copy(os.path.join(IFC_DIR, f"{name}.ifc"), work)
            model = ifcopenshell.open(ifc_path)
            frame = _model_frame(model)
            theirs = _code_aster_results(ifc_path, MESH_SIZE / frame[0])
            output = str(work / "ism")
            result = analyze_ifc(ifc_path, output, mesh_size=MESH_SIZE)
            assert result["status"] == "success", result.get("errors")
            with open(os.path.join(output, "results.json")) as fh:
                runs[name] = (json.load(fh), theirs, frame)
        return runs[name]

    return run


# name, case, reaction tolerances (force, moment) as a fraction of the largest
# component, and each member's displacement as (lowest, highest) of ours over
# theirs. Members not named take the default.
CASES = [
    # Shear deflection of a stocky cantilever
    ("cantilever_01", "Dead", (0.005, 0.005), {"": (1.0, 1.04)}),
    # The slab's shell shear deflection; Column_01 leans with the wall, whose
    # shear deformation DKT leaves out (f6j). Moments only at point supports:
    # a line support's are about each of its points.
    (
        "structure_01",
        "Dead",
        (0.01, 0.03),
        {"": (1.0, 1.07), "Column_01": (1.0, 1.14)},
    ),
    # Main beams twist under the hinged secondaries: their faces move more
    # than their axis.
    (
        "grid_of_beams",
        "Dead",
        (0.01, 0.01),
        {"": (1.0, 1.05), "Beam_30x60_1": (1.1, 1.2), "Beam_30x60_2": (1.1, 1.2)},
    ),
    ("slab_01", "Dead", (0.01, 0.01), {"": (1.0, 1.03)}),
    # W10X30 columns and beam with the web's shear stiffness: shear adds 4 %
    # (pinned) to 18 % (fixed) to the beam's bending deflection, and moves the
    # moments at the feet by 10 %. ifc2ca skips the file's other case, whose
    # action is in no LOAD_GROUP.
    ("portal_01", "Dead", (0.01, 0.12), {"": (1.0, 1.15)}),
]


@pytest.mark.parametrize(
    "name, case, reaction_tolerance, displacement_ratio",
    CASES,
    ids=[c[0] for c in CASES],
)
def test_against_code_aster(
    compared, name, case, reaction_tolerance, displacement_ratio
):
    ours, theirs, (length, force, rotation) = compared(name)
    group = "by_load_case" if case in ours["load_cases"] else "by_load_combination"
    supports = {s["ifc_guid"]: s for s in ours["supports"]}
    members = {m["ifc_guid"]: m for m in ours["members"]}

    reactions = theirs["Reactions"][case]
    assert set(reactions) == set(supports)
    for guid, item in reactions.items():
        mine = supports[guid][group][case]
        their_force = rotation @ np.array([sum(item[k]) for k in ("FX", "FY", "FZ")])
        their_force *= force
        my_force = np.array([mine["fx_N"], mine["fy_N"], mine["fz_N"]])
        scale = np.max(np.abs(their_force))
        assert np.max(np.abs(my_force - their_force)) <= (
            reaction_tolerance[0] * scale
        ), (item["item"], my_force, their_force)
        if len(item["FX"]) == 1 and mine.get("mx_Nm") is not None:
            their_moment = rotation @ np.array([item[k][0] for k in ("MX", "MY", "MZ")])
            their_moment *= force * length
            my_moment = np.array([mine["mx_Nm"], mine["my_Nm"], mine["mz_Nm"]])
            scale = max(np.max(np.abs(their_moment)), 1e-9 * force * length)
            assert np.max(np.abs(my_moment - their_moment)) <= (
                reaction_tolerance[1] * scale + 1e-6
            ), (item["item"], my_moment, their_moment)

    displacements = theirs["Displacements"][case]
    assert set(displacements) == set(members)
    for guid, item in displacements.items():
        moved = np.array([item["DX"], item["DY"], item["DZ"]]) * length
        their_largest = float(np.max(np.linalg.norm(moved, axis=0)))
        my_largest = members[guid][group][case]["max_displacement_m"]
        low, high = displacement_ratio.get(item["item"], displacement_ratio[""])
        assert low * their_largest <= my_largest <= high * their_largest, (
            item["item"],
            my_largest,
            their_largest,
        )
