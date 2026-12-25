"""Design wind pressures from the CFD's by a design code and its national annex.

The CFD gives the mean pressure of a wind with a log profile of roughness z0,
Uref at Zref. A code gives the peak velocity pressure qp(ze) at a reference
height ze of each surface. The design pressure on a CFD face is

    w = k x qp(ze) / qm,CFD(ze) x p,CFD

where qm,CFD is the CFD's mean velocity pressure at ze, 1/2 rho U(ze)^2 of its
inlet profile (OpenFOAM's ``atmBoundaryLayerInletVelocity``: U(z) = Uref
ln((z + z0)/z0) / ln((Zref + z0)/z0)), and k the peak factor, which turns the
mean pressure coefficient into a peak one (1.25 for EN 1991-1-4, calibrated on
the UWO data and declared in the report, ``peak_factor_basis``; see ``docs/design/wind.md``). The CFD's own speed thus does not
matter, but its z0 must be the site's.

EN 1991-1-4 leaves its nationally determined parameters (NDPs) to each
country's National Annex. ``NationalAnnex`` has the EN's recommended values
and procedures; a country's annex is a subclass that replaces what its annex
changes, and is found by the ``BBIM_Wind.Code`` the file gives
(``ANNEXES``): ``EN 1991-1-4`` for the recommended values, ``BS EN 1991-1-4``
for the UK (``UKAnnex``). ``ASCE7`` is ASCE/SEI 7-22's directional procedure
(``ASCE 7-22``), which has the same interface: there w = k Kd G qz(ze) /
qm,CFD(ze) x p,CFD, with k = 1.6.

The site and the design situation come from ``BBIM_Wind`` on the
``IfcSite`` and the ``IfcStructuralAnalysisModel``, the second replacing the
first (``read_site()``). Every value is recorded with where it came from.
"""

import json
import math
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

from ..utils.error_handling import WindLoadError

# EN 1991-1-4 Table 4.1: roughness length z0 and minimum height zmin, metres
TERRAIN_CATEGORIES: Dict[str, Tuple[float, float]] = {
    "0": (0.003, 1.0),
    "I": (0.01, 1.0),
    "II": (0.05, 2.0),
    "III": (0.3, 5.0),
    "IV": (1.0, 10.0),
}
# The air density of the CFD's pressures (rhoInf of buildingPressure)
CFD_DENSITY = 1.225
# A face is a wall when the vertical part of its unit normal is less than
# this: within 30 degrees of vertical
WALL = 0.5
# BBIM_Wind properties only ASCE 7-22 uses
_ASCE_ONLY = ("TopographicFactor", "DirectionalityFactor", "GustEffectFactor")


@dataclass(frozen=True)
class SiteWind:
    """The wind data of a site and design situation, as the file gives it.

    Attributes:
        code: ``BBIM_Wind.Code``, which names the national annex.
        basic_velocity: vb,0, the fundamental value of the basic wind
            velocity, m/s (EN 4.2 (1)P).
        terrain: The terrain category, ``0`` to ``IV`` (EN Table 4.1).
        orography: co, the orography factor (EN 4.3.3).
        directional: c_dir of twelve 30 degree sectors centred on 0, 30, ...
            330 degrees clockwise from true north; None for the annex's own.
        season: c_season (EN 4.2 (2)P).
        return_period: Years, for c_prob (EN 4.2 Note 4).
        altitude: A, the site's altitude above sea level, metres (UK NA.2.5).
        shore_distance: Each sector's distance upwind to the shoreline, km
            (UK Figure NA.7).
        town_distance: Each sector's distance inside town terrain, km; 0 for
            country terrain (UK Figure NA.8).
        displacement: Each sector's displacement height h_dis, metres (UK
            NA.2.11); None for none.
        orography_base_altitude: The altitude at the foot of the hill or
            cliff, metres, for c_alt(o) (UK NA.2.9).
        topographic: Kzt, ASCE 7-22 26.8.
        directionality: Kd, ASCE 7-22 Table 26.6-1.
        gust: G or Gf, ASCE 7-22 26.11.
        internal: ``BBIM_Wind.InternalPressureCoefficients``: cpi (EN) or
            GCpi (ASCE) of each internal pressure load case; None for the
            code's own for an enclosed building (``internal_coefficients``).
        datum_elevation: The altitude of the model's z = 0, metres, from
            ``IfcSite.RefElevation``, when the altitude is to be the ground's
            above it (``with_ground()``).
        sources: Each property's name and the entity that gave it.
    """

    code: str
    basic_velocity: float
    terrain: str
    orography: Optional[float] = None
    directional: Optional[Tuple[float, ...]] = None
    season: Optional[float] = None
    return_period: Optional[float] = None
    altitude: Optional[float] = None
    shore_distance: Optional[Tuple[float, ...]] = None
    town_distance: Optional[Tuple[float, ...]] = None
    displacement: Optional[Tuple[float, ...]] = None
    orography_base_altitude: Optional[float] = None
    topographic: Optional[float] = None
    directionality: Optional[float] = None
    gust: Optional[float] = None
    internal: Optional[Tuple[float, ...]] = None
    datum_elevation: Optional[float] = None
    sources: Dict[str, str] = field(default_factory=dict)

    def with_ground(self, ground: float) -> "SiteWind":
        """The site with the altitude of a ground at model z ``ground``.

        Only when the altitude comes from ``IfcSite.RefElevation``.
        """
        if self.altitude is not None or self.datum_elevation is None:
            return self
        return replace(self, altitude=self.datum_elevation + ground)


def sector(bearing: float) -> int:
    """The 30 degree sector a bearing is in, 0 for the one centred on north."""
    return int(round((bearing % 360.0) / 30.0)) % 12


