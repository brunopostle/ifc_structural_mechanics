"""An IFC analysis model as a GTCX file, for GRAITEC Advance Design.

GTCX is GRAITEC's exchange format: a zip with one XML document of objects
(``CGREXSlab``, ``CGREXLoad``, ...). Its schema is not published, so this
writes only what was seen in files exported by Advance Design, in the same
form: plane shells, rigid point and line supports, load cases, point, line and
area loads, and combinations. Anything else in the model stops the export with
an ``E-GTC`` error that lists it: nothing is left out quietly and nothing is
guessed. ``docs/design/gtcx.md`` records what each field was seen to hold.

The model goes through the domain model as an analysis does, so units,
placements and local axes are already sorted out. Everything is written in
SI units and global axes.
"""

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

import numpy as np

from ..analysis.boundary_condition_handling import _RIGID_STIFFNESS_THRESHOLD
from ..domain.load import AreaLoad, LineLoad, LoadGroup, PointLoad
from ..domain.response_spectrum import response_spectrum_of
from ..domain.second_order import second_order_of
from ..domain.structural_member import SurfaceMember
from ..domain.structural_model import StructuralModel
from ..utils.error_handling import GtcxExportError
from ..utils.messages import warning

# Standard gravity: Advance Design gives steel of 7850 kg/m³ as 76982.2025 N/m³
GRAVITY = 9.80665
# What Advance Design writes for a rigid degree of freedom, FLT_MAX
RIGID = 340282346638528860000000000000000000000.0
DEFAULT_MESH_SIZE = 1.0

# m_LoadNature and ParentID (the family of load cases) as seen
_DEAD, _IMPOSED, _MODES = (9, 1), (1, 4), (7, 3)

# The material Advance Design gives every support
_SUPPORT_MATERIAL = "C25/30"

# A slab's parameters as Advance Design writes them for a steel shell (the
# concrete ones are its defaults and do nothing there)
_SLAB_LONGS = (
    "AutoMesh=1 Calculate=1 ClasseExposition=0 CoverageOfMinReinforcement=0 "
    "DeflectionCalculation=0 DensityType=0 DiametreInfXChoice=0 "
    "DiametreInfYChoice=0 DiametreSupXChoice=0 DiametreSupYChoice=0 "
    "DuctiliteAcier=0 ElementType=2 FabricInfXChoice=0 FabricInfYChoice=0 "
    "FabricSupXChoice=0 FabricSupYChoice=0 IsWindWallSupport=1 MasterSystem=0 "
    "MeshDx=0 MeshDy=0 MeshType=0 MinimalLongitudinalReinforcement=1 "
    "PlanarConcreteInertiaType=1 ReferencePlane=0 RelaxationsCoeff_0=0 "
    "RelaxationsCoeff_1=0 RelaxationsCoeff_2=0 RelaxationsCoeff_3=0 "
    "RelaxationsType=0 SLSCharacteristicLimitation=0 SLSFrequentLimitation=0 "
    "SLSQuasiPermanentLimitation=1 SLSTypesForCrackingVerification=0 "
    "StructuralUsage=0 TypeInfXChoice=3 TypeInfYChoice=3 TypeSupXChoice=3 "
    "TypeSupYChoice=3 WMaxType=0"
)
_SLAB_DOUBLES = (
    "Altitude=0 AngleX=0 AngleY=0 ConcreteCover_Ebx=0.03 ConcreteCover_Eby=0.03 "
    "ConcreteCover_Ehx=0.03 ConcreteCover_Ehy=0.03 DeltaCdev=0.01 DeltaCdur=0 "
    "DiametreInfX=0.008 DiametreInfY=0.008 DiametreSupX=0.008 "
    "DiametreSupY=0.008 EspInfX=0 EspInfY=0 EspSupX=0 EspSupY=0 "
    "InclinedKValue=1.05 MagnificationAxi=1 MagnificationAxs=1 "
    "MagnificationAyi=1 MagnificationAys=1 MinReinforcementRatio=0 "
    "PlanarCoeffCrackedInertia=1 Slope_x=0 Slope_y=0 StressAxi=0 StressAxs=0 "
    "StressAyi=0 StressAys=0 WMaxValue=0.0004 WMaxValueTop=0.0004"
)


@dataclass
class ExportedCase:
    """A load case as written, to compare with the program that reads it.

    Attributes:
        number: Its number in the GTCX file.
        name: Its name.
        loads: How many loads were written for it.
        force: The sum of everything in it, self-weight included, N.
        moment: Its moment about the origin, N·m.
    """

    number: int
    name: str
    loads: int = 0
    force: np.ndarray = field(default_factory=lambda: np.zeros(3))
    moment: np.ndarray = field(default_factory=lambda: np.zeros(3))

    def add(self, point: np.ndarray, force: np.ndarray) -> None:
        """Add a force at a point to the totals."""
        self.force = self.force + force
        self.moment = self.moment + np.cross(point, force)


