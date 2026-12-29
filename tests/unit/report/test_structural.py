"""The report of a structural analysis from results.json (94g.16)."""

import copy
import csv
import json
import os
import shutil

import pytest

from ifc_structural_mechanics.report import write_report
from ifc_structural_mechanics.report.markdown import escape
from ifc_structural_mechanics.report.structural import (
    Results,
    largest,
    report_text,
    support_extremes,
)
from ifc_structural_mechanics.utils.error_handling import ReportError

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..")
EXAMPLE = os.path.join(ROOT, "docs", "examples", "beam_01_results.json")
BEAM_01 = os.path.join(ROOT, "examples", "analysis-models", "ifcFiles", "beam_01.ifc")
SLAB_01 = os.path.join(ROOT, "examples", "analysis-models", "ifcFiles", "slab_01.ifc")


@pytest.fixture
def data():
    with open(EXAMPLE) as f:
        return json.load(f)


@pytest.fixture
def output_dir(tmp_path):
    shutil.copy(EXAMPLE, tmp_path / "results.json")
    return tmp_path


def _sections(text: str):
    return [line[3:] for line in text.splitlines() if line.startswith("## ")]


class TestStatic:
    def test_sections(self, data):
        text = report_text(Results(data))
        assert _sections(text) == [
            "Summary",
            "Analysis",
            "Loads",
            "Equilibrium",
            "Displacements",
            "Support reactions",
            "Members",
            "Pictures",
            "Warnings",
            "Limits",
            "Appendix A: members",
        ]

    def test_opens_with_pandoc_front_matter(self, data):
        text = report_text(Results(data))
        assert text.startswith("---\npapersize: a4\n")
        assert "# Structural analysis: beam_01.ifc" in text

    def test_combinations_with_their_factors(self, data):
        text = report_text(Results(data))
        assert "| DCon1 |  | 1.5 Dead |" in text

    def test_largest_displacement_names_member_and_result(self, data):
        results = Results(data)
        value, member, name = largest(
            results, results.members, ("max_displacement_m",), results.result_names()
        )
        assert name in ("DCon1", "DCon2")
        assert value == pytest.approx(0.0006418905, rel=1e-6)
        assert "Largest displacement: 0.6419 mm" in report_text(results)

    def test_ids_without_names_names_with(self, data):
        member = data["members"][0]["id"]
        assert f"| {member} |" in report_text(Results(data))
        named = report_text(Results(data, {member: "Main beam"}))
        assert "| Main beam |" in named
        assert f"| {member} |" not in named

    def test_shared_names_are_ids(self, data):
        """Every support named "Unnamed" says nothing: they are labelled by id."""
        names = {s["ifc_guid"]: "Unnamed" for s in data["supports"]}
        text = report_text(Results(data, names))
        assert "| Unnamed |" not in text
        for s in data["supports"]:
            assert f"| {escape(s['id'])} |" in text

    def test_one_result_needs_no_brackets(self, data):
        data["load_combinations"] = []
        data["global_reactions"].pop("by_load_combination", None)
        text = report_text(Results(data))
        reactions = text.split("## Support reactions")[1].split("## Members")[0]
        rows = reactions.split("| No. | Fx (kN)")[1].splitlines()[2:]
        rows = [row for row in rows if row.startswith("|")]
        assert len(rows) == 2 and not any("(" in row for row in rows)
        assert "under Dead." in reactions
        assert "the most in" not in text
        assert "of the load (see Equilibrium)" in text

    def test_several_results_largest_and_smallest_rows(self, data):
        """Each support's key apart, its reactions on two rows by number."""
        text = report_text(Results(data))
        reactions = text.split("## Support reactions")[1].split("## Members")[0]
        assert "| No. | Support | Holds | At x, y, z (m) |" in reactions
        assert "| 1 | largest | " in reactions
        assert "|  | smallest | " in reactions
        assert "21.62 (DCon1)" in reactions and "14.41 (Dead)" in reactions

    def test_the_same_under_every_result_is_all(self, data):
        support = data["supports"][0]
        for values in list(support["by_load_case"].values()) + list(
            support["by_load_combination"].values()
        ):
            values["fx_N"] = 1000.0
        assert "1.000 (all)" in report_text(Results(data))

    def test_appendix_of_many_members_lists_the_largest(self, data):
        member = data["members"][0]
        many = []
        for i in range(60):
            m = copy.deepcopy(member)
            m["id"] = m["ifc_guid"] = f"m{i}"
            for values in list(m["by_load_case"].values()) + list(
                m["by_load_combination"].values()
            ):
                values["max_displacement_m"] = i * 1e-3
            many.append(m)
        data["members"] = many
        appendix = report_text(Results(data)).split("## Appendix A")[1]
        assert "of the 60 curve members" in appendix
        assert "| m59 |" in appendix and "| m50 |" in appendix
        assert "| m30 |" not in appendix

    def test_support_extremes_over_every_result(self, data):
        results = Results(data)
        support = results.supports[0]
        hi, hi_name, lo, lo_name = support_extremes(results, support)["fz_N"]
        assert hi == pytest.approx(21621.74625)
        assert hi_name == "DCon1"
        assert lo == pytest.approx(14414.4975)
        assert lo_name == "Dead"

    def test_no_limits_said_so(self, data):
        assert "No limits were given" in report_text(Results(data))

    def test_limits_and_failures(self, data):
        data["limits"] = {"max_displacement_m": 0.0005}
        data["members"][0]["status"] = "fail"
        text = report_text(Results(data))
        assert "1 member over one" in text
        assert "| Status |" in text

    def test_absent_moment_is_not_zero(self, data):
        support = data["supports"][0]
        support["moments"] = "not_computed"
        for values in list(support["by_load_case"].values()) + list(
            support["by_load_combination"].values()
        ):
            for key in ("mx_Nm", "my_Nm", "mz_Nm"):
                values.pop(key)
        text = report_text(Results(data))
        assert "n/c" in text
        assert "moments not computed" in text

    def test_warnings_with_codes(self, data):
        text = report_text(Results(data))
        for w in data["warnings"]:
            assert f"**{w['code']}**" in text

    def test_load_conversion_that_differs_is_marked(self, data):
        entry = data["global_reactions"]["by_load_case"]["Dead"]
        entry["load_conversion"]["within_tolerance"] = False
        assert "**differs**" in report_text(Results(data))