class NationalAnnex:
    """EN 1991-1-4:2005+A1:2010 with its recommended values.

    A country's annex subclasses this and replaces the methods and values its
    annex changes. Each method cites the clause it follows.
    """

    code = "EN 1991-1-4"
    # EN 4.5 Note 2
    air_density = 1.25
    # EN 4.4 Note 2
    turbulence_factor = 1.0
    # EN 4.2 Note 5
    shape_parameter = 0.2
    exponent = 0.5
    # EN 4.3.2 (1)
    z_max = 200.0
    # The peak factor on the CFD's mean pressure coefficients (UWO, not EN),
    # and where it comes from, which the report declares (Bruno, 2026-12-24:
    # 1.25 rather than 1.2, as long as it is declared)
    peak_factor = 1.25
    peak_factor_basis = (
        "k = 1.25 is this tool's choice, not a value of EN 1991-1-4: the "
        "95th percentile of the factor from mean to zone peak pressure (10 min) "
        "on seven closed low buildings of the UWO/NIST wind tunnel database "
        "(open country). It is enough in 94 of their 98 zone cases; in the "
        "other four the loads are up to 7% less than the measured peak, 16% "
        "in one (the leeward roof of the most slender building)."
    )
    # BBIM_Wind properties the annex needs, and those it has no use for
    required: Tuple[str, ...] = ("BasicWindVelocity", "TerrainCategory")
    needs_altitude = False
    not_used: Tuple[str, ...] = (
        "SiteAltitude",
        "DistanceToShore",
        "DistanceInTown",
        "DisplacementHeight",
        "OrographyBaseAltitude",
    ) + _ASCE_ONLY
    terrain_categories: Dict[str, Tuple[float, float]] = TERRAIN_CATEGORIES
    # How the report names the basic velocity and the velocity pressure
    velocity_symbol = "vb"
    pressure_symbol = "qp"
    # Internal pressure: cpi of a building with no dominant face, the more
    # onerous of +0.2 and -0.3 (EN 7.2.9 (6) Note 2), each a load case, on
    # qp(zi) with zi = h, the largest ze of the faces with openings (7.2.9 (8))
    internal_coefficients: Tuple[float, ...] = (0.2, -0.3)
    internal_symbol = "cpi"
    internal_basis = (
        "EN 1991-1-4 7.2.9 (6) Note 2: a building with no dominant face, "
        "where the openings cannot be estimated"
    )

    def pressure_factor(self, site: SiteWind) -> float:
        """The factor on qp(ze) besides the peak factor: none in EN."""
        return 1.0

    def internal_pressure_factor(self, site: SiteWind) -> float:
        """The factor on qp(zi) cpi besides cpi: none in EN (7.2.9 (7.1))."""
        return 1.0

    def terrain(self, site: SiteWind) -> Tuple[float, float]:
        """z0 and zmin of the site's terrain category (EN Table 4.1)."""
        return TERRAIN_CATEGORIES[site.terrain]

    def roughness_length(self, site: SiteWind, bearing: float) -> float:
        """The z0 the CFD's inlet profile is to have for the wind from bearing."""
        return self.terrain(site)[0]

    def directional_factor(self, site: SiteWind, bearing: float) -> float:
        """c_dir of the sector the bearing is in (EN 4.2 Note 2: 1.0)."""
        if site.directional is None:
            return 1.0
        return float(site.directional[sector(bearing)])

    def season_factor(self, site: SiteWind) -> float:
        """c_season (EN 4.2 Note 3: 1.0)."""
        return 1.0 if site.season is None else float(site.season)

    def probability_factor(self, site: SiteWind) -> float:
        """c_prob of the return period (EN 4.2 (4.2)); 1.0 for 50 years."""
        if site.return_period is None:
            return 1.0
        p = 1.0 / float(site.return_period)
        k, n = self.shape_parameter, self.exponent
        return (
            (1.0 - k * math.log(-math.log(1.0 - p)))
            / (1.0 - k * math.log(-math.log(0.98)))
        ) ** n

    def basic_velocity(
        self, site: SiteWind, bearing: float, height: Optional[float] = None
    ) -> float:
        """vb = c_dir c_season vb,0 (EN (4.1)), times c_prob (4.2 Note 4)."""
        return (
            self.directional_factor(site, bearing)
            * self.season_factor(site)
            * self.probability_factor(site)
            * site.basic_velocity
        )

    def orography_factor(self, site: SiteWind, z: float) -> float:
        """co (EN 4.3.1 Note 1: 1.0 unless the file gives it)."""
        return 1.0 if site.orography is None else float(site.orography)

    def terrain_factor(self, site: SiteWind) -> float:
        """kr = 0.19 (z0 / 0.05)^0.07 (EN (4.5))."""
        return 0.19 * (self.terrain(site)[0] / 0.05) ** 0.07

    def roughness_factor(self, site: SiteWind, z: float) -> float:
        """cr(z) = kr ln(z / z0), z held to zmin..zmax (EN (4.4))."""
        z0, z_min = self.terrain(site)
        z = min(max(z, z_min), self.z_max)
        return self.terrain_factor(site) * math.log(z / z0)

    def mean_velocity(self, site: SiteWind, z: float, bearing: float) -> float:
        """vm(z) = cr(z) co(z) vb (EN (4.3))."""
        return (
            self.roughness_factor(site, z)
            * self.orography_factor(site, z)
            * self.basic_velocity(site, bearing)
        )

    def turbulence_intensity(self, site: SiteWind, z: float) -> float:
        """Iv(z) = kI / (co(z) ln(z / z0)), z held to zmin..zmax (EN (4.7))."""
        z0, z_min = self.terrain(site)
        z = min(max(z, z_min), self.z_max)
        return self.turbulence_factor / (
            self.orography_factor(site, z) * math.log(z / z0)
        )

    def peak_velocity_pressure(
        self, site: SiteWind, z: float, bearing: float, height: Optional[float] = None
    ) -> float:
        """qp(z) = (1 + 7 Iv(z)) 1/2 rho vm(z)^2, Pa (EN (4.8)).

        ``height``, the building's, is for annexes whose factors depend on it.
        """
        return (
            (1.0 + 7.0 * self.turbulence_intensity(site, z))
            * 0.5
            * self.air_density
            * self.mean_velocity(site, z, bearing) ** 2
        )

    def terms(
        self, site: SiteWind, bearing: float, height: float
    ) -> List[Tuple[str, float]]:
        """The factors of vb and qp(h), for the report.

        vb = c_dir c_season c_prob vb,0 and qp(h) = (1 + 7 Iv) 1/2 rho
        (cr co vb)^2.
        """
        return [
            ("c_dir", self.directional_factor(site, bearing)),
            ("c_season", self.season_factor(site)),
            ("c_prob", self.probability_factor(site)),
            ("co(h)", self.orography_factor(site, height)),
            ("cr(h)", self.roughness_factor(site, height)),
            ("Iv(h)", self.turbulence_intensity(site, height)),
        ]

    def windward_reference_height(
        self, z: float, height: float, width: float, strip: float
    ) -> float:
        """ze of a windward wall at height z (EN 7.2.2 (1), Figure 7.4).

        Args:
            z: The height of the point, metres above the ground.
            height: h, the building's height.
            width: b, its width across the wind.
            strip: h_strip, the height of the strips of the middle part of a
                building taller than 2 b.
        """
        if height <= width:
            return height
        if z <= width:
            return width
        if height <= 2.0 * width or z > height - width:
            return height
        # The strips are counted up from b; ze is the top of the strip
        return min(width + math.ceil((z - width) / strip - 1e-9) * strip, height)

    def other_reference_height(self, height: float) -> float:
        """ze of leeward walls, side walls and roofs (EN 7.2.2 Note: h)."""
        return height