@dataclass
class GtcxExport:
    """What was written.

    Attributes:
        path: The GTCX file.
        plates: How many plates.
        supports: How many supports.
        mass: The mass of the plates, kg.
        cases: The load cases, in order.
        combinations: The combinations, number to name.
        warnings: What is not as in the IFC file (``utils.messages.warning``).
    """

    path: Path
    plates: int = 0
    supports: int = 0
    mass: float = 0.0
    cases: List[ExportedCase] = field(default_factory=list)
    combinations: Dict[int, str] = field(default_factory=dict)
    warnings: List[Dict[str, Any]] = field(default_factory=list)


def ifc2gtcx(
    ifc_file: Union[str, Path],
    output: Union[str, Path],
    *,
    analysis_model: Optional[str] = None,
    mesh_size: Optional[float] = None,
    uniform: bool = False,
) -> GtcxExport:
    """Write the analysis model of an IFC file as GTCX.

    Args:
        ifc_file: The IFC file.
        output: The GTCX file to write.
        analysis_model: The Name or GlobalId of the analysis model, needed
            when the file has several.
        mesh_size: The mesh size to ask of Advance Design, metres. Default:
            the analysis model's own, else 1.0.
        uniform: Write the point forces on each surface (wind from CFD) as
            one uniform load over it, of the same total.

    Returns:
        What was written, with each load case's total to check against.

    Raises:
        ModelExtractionError: The IFC file cannot be read as an analysis would.
        GtcxExportError: The model has something the export cannot write.
    """
    from ..ifc.extractor import Extractor

    extractor = Extractor(str(ifc_file))
    model = extractor.extract_model(analysis_model=analysis_model)
    actions = {
        group.GlobalId: (group.ActionType, group.ActionSource)
        for group in extractor.ifc.by_type("IfcStructuralLoadGroup")
    }
    categories = {
        material.id(): getattr(material, "Category", None)
        for material in extractor.ifc.by_type("IfcMaterial")
    }
    return write_gtcx(
        model,
        output,
        actions=actions,
        categories=categories,
        mesh_size=mesh_size,
        uniform=uniform,
    )


def write_gtcx(
    model: StructuralModel,
    output: Union[str, Path],
    *,
    actions: Optional[Mapping[str, Tuple[str, str]]] = None,
    categories: Optional[Mapping[Any, Optional[str]]] = None,
    mesh_size: Optional[float] = None,
    uniform: bool = False,
) -> GtcxExport:
    """Write a domain model as GTCX.

    Args:
        model: The model.
        output: The GTCX file to write.
        actions: Load case id to its IFC ActionType and ActionSource. A case
            not in it is permanent when it includes self-weight.
        categories: Material id to its IFC Category. One without is steel
            when it is as stiff as steel.
        mesh_size: As for ``ifc2gtcx()``.
        uniform: As for ``ifc2gtcx()``.

    Returns:
        What was written.

    Raises:
        GtcxExportError: The model has something the export cannot write.
    """
    return _Writer(
        model, Path(output), actions or {}, categories or {}, mesh_size, uniform
    ).write()


class _Xml:
    """The document's text, in the layout Advance Design writes."""

    def __init__(self) -> None:
        self.parts: List[str] = []

    def text(self, tag: str, value: str) -> None:
        self.parts.append(f"<{tag} string={quoteattr(value)}/>")

    def long(self, tag: str, value: int) -> None:
        self.parts.append(f'<{tag} long="{int(value)}"/>')

    def double(self, tag: str, value: float) -> None:
        self.parts.append(f'<{tag} double="{float(value) + 0.0:.8f}"/>')

    def struct(
        self, tag: str, kind: str, names: Sequence[str], values: Sequence[float]
    ) -> None:
        self.parts.append(f'<{tag} class="{kind}" version="1"><Members version="1">')
        for name, value in zip(names, values):
            self.double(name, value)
        self.parts.append(f"</Members></{tag}>")

    def point(self, tag: str, p: Sequence[float]) -> None:
        self.struct(tag, "CGREXGeometryPoint", ("m_dfX", "m_dfY", "m_dfZ"), p)

    def torsor(self, tag: str, values: Sequence[float]) -> None:
        names = ("m_dfFx", "m_dfFy", "m_dfFz", "m_dfMx", "m_dfMy", "m_dfMz")
        self.struct(tag, "CGREXGeometryTorsor", names, values)

    def reference(self, tag: str, number: int) -> None:
        self.parts.append(
            f'<{tag} class="CGREXObjectReference" version="1"><Members version="1">'
        )
        self.long("m_nID", number)
        self.long("m_nSubID", 0)
        self.parts.append(f"</Members></{tag}>")

    def points(self, points: Sequence[Sequence[float]]) -> None:
        self.long("m_tabGeometryPoints_SIZE", len(points))
        for i, p in enumerate(points):
            self.point(f"m_tabGeometryPoints_{i}", p)

    def bulges(self, count: int) -> None:
        self.long("m_tabBulges_SIZE", count)
        for i in range(count):
            self.double(f"m_tabBulges_{i}", 0.0)

    def base(
        self, number: int, parameters: Sequence[Tuple[str, Union[int, float, str]]]
    ) -> None:
        """The CGREXObject every object starts with; int, float and str
        parameters are written as long, double and string."""
        self.parts.append(
            '<Object class="CGREXObject" version="2"><Members version="2">'
        )
        self.long("m_nID", number)
        for tag in ("m_nSubID", "m_nCreationTime", "m_nModifiedTime"):
            self.long(tag, 0)
        self.parts.append('<Map name="m_mapParameters">')
        for name, value in sorted(parameters, key=lambda item: item[0]):
            if isinstance(value, str):
                self.text(name, value)
            elif isinstance(value, int):
                self.long(name, value)
            else:
                self.double(name, value)
        self.parts.append("</Map>")
        self.long("m_ExternalReferenceIDs_SIZE", 0)
        self.text("m_strJointTransferID", "")
        self.parts.append("</Members></Object>")

    def member(self, name: str, number: int, material: int) -> None:
        """The Members of a CGREXMember: a slab or a support."""
        self.parts.append('<Members version="1">')
        self.text("m_strName", name)
        self.long("m_nNumber", number)
        for tag in ("Mark", "PostIt", "Folder", "Role", "Phase"):
            self.text(f"m_str{tag}", "")
        self.reference("m_pMaterial", material)
        self.long("m_bIsMainPart", 0)
        for tag in ("Coating", "Denotation", "ItemNumber"):
            self.text(f"m_str{tag}", "")
        self.double("m_dfWeight", 0.0)
        for tag in (
            "FabricationStation",
            "Supplier",
            "PONumber",
            "RequisitionNumber",
            "HeatNumber",
        ):
            self.text(f"m_str{tag}", "")
        self.parts.append("</Members>")


