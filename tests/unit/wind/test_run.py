"""Wind load cases from CFD into a copy of the file, with a stand-in for OpenFOAM."""

import json
import math
from pathlib import Path
from typing import List

import ifcopenshell
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.structural
import ifcopenshell.util.element
import numpy as np
import pytest

from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import WindLoadError
from ifc_structural_mechanics.wind.backends import Backend
from ifc_structural_mechanics.wind.mapping import read_patch
from ifc_structural_mechanics.wind.run import wind_load_cases
from tests.helpers import slab_off_the_ground

pv = pytest.importorskip("pyvista")

MODELS = Path(__file__).resolve().parents[3] / "examples" / "analysis-models"
SLAB = MODELS / "ifcFiles" / "slab_01.ifc"
PRESSURE = 100.0


class FakeOpenFoam(Backend):
    """Writes what OpenFOAM would: a uniform pressure on the CFD surface."""

    name = "fake"

    def __init__(
        self, moment_offset=(0.0, 0.0, 0.0), air=False, per_refine=1.0, inward=False
    ):
        self.runs: List[Path] = []
        # Whether to turn every face's normal towards the middle of the
        # surface, as OpenFOAM's point out of the air outside a closed building
        self.inward = inward
        # The pressure is times this for each refinement level of the case,
        # as a force that changes with the mesh
        self.per_refine = per_refine
        # Added to the moment the faces give, as from another run
        self.moment_offset = np.asarray(moment_offset, dtype=float)
        # Whether to write the air round the building, for the pictures
        self.air = air

    def run(self, case: Path) -> None:
        self.runs.append(case)
        surface = pv.read(str(case / "constant" / "triSurface" / "building.stl"))
        if self.inward:
            surface = _inward(surface)
        refine = json.loads((case / "wind_case.json").read_text())["settings"]["refine"]
        pressure = PRESSURE * self.per_refine**refine
        surface.cell_data["pStatic"] = [pressure] * surface.n_cells
        surface.cell_data["Cp"] = [pressure / (0.5 * 1.225 * 25.0**2)] * (
            surface.n_cells
        )
        boundary = case / "VTK" / "openfoam_400" / "boundary"
        boundary.mkdir(parents=True)
        surface.save(str(boundary / "buildings.vtp"))
        if self.air:
            # A uniform wind of 25 m/s along +x in a box round the building
            (x0, x1, y0, y1, z0, z1), pad = surface.bounds, 5.0
            x, y, z = np.meshgrid(
                np.linspace(x0 - 3 * pad, x1 + 6 * pad, 19),
                np.linspace(y0 - 3 * pad, y1 + 3 * pad, 13),
                np.linspace(min(z0, 0.0), z1 + 3 * pad, 9),
                indexing="ij",
            )
            air = pv.StructuredGrid(x, y, z).cast_to_unstructured_grid()
            air.cell_data["U"] = np.tile([25.0, 0.0, 0.0], (air.n_cells, 1))
            air.save(str(boundary.parent / "internal.vtu"))
        patch = read_patch(boundary / "buildings.vtp")
        fx, fy, fz = patch.forces.sum(0)
        mx, my, mz = np.cross(patch.centres, patch.forces).sum(0) + self.moment_offset
        forces = case / "postProcessing" / "buildingForces" / "0" / "force.dat"
        forces.parent.mkdir(parents=True)
        forces.write_text(
            f"# Time total pressure viscous\n400 0 0 0 {fx} {fy} {fz} 0 0 0\n"
        )
        (forces.parent / "moment.dat").write_text(
            f"# Time total pressure viscous\n400 0 0 0 {mx} {my} {mz} 0 0 0\n"
        )
        for application in ("snappyHexMesh", "foamToVTK"):
            (case / f"log.{application}").write_text("\nEnd\n")
        (case / "log.simpleFoam").write_text(
            "SIMPLE solution converged in 120 iterations\n\nEnd\n"
        )


def _inward(surface):
    """The triangles wound so their normals point to the surface's middle."""
    points = np.asarray(surface.points)
    triangles = surface.faces.reshape(-1, 4)[:, 1:].copy()
    a, b, c = (points[triangles[:, k]] for k in range(3))
    normals = np.cross(b - a, c - a)
    outward = (a + b + c) / 3 - (points.min(0) + points.max(0)) / 2
    flip = np.einsum("ij,ij->i", normals, outward) > 0
    triangles[flip] = triangles[flip][:, ::-1]
    faces = np.c_[np.full(len(triangles), 3), triangles].ravel()
    return pv.PolyData(points, faces)


@pytest.fixture
def slab(tmp_path):
    return slab_off_the_ground(SLAB, tmp_path / "slab.ifc")


def _wind_cases(path, source="CFD"):
    ifc = ifcopenshell.open(str(path))
    psets = {
        case.Name: ifcopenshell.util.element.get_pset(case, "BBIM_Wind")
        for case in ifc.by_type("IfcStructuralLoadCase")
    }
    return {n: p for n, p in psets.items() if p and p.get("Source") == source}


def test_a_load_case_per_direction_into_a_copy(tmp_path, slab):
    before = slab.read_bytes()
    backend = FakeOpenFoam()
    out = tmp_path / "slab_wind.ifc"
    results = wind_load_cases(str(slab), str(out), backend, bearings=[270, 0])
    assert slab.read_bytes() == before
    cases = _wind_cases(out)
    assert set(cases) == {"Wind 270", "Wind 000"}
    # slab_01 has no TrueNorth: north is +y, a west wind blows along +x
    assert cases["Wind 270"]["Direction"] == 270.0
    assert cases["Wind 270"]["ModelDirection"] == 0.0
    assert cases["Wind 000"]["ModelDirection"] == 270.0
    assert [r.case.parent for r in results] == [tmp_path / "slab_wind_cfd"] * 2
    assert len(backend.runs) == 2
    model = Extractor(str(out)).extract_model()
    totals = {
        g.name: model.ifc_load_totals[g.id]["force_N"]
        for g in model.load_groups
        if g.is_load_case
    }
    for result in results:
        assert totals[result.load_case] == pytest.approx(result.total_force, abs=1e-6)
        assert abs(result.total_force[2]) == pytest.approx(PRESSURE * 15.0)
        # Read back from the copy before it took its name
        assert result.ifc_force == pytest.approx(result.total_force, abs=1e-6)
        assert result.ifc_moment == pytest.approx(result.total_moment, abs=1e-3)
    assert not list(tmp_path.glob("*.partial.ifc"))


