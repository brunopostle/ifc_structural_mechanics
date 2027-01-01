"""The results at the nodes of a CalculiX result file, as arrays (40dt.5).

A result object per node and load case, as ``ResultsParser`` makes, is most of
the time and the memory of an earthquake's modes: dozens of sets of results on
every node. This reads each set into arrays at once.
"""

import mmap
import re
from typing import Dict, Iterable, List, NamedTuple, Tuple

import numpy as np

from ..utils.error_handling import ResultProcessingError

# A data line is " -1", a node number in 10 characters and 12 to a value
_VALUES_AT, _WIDTH = 13, 12
# An exponent of three digits, as Windows builds write: a number is then 12 or
# 13 wide, and a positive one has no space before it
_LONG_EXPONENT = re.compile(rb"(E[+-]\d{3})")
_ROW_START = re.compile(rb"^ -1(.{10})", re.MULTILINE)


class NodeValues(NamedTuple):
    """One set of results: the nodes, ascending, and a row of values of each."""

    nodes: np.ndarray
    values: np.ndarray


def _in_columns(data: bytes) -> "NodeValues | None":
    """Lines all of one length with values of 12 characters; None for others."""
    length = data.find(b"\n") + 1
    count, rest = divmod(length - 1 - _VALUES_AT, _WIDTH)
    if length <= _VALUES_AT or rest or count < 1 or len(data) % length:
        return None
    text = np.frombuffer(data, dtype="S1").reshape(-1, length)
    if (
        not (text[:, -1] == b"\n").all()
        or not (text[:, :3] == [b" ", b"-", b"1"]).all()
    ):
        return None
    nodes = np.ascontiguousarray(text[:, 3:_VALUES_AT]).view("S10").ravel()
    values = np.ascontiguousarray(text[:, _VALUES_AT:-1]).view(f"S{_WIDTH}")
    try:
        return NodeValues(nodes.astype(np.int64), values.astype(float))
    except ValueError:
        return None


def _long_exponents(data: bytes) -> "NodeValues | None":
    """Lines whose every exponent has three digits; None for others."""
    rows = data.count(b"\n")
    if data.count(b"E") != len(_LONG_EXPONENT.findall(data)):
        return None
    spaced = _LONG_EXPONENT.sub(rb"\1 ", _ROW_START.sub(rb"\1 ", data))
    try:
        numbers = np.array(spaced.split(), dtype=float)
    except ValueError:
        return None
    if not rows or len(numbers) % rows or data.count(b"E") != len(numbers) - rows:
        return None
    table = numbers.reshape(rows, -1)
    return NodeValues(table[:, 0].astype(np.int64), table[:, 1:])


def _by_line(data: bytes) -> NodeValues:
    """Lines in any other form, as ``ResultsParser`` reads them."""
    from .results_parser import _parse_frd_data_lines

    nodes, rows = _parse_frd_data_lines(data.decode().splitlines())
    if len({len(row) for row in rows}) != 1:
        raise ResultProcessingError(
            "The lines of a set of results in the result file do not all have "
            "the same number of values.",
            code="E-RES-001",
        )
    return NodeValues(np.array([int(n) for n in nodes]), np.array(rows, dtype=float))


def read_node_values(
    frd_file: str, names: Iterable[str]
) -> Dict[str, List[NodeValues]]:
    """The sets of results of some kinds in a result file, in its order.

    Args:
        frd_file: The ``.frd`` file.
        names: The kinds, as the file calls them: ``DISP``, ``STRESS``,
            ``FORC``.

    Returns:
        ``{name: [a NodeValues per step or mode]}``.

    Raises:
        ResultProcessingError: ``E-RES-001`` for a set that cannot be read.
    """
    found: Dict[str, List[NodeValues]] = {name: [] for name in names}
    with open(frd_file, "rb") as fh:
        with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as text:
            for name, start, end in _blocks(text):
                if name not in found:
                    continue
                data = text[start:end].replace(b"\r\n", b"\n")
                read = _in_columns(data) or _long_exponents(data) or _by_line(data)
                order = np.argsort(read.nodes, kind="stable")
                if (order[1:] < order[:-1]).any():
                    read = NodeValues(read.nodes[order], read.values[order])
                found[name].append(read)
    return found


def _blocks(text: mmap.mmap) -> Iterable[Tuple[str, int, int]]:
    """``(name, start, end)`` of the data lines of each set of results."""
    at = text.find(b"\n -4 ")
    while at >= 0:
        name = text[at + 6 : at + 14].decode().strip()
        end = text.find(b"\n -3", at)
        start = text.find(b"\n -1", at)
        if end < 0:
            raise ResultProcessingError(
                f"The result file ends inside a set of results ({name}).",
                code="E-RES-001",
            )
        if 0 <= start < end:
            yield name, start + 1, end + 1
        at = text.find(b"\n -4 ", end)
