"""
Member extraction module for structural analysis.

This module contains the MembersExtractor class which extracts structural
members from IFC files and converts them to domain model objects.
"""

import logging
import math
import uuid
from typing import Any, Dict, List, Optional, Union

import ifcopenshell
import numpy as np

from ..converters import profile_geometry
from ..domain.property import Material, Section, Thickness
from ..domain.structural_member import CurveMember, LoadTransferSurface, SurfaceMember
from ..ifc.entity_identifier import (
    edge_without_length,
    face_loops,
    get_1D_orientation,
    get_coordinate,
    get_item_transformation,
    get_representation,
    implied_face_axes,
    missing_edge_message,
    transform_vectors,
    unchained_edge_loops,
)
from ..utils.error_handling import ModelExtractionError
from ..utils.messages import warning
from ..utils.units import (
    convert_length,
    unit_to_si,
)
from .reading import open_ifc

logger = logging.getLogger(__name__)


# What a density given with no unit can be, in kg/m3
MIN_DENSITY, MAX_DENSITY = 1.0, 1.0e6
# A pound per cubic foot in kg/m3: a density with no unit in a file whose
# lengths are imperial, as ifcopenshell.util.unit reads it (#10628)
PCF = 0.45359237 / 0.3048**3
IMPERIAL_LENGTHS = {"thou", "inch", "us survey foot", "foot", "yard", "mile"}
# What real materials have, in SI units: above diamond's Young's modulus
# (about 1.1 TPa) or osmium's density (22 590 kg/m3), or below anything a
# member is made of, a value is in another unit than the one declared
PLAUSIBLE_ELASTIC_MODULUS = (1.0e6, 1.2e12)
PLAUSIBLE_DENSITY = (1.0, 23000.0)

# How far a profile's stated value may be from its dimensions'. The torsion
# constant from the dimensions leaves out the fillets, a fifth of a rolled I's.
PSET_AGREEMENT = 1.5

# Member types (PredefinedType) whose behaviour the analysis cannot represent:
# beams and shells bend and carry tension and compression alike. NOTDEFINED,
# no type, RIGID_JOINED_MEMBER, SHELL and BENDING_ELEMENT are analysed, and
# those of _BAR_TYPES when their connections release their bending (Extractor),
# and MEMBRANE_ELEMENT in a linear static analysis (analysis/membranes.py).
_UNSUPPORTED_MEMBER_TYPES = {
    "CABLE": "is a cable, which carries tension only and has no bending stiffness",
}

# Member types that carry axial force only, and the one sign of it that each
# carries (None for both): analysed as bars, and results with the other sign
# in them are refused (analysis/one_way_members.py)
_BAR_TYPES = {
    "PIN_JOINED_MEMBER": None,
    "TENSION_MEMBER": "tension",
    "COMPRESSION_MEMBER": "compression",
}


def unsupported_member_type(entity) -> Optional[str]:
    """Why the analysis refuses a member of its PredefinedType (E-IFC-007).

    Also used by ``ifc-analysis check`` (W-BLD-013), so both say the same.
    A load-transfer surface (USERDEFINED, ``is_load_transfer_surface``) is
    read apart and never comes here.

    Args:
        entity: An IfcStructuralMember.

    Returns:
        The reason as a sentence, or None for a type the analysis takes.
    """
    kind = getattr(entity, "PredefinedType", None)
    if kind in _UNSUPPORTED_MEMBER_TYPES:
        return (
            f"Its PredefinedType is {kind}: it {_UNSUPPORTED_MEMBER_TYPES[kind]}, "
            "which this analysis cannot represent."
        )
    if kind == "USERDEFINED":
        object_type = getattr(entity, "ObjectType", None)
        return (
            f"Its PredefinedType is USERDEFINED ({object_type or 'no ObjectType'}): "
            "what it carries is not known."
        )
    return None


# Units a section property is commonly given in, by their size in SI
_SECTION_UNIT_NAMES = {
    "area": {1e-6: "mm2", 1e-4: "cm2", 0.0254**2: "in2"},
    "inertia": {1e-12: "mm4", 1e-8: "cm4", 0.0254**4: "in4"},
}


def _length_unit_name(ifc_file) -> str:
    """The name of the file's conversion-based length unit, in lower case
    ("foot"), else an empty string."""
    if not ifc_file.by_type("IfcProject"):
        return ""
    unit = ifcopenshell.util.unit.get_project_unit(ifc_file, "LENGTHUNIT")
    if unit is None or not unit.is_a("IfcConversionBasedUnit"):
        return ""
    return (unit.Name or "").lower()


def _agrees(value: float, from_dimensions: float) -> bool:
    """Whether a stated section property agrees with its profile's dimensions."""
    return 1 / PSET_AGREEMENT <= value / from_dimensions <= PSET_AGREEMENT


def _unit_slip(name: str, stated: float, scale: float, attribute: str, prop) -> str:
    """What to say of a value that agrees with the dimensions as it is written.

    Bonsai can write a value in m4 under a declared mm4 (94g.27): read in SI
    it is right, read in the unit declared it is 1e12 times too small.
    """
    kind = "area" if attribute == "area" else "inertia"
    si_name = "m2" if kind == "area" else "m4"
    unit = next(
        (
            unit_name
            for size, unit_name in _SECTION_UNIT_NAMES[kind].items()
            if abs(scale / size - 1) < 1e-6
        ),
        f"{scale:.4g} {si_name}",
    )
    whose = "its own unit" if getattr(prop, "Unit", None) else "the project's unit"
    return (
        f" ({stated:.4g} as written: it looks to be in {si_name} where "
        f"{whose} is {unit}; give {name} in {unit}, or give the property "
        f"a Unit of {si_name})"
    )


# How the warning about sloped flanges begins, so it is given once
_SLOPED_FLANGES = "The sloped flanges or legs of"