@lru_cache(maxsize=None)
def _uk_charts() -> Dict[str, Any]:
    path = Path(__file__).parent / "data" / "uk_na_exposure.json"
    return json.loads(path.read_text())


def _chart(name: str, distance: float, height: float) -> float:
    """A UK chart's value, bilinear in log distance and log height."""
    chart = _uk_charts()[name]
    d = np.log10(chart["distance_km"])
    z = np.log10(chart["height_m"])
    values = np.asarray(chart["values"])
    x = float(np.clip(math.log10(max(distance, 1e-9)), d[0], d[-1]))
    y = float(np.clip(math.log10(height), z[0], z[-1]))
    i = int(np.clip(np.searchsorted(d, x) - 1, 0, len(d) - 2))
    j = int(np.clip(np.searchsorted(z, y) - 1, 0, len(z) - 2))
    tx = (x - d[i]) / (d[i + 1] - d[i])
    ty = (y - z[j]) / (z[j + 1] - z[j])
    return float(
        values[j, i] * (1 - tx) * (1 - ty)
        + values[j, i + 1] * tx * (1 - ty)
        + values[j + 1, i] * (1 - tx) * ty
        + values[j + 1, i + 1] * tx * ty
    )


class UKAnnex(NationalAnnex):
    """BS EN 1991-1-4 with the UK National Annex, its simpler treatment.

    qp = 0.613 (vmap c_alt c_dir c_season c_prob)^2 c_e c_e,T (NA.4a), with
    the exposure factors of Figures NA.7 and NA.8 (traced, in
    ``data/uk_na_exposure.json``) at z - h_dis, and the orography of NA.2.9
    for buildings up to 50 m. Follows SCI P394, Section 5, Stages 1-17; its
    worked example (Sheffield) is the test. BasicWindVelocity is vmap, the
    map's speed at 10 m above sea level.
    """

    code = "BS EN 1991-1-4"
    # NA.2.18: 0.613 is half of it
    air_density = 1.226
    required = ("BasicWindVelocity", "DistanceToShore")
    not_used = ("TerrainCategory",) + _ASCE_ONLY
    # A, from SiteAltitude or the IFC's own elevations (``_altitude()``)
    needs_altitude = True
    # Table NA.1, the sectors centred on 0, 30, ... 330 degrees
    directional_factors = (
        0.78,
        0.73,
        0.73,
        0.74,
        0.73,
        0.80,
        0.85,
        0.93,
        1.00,
        0.99,
        0.91,
        0.82,
    )
    # Figure NA.8's left edge: nearer the edge of town is country (P394 Stage 9)
    town_from = 0.1
    # The simpler treatment holds for orography up to this height (NA.2.9)
    orography_limit = 50.0

    def in_town(self, site: SiteWind, bearing: float) -> bool:
        """Whether the wind from bearing reaches the site over town terrain."""
        return (
            site.town_distance is not None
            and site.town_distance[sector(bearing)] >= self.town_from
        )

    def roughness_length(self, site: SiteWind, bearing: float) -> float:
        """Town (EN category III, 0.3 m) or country (II, 0.05 m) by sector.

        The CFD's inlet profile only; the design pressure is the charts'
        at each ze.
        """
        return TERRAIN_CATEGORIES["III" if self.in_town(site, bearing) else "II"][0]

    def directional_factor(self, site: SiteWind, bearing: float) -> float:
        """c_dir of the sector, Table NA.1 unless the file gives its own."""
        factors = site.directional or self.directional_factors
        return float(factors[sector(bearing)])

    def altitude_factor(self, altitude: float, height: Optional[float] = None) -> float:
        """c_alt (NA.2.5): 1 + 0.001 A (10 / zs)^0.2, zs = 0.6 h.

        1 + 0.001 A when zs is under 10 m or no height is given, which
        NA.2.5 allows for any building as the conservative value.
        """
        zs = None if height is None else 0.6 * height
        if zs is None or zs < 10.0:
            return 1.0 + 0.001 * altitude
        return 1.0 + 0.001 * altitude * (10.0 / zs) ** 0.2

    def site_altitude(self, site: SiteWind) -> float:
        """A, metres above sea level.

        Raises:
            WindLoadError: ``E-WND-015`` when the site has none yet (an
                altitude from ``IfcSite.RefElevation`` waits for the ground,
                ``SiteWind.with_ground()``).
        """
        if site.altitude is None:
            raise WindLoadError(
                f"The site's altitude is not known for {self.code}: give "
                "BBIM_Wind.SiteAltitude.",
                code="E-WND-015",
            )
        return site.altitude

    def basic_velocity(
        self, site: SiteWind, bearing: float, height: Optional[float] = None
    ) -> float:
        """vb = vmap c_alt c_dir c_season c_prob (NA.2.4, P394 Stage 11)."""
        return (
            site.basic_velocity
            * self.altitude_factor(self.site_altitude(site), height)
            * self.directional_factor(site, bearing)
            * self.season_factor(site)
            * self.probability_factor(site)
        )

    def effective_height(
        self, site: SiteWind, z: float, bearing: float, height: Optional[float]
    ) -> float:
        """z - h_dis, h_dis at most 0.6 h (NA.2.11, P394 Stage 5).

        With displacement, z - h_dis is not taken below 0.4 h (EN A.5, P394
        Figure 5.4); the charts' bottom edge is 2 m.
        """
        h_dis = 0.0 if site.displacement is None else site.displacement[sector(bearing)]
        if h_dis > 0 and height is not None:
            h_dis = min(h_dis, 0.6 * height)
            return max(z - h_dis, 0.4 * height, 2.0)
        return max(z - h_dis, 2.0)

    def exposure_factor(
        self, site: SiteWind, z: float, bearing: float, height: Optional[float] = None
    ) -> float:
        """c_e of Figure NA.7 at z - h_dis and the sector's distance to the sea."""
        assert site.shore_distance is not None
        return _chart(
            "exposure",
            site.shore_distance[sector(bearing)],
            self.effective_height(site, z, bearing, height),
        )

    def town_factor(
        self, site: SiteWind, z: float, bearing: float, height: Optional[float] = None
    ) -> float:
        """c_e,T of Figure NA.8, 1 out of town (NA.2.16)."""
        if not self.in_town(site, bearing):
            return 1.0
        assert site.town_distance is not None
        return _chart(
            "town",
            site.town_distance[sector(bearing)],
            self.effective_height(site, z, bearing, height),
        )

    def orography_factor(self, site: SiteWind, z: float) -> float:
        """Not used: the UK's orography is a factor on qp (``orographic()``)."""
        return 1.0

    def orographic(self, site: SiteWind, height: Optional[float]) -> float:
        """qp(o) / qp = [(c_alt(o) / c_alt) (co + 0.6) / 1.6]^2 (P394 Stage 17).

        Raises:
            WindLoadError: ``E-WND-017`` for orography on a building over
                50 m, which needs the NA's roughness factor treatment.
        """
        if site.orography is None or site.orography <= 1.0:
            return 1.0
        if height is None or height > self.orography_limit:
            raise WindLoadError(
                f"BBIM_Wind.OrographyFactor is {site.orography:g} and the "
                f"building is {height or 0:.3g} m high: {self.code}'s simpler "
                f"treatment of orography holds up to {self.orography_limit:g} m, "
                "and its roughness factor treatment (Annex A of SCI P394) is "
                "not in the tool.",
                code="E-WND-017",
                ifc_guids=[site.sources["OrographyFactor"].split()[-1]],
            )
        assert site.orography_base_altitude is not None
        ratio = self.altitude_factor(
            site.orography_base_altitude, height
        ) / self.altitude_factor(self.site_altitude(site), height)
        return (ratio * (site.orography + 0.6) / 1.6) ** 2

    def terms(
        self, site: SiteWind, bearing: float, height: float
    ) -> List[Tuple[str, float]]:
        """The factors of vb and qp(h), for the report.

        vb = vmap c_alt c_dir c_season c_prob and qp(h) = 0.613 vb^2 c_e
        c_e,T, times qp(o)/qp for orography.
        """
        return [
            ("c_alt", self.altitude_factor(self.site_altitude(site), height)),
            ("c_dir", self.directional_factor(site, bearing)),
            ("c_season", self.season_factor(site)),
            ("c_prob", self.probability_factor(site)),
            ("c_e(h)", self.exposure_factor(site, height, bearing, height)),
            ("c_e,T(h)", self.town_factor(site, height, bearing, height)),
            ("qp(o)/qp", self.orographic(site, height)),
        ]

    def peak_velocity_pressure(
        self, site: SiteWind, z: float, bearing: float, height: Optional[float] = None
    ) -> float:
        """qp = 0.613 vb^2 c_e c_e,T (NA.4a), times the orography's factor."""
        return (
            0.5
            * self.air_density
            * self.basic_velocity(site, bearing, height) ** 2
            * self.exposure_factor(site, z, bearing, height)
            * self.town_factor(site, z, bearing, height)
            * self.orographic(site, height)
        )


