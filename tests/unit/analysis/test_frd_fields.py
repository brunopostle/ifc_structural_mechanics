"""Sets of results read into arrays (``analysis/frd_fields.py``, 40dt.5)."""

import numpy as np
import pytest

from ifc_structural_mechanics.analysis import frd_fields
from ifc_structural_mechanics.analysis.frd_fields import read_node_values
from ifc_structural_mechanics.analysis.results_parser import ResultsParser
from ifc_structural_mechanics.utils.error_handling import ResultProcessingError

NODES = [3, 12, 5960]
DISP = np.array([[2.5, -1.25e-4, 0.0], [-3.0e10, 1.0, -7.5], [0.5, 2.0, 1.0e-9]])
STRESS = np.arange(18, dtype=float).reshape(3, 6) * -1.5e3


def linux(value):
    return f"{value:12.5E}"


def windows(value):
    """As the C library of a Windows build writes %12.5E."""
    mantissa, exponent = f"{value:.5E}".split("E")
    return f"{mantissa}E{exponent[0]}{int(exponent[1:]):03d}".rjust(12)


def _file(path, number, newline="\n", nodes=NODES):
    lines = ["    1C", "    2C", " -1         3 0.0", " -3"]
    for _ in range(2):
        for name, values in (("DISP", DISP), ("STRESS", STRESS)):
            lines += ["    1PSTEP", "  100CL", f" -4  {name:8s}    4    1"]
            lines += [" -5  D1          1    2    1    0"]
            for node, row in zip(nodes, values):
                lines.append(f" -1{node:10d}" + "".join(map(number, row)))
            lines.append(" -3")
    path.write_bytes((newline.join([*lines, " 9999"]) + newline).encode())
    return str(path)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("number", [linux, windows])
def test_every_set_in_order(tmp_path, monkeypatch, number, newline):
    # Neither is left to the slow reader
    monkeypatch.setattr(frd_fields, "_by_line", None)
    path = _file(tmp_path / "a.frd", number, newline)
    found = read_node_values(path, ("DISP", "STRESS", "FORC"))
    assert [len(found[n]) for n in ("DISP", "STRESS", "FORC")] == [2, 2, 0]
    for name, expected in (("DISP", DISP), ("STRESS", STRESS)):
        for each in found[name]:
            assert each.nodes.tolist() == NODES
            assert each.values == pytest.approx(expected, rel=1e-5)


def test_numbers_of_both_kinds_are_read_by_line(tmp_path):
    def mixed(value):
        return windows(value) if value < 0 else linux(value)

    (first, _) = read_node_values(_file(tmp_path / "a.frd", mixed), ["DISP"])["DISP"]
    assert first.values == pytest.approx(DISP, rel=1e-5)


def test_nodes_are_put_in_order(tmp_path):
    path = _file(tmp_path / "a.frd", linux, nodes=[12, 5960, 3])
    first = read_node_values(path, ["DISP"])["DISP"][0]
    assert first.nodes.tolist() == [3, 12, 5960]
    assert first.values == pytest.approx(DISP[[2, 0, 1]], rel=1e-5)


def test_the_same_as_result_objects(tmp_path):
    path = _file(tmp_path / "a.frd", linux)
    parser = ResultsParser(load_case_names=["a", "b"])
    fields = parser._fields_of(read_node_values(path, ("DISP", "STRESS")))
    for kind, results, size in (
        ("displacement", parser.parse_displacements(path), "get_magnitude"),
        ("stress", parser.parse_stresses(path), "get_von_mises_stress"),
    ):
        assert list(fields[kind]) == ["a", "b"]
        for result in results:
            field = fields[kind][result.metadata["load_case"]]
            row = field.row_of[int(result.reference_element)]
            assert field.scalar[row] == pytest.approx(getattr(result, size)())


def test_a_file_cut_short(tmp_path):
    path = tmp_path / "a.frd"
    _file(path, linux)
    path.write_bytes(path.read_bytes()[:400])
    with pytest.raises(ResultProcessingError) as error:
        read_node_values(str(path), ["DISP", "STRESS"])
    assert error.value.code == "E-RES-001"
