"""Design wind pressures by EN 1991-1-4 and its national annexes (wind/codes.py)."""

import math

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.api.root
import numpy as np
import pytest

from ifc_structural_mechanics.utils.error_handling import WindLoadError
from ifc_structural_mechanics.wind.codes import (
    NationalAnnex,
    SiteWind,
    annex_for,
    cfd_mean_pressure,
    design_factors,
    read_site,
)

EN = NationalAnnex()


def _site(terrain="II", **kwargs):
    return SiteWind("EN 1991-1-4", 25.0, terrain, **kwargs)


def test_peak_velocity_pressure_by_hand():
    # Terrain II, vb,0 25 m/s, z 10 m, every factor its recommended value:
    # kr = 0.19 (0.05 / 0.05)^0.07 = 0.19           (4.5)
    # cr = 0.19 ln(10 / 0.05) = 0.19 x 5.29832 = 1.006680   (4.4)
    # vm = 1.006680 x 1.0 x 25 = 25.1670 m/s        (4.3)
    # Iv = 1.0 / (1.0 x 5.29832) = 0.188739         (4.7)
    # qp = (1 + 7 x 0.188739) x 0.5 x 1.25 x 25.1670^2
    #    = 2.321173 x 395.8610 = 918.86 Pa          (4.8)
    site = _site()
    assert EN.terrain_factor(site) == pytest.approx(0.19)
    assert EN.roughness_factor(site, 10.0) == pytest.approx(1.006680, abs=1e-6)
    assert EN.mean_velocity(site, 10.0, 0.0) == pytest.approx(25.1670, abs=1e-4)
    assert EN.turbulence_intensity(site, 10.0) == pytest.approx(0.188739, abs=1e-6)
    assert EN.peak_velocity_pressure(site, 10.0, 0.0) == pytest.approx(918.86, abs=0.01)


# EN 1991-1-4 Figure 4.2, ce(z) read off the chart (to about 0.05)
FIGURE_4_2 = {
    "0": {10: 3.0, 100: 4.45},
    "I": {10: 2.75, 100: 4.3},
    "II": {10: 2.35, 100: 4.0},
    "III": {2: 1.28, 10: 1.7, 100: 3.45},
    "IV": {2: 1.18, 10: 1.18, 100: 2.95},
}


@pytest.mark.parametrize("terrain", FIGURE_4_2)
def test_exposure_factor_is_figure_4_2(terrain):
    site = _site(terrain)
    qb = 0.5 * EN.air_density * site.basic_velocity**2
    for z, ce in FIGURE_4_2[terrain].items():
        assert EN.peak_velocity_pressure(site, z, 0.0) / qb == pytest.approx(
            ce, abs=0.06
        ), z


def test_below_zmin_the_pressure_is_that_at_zmin():
    site = _site("IV")
    assert EN.peak_velocity_pressure(site, 3.0, 0.0) == pytest.approx(
        EN.peak_velocity_pressure(site, 10.0, 0.0)
    )


def test_factors_of_the_basic_velocity():
    assert EN.probability_factor(_site(return_period=50.0)) == pytest.approx(1.0)
    # (4.2) for 10 years: ((1 - 0.2 ln(-ln 0.9)) / 1.780388)^0.5 = 0.9025
    expected = ((1 - 0.2 * math.log(-math.log(0.9))) / 1.780388) ** 0.5
    assert EN.probability_factor(_site(return_period=10.0)) == pytest.approx(
        expected, rel=1e-5
    )
    sectors = tuple(0.7 + 0.025 * i for i in range(12))
    site = _site(directional=sectors, season=0.9)
    # 100 degrees is in the sector centred on 90
    assert EN.basic_velocity(site, 100.0) == pytest.approx(sectors[3] * 0.9 * 25.0)
    assert EN.basic_velocity(site, 350.0) == pytest.approx(sectors[0] * 0.9 * 25.0)


@pytest.mark.parametrize(
    "z, height, width, ze",
    [
        (3.0, 8.0, 20.0, 8.0),  # h <= b: one part, ze = h
        (5.0, 30.0, 20.0, 20.0),  # b < h <= 2b: the lower part, ze = b
        (25.0, 30.0, 20.0, 30.0),  # and the upper, ze = h
        (5.0, 100.0, 20.0, 20.0),  # h > 2b: the lower part
        (90.0, 100.0, 20.0, 100.0),  # the upper part, b from the top
        (41.2, 100.0, 20.0, 42.0),  # a strip of 2 m: its top
        (42.0, 100.0, 20.0, 42.0),
    ],
)
def test_reference_heights_of_figure_7_4(z, height, width, ze):
    assert EN.windward_reference_height(z, height, width, 2.0) == pytest.approx(ze)