FOOT = 0.3048
# ASCE 7-22 Table 26.11-1: alpha and zg (metres) of each exposure, and the
# roughness length of the CFD's inlet, the typical z0 of the commentary
# (Table C26.7-1: B 0.15 to 0.7 m, C 0.01 to 0.15 m, D under 0.01 m)
ASCE_EXPOSURES: Dict[str, Tuple[float, float, float]] = {
    "B": (7.5, 3280 * FOOT, 0.3),
    "C": (9.8, 2460 * FOOT, 0.02),
    "D": (11.5, 1935 * FOOT, 0.005),
}


class ASCE7:
    """ASCE/SEI 7-22, the directional procedure (Chapters 26 and 27), in SI.

    p = qz Kd G Cp on the windward wall, qh Kd G Cp elsewhere (27.3-1), with
    qz = 0.613 Kz Kzt Ke V^2 (26.10-1, SI), V the 3 s gust speed at 10 m of the
    risk category's map. The design pressure on a CFD face is k Kd G qz(ze) /
    qm,CFD(ze) x p,CFD, k = 1.6 (UWO calibration, ``docs/design/wind.md``).
    The test is Example 5.12 of *Structural Load Determination: 2024 IBC and
    ASCE/SEI 7-22* (Kz and qz up a building in exposure B).
    """

    code = "ASCE 7-22"
    # 26.10-1 in SI: qz in N/m2 with V in m/s
    pressure_constant = 0.613
    # 26.10.1: Kz below 15 ft is that at 15 ft
    z_min = 15 * FOOT
    # Table 26.6-1, main wind force resisting system of a building
    default_directionality = 0.85
    # 26.11.1: a rigid building (n1 of 1 Hz or more) may take 0.85
    default_gust = 0.85
    peak_factor = 1.6
    peak_factor_basis = (
        "k = 1.6 is this tool's choice, not a value of ASCE 7-22: calibrated "
        "on the zone peaks (1 h) of the UWO/NIST wind tunnel database. On seven "
        "closed low buildings (open country) it is enough in 86 of 94 zone "
        "cases; in the others the loads are up to 14% less than the measured "
        "peak."
    )
    required: Tuple[str, ...] = ("BasicWindVelocity", "TerrainCategory")
    needs_altitude = False
    not_used: Tuple[str, ...] = (
        "OrographyFactor",
        "DirectionalFactors",
        "SeasonFactor",
        "ReturnPeriod",
        "DistanceToShore",
        "DistanceInTown",
        "DisplacementHeight",
        "OrographyBaseAltitude",
    )
    terrain_categories = ASCE_EXPOSURES
    velocity_symbol = "V"
    pressure_symbol = "qz"
    # Internal pressure: GCpi of an enclosed building (Table 26.13-1), each
    # sign a load case, on qi = qh (27.3.1)
    internal_coefficients: Tuple[float, ...] = (0.18, -0.18)
    internal_symbol = "GCpi"
    internal_basis = "ASCE 7-22 Table 26.13-1: an enclosed building"

    def internal_pressure_factor(self, site: SiteWind) -> float:
        """Kd on qh (GCpi) (27.3-1)."""
        return self.directionality_factor(site)

    def roughness_length(self, site: SiteWind, bearing: float) -> float:
        """The z0 the CFD's inlet profile is to have (commentary C26.7)."""
        return ASCE_EXPOSURES[site.terrain][2]

    def basic_velocity(
        self, site: SiteWind, bearing: float, height: Optional[float] = None
    ) -> float:
        """V, m/s: the map's, which already has the risk category's."""
        return site.basic_velocity

    def exposure_coefficient(self, site: SiteWind, z: float) -> float:
        """Kz = 2.41 (z / zg)^(2 / alpha), z held to 15 ft..zg (Table 26.10-1).

        The footnote's formula, as Example 5.12 uses. The table keeps 7-16's
        values for exposure D, for C up to 120 ft and for B up to 30 ft: up to
        0.014 from the formula, either way.
        """
        alpha, zg, _ = ASCE_EXPOSURES[site.terrain]
        z = min(max(z, self.z_min), zg)
        return 2.41 * (z / zg) ** (2.0 / alpha)

    def elevation_factor(self, site: SiteWind) -> float:
        """Ke = exp(-0.0000362 zg), zg the ground's altitude in feet.

        Table 26.9-1; 1 when SiteAltitude is not given, as 26.9 permits in
        all cases.
        """
        if site.altitude is None:
            return 1.0
        return math.exp(-0.0000362 * site.altitude / FOOT)

    def topographic_factor(self, site: SiteWind) -> float:
        """Kzt (26.8.2: 1 unless the file gives it)."""
        return 1.0 if site.topographic is None else float(site.topographic)

    def peak_velocity_pressure(
        self, site: SiteWind, z: float, bearing: float, height: Optional[float] = None
    ) -> float:
        """qz = 0.613 Kz Kzt Ke V^2, Pa (26.10-1)."""
        return (
            self.pressure_constant
            * self.exposure_coefficient(site, z)
            * self.topographic_factor(site)
            * self.elevation_factor(site)
            * site.basic_velocity**2
        )

    def directionality_factor(self, site: SiteWind) -> float:
        """Kd (Table 26.6-1: 0.85 for a building unless the file gives it)."""
        if site.directionality is None:
            return self.default_directionality
        return float(site.directionality)

    def gust_factor(self, site: SiteWind) -> float:
        """G (26.11.1: 0.85 for a rigid building unless the file gives it)."""
        return self.default_gust if site.gust is None else float(site.gust)

    def pressure_factor(self, site: SiteWind) -> float:
        """Kd G (27.3-1)."""
        return self.directionality_factor(site) * self.gust_factor(site)

    def terms(
        self, site: SiteWind, bearing: float, height: float
    ) -> List[Tuple[str, float]]:
        """The factors of qh = 0.613 Kz Kzt Ke V^2, then Kd and G on it."""
        return [
            ("Kz(h)", self.exposure_coefficient(site, height)),
            ("Kzt", self.topographic_factor(site)),
            ("Ke", self.elevation_factor(site)),
            ("Kd", self.directionality_factor(site)),
            ("G", self.gust_factor(site)),
        ]

    def windward_reference_height(
        self, z: float, height: float, width: float, strip: float
    ) -> float:
        """The windward wall takes qz at its own height (27.3.1), 15 ft or more."""
        return min(max(z, self.z_min), height)

    def other_reference_height(self, height: float) -> float:
        """Leeward and side walls and roofs take qh (27.3.1).

        h is the building's top, not the mean roof height of a pitched roof:
        qh is then a little larger than the code's.
        """
        return height