def test_loads_not_where_the_cfd_put_them_write_no_file(tmp_path, slab):
    out = tmp_path / "out.ifc"
    # A metre's arm of the slab's whole force: four bins
    backend = FakeOpenFoam(moment_offset=(PRESSURE * 15.0, 0.0, 0.0))
    with pytest.raises(WindLoadError) as error:
        wind_load_cases(str(slab), str(out), backend, bearings=[270])
    assert error.value.code == "E-WND-014"
    assert "moment" in str(error.value)
    assert not out.exists() and not list(tmp_path.glob("*.partial.ifc"))


def test_a_load_lost_on_the_way_to_the_file_writes_no_file(tmp_path, slab, monkeypatch):
    from ifc_structural_mechanics.wind import mapping

    write = mapping.write_load_case

    def write_half(ifc, analysis_model, loads, **kwargs):
        for load in loads.members:
            load.forces = load.forces / 2
        return write(ifc, analysis_model, loads, **kwargs)

    monkeypatch.setattr(mapping, "write_load_case", write_half)
    out = tmp_path / "out.ifc"
    with pytest.raises(WindLoadError) as error:
        wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    assert error.value.code == "E-WND-014"
    assert "adds up to" in str(error.value)
    assert not out.exists()


def test_uniform_loads_are_checked_against_their_own_moment(tmp_path, slab):
    """4co.24: the moment moves, which is a warning, not E-WND-014."""
    out = tmp_path / "out.ifc"
    # The CFD's moment a metre's arm of the whole force from the loads'
    offset = PRESSURE * 15.0
    backend = FakeOpenFoam(moment_offset=(offset, 0.0, 0.0))
    (result,) = wind_load_cases(
        str(slab), str(out), backend, bearings=[270], uniform=True
    )
    assert _wind_cases(out)["Wind 270"]["Distribution"] == "UNIFORM"
    assert result.ifc_force == pytest.approx(result.total_force, abs=1e-6)
    assert result.ifc_moment == pytest.approx(list(result.uniform.moment), abs=1e-3)
    (moved,) = [w for w in result.warnings if w["code"] == "W-WND-011"]
    assert "Wind 270" in moved["message"]
    # A uniform pressure on the slab: what moved is the offset alone
    shift = np.asarray(result.uniform.moment) - result.total_moment
    assert shift == pytest.approx([-offset, 0.0, 0.0], abs=1e-3)
    record = json.loads((tmp_path / "out_report" / "wind.json").read_text())
    (direction,) = record["directions"]
    assert direction["distribution"] == "uniform"
    assert len(direction["uniform"]["members"]) == 1
    report = (tmp_path / "out_report" / "report.md").read_text()
    assert "Uniform moment (kNm)" in report


def test_without_uniform_the_loads_are_binned(tmp_path, slab):
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    assert _wind_cases(out)["Wind 270"]["Distribution"] == "DISCRETE"
    assert result.uniform is None
    assert not [w for w in result.warnings if w["code"] == "W-WND-011"]


def test_a_finished_case_is_used_again(tmp_path, slab):
    backend = FakeOpenFoam()
    out = tmp_path / "out.ifc"
    wind_load_cases(str(slab), str(out), backend, bearings=[270])
    again = wind_load_cases(str(slab), str(out), backend, bearings=[270])
    assert len(backend.runs) == 1 and again[0].reused
    # Other settings need a new case: the old one is not written over
    from ifc_structural_mechanics.wind.case import WindSettings

    with pytest.raises(WindLoadError) as error:
        wind_load_cases(
            str(slab),
            str(out),
            backend,
            bearings=[270],
            settings=WindSettings(speed=30.0),
        )
    assert error.value.code == "E-WND-011"


def test_a_finished_case_is_used_again_on_another_number_of_processes(tmp_path, slab):
    from ifc_structural_mechanics.wind.case import WindSettings

    backend = FakeOpenFoam()
    out = tmp_path / "out.ifc"
    wind_load_cases(
        str(slab), str(out), backend, bearings=[270], settings=WindSettings(processes=4)
    )
    again = wind_load_cases(
        str(slab), str(out), backend, bearings=[270], settings=WindSettings(processes=8)
    )
    assert len(backend.runs) == 1 and again[0].reused


def test_a_finished_case_is_used_again_for_a_file_of_another_name(tmp_path, slab):
    backend = FakeOpenFoam()
    work = tmp_path / "cfd"
    wind_load_cases(
        str(slab), str(tmp_path / "a.ifc"), backend, bearings=[270], work=str(work)
    )
    copy = tmp_path / "renamed.ifc"
    copy.write_bytes(slab.read_bytes())
    again = wind_load_cases(
        str(copy), str(tmp_path / "b.ifc"), backend, bearings=[270], work=str(work)
    )
    assert len(backend.runs) == 1 and again[0].reused


def test_a_case_of_other_members_is_not_used_again(tmp_path, slab):
    backend = FakeOpenFoam()
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), backend, bearings=[270])
    members = result.case / "constant" / "members.json"
    record = json.loads(members.read_text())
    for member in record.values():
        member["ifc_guid"] = "0000000000000000000000"
    members.write_text(json.dumps(record))
    with pytest.raises(WindLoadError) as error:
        wind_load_cases(str(slab), str(out), backend, bearings=[270])
    assert error.value.code == "E-WND-011"


def _directions(path, holder, value):
    ifc = ifcopenshell.open(str(path))
    if holder == "IfcSite":
        entity = ifcopenshell.api.root.create_entity(ifc, ifc_class="IfcSite")
    else:
        (entity,) = ifc.by_type(holder)
    pset = ifcopenshell.api.pset.add_pset(ifc, product=entity, name="BBIM_Wind")
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties={"Directions": value})
    ifc.write(str(path))


