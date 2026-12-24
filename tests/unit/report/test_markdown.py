"""Markdown shared by the reports (94g.16)."""

from ifc_structural_mechanics.report.markdown import (
    escape,
    factor,
    front_matter,
    number,
    table,
)


class TestNumber:
    def test_four_significant_figures(self):
        assert number(12942.8925) == "12943"
        assert number(2.9304) == "2.930"
        assert number(0.000427927) == "0.0004279"

    def test_never_scientific(self):
        assert "e" not in number(4.8e-8, 2)
        assert number(4.8e-8, 2) == "0.000000048"

    def test_unknown_is_not_zero(self):
        assert number(None) == "n/c"

    def test_decimals_of_the_largest_in_the_column(self):
        """Solver noise beside real values rounds to nothing and prints 0."""
        assert number(5.2e-5, reference=16.7) == "0"
        assert number(0.2332, reference=16.7) == "0.23"
        assert number(-0.001, reference=16.7) == "0"

    def test_factors_as_given(self):
        assert factor(1.35) == "1.35"
        assert factor(1.0) == "1"
        assert factor(0.9) == "0.9"


class TestTable:
    def test_pipe_table(self):
        assert table(("A", "B"), [(1, "x|y")]) == [
            "| A | B |",
            "|---|----|",
            "| 1 | x\\|y |",
            "",
        ]

    def test_dashes_follow_the_longest_cell(self):
        """pandoc makes a wide table's columns as wide as their dashes."""
        lines = table(("Support", "Fx"), [("Connection_06", "1.0")])
        assert lines[1] == "|" + "-" * 13 + "|---|"

    def test_escape(self):
        assert escape("a|b") == "a\\|b"


class TestFrontMatter:
    def test_a4_by_default(self):
        text = "\n".join(front_matter())
        assert "papersize: a4" in text
        assert "margin=20mm" in text
        assert "\\floatplacement{figure}{H}" in text

    def test_letter(self):
        text = "\n".join(front_matter(letter=True))
        assert "papersize: letter" in text
        assert "margin=0.75in" in text
