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
    """Text for a table cell or a line: a ``|`` would end the cell, and a
    ``$`` (in GlobalIds) outside a code span would start TeX maths in pandoc."""
    parts = str(text).replace("|", "\\|").split("`")
    return "`".join(
        part if i % 2 else part.replace("$", "\\$") for i, part in enumerate(parts)
    )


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


# pandoc's line (--columns): a table with a longer line is as wide as the
# text, its columns sharing it by their dashes
LINE = 72


def _widths(head: Sequence[str], cells: Sequence[Sequence[str]]) -> List[int]:
    """The dashes of each column: as many as its longest cell while the
    table fits in ``LINE``; else each column has its longest word (which
    cannot wrap) and the rest of the line is shared out by how much longer
    the columns' longest cells are."""
    n = len(head)
    column = [[row[i] for row in cells if i < len(row)] for i in range(n)]

    def longest_word(texts: Sequence[str]) -> int:
        return max([0] + [len(w) for t in texts for w in t.split()])

    # A heading wraps, so only its longest word counts
    need = [max(3, longest_word([head[i]] + column[i])) for i in range(n)]
    want = [max([need[i]] + [len(c) for c in column[i]]) for i in range(n)]
    if sum(want) <= LINE or sum(need) >= LINE:
        return want if sum(want) <= LINE else need
    spare = LINE - sum(need)
    extra = [w - k for w, k in zip(want, need)]
    total = sum(extra)
    return [k + (spare * e) // total for k, e in zip(need, extra)]


def table(headings: Sequence[str], rows: Iterable[Sequence[object]]) -> List[str]:
    """A pipe table, then an empty line.

    The dashes under each heading say how wide each column is: pandoc makes
    the columns of a wide table share the text by their dashes. A column
    whose longest cell is a word that cannot wrap (a GlobalId) is given its
    length first, else it runs into the next column; a heading wraps, so
    only its longest word counts (``_widths()``). Other readers ignore them.
    """
    cells = [[escape(c) for c in row] for row in rows]
    head = [escape(h) for h in headings]
    widths = _widths(head, cells)
    lines = [
        "| " + " | ".join(head) + " |",
        "|" + "|".join("-" * w for w in widths) + "|",
    ]
    lines += ["| " + " | ".join(row) + " |" for row in cells]
    return lines + [""]
