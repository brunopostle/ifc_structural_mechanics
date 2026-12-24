"""ifc-analysis analyze writes the report; ifc-analysis report writes it again
(94g.16)."""

import os

from click.testing import CliRunner

from ifc_structural_mechanics.cli.commands import cli

BEAM_01 = os.path.join(
    os.path.dirname(__file__),
    "..",
    "..",
    "examples",
    "analysis-models",
    "ifcFiles",
    "beam_01.ifc",
)


def test_analyze_writes_the_report(tmp_path):
    output = tmp_path / "out"
    run = CliRunner().invoke(
        cli, ["analyze", BEAM_01, "--output", str(output), "--mesh-size", "0.5"]
    )
    assert run.exit_code == 0, run.output
    report = output / "report" / "report.md"
    assert report.is_file()
    assert f"Report: {report}" in run.output
    text = report.read_text()
    assert "## Equilibrium" in text
    # Named from the file analysed
    assert "| 1 | tx, ty, tz" in text


def test_no_report(tmp_path):
    output = tmp_path / "out"
    run = CliRunner().invoke(
        cli,
        [
            "analyze",
            BEAM_01,
            "--output",
            str(output),
            "--mesh-size",
            "0.5",
            "--no-report",
        ],
    )
    assert run.exit_code == 0, run.output
    assert not (output / "report").exists()


def test_json_output_stays_json(tmp_path, capsys):
    """The report's messages go to standard error with --json-output."""
    import json

    from ifc_structural_mechanics.cli.commands import run_analyze

    code = run_analyze(BEAM_01, str(tmp_path / "out"), mesh_size=0.5, json_output=True)
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert json.loads(captured.out)["status"] == "success"
    assert "Report:" in captured.err


def test_report_command(tmp_path):
    output = tmp_path / "out"
    CliRunner().invoke(
        cli,
        [
            "analyze",
            BEAM_01,
            "--output",
            str(output),
            "--mesh-size",
            "0.5",
            "--no-report",
        ],
    )
    run = CliRunner().invoke(
        cli,
        ["report", str(output), "--no-pictures", "--report-dir", str(tmp_path / "rep")],
    )
    assert run.exit_code == 0, run.output
    assert "W-REP-001" in run.output
    assert (tmp_path / "rep" / "report.md").is_file()


def test_report_command_without_results(tmp_path):
    run = CliRunner().invoke(cli, ["report", str(tmp_path)])
    assert run.exit_code != 0
    assert "E-REP-001" in run.output