def test_directions_from_the_site(tmp_path, slab):
    _directions(slab, "IfcSite", "90, 180")
    out = tmp_path / "out.ifc"
    wind_load_cases(str(slab), str(out), FakeOpenFoam())
    assert set(_wind_cases(out)) == {"Wind 090", "Wind 180"}


def test_the_analysis_model_s_directions_replace_the_site_s(tmp_path, slab):
    _directions(slab, "IfcSite", "90, 180")
    _directions(slab, "IfcStructuralAnalysisModel", "45")
    out = tmp_path / "out.ifc"
    wind_load_cases(str(slab), str(out), FakeOpenFoam())
    assert set(_wind_cases(out)) == {"Wind 045"}


def test_directions_that_are_not_bearings_are_an_error(tmp_path, slab):
    _directions(slab, "IfcStructuralAnalysisModel", "north")
    with pytest.raises(WindLoadError) as error:
        wind_load_cases(str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam())
    assert error.value.code == "E-WND-010"


def test_no_directions_is_an_error(tmp_path, slab):
    with pytest.raises(WindLoadError) as error:
        wind_load_cases(str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam())
    assert error.value.code == "E-WND-010"
    assert not (tmp_path / "out.ifc").exists()


def test_the_input_is_never_the_output(slab):
    with pytest.raises(WindLoadError) as error:
        wind_load_cases(str(slab), str(slab), FakeOpenFoam(), bearings=[0])
    assert error.value.code == "E-WND-013"


def test_a_design_code_scales_the_cfd_to_its_peak_pressure(tmp_path, slab):
    from ifc_structural_mechanics.wind.codes import (
        NationalAnnex,
        SiteWind,
        cfd_mean_pressure,
    )

    ifc = ifcopenshell.open(str(slab))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    values = {
        "Code": "EN 1991-1-4",
        "BasicWindVelocity": 24.0,
        "TerrainCategory": "III",
    }
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    ifc.write(str(slab))
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    record = (result.case / "wind_case.json").read_text()
    # The CFD's terrain is the site's
    assert '"roughness": 0.3' in record
    design = result.design
    # A flat slab: no windward wall, ze = h everywhere
    assert design.windward_faces == 0
    annex, site = NationalAnnex(), SiteWind("EN 1991-1-4", 24.0, "III")
    h = design.height
    factor = 1.25 * annex.peak_velocity_pressure(site, h, 0.0)
    factor /= cfd_mean_pressure(h, 25.0, 10.0, 0.3)
    assert abs(result.total_force[2]) == pytest.approx(PRESSURE * 15.0 * factor)
    assert result.ifc_force == pytest.approx(result.total_force, abs=1e-6)
    (case,) = _wind_cases(out).values()
    assert case["Code"] == "EN 1991-1-4" and case["PeakFactor"] == 1.25


def _en_site(path):
    ifc = ifcopenshell.open(str(path))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    ifcopenshell.api.pset.edit_pset(
        ifc,
        pset=pset,
        properties={
            "Code": "EN 1991-1-4",
            "BasicWindVelocity": 24.0,
            "TerrainCategory": "II",
        },
    )
    ifc.write(str(path))
    return model.GlobalId


def test_a_building_outside_the_peak_factor_s_calibration_is_a_warning(tmp_path):
    """slab_01 20 m up: higher than the UWO buildings k comes from."""
    high = slab_off_the_ground(SLAB, tmp_path / "high.ifc", height=20.0)
    guid = _en_site(high)
    results = wind_load_cases(
        str(high), str(tmp_path / "out.ifc"), FakeOpenFoam(), bearings=[0, 90]
    )
    for result in results:
        (found,) = [w for w in result.warnings if w["code"] == "W-WND-005"]
        assert "20.0 m high (at most 14.2 m)" in found["message"]
        assert found["ifc_guids"] == [guid]
    text = (tmp_path / "out_report" / "report.md").read_text()
    assert text.count("**W-WND-005**") == 1 and "(wind from 0°, 90°)" in text


def test_a_low_building_or_no_code_is_no_calibration_warning(tmp_path, slab):
    """The mean CFD pressures with no code have no k to warn about."""
    (result,) = wind_load_cases(
        str(slab), str(tmp_path / "a.ifc"), FakeOpenFoam(), bearings=[0]
    )
    assert "W-WND-005" not in [w["code"] for w in result.warnings]
    _en_site(slab)
    (result,) = wind_load_cases(
        str(slab), str(tmp_path / "b.ifc"), FakeOpenFoam(), bearings=[0]
    )
    assert result.design is not None
    assert "W-WND-005" not in [w["code"] for w in result.warnings]


def test_asce_scales_the_cfd_by_kd_g_qh(tmp_path, slab):
    from ifc_structural_mechanics.wind.codes import ASCE7, SiteWind, cfd_mean_pressure

    ifc = ifcopenshell.open(str(slab))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    values = {"Code": "ASCE 7-22", "BasicWindVelocity": 50.0, "TerrainCategory": "C"}
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    ifc.write(str(slab))
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    # The CFD's terrain is exposure C's
    assert '"roughness": 0.02' in (result.case / "wind_case.json").read_text()
    design = result.design
    assert design.windward_faces == 0 and design.velocity_symbol == "V"
    h = design.height
    qh = ASCE7().peak_velocity_pressure(SiteWind("ASCE 7-22", 50.0, "C"), h, 0.0)
    factor = 1.6 * 0.85 * 0.85 * qh / cfd_mean_pressure(h, 25.0, 10.0, 0.02)
    assert abs(result.total_force[2]) == pytest.approx(PRESSURE * 15.0 * factor)
    assert result.ifc_force == pytest.approx(result.total_force, abs=1e-6)
    (case,) = _wind_cases(out).values()
    assert case["Code"] == "ASCE 7-22" and case["PeakFactor"] == 1.6


