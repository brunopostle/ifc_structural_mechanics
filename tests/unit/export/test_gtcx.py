"""The export to GTCX: what it writes, and what it refuses."""

import xml.etree.ElementTree as ET
import zipfile

import ifcopenshell
import ifcopenshell.api.pset
import numpy as np
import pytest
from click.testing import CliRunner

from ifc_structural_mechanics.cli.commands import cli
from ifc_structural_mechanics.domain.load import (
    AreaLoad,
    LineLoad,
    LoadCombination,
    LoadGroup,
    PointLoad,
)
from ifc_structural_mechanics.domain.property import Material, Thickness
from ifc_structural_mechanics.domain.structural_connection import PointConnection
from ifc_structural_mechanics.domain.structural_member import SurfaceMember
from ifc_structural_mechanics.domain.structural_model import StructuralModel
from ifc_structural_mechanics.export.gtcx import ifc2gtcx, write_gtcx
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import GtcxExportError
from tests.helpers import RIGID, fixed_support

SLIVER = "examples/blender/sliver_shell.ifc"
# An L of 3 m², its first three corners in line
L_SHAPE = [[0, 0, 0], [1, 0, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0], [1, 2, 0], [0, 2, 0]]


def _model(geometry=L_SHAPE, **material):
    values = dict(
        density=7850.0,
        elastic_modulus=2.1e11,
        poisson_ratio=0.3,
        yield_strength=355e6,
        ultimate_strength=510e6,
        thermal_expansion_coefficient=1.2e-5,
    )
    plate = SurfaceMember(
        "plate",
        [[float(c) for c in p] for p in geometry],
        Material("steel", "S355", **{**values, **material}),
        Thickness("t", "t", 0.01),
    )
    plate.origin, plate.local_x, plate.normal = [0, 0, 0], [0, 1, 0], [0, 0, 1]
    model = StructuralModel("model")
    model.add_member(plate)
    model.add_connection(fixed_support([0, 0, 0], "plate"))
    dead = LoadGroup("dead", "Dead", is_load_case=True)
    dead.self_weight_coefficients = [0.0, 0.0, -1.0]
    model.add_load_group(dead)
    model.add_load_group(LoadGroup("live", "Live", is_load_case=True))
    model.add_load_combination(
        LoadCombination("uls", "ULS", load_groups={"dead": 1.25, "live": 1.5})
    )
    return model


def _export(model, tmp_path, **options):
    actions = {"dead": ("PERMANENT_G", "DEAD_LOAD_G")}
    actions["live"] = ("VARIABLE_Q", "LIVE_LOAD_Q")
    path = tmp_path / "a model.gtcx"
    written = write_gtcx(model, path, actions=actions, **options)
    return written, _read(path)


def _read(path):
    with zipfile.ZipFile(path) as z:
        target = ET.fromstring(z.read("_rels/.rels"))[0].get("Target")
        return ET.fromstring(z.read(target.lstrip("/")))


def _objects(root, kind):
    return [o for o in root if o.get("class") == kind]


def _value(item, tag):
    return next(iter(next(item.iter(tag)).attrib.values()))


def _vectors(item, tag):
    count = int(_value(item, f"{tag}_SIZE"))
    found = [next(item.iter(f"{tag}_{i}")).find("Members") for i in range(count)]
    return np.array([[float(x.get("double")) for x in members] for members in found])


def test_cases_combinations_and_references(tmp_path):
    written, root = _export(_model(), tmp_path)
    assert written.warnings == []
    cases = _objects(root, "CGREXLoadCase")
    assert [_value(c, "m_strName") for c in cases] == ["Modes", "Dead", "Live"]
    assert [_value(c, "m_LoadNature") for c in cases] == ["7", "9", "1"]
    assert float(_value(cases[1], "GravityField_Z")) == -1.0
    (combination,) = _objects(root, "CGREXCombination")
    assert _value(combination, "m_nNumber") == "101"
    assert _value(combination, "m_strTitle") == "ULS"
    assert _value(combination, "m_strName") == "1.25x[1 Dead]+1.5x[2 Live]"
    assert float(_value(combination, "m_vecCoefficients_1")) == 1.5
    ids = [int(_value(o, "m_nID")) for o in root if o.tag == "Object"]
    assert len(ids) == len(set(ids))
    for item in root.iter():
        if item.get("class") == "CGREXObjectReference":
            assert int(_value(item, "m_nID")) in ids