def _area_vector(points: np.ndarray) -> np.ndarray:
    """A plane polygon's area, along the normal its winding gives."""
    return 0.5 * np.cross(
        points - points[0], np.roll(points, -1, axis=0) - points[0]
    ).sum(0)


def _centroid(points: np.ndarray) -> np.ndarray:
    """The centroid of a plane polygon, which need not be convex."""
    whole = _area_vector(points)
    a, b = points - points[0], np.roll(points, -1, axis=0) - points[0]
    shares = 0.5 * np.cross(a, b) @ whole / (whole @ whole)
    return points[0] + (shares[:, None] * (a + b) / 3.0).sum(0)


def _corners(geometry: Any) -> np.ndarray:
    """A plate's corners, from one where its outline turns.

    An area load is given by its value at the first three corners, and the
    plane of a plate may be taken from them, so they must not be in line.
    """
    points = np.array(geometry, dtype=float)

    def turn(i: int) -> float:
        p = np.roll(points, -i, axis=0)
        a, b = p[1] - p[0], p[2] - p[1]
        longest = np.linalg.norm(a) * np.linalg.norm(b)
        return float(np.linalg.norm(np.cross(a, b)) / longest) if longest else 0.0

    if turn(0) < 1e-3:
        points = np.roll(points, -max(range(len(points)), key=turn), axis=0)
    return points