WindCode = Union[NationalAnnex, ASCE7]

# The codes and annexes by their BBIM_Wind.Code
ANNEXES: Dict[str, type] = {
    annex.code: annex for annex in (NationalAnnex, UKAnnex, ASCE7)
}


def annex_for(site: SiteWind) -> WindCode:
    """The national annex the file's ``BBIM_Wind.Code`` names.

    Raises:
        WindLoadError: ``E-WND-016`` for a code the tool does not have.
    """
    try:
        return ANNEXES[site.code]()
    except KeyError:
        raise WindLoadError(
            f"BBIM_Wind.Code is {site.code!r}: the wind codes are "
            f"{', '.join(sorted(ANNEXES))}.",
            code="E-WND-016",
            ifc_guids=[site.sources["Code"].split()[-1]],
        ) from None


# The buildings k was calibrated and checked on: seven closed low buildings of
# the UWO/NIST database, eaves 12 to 40 ft, eave height over plan side 0.05 to
# 1.0, roofs 1:12 or flatter (openfoam-wind docs/validation.md section 6,
# docs/design/wind.md). The tool measures to the top of the surfaces, so the
# limits are their ridges: ox1's at 40 + 80/12 ft is the highest, jp1's at
# 40 + 20/12 ft over its 40 ft width the most slender
CALIBRATED_HEIGHT_M = (40 + 80 / 12) * FOOT
CALIBRATED_HEIGHT_TO_WIDTH = (40 + 20 / 12) / 40