class TestModalAndBuckling:
    def test_modal(self, data):
        data = copy.deepcopy(data)
        data["analysis_type"] = "modal"
        data["load_cases"] = []
        data["load_combinations"] = []
        data["supports"] = []
        data["modal"] = {
            "mass_source": "materials",
            "modes": [
                {
                    "mode": 1,
                    "frequency_Hz": 4.913,
                    "period_s": 0.2035,
                    "effective_mass_kg": {"x": 800.0, "y": 0.0, "z": 0.0},
                },
                {
                    "mode": 2,
                    "frequency_Hz": 5.317,
                    "period_s": 0.1881,
                    "effective_mass_kg": {"x": 0.0, "y": 900.0, "z": 0.0},
                },
            ],
            "total_effective_mass_kg": {"x": 1000.0, "y": 1000.0, "z": 1000.0},
            "mass_conversion": {"written_mass_kg": 1000.0},
        }
        text = report_text(Results(data))
        sections = _sections(text)
        assert "Natural frequencies" in sections
        assert "Loads" not in sections and "Appendix A: members" not in sections
        assert "| 1 | 4.913 | 0.2035 | 80.0% (80.0%) |" in text
        assert "| 2 | 5.317 | 0.1881 | 0.0% (80.0%) | 90.0% (90.0%) |" in text
        assert "Lowest natural frequency: 4.913 Hz" in text
        assert "supports" not in text.split("## Analysis")[0]

    def test_buckling(self, data):
        data = copy.deepcopy(data)
        data["analysis_type"] = "linear_buckling"
        data["buckling"] = {
            "reference_load_case": "ULS1",
            "modes": [{"mode": 1, "factor": 164.4}, {"mode": 2, "factor": 200.9}],
            "load_sets": [
                {
                    "name": "ULS1",
                    "kind": "load_combination",
                    "governing": True,
                    "modes": [{"mode": 1, "factor": 164.4}],
                },
                {
                    "name": "ULS2",
                    "kind": "load_combination",
                    "governing": False,
                    "modes": [{"mode": 1, "factor": -3.0}],
                },
            ],
        }
        text = report_text(Results(data))
        assert "| ULS1 | load combination | 164.4 | **yes** |" in text
        assert "| ULS2 | load combination | none positive |  |" in text
        assert "Lowest buckling factor: 164.4, of ULS1" in text