class _Writer:
    """One export: checks the whole model first, then writes it."""

    def __init__(
        self,
        model: StructuralModel,
        path: Path,
        actions: Mapping[str, Tuple[str, str]],
        categories: Mapping[Any, Optional[str]],
        mesh_size: Optional[float],
        uniform: bool,
    ):
        self.model = model
        self.actions = actions
        self.categories = categories
        self.uniform = uniform
        self.mesh_size = float(
            mesh_size or model.mesh_settings.get("mesh_size_m") or DEFAULT_MESH_SIZE
        )
        self.result = GtcxExport(path, warnings=list(model.analysis_warnings))
        self.xml = _Xml()
        self.corners: Dict[str, np.ndarray] = {}
        self.members = {m.id: m for m in model.members}
        self.next_id = 1
        # Load case id → how far uniform loads move its moment, N·m
        self.moved: Dict[str, np.ndarray] = {}
        # Load case number → its m_LoadNature
        self.natures = {
            number: (_DEAD if self._permanent(group) else _IMPOSED)[0]
            for number, group in enumerate(model.load_groups, 1)
        }

    def write(self) -> GtcxExport:
        """Check the model, build the document and write the file."""
        self._check()
        x = self.xml
        x.parts.append('<?xml version="1.0" encoding="UTF-8"?>\n<Document>')
        materials = self._materials()
        cases = self._cases()
        self._loads(cases)
        self._combinations(cases)
        level = self._level()
        self._slabs(materials, level)
        self._supports(materials, level)
        self._model()
        x.parts.append("</Document>\n")
        self._warnings()
        self._zip()
        return self.result

    # What cannot be written

    def _check(self) -> None:
        self._check_members()
        self._check_supports()
        self._check_loads()

    @staticmethod
    def _listed(found: List[Tuple[str, str]]) -> str:
        kinds: Dict[str, List[str]] = {}
        for guid, why in found:
            kinds.setdefault(why, []).append(guid)
        return "; ".join(
            f"{len(ids)} {why} ({', '.join(ids[:3])}{', ...' if len(ids) > 3 else ''})"
            for why, ids in kinds.items()
        )

    def _check_members(self) -> None:
        found = []
        for surface in self.model.load_transfer_surfaces:
            found.append((surface.id, "load-transfer surface"))
        for member in self.model.members:
            why = None
            if not isinstance(member, SurfaceMember):
                why = "curve member"
            elif member.membrane:
                why = "membrane"
            elif member.holes:
                why = "surface member with openings"
            elif member.thickness.is_variable:
                why = "surface member of varying thickness"
            elif member.material.shear_modulus is not None:
                why = "member of a material that is not isotropic"
            elif self._is_steel(member.material) is None:
                why = "member of a material that is neither steel nor concrete"
            elif not self._is_outline(member.geometry):
                why = "surface member that is not a plane polygon"
            if why:
                found.append((member.id, why))
            else:
                self.corners[member.id] = _corners(member.geometry)
        if found or not self.model.members:
            raise GtcxExportError(
                "The export writes plane shells only. The model has "
                f"{self._listed(found) or 'no members'}.",
                code="E-GTC-001",
            )

    def _is_steel(self, material: Any) -> Optional[bool]:
        """True for steel, False for concrete, None for anything else."""
        category = (self.categories.get(material.id) or "").lower()
        if category in ("steel", "concrete"):
            return category == "steel"
        if not category and 1.9e11 <= material.elastic_modulus <= 2.2e11:
            return True
        return None

    @staticmethod
    def _is_outline(geometry: Any) -> bool:
        try:
            points = np.array(geometry, dtype=float)
        except (TypeError, ValueError):
            return False
        if points.ndim != 2 or points.shape[1] != 3 or len(points) < 3:
            return False
        normal = _area_vector(points)
        size = np.linalg.norm(normal)
        if size == 0.0:
            return False
        off = np.abs((points - points[0]) @ (normal / size)).max()
        return bool(off < 1e-4)

    def _check_supports(self) -> None:
        found = []
        for support in self._held():
            stiffness = support.stiffness_properties
            if getattr(support, "face", None) is not None:
                found.append((support.id, "surface support"))
            elif support.released_translations_by_member or any(
                stiffness.get(key, 0.0) < _RIGID_STIFFNESS_THRESHOLD
                for key in ("dx", "dy", "dz", "drx", "dry", "drz")
            ):
                found.append((support.id, "support not fixed in all six directions"))
        for joint in self.model.connections:
            if joint.released_dofs_by_member or joint.rotational_stiffness_by_member:
                found.append((joint.id, "joint with a hinge or a spring"))
        if found:
            raise GtcxExportError(
                "The export writes fully fixed point and line supports and rigid "
                f"joints only. The model has {self._listed(found)}.",
                code="E-GTC-002",
            )

    def _held(self) -> List[Any]:
        return [c for c in self.model.connections if c.has_stiffness_properties()]

    def _check_loads(self) -> None:
        found = []
        for group in self.model.load_groups:
            if group.support_displacements:
                found.append((group.id, "load case that moves supports"))
            if group.temperature_loads:
                found.append((group.id, "load case of temperatures"))
            if response_spectrum_of(group) is not None:
                found.append((group.id, "load case of an earthquake"))
            for load in group.loads:
                why = self._why_not(load)
                if why:
                    found.append((load.id, why))
        if found:
            raise GtcxExportError(
                f"The export cannot write these loads: {self._listed(found)}.",
                code="E-GTC-003",
            )

    def _why_not(self, load: Any) -> Optional[str]:
        if isinstance(load, AreaLoad):
            member = self.members.get(load.surface_reference)
            if member is None:
                return "area load on no surface member"
            located = load.point_forces is not None or load.bilinear is not None
            if (located or load.coordinate_system == "local") and (
                member.point_at(0.0, 0.0) is None
            ):
                return "area load on a surface without local axes"
            return None
        if isinstance(load, (PointLoad, LineLoad)):
            if load.coordinate_system != "global":
                return "point or line load in local axes"
            if getattr(load, "half_wave", None) or getattr(
                load, "moment_samples", None
            ):
                return "line load along a curve, or with a varying moment"
            return None
        return f"{type(load).__name__}"

    # The objects, in the order Advance Design writes them

    def _open(self, kind: str, version: int) -> int:
        self.xml.parts.append(f'<Object class="{kind}" version="{version}">')
        self.next_id += 1
        return self.next_id

    def _close(self) -> None:
        self.xml.parts.append("</Members></Object>")

    def _material(
        self,
        name: str,
        steel: bool,
        density: float,
        young: float,
        poisson: float,
        shear: float,
        thermal: float,
        strengths: Sequence[float],
    ) -> int:
        x, number = self.xml, self._open("CGREXMaterial", 2)
        x.base(number, [("Comportament", 0), ("G_MODULUS", float(shear))])
        x.parts.append('<Members version="2">')
        x.long("m_nType", 2 if steel else 1)
        x.text("m_strName", name)
        fck, fyk, fy, fu = strengths
        for tag, value in (
            ("m_dfDensity", density * GRAVITY),
            ("m_dfYoung", young),
            ("m_dfPoisson", poisson),
            ("m_dfAmort", 4.0),
            ("m_dfFck", fck),
            ("m_dfFyk", fyk),
            ("m_dfAngleDiff", 0.0),
            ("m_dfThermalCoef", thermal),
            ("m_dfFy", fy),
            ("m_dfFu", fu),
        ):
            x.double(tag, value)
        self._close()
        return number

    def _materials(self) -> Dict[Any, int]:
        numbers: Dict[Any, int] = {}
        incomplete = []
        for member in self.model.members:
            m = member.material
            if m.id in numbers:
                continue
            steel = bool(self._is_steel(m))
            wanted = [
                ("density", m.density),
                ("thermal expansion", m.thermal_expansion_coefficient),
            ]
            if steel:
                wanted.append(("yield strength", m.yield_strength))
                wanted.append(("ultimate strength", m.ultimate_strength))
            else:
                # The domain model has no characteristic strength of concrete
                wanted.append(("concrete strength", None))
            missing = [what for what, value in wanted if value is None]
            if missing:
                incomplete.append(f"{m.name} ({', '.join(missing)})")
            numbers[m.id] = self._material(
                m.name,
                steel,
                m.density or 0.0,
                m.elastic_modulus,
                m.poisson_ratio,
                m.get_shear_modulus(),
                m.thermal_expansion_coefficient or 0.0,
                (
                    (0.0, 0.0, m.yield_strength or 0.0, m.ultimate_strength or 0.0)
                    if steel
                    else (0.0, 0.0, 0.0, 0.0)
                ),
            )
        if incomplete:
            self.result.warnings.append(
                warning(
                    "W-GTC-002",
                    f"Not read from the IFC file, so written as 0: {'; '.join(incomplete)}.",
                )
            )
        if self._held():
            numbers[_SUPPORT_MATERIAL] = self._material(
                _SUPPORT_MATERIAL,
                False,
                2500.0,
                31475806000.0,
                0.2,
                13114919000.0,
                0.00001,
                (25e6, 500e6, 0.0, 0.0),
            )
        return numbers

    def _permanent(self, group: LoadGroup) -> bool:
        kind, _ = self.actions.get(group.id, (None, None))
        return kind == "PERMANENT_G" or (
            kind in (None, "NOTDEFINED") and group.includes_self_weight
        )

    def _case(
        self, name: str, number: int, family: Tuple[int, int], parameters: list
    ) -> int:
        x, new = self.xml, self._open("CGREXLoadCase", 1)
        nature, parent = family
        x.base(new, [("ParentID", parent), *parameters])
        x.parts.append('<Members version="1">')
        x.text("m_strCode", "CAS" if number else "")
        x.long("m_LoadNature", nature)
        x.text("m_strName", name)
        x.long("m_LoadCaseNumber", number)
        self._close()
        return new

    def _cases(self) -> Dict[str, Tuple[int, ExportedCase]]:
        def gamma(value: float, equ: float) -> list:
            return [
                ("GammaCoefficient", equ),
                ("GammaCoefficientGEO", value),
                ("GammaCoefficientStr", value),
            ]

        def psi(*values: float) -> list:
            return [(f"Psi{i}Coefficient", v) for i, v in enumerate(values)]

        # The case its modal analysis needs, in every file it writes
        self._case("Modes", 0, _MODES, gamma(1.0, 1.0) + psi(1.0, 1.0, 1.0))
        cases, other = {}, []
        for number, group in enumerate(self.model.load_groups, 1):
            weight = np.array(group.self_weight_coefficients or (0, 0, 0), float)
            weight = weight * group.coefficient
            if self._permanent(group):
                parameters = gamma(1.35, 1.1) + psi(1.0, 1.0, 1.0)
                parameters += [
                    (f"Gamma{name}", value)
                    for name, value in (
                        ("DefavEQU", 1.1),
                        ("DefavGEO", 1.35),
                        ("DefavSTRGEO", 1.35),
                        ("FavEQU", 0.9),
                        ("FavGEO", 1.0),
                        ("FavSTRGEO", 1.0),
                    )
                ]
                parameters += [
                    (f"GravityField_{axis}", float(g)) for axis, g in zip("XYZ", weight)
                ]
                parameters.append(("SelectionType", 0))
                family = _DEAD
            else:
                if weight.any():
                    raise GtcxExportError(
                        f"Load case {group.name} ({group.id}) includes self-weight "
                        "and is not permanent: only a permanent load case can have "
                        "gravity.",
                        code="E-GTC-003",
                    )
                parameters = gamma(1.5, 1.5) + psi(0.7, 0.5, 0.3)
                family = _IMPOSED
                if self.actions.get(group.id, ("", ""))[1] != "LIVE_LOAD_Q":
                    other.append(group)
            done = ExportedCase(number, group.name)
            cases[group.id] = (self._case(group.name, number, family, parameters), done)
            self.result.cases.append(done)
            for member in self.model.members:
                points = self.corners[member.id]
                mass = (
                    np.linalg.norm(_area_vector(points))
                    * member.thickness.value
                    * (member.material.density or 0.0)
                )
                done.add(_centroid(points), weight * mass * GRAVITY)
        if other:
            self.result.warnings.append(
                warning(
                    "W-GTC-001",
                    f"{len(other)} load cases that are not live loads are written in "
                    f"the live load family: {', '.join(g.name for g in other[:4])}"
                    f"{', ...' if len(other) > 4 else ''}.",
                    ifc_guids=[g.id for g in other],
                )
            )
        return cases

    def _loads(self, cases: Mapping[str, Tuple[int, ExportedCase]]) -> None:
        for group in self.model.load_groups:
            reference, done = cases[group.id]
            for load in group.loads:
                if isinstance(load, AreaLoad):
                    self._area_load(load, group, reference, done)
                elif isinstance(load, PointLoad):
                    force = load.get_force_vector() * group.coefficient
                    moment = self._moment(load) * group.coefficient
                    p = np.array(load.position, dtype=float)
                    self._load("Point Load", [p], [(force, moment)], reference, done)
                    done.add(p, force)
                    done.moment = done.moment + moment
                else:
                    self._line_load(load, group, reference, done)

    @staticmethod
    def _moment(load: Any) -> np.ndarray:
        return np.zeros(3) if load.moment is None else np.array(load.moment, float)

    def _line_load(
        self, load: LineLoad, group: LoadGroup, reference: int, done: ExportedCase
    ) -> None:
        start = np.array(load.start_position, dtype=float)
        end = np.array(load.end_position, dtype=float)
        length = float(np.linalg.norm(end - start))
        if load.samples is not None:
            values = [(float(s), np.array(q, float)) for s, q in load.samples]
        elif load.distribution == "linear":
            ends = []
            for q in (load.start_magnitude, load.end_magnitude):
                ends.append(
                    q * load.direction if np.isscalar(q) else np.array(q, float)
                )
            values = [(0.0, ends[0]), (length, ends[1])]
        else:
            values = [(0.0, load.get_force_vector()), (length, load.get_force_vector())]
        along = (end - start) / length
        moment = self._moment(load) * group.coefficient
        for (s0, q0), (s1, q1) in zip(values, values[1:]):
            # Two samples at one place are a step in the load
            if s1 - s0 < 1e-9 or not (np.any(q0) or np.any(q1) or moment.any()):
                continue
            a, b = start + s0 * along, start + s1 * along
            q0, q1 = q0 * group.coefficient, q1 * group.coefficient
            self._load(
                "Linear Load", [a, b], [(q0, moment), (q1, moment)], reference, done
            )
            done.add((2 * a + b) / 3, q0 * (s1 - s0) / 2)
            done.add((a + 2 * b) / 3, q1 * (s1 - s0) / 2)
            done.moment = done.moment + moment * (s1 - s0)

    def _area_load(
        self, load: AreaLoad, group: LoadGroup, reference: int, done: ExportedCase
    ) -> None:
        member = self.members[load.surface_reference]
        corners = self.corners[member.id]
        area = float(np.linalg.norm(_area_vector(corners)))
        centroid = _centroid(corners)
        turn = np.eye(3)
        if load.coordinate_system == "local":
            local_x = np.array(member.local_x, float)
            local_z = np.array(member.normal, float)
            turn = np.array([local_x, np.cross(local_z, local_x), local_z])
        turn = turn * group.coefficient
        none = np.zeros(3)
        if load.point_forces is not None:
            points = [member.point_at(*at) for at, _ in load.point_forces]
            forces = [np.array(q, float) @ turn for _, q in load.point_forces]
            if not self.uniform:
                for p, q in zip(points, forces):
                    self._load("Point Load", [p], [(q, none)], reference, done)
                    done.add(p, q)
                return
            whole = np.sum(forces, axis=0)
            true = np.sum([np.cross(p, q) for p, q in zip(points, forces)], axis=0)
            moved = self.moved.get(group.id, np.zeros(3))
            self.moved[group.id] = moved + np.cross(centroid, whole) - true
            values = [whole / area] * 3
            done.add(centroid, whole)
        elif load.bilinear is not None:
            # Each component is a plane over the surface: a x + b y + c
            rows = np.array([[x, y, 1.0] for (x, y), _ in load.bilinear])
            given = np.array([np.array(q, float) @ turn for _, q in load.bilinear])
            plane = np.linalg.solve(rows, given)
            origin = member.point_at(0.0, 0.0)
            x_axis = member.point_at(1.0, 0.0) - origin
            y_axis = member.point_at(0.0, 1.0) - origin

            def at(p: np.ndarray) -> np.ndarray:
                return np.array([(p - origin) @ x_axis, (p - origin) @ y_axis, 1.0])

            values = [at(p) @ plane for p in corners[:3]]
            # Exact for a product of two linear fields: three mid-sides of each
            # triangle of a fan, signed
            normal = _area_vector(corners) / area
            for b, c in zip(corners[1:], corners[2:]):
                a = corners[0]
                share = 0.5 * np.cross(b - a, c - a) @ normal / 3.0
                for p in ((a + b) / 2, (b + c) / 2, (c + a) / 2):
                    done.add(p, share * (at(p) @ plane))
        else:
            pressure = load.get_force_vector() @ turn
            values = [pressure] * 3
            done.add(centroid, pressure * area)
        self._load(
            "Area load", list(corners), [(q, none) for q in values], reference, done
        )

    def _load(
        self,
        name: str,
        points: Sequence[np.ndarray],
        torsors: Sequence[Tuple[np.ndarray, np.ndarray]],
        reference: int,
        done: ExportedCase,
    ) -> None:
        x, number = self.xml, self._open("CGREXLoad", 2)
        punching = [("punchingA", 0.2), ("punchingB", 0.3), ("punchingShape", 0)]
        x.base(number, punching if len(points) == 1 else [])
        x.parts.append('<Members version="2">')
        x.long("m_tabGeometryTorsors_SIZE", len(torsors))
        for i, (force, moment) in enumerate(torsors):
            x.torsor(f"m_tabGeometryTorsors_{i}", [*force, *moment])
        x.points(points)
        x.long("m_OrientTo", 1)
        x.text("m_strLoadCase", done.name)
        x.long("m_LoadNature", self.natures[done.number])
        x.text("m_strName", name)
        x.long("m_LoadCaseNumber", done.number)
        x.reference("m_pLoadCase", reference)
        x.long("m_LoadType", 1)
        self._close()
        done.loads += 1

    def _combinations(self, cases: Mapping[str, Tuple[int, ExportedCase]]) -> None:
        # Advance Design numbers its first combination 101
        first = 100 * (len(cases) // 100 + 1) + 1
        second_order = []
        for number, combination in enumerate(self.model.load_combinations, first):
            unknown = [i for i in combination.load_groups if i not in cases]
            if unknown:
                raise GtcxExportError(
                    f"Load combination {combination.name} ({combination.id}) is of "
                    f"load groups that are not load cases of the model: {unknown}.",
                    code="E-GTC-003",
                )
            if second_order_of(combination) is not None:
                second_order.append(combination)
            parts = [(*cases[i], f) for i, f in combination.load_groups.items()]
            x, new = self.xml, self._open("CGREXCombination", 1)
            x.base(
                new,
                [
                    ("CombinationType", 1),
                    ("ExpertSelection", 0),
                    ("PreliminaryType", 1),
                    ("ProjectSituationSubType", 0),
                    ("ProjectSituationType", 0),
                    ("SUCCES_EXPORT_PARAMETERS_MAP", 1),
                ],
            )
            x.parts.append('<Members version="1">')
            formula = "+".join(f"{f:g}x[{c.number} {c.name}]" for _, c, f in parts)
            x.text("m_strName", formula)
            x.text("m_strCode", "")
            x.text("m_strTitle", combination.name)
            x.long("m_nNumber", number)
            x.long("m_vecCases_SIZE", len(parts))
            for i, (reference, _, _) in enumerate(parts):
                x.reference(f"m_vecCases_{i}", reference)
            x.long("m_vecCoefficients_SIZE", len(parts))
            for i, (_, _, factor) in enumerate(parts):
                x.double(f"m_vecCoefficients_{i}", factor)
            self._close()
            self.result.combinations[number] = combination.name
        if second_order:
            self.result.warnings.append(
                warning(
                    "W-GTC-004",
                    f"{len(second_order)} combinations are to be analysed to second "
                    "order in the IFC file, and are written as linear ones: "
                    f"{', '.join(c.name for c in second_order[:4])}.",
                    ifc_guids=[c.id for c in second_order],
                )
            )

    def _level(self) -> int:
        x, number = self.xml, self._open("CGREXLevel", 1)
        x.base(number, [])
        x.parts.append('<Members version="1">')
        x.long("m_nIndex", 1)
        x.text("m_strName", "PH.RDC")
        x.double("m_dfAltSup", 1.0)
        x.double("m_dfAltInf", 0.0)
        self._close()
        return number

    def _slabs(self, materials: Mapping[Any, int], level: int) -> None:
        x = self.xml
        parameters: List[Tuple[str, Union[int, float, str]]] = [
            ("Name", "None"),
            ("SUCCES_EXPORT_PARAMETERS_MAP", "true"),
            ("MeshSize", self.mesh_size),
            (
                "BuildingHeight",
                max(float(c[:, 2].max()) for c in self.corners.values()),
            ),
        ]
        for text, kind in ((_SLAB_LONGS, int), (_SLAB_DOUBLES, float)):
            for item in text.split():
                name, value = item.split("=")
                parameters.append((name, kind(value)))
        for number, member in enumerate(self.model.members, 1):
            corners, thickness = self.corners[member.id], float(member.thickness.value)
            normal = _area_vector(corners)
            area = float(np.linalg.norm(normal))
            x.parts.append(
                '<Object class="CGREXSlab" version="1">'
                '<Object class="CGREXSurface" version="1">'
                '<Object class="CGREXMember" version="1">'
            )
            x.base(200000 + number, parameters)
            x.member(member.id, number, materials[member.material.id])
            x.parts.append('</Object><Members version="1">')
            x.points(corners)
            x.bulges(len(corners))
            x.double("m_dfOffset", -thickness / 2)
            x.struct(
                "m_pNormal",
                "CGREXGeometryVector",
                ("m_dfX", "m_dfY", "m_dfZ"),
                normal / area,
            )
            x.double("m_dfThickness", thickness)
            x.long("m_tabOpenings_SIZE", 0)
            x.long("m_bIsOpening", 0)
            x.long("m_tabHoles_SIZE", 0)
            x.long("m_tabCutOuts_SIZE", 0)
            x.long("m_bConvertedToGTC2", 0)
            x.long("m_tabMarkings_SIZE", 0)
            x.parts.append('</Members></Object><Members version="1">')
            x.long("m_nSpan", 2)
            x.long("m_tabLoads_SIZE", 0)
            x.reference("m_pLevel", level)
            x.long("m_bIsStructuralPart", 1)
            for tag in (
                "Length",
                "Width",
                "Height",
                "Volume",
                "PaintedArea",
                "ExactWeight",
            ):
                x.double(f"m_{tag}", 0.0)
            x.long("m_UserAttributes_SIZE", 0)
            self._close()
            self.result.plates += 1
            self.result.mass += area * thickness * (member.material.density or 0.0)

    def _supports(self, materials: Mapping[Any, int], level: int) -> None:
        x = self.xml
        counts = {"Point": 0, "Linear": 0}
        for support in self._held():
            edge = getattr(support, "edge", None)
            points = [support.position] if edge is None else list(edge)
            kind = "Point" if edge is None else "Linear"
            counts[kind] += 1
            number = self._open("CGREXSUPPORT", 2)
            x.parts.append('<Object class="CGREXMember" version="1">')
            shared: List[Tuple[str, Union[int, float]]] = [
                ("ElementType", 0),
                ("Height", 0.3),
                ("SupportType", 0),
            ]
            if edge is None:
                shared += [
                    ("DimensionAlongX", 1.0),
                    ("DimensionAlongY", 1.0),
                    ("EccentricityAlongLength", 0.0),
                    ("EccentricityAlongWidth", 0.0),
                    ("HeightOfSuppElem", 0.3),
                    ("LengthOfSuppElem", 0.3),
                    ("Template", 0),
                    ("WidthOfSuppElem", 0.3),
                ]
            else:
                shared += [("Eccentricity", 0.0), ("Width", 1.0)]
            x.base(number, shared)
            x.member(
                f"Rigid {kind} Support", counts[kind], materials[_SUPPORT_MATERIAL]
            )
            x.parts.append('</Object><Members version="2">')
            x.torsor("m_pRelease", [RIGID] * 6)
            x.points(points)
            x.bulges(len(points))
            x.reference("m_pLevel", level)
            self._close()
            self.result.supports += 1

    def _model(self) -> None:
        x = self.xml
        x.parts.append('<Model class="CGREXModel" version="2"><Members version="2">')
        for tag in (
            "ProjectName",
            "Number",
            "Client",
            "BuildingLocation",
            "Contractor",
            "Designer",
            "ConstructionDate",
            "ProjectStatus",
        ):
            x.text(f"m_str{tag}", "")
        x.long("m_nSeed", self.next_id + 2 * len(self.model.members))
        x.long("m_nPrefix", 3)
        x.text("m_strBuildingName", "")
        x.long("m_eStructureType", 2)
        x.long("m_bIsBendingRigidStructure", 1)
        x.double("m_dfTolerance", 1e-8)
        x.parts.append("</Members></Model>")

    def _warnings(self) -> None:
        if not self.moved:
            return
        names = {g.id: g.name for g in self.model.load_groups}
        sizes = {i: float(np.linalg.norm(m)) for i, m in self.moved.items()}
        most = max(sizes, key=lambda i: sizes[i])
        self.result.warnings.append(
            warning(
                "W-GTC-003",
                f"The point forces on surfaces of {len(sizes)} load cases are "
                "written as a uniform load on each surface, of the same total. "
                "The moment of a case about the origin moves by at most "
                f"{sizes[most]:.0f} N m ({names[most]}).",
                ifc_guids=list(sizes),
            )
        )

    def _zip(self) -> None:
        path = self.result.path
        # An OPC part name, percent-encoded as Advance Design's are
        inner = f"Contents/{quote(path.stem)}.gtc"
        head = '\ufeff<?xml version="1.0" encoding="utf-8"?>'
        package = "http://schemas.openxmlformats.org/package/2006/"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(inner, "".join(self.xml.parts))
            z.writestr(
                "_rels/.rels",
                f'{head}<Relationships xmlns="{package}relationships">'
                '<Relationship Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/officeDocument" '
                f'Target="/{inner}" Id="R1" /></Relationships>',
            )
            z.writestr(
                "[Content_Types].xml",
                f'{head}<Types xmlns="{package}content-types">'
                '<Default Extension="gtc" ContentType="data/gtc" />'
                '<Default Extension="rels" ContentType="application/vnd.'
                'openxmlformats-package.relationships+xml" /></Types>',
            )
