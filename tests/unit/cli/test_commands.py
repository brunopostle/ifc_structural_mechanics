"""
Unit tests for the CLI commands module.
"""

import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

# We'll use run_analyze from original commands.py to maintain compatibility
# Update these imports to match your enhanced implementation
from ifc_structural_mechanics.cli.commands import _display_result, cli, run_analyze
from ifc_structural_mechanics.utils.error_handling import (
    AnalysisError,
    MeshingError,
    ModelExtractionError,
)
from tests.helpers import json_cli_runner


@pytest.fixture(autouse=True)
def one_analysis_model():
    """The dummy files here are not read: each is one analysis model's."""
    with patch(
        "ifc_structural_mechanics.cli.commands.analysis_models",
        return_value=[{"global_id": "x", "name": None, "directory": "x"}],
    ):
        yield


class TestEnhancedCLICommands:
    """Test suite for enhanced CLI commands."""

    @pytest.fixture
    def runner(self):
        """Create a CLI test runner."""
        return CliRunner()

    @pytest.fixture
    def mock_analyze_ifc(self):
        """Create a mock for the analyze_ifc function with enhanced capabilities."""
        with patch(
            "ifc_structural_mechanics.api.structural_analysis.analyze_ifc"
        ) as mock:
            # Default successful result
            mock.return_value = {
                "status": "success",
                "warnings": [],
                "errors": [],
                "output_files": {
                    "results": "/path/to/results.frd",
                    "data": "/path/to/data.dat",
                    "message": "/path/to/message.msg",
                },
                "notes": ["Analysis enhanced with boundary conditions and loads"],
            }
            yield mock

    @pytest.fixture
    def temp_ifc_file(self, tmp_path):
        """Create a temporary IFC file for testing."""
        ifc_file = tmp_path / "test.ifc"
        ifc_file.write_text("Dummy IFC content")
        return str(ifc_file)

    @pytest.fixture
    def temp_output_dir(self, tmp_path):
        """Create a temporary output directory for testing."""
        output_dir = tmp_path / "output"
        output_dir.mkdir()
        return str(output_dir)

    def test_cli_help(self, runner):
        """Test that CLI help works."""
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "IFC Structural Analysis" in result.output
        assert "analyze" in result.output

    def test_analyze_help(self, runner):
        """Test that analyze command help works."""
        result = runner.invoke(cli, ["analyze", "--help"])
        assert result.exit_code == 0
        assert "Run structural analysis on an IFC file" in result.output
        assert "--output" in result.output
        assert "--analysis-type" in result.output
        assert "--mesh-size" in result.output

    def test_analyze_successful(self, mock_analyze_ifc, temp_ifc_file, temp_output_dir):
        """Test successful analysis run with enhanced analysis."""
        # We're going to test using a patched version of run_analyze
        # that uses our mock_analyze_ifc
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            exit_code = run_analyze(
                ifc_file=temp_ifc_file,
                output_dir=temp_output_dir,
                analysis_type="linear_static",
                mesh_size=0.1,
                verbose=False,
                json_output=False,
                map_entities=True,  # Use the enhanced analysis option
                gravity=False,
            )
            assert exit_code == 0  # Success

            # Verify enhanced analysis was called with correct parameters
            mock_analyze_ifc.assert_called_once_with(
                ifc_path=temp_ifc_file,
                output_dir=temp_output_dir,
                analysis_type="linear_static",
                mesh_size=0.1,
                verbose=False,
                gravity=False,
                calculix_timeout=None,  # no limit by default
                element_order=None,  # the file's, else 2
                strict_connections=False,
                open_sections="equivalent",
                num_modes=10,
                solver="spooles",
                local_mesh_sizes=None,
                combinations=None,
                load_cases=None,
                analysis_model=None,
                mass_from=None,
            )

    def test_analyze_custom_params(
        self, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """Test analysis with custom parameters."""
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            exit_code = run_analyze(
                ifc_file=temp_ifc_file,
                output_dir=temp_output_dir,
                analysis_type="linear_buckling",
                mesh_size=0.2,
                verbose=True,
                json_output=False,
                map_entities=True,
                gravity=False,
                solver="pardiso",
            )
            assert exit_code == 0  # Success

            # Verify enhanced analysis was called with correct parameters
            mock_analyze_ifc.assert_called_once_with(
                ifc_path=temp_ifc_file,
                output_dir=temp_output_dir,
                analysis_type="linear_buckling",
                mesh_size=0.2,
                verbose=True,
                gravity=False,
                calculix_timeout=None,  # no limit by default
                element_order=None,  # the file's, else 2
                strict_connections=False,
                open_sections="equivalent",
                num_modes=10,
                solver="pardiso",
                local_mesh_sizes=None,
                combinations=None,
                load_cases=None,
                analysis_model=None,
                mass_from=None,
            )

    def test_analyze_strict_connections(
        self, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """The strict-connections choice reaches the analysis."""
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            exit_code = run_analyze(
                ifc_file=temp_ifc_file,
                output_dir=temp_output_dir,
                strict_connections=True,
            )
            assert exit_code == 0
            assert mock_analyze_ifc.call_args.kwargs["strict_connections"] is True

    def test_analyze_open_sections(
        self, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """The choice of model for open sections reaches the analysis."""
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            exit_code = run_analyze(
                ifc_file=temp_ifc_file,
                output_dir=temp_output_dir,
                open_sections="user_element",
            )
            assert exit_code == 0
            assert mock_analyze_ifc.call_args.kwargs["open_sections"] == "user_element"

    def test_analyze_modal(self, mock_analyze_ifc, temp_ifc_file, temp_output_dir):
        """A modal analysis and its number of modes reach the analysis."""
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            exit_code = run_analyze(
                ifc_file=temp_ifc_file,
                output_dir=temp_output_dir,
                analysis_type="modal",
                num_modes=4,
            )
            assert exit_code == 0
            kwargs = mock_analyze_ifc.call_args.kwargs
            assert kwargs["analysis_type"] == "modal"
            assert kwargs["num_modes"] == 4

    def test_analyze_local_mesh_sizes(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """--mesh-size-at GLOBALID:SIZE reaches the analysis, by GlobalId."""
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            result = runner.invoke(
                cli,
                [
                    "analyze",
                    temp_ifc_file,
                    "--output",
                    temp_output_dir,
                    "--mesh-size-at",
                    "3n7$56nqP17902_7RCTidz:0.1",
                    "--mesh-size-at",
                    "11EltkHPv5uOArZ8quRgI_:0.25",
                ],
            )
        assert result.exit_code == 0, result.output
        assert mock_analyze_ifc.call_args.kwargs["local_mesh_sizes"] == {
            "3n7$56nqP17902_7RCTidz": 0.1,
            "11EltkHPv5uOArZ8quRgI_": 0.25,
        }

    def _analyze(self, runner, mock_analyze_ifc, temp_ifc_file, out, *options):
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            return runner.invoke(
                cli, ["analyze", temp_ifc_file, "--output", out, *options]
            )

    def test_analyze_mass_from(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """--mass-from NAME[:FACTOR] reaches a modal analysis; a name with a
        colon and no number after it is all name, with a factor of 1."""
        result = self._analyze(
            runner,
            mock_analyze_ifc,
            temp_ifc_file,
            temp_output_dir,
            "--analysis-type",
            "modal",
            "--mass-from",
            "Finishes",
            "--mass-from",
            "Live:0.3",
            "--mass-from",
            "Floor: screed",
        )
        assert result.exit_code == 0, result.output
        assert mock_analyze_ifc.call_args.kwargs["mass_from"] == {
            "Finishes": 1.0,
            "Live": 0.3,
            "Floor: screed": 1.0,
        }

    @pytest.mark.parametrize(
        "options, says",
        [
            (["--mass-from", "Live:0"], "must be positive"),
            (["--mass-from", "Live", "--mass-from", "Live:0.3"], "more than once"),
            (["--mass-from", ":0.3"], "names no load case"),
        ],
    )
    def test_analyze_refuses_a_bad_mass_from(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir, options, says
    ):
        result = self._analyze(
            runner,
            mock_analyze_ifc,
            temp_ifc_file,
            temp_output_dir,
            "--analysis-type",
            "modal",
            *options,
        )
        assert result.exit_code == 2
        assert says in result.output
        mock_analyze_ifc.assert_not_called()

    def test_analyze_mass_from_not_in_a_buckling_analysis(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        result = self._analyze(
            runner,
            mock_analyze_ifc,
            temp_ifc_file,
            temp_output_dir,
            "--analysis-type",
            "linear_buckling",
            "--mass-from",
            "Live",
        )
        assert result.exit_code == 2
        assert "--mass-from is for --analysis-type modal" in result.output
        mock_analyze_ifc.assert_not_called()

    def test_analyze_mass_from_in_a_static_analysis(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """For the earthquakes of the file, which only the analysis knows of:
        it refuses them in a file with none (E-LOD-012)."""
        self._analyze(
            runner,
            mock_analyze_ifc,
            temp_ifc_file,
            temp_output_dir,
            "--mass-from",
            "Live:0.3",
        )
        assert mock_analyze_ifc.call_args.kwargs["mass_from"] == {"Live": 0.3}

    def test_analyze_buckling_of_some_combinations(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """--combination and --case reach a buckling analysis, in order."""
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            result = runner.invoke(
                cli,
                [
                    "analyze",
                    temp_ifc_file,
                    "--output",
                    temp_output_dir,
                    "--analysis-type",
                    "linear_buckling",
                    "--combination",
                    "ULS 2",
                    "--combination",
                    "ULS 1",
                    "--case",
                    "Snow",
                ],
            )
        assert result.exit_code == 0, result.output
        kwargs = mock_analyze_ifc.call_args.kwargs
        assert kwargs["combinations"] == ["ULS 2", "ULS 1"]
        assert kwargs["load_cases"] == ["Snow"]
        assert "Combination:   ULS 2" in result.output

    def test_analyze_buckling_of_every_combination_by_default(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            result = runner.invoke(
                cli,
                [
                    "analyze",
                    temp_ifc_file,
                    "--output",
                    temp_output_dir,
                    "--analysis-type",
                    "linear_buckling",
                ],
            )
        assert result.exit_code == 0, result.output
        kwargs = mock_analyze_ifc.call_args.kwargs
        assert kwargs["combinations"] is None and kwargs["load_cases"] is None

    @pytest.mark.parametrize("option", ["--combination", "--case"])
    def test_a_choice_of_loads_is_for_buckling_only(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir, option
    ):
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            result = runner.invoke(
                cli,
                ["analyze", temp_ifc_file, "--output", temp_output_dir, option, "A"],
            )
        assert result.exit_code == 2
        assert "for --analysis-type linear_buckling" in result.output
        mock_analyze_ifc.assert_not_called()

    def test_analyze_without_local_mesh_sizes(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            result = runner.invoke(
                cli, ["analyze", temp_ifc_file, "--output", temp_output_dir]
            )
        assert result.exit_code == 0, result.output
        assert mock_analyze_ifc.call_args.kwargs["local_mesh_sizes"] is None

    @pytest.mark.parametrize(
        "value, says",
        [
            ("3n7$56nqP17902_7RCTidz", "is not GLOBALID:SIZE"),
            ("3n7$56nqP17902_7RCTidz:", "is not GLOBALID:SIZE"),
            (":0.1", "is not GLOBALID:SIZE"),
            ("3n7$56nqP17902_7RCTidz:fine", "is not GLOBALID:SIZE"),
            ("3n7$56nqP17902_7RCTidz:0", "must be positive"),
            ("3n7$56nqP17902_7RCTidz:-0.1", "must be positive"),
        ],
    )
    def test_analyze_refuses_a_bad_local_mesh_size(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir, value, says
    ):
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            result = runner.invoke(
                cli,
                [
                    "analyze",
                    temp_ifc_file,
                    "--output",
                    temp_output_dir,
                    "--mesh-size-at",
                    value,
                ],
            )
        assert result.exit_code == 2
        assert says in result.output
        mock_analyze_ifc.assert_not_called()

    def test_analyze_refuses_a_globalid_given_twice(
        self, runner, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            result = runner.invoke(
                cli,
                [
                    "analyze",
                    temp_ifc_file,
                    "--output",
                    temp_output_dir,
                    "--mesh-size-at",
                    "A:0.1",
                    "--mesh-size-at",
                    "A:0.2",
                ],
            )
        assert result.exit_code == 2
        assert "more than once" in result.output

    def test_analyze_with_warnings(
        self, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """Test analysis with warnings."""
        # Set up mock to return warnings
        mock_analyze_ifc.return_value = {
            "status": "success",
            "warnings": [
                {
                    "message": "Large displacement detected",
                    "severity": "warning",
                    "entity_type": "element",
                    "ccx_id": 42,
                    "domain_id": "beam_7",
                }
            ],
            "errors": [],
            "output_files": {"results": "/path/to/results.frd"},
            "notes": ["Analysis included warnings but completed successfully"],
        }

        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            exit_code = run_analyze(ifc_file=temp_ifc_file, output_dir=temp_output_dir)
            assert exit_code == 0  # Success with warnings is still success

    def test_warning_of_no_entity_type_names_none(self, capsys):
        """A warning has its keys whether it knows them or not."""
        _display_result(
            {
                "status": "success",
                "warnings": [
                    {"message": "m", "entity_type": None, "domain_id": "beam_7"}
                ],
            }
        )
        assert "Reference: entity beam_7" in capsys.readouterr().out

    def test_analyze_with_errors(
        self, mock_analyze_ifc, temp_ifc_file, temp_output_dir
    ):
        """Test analysis with errors."""
        # Set up mock to return errors
        mock_analyze_ifc.return_value = {
            "status": "failed",
            "warnings": [],
            "errors": [
                {
                    "message": "Negative jacobian in element",
                    "severity": "critical",
                    "entity_type": "element",
                    "ccx_id": 123,
                    "domain_id": "plate_3",
                }
            ],
            "output_files": {"message": "/path/to/message.msg"},
            "notes": ["Analysis failed with critical errors"],
        }

        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            mock_analyze_ifc,
        ):
            exit_code = run_analyze(ifc_file=temp_ifc_file, output_dir=temp_output_dir)
            assert exit_code == 1  # Failure due to errors in result

    def test_analyze_with_exception(self, temp_ifc_file, temp_output_dir):
        """Test handling of exceptions."""
        # Test ModelExtractionError
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            side_effect=ModelExtractionError("Failed to extract model"),
        ):
            exit_code = run_analyze(ifc_file=temp_ifc_file, output_dir=temp_output_dir)
            assert exit_code == 2  # Exit code for ModelExtractionError

        # Test MeshingError
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            side_effect=MeshingError("Meshing failed"),
        ):
            exit_code = run_analyze(ifc_file=temp_ifc_file, output_dir=temp_output_dir)
            assert exit_code == 3  # Exit code for MeshingError

        # Test AnalysisError with error details
        error_details = [
            {
                "message": "Zero pivot detected",
                "entity_type": "element",
                "ccx_id": 456,
                "domain_id": "beam_2",
            }
        ]
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            side_effect=AnalysisError(
                "Analysis calculation failed", error_details=error_details
            ),
        ):
            exit_code = run_analyze(ifc_file=temp_ifc_file, output_dir=temp_output_dir)
            assert exit_code == 4  # Exit code for AnalysisError


class TestJsonOutput:
    """--json-output prints one JSON document; it used to fail with exit code 99."""

    RESULT = {
        "status": "success",
        "warnings": [{"message": "a warning"}],
        "errors": [],
        "output_files": {"results_json": "out/results.json"},
        "mesh_statistics": {},
        # Python objects for callers of the API; not serialisable
        "model": object(),
        "parsed_results": {"displacement": [object()]},
    }

    def test_result_with_the_domain_model_is_printed(self, tmp_path):
        ifc_file = tmp_path / "model.ifc"
        ifc_file.write_text("ISO-10303-21;")
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            return_value=dict(self.RESULT),
        ):
            outcome = CliRunner().invoke(
                cli,
                [
                    "analyze",
                    str(ifc_file),
                    "--output",
                    str(tmp_path / "out"),
                    "--json-output",
                    "--no-report",
                ],
            )
        assert outcome.exit_code == 0, outcome.output
        printed = json.loads(outcome.output)
        assert printed["status"] == "success"
        assert printed["output_files"] == {"results_json": "out/results.json"}
        assert "model" not in printed and "parsed_results" not in printed


class TestEigenvaluesArePrinted:
    """Buckling factors and frequencies after the status (i8z)."""

    def _result(self, tmp_path, data):
        path = tmp_path / "results.json"
        path.write_text(json.dumps(data))
        return {"status": "success", "output_files": {"results_json": str(path)}}

    def test_buckling_factors_of_each_set(self, tmp_path, capsys):
        def modes(*factors):
            return [{"mode": i + 1, "factor": f} for i, f in enumerate(factors)]

        _display_result(
            self._result(
                tmp_path,
                {
                    "buckling": {
                        "load_sets": [
                            {"name": "ULS 1", "modes": modes(2.5, 4.0, 6.0, 9.0)},
                            {"name": "ULS 2", "modes": modes(1.68), "governing": True},
                        ]
                    }
                },
            )
        )
        out = capsys.readouterr().out
        assert "ULS 1  2.5, 4, 6\n" in out
        assert "9" not in out.split("ULS 1")[1].split("\n")[0]
        assert "ULS 2  1.68  (governing)" in out

    def test_frequencies(self, tmp_path, capsys):
        modes = [{"mode": i, "frequency_Hz": 10.0 * i} for i in range(1, 11)]
        _display_result(self._result(tmp_path, {"modal": {"modes": modes}}))
        out = capsys.readouterr().out
        assert "mode 1: 10 Hz" in out and "mode 6: 60 Hz" in out
        assert "mode 7" not in out
        assert "10 modes in results.json" in out

    def test_nothing_for_a_static_analysis(self, tmp_path, capsys):
        _display_result(self._result(tmp_path, {"load_cases": ["Dead"]}))
        out = capsys.readouterr().out
        assert "Buckling" not in out and "frequencies" not in out


class TestTheSolverOption:
    """--solver reaches the analysis (g0h)."""

    def _solver_given(self, tmp_path, *options):
        ifc_file = tmp_path / "model.ifc"
        ifc_file.write_text("ISO-10303-21;")
        with patch(
            "ifc_structural_mechanics.cli.commands.analyze_ifc",
            return_value={"status": "success", "output_files": {}},
        ) as analyze:
            outcome = CliRunner().invoke(
                cli,
                ["analyze", str(ifc_file), "--output", str(tmp_path / "out")]
                + list(options),
            )
        assert outcome.exit_code == 0, outcome.output
        return analyze.call_args.kwargs["solver"]

    def test_spooles_by_default(self, tmp_path):
        assert self._solver_given(tmp_path) == "spooles"

    def test_the_one_asked_for(self, tmp_path):
        assert self._solver_given(tmp_path, "--solver", "default") == "default"


class TestWindCommand:
    """``ifc-analysis wind`` passes its options on and reports each direction."""

    def _result(self, tmp_path):
        from ifc_structural_mechanics.wind.run import DirectionResult, MeshCheck

        checked = MeshCheck(
            bearing=270.0,
            load_case="Wind 270",
            case=tmp_path / "case_refine1",
            refine=1,
            surface_cell=0.2,
            finer_surface_cell=0.1,
            force=[1000.0, 0.0, 50.0],
            finer_force=[1070.0, 0.0, 50.0],
            change=0.07,
            converged=0.003,
            reused=False,
        )
        return DirectionResult(
            bearing=270.0,
            model_direction=0.0,
            case=tmp_path / "case",
            load_case="Wind 270",
            total_force=[1000.0, 0.0, 50.0],
            converged=0.002,
            reused=False,
            warnings=[{"code": "W-WND-001", "message": "no air"}],
            mesh_check=checked,
        )

    def test_options_reach_the_wind_run(self, tmp_path):
        ifc = tmp_path / "model.ifc"
        ifc.write_text("dummy")
        with (
            patch(
                "ifc_structural_mechanics.wind.backends.find_backend",
                return_value="backend",
            ) as backend,
            patch(
                "ifc_structural_mechanics.wind.run.wind_load_cases",
                return_value=[self._result(tmp_path)],
            ) as run,
        ):
            result = CliRunner().invoke(
                cli,
                [
                    "wind",
                    str(ifc),
                    "-o",
                    str(tmp_path / "out.ifc"),
                    "-d",
                    "270",
                    "-d",
                    "0",
                    "--backend",
                    "podman",
                    "--processes",
                    "2",
                    "--speed",
                    "30",
                    "--factor",
                    "2.6",
                    "--mesh-check",
                ],
            )
        assert result.exit_code == 0, result.output
        backend.assert_called_once_with("podman")
        assert run.call_args.kwargs["mesh_check"] is True
        assert "mesh check: the CFD force moved 7.0%" in result.output
        kwargs = run.call_args.kwargs
        assert kwargs["bearings"] == [270.0, 0.0]
        assert kwargs["factor"] == 2.6
        assert kwargs["settings"].speed == 30.0
        assert kwargs["settings"].processes == 2
        assert "Wind 270" in result.output and "W-WND-001" in result.output

    def test_without_directions_the_file_gives_them(self, tmp_path):
        ifc = tmp_path / "model.ifc"
        ifc.write_text("dummy")

        def run_writing_its_report(*args, **kwargs):
            # The run writes wind.json in the report directory; -j prints it
            report = tmp_path / "o_report"
            report.mkdir()
            (report / "wind.json").write_text(
                json.dumps({"directions": [{"load_case": "Wind 270"}]})
            )
            return [self._result(tmp_path)]

        with (
            patch("ifc_structural_mechanics.wind.backends.find_backend"),
            patch(
                "ifc_structural_mechanics.wind.run.wind_load_cases",
                side_effect=run_writing_its_report,
            ) as run,
        ):
            result = json_cli_runner().invoke(
                cli, ["wind", str(ifc), "-o", str(tmp_path / "o.ifc"), "-j"]
            )
        assert result.exit_code == 0, result.output
        assert run.call_args.kwargs["bearings"] is None
        assert run.call_args.kwargs["report"] is None
        report = json.loads(result.stdout)
        assert report["directions"][0]["load_case"] == "Wind 270"

    def test_the_report_goes_where_asked(self, tmp_path):
        ifc = tmp_path / "model.ifc"
        ifc.write_text("dummy")
        with (
            patch("ifc_structural_mechanics.wind.backends.find_backend"),
            patch(
                "ifc_structural_mechanics.wind.run.wind_load_cases",
                return_value=[self._result(tmp_path)],
            ) as run,
        ):
            result = CliRunner().invoke(
                cli,
                [
                    "wind",
                    str(ifc),
                    "-o",
                    str(tmp_path / "o.ifc"),
                    "--report",
                    str(tmp_path / "here"),
                ],
            )
        assert result.exit_code == 0, result.output
        assert run.call_args.kwargs["report"] == str(tmp_path / "here")
        assert f"The report is {tmp_path / 'here' / 'report.md'}" in result.output

    def test_a_wind_error_is_reported(self, tmp_path):
        from ifc_structural_mechanics.utils.error_handling import WindLoadError

        ifc = tmp_path / "model.ifc"
        ifc.write_text("dummy")
        with patch(
            "ifc_structural_mechanics.wind.backends.find_backend",
            side_effect=WindLoadError("no OpenFOAM", code="E-WND-007"),
        ):
            result = CliRunner().invoke(
                cli, ["wind", str(ifc), "-o", str(tmp_path / "o.ifc")]
            )
        assert result.exit_code == 1
        assert "E-WND-007" in result.output
