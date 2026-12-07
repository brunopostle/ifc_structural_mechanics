"""A file the IFC reader had to leave parts of is refused (E-IFC-010).

balrobs (2026-12-07) wrote an IFCCONNECTIONCURVEECCENTRICITY, which IFC4 does
not have, into an IFC4 file. IfcOpenShell left it out and emptied the
relation's ConnectionGeometry, saying so only in its own log, and the
eccentric connection was analysed as a centric one without a word.
"""

import os

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.ifc.extractor import Extractor  # noqa: E402
from ifc_structural_mechanics.ifc.reading import (  # noqa: E402
    open_ifc,
    reader_errors,
)
from ifc_structural_mechanics.utils.error_handling import (  # noqa: E402
    ModelExtractionError,
)

BEAM_01 = os.path.join("examples", "analysis-models", "ifcFiles", "beam_01.ifc")


def _with_unknown_entity(tmp_path) -> str:
    """beam_01 with an entity IFC4 does not have, as balrobs wrote it."""
    with open(BEAM_01) as fh:
        text = fh.read()
    head, tail = text.rsplit("ENDSEC;", 1)
    head = head.rstrip() + (
        "\n#999990=IFCCARTESIANPOINT((0.,0.,0.));"
        "\n#999991=IFCVERTEXPOINT(#999990);"
        "\n#999992=IFCCONNECTIONCURVEECCENTRICITY(#999991,#999991,0.,0.,320.);\n"
    )
    path = tmp_path / "unknown_entity.ifc"
    path.write_text(head + "ENDSEC;" + tail)
    return str(path)


def test_an_entity_not_in_the_schema_stops_the_analysis(tmp_path):
    path = _with_unknown_entity(tmp_path)
    with pytest.raises(ModelExtractionError) as raised:
        Extractor(path)
    assert raised.value.code == "E-IFC-010"
    assert "IFCCONNECTIONCURVEECCENTRICITY" in str(raised.value)
    assert "IFC4" in str(raised.value)


def test_analyze_ifc_raises_it(tmp_path):
    from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

    with pytest.raises(ModelExtractionError, match="E-IFC-010"):
        analyze_ifc(
            ifc_path=_with_unknown_entity(tmp_path), output_dir=str(tmp_path / "o")
        )


def test_check_reports_it(tmp_path):
    from click.testing import CliRunner

    from ifc_structural_mechanics.cli.commands import cli

    result = CliRunner().invoke(cli, ["check", _with_unknown_entity(tmp_path)])
    assert result.exit_code != 0
    assert "E-IFC-010" in result.output


def test_an_earlier_read_is_not_taken_for_this_one(tmp_path):
    """IfcOpenShell's log is the process's: what another read left in it is
    not this file's."""
    ifcopenshell.open(_with_unknown_entity(tmp_path))
    assert open_ifc(BEAM_01).by_type("IfcStructuralCurveMember")


def test_reader_errors_without_level_and_time():
    log = (
        "[error] [2026-12-07 20:21:46] Entity with name 'IFCX' not found in "
        "schema 'IFC4' at offset 306\n"
        "[warning] [2026-12-07 20:21:46] something else\n"
    )
    assert reader_errors(log) == [
        "Entity with name 'IFCX' not found in schema 'IFC4' at offset 306"
    ]