def test_plate_material_and_weight(tmp_path):
    written, root = _export(_model(), tmp_path, mesh_size=0.25)
    (slab,) = _objects(root, "CGREXSlab")
    assert float(_value(slab, "MeshSize")) == 0.25
    assert float(_value(slab, "m_dfThickness")) == 0.01
    corners = _vectors(slab, "m_tabGeometryPoints")
    assert sorted(corners.tolist()) == sorted(np.array(L_SHAPE, float).tolist())
    # The first three corners set the plane, so they are not left in line
    assert np.linalg.norm(np.cross(corners[1] - corners[0], corners[2] - corners[1]))
    steel = _objects(root, "CGREXMaterial")[0]
    assert float(_value(steel, "m_dfDensity")) == pytest.approx(76982.2025)
    weight = 3.0 * 0.01 * 76982.2025
    assert written.cases[0].force == pytest.approx([0, 0, -weight])
    # Centroid of the L: 5/6, 5/6
    assert written.cases[0].moment == pytest.approx(
        [-weight * 5 / 6, weight * 5 / 6, 0]
    )


def test_supports(tmp_path):
    model = _model()
    line = fixed_support([0.5, 0, 0], "plate", "line")
    line.edge = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
    model.add_connection(line)
    _, root = _export(model, tmp_path)
    point, linear = _objects(root, "CGREXSUPPORT")
    assert _value(point, "m_strName") == "Rigid Point Support"
    assert _value(linear, "m_strName") == "Rigid Linear Support"
    assert _vectors(linear, "m_tabGeometryPoints").tolist() == line.edge
    assert float(_value(linear, "m_dfMz")) > 3e38


def _point_forces():
    load = AreaLoad("wind", [0, 0, 1], [0, 0, 1], "plate")
    load.coordinate_system = "local"
    load.point_forces = [
        ((0.5, -0.5), np.array([10.0, 0.0, 100.0])),
        ((0.25, -1.5), np.array([0.0, 20.0, 200.0])),
    ]
    return load


def test_point_forces_are_turned_to_global_axes(tmp_path):
    model = _model()
    model.load_groups[1].add_load(_point_forces())
    written, root = _export(model, tmp_path)
    loads = _objects(root, "CGREXLoad")
    # Local x is global y, local y is global -x
    assert _vectors(loads[0], "m_tabGeometryPoints")[0] == pytest.approx([0.5, 0.5, 0])
    assert _vectors(loads[0], "m_tabGeometryTorsors")[0, :3].tolist() == [0, 10, 100]
    assert _vectors(loads[1], "m_tabGeometryTorsors")[0, :3].tolist() == [-20, 0, 200]
    assert written.cases[1].force == pytest.approx([-20, 10, 300])
    assert _value(loads[0], "m_LoadCaseNumber") == "2"


def test_uniform_keeps_the_force_and_says_how_far_the_moment_moves(tmp_path):
    model = _model()
    model.load_groups[1].add_load(_point_forces())
    written, root = _export(model, tmp_path, uniform=True)
    (load,) = _objects(root, "CGREXLoad")
    assert _value(load, "m_strName") == "Area load"
    torsors = _vectors(load, "m_tabGeometryTorsors")
    assert torsors[:, :3] * 3.0 == pytest.approx(np.array([[-20, 10, 300]] * 3))
    assert [w["code"] for w in written.warnings] == ["W-GTC-003"]


def test_bilinear_load_total_and_corner_values(tmp_path):
    model = _model()
    load = AreaLoad("water", [0, 0, 1], [0, 0, 1], "plate")
    # Pressure 100 z at local (0, 0), growing 50 a metre along global y
    load.bilinear = [
        ((0, 0), np.array([0, 0, 100.0])),
        ((1, 0), np.array([0, 0, 150.0])),
        ((0, -1), np.array([0, 0, 100.0])),
    ]
    model.load_groups[1].add_load(load)
    written, root = _export(model, tmp_path)
    (written_load,) = _objects(root, "CGREXLoad")
    corners = _vectors(written_load, "m_tabGeometryPoints")[:3]
    values = _vectors(written_load, "m_tabGeometryTorsors")[:, 2]
    assert values == pytest.approx(100 + 50 * corners[:, 1])
    assert written.cases[1].force[2] == pytest.approx(3.0 * (100 + 50 * 5 / 6))