def outside_calibration(
    height: float, width: Optional[float], peak_factor: float
) -> Optional[str]:
    """Why the building is outside the peak factor's calibration, else None.

    Args:
        height: From the ground to the top of the CFD surfaces, m.
        width: The narrowest width of the plan, None for a sheet
            (``case.plan_width()``).
        peak_factor: The code's k.
    """
    why = []
    if height > CALIBRATED_HEIGHT_M:
        why.append(f"{height:.1f} m high (at most {CALIBRATED_HEIGHT_M:.1f} m)")
    if width is None:
        why.append("a sheet with no plan width, not a closed building")
    elif height / width > CALIBRATED_HEIGHT_TO_WIDTH:
        why.append(
            f"{height / width:.2f} times as high as its narrowest width of "
            f"{width:.1f} m (at most {CALIBRATED_HEIGHT_TO_WIDTH:.2f})"
        )
    if not why:
        return None
    return (
        f"The building is {' and '.join(why)}. The peak factor k = "
        f"{peak_factor:g} was calibrated on closed low buildings with flat or "
        f"nearly flat roofs, up to {CALIBRATED_HEIGHT_M:.1f} m high and "
        f"{CALIBRATED_HEIGHT_TO_WIDTH:.2f} times their width, in open country. "
        "Outside that range no data show that k covers the peak pressures"
    )


# BBIM_Wind properties: name, SiteWind field
_PROPERTIES = (
    ("Code", "code"),
    ("BasicWindVelocity", "basic_velocity"),
    ("TerrainCategory", "terrain"),
    ("OrographyFactor", "orography"),
    ("DirectionalFactors", "directional"),
    ("SeasonFactor", "season"),
    ("ReturnPeriod", "return_period"),
    ("SiteAltitude", "altitude"),
    ("DistanceToShore", "shore_distance"),
    ("DistanceInTown", "town_distance"),
    ("DisplacementHeight", "displacement"),
    ("OrographyBaseAltitude", "orography_base_altitude"),
    ("TopographicFactor", "topographic"),
    ("DirectionalityFactor", "directionality"),
    ("GustEffectFactor", "gust"),
    ("InternalPressureCoefficients", "internal"),
)
# Twelve values, one a sector, and what they are
_SECTOR_PROPERTIES = {
    "DirectionalFactors": "factors",
    "DistanceToShore": "distances in km",
    "DistanceInTown": "distances in km, 0 for country terrain",
    "DisplacementHeight": "heights in metres",
}