def test_the_uk_annex_takes_the_cfd_terrain_of_each_direction(tmp_path, slab):
    import json

    from ifc_structural_mechanics.wind.codes import (
        SiteWind,
        UKAnnex,
        cfd_mean_pressure,
    )

    ifc = ifcopenshell.open(str(slab))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    # In town only for the wind from the west (the sector centred on 270)
    town = [0.0] * 12
    town[9] = 3.0
    values = {
        "Code": "BS EN 1991-1-4",
        "BasicWindVelocity": 22.0,
        "SiteAltitude": 50.0,
        "DistanceToShore": ", ".join(["40"] * 12),
        "DistanceInTown": ", ".join(str(v) for v in town),
    }
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    ifc.write(str(slab))
    out = tmp_path / "out.ifc"
    west, east = wind_load_cases(
        str(slab), str(out), FakeOpenFoam(), bearings=[270, 90]
    )
    roughness = [
        json.loads((r.case / "wind_case.json").read_text())["settings"]["roughness"]
        for r in (west, east)
    ]
    assert roughness == [0.3, 0.05]
    site = SiteWind(
        "BS EN 1991-1-4",
        22.0,
        "",
        altitude=50.0,
        shore_distance=(40.0,) * 12,
        town_distance=tuple(town),
    )
    for result, bearing, z0 in ((west, 270.0, 0.3), (east, 90.0, 0.05)):
        h = result.design.height
        factor = 1.25 * UKAnnex().peak_velocity_pressure(site, h, bearing, h)
        factor /= cfd_mean_pressure(h, 25.0, 10.0, z0)
        assert abs(result.total_force[2]) == pytest.approx(PRESSURE * 15.0 * factor)
    (case, _) = _wind_cases(out).values()
    assert case["Code"] == "BS EN 1991-1-4"


def test_the_uk_altitude_from_the_site_s_datum_is_at_the_cfd_s_ground(tmp_path, slab):
    from ifc_structural_mechanics.wind.codes import SiteWind, UKAnnex

    ifc = ifcopenshell.open(str(slab))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    values = {
        "Code": "BS EN 1991-1-4",
        "BasicWindVelocity": 22.0,
        "DistanceToShore": ", ".join(["40"] * 12),
    }
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    sites = ifc.by_type("IfcSite") or [
        ifcopenshell.api.root.create_entity(ifc, ifc_class="IfcSite")
    ]
    for site in sites:
        site.RefElevation = 200.0
    ifc.write(str(slab))
    out = tmp_path / "out.ifc"
    messages = []
    (result,) = wind_load_cases(
        str(slab), str(out), FakeOpenFoam(), bearings=[270], progress=messages.append
    )
    # The slab is above z = 0, so the CFD's ground is z = 0, at the datum
    altitude = SiteWind(
        "BS EN 1991-1-4", 22.0, "", altitude=200.0, shore_distance=(40.0,) * 12
    )
    expected = UKAnnex().basic_velocity(altitude, 270.0, result.design.height)
    assert result.design.basic_velocity == pytest.approx(expected)
    assert any(m.startswith("Site altitude = 200 from RefElevation") for m in messages)


def _can_render():
    from ifc_structural_mechanics.wind.pictures import cannot_render

    why = cannot_render()
    if why is not None:
        pytest.skip(why)


def test_a_report_beside_the_output(tmp_path, slab):
    import json

    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    report = tmp_path / "out_report"
    text = (report / "report.md").read_text()
    for heading in ("Summary", "Design wind", "CFD", "Checks", "Pictures", "Limits"):
        assert f"\n## {heading}\n" in text
    assert "| 270° | Wind 270 |" in text
    # Each case by its folder's name, the work directory once
    assert f"| `{result.case.name}` |" in text
    assert f"The cases are in `{result.case.parent}`" in text
    # No code: the mean CFD pressures, and not design loads
    assert "names no design code" in text
    assert "Asymmetric and torsional load cases" in text
    # The fake CFD has no air: no pictures, and a warning that says why
    codes = [w["code"] for w in result.warnings]
    assert "W-WND-004" in codes and "internal.vtu" in text
    record = json.loads((report / "wind.json").read_text())
    (direction,) = record["directions"]
    assert direction["load_case"] == "Wind 270" and direction["pictures"] == []
    assert direction["ifc_force_N"] == pytest.approx(result.ifc_force)
    assert direction["cfd"]["surface_cell"] > 0


def test_the_report_goes_where_asked_and_replaces_the_last(tmp_path, slab):
    report = tmp_path / "elsewhere"
    (report / "pictures").mkdir(parents=True)
    (report / "pictures" / "wind_090_streamlines.png").write_text("old")
    wind_load_cases(
        str(slab),
        str(tmp_path / "out.ifc"),
        FakeOpenFoam(),
        bearings=[270],
        report=str(report),
    )
    assert (report / "report.md").exists()
    assert not (report / "pictures" / "wind_090_streamlines.png").exists()


def test_pictures_of_each_direction(tmp_path, slab):
    import json

    _can_render()
    out = tmp_path / "out.ifc"
    results = wind_load_cases(
        str(slab), str(out), FakeOpenFoam(air=True), bearings=[270, 0]
    )
    report = tmp_path / "out_report"
    names = {
        "cp_upwind",
        "cp_downwind",
        "speed_vertical",
        "speed_horizontal",
        "streamlines",
        "design_pressure",
    }
    for result in results:
        prefix = f"wind_{result.bearing:03.0f}"
        assert {p.path.name for p in result.pictures} == {
            f"{prefix}_{n}.png" for n in names
        }
        assert all(p.path.stat().st_size > 1000 for p in result.pictures)
        assert "W-WND-004" not in [w["code"] for w in result.warnings]
    text = (report / "report.md").read_text()
    assert "![Streamlines" in text and "(pictures/wind_000_streamlines.png)" in text
    record = json.loads((report / "wind.json").read_text())
    assert "pictures/wind_270_cp_upwind.png" in record["directions"][0]["pictures"]


def test_the_design_pressure_picture_needs_a_factor_a_face(tmp_path, slab):
    from ifc_structural_mechanics.wind.pictures import direction_pictures

    _can_render()
    wind_load_cases(
        str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam(air=True), bearings=[270]
    )
    (case,) = (tmp_path / "out_cfd").iterdir()
    with pytest.raises(ValueError, match="design factors for"):
        direction_pictures(
            case, tmp_path / "p", "x", 0.0, 90.0, "x", pressure_factors=[1.0, 2.0]
        )