def test_design_factors_refer_the_cfd_to_qp_at_ze():
    # A wall facing the wind (pressure on it) and a roof (suction)
    centres = np.array([[0.0, 0.0, 3.0], [5.0, 0.0, 8.0]])
    normals = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0]])
    forces = np.array([[50.0, 0.0, 0.0], [0.0, 0.0, 30.0]])
    site = _site()
    design = design_factors(
        EN, site, 0.0, centres, forces, normals, 0.0, 8.0, 20.0, 0.5, 25.0, 10.0, 0.05
    )
    expected = (
        1.2
        * EN.peak_velocity_pressure(site, 8.0, 0.0)
        / cfd_mean_pressure(8.0, 25.0, 10.0, 0.05)
    )
    assert design.factors == pytest.approx([expected, expected])
    assert design.windward_faces == 1
    # The CFD's own profile: Uref at Zref
    assert cfd_mean_pressure(10.0, 25.0, 10.0, 0.05) == pytest.approx(
        0.5 * 1.225 * 625.0
    )


def test_a_tall_building_s_windward_wall_has_strips():
    centres = np.array([[0.0, 0.0, 5.0], [0.0, 0.0, 41.2], [0.0, 0.0, 41.2]])
    normals = np.array([[1.0, 0.0, 0.0]] * 3)
    # The third face is under suction: not windward, ze = h
    forces = np.array([[10.0, 0.0, 0.0], [10.0, 0.0, 0.0], [-10.0, 0.0, 0.0]])
    site = _site()
    design = design_factors(
        EN, site, 0.0, centres, forces, normals, 0.0, 100.0, 20.0, 2.0, 25, 10, 0.05
    )

    def factor(ze):
        return (
            1.2
            * EN.peak_velocity_pressure(site, ze, 0.0)
            / cfd_mean_pressure(ze, 25.0, 10.0, 0.05)
        )

    assert design.factors == pytest.approx([factor(20.0), factor(42.0), factor(100.0)])


def _file(site=None, model=None):
    ifc = ifcopenshell.file(schema="IFC4")
    ifcopenshell.api.root.create_entity(ifc, ifc_class="IfcProject")
    analysis_model = ifcopenshell.api.root.create_entity(
        ifc, ifc_class="IfcStructuralAnalysisModel"
    )
    for values, holder in ((site, "IfcSite"), (model, None)):
        if values is None:
            continue
        entity = (
            ifcopenshell.api.root.create_entity(ifc, ifc_class=holder)
            if holder
            else analysis_model
        )
        pset = ifcopenshell.api.pset.add_pset(ifc, product=entity, name="BBIM_Wind")
        ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties=values)
    return ifc, analysis_model


def test_the_design_situation_replaces_the_site():
    ifc, model = _file(
        site={
            "Code": "EN 1991-1-4",
            "BasicWindVelocity": 24.0,
            "TerrainCategory": "iii",
        },
        model={"ReturnPeriod": 10.0, "BasicWindVelocity": 26.0},
    )
    site = read_site(ifc, model)
    assert site.basic_velocity == 26.0 and site.terrain == "III"
    assert site.return_period == 10.0 and site.season is None
    assert site.sources["BasicWindVelocity"].startswith("IfcStructuralAnalysisModel")
    assert site.sources["Code"].startswith("IfcSite")
    assert isinstance(annex_for(site), NationalAnnex)
    assert annex_for(site).roughness_length(site) == 0.3


def test_no_code_is_no_design():
    ifc, model = _file(site={"BasicWindVelocity": 24.0})
    assert read_site(ifc, model) is None


@pytest.mark.parametrize(
    "values, says",
    [
        ({"TerrainCategory": "II"}, "BasicWindVelocity"),
        ({"BasicWindVelocity": 24.0}, "TerrainCategory"),
        ({"BasicWindVelocity": 24.0, "TerrainCategory": "V"}, "one of"),
        ({"BasicWindVelocity": -3.0, "TerrainCategory": "II"}, "more than 0"),
        (
            {
                "BasicWindVelocity": 24.0,
                "TerrainCategory": "II",
                "DirectionalFactors": "1, 1, 1",
            },
            "twelve",
        ),
    ],
)
def test_wind_data_missing_or_wrong_is_an_error(values, says):
    ifc, model = _file(model={"Code": "EN 1991-1-4", **values})
    with pytest.raises(WindLoadError) as error:
        read_site(ifc, model)
    assert error.value.code == "E-WND-015" and says in str(error.value)


def test_a_code_not_known_is_an_error():
    ifc, model = _file(
        model={"Code": "XX 1", "BasicWindVelocity": 24.0, "TerrainCategory": "II"}
    )
    with pytest.raises(WindLoadError) as error:
        annex_for(read_site(ifc, model))
    assert error.value.code == "E-WND-016"
    assert error.value.ifc_guids == [model.GlobalId]
