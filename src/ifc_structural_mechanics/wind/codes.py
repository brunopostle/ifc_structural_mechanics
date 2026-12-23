"""Design wind pressures from the CFD's by a design code and its national annex.

The CFD gives the mean pressure of a wind with a log profile of roughness z0,
Uref at Zref. A code gives the peak velocity pressure qp(ze) at a reference
height ze of each surface. The design pressure on a CFD face is

    w = k x qp(ze) / qm,CFD(ze) x p,CFD

where qm,CFD is the CFD's mean velocity pressure at ze, 1/2 rho U(ze)^2 of its
inlet profile (OpenFOAM's ``atmBoundaryLayerInletVelocity``: U(z) = Uref
ln((z + z0)/z0) / ln((Zref + z0)/z0)), and k the peak factor, which turns the
mean pressure coefficient into a peak one (1.2 for EN 1991-1-4, calibrated on
the UWO data; see ``docs/design/wind.md``). The CFD's own speed thus does not
matter, but its z0 must be the site's.

EN 1991-1-4 leaves its nationally determined parameters (NDPs) to each
country's National Annex. ``NationalAnnex`` has the EN's recommended values
and procedures; a country's annex is a subclass that replaces what its annex
changes, and is found by the ``BBIM_Wind.Code`` the file gives
(``ANNEXES``): ``EN 1991-1-4`` for the recommended values, ``BS EN 1991-1-4``
for the UK, and so on.

The site and the design situation come from ``BBIM_Wind`` on the
``IfcSite`` and the ``IfcStructuralAnalysisModel``, the second replacing the
first (``read_site()``). Every value is recorded with where it came from.
"""

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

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
        sources: Each property's name and the entity that gave it.
    """

    code: str
    basic_velocity: float
    terrain: str
    orography: Optional[float] = None
    directional: Optional[Tuple[float, ...]] = None
    season: Optional[float] = None
    return_period: Optional[float] = None
    sources: Dict[str, str] = field(default_factory=dict)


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
    # The peak factor on the CFD's mean pressure coefficients (UWO, not EN)
    peak_factor = 1.2

    def terrain(self, site: SiteWind) -> Tuple[float, float]:
        """z0 and zmin of the site's terrain category (EN Table 4.1)."""
        return TERRAIN_CATEGORIES[site.terrain]

    def roughness_length(self, site: SiteWind) -> float:
        """The z0 the CFD's inlet profile is to have."""
        return self.terrain(site)[0]

    def directional_factor(self, site: SiteWind, bearing: float) -> float:
        """c_dir of the sector the bearing is in (EN 4.2 Note 2: 1.0)."""
        if site.directional is None:
            return 1.0
        return float(site.directional[int(round((bearing % 360.0) / 30.0)) % 12])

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

    def basic_velocity(self, site: SiteWind, bearing: float) -> float:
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

    def peak_velocity_pressure(self, site: SiteWind, z: float, bearing: float) -> float:
        """qp(z) = (1 + 7 Iv(z)) 1/2 rho vm(z)^2, Pa (EN (4.8))."""
        return (
            (1.0 + 7.0 * self.turbulence_intensity(site, z))
            * 0.5
            * self.air_density
            * self.mean_velocity(site, z, bearing) ** 2
        )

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


# The annexes by their BBIM_Wind.Code. The UK's (BS EN 1991-1-4) is to come
ANNEXES: Dict[str, type] = {annex.code: annex for annex in (NationalAnnex,)}


def annex_for(site: SiteWind) -> NationalAnnex:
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


# BBIM_Wind properties: name, SiteWind field
_PROPERTIES = (
    ("Code", "code"),
    ("BasicWindVelocity", "basic_velocity"),
    ("TerrainCategory", "terrain"),
    ("OrographyFactor", "orography"),
    ("DirectionalFactors", "directional"),
    ("SeasonFactor", "season"),
    ("ReturnPeriod", "return_period"),
)


def read_site(ifc: Any, analysis_model: Any) -> Optional[SiteWind]:
    """``BBIM_Wind`` of the site and the analysis model, the second first.

    None when neither gives a ``Code``: the loads are then the CFD's mean
    pressures times the factor.

    Raises:
        WindLoadError: ``E-WND-015`` for a value missing or not of its kind.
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
    guids = sorted({s.split()[-1] for s in sources.values()})

    def wrong(name: str, what: str) -> WindLoadError:
        where = sources.get(name, "the analysis model or the site")
        return WindLoadError(
            f"BBIM_Wind.{name} of {where} {what}.", code="E-WND-015", ifc_guids=guids
        )

    for name in ("BasicWindVelocity", "TerrainCategory"):
        if name not in values:
            raise wrong(name, f"is needed for {values['Code']}")

    def number(name: str) -> Optional[float]:
        if name not in values:
            return None
        try:
            value = float(values[name])
        except (TypeError, ValueError):
            raise wrong(name, f"is {values[name]!r}, not a number") from None
        if not value > 0:
            raise wrong(name, f"is {value:g}: it must be more than 0")
        return value

    terrain = str(values["TerrainCategory"]).strip().upper()
    if terrain not in TERRAIN_CATEGORIES:
        raise wrong(
            "TerrainCategory",
            f"is {values['TerrainCategory']!r}: it is one of "
            f"{', '.join(TERRAIN_CATEGORIES)}",
        )
    directional = None
    if "DirectionalFactors" in values:
        raw = values["DirectionalFactors"]
        items = raw.split(",") if isinstance(raw, str) else list(raw)
        try:
            directional = tuple(float(v) for v in items if str(v).strip())
        except ValueError:
            directional = ()
        if len(directional) != 12 or min(directional) <= 0:
            raise wrong(
                "DirectionalFactors",
                f"is {raw!r}: it is twelve factors, for the sectors centred on "
                "0, 30, ... 330 degrees clockwise from true north",
            )
    return SiteWind(
        code=str(values["Code"]).strip(),
        basic_velocity=number("BasicWindVelocity"),  # type: ignore[arg-type]
        terrain=terrain,
        orography=number("OrographyFactor"),
        directional=directional,
        season=number("SeasonFactor"),
        return_period=number("ReturnPeriod"),
        sources=sources,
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
        factors: Each CFD face's factor, k qp(ze) / qm,CFD(ze).
        basic_velocity: vb, m/s.
        peak_pressure_at_height: qp(h), Pa.
        height: h, metres above the ground.
        width: b, across the wind.
        windward_faces: How many faces were taken as a windward wall.
    """

    factors: np.ndarray
    basic_velocity: float
    peak_pressure_at_height: float
    height: float
    width: float
    windward_faces: int


def design_factors(
    annex: NationalAnnex,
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
        qp[float(value)] = annex.peak_velocity_pressure(site, float(value), bearing)
    peak = np.array([qp[float(v)] for v in ze])
    factors = (
        annex.peak_factor * peak / cfd_mean_pressure(ze, speed, reference_height, z0)
    )
    return DesignPressures(
        factors=factors,
        basic_velocity=annex.basic_velocity(site, bearing),
        peak_pressure_at_height=annex.peak_velocity_pressure(site, height, bearing),
        height=height,
        width=width,
        windward_faces=int(np.count_nonzero(windward)),
    )


def describe(site: SiteWind) -> List[str]:
    """Each value the file gave and where, for the report."""
    return [
        f"BBIM_Wind.{name} = {getattr(site, attr)!r} from {site.sources[name]}"
        for name, attr in _PROPERTIES
        if name in site.sources
    ]
