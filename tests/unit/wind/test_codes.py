"""Design wind pressures by EN 1991-1-4 and its national annexes (wind/codes.py)."""

import math

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.unit
import numpy as np
import pytest

from ifc_structural_mechanics.utils.error_handling import WindLoadError
from ifc_structural_mechanics.wind.codes import (
    ASCE7,
    NationalAnnex,
    SiteWind,
    UKAnnex,
    annex_for,
    cfd_mean_pressure,
    describe,
    design_factors,
    outside_calibration,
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
        1.25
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
            1.25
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
    assert annex_for(site).roughness_length(site, 0.0) == 0.3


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


# SCI P394 Figure 9.2, Sheffield Bioincubator: sectors S1 (centred on 330
# degrees) to S12 (300), vmap 22.1 m/s, A 105 m, h 27 m
SHEFFIELD = {
    "displacement": (0, 10, 10, 10, 10, 10, 10, 0, 0, 0, 0, 0),
    "shore": (100, 100, 100, 90, 100, 100, 100, 100, 100, 100, 85, 100),
    "town": (4, 5, 4, 5, 5, 2, 3, 4, 4, 2, 2, 3),
    "qp": (682, 518, 459, 455, 466, 479, 563, 733, 878, 1058, 1040, 858),
}
UK = UKAnnex()


def _by_bearing(values):
    """S1..S12 to the sectors centred on 0, 30, ... 330 degrees."""
    return tuple(float(v) for v in values[1:] + values[:1])


def _sheffield(**kwargs):
    values = dict(
        altitude=105.0,
        shore_distance=_by_bearing(SHEFFIELD["shore"]),
        town_distance=_by_bearing(SHEFFIELD["town"]),
        displacement=_by_bearing(SHEFFIELD["displacement"]),
    )
    values.update(kwargs)
    return SiteWind("BS EN 1991-1-4", 22.1, "", **values)


def test_uk_altitude_factor():
    # P394 Stage 2: 1.095 for the Sheffield building, 1 + 0.001 A below zs 10 m
    assert UK.altitude_factor(105.0, 27.0) == pytest.approx(1.0953, abs=1e-4)
    assert UK.altitude_factor(105.0, 16.0) == pytest.approx(1.105)
    assert UK.altitude_factor(105.0) == pytest.approx(1.105)


def test_uk_directional_factors_are_table_na_1():
    site = _sheffield()
    assert [UK.directional_factor(site, 330.0 + 30 * i) for i in range(12)] == [
        0.82, 0.78, 0.73, 0.73, 0.74, 0.73, 0.80, 0.85, 0.93, 1.00, 0.99, 0.91
    ]  # fmt: skip
    # A sector is 30 degrees wide about its centre
    assert UK.directional_factor(site, 254.0) == 1.00
    assert UK.directional_factor(site, 256.0) == 0.99


@pytest.mark.parametrize(
    "shore, z, ce",
    # P394 Figure 9.2 and the RWDI ENcalculator (Figure 9.4: 85 km, 27 m)
    [(100, 27, 2.98), (100, 17, 2.67), (90, 17, 2.68), (85, 27, 2.993)],
)
def test_uk_exposure_factor_is_figure_na_7(shore, z, ce):
    site = _sheffield(shore_distance=(float(shore),) * 12, displacement=None)
    assert UK.exposure_factor(site, z, 0.0) == pytest.approx(ce, abs=0.015)


def test_uk_town_factor_is_figure_na_8():
    # ENcalculator (P394 Figure 9.4): 2 km into town, 27 m: 0.981
    site = _sheffield(town_distance=(2.0,) * 12, displacement=None)
    assert UK.town_factor(site, 27.0, 0.0) == pytest.approx(0.981, abs=0.003)
    # Under 0.1 km into town is country (P394 Stage 9), and so is no distance
    site = _sheffield(town_distance=(0.05,) * 12, displacement=None)
    assert UK.town_factor(site, 27.0, 0.0) == 1.0
    assert UK.roughness_length(site, 0.0) == 0.05
    site = _sheffield(town_distance=None, displacement=None)
    assert UK.town_factor(site, 27.0, 0.0) == 1.0
    assert UK.roughness_length(_sheffield(), 0.0) == 0.3


def test_uk_peak_velocity_pressure_is_the_sheffield_example():
    site = _sheffield()
    # The sheet rounds c_alt 1.095 up to 1.1 and reads the charts to 0.01
    calt = (UK.altitude_factor(105.0, 27.0) / 1.1) ** 2
    for i, expected in enumerate(SHEFFIELD["qp"]):
        bearing = (330.0 + 30.0 * i) % 360.0
        qp = UK.peak_velocity_pressure(site, 27.0, bearing, height=27.0)
        assert qp == pytest.approx(expected * calt, rel=0.01), f"S{i + 1}"


def test_uk_displacement_is_at_most_0_6_h():
    site = _sheffield(displacement=(20.0,) * 12)
    # h_dis 20 m is held to 0.6 x 27 = 16.2 m, and z - h_dis to 0.4 h
    assert UK.effective_height(site, 27.0, 0.0, 27.0) == pytest.approx(10.8)
    assert UK.effective_height(site, 12.0, 0.0, 27.0) == pytest.approx(10.8)
    assert UK.effective_height(_sheffield(), 1.0, 0.0, None) == 2.0


def test_uk_orography():
    # P394 Figure 9.2, S4: co 1.11, foot of the hill at 45 m: 455 Pa to 465 Pa
    # with the sheet's rounded c_alt (1.04 / 1.1); here unrounded
    site = _sheffield(orography=1.11, orography_base_altitude=45.0)
    ratio = UK.altitude_factor(45.0, 27.0) / UK.altitude_factor(105.0, 27.0)
    assert UK.orographic(site, 27.0) == pytest.approx(
        (ratio * 1.71 / 1.6) ** 2, rel=1e-12
    )
    assert UK.orographic(site, 27.0) == pytest.approx(465 / 455, rel=0.015)
    assert UK.orographic(_sheffield(orography=1.0), 27.0) == 1.0
    site = _sheffield(
        orography=1.11,
        orography_base_altitude=45.0,
        sources={"OrographyFactor": "IfcSite X"},
    )
    with pytest.raises(WindLoadError) as error:
        UK.peak_velocity_pressure(site, 60.0, 0.0, height=60.0)
    assert error.value.code == "E-WND-017"


UK_FILE = {
    "Code": "BS EN 1991-1-4",
    "BasicWindVelocity": 22.1,
    "SiteAltitude": 105.0,
    "DistanceToShore": "100, 100, 90, 100, 100, 100, 100, 100, 100, 85, 100, 100",
}


def test_uk_wind_data_from_the_file():
    ifc, model = _file(
        site=UK_FILE,
        model={
            "DistanceInTown": "5, 4, 5, 5, 2, 3, 4, 4, 2, 2, 3, 4",
            "DisplacementHeight": "10, 10, 10, 10, 10, 10, 0, 0, 0, 0, 0, 0",
        },
    )
    site = read_site(ifc, model)
    assert isinstance(annex_for(site), UKAnnex)
    assert site.altitude == 105.0 and site.shore_distance[2] == 90.0
    assert site.town_distance[0] == 5.0 and site.displacement[6] == 0.0
    assert site.sources["DistanceInTown"].startswith("IfcStructuralAnalysisModel")


@pytest.mark.parametrize(
    "drop, add, says",
    [
        ("SiteAltitude", {}, "BBIM_Wind.SiteAltitude"),
        ("DistanceToShore", {}, "BBIM_Wind.DistanceToShore"),
        (None, {"TerrainCategory": "II"}, "not used by BS EN 1991-1-4"),
        (None, {"DistanceInTown": "1, 2"}, "twelve distances"),
        (None, {"DisplacementHeight": "5" + ", 0" * 11}, "country terrain"),
        (None, {"OrographyFactor": 1.2}, "foot of the hill"),
    ],
)
def test_uk_wind_data_missing_or_wrong_is_an_error(drop, add, says):
    values = {k: v for k, v in UK_FILE.items() if k != drop}
    ifc, model = _file(model={**values, **add})
    with pytest.raises(WindLoadError) as error:
        read_site(ifc, model)
    assert error.value.code == "E-WND-015" and says in str(error.value)


def test_uk_properties_are_not_used_by_the_recommended_values():
    ifc, model = _file(
        model={
            "Code": "EN 1991-1-4",
            "BasicWindVelocity": 24.0,
            "TerrainCategory": "II",
            "SiteAltitude": 100.0,
        }
    )
    with pytest.raises(WindLoadError) as error:
        read_site(ifc, model)
    assert error.value.code == "E-WND-015" and "not used by EN" in str(error.value)


def _uk_file(building=None, site_attributes=None, mm=False, **model):
    """A UK file with no SiteAltitude, the altitude from the IFC's own."""
    values = {k: v for k, v in UK_FILE.items() if k != "SiteAltitude"}
    ifc, analysis_model = _file(model={**values, **model})
    if mm:
        ifcopenshell.api.unit.assign_unit(ifc)
    for value in building or ():
        entity = ifcopenshell.api.root.create_entity(ifc, ifc_class="IfcBuilding")
        pset_value, attribute = value
        if attribute is not None:
            entity.ElevationOfTerrain = attribute
        if pset_value is not None:
            pset = ifcopenshell.api.pset.add_pset(
                ifc, product=entity, name="Pset_BuildingCommon"
            )
            ifcopenshell.api.pset.edit_pset(
                ifc, pset=pset, properties={"ElevationOfTerrain": pset_value}
            )
    if site_attributes is not None:
        site = ifcopenshell.api.root.create_entity(ifc, ifc_class="IfcSite")
        elevation, origin = site_attributes
        site.RefElevation = elevation
        if origin is not None:
            matrix = np.eye(4)
            matrix[2][3] = origin
            ifcopenshell.api.geometry.edit_object_placement(
                ifc, product=site, matrix=matrix, is_si=False
            )
    return ifc, analysis_model


def test_uk_altitude_from_the_building_s_elevation_of_terrain():
    # IFC4.3's property, then IFC4's attribute (deprecated in IFC4.3)
    ifc, model = _uk_file(building=[(105.0, 90.0)])
    site = read_site(ifc, model)
    assert site.altitude == 105.0
    assert site.sources["SiteAltitude"].startswith(
        "Pset_BuildingCommon.ElevationOfTerrain of IfcBuilding"
    )
    assert "Site altitude = 105 from Pset_" in " | ".join(describe(site))
    ifc, model = _uk_file(building=[(None, 90.0)])
    site = read_site(ifc, model)
    assert site.altitude == 90.0
    assert site.sources["SiteAltitude"].startswith("ElevationOfTerrain of IfcBuilding")
    # In the project's length unit
    ifc, model = _uk_file(building=[(None, 90000.0)], mm=True)
    assert read_site(ifc, model).altitude == pytest.approx(90.0)


def test_uk_site_altitude_replaces_the_ifc_s_own():
    ifc, model = _uk_file(building=[(105.0, None)], SiteAltitude=120.0)
    site = read_site(ifc, model)
    assert site.altitude == 120.0
    assert site.sources["SiteAltitude"].startswith("IfcStructuralAnalysisModel")
    assert "BBIM_Wind.SiteAltitude = 120 from" in " | ".join(describe(site))


def test_uk_buildings_that_disagree_need_the_site_altitude():
    ifc, model = _uk_file(building=[(105.0, None), (98.0, None)])
    with pytest.raises(WindLoadError) as error:
        read_site(ifc, model)
    assert error.value.code == "E-WND-015" and "SiteAltitude" in str(error.value)
    # The same value from each is no disagreement
    ifc, model = _uk_file(building=[(105.0, None), (None, 105.0)])
    assert read_site(ifc, model).altitude == 105.0


def test_uk_altitude_from_the_site_s_datum_and_the_ground():
    # The site's datum is 100 m above the sea and its origin 2 m above the
    # model's z = 0, which is thus at 98 m; the ground is at z = 1.5 m
    ifc, model = _uk_file(site_attributes=(100.0, 2.0))
    site = read_site(ifc, model)
    assert site.altitude is None and site.datum_elevation == pytest.approx(98.0)
    with pytest.raises(WindLoadError) as error:
        UK.peak_velocity_pressure(site, 10.0, 0.0, height=10.0)
    assert error.value.code == "E-WND-015"
    assert site.with_ground(1.5).altitude == pytest.approx(99.5)
    # A building's ElevationOfTerrain comes first
    ifc, model = _uk_file(building=[(105.0, None)], site_attributes=(100.0, None))
    assert read_site(ifc, model).altitude == 105.0


def test_uk_no_altitude_anywhere_is_an_error():
    ifc, model = _uk_file()
    with pytest.raises(WindLoadError) as error:
        read_site(ifc, model)
    assert error.value.code == "E-WND-015" and "RefElevation" in str(error.value)


def test_the_recommended_values_need_no_altitude():
    ifc, model = _file(
        model={
            "Code": "EN 1991-1-4",
            "BasicWindVelocity": 24.0,
            "TerrainCategory": "II",
        }
    )
    ifcopenshell.api.root.create_entity(
        ifc, ifc_class="IfcBuilding"
    ).ElevationOfTerrain = 50.0
    assert read_site(ifc, model).altitude is None


# ASCE 7-22 Table 26.10-1, Kz by height (ft) and exposure, as the ICC's
# "Demystifying Loads for Building Officials" (2024 IBC and ASCE 7-22) prints
# it; 7-22 changed B above 30 ft and C above 120 ft
TABLE_26_10_1 = {
    15: (0.57, 0.85, 1.03),
    20: (0.62, 0.90, 1.08),
    30: (0.70, 0.98, 1.16),
    60: (0.83, 1.13, 1.31),
    100: (0.95, 1.26, 1.43),
    140: (1.04, 1.34, 1.52),
    200: (1.14, 1.44, 1.61),
    300: (1.27, 1.57, 1.73),
    400: (1.38, 1.66, 1.82),
}
ASCE = ASCE7()
FT = 0.3048
MPH = 0.44704
PSF = 47.880259


def _asce(exposure="B", velocity=105 * MPH, **kwargs):
    return SiteWind("ASCE 7-22", velocity, exposure, **kwargs)


@pytest.mark.parametrize("feet", TABLE_26_10_1)
def test_asce_kz_is_table_26_10_1(feet):
    # The table keeps 7-16's values for D, for C up to 120 ft and for B up to
    # 30 ft; the footnote's formula, which Example 5.12 uses, is within 0.015
    for exposure, kz in zip("BCD", TABLE_26_10_1[feet]):
        found = ASCE.exposure_coefficient(_asce(exposure), feet * FT)
        assert found == pytest.approx(kz, abs=0.015)


def test_asce_kz_below_15_ft_is_that_at_15_ft():
    site = _asce("C")
    assert ASCE.exposure_coefficient(site, 1.0) == ASCE.exposure_coefficient(
        site, 15 * FT
    )


# Example 5.12 of Structural Load Determination: 2024 IBC and ASCE/SEI 7-22
# (in the ICC's slides): V 105 mph, exposure B, Kzt = Ke = 1; z ft, Kz, qz psf
EXAMPLE_5_12 = [
    (9.5, 0.57, 16.1),
    (19.0, 0.61, 17.2),
    (28.5, 0.68, 19.2),
    (47.5, 0.78, 22.0),
    (66.5, 0.85, 24.0),
    (95.0, 0.94, 26.5),
    (123.5, 1.01, 28.5),
    (142.5, 1.04, 29.4),
]


@pytest.mark.parametrize("feet, kz, qz", EXAMPLE_5_12)
def test_asce_velocity_pressure_is_example_5_12(feet, kz, qz):
    site = _asce()
    assert ASCE.exposure_coefficient(site, feet * FT) == pytest.approx(kz, abs=0.006)
    # The example's qz are of its Kz to two figures
    assert ASCE.peak_velocity_pressure(site, feet * FT, 0.0) / PSF == pytest.approx(
        qz, rel=0.01
    )


def test_asce_factors_of_the_velocity_pressure():
    plain = ASCE.peak_velocity_pressure(_asce(), 10.0, 0.0)
    # Denver, 5280 ft: Ke 0.83
    denver = _asce(altitude=5280 * FT)
    assert ASCE.elevation_factor(denver) == pytest.approx(0.826, abs=0.001)
    assert ASCE.peak_velocity_pressure(denver, 10.0, 0.0) == pytest.approx(
        0.826 * plain, rel=1e-3
    )
    assert ASCE.peak_velocity_pressure(
        _asce(topographic=1.2), 10.0, 0.0
    ) == pytest.approx(1.2 * plain)
    # The map's V is used as it is, whatever the direction
    assert ASCE.basic_velocity(_asce(), 123.0) == 105 * MPH
    # Kd G: 0.85 x 0.85 for a rigid building, else the file's
    assert ASCE.pressure_factor(_asce()) == pytest.approx(0.7225)
    assert ASCE.pressure_factor(_asce(directionality=0.9, gust=0.93)) == pytest.approx(
        0.837
    )
    assert ASCE.roughness_length(_asce("D"), 0.0) == 0.005


def test_asce_design_factors_take_qz_windward_and_qh_elsewhere():
    # A windward wall at 3 m and 12 m, a leeward wall and a roof
    centres = np.array(
        [[0.0, 0.0, 3.0], [0.0, 0.0, 12.0], [10.0, 0.0, 12.0], [5.0, 0.0, 20.0]]
    )
    normals = np.array(
        [[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, -1.0]]
    )
    forces = np.array(
        [[50.0, 0.0, 0.0], [50.0, 0.0, 0.0], [20.0, 0.0, 0.0], [0.0, 0.0, 30.0]]
    )
    site = _asce("C", 50.0)
    design = design_factors(
        ASCE,
        site,
        0.0,
        centres,
        forces,
        normals,
        0.0,
        20.0,
        30.0,
        0.5,
        25.0,
        10.0,
        0.02,
    )

    def factor(ze):
        return (
            1.6
            * 0.85
            * 0.85
            * ASCE.peak_velocity_pressure(site, ze, 0.0)
            / cfd_mean_pressure(ze, 25.0, 10.0, 0.02)
        )

    # Below 15 ft the wall takes qz and the CFD's pressure at 15 ft
    assert design.factors == pytest.approx(
        [factor(15 * FT), factor(12.0), factor(20.0), factor(20.0)]
    )
    assert design.windward_faces == 2
    assert design.peak_pressure_at_height == pytest.approx(
        ASCE.peak_velocity_pressure(site, 20.0, 0.0)
    )
    assert (design.velocity_symbol, design.pressure_symbol) == ("V", "qz")


def test_asce_wind_data_from_the_file():
    ifc, model = _file(
        site={"Code": "ASCE 7-22", "BasicWindVelocity": 50.0, "TerrainCategory": "c"},
        model={"GustEffectFactor": 0.93, "TopographicFactor": 1.1},
    )
    site = read_site(ifc, model)
    assert isinstance(annex_for(site), ASCE7)
    assert site.terrain == "C" and site.gust == 0.93 and site.topographic == 1.1
    assert site.directionality is None and site.altitude is None
    assert "BBIM_Wind.GustEffectFactor = 0.93 from IfcStructuralAnalysisModel" in (
        "\n".join(describe(site))
    )


@pytest.mark.parametrize(
    "values, says",
    [
        ({"Code": "ASCE 7-22", "TerrainCategory": "II"}, "B, C, D"),
        ({"Code": "ASCE 7-22", "ReturnPeriod": 10.0}, "not used by ASCE 7-22"),
        ({"Code": "ASCE 7-22", "DirectionalityFactor": 0.0}, "more than 0"),
        (
            {"Code": "EN 1991-1-4", "TerrainCategory": "II", "GustEffectFactor": 0.85},
            "not used by EN 1991-1-4",
        ),
    ],
)
def test_asce_wind_data_missing_or_wrong_is_an_error(values, says):
    ifc, model = _file(
        model={"BasicWindVelocity": 50.0, "TerrainCategory": "B", **values}
    )
    with pytest.raises(WindLoadError) as error:
        read_site(ifc, model)
    assert error.value.code == "E-WND-015" and says in str(error.value)


def _product(terms, *names):
    values = dict(terms)
    return float(np.prod([values[n] for n in names]))


def test_en_terms_give_vb_and_qp_at_h():
    site = _site("III", orography=1.1, season=0.9, return_period=10.0)
    terms = EN.terms(site, 0.0, 12.0)
    vb = 25.0 * _product(terms, "c_dir", "c_season", "c_prob")
    assert vb == pytest.approx(EN.basic_velocity(site, 0.0))
    iv = dict(terms)["Iv(h)"]
    qp = (1 + 7 * iv) * 0.5 * 1.25 * (vb * _product(terms, "cr(h)", "co(h)")) ** 2
    assert qp == pytest.approx(EN.peak_velocity_pressure(site, 12.0, 0.0, 12.0))


@pytest.mark.parametrize("bearing", [0.0, 90.0, 240.0])
def test_uk_terms_give_vb_and_qp_at_h(bearing):
    site = _sheffield(
        orography=1.11, orography_base_altitude=45.0, season=0.85, return_period=10
    )
    terms = UK.terms(site, bearing, 27.0)
    vb = 22.1 * _product(terms, "c_alt", "c_dir", "c_season", "c_prob")
    assert vb == pytest.approx(UK.basic_velocity(site, bearing, 27.0))
    qp = 0.613 * vb**2 * _product(terms, "c_e(h)", "c_e,T(h)", "qp(o)/qp")
    assert qp == pytest.approx(
        UK.peak_velocity_pressure(site, 27.0, bearing, 27.0), rel=1e-3
    )


def test_asce_terms_give_qh_then_kd_and_g():
    site = _asce("C", topographic=1.1, altitude=1500.0, gust=0.9)
    terms = ASCE.terms(site, 0.0, 20.0)
    qh = 0.613 * (105 * MPH) ** 2 * _product(terms, "Kz(h)", "Kzt", "Ke")
    assert qh == pytest.approx(ASCE.peak_velocity_pressure(site, 20.0, 0.0))
    assert _product(terms, "Kd", "G") == pytest.approx(0.85 * 0.9)
    assert ASCE.pressure_factor(site) == pytest.approx(0.85 * 0.9)


def test_describe_gives_numbers_plainly():
    site = _sheffield(
        sources={"DistanceToShore": "IfcSite X", "BasicWindVelocity": "IfcSite X"}
    )
    lines = describe(site)
    assert "BBIM_Wind.BasicWindVelocity = 22.1 from IfcSite X" in lines
    assert any(
        line.startswith("BBIM_Wind.DistanceToShore = 100, 100, 90, 100,")
        for line in lines
    )


# The UWO/NIST buildings of openfoam-wind validation section 6: eaves and plan
# sides in ft, the 1:12 or 1/4:12 ridge along the long side
UWO_BUILDINGS = {
    "ou1": (12, 160, 250, 1 / 12),
    "ii1": (12, 80, 125, 1 / 48),
    "ox1": (40, 160, 250, 1 / 12),
    "jn1": (12, 40, 62.5, 1 / 12),
    "ik1": (24, 80, 125, 1 / 48),
    "im1": (40, 80, 125, 1 / 48),
    "jp1": (40, 40, 62.5, 1 / 12),
}


@pytest.mark.parametrize("name", sorted(UWO_BUILDINGS))
def test_the_buildings_k_was_calibrated_on_are_inside_its_range(name):
    """Measured to the ridge, as the tool measures the CFD surfaces."""
    eaves, width, _, slope = UWO_BUILDINGS[name]
    ridge = (eaves + width / 2 * slope) * 0.3048
    assert outside_calibration(ridge, width * 0.3048, 1.2) is None


def test_a_building_higher_than_the_calibration_is_outside_it():
    why = outside_calibration(30.0, 40.0, 1.2)
    assert why.startswith("The building is 30.0 m high (at most 14.2 m).")
    assert "k = 1.2" in why


def test_a_building_more_slender_than_the_calibration_is_outside_it():
    why = outside_calibration(12.0, 8.0, 1.6)
    assert "1.50 times as high as its narrowest width of 8.0 m" in why
    assert "high (at most" not in why and "k = 1.6" in why


def test_a_sheet_is_outside_the_calibration():
    """A free-standing wall has no plan width: not a closed building."""
    assert "a sheet" in outside_calibration(3.0, None, 1.2)


@pytest.mark.parametrize(
    "value, wanted",
    [
        ("0.2, -0.3", (0.2, -0.3)),
        ("-0.55,0.55", (-0.55, 0.55)),
        ("0.2", (0.2,)),
        ("0", ()),
        (None, None),
    ],
)
def test_internal_pressure_coefficients(value, wanted):
    values = {"Code": "EN 1991-1-4", "BasicWindVelocity": 24.0}
    values["TerrainCategory"] = "II"
    if value is not None:
        values["InternalPressureCoefficients"] = value
    ifc, model = _file(model=values)
    assert read_site(ifc, model).internal == wanted


@pytest.mark.parametrize("value", ["0.2, 0.3", "-0.1, -0.3", "0, 0.2", "x", "3"])
def test_internal_pressure_coefficients_not_one_of_each_sign_are_an_error(value):
    ifc, model = _file(
        model={
            "Code": "ASCE 7-22",
            "BasicWindVelocity": 50.0,
            "TerrainCategory": "C",
            "InternalPressureCoefficients": value,
        }
    )
    with pytest.raises(WindLoadError) as error:
        read_site(ifc, model)
    assert error.value.code == "E-WND-015" and "GCpi" in str(error.value)


def test_each_code_s_internal_pressure_of_an_enclosed_building():
    en, uk, asce = NationalAnnex(), UKAnnex(), ASCE7()
    site = _site()
    assert en.internal_coefficients == uk.internal_coefficients == (0.2, -0.3)
    assert en.internal_pressure_factor(site) == 1.0
    assert asce.internal_coefficients == (0.18, -0.18)
    assert asce.internal_pressure_factor(SiteWind("ASCE 7-22", 50.0, "C")) == 0.85