class MembersExtractor:
    """
    Extracts structural members from an IFC file or model.

    This class provides methods to extract different types of structural
    members from an IFC file and convert them to domain model objects.
    """

    def __init__(
        self,
        ifc_file: Union[str, ifcopenshell.file],
        unit_scales: Optional[Dict[str, float]] = None,
    ):
        """
        Initialize a MembersExtractor.

        Args:
            ifc_file: Path to an IFC file or an ifcopenshell.file object
            unit_scales: Dictionary of unit scale factors for different unit types

        Raises:
            ValueError: If ifc_file is invalid
            FileNotFoundError: If the IFC file does not exist
        """
        self.logger = logging.getLogger(__name__)

        # Handle different input types
        if isinstance(ifc_file, str):
            try:
                self.ifc = open_ifc(ifc_file)
                self.logger.info(f"Opened IFC file: {ifc_file}")
            except ModelExtractionError:
                raise
            except Exception as e:
                self.logger.error(f"Failed to open IFC file: {e}")
                raise FileNotFoundError(f"Could not open IFC file: {ifc_file}")
        elif hasattr(ifc_file, "by_type") and callable(ifc_file.by_type):
            # This is likely an ifcopenshell.file object or a valid mock
            self.ifc = ifc_file
            self.logger.info("Using provided ifcopenshell.file object")
        else:
            self.logger.error("Invalid IFC file parameter provided")
            raise ModelExtractionError(
                "ifc_file must be a file path or an ifcopenshell.file object",
                code="E-GEN-001",
            )

        # Store unit scales
        self.unit_scales = unit_scales or {}
        self.length_scale = self.unit_scales.get("LENGTHUNIT", 1.0)
        self.area_scale = self.unit_scales.get("AREAUNIT", self.length_scale**2)
        self.angle_scale = self.unit_scales.get("PLANEANGLEUNIT", 1.0)
        self.force_scale = self.unit_scales.get("FORCEUNIT", 1.0)
        self.density_scale = self.unit_scales.get("MASSDENSITYUNIT")
        # Undeclared, an inertia is in the length unit to the fourth and the
        # moduli in the force unit per length unit squared, as
        # ifcopenshell.util.unit composes them (#10628)
        self.inertia_scale = self.unit_scales.get(
            "MOMENTOFINERTIAUNIT", self.length_scale**4
        )
        self.pressure_scale = self.unit_scales.get("PRESSUREUNIT", 1.0)
        self.modulus_scale = self.unit_scales.get(
            "MODULUSOFELASTICITYUNIT", self.force_scale / self.length_scale**2
        )
        self.shear_modulus_scale = self.unit_scales.get(
            "SHEARMODULUSUNIT", self.force_scale / self.length_scale**2
        )
        # Per unit of the file's temperature, a difference of temperature:
        # strain is alpha times that
        self.expansion_scale = self.unit_scales.get(
            "THERMALEXPANSIONCOEFFICIENTUNIT",
            1.0 / self.unit_scales.get("THERMODYNAMICTEMPERATUREUNIT", 1.0),
        )

        # What the analysis will not do exactly as the file says; the
        # Extractor passes these on to the results
        # Warnings for the results (``utils.messages.warning``)
        self.warnings: List[Dict[str, Any]] = []
        self._disagreeing_psets: List[str] = []
        self._sloped_profiles: List[str] = []
        self._faces_without_surface: List[str] = []
        self._unchained_faces: List[str] = []

    def _create_member(self, entity, build):
        """Build a member, turning any failure into an error that names it.

        A member is never left out and never given a made-up material,
        section or thickness: the analysis would then be of another structure.
        """
        entity_id = getattr(entity, "GlobalId", None) or "?"
        try:
            return build(entity)
        except ModelExtractionError as error:
            raise ModelExtractionError(
                f"Member {entity_id} cannot be analysed. {error.message}",
                code=error.code,
                ifc_guids=[entity_id, *error.ifc_guids],
            ) from error
        except Exception as error:
            raise ModelExtractionError(
                f"Member {entity_id} cannot be read from the IFC file: "
                f"{type(error).__name__}: {error}",
                code="E-IFC-005",
                ifc_guids=[entity_id],
            ) from error

    def _create_curve_member(self, entity) -> CurveMember:
        """
        Create a CurveMember domain object from an IFC entity.

        Args:
            entity: IFC entity representing a curve member

        Returns:
            The curve member

        Raises:
            ModelExtractionError: If it has no usable geometry, material or
                profile, or the profile is of a kind that is not supported.
        """
        return self._create_member(entity, self._build_curve_member)

    def _create_surface_member(self, entity) -> SurfaceMember:
        """
        Create a SurfaceMember domain object from an IFC entity.

        Args:
            entity: IFC entity representing a surface member

        Returns:
            The surface member

        Raises:
            ModelExtractionError: If it has no usable geometry, material or
                thickness.
        """
        return self._create_member(entity, self._build_surface_member)

    @staticmethod
    def _check_member_type(entity) -> None:
        """Refuse a member whose PredefinedType the analysis cannot represent.

        Such a member would be analysed as a beam or shell, which bends and
        carries tension and compression: another structure.
        """
        reason = unsupported_member_type(entity)
        if reason:
            raise ModelExtractionError(reason, code="E-IFC-007")

    def _build_curve_member(self, entity) -> CurveMember:
        """Create a curve member; see ``_create_curve_member``."""
        self._check_member_type(entity)
        representation = get_representation(entity, "Edge")
        if not representation:
            raise ModelExtractionError(
                missing_edge_message(entity, "member"), code="E-IFC-002"
            )

        material_profile = self._get_material_profile(entity)
        material = getattr(material_profile, "Material", None)
        profile = getattr(material_profile, "Profile", None)
        if material is None or profile is None:
            raise ModelExtractionError(
                "It has no material profile (an IfcMaterialProfileSet with a "
                "material and a profile).",
                code="E-SEC-001",
            )

        geometry = self._extract_geometry(representation, self.length_scale)
        if not geometry:
            raise ModelExtractionError(
                "The ends of its edge cannot be read.", code="E-IFC-002"
            )

        orientation = None
        if getattr(entity, "Axis", None) is not None:
            orientation = get_1D_orientation(geometry, entity.Axis)

        # The geometry is in metres by now, so the offset has to be too
        transformation = get_item_transformation(entity, self.length_scale)
        if transformation:
            geometry = transform_vectors(geometry, transformation)
            if orientation:
                orientation = transform_vectors(
                    orientation, transformation, include_translation=False
                )
        no_length = edge_without_length(geometry[0], geometry[-1], "member")
        if no_length:
            raise ModelExtractionError(no_length, code="E-IFC-002")

        kind = getattr(entity, "PredefinedType", None)
        return CurveMember(
            id=entity.GlobalId,
            geometry=geometry,
            material=self._create_material(material),
            section=self._create_section(profile),
            ifc_guid=entity.GlobalId,
            local_axis=tuple(orientation) if orientation is not None else None,
            pin_jointed=kind in _BAR_TYPES,
            carries=_BAR_TYPES.get(kind),
        )

    def _build_surface_member(self, entity) -> SurfaceMember:
        """Create a surface member; see ``_create_surface_member``."""
        self._check_member_type(entity)
        representation = get_representation(entity, "Face")
        if not representation:
            raise ModelExtractionError(
                "It has no face representation.", code="E-IFC-002"
            )

        material = self._get_surface_material(entity)
        if material is None:
            raise ModelExtractionError("It has no material.", code="E-MAT-001")

        face = self._read_face(entity, representation)

        thickness_value = convert_length(
            getattr(entity, "Thickness", None) or 0.0, self.length_scale
        )
        if thickness_value <= 0:
            raise ModelExtractionError("It has no thickness.", code="E-SEC-003")

        member = SurfaceMember(
            id=entity.GlobalId,
            geometry=face["geometry"],
            material=self._create_material(material),
            thickness=Thickness(
                id=f"thickness_{entity.GlobalId}",
                name="Surface Thickness",
                value=thickness_value,
            ),
            ifc_guid=entity.GlobalId,
        )
        member.membrane = getattr(entity, "PredefinedType", None) == "MEMBRANE_ELEMENT"
        self._place_face(member, face)
        return member

    def _create_load_transfer_surface(self, entity) -> LoadTransferSurface:
        """A load-transfer surface (``is_load_transfer_surface()``).

        Its face is read as a surface member's is. It needs no material or
        thickness; with both it has a weight and a mass, density times
        thickness per area, which go to its edges as its loads do.

        Raises:
            ModelExtractionError: If its face cannot be read (``E-IFC-002``),
                or its material's density cannot be in kg/m³ (``E-MAT-005``).
        """
        return self._create_member(entity, self._build_load_transfer_surface)

    def _build_load_transfer_surface(self, entity) -> LoadTransferSurface:
        """See ``_create_load_transfer_surface``."""
        representation = get_representation(entity, "Face")
        if not representation:
            raise ModelExtractionError(
                "It has no face representation.", code="E-IFC-002"
            )
        face = self._read_face(entity, representation)
        surface = LoadTransferSurface(
            entity.GlobalId, face["geometry"], ifc_guid=entity.GlobalId
        )
        thickness = convert_length(
            getattr(entity, "Thickness", None) or 0.0, self.length_scale
        )
        material = self._get_surface_material(entity)
        if thickness > 0 and material is not None:
            density = self.mass_density(material)
            if density is None:
                name = getattr(material, "Name", None) or "Unnamed"
                surface.weightless_material = name
                self._warn_once(
                    "W-MAT-001",
                    f"Material '{name}' has no mass density "
                    "(Pset_MaterialCommon.MassDensity); its members are analysed "
                    "as weightless.",
                )
            else:
                surface.mass_per_area = density * thickness
        self._place_face(surface, face)
        return surface

    def _read_face(self, entity, representation) -> Dict[str, Any]:
        """The outline, openings and axes of a surface item's face, in metres
        in global axes.

        Returns:
            ``{"geometry", "holes", "normal", "local_x", "origin"}``

        Raises:
            ModelExtractionError: ``E-IFC-002`` if the face cannot be read.
        """
        geometry = self._extract_geometry(representation, self.length_scale)
        if not geometry:
            raise ModelExtractionError(
                "The outline of its face cannot be read.", code="E-IFC-002"
            )

        face = representation.Items[0]
        _, holes = self._face_loops(face, self.length_scale)
        if unchained_edge_loops(face):
            self._note_unchained_face(entity.GlobalId)
        implied_normal = None
        if not face.is_a("IfcFaceSurface"):
            try:
                implied_x, implied_normal = implied_face_axes(geometry)
            except ValueError as error:
                raise ModelExtractionError(str(error), code="E-IFC-002") from error
        transformation = get_item_transformation(entity, self.length_scale)
        if transformation:
            geometry = transform_vectors(geometry, transformation)
            holes = [transform_vectors(hole, transformation) for hole in holes]
        self._check_holes(geometry, holes)

        if implied_normal is None:
            normal = self._surface_normal(representation, transformation)
            local_x = self._surface_local_x(representation, transformation, normal)
        else:
            if transformation:
                rotation = np.array(transformation["rotationMatrix"], dtype=float)
                implied_normal = rotation @ implied_normal
                implied_x = rotation @ implied_x
            normal = [float(v) for v in implied_normal]
            local_x = [float(v) for v in implied_x]
            if entity.GlobalId not in self._faces_without_surface:
                self._faces_without_surface.append(entity.GlobalId)
            self._warn_faces_without_surface()
        return {
            "geometry": geometry,
            "holes": holes,
            "normal": normal,
            "local_x": local_x,
            "origin": self._surface_origin(face, transformation),
        }

    @staticmethod
    def _place_face(member: SurfaceMember, face: Dict[str, Any]) -> None:
        """Give a surface item the axes and openings of its face."""
        member.normal = face["normal"]
        member.local_x = face["local_x"]
        member.origin = face["origin"]
        member.holes = [
            [[float(v) for v in corner] for corner in h] for h in face["holes"]
        ]

    def _surface_origin(self, face, transformation) -> Optional[List[float]]:
        """The origin of a surface member's local axes, in global axes.

        That of its face's plane (its ``Position``), else that of the item's
        placement, as ``IfcAxis2Placement3D`` implies for a face with only a
        normal (``implied_face_axes()``). None when the plane's cannot be read.
        """
        surface = getattr(face, "FaceSurface", None)
        origin = [0.0, 0.0, 0.0]
        if surface is not None and surface.is_a("IfcPlane"):
            origin = get_coordinate(surface.Position.Location, self.length_scale)
            if origin is None or len(origin) != 3:
                return None
        if transformation:
            origin = transform_vectors([origin], transformation)[0]
        return [float(v) for v in origin]

    @staticmethod
    def _face_loops(face, unit_scale: float) -> tuple:
        """``face_loops()``, its failures as this stage's error."""
        try:
            return face_loops(face, unit_scale)
        except ValueError as error:
            raise ModelExtractionError(str(error), code="E-IFC-002") from error

    @staticmethod
    def _check_holes(geometry: Any, holes: List[Any]) -> None:
        """Refuse holes that do not lie clear inside a face, and apart.

        Gmsh would mesh some of them into something else without a word.

        Raises:
            ModelExtractionError: If a hole has fewer than three corners, is
                out of the face's plane, or touches or leaves the outline or
                another hole.
        """
        if not holes:
            return

        def refuse(reason: str) -> None:
            raise ModelExtractionError(
                f"An opening of its face {reason}", code="E-IFC-002"
            )

        outline = np.array(geometry, dtype=float)
        normal = np.zeros(3)
        for i in range(len(outline)):
            normal += np.cross(outline[i], outline[(i + 1) % len(outline)])
        length = float(np.linalg.norm(normal))
        if length < 1e-12:
            raise ModelExtractionError("Its face has no area.", code="E-IFC-002")
        normal /= length
        keep = [i for i in range(3) if i != int(np.argmax(np.abs(normal)))]

        loops = [outline[:, keep]]
        for hole in holes:
            corners = np.array(hole, dtype=float)
            if len(corners) < 3:
                refuse("has fewer than three corners.")
            if np.abs((corners - outline[0]) @ normal).max() > 1e-3:
                refuse("is not in the plane of the face.")
            loops.append(corners[:, keep])

        def inside(point: np.ndarray, loop: np.ndarray) -> bool:
            result = False
            for (x0, y0), (x1, y1) in zip(loop, np.roll(loop, -1, axis=0)):
                if (y0 > point[1]) != (y1 > point[1]) and point[0] < x0 + (
                    point[1] - y0
                ) * (x1 - x0) / (y1 - y0):
                    result = not result
            return result

        def off_segment(point: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
            t = float(np.clip((point - a) @ (b - a) / ((b - a) @ (b - a)), 0.0, 1.0))
            return float(np.linalg.norm(a + t * (b - a) - point))

        def segments_meet(p0, p1, q0, q1) -> bool:
            def side(a, b, c):
                return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

            if (side(p0, p1, q0) > 0) != (side(p0, p1, q1) > 0) and (
                side(q0, q1, p0) > 0
            ) != (side(q0, q1, p1) > 0):
                return True
            return (
                min(
                    off_segment(q0, p0, p1),
                    off_segment(q1, p0, p1),
                    off_segment(p0, q0, q1),
                    off_segment(p1, q0, q1),
                )
                < 1e-6
            )

        def edges(loop: np.ndarray):
            return list(zip(loop, np.roll(loop, -1, axis=0)))

        for index, hole in enumerate(loops[1:], start=1):
            if not inside(hole[0], loops[0]):
                refuse("lies outside its outline.")
            for other_index, other in enumerate(loops[:index]):
                if any(
                    segments_meet(p0, p1, q0, q1)
                    for p0, p1 in edges(hole)
                    for q0, q1 in edges(other)
                ):
                    refuse(
                        "touches or crosses "
                        + ("its outline." if other_index == 0 else "another opening.")
                    )
                if other_index and (inside(hole[0], other) or inside(other[0], hole)):
                    refuse("lies inside another opening.")

    @staticmethod
    def _surface_normal(representation, transformation) -> Optional[List[float]]:
        """The local z of a surface member: the normal of its face's plane.

        IFC's local z of a surface item is the normal of its reference
        surface (IfcStructuralItem), whatever the face's ``SameSense`` (``7hq``),
        and so for surface connections. None when the face has no plane.
        """
        item = representation.Items[0]
        surface = getattr(item, "FaceSurface", None)
        if surface is None or not surface.is_a("IfcPlane"):
            return None
        axis = surface.Position.Axis
        normal = np.array(
            axis.DirectionRatios if axis else (0.0, 0.0, 1.0), dtype=float
        )
        if transformation:
            normal = np.array(transformation["rotationMatrix"], dtype=float) @ normal
        length = float(np.linalg.norm(normal))
        if not length > 0:
            return None
        return [float(v) for v in normal / length]

    @staticmethod
    def _surface_local_x(
        representation, transformation, normal
    ) -> Optional[List[float]]:
        """The local x of a surface member: that of its face's plane.

        The plane's ``Position`` gives it, as ``RefDirection`` made square to
        the normal; without one, global x (global y where the normal is
        along x), as ``IfcAxis2Placement3D`` implies. None when the face has
        no plane.
        """
        surface = getattr(representation.Items[0], "FaceSurface", None)
        if normal is None or surface is None or not surface.is_a("IfcPlane"):
            return None
        position = surface.Position
        if position.RefDirection is not None:
            x_axis = np.array(position.RefDirection.DirectionRatios, dtype=float)
        else:
            axis = np.array(
                position.Axis.DirectionRatios if position.Axis else (0, 0, 1),
                dtype=float,
            )
            parallel = abs(axis[0]) >= 0.999999 * np.linalg.norm(axis)
            x_axis = np.array((0.0, 1.0, 0.0) if parallel else (1.0, 0.0, 0.0))
        if transformation:
            x_axis = np.array(transformation["rotationMatrix"], dtype=float) @ x_axis
        z_axis = np.array(normal, dtype=float)
        x_axis = x_axis - (x_axis @ z_axis) * z_axis
        length = float(np.linalg.norm(x_axis))
        if not length > 1e-9:
            return None
        return [float(v) for v in x_axis / length]

    def _extract_geometry(self, representation, unit_scale: float = 1.0):
        """
        Extract geometry from a representation.

        Args:
            representation: IFC representation
            unit_scale: Scale factor to convert to SI units

        Returns:
            The two ends of an edge, or the corners of a face, in SI units.
            None when the representation holds neither.

        Raises:
            ModelExtractionError: If a point of the edge or face has no
                usable coordinates. A face is never returned with a corner
                missing.
        """
        if not representation or not representation.Items:
            return None

        item = representation.Items[0]

        if item.is_a("IfcEdge"):
            ends = [
                get_coordinate(vertex.VertexGeometry, unit_scale)
                for vertex in (item.EdgeStart, item.EdgeEnd)
            ]
            if any(end is None for end in ends):
                raise ModelExtractionError(
                    "An end of its edge has no coordinates.", code="E-IFC-002"
                )
            return ends

        # An IfcFaceSurface is an IfcFace; a plain one has its plane implied
        if item.is_a("IfcFace") and item.Bounds:
            outline, _ = self._face_loops(item, unit_scale)
            return outline or None

        return None

    def _note_unchained_face(self, member_id: str) -> None:
        """One W-IFC-008 for every surface member whose edges are out of order."""
        found = self._unchained_faces
        if member_id not in found:
            found.append(member_id)
        self.warnings = [w for w in self.warnings if w["code"] != "W-IFC-008"]
        self.warnings.append(
            warning(
                "W-IFC-008",
                f"{len(found)} surface member(s) have an outline whose edges "
                f"are out of order ({', '.join(found[:3])}"
                f"{', ...' if len(found) > 3 else ''}), where IFC wants each "
                "to start where the one before ends. Each outline is read by "
                "following its edges end to end.",
                ifc_guids=found,
            )
        )

    def _warn_faces_without_surface(self) -> None:
        """One W-IFC-004 for every surface member that is a plain IfcFace."""
        found = self._faces_without_surface
        self.warnings = [w for w in self.warnings if w["code"] != "W-IFC-004"]
        self.warnings.append(
            warning(
                "W-IFC-004",
                f"{len(found)} surface member(s) are an IfcFace with no surface "
                f"({', '.join(found[:3])}{', ...' if len(found) > 3 else ''}), "
                "where IFC wants an IfcFaceSurface. Each is read on the plane "
                "through its corners, its local z by the winding of its outline.",
                ifc_guids=found,
            )
        )

    def _warn_once(self, code: str, message: str) -> None:
        """Record a warning for the results, once however many members share it."""
        if all(found["message"] != message for found in self.warnings):
            self.logger.warning(f"[{code}] {message}")
            self.warnings.append(warning(code, message))

    def _get_surface_material(self, element):
        """Return the IfcMaterial of a surface member, or None.

        Surface members reference a plain ``IfcMaterial``, a layer set (the
        first layer is used) or a constituent set, never a profile set.
        """
        for association in getattr(element, "HasAssociations", None) or []:
            if not association.is_a("IfcRelAssociatesMaterial"):
                continue
            material = association.RelatingMaterial
            if material.is_a("IfcMaterial"):
                return material
            if material.is_a("IfcMaterialLayerSetUsage"):
                material = material.ForLayerSet
            if material.is_a("IfcMaterialLayerSet") and material.MaterialLayers:
                return material.MaterialLayers[0].Material
            if material.is_a("IfcMaterialLayer"):
                return material.Material
            if (
                material.is_a("IfcMaterialConstituentSet")
                and material.MaterialConstituents
            ):
                return material.MaterialConstituents[0].Material
            if material.is_a("IfcMaterialProfileSetUsage"):
                material = material.ForProfileSet
            if material.is_a("IfcMaterialProfileSet") and material.MaterialProfiles:
                return material.MaterialProfiles[0].Material
        return None

    def _get_material_profile(self, element):
        """
        Get material and profile information.

        Args:
            element: IFC element

        Returns:
            Material profile or None
        """
        if not hasattr(element, "HasAssociations"):
            return None

        for association in element.HasAssociations:
            if not association.is_a("IfcRelAssociatesMaterial"):
                continue

            material = association.RelatingMaterial
            if material.is_a("IfcMaterialProfileSet"):
                # For now, we only deal with a single profile
                if hasattr(material, "MaterialProfiles") and material.MaterialProfiles:
                    return material.MaterialProfiles[0]

            if material.is_a("IfcMaterialProfileSetUsage"):
                if hasattr(material, "ForProfileSet") and material.ForProfileSet:
                    if (
                        hasattr(material.ForProfileSet, "MaterialProfiles")
                        and material.ForProfileSet.MaterialProfiles
                    ):
                        return material.ForProfileSet.MaterialProfiles[0]

            if material.is_a("IfcMaterial"):
                return material

        return None

    def _create_material(self, material):
        """
        Create a domain material object from an IFC material.

        Args:
            material: IFC material

        Returns:
            Domain material object with properties in SI units
        """
        if not material:
            return None

        # Extract material properties from property sets
        psets = []
        if hasattr(material, "HasProperties"):
            psets = material.HasProperties

        mechProps = {}
        commonProps = {}
        # The scale of a property that gives a unit of its own, which goes
        # before the one the project assigns
        own_scales = {}
        # The measure each value is given in, whose unit it is in: IFC4's
        # Pset_MaterialMechanical.ShearModulus is an
        # IfcModulusOfElasticityMeasure, in the MODULUSOFELASTICITYUNIT
        measures = {}

        # First pass: standard pset names (preferred)
        for pset in psets:
            if (
                pset.Name == "Pset_MaterialMechanical"
                or pset.Name == "Pset_MaterialCommon"
            ):
                for prop in pset.Properties:
                    propName = prop.Name[0].lower() + prop.Name[1:]
                    value = prop.NominalValue.wrappedValue
                    measures[propName] = prop.NominalValue.is_a()
                    self._note_own_unit(own_scales, propName, prop)
                    if pset.Name == "Pset_MaterialMechanical":
                        mechProps[propName] = value
                    else:
                        commonProps[propName] = value

        # Get extracted values (None if not found in IFC)
        elastic_modulus_raw = mechProps.get("youngModulus")
        poisson_ratio = mechProps.get("poissonRatio")
        shear_modulus_raw = mechProps.get("shearModulus")
        expansion_raw = mechProps.get("thermalExpansionCoefficient")

        # Second pass: if key properties still missing, search all psets by property name
        if None in (
            elastic_modulus_raw,
            poisson_ratio,
            shear_modulus_raw,
            expansion_raw,
        ):
            for pset in psets:
                for prop in getattr(
                    pset, "Properties", getattr(pset, "HasProperties", [])
                ):
                    prop_name = getattr(prop, "Name", "") or ""
                    # Letters only: RFEM writes 'Young modulus', 'Poisson's ratio'
                    lower_name = "".join(c for c in prop_name.lower() if c.isalpha())
                    try:
                        value = prop.NominalValue.wrappedValue
                    except (AttributeError, TypeError):
                        continue
                    if (
                        "youngmodulus" in lower_name or "elasticmodulus" in lower_name
                    ) and elastic_modulus_raw is None:
                        elastic_modulus_raw = value
                        self._note_own_unit(own_scales, "youngModulus", prop)
                    elif (
                        "poissonratio" in lower_name or "poisson" in lower_name
                    ) and poisson_ratio is None:
                        poisson_ratio = value
                    elif "shearmodulus" in lower_name and shear_modulus_raw is None:
                        shear_modulus_raw = value
                        measures["shearModulus"] = prop.NominalValue.is_a()
                        self._note_own_unit(own_scales, "shearModulus", prop)
                    elif (
                        "thermalexpansioncoefficient" in lower_name
                        and expansion_raw is None
                    ):
                        expansion_raw = value
                        self._note_own_unit(
                            own_scales, "thermalExpansionCoefficient", prop
                        )

        # A name is only a label, and RFEM writes IfcMaterial('', '', $):
        # an unnamed material is called by its entity id
        name = getattr(material, "Name", None) or f"IfcMaterial #{material.id()}"
        if elastic_modulus_raw is None:
            raise ModelExtractionError(
                f"Its material '{name}' has no Young's modulus "
                "(Pset_MaterialMechanical.YoungModulus).",
                code="E-MAT-002",
            )
        elastic_modulus = elastic_modulus_raw * own_scales.get(
            "youngModulus", self.modulus_scale
        )

        # Without a density the member weighs nothing, and the user is told:
        # that is wrong under gravity and harmless otherwise
        density = self.mass_density(material)
        if density is None:
            self._warn_once(
                "W-MAT-001",
                f"Material '{name}' has no mass density "
                "(Pset_MaterialCommon.MassDensity); its members are analysed "
                "as weightless.",
            )
        # An isotropic material has G = E / 2(1 + nu): a shear modulus given
        # in place of Poisson's ratio is the same information
        shear_modulus = None
        if shear_modulus_raw is not None:
            # Bonsai writes it so and declares a MODULUSOFELASTICITYUNIT
            # only: read in the shear modulus unit, 81000 meant as N/mm² was
            # 81000 Pa (``Two_Span_Beam.ifc``)
            project_scale = (
                self.shear_modulus_scale
                if measures.get("shearModulus") == "IfcShearModulusMeasure"
                else self.modulus_scale
            )
            shear_modulus = shear_modulus_raw * own_scales.get(
                "shearModulus", project_scale
            )
        if poisson_ratio is None and shear_modulus is not None:
            if not shear_modulus > 0:
                raise ModelExtractionError(
                    f"Its material '{name}' has a shear modulus of "
                    f"{shear_modulus:.6g} Pa and no Poisson's ratio.",
                    code="E-MAT-004",
                )
            poisson_ratio = elastic_modulus / (2.0 * shear_modulus) - 1.0
            if not -1.0 < poisson_ratio < 0.5:
                raise ModelExtractionError(
                    f"Its material '{name}' has no Poisson's ratio, and its "
                    f"Young's modulus {elastic_modulus:.6g} Pa and shear modulus "
                    f"{shear_modulus:.6g} Pa give {poisson_ratio:.4g}, which no "
                    "isotropic material has.",
                    code="E-MAT-004",
                )
            shear_modulus = None
        elif poisson_ratio is not None and shear_modulus is not None:
            # A shear modulus of its own is meant: wood and wood-based panels
            # are far softer in shear than E / 2 (1 + nu) (v0u)
            if not shear_modulus > 0:
                raise ModelExtractionError(
                    f"Its material '{name}' has a shear modulus of "
                    f"{shear_modulus:.6g} Pa.",
                    code="E-MAT-004",
                )
            implied = elastic_modulus / (2.0 * (1.0 + poisson_ratio))
            if abs(implied - shear_modulus) > 0.01 * abs(implied):
                self._warn_once(
                    "W-MAT-004",
                    f"Material '{name}' has a shear modulus of "
                    f"{shear_modulus:.6g} Pa, where its Young's modulus and "
                    f"Poisson's ratio {poisson_ratio} give {implied:.6g} Pa; it "
                    "is analysed with the shear modulus given, across the "
                    "length of beams and in the plane of shells, taken along "
                    "their local x.",
                )
            else:
                shear_modulus = None
        if poisson_ratio is None:
            poisson_ratio = 0.3
            self._warn_once(
                "W-MAT-002",
                f"Material '{name}' has no Poisson's ratio "
                "(Pset_MaterialMechanical.PoissonRatio) and no shear modulus; "
                "0.3 is assumed.",
            )

        # Yield and ultimate stress, where the file gives them
        # (Pset_MaterialSteel). A concrete's compressive strength is not used:
        # it is not a limit on the normal stress of a member.
        strengths: Dict[str, float] = {}
        for pset in psets:
            for prop in getattr(pset, "Properties", None) or []:
                if getattr(prop, "Name", "") not in ("YieldStress", "UltimateStress"):
                    continue
                try:
                    value = float(prop.NominalValue.wrappedValue)
                except (AttributeError, TypeError, ValueError):
                    continue
                if value > 0:
                    strengths[prop.Name] = value * self._own_scale(
                        prop, self.pressure_scale
                    )

        self._warn_implausible(name, elastic_modulus, density)

        # Create material with extracted properties or defaults, converted to SI units
        return Material(
            id=(
                material.id()
                if hasattr(material, "id") and callable(material.id)
                else str(uuid.uuid4())
            ),
            name=name,
            density=density,
            elastic_modulus=elastic_modulus,
            poisson_ratio=poisson_ratio,
            yield_strength=strengths.get("YieldStress"),
            ultimate_strength=strengths.get("UltimateStress"),
            shear_modulus=shear_modulus,
            thermal_expansion_coefficient=(
                float(expansion_raw)
                * own_scales.get("thermalExpansionCoefficient", self.expansion_scale)
                if expansion_raw is not None
                else None
            ),
        )

    def _warn_implausible(
        self, name: str, elastic_modulus: float, density: Optional[float]
    ) -> None:
        """Warn of a Young's modulus or density no real material has (W-MAT-005).

        The values are used as the file gives them: the unit they were
        written in cannot be known.
        """
        found = []
        low, high = PLAUSIBLE_ELASTIC_MODULUS
        if not low <= elastic_modulus <= high:
            found.append(f"a Young's modulus of {elastic_modulus:.4g} Pa")
        low, high = PLAUSIBLE_DENSITY
        if density is not None and not low <= density <= high:
            found.append(f"a mass density of {density:.6g} kg/m3")
        if found:
            self._warn_once(
                "W-MAT-005",
                f"Material '{name}' has {' and '.join(found)}, which no real "
                "material has; it is analysed so. Check the unit it was "
                "written in.",
            )

    @staticmethod
    def _own_scale(prop, project_scale: float) -> float:
        """The scale of a property: of its own unit if it gives one."""
        unit = getattr(prop, "Unit", None)
        return unit_to_si(unit) if unit else project_scale

    @staticmethod
    def _note_own_unit(own_scales: dict, key: str, prop) -> None:
        """Remember the scale of a property's own unit, if it gives one."""
        unit = getattr(prop, "Unit", None)
        if unit:
            own_scales[key] = unit_to_si(unit)

    def _dimension(self, profile, name: str, default: Optional[float] = None) -> float:
        """A length of a profile in metres.

        ``default`` is for what IFC itself says an omitted value means (no
        fillet, an L's width its depth); a required one that is missing raises.
        """
        value = getattr(profile, name, None)
        if value is None:
            if default is None:
                raise ModelExtractionError(
                    f"Its profile {profile.ProfileName or profile.is_a()!r} gives "
                    f"no {name}.",
                    code="E-SEC-004",
                )
            return default
        return convert_length(value, self.length_scale)

    def _slope(self, profile, name: str) -> float:
        """A slope of a profile in radians; none given is none."""
        value = getattr(profile, name, None)
        return float(value) * self.angle_scale if value else 0.0

    @staticmethod
    def _outline(profile, build, *args, **kwargs):
        """Call a function of ``profile_geometry``; its ValueError is the profile's."""
        try:
            return build(*args, **kwargs)
        except ValueError as error:
            raise ModelExtractionError(
                f"Its profile {profile.ProfileName or profile.is_a()!r}: {error}",
                code="E-SEC-004",
            ) from error

    def _section_of_outline(
        self, profile, outline, section_type, default_name, dimensions, slopes
    ) -> Section:
        """A section whose area and inertias are those of the profile's outline.

        Pset_ProfileMechanical still goes first where it agrees. A sloped
        flange is drawn as IfcOpenShell draws it, which the specification does
        not confirm, so a section that relies on it says so (W-SEC-004).
        """
        properties = self._outline(
            profile, profile_geometry.outline_properties, outline
        )
        section = Section(
            id=profile.id() if hasattr(profile, "id") else str(uuid.uuid4()),
            name=getattr(profile, "ProfileName", None) or default_name,
            section_type=section_type,
            area=properties.area,
            dimensions=dimensions,
        )
        section.area = properties.area
        # Profile y is the member's local z: bending in the depth is about x
        section.moment_of_inertia_y = properties.i_xx
        section.moment_of_inertia_z = properties.i_yy
        section.product_of_inertia = properties.i_xy
        # The centroid from the middle of the bounding box, where IFC puts
        # the origin of these profiles, and the farthest fibres from it
        # (94g.35); _create_section adds the profile's Position
        cx, cy = properties.centroid
        section.centroid_offset = (cx, cy)
        section.fibre_distances = (
            max(abs(y - cy) for _, y in outline),
            max(abs(x - cx) for x, _ in outline),
        )
        taken = self._take_mechanical_properties(section, profile)
        # Last, as it changes the axes everything above is about (94g.37)
        section.turn_to_principal_axes(outline)
        sloped = [name for name in slopes if getattr(profile, name, None)]
        if (
            sloped
            and not {
                "area",
                "moment_of_inertia_y",
                "moment_of_inertia_z",
            }
            <= taken
        ):
            self._sloped_profiles.append(section.name)
            self.warnings = [
                found
                for found in self.warnings
                if not (
                    found["code"] == "W-SEC-004"
                    and found["message"].startswith(_SLOPED_FLANGES)
                )
            ]
            names = sorted(set(self._sloped_profiles))
            self.warnings.append(
                warning(
                    "W-SEC-004",
                    f"{_SLOPED_FLANGES} {len(names)} profile(s) "
                    f"({', '.join(map(repr, names[:3]))}) are taken as "
                    "IfcOpenShell draws them: an I section's flange thickness "
                    "at the flange's edge, the others' nearer the web. IFC does "
                    "not say where it is measured, and steel tables differ. Give "
                    "Pset_ProfileMechanical's CrossSectionArea, MomentOfInertiaY "
                    "and MomentOfInertiaZ to be sure.",
                )
            )
        return section

    def _take_mechanical_properties(self, section: Section, profile) -> set:
        """
        Give a section the values its profile's Pset_ProfileMechanical states.

        They are the table's, where the dimensions give the outline drawn
        (``profile_geometry``) and a torsion constant of plates. A value far
        from what the dimensions give is in another unit than
        the file declares or about another axis, so the dimensions stand and
        the user is told.

        Args:
            section: The section, with the properties of its dimensions
            profile: The IFC profile

        Returns:
            The attributes of the section it set
        """
        taken: set = set()
        stated = {}
        for pset in getattr(profile, "HasProperties", None) or []:
            if pset.Name == "Pset_ProfileMechanical":
                for prop in pset.Properties:
                    stated[prop.Name] = prop

        for name, attribute, scale in (
            ("CrossSectionArea", "area", self.area_scale),
            ("MomentOfInertiaY", "moment_of_inertia_y", self.inertia_scale),
            ("MomentOfInertiaZ", "moment_of_inertia_z", self.inertia_scale),
            ("TorsionalConstantX", "torsional_constant", self.inertia_scale),
            ("MomentOfInertiaYZ", "product_of_inertia", self.inertia_scale),
        ):
            if name not in stated:
                continue
            if attribute == "product_of_inertia" and not section.is_turned_by(
                section.product_of_inertia
            ):
                # A symmetric section's is zero, or rounding of its outline
                # (6e-22 m4 for an HEB 160, whose Bonsai pset gives 3.1e-7,
                # its torsion constant), and there is nothing to compare
                continue
            prop = stated[name]
            stated_value = prop.NominalValue.wrappedValue
            unit_scale = self._own_scale(prop, scale)
            value = stated_value * unit_scale
            from_dimensions = getattr(section, attribute)
            if _agrees(value, from_dimensions):
                setattr(section, attribute, value)
                taken.add(attribute)
            else:
                disagreement = (
                    f"{name} of '{section.name}' is {value:.4g} in SI units, "
                    f"where its dimensions give {from_dimensions:.4g}"
                )
                if unit_scale != 1.0 and _agrees(stated_value, from_dimensions):
                    disagreement += _unit_slip(
                        name, stated_value, unit_scale, attribute, prop
                    )
                if disagreement not in self._disagreeing_psets:
                    self._disagreeing_psets.append(disagreement)

        if self._disagreeing_psets:
            self.warnings = [
                found for found in self.warnings if found["code"] != "W-SEC-005"
            ]
            self.warnings.append(
                warning(
                    "W-SEC-005",
                    f"{len(self._disagreeing_psets)} value(s) of "
                    "Pset_ProfileMechanical are far from what the profile's "
                    "dimensions give, and the dimensions are used instead: "
                    + "; ".join(self._disagreeing_psets[:3])
                    + ". Correct the value or the unit.",
                )
            )
        return taken

    def mass_density(self, material) -> Optional[float]:
        """A material's mass density in kg/m3, None if it gives none.

        Pset_MaterialCommon.MassDensity, else a property of any of its sets
        named so ('Density', 'Mass density'), in the unit the property gives
        itself, else the project's.

        Raises:
            ModelExtractionError: The value cannot be a density in kg/m3 and the
                file assigns no unit (E-MAT-005).
        """
        psets = list(getattr(material, "HasProperties", None) or [])
        found = None
        for pset in psets:
            if pset.Name == "Pset_MaterialCommon":
                for prop in pset.Properties:
                    if prop.Name == "MassDensity":
                        found = prop
        if found is None:
            for pset in psets:
                for prop in getattr(
                    pset, "Properties", getattr(pset, "HasProperties", [])
                ):
                    # Letters only: RFEM writes 'Young modulus', 'Poisson's ratio'
                    lower_name = "".join(
                        c
                        for c in (getattr(prop, "Name", "") or "").lower()
                        if c.isalpha()
                    )
                    if "massdensity" in lower_name or lower_name == "density":
                        found = prop
                        break
                if found is not None:
                    break
        if found is None:
            return None
        try:
            value = found.NominalValue.wrappedValue
        except (AttributeError, TypeError):
            return None
        own_scales: Dict[str, float] = {}
        self._note_own_unit(own_scales, "massDensity", found)
        name = getattr(material, "Name", None) or f"IfcMaterial #{material.id()}"
        return self._density_in_si(value, name, own_scales.get("massDensity"))

    def _density_in_si(
        self, value: float, material_name: str, own_scale: Optional[float] = None
    ) -> float:
        """
        A material's mass density in kg/m3.

        IFC does not say what a density is in when the project assigns no
        MASSDENSITYUNIT, only that it is usually kg/m3, which is what Bonsai's
        projects in millimetres have; in a file whose lengths are imperial it
        is read in pounds per cubic foot, as Bonsai declares it there and
        ifcopenshell.util.unit reads it (#10628). A value that cannot be that
        is in another unit, and reading it so would make a member weigh
        nothing or a billion times too much.

        Args:
            value: The density as the file gives it
            material_name: Name of the material, for the error
            own_scale: The scale of a unit the property gives itself

        Returns:
            The density in kg/m3
        """
        if own_scale is not None:
            return value * own_scale
        if self.density_scale is not None:
            return value * self.density_scale
        imperial = _length_unit_name(self.ifc) in IMPERIAL_LENGTHS
        density = value * (PCF if imperial else 1.0)
        if density != 0 and not MIN_DENSITY <= density <= MAX_DENSITY:
            read = "pcf" if imperial else "kg/m3"
            raise ModelExtractionError(
                f"Its material '{material_name}' has a mass density of {value} "
                f"and the file assigns no MASSDENSITYUNIT, so it would be "
                f"{value} {read} ({density:.6g} kg/m3), which no material is. "
                "Assign the unit it is in.",
                code="E-MAT-005",
            )
        return density

    def _create_section(self, profile):
        """
        Create a domain section object from an IFC profile, placed as IFC
        places it on the member's reference curve.

        Args:
            profile: IFC profile

        Returns:
            Domain section object with properties in SI units
        """
        if not profile:
            return None
        section = self._section_of_profile(profile)
        self._place_section(section, profile)
        return section

    def _place_section(self, section: Section, profile) -> None:
        """Put the section's centroid where the profile's ``Position`` puts it.

        IFC inserts a profile into a structural curve member with the origin
        of its own axes on the member's reference curve, x along the
        member's local y and y along its local z
        (``IfcStructuralCurveMember``, Material Profile Set Usage). A profile
        is centric only where that origin is its centroid: a parameterised
        profile has the middle of its bounding box there, and an asymmetric
        one needs ``Position.Location`` to move it. The centroid is then off
        the curve, and the member is eccentric (94g.35).

        Raises:
            ModelExtractionError: E-SEC-007 for a profile its Position turns
                through other than 180 degrees: its inertias would turn too.
        """
        cx, cy = section.centroid_offset
        position = getattr(profile, "Position", None)
        if position is None:
            return
        flip = 1.0
        direction = getattr(position, "RefDirection", None)
        if direction is not None:
            ratios = [float(v) for v in direction.DirectionRatios[:2]]
            length = math.hypot(*ratios)
            if length <= 0.0:
                raise ModelExtractionError(
                    f"Its profile {profile.ProfileName or profile.is_a()!r} has "
                    "a Position whose RefDirection has no length.",
                    code="E-SEC-007",
                )
            ux, uy = ratios[0] / length, ratios[1] / length
            if abs(uy) > 1e-9:
                angle = math.degrees(math.atan2(uy, ux))
                raise ModelExtractionError(
                    f"Its profile {profile.ProfileName or profile.is_a()!r} is "
                    f"turned {angle:.4g} degrees by its Position. A profile "
                    "turned upside down (180 degrees) can be analysed; one "
                    "turned through any other angle cannot yet. Give the member's Axis the "
                    "direction instead.",
                    code="E-SEC-007",
                )
            flip = 1.0 if ux > 0 else -1.0
        location = getattr(position, "Location", None)
        coordinates = (
            [float(v) for v in location.Coordinates[:2]] if location else [0.0, 0.0]
        )
        section.centroid_offset = (
            convert_length(coordinates[0], self.length_scale) + flip * cx,
            convert_length(coordinates[1], self.length_scale) + flip * cy,
        )

    def _section_of_profile(self, profile) -> Section:
        """The section of a profile, in the profile's own axes."""

        def profile_id():
            if hasattr(profile, "id") and callable(profile.id):
                return profile.id()
            return str(uuid.uuid4())

        # The hollow profiles are subtypes of the solid ones in IFC, so
        # is_a() on the solid type matches them too: test them first.
        if profile.is_a("IfcCircleHollowProfileDef"):
            return Section.create_hollow_circular_section(
                id=profile_id(),
                name=getattr(profile, "ProfileName", None) or "Pipe Section",
                outer_radius=convert_length(profile.Radius, self.length_scale),
                thickness=convert_length(profile.WallThickness, self.length_scale),
            )

        elif profile.is_a("IfcRectangleHollowProfileDef"):
            return Section.create_hollow_rectangular_section(
                id=profile_id(),
                name=getattr(profile, "ProfileName", None) or "Box Section",
                outer_width=convert_length(profile.XDim, self.length_scale),
                outer_height=convert_length(profile.YDim, self.length_scale),
                thickness=convert_length(profile.WallThickness, self.length_scale),
            )

        elif profile.is_a("IfcCircleProfileDef"):
            return Section.create_circular_section(
                id=profile_id(),
                name=getattr(profile, "ProfileName", None) or "Circular Section",
                radius=convert_length(profile.Radius, self.length_scale),
            )

        elif profile.is_a("IfcRectangleProfileDef"):
            return Section.create_rectangular_section(
                id=profile_id(),
                name=getattr(profile, "ProfileName", None) or "Rectangular Section",
                width=convert_length(profile.XDim, self.length_scale),
                height=convert_length(profile.YDim, self.length_scale),
            )

        # The open profiles of steel tables: their area and inertias come
        # from their outline, fillets, rounded edges and sloped flanges
        # included, as IfcOpenShell draws it (94g.26)
        elif profile.is_a("IfcIShapeProfileDef"):
            width = self._dimension(profile, "OverallWidth")
            height = self._dimension(profile, "OverallDepth")
            web_thickness = self._dimension(profile, "WebThickness")
            flange_thickness = self._dimension(profile, "FlangeThickness")
            outline = self._outline(
                profile,
                profile_geometry.i_shape,
                width,
                height,
                web_thickness,
                flange_thickness,
                bottom_fillet=self._dimension(profile, "FilletRadius", 0.0),
                bottom_edge=self._dimension(profile, "FlangeEdgeRadius", 0.0),
                bottom_slope=self._slope(profile, "FlangeSlope"),
            )
            return self._section_of_outline(
                profile,
                outline,
                "i",
                "I-Section",
                {
                    "width": width,
                    "height": height,
                    "web_thickness": web_thickness,
                    "flange_thickness": flange_thickness,
                    "fillet_radius": self._dimension(profile, "FilletRadius", 0.0),
                },
                ("FlangeSlope",),
            )

        # An asymmetric I keeps averaged flanges for its dimensions (stress
        # fibres, depths); its area and inertias are those of its outline,
        # about its own centroid
        elif profile.is_a("IfcAsymmetricIShapeProfileDef"):
            b_bot = self._dimension(profile, "BottomFlangeWidth")
            b_top = self._dimension(profile, "TopFlangeWidth")
            h = self._dimension(profile, "OverallDepth")
            tw = self._dimension(profile, "WebThickness")
            tf_bot = self._dimension(profile, "BottomFlangeThickness")
            tf_top = self._dimension(profile, "TopFlangeThickness", tf_bot)
            outline = self._outline(
                profile,
                profile_geometry.i_shape,
                b_bot,
                h,
                tw,
                tf_bot,
                top_width=b_top,
                top_flange_thickness=tf_top,
                bottom_fillet=self._dimension(profile, "BottomFlangeFilletRadius", 0.0),
                top_fillet=self._dimension(profile, "TopFlangeFilletRadius", 0.0),
                bottom_edge=self._dimension(profile, "BottomFlangeEdgeRadius", 0.0),
                top_edge=self._dimension(profile, "TopFlangeEdgeRadius", 0.0),
                bottom_slope=self._slope(profile, "BottomFlangeSlope"),
                top_slope=self._slope(profile, "TopFlangeSlope"),
            )
            section = self._section_of_outline(
                profile,
                outline,
                "i",
                "Asymmetric-I",
                {
                    "width": (b_bot + b_top) / 2.0,
                    "height": h,
                    "web_thickness": tw,
                    "flange_thickness": (tf_bot + tf_top) / 2.0,
                    "fillet_radius": 0.0,
                },
                ("BottomFlangeSlope", "TopFlangeSlope"),
            )
            section.doubly_symmetric = (
                b_bot == b_top
                and tf_bot == tf_top
                and self._dimension(profile, "BottomFlangeFilletRadius", 0.0)
                == self._dimension(profile, "TopFlangeFilletRadius", 0.0)
                and self._slope(profile, "BottomFlangeSlope")
                == self._slope(profile, "TopFlangeSlope")
                and self._dimension(profile, "BottomFlangeEdgeRadius", 0.0)
                == self._dimension(profile, "TopFlangeEdgeRadius", 0.0)
            )
            return section

        elif profile.is_a("IfcLShapeProfileDef"):
            depth = self._dimension(profile, "Depth")
            width = self._dimension(profile, "Width", depth)
            thickness = self._dimension(profile, "Thickness")
            outline = self._outline(
                profile,
                profile_geometry.l_shape,
                depth,
                width,
                thickness,
                fillet=self._dimension(profile, "FilletRadius", 0.0),
                edge=self._dimension(profile, "EdgeRadius", 0.0),
                leg_slope=self._slope(profile, "LegSlope"),
            )
            return self._section_of_outline(
                profile,
                outline,
                "l",
                "L-Section",
                {"width": width, "height": depth, "thickness": thickness},
                ("LegSlope",),
            )

        elif profile.is_a("IfcTShapeProfileDef"):
            depth = self._dimension(profile, "Depth")
            flange_width = self._dimension(profile, "FlangeWidth")
            web_thickness = self._dimension(profile, "WebThickness")
            flange_thickness = self._dimension(profile, "FlangeThickness")
            outline = self._outline(
                profile,
                profile_geometry.t_shape,
                depth,
                flange_width,
                web_thickness,
                flange_thickness,
                fillet=self._dimension(profile, "FilletRadius", 0.0),
                flange_edge=self._dimension(profile, "FlangeEdgeRadius", 0.0),
                web_edge=self._dimension(profile, "WebEdgeRadius", 0.0),
                web_slope=self._slope(profile, "WebSlope"),
                flange_slope=self._slope(profile, "FlangeSlope"),
            )
            return self._section_of_outline(
                profile,
                outline,
                "t",
                "T-Section",
                {
                    "width": flange_width,
                    "height": depth,
                    "web_thickness": web_thickness,
                    "flange_thickness": flange_thickness,
                },
                ("WebSlope", "FlangeSlope"),
            )

        # A channel (IfcUShapeProfileDef; there is no IfcChannelProfileDef)
        elif profile.is_a("IfcUShapeProfileDef"):
            depth = self._dimension(profile, "Depth")
            flange_width = self._dimension(profile, "FlangeWidth")
            web_thickness = self._dimension(profile, "WebThickness")
            flange_thickness = self._dimension(profile, "FlangeThickness")
            outline = self._outline(
                profile,
                profile_geometry.u_shape,
                depth,
                flange_width,
                web_thickness,
                flange_thickness,
                fillet=self._dimension(profile, "FilletRadius", 0.0),
                edge=self._dimension(profile, "EdgeRadius", 0.0),
                flange_slope=self._slope(profile, "FlangeSlope"),
            )
            return self._section_of_outline(
                profile,
                outline,
                "c",
                "C-Section",
                {
                    "width": flange_width,
                    "height": depth,
                    "web_thickness": web_thickness,
                    "flange_thickness": flange_thickness,
                },
                ("FlangeSlope",),
            )

        # Analysing some other section in its place would give results that
        # look like answers and are not.
        raise ModelExtractionError(
            f"Profile {getattr(profile, 'ProfileName', None)!r} is an "
            f"{profile.is_a()}, which is not supported. Supported profiles: "
            "rectangle, circle, hollow rectangle, hollow circle, I, asymmetric "
            "I, T, L and U (channel).",
            code="E-SEC-002",
        )