def test_line_and_point_loads_with_the_case_coefficient(tmp_path):
    model = _model()
    live = model.load_groups[1]
    live.coefficient = 2.0
    line = LineLoad(
        "line", [0, 0, -5], [0, 0, -1], start_position=[0, 0, 0], end_position=[2, 0, 0]
    )
    # Nothing to 0.5 m, a step to 10, then down to 0 at 2 m
    line.samples = [
        (0.0, np.zeros(3)),
        (0.5, np.zeros(3)),
        (0.5, np.array([0, 0, -10.0])),
        (2.0, np.zeros(3)),
    ]
    live.add_load(line)
    point = PointLoad("point", [1.0, 0, 0], [1, 0, 0], [0, 2, 0])
    point.moment = np.array([0, 0, 3.0])
    live.add_load(point)
    written, root = _export(model, tmp_path)
    loads = _objects(root, "CGREXLoad")
    assert [_value(load, "m_strName") for load in loads] == [
        "Linear Load",
        "Point Load",
    ]
    assert _vectors(loads[0], "m_tabGeometryPoints")[:, 0].tolist() == [0.5, 2.0]
    assert _vectors(loads[0], "m_tabGeometryTorsors")[:, 2].tolist() == [-20, 0]
    assert written.cases[1].force == pytest.approx([2, 0, -15])
    # The line load's resultant is at x = 1.0; the point load at y = 2
    assert written.cases[1].moment == pytest.approx([0, 15, 6 - 4])


def _pinned(model):
    support = PointConnection("pin", [1.0, 0.0, 0.0])
    support.set_stiffness_properties({"dx": RIGID, "dy": RIGID, "dz": RIGID})
    model.add_connection(support)


def _opening(model):
    model.members[0].holes = [[[0.1, 0.1, 0], [0.2, 0.1, 0], [0.2, 0.2, 0]]]


def _unknown_case(model):
    model.load_combinations[0].load_groups["other"] = 1.0


def _local_line(model):
    load = LineLoad(
        "line", [0, 0, 1], [0, 0, 1], start_position=[0, 0, 0], end_position=[1, 0, 0]
    )
    load.coordinate_system = "local"
    model.load_groups[1].add_load(load)


@pytest.mark.parametrize(
    "change, code",
    [
        (_opening, "E-GTC-001"),
        (_pinned, "E-GTC-002"),
        (_local_line, "E-GTC-003"),
        (_unknown_case, "E-GTC-003"),
    ],
)
def test_what_cannot_be_written_stops_the_export(tmp_path, change, code):
    model = _model()
    change(model)
    with pytest.raises(GtcxExportError) as raised:
        _export(model, tmp_path)
    assert raised.value.code == code
    assert list(tmp_path.iterdir()) == []


def test_a_material_neither_steel_nor_concrete_is_refused(tmp_path):
    with pytest.raises(GtcxExportError, match="neither steel nor concrete"):
        _export(_model(elastic_modulus=7e10), tmp_path)


def test_missing_strengths_are_said(tmp_path):
    written, _ = _export(_model(yield_strength=None), tmp_path)
    (found,) = written.warnings
    assert found["code"] == "W-GTC-002" and "S355 (yield strength)" in found["message"]


def test_example_against_the_loads_of_the_file(tmp_path):
    """Every case's force and moment, against ``ifc/load_totals.py``, which
    reads them from the IFC file by another way."""
    written = ifc2gtcx(SLIVER, tmp_path / "sliver.gtcx")
    model = Extractor(SLIVER).extract_model()
    assert written.plates == 420 and written.supports == 28
    assert len(written.combinations) == 37
    assert written.mass == pytest.approx(sum(model.ifc_member_masses.values()))
    for group, case in zip(model.load_groups[1:], written.cases[1:]):
        totals = model.ifc_load_totals[group.id]
        assert case.force == pytest.approx(totals["force_N"], abs=1e-3)
        assert case.moment == pytest.approx(totals["moment_Nm"], abs=1e-2)
    root = _read(written.path)
    assert len(_objects(root, "CGREXLoad")) == sum(c.loads for c in written.cases)


def test_steel_strengths_are_read_from_the_file(tmp_path):
    ifc = ifcopenshell.open(SLIVER)
    (steel,) = ifc.by_type("IfcMaterial")
    pset = ifcopenshell.api.pset.add_pset(ifc, steel, name="Pset_MaterialSteel")
    ifcopenshell.api.pset.edit_pset(
        ifc, pset, properties={"YieldStress": 355e6, "UltimateStress": 510e6}
    )
    ifc.write(str(tmp_path / "steel.ifc"))
    written = ifc2gtcx(tmp_path / "steel.ifc", tmp_path / "steel.gtcx", uniform=True)
    material = _objects(_read(written.path), "CGREXMaterial")[0]
    assert float(_value(material, "m_dfFy")) == 355e6
    assert float(_value(material, "m_dfFu")) == 510e6


def test_command_says_what_it_cannot_write(tmp_path):
    out = tmp_path / "beam.gtcx"
    beams = "examples/bonsai/bonsai_frame_3d.ifc"
    result = CliRunner().invoke(cli, ["gtcx", beams, "-o", str(out)])
    assert result.exit_code == 1
    assert "E-GTC-001" in result.output and "curve member" in result.output
    assert not out.exists()
