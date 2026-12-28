"""Warnings for meshes too coarse for a plate or a mode (nauo, W-MSH-006/007)."""

from pathlib import Path

import gmsh
import pytest

from ifc_structural_mechanics.api.structural_analysis import (
    analyze_ifc,
    create_meshing_config,
)
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.meshing.gmsh_geometry import GmshGeometryConverter
from ifc_structural_mechanics.meshing.gmsh_runner import GmshRunner
from ifc_structural_mechanics.meshing.mesh_density import coarse_mesh_warnings

ROOT = Path(__file__).parents[3]
DECK = ROOT / "tests" / "test_data" / "steel_frame_deck_plate.ifc"
SHELL = ROOT / "examples" / "blender" / "sliver_shell.ifc"
PLATE = "1GdOb5GATAcx4RuBbJLXtL"
COLUMNS = {"0V1AJp8jfCUAOitaBksYgX", "30iY1VJXbFXOKGZ5E0tPx0"}


def _warnings(path: Path, size: float, modes_matter: bool) -> dict:
    model = Extractor(str(path)).extract_model()
    model.analysis_warnings = []
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        config = create_meshing_config(size, 2, None)
        converter = GmshGeometryConverter(meshing_config=config, domain_model=model)
        converter.convert_model(model)
        converter._we_initialized_gmsh = False
        runner = GmshRunner(meshing_config=config)
        assert runner.run_meshing()
        runner._we_initialized_gmsh = False
        coarse_mesh_warnings(model, converter, modes_matter=modes_matter)
    finally:
        gmsh.finalize()
    return {
        w["code"]: w
        for w in model.analysis_warnings
        if w["code"] in ("W-MSH-006", "W-MSH-007")
    }


def test_a_deck_one_element_across_each_side_of_its_beam_is_warned_of():
    """balrobs's TC 5 at 1 m: the beam line splits the plate into two faces
    1 m wide, each about one element across; the columns of 3 elements are
    not warned of in a static analysis."""
    found = _warnings(DECK, 1.0, modes_matter=False)
    assert set(found) == {"W-MSH-006"}
    assert found["W-MSH-006"]["message"].startswith("2 face(s)")
    assert found["W-MSH-006"]["ifc_guids"] == [PLATE]


def test_columns_of_three_elements_are_warned_of_for_modes():
    found = _warnings(DECK, 1.0, modes_matter=True)
    assert set(found["W-MSH-007"]["ifc_guids"]) == COLUMNS


def test_half_a_metre_is_still_two_elements_across():
    found = _warnings(DECK, 0.5, modes_matter=True)
    assert set(found) == {"W-MSH-006"}


def test_a_quarter_metre_is_fine():
    assert _warnings(DECK, 0.25, modes_matter=True) == {}


def test_plates_joined_edge_to_edge_are_one_face():
    """sliver_shell's 420 plates, joined along every edge by curve
    connections between plates alone, are not 420 faces."""
    found = _warnings(SHELL, 1.0, modes_matter=False)
    assert int(found["W-MSH-006"]["message"].split(" ")[0]) <= 2


@pytest.mark.parametrize(
    "analysis_type, codes",
    [("linear_static", {"W-MSH-006"}), ("linear_buckling", {"W-MSH-006", "W-MSH-007"})],
)
def test_the_analysis_gives_them(tmp_path, analysis_type, codes):
    result = analyze_ifc(
        str(DECK),
        str(tmp_path),
        analysis_type=analysis_type,
        mesh_size=1.0,
    )
    given = {w["code"] for w in result["warnings"]} & {"W-MSH-006", "W-MSH-007"}
    assert given == codes