def test_an_asce_report_gives_v_kd_g_and_qh(tmp_path, slab):
    ifc = ifcopenshell.open(str(slab))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    values = {"Code": "ASCE 7-22", "BasicWindVelocity": 50.0, "TerrainCategory": "C"}
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    ifc.write(str(slab))
    wind_load_cases(str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam(), bearings=[0])
    text = (tmp_path / "out_report" / "report.md").read_text()
    assert "Code: **ASCE 7-22**" in text and "1.6 x 0.7225 x qz(ze)" in text
    assert "| V (m/s) | qz(h) (Pa) |" in text
    assert "BBIM_Wind.BasicWindVelocity = 50 from IfcStructuralAnalysisModel" in text
    assert "| Wind from | Kz(h) | Kzt | Ke | Kd | G |" in text
    # US Letter for a US code
    assert text.startswith("---\npapersize: letter\ngeometry: margin=0.75in\n")


def test_the_report_says_where_the_site_is_and_where_north_is(tmp_path, slab):
    import json
    import math

    ifc = ifcopenshell.open(str(slab))
    for site in ifc.by_type("IfcSite"):
        ifcopenshell.api.root.remove_product(ifc, product=site)
    site = ifcopenshell.api.root.create_entity(ifc, ifc_class="IfcSite", name="Hill")
    site.RefLatitude = (53, 21, 16, 200000)
    site.RefLongitude = (-1, -28, -46, -200000)
    site.RefElevation = 150.0
    # True north 25 degrees anticlockwise of +y: +y is 25 degrees east of north
    for context in ifc.by_type("IfcGeometricRepresentationContext"):
        if not context.is_a("IfcGeometricRepresentationSubContext"):
            a = math.radians(25.0)
            context.TrueNorth = ifc.createIfcDirection((-math.sin(a), math.cos(a)))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    values = {
        "Code": "BS EN 1991-1-4",
        "BasicWindVelocity": 22.1,
        "SiteAltitude": 145.0,
        "DistanceToShore": ", ".join(["70"] * 12),
        "DistanceInTown": ", ".join(["5"] * 12),
        "ReturnPeriod": 10.0,
    }
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    ifc.write(str(slab))
    (result,) = wind_load_cases(
        str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam(), bearings=[240]
    )
    report = tmp_path / "out_report"
    text = (report / "report.md").read_text()
    assert (
        f"Site Hill (`{site.GlobalId}`) is at 53.35450° N, 1.47950° W and has its "
        "datum 150 m above sea level." in text
    )
    assert "The model's +y points 25° east of true north." in text
    assert "DistanceToShore = 70, 70, 70," in text and "70.0" not in text
    # A4 for any other code, narrow margins, pictures held under their headings
    assert text.startswith("---\npapersize: a4\ngeometry: margin=20mm\n")
    assert "\\floatplacement{figure}{H}" in text
    header = "| Wind from | c_alt | c_dir | c_season | c_prob | c_e(h) | c_e,T(h) |"
    assert header in text
    terms = dict(result.design.terms)
    # Table NA.1, the sector centred on 240 degrees
    assert terms["c_dir"] == 1.0
    assert f"| 240° | {terms['c_alt']:.4g} | 1 |" in text
    record = json.loads((report / "wind.json").read_text())
    assert record["true_north_deg"] == pytest.approx(115.0)
    assert record["sites"][0]["latitude"] == pytest.approx(53.3545)
    assert record["sites"][0]["ref_elevation_m"] == 150.0
    factors = record["directions"][0]["design"]["factors_at_height"]
    assert factors["c_prob"] == pytest.approx(terms["c_prob"]) and factors["c_prob"] < 1


def test_the_mesh_check_runs_the_largest_force_again_on_finer_cells(tmp_path, slab):
    from ifc_structural_mechanics.wind.case import WindSettings, read_record

    backend = FakeOpenFoam()
    out = tmp_path / "out.ifc"
    results = wind_load_cases(
        str(slab),
        str(out),
        backend,
        bearings=[270],
        settings=WindSettings(refine=1),
        mesh_check=True,
    )
    finer = results[0].case.with_name(results[0].case.name + "_refine2")
    assert backend.runs == [results[0].case, finer]
    assert read_record(finer)["settings"]["refine"] == 2
    assert read_record(finer)["surface_cell"] == pytest.approx(
        results[0].record["surface_cell"] / 2
    )
    assert not [w for w in results[0].warnings if w["code"] == "W-WND-006"]
    report = tmp_path / "out_report"
    checked = json.loads((report / "wind.json").read_text())["mesh_check"]
    assert checked["case"] == str(finer) and checked["refine"] == 2
    assert checked["change"] == pytest.approx(0.0, abs=1e-9)
    assert checked["cfd_force_N"] == pytest.approx(results[0].total_force)
    text = (report / "report.md").read_text()
    assert "### Mesh" in text and "within 5%" in text
    assert "no mesh study" not in text
    # Both cases are used again
    again = wind_load_cases(
        str(slab),
        str(out),
        backend,
        bearings=[270],
        settings=WindSettings(refine=1),
        mesh_check=True,
    )
    assert len(backend.runs) == 2 and again[0].reused
    assert json.loads((report / "wind.json").read_text())["mesh_check"]["reused"]


def test_a_force_that_moves_with_the_mesh_is_a_warning(tmp_path, slab):
    out = tmp_path / "out.ifc"
    results = wind_load_cases(
        str(slab),
        str(out),
        FakeOpenFoam(per_refine=1.08),
        bearings=[270, 0],
        mesh_check=True,
    )
    found = [w for r in results for w in r.warnings if w["code"] == "W-WND-006"]
    assert len(found) == 1 and "8.0%" in found[0]["message"]
    checked = json.loads((tmp_path / "out_report" / "wind.json").read_text())
    assert checked["mesh_check"]["change"] == pytest.approx(0.08)
    assert checked["mesh_check"]["finer_cfd_force_N"] == pytest.approx(
        [1.08 * f for f in checked["mesh_check"]["cfd_force_N"]]
    )
    # The loads are the coarser cells'
    assert abs(results[0].total_force[2]) == pytest.approx(PRESSURE * 15.0)
    text = (tmp_path / "out_report" / "report.md").read_text()
    assert "the loads depend on the mesh" in text and "**W-WND-006**" in text