def read_site(ifc: Any, analysis_model: Any) -> Optional[SiteWind]:
    """``BBIM_Wind`` of the site and the analysis model, the second first.

    None when neither gives a ``Code``: the loads are then the CFD's mean
    pressures times the factor. What is needed and what is not used depends
    on the annex the code names (``NationalAnnex.required``, ``not_used``).

    Raises:
        WindLoadError: ``E-WND-015`` for a value missing, not of its kind or
            not used by the code; ``E-WND-016`` for a code not known.
    """
    import ifcopenshell.util.element

    holders = [analysis_model] + list(ifc.by_type("IfcSite"))
    values: Dict[str, Any] = {}
    sources: Dict[str, str] = {}
    for holder in holders:
        pset = ifcopenshell.util.element.get_pset(holder, "BBIM_Wind") or {}
        for name, _ in _PROPERTIES:
            if name not in values and pset.get(name) is not None:
                values[name] = pset[name]
                sources[name] = f"{holder.is_a()} {holder.GlobalId}"
    if "Code" not in values:
        return None
    code = str(values["Code"]).strip()
    guids = sorted({s.split()[-1] for s in sources.values()})
    if code not in ANNEXES:
        annex_for(SiteWind(code, 0.0, "", sources=sources))
    annex = ANNEXES[code]

    def wrong(name: str, what: str) -> WindLoadError:
        where = sources.get(name, "the analysis model or the site")
        return WindLoadError(
            f"BBIM_Wind.{name} of {where} {what}.", code="E-WND-015", ifc_guids=guids
        )

    for name in annex.required:
        if name not in values:
            raise wrong(name, f"is needed for {code}")
    for name in annex.not_used:
        if name in values:
            raise wrong(name, f"is not used by {code}: leave it out")

    def number(name: str, zero: bool = False) -> Optional[float]:
        if name not in values:
            return None
        try:
            value = float(values[name])
        except (TypeError, ValueError):
            raise wrong(name, f"is {values[name]!r}, not a number") from None
        if not (value >= 0 if zero else value > 0):
            raise wrong(
                name,
                f"is {value:g}: it must be {'0 or more' if zero else 'more than 0'}",
            )
        return value

    def twelve(name: str, zero: bool) -> Optional[Tuple[float, ...]]:
        if name not in values:
            return None
        raw = values[name]
        items = raw.split(",") if isinstance(raw, str) else list(raw)
        try:
            found = tuple(float(v) for v in items if str(v).strip())
        except ValueError:
            found = ()
        if len(found) != 12 or (min(found) < 0 if zero else min(found) <= 0):
            raise wrong(
                name,
                f"is {raw!r}: it is twelve {_SECTOR_PROPERTIES[name]}, for the "
                "sectors centred on 0, 30, ... 330 degrees clockwise from true "
                "north",
            )
        return found

    terrain = ""
    if "TerrainCategory" in values:
        terrain = str(values["TerrainCategory"]).strip().upper()
        if terrain not in annex.terrain_categories:
            raise wrong(
                "TerrainCategory",
                f"is {values['TerrainCategory']!r}: for {code} it is one of "
                f"{', '.join(annex.terrain_categories)}",
            )
    internal = None
    if "InternalPressureCoefficients" in values:
        raw = values["InternalPressureCoefficients"]
        items = raw.split(",") if isinstance(raw, str) else list(raw)
        try:
            internal = tuple(float(v) for v in items if str(v).strip())
        except (TypeError, ValueError):
            internal = ()
        positive = [v for v in internal if v > 0]
        negative = [v for v in internal if v < 0]
        if (
            not internal
            or len(positive) > 1
            or len(negative) > 1
            or (0.0 in internal and len(internal) > 1)
            or any(abs(v) > 2.0 for v in internal)
        ):
            raise wrong(
                "InternalPressureCoefficients",
                f"is {raw!r}: it is one positive and one negative coefficient "
                f"({annex.internal_symbol}, each an internal pressure load "
                "case, e.g. 0.2, -0.3), one of them, or 0 for none",
            )
        internal = tuple(v for v in internal if v != 0.0)
    town = twelve("DistanceInTown", zero=True)
    displacement = twelve("DisplacementHeight", zero=True)
    if displacement is not None:
        country = [
            i * 30
            for i in range(12)
            if displacement[i] > 0 and (town is None or town[i] < UKAnnex.town_from)
        ]
        if country:
            raise wrong(
                "DisplacementHeight",
                f"is more than 0 in the sectors centred on {country} degrees, "
                "which are country terrain (DistanceInTown under 0.1 km): h_dis "
                "is 0 there (NA.2.11)",
            )
    altitude = number("SiteAltitude", zero=True)
    datum = None
    if altitude is None and annex.needs_altitude:
        altitude, datum, where = _altitude(ifc, code, guids)
        sources["SiteAltitude"] = where
    orography = number("OrographyFactor")
    if (
        code == UKAnnex.code
        and orography is not None
        and orography > 1.0
        and "OrographyBaseAltitude" not in values
    ):
        raise wrong(
            "OrographyBaseAltitude",
            f"is needed with OrographyFactor for {code}: the altitude at the "
            "foot of the hill or cliff, for c_alt(o)",
        )
    return SiteWind(
        code=code,
        basic_velocity=number("BasicWindVelocity"),  # type: ignore[arg-type]
        terrain=terrain,
        orography=orography,
        directional=twelve("DirectionalFactors", zero=False),
        season=number("SeasonFactor"),
        return_period=number("ReturnPeriod"),
        altitude=altitude,
        shore_distance=twelve("DistanceToShore", zero=True),
        town_distance=town,
        displacement=displacement,
        orography_base_altitude=number("OrographyBaseAltitude", zero=True),
        topographic=number("TopographicFactor"),
        directionality=number("DirectionalityFactor"),
        gust=number("GustEffectFactor"),
        internal=internal,
        datum_elevation=datum,
        sources=sources,
    )


def _altitude(ifc: Any, code: str, guids: List[str]) -> Tuple[Any, Any, str]:
    """The site's altitude from the IFC's own attributes, in metres.

    In order: ``Pset_BuildingCommon.ElevationOfTerrain`` (IFC4.3), the
    ``IfcBuilding.ElevationOfTerrain`` attribute (IFC4; deprecated in
    IFC4.3), then ``IfcSite.RefElevation``, the altitude of the site's datum,
    to which the ground's height is added once it is known
    (``SiteWind.with_ground()``).

    Returns:
        The altitude or None, the datum's altitude at the model's z = 0 or
        None, and where it came from.

    Raises:
        WindLoadError: ``E-WND-015`` when buildings give different values,
            or nothing gives one.
    """
    import ifcopenshell.util.element
    import ifcopenshell.util.unit

    from ..ifc.entity_identifier import get_transformation

    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc)
    found: Dict[float, str] = {}
    for building in ifc.by_type("IfcBuilding"):
        pset = ifcopenshell.util.element.get_pset(building, "Pset_BuildingCommon")
        value = (pset or {}).get("ElevationOfTerrain")
        where = "Pset_BuildingCommon.ElevationOfTerrain"
        if value is None:
            value = getattr(building, "ElevationOfTerrain", None)
            where = "ElevationOfTerrain"
        if value is not None:
            found.setdefault(
                float(value) * scale, f"{where} of IfcBuilding {building.GlobalId}"
            )
    if len(found) > 1:
        raise WindLoadError(
            "The buildings give different ElevationOfTerrain values ("
            + ", ".join(f"{v:g} m" for v in sorted(found))
            + f"): give BBIM_Wind.SiteAltitude, the altitude of the ground in "
            f"front of the building, for {code}.",
            code="E-WND-015",
            ifc_guids=guids,
        )
    if found:
        ((value, where),) = found.items()
        return value, None, where
    for site in ifc.by_type("IfcSite"):
        if site.RefElevation is None:
            continue
        # The height of the site's origin in the model, metres
        origin = 0.0
        transformation = get_transformation(site.ObjectPlacement, scale)
        if transformation is not None:
            origin = float(transformation["location"][2])
        datum = float(site.RefElevation) * scale - origin
        return None, datum, f"RefElevation plus the ground of IfcSite {site.GlobalId}"
    raise WindLoadError(
        f"BBIM_Wind.SiteAltitude of the analysis model or the site is needed "
        f"for {code}, or the building's ElevationOfTerrain "
        "(Pset_BuildingCommon) or the site's RefElevation.",
        code="E-WND-015",
        ifc_guids=guids,
    )


