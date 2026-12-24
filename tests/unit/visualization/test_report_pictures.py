"""The pictures of the analysis report (94g.16); skipped where PyVista cannot
render (CI runs this directory under Xvfb and fails on a skip)."""

import os

import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc
from ifc_structural_mechanics.report import write_report

EXAMPLES = os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "examples", "analysis-models"
)
BEAM_01 = os.path.join(EXAMPLES, "ifcFiles", "beam_01.ifc")
CANTILEVER_01 = os.path.join(EXAMPLES, "ifcFiles", "cantilever_01.ifc")


@pytest.fixture(autouse=True)
def _can_render():
    pv = pytest.importorskip("pyvista")
    try:
        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        plotter.screenshot()
        plotter.close()
    except Exception as error:  # noqa: BLE001 - any failure means no rendering
        pytest.skip(f"PyVista cannot render here: {error}")


def _analyse(path, directory, **kwargs):
    result = analyze_ifc(ifc_path=path, output_dir=str(directory), **kwargs)
    assert result["status"] == "success", result.get("errors")
    return directory


def test_static_pictures(tmp_path):
    output = _analyse(BEAM_01, tmp_path / "beam", mesh_size=0.5)
    build = write_report(output, ifc_path=BEAM_01)
    assert build.warnings == []
    assert build.pictures == [
        "pictures/loads_dead.png",
        "pictures/deformed.png",
        "pictures/Mf1.png",
    ]
    text = build.path.read_text()
    for picture in build.pictures:
        assert (build.path.parent / picture).stat().st_size > 1000
        assert f"]({picture})" in text


def test_modal_pictures(tmp_path):
    output = _analyse(
        CANTILEVER_01, tmp_path / "modal", mesh_size=0.5, analysis_type="modal"
    )
    build = write_report(output)
    assert build.warnings == []
    assert build.pictures == [
        "pictures/mode_1.png",
        "pictures/mode_2.png",
        "pictures/mode_3.png",
    ]


def test_pictures_of_an_earlier_build_are_replaced(tmp_path):
    output = _analyse(BEAM_01, tmp_path / "beam", mesh_size=0.5)
    stale = output / "report" / "pictures" / "old.png"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"x")
    write_report(output)
    assert not stale.exists()