def test_without_the_mesh_check_one_case_a_direction(tmp_path, slab):
    backend = FakeOpenFoam()
    out = tmp_path / "out.ifc"
    wind_load_cases(str(slab), str(out), backend, bearings=[270])
    assert len(backend.runs) == 1
    report = tmp_path / "out_report"
    assert json.loads((report / "wind.json").read_text())["mesh_check"] is None
    text = (report / "report.md").read_text()
    assert "### Mesh" not in text and "no mesh study" in text


def test_a_modal_analysis_says_how_stiff_the_building_is(tmp_path, slab):
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    report = tmp_path / "out_report"
    modal = json.loads((report / "modal" / "results.json").read_text())["modal"]
    # A slab lying flat has no mode along the wind, and they are all far
    # above 1 Hz, so it is not flexible
    sway = result.along_wind
    assert sway.mode is None and sway.flexible is False
    assert sway.above == pytest.approx(modal["modes"][-1]["frequency_Hz"])
    codes = {w["code"] for w in result.warnings}
    assert not codes & {"W-WND-007", "W-WND-008"}
    written = json.loads((report / "wind.json").read_text())
    assert written["modal"]["results"] == str(report / "modal" / "results.json")
    assert written["directions"][0]["along_wind"]["flexible"] is False
    assert "### Natural frequency" in (report / "report.md").read_text()


def _modes(*frequencies_and_x):
    from ifc_structural_mechanics.wind.dynamics import Modes

    return Modes(
        results=Path("modal/results.json"),
        mass=100.0,
        modes=[
            {
                "mode": i + 1,
                "frequency_Hz": hz,
                "mechanism": False,
                "participation_factors": {"x": x, "y": 0.0},
            }
            for i, (hz, x) in enumerate(frequencies_and_x)
        ],
    )


def _code(path, values):
    ifc = ifcopenshell.open(str(path))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    ifc.write(str(path))


@pytest.mark.parametrize(
    "code, asks",
    [
        (None, "EN 1991-1-4 6.3 (cs cd) and ASCE 7-22 26.11.5 (Gf)"),
        ("EN 1991-1-4", "cs cd by Annex B or C"),
        ("ASCE 7-22", "Gf of a flexible building in place of G 0.85"),
    ],
)
def test_a_flexible_building_is_a_warning(tmp_path, slab, monkeypatch, code, asks):
    from ifc_structural_mechanics.wind import dynamics

    if code == "EN 1991-1-4":
        _code(slab, {"Code": code, "BasicWindVelocity": 24.0, "TerrainCategory": "III"})
    elif code:
        _code(slab, {"Code": code, "BasicWindVelocity": 50.0, "TerrainCategory": "C"})
    # A sway along x at 0.4 Hz, half the mass
    monkeypatch.setattr(
        dynamics, "modal_analysis", lambda *a, **k: _modes((0.4, math.sqrt(50.0)))
    )
    out = tmp_path / "out.ifc"
    west, south = wind_load_cases(
        str(slab), str(out), FakeOpenFoam(), bearings=[270, 180]
    )
    # The building is flexible whichever way the wind blows
    for result in (west, south):
        (found,) = [w for w in result.warnings if w["code"] == "W-WND-007"]
        assert "0.4 Hz (mode 1, 50% of the mass sideways)" in found["message"]
        assert asks in found["message"]
    # A wind from the south blows along +y, which the mode does not move
    assert west.along_wind.mode == 1 and south.along_wind.mode is None
    text = (tmp_path / "out_report" / "report.md").read_text()
    assert "Flexible (n1 under 1 Hz): **yes**" in text
    assert "| 270° | 1 | 0.4 | 50% |" in text
    assert "| 180° | none of 1 | over 0.4 | |" in text
    assert "(wind from 270°, 180°)" in text


def test_no_sway_among_modes_under_1_hz_is_a_warning(tmp_path, slab, monkeypatch):
    from ifc_structural_mechanics.wind import dynamics

    monkeypatch.setattr(
        dynamics, "modal_analysis", lambda *a, **k: _modes((0.2, 0.0), (0.6, 1.0))
    )
    (result,) = wind_load_cases(
        str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam(), bearings=[270]
    )
    codes = [w["code"] for w in result.warnings]
    assert "W-WND-008" in codes and "W-WND-007" not in codes
    text = (tmp_path / "out_report" / "report.md").read_text()
    assert "Flexible (n1 under 1 Hz): not known" in text


@pytest.mark.parametrize("raises", [False, True])
def test_a_model_that_cannot_be_analysed_still_gets_its_wind_loads(
    tmp_path, slab, monkeypatch, raises
):
    from ifc_structural_mechanics.api import structural_analysis
    from ifc_structural_mechanics.utils.error_handling import MeshingError

    def failed(*args, **kwargs):
        if raises:
            raise MeshingError("no mesh", code="E-MSH-001")
        return {"status": "failed", "errors": [{"message": "E-MSH-001 no mesh"}]}

    monkeypatch.setattr(structural_analysis, "analyze_ifc", failed)
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    # A model in development: the loads are written all the same
    assert out.exists() and set(_wind_cases(out)) == {"Wind 270"}
    assert result.along_wind is None
    (found,) = [w for w in result.warnings if w["code"] == "W-WND-008"]
    assert "the modal analysis failed" in found["message"]
    assert "E-MSH-001" in found["message"] and "no mesh" in found["message"]
    report = tmp_path / "out_report"
    written = json.loads((report / "wind.json").read_text())
    assert "E-MSH-001" in written["modal"]["failed"]
    assert written["directions"][0]["along_wind"] is None
    text = (report / "report.md").read_text()
    assert "No natural frequencies: the modal analysis failed" in text


