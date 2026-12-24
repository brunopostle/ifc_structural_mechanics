"""Markdown for the reports: pandoc's front matter, numbers and tables.

The reports (``ifc-analysis analyze`` and ``ifc-analysis wind``) are Markdown
so that pandoc or any converter turns them into PDF or Word, and so that they
read as they are in an editor or on GitHub.
"""

import math
from typing import Iterable, List, Optional, Sequence


def front_matter(letter: bool = False) -> List[str]:
    """pandoc's metadata: the paper, narrow margins, and the pictures as wide
    as the text and held under their headings, so that ``pandoc report.md
    -o report.pdf`` needs nothing more. Other Markdown readers show or skip
    it.

    Args:
        letter: US Letter with 0.75 in margins; else A4 with 20 mm ones.
    """
    return [
        "---",
        f"papersize: {'letter' if letter else 'a4'}",
        f"geometry: margin={'0.75in' if letter else '20mm'}",
        "header-includes:",
        "  - |",
        "    ```{=latex}",
        "    \\usepackage{float}",
        "    \\floatplacement{figure}{H}",
        "    \\setkeys{Gin}{width=\\linewidth}",
        "    ```",
        "---",
        "",
    ]


def escape(text: object) -> str:
    """Text for a table cell: a ``|`` would end the cell."""
    return str(text).replace("|", "\\|")


def number(value: Optional[float], digits: int = 4, reference: float = 0.0) -> str:
    """A value to *digits* significant figures, never in scientific notation.

    Args:
        value: The value, None for one that is not known (printed ``n/c``).
        digits: Significant figures, of the value or of *reference*.
        reference: The largest size of the values it is printed among, which
            then all have its decimals: a value that rounds to nothing beside
            it (rounding in the solver) is printed 0.
    """
    if value is None:
        return "n/c"
    size = abs(reference) if reference else abs(value)
    if value == 0 or size < 1e-12:
        return "0"
    decimals = max(0, digits - 1 - math.floor(math.log10(size)))
    text = f"{value:.{decimals}f}"
    return "0" if float(text) == 0 else text


def factor(value: float) -> str:
    """A factor as it was given: 1.35, 1, 0.9."""
    return f"{value:g}"


def table(headings: Sequence[str], rows: Iterable[Sequence[object]]) -> List[str]:
    """A pipe table, then an empty line.

    The dashes under each heading are as many as the column's longest cell:
    pandoc makes the columns of a wide table as wide as their dashes, so
    that a long name is not squeezed into a column of the same width as a
    number. Other readers ignore them.
    """
    cells = [[escape(c) for c in row] for row in rows]
    head = [escape(h) for h in headings]
    widths = [
        max([3, len(head[i])] + [len(row[i]) for row in cells if i < len(row)])
        for i in range(len(head))
    ]
    lines = [
        "| " + " | ".join(head) + " |",
        "|" + "|".join("-" * w for w in widths) + "|",
    ]
    lines += ["| " + " | ".join(row) + " |" for row in cells]
    return lines + [""]