def cfd_mean_pressure(z: float, speed: float, reference_height: float, z0: float):
    """The CFD inlet's mean velocity pressure at z above the ground, Pa."""
    z = np.maximum(np.asarray(z, dtype=float), 0.0)
    u = speed * np.log((z + z0) / z0) / math.log((reference_height + z0) / z0)
    return 0.5 * CFD_DENSITY * u**2


@dataclass
class DesignPressures:
    """What the code gave one direction.

    Attributes:
        factors: Each CFD face's factor, k qp(ze) / qm,CFD(ze) (ASCE 7-22:
            k Kd G qz(ze) / qm,CFD(ze)).
        basic_velocity: vb, m/s (ASCE 7-22: V).
        peak_pressure_at_height: qp(h), Pa (ASCE 7-22: qh).
        height: h, metres above the ground.
        width: b, across the wind.
        windward_faces: How many faces were taken as a windward wall.
        velocity_symbol: How the code names the basic velocity.
        pressure_symbol: How it names the velocity pressure.
        terms: The code's factors of the basic velocity and the velocity
            pressure at h, by name (``terms()`` of the code).
    """

    factors: np.ndarray
    basic_velocity: float
    peak_pressure_at_height: float
    height: float
    width: float
    windward_faces: int
    velocity_symbol: str = "vb"
    pressure_symbol: str = "qp"
    terms: List[Tuple[str, float]] = field(default_factory=list)


def design_factors(
    annex: WindCode,
    site: SiteWind,
    bearing: float,
    centres: np.ndarray,
    forces: np.ndarray,
    normals: np.ndarray,
    ground: float,
    height: float,
    width: float,
    strip: float,
    speed: float,
    reference_height: float,
    z0: float,
) -> DesignPressures:
    """Each CFD face's factor from mean CFD pressure to design pressure.

    A windward wall is a face within 30 degrees of vertical (``WALL``) that the air
    presses on (positive pressure); its ze follows Figure 7.4 at the face's
    centre. Every other face has the annex's other reference height.

    Args:
        annex: The national annex.
        site: The site's wind data.
        bearing: The way the wind comes from, clockwise from true north.
        centres: The faces' centres, CFD frame, (n, 3).
        forces: Their forces, (n, 3), to tell pressure from suction.
        normals: Their unit normals, (n, 3), into the building.
        ground: The ground's z.
        height: h above the ground.
        width: b, across the wind.
        strip: h_strip of a tall building's middle part.
        speed: The CFD's Uref.
        reference_height: Its Zref.
        z0: Its roughness length.
    """
    z = np.asarray(centres, dtype=float)[:, 2] - ground
    pressure = np.einsum("ij,ij->i", forces, normals)
    windward = (np.abs(normals[:, 2]) < WALL) & (pressure > 0)
    other = annex.other_reference_height(height)
    ze = np.array(
        [
            (
                annex.windward_reference_height(float(zi), height, width, strip)
                if w
                else other
            )
            for zi, w in zip(z, windward)
        ]
    )
    qp: Dict[float, float] = {}
    for value in np.unique(ze):
        qp[float(value)] = annex.peak_velocity_pressure(
            site, float(value), bearing, height
        )
    peak = np.array([qp[float(v)] for v in ze])
    factors = (
        annex.peak_factor
        * annex.pressure_factor(site)
        * peak
        / cfd_mean_pressure(ze, speed, reference_height, z0)
    )
    return DesignPressures(
        factors=factors,
        basic_velocity=annex.basic_velocity(site, bearing, height),
        peak_pressure_at_height=annex.peak_velocity_pressure(
            site, height, bearing, height
        ),
        height=height,
        width=width,
        windward_faces=int(np.count_nonzero(windward)),
        velocity_symbol=annex.velocity_symbol,
        pressure_symbol=annex.pressure_symbol,
        terms=annex.terms(site, bearing, height),
    )


def _value(value: Any) -> str:
    """A value of the file as the report gives it: numbers by %g."""
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, (tuple, list)):
        return ", ".join(_value(v) for v in value)
    return f"{value:g}"


def describe(site: SiteWind) -> List[str]:
    """Each value the file gave and where, for the report."""
    lines = []
    for name, attr in _PROPERTIES:
        if name not in site.sources:
            continue
        where = site.sources[name]
        # A value from an IFC attribute rather than BBIM_Wind
        what = f"BBIM_Wind.{name}" if where.startswith("Ifc") else "Site altitude"
        lines.append(f"{what} = {_value(getattr(site, attr))} from {where}")
    return lines