@pytest.mark.parametrize(
    "values, declared",
    [
        (
            {
                "Code": "EN 1991-1-4",
                "BasicWindVelocity": 24.0,
                "TerrainCategory": "III",
            },
            "k = 1.25 is this tool's choice, not a value of EN 1991-1-4",
        ),
        (
            {"Code": "ASCE 7-22", "BasicWindVelocity": 50.0, "TerrainCategory": "C"},
            "k = 1.6 is this tool's choice, not a value of ASCE 7-22",
        ),
    ],
)
def test_the_report_declares_the_peak_factor(tmp_path, slab, values, declared):
    _code(slab, values)
    wind_load_cases(str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam(), bearings=[0])
    report = tmp_path / "out_report"
    text = (report / "report.md").read_text()
    design = text[text.index("## Design wind") : text.index("## CFD")]
    assert declared in design
    written = json.loads((report / "wind.json").read_text())
    assert written["peak_factor_basis"].startswith(declared)


def test_no_code_declares_no_peak_factor(tmp_path, slab):
    wind_load_cases(str(slab), str(tmp_path / "out.ifc"), FakeOpenFoam(), bearings=[0])
    written = json.loads((tmp_path / "out_report" / "wind.json").read_text())
    assert written["peak_factor"] is None and written["peak_factor_basis"] is None


BOX = Path(__file__).resolve().parents[2] / "test_data" / "wind_box.ifc"


def _bbim_wind(source, target, values):
    """A copy of the file with BBIM_Wind on its analysis model."""
    ifc = ifcopenshell.open(str(source))
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.api.pset.add_pset(ifc, product=model, name="BBIM_Wind")
    ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    ifc.write(str(target))
    return target


EN_II = {"Code": "EN 1991-1-4", "BasicWindVelocity": 24.0, "TerrainCategory": "II"}


def _internal(out):
    return json.loads((out.with_name(out.stem + "_report") / "wind.json").read_text())


def _totals(out):
    model = Extractor(str(out)).extract_model()
    return {
        g.name: model.ifc_load_totals[g.id] for g in model.load_groups if g.is_load_case
    }


def test_internal_pressure_pushes_a_closed_box_out(tmp_path):
    """Four walls and a roof (10 x 20 x 10 m), no floor: the walls' loads
    cancel, the roof's lifts."""
    box = _bbim_wind(BOX, tmp_path / "box.ifc", EN_II)
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(
        str(box), str(out), FakeOpenFoam(inward=True), bearings=[270]
    )
    q = result.design.peak_pressure_at_height
    report = _internal(out)
    internal = report["internal_pressure"]
    assert internal["velocity_pressure_Pa"] == pytest.approx(q)
    assert internal["symbol"] == "cpi"
    assert len(internal["members"]) == 5 and not internal["open_members"]
    assert sum(m["area_m2"] for m in internal["members"]) == pytest.approx(800.0)
    # The code's coefficients were assumed
    assert "W-WND-009" in [w["code"] for w in report["warnings"]]
    assert set(_wind_cases(out, "Internal")) == {
        "Wind internal +0.2",
        "Wind internal -0.3",
    }
    totals = _totals(out)
    for coefficient in (0.2, -0.3):
        name = f"Wind internal {coefficient:+g}"
        lift = coefficient * q * 200.0
        assert totals[name]["force_N"] == pytest.approx([0.0, 0.0, lift], abs=1e-6)
        # About the origin, at the roof's middle (5, 10, 10)
        assert totals[name]["moment_Nm"] == pytest.approx(
            [10.0 * lift, -5.0 * lift, 0.0], abs=1e-3
        )
    (case,) = [c for c in internal["load_cases"] if c["coefficient"] == 0.2]
    assert case["pressure_Pa"] == pytest.approx(0.2 * q)
    assert case["file_force_N"] == pytest.approx(case["force_N"], abs=1e-6)
    # Uniform loads in global axes, which any program reads alike
    ifc = ifcopenshell.open(str(out))
    actions = [
        a
        for a in ifc.by_type("IfcStructuralSurfaceAction")
        if a.Name == "Wind internal +0.2"
    ]
    assert len(actions) == 5
    for action in actions:
        assert action.PredefinedType == "CONST"
        assert action.GlobalOrLocal == "GLOBAL_COORDS"
        assert action.ProjectedOrTrue == "TRUE_LENGTH"
        assert action.AppliedLoad.is_a("IfcStructuralLoadPlanarForce")
    text = (out.with_name("out_report") / "report.md").read_text()
    assert "## Internal pressure" in text and "Wind internal -0.3" in text


def _box_with_a_window(target):
    """The box with a 2 x 2 m window in its south wall (y = 0)."""
    ifc = ifcopenshell.open(str(BOX))
    wall = ifc.by_guid("2UdGuRa1zC$wodTa2LmGro")
    face = wall.Representation.Representations[0].Items[0]
    points = [
        ifc.createIfcVertexPoint(ifc.createIfcCartesianPoint(p))
        for p in ((4.0, 0.0, 2.0), (4.0, 0.0, 4.0), (6.0, 0.0, 4.0), (6.0, 0.0, 2.0))
    ]
    edges = [
        ifc.createIfcOrientedEdge(
            None, None, ifc.createIfcEdge(points[i], points[(i + 1) % 4]), True
        )
        for i in range(4)
    ]
    (outer,) = face.Bounds
    face.Bounds = [ifc.createIfcFaceOuterBound(outer.Bound, outer.Orientation)] + [
        ifc.createIfcFaceBound(ifc.createIfcEdgeLoop(edges), True)
    ]
    ifc.write(str(target))
    return target


def test_a_window_s_internal_pressure_stays_on_its_wall(tmp_path):
    """The window is shut in the CFD, so the inside pressure on it pushes on
    the wall round it: the walls still cancel and the box only lifts."""
    box = _bbim_wind(
        _box_with_a_window(tmp_path / "window.ifc"), tmp_path / "box.ifc", EN_II
    )
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(
        str(box), str(out), FakeOpenFoam(inward=True), bearings=[270]
    )
    q = result.design.peak_pressure_at_height
    internal = _internal(out)["internal_pressure"]
    (south,) = [m for m in internal["members"] if m["net_area_m2"] < m["area_m2"]]
    assert south["area_m2"] == pytest.approx(100.0)
    assert south["net_area_m2"] == pytest.approx(96.0)
    totals = _totals(out)
    for coefficient in (0.2, -0.3):
        lift = coefficient * q * 200.0
        # Less its window, the south wall would leave 4 m2 x p pushing south
        assert totals[f"Wind internal {coefficient:+g}"]["force_N"] == pytest.approx(
            [0.0, 0.0, lift], abs=1e-6
        )


