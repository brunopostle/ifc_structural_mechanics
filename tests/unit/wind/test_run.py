"""Wind load cases from CFD into a copy of the file, with a stand-in for OpenFOAM."""

from pathlib import Path
from typing import List

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.api.root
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

    def __init__(self, moment_offset=(0.0, 0.0, 0.0)):
        self.runs: List[Path] = []
        # Added to the moment the faces give, as from another run
        self.moment_offset = np.asarray(moment_offset, dtype=float)

    def run(self, case: Path) -> None:
        self.runs.append(case)
        surface = pv.read(str(case / "constant" / "triSurface" / "building.stl"))
        surface.cell_data["pStatic"] = [PRESSURE] * surface.n_cells
        boundary = case / "VTK" / "openfoam_400" / "boundary"
        boundary.mkdir(parents=True)
        surface.save(str(boundary / "buildings.vtp"))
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


@pytest.fixture
def slab(tmp_path):
    return slab_off_the_ground(SLAB, tmp_path / "slab.ifc")


def _wind_cases(path):
    ifc = ifcopenshell.open(str(path))
    return {
        case.Name: ifcopenshell.util.element.get_pset(case, "BBIM_Wind")
        for case in ifc.by_type("IfcStructuralLoadCase")
        if ifcopenshell.util.element.get_pset(case, "BBIM_Wind")
    }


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
    factor = 1.2 * annex.peak_velocity_pressure(site, h, 0.0)
    factor /= cfd_mean_pressure(h, 25.0, 10.0, 0.3)
    assert abs(result.total_force[2]) == pytest.approx(PRESSURE * 15.0 * factor)
    assert result.ifc_force == pytest.approx(result.total_force, abs=1e-6)
    (case,) = _wind_cases(out).values()
    assert case["Code"] == "EN 1991-1-4" and case["PeakFactor"] == 1.2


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
        factor = 1.2 * UKAnnex().peak_velocity_pressure(site, h, bearing, h)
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
    assert any(
        m.startswith("Site altitude = 200.0 from RefElevation") for m in messages
    )