class TestWriteReport:
    def test_writes_report_and_tables(self, output_dir):
        build = write_report(output_dir, draw_pictures=False)
        assert build.path == output_dir / "report" / "report.md"
        assert build.path.read_text().startswith("---\n")
        names = sorted(p.name for p in build.tables)
        assert names == ["members.csv", "support_reactions.csv"]
        with open(output_dir / "report" / "tables" / "support_reactions.csv") as f:
            rows = list(csv.reader(f))
        # Two supports, each under one case and two combinations
        assert len(rows) == 1 + 2 * 3
        assert rows[0][:4] == ["Support", "GlobalId", "Uncertainty", "Result"]

    def test_without_pictures_is_a_warning_in_the_report(self, output_dir):
        build = write_report(output_dir, draw_pictures=False)
        assert [w["code"] for w in build.warnings] == ["W-REP-001"]
        assert "No pictures:" in build.path.read_text()
        assert "`W-REP-001`" in build.path.read_text()

    def test_names_from_the_file_analysed(self, output_dir):
        build = write_report(output_dir, ifc_path=BEAM_01, draw_pictures=False)
        text = build.path.read_text()
        assert "| 1 | all six |" in text  # support named 1 in the file

    def test_another_file_is_refused(self, output_dir):
        with pytest.raises(ReportError) as raised:
            write_report(output_dir, ifc_path=SLAB_01, draw_pictures=False)
        assert raised.value.code == "E-REP-002"

    def test_no_results_is_an_error(self, tmp_path):
        with pytest.raises(ReportError) as raised:
            write_report(tmp_path, draw_pictures=False)
        assert raised.value.code == "E-REP-001"

    def test_another_major_version_is_refused(self, output_dir):
        data = json.loads((output_dir / "results.json").read_text())
        data["schema_version"] = "2.0"
        (output_dir / "results.json").write_text(json.dumps(data))
        with pytest.raises(ReportError) as raised:
            write_report(output_dir, draw_pictures=False)
        assert raised.value.code == "E-REP-001"

    def test_same_results_same_report(self, output_dir, tmp_path):
        first = write_report(output_dir, draw_pictures=False).path.read_text()
        second = write_report(
            output_dir, report_dir=tmp_path / "again", draw_pictures=False
        ).path.read_text()
        assert first == second


class TestUncertainty:
    """Pset_Uncertainty, read from the file analysed (94g.50)."""

    MEMBER = "0ae5fB0sH3BQbUobwBTsv2"
    SUPPORT = "3WO_dPG_D85e93$T8UVZYm"

    @pytest.fixture
    def marked(self, output_dir):
        import hashlib

        import ifcopenshell
        import ifcopenshell.api.pset

        ifc = ifcopenshell.open(BEAM_01)
        for guid, properties in (
            (
                self.MEMBER,
                {
                    "UncertaintyBasis": "ASSESSMENT",
                    "UncertaintyDescription": "Joist size from the span tables",
                    "LinearUncertainty": 25.0,
                },
            ),
            (self.SUPPORT, {"UncertaintyBasis": "ESTIMATE"}),
        ):
            pset = ifcopenshell.api.pset.add_pset(
                ifc, product=ifc.by_guid(guid), name="Pset_Uncertainty"
            )
            ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=properties)
        path = output_dir / "beam_01_marked.ifc"
        ifc.write(str(path))
        # The results are of this file
        data = json.loads((output_dir / "results.json").read_text())
        data["run"]["input_file"]["sha256"] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        (output_dir / "results.json").write_text(json.dumps(data))
        return path

    def test_listed_and_marked(self, output_dir, marked):
        build = write_report(output_dir, ifc_path=marked, draw_pictures=False)
        text = build.path.read_text()
        assert "Uncertainty" in _sections(text)
        assert _sections(text).index("Uncertainty") == 2  # after Analysis
        assert "the file marks 1 member and 1 connection as uncertain" in text
        section = text.split("## Uncertainty")[1].split("\n## ")[0]
        assert (
            f"| 1 (`{self.MEMBER}`) | member | ASSESSMENT | Joist size from the "
            "span tables | 25 |" in section
        )
        assert "| ESTIMATE |" in section
        assert "Linear (mm)" in section
        appendix = text.split("## Appendix A")[1]
        assert "| 1\u00a0\u2020 |" in appendix
        with open(output_dir / "report" / "tables" / "members.csv") as f:
            rows = list(csv.reader(f))
        assert rows[1][2] == "ASSESSMENT"

    def test_none_marked(self, output_dir):
        text = write_report(
            output_dir, ifc_path=BEAM_01, draw_pictures=False
        ).path.read_text()
        assert "Uncertainty" not in _sections(text)
        assert "the file marks no member, connection or load" in text
        assert "\u2020" not in text

    def test_not_read_without_the_file(self, data):
        text = report_text(Results(data))
        assert "Uncertainty: not read" in text