def test_internal_pressure_coefficients_from_the_file(tmp_path):
    values = dict(EN_II, InternalPressureCoefficients="0.55, -0.55")
    slab = slab_off_the_ground(SLAB, tmp_path / "slab.ifc")
    slab = _bbim_wind(slab, slab, values)
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    q = result.design.peak_pressure_at_height
    cases = _wind_cases(out, "Internal")
    assert {n: c["Coefficient"] for n, c in cases.items()} == {
        "Wind internal +0.55": 0.55,
        "Wind internal -0.55": -0.55,
    }
    report = _internal(out)
    assert "W-WND-009" not in [w["code"] for w in report["warnings"]]
    # The slab has air on one side in the stand-in: a 15 m2 envelope
    totals = _totals(out)
    force = totals["Wind internal +0.55"]["force_N"]
    assert np.linalg.norm(force) == pytest.approx(0.55 * q * 15.0)
    assert force[0] == pytest.approx(0.0) and force[1] == pytest.approx(0.0)


def test_a_rerun_keeps_internal_cases_of_the_same_sign(tmp_path):
    slab = slab_off_the_ground(SLAB, tmp_path / "slab.ifc")
    slab = _bbim_wind(slab, slab, EN_II)
    first = tmp_path / "first.ifc"
    wind_load_cases(str(slab), str(first), FakeOpenFoam(), bearings=[270])
    ifc = ifcopenshell.open(str(first))
    before = {c.Name: c.GlobalId for c in ifc.by_type("IfcStructuralLoadCase")}
    (model,) = ifc.by_type("IfcStructuralAnalysisModel")
    pset = ifcopenshell.util.element.get_pset(model, "BBIM_Wind")
    ifcopenshell.api.pset.edit_pset(
        ifc,
        pset=ifc.by_id(pset["id"]),
        properties={"InternalPressureCoefficients": "0.3"},
    )
    ifc.write(str(first))
    second = tmp_path / "second.ifc"
    wind_load_cases(str(first), str(second), FakeOpenFoam(), bearings=[270])
    after = ifcopenshell.open(str(second))
    cases = {c.Name: c.GlobalId for c in after.by_type("IfcStructuralLoadCase")}
    # The positive case kept its GlobalId, the negative one went
    assert cases["Wind internal +0.3"] == before["Wind internal +0.2"]
    assert "Wind internal -0.3" not in cases
    assert set(cases) == {"Dead", "Wind 270", "Wind internal +0.3"}
    names = {a.Name for a in after.by_type("IfcStructuralSurfaceAction")}
    assert names == {"Wind 270", "Wind internal +0.3"}


def test_a_rerun_of_fewer_directions_warns_of_the_others(tmp_path, slab):
    first = tmp_path / "first.ifc"
    wind_load_cases(str(slab), str(first), FakeOpenFoam(), bearings=[270, 0])
    ifc = ifcopenshell.open(str(first))
    (wind_000,) = [
        c for c in ifc.by_type("IfcStructuralLoadCase") if c.Name == "Wind 000"
    ]
    combination = ifcopenshell.api.structural.add_structural_load_group(
        ifc, name="ULS wind"
    )
    combination.PredefinedType = "LOAD_COMBINATION"
    ifcopenshell.api.group.assign_group(ifc, products=[wind_000], group=combination)
    ifc.write(str(first))
    # The same directions again: every case is replaced, nothing is left over
    again = tmp_path / "again.ifc"
    wind_load_cases(str(first), str(again), FakeOpenFoam(), bearings=[270, 0])
    assert "W-WND-012" not in [w["code"] for w in _internal(again)["warnings"]]
    # One of them: the other is kept, and said to be
    fewer = tmp_path / "fewer.ifc"
    wind_load_cases(str(first), str(fewer), FakeOpenFoam(), bearings=[270])
    (left,) = [w for w in _internal(fewer)["warnings"] if w["code"] == "W-WND-012"]
    assert "Wind 000" in left["message"] and "ULS wind" not in left["message"]
    assert "in load combinations: Wind 000" in left["message"]
    assert left["ifc_guids"] == [wind_000.GlobalId]
    kept = ifcopenshell.open(str(fewer))
    names = {c.Name for c in kept.by_type("IfcStructuralLoadCase")}
    assert {"Wind 270", "Wind 000"} <= names


def test_asce_internal_pressure_is_qh_kd_gcpi(tmp_path):
    values = {"Code": "ASCE 7-22", "BasicWindVelocity": 50.0, "TerrainCategory": "C"}
    slab = slab_off_the_ground(SLAB, tmp_path / "slab.ifc")
    slab = _bbim_wind(slab, slab, values)
    out = tmp_path / "out.ifc"
    (result,) = wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    internal = _internal(out)["internal_pressure"]
    assert internal["symbol"] == "GCpi"
    assert internal["pressure_factor"] == pytest.approx(0.85)
    pressures = {c["coefficient"]: c["pressure_Pa"] for c in internal["load_cases"]}
    qh = result.design.peak_pressure_at_height
    assert pressures == pytest.approx(
        {0.18: 0.18 * 0.85 * qh, -0.18: -0.18 * 0.85 * qh}
    )


def test_no_code_no_internal_pressure(tmp_path, slab):
    out = tmp_path / "out.ifc"
    wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    report = _internal(out)
    assert report["internal_pressure"] is None
    assert [w["code"] for w in report["warnings"]] == ["W-WND-010"]
    assert not _wind_cases(out, "Internal")


def test_zero_coefficient_is_no_internal_pressure(tmp_path):
    slab = slab_off_the_ground(SLAB, tmp_path / "slab.ifc")
    slab = _bbim_wind(slab, slab, dict(EN_II, InternalPressureCoefficients="0"))
    out = tmp_path / "out.ifc"
    wind_load_cases(str(slab), str(out), FakeOpenFoam(), bearings=[270])
    assert not _wind_cases(out, "Internal")
    report = _internal(out)
    assert report["internal_pressure"]["load_cases"] == []
    assert report["warnings"] == []
