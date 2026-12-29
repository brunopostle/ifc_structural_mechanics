"""
Structural member domain models for the IFC structural analysis extension.

This module defines the structural member domain models that represent
structural elements in the intermediate representation between IFC and
analysis formats.
"""

from typing import Any, List, Optional

import numpy as np

from ifc_structural_mechanics.domain.base_entity import DomainEntity


class StructuralMember(DomainEntity):
    """
    Base class for structural members in the domain model.

    This class serves as the base for all structural members, providing common
    properties and methods for handling boundary conditions and loads.

    Attributes:
        id (str): Unique identifier for the member.
        entity_type (str): Type of the entity, automatically set to the class name.
        geometry (Any): Geometry representation of the member.
        material (Any): Material properties of the member.
        loads (List): List of loads applied to the member.
    """

    def __init__(
        self,
        id: str,
        member_type: str,
        geometry: Any,
        material: Any,
        allow_none_props: bool = False,
        ifc_guid: Optional[str] = None,
    ) -> None:
        """
        Initialize a structural member.

        Args:
            id (str): Unique identifier for the member.
            member_type (str): Type of the structural member ("curve" or "surface").
            geometry (Any): Geometry representation of the member.
            material (Any): Material properties of the member.
            allow_none_props (bool): If True, allows None values for material and other properties
                                    (used for testing or incremental construction).
            ifc_guid (Optional[str]): IFC GlobalId for traceability to source model.

        Raises:
            ValueError: If any of the required parameters are invalid.
        """
        # Initialize instance variables before calling parent constructor
        self.geometry = geometry
        self.material = material
        self.loads: List[Any] = []

        # NEW: Traceability fields for error propagation
        self.ifc_guid: Optional[str] = ifc_guid
        self.mesh_entity_ids: List[str] = []
        self.analysis_element_ids: List[int] = []

        # Initialize base entity with ID and type
        super().__init__(
            id=id, entity_type=member_type, allow_validation_bypass=allow_none_props
        )

        # Validate member properties if not bypassing validation
        if not allow_none_props:
            self.validate()

    def validate(self) -> bool:
        """
        Validate the member properties.

        Returns:
            bool: True if validation passes.

        Raises:
            ValueError: If any property is invalid.
        """
        # First validate base entity properties
        super().validate()

        # Validate member type
        if self.entity_type not in ["curve", "surface"]:
            raise ValueError(
                f"Member type '{self.entity_type}' is not supported. "
                "Type must be either 'curve' or 'surface'"
            )

        # Validate geometry and material
        if self.geometry is None:
            raise ValueError("Geometry cannot be None")

        if self.material is None and not self._allow_validation_bypass:
            raise ValueError("Material cannot be None")

        return True

    def add_load(self, load: Any) -> None:
        """
        Add a load to the member.

        Args:
            load (Any): The load to add.

        Raises:
            ValueError: If the load is None.
        """
        if load is None:
            raise ValueError("Load cannot be None")

        self.loads.append(load)


class CurveMember(StructuralMember):
    """
    Representation of a structural curve member (beam, column, etc.).

    This class extends the base StructuralMember to represent curve elements
    like beams and columns, adding section properties.

    Attributes:
        section (Any): Section properties for the curve member.
        local_axis (Optional[tuple]): Local coordinate system axis for the member (x, y, z).
                                      Used for beam orientation in FEA.
    """

    def __init__(
        self,
        id: str,
        geometry: Any,
        material: Any,
        section: Any,
        allow_none_props: bool = False,
        ifc_guid: Optional[str] = None,
        local_axis: Optional[tuple] = None,
        pin_jointed: bool = False,
        carries: Optional[str] = None,
    ) -> None:
        """
        Initialize a curve member.

        Args:
            id (str): Unique identifier for the member.
            geometry (Any): Geometry representation of the member.
            material (Any): Material properties of the member.
            section (Any): Section properties of the curve member.
            allow_none_props (bool): If True, allows None values for material and section
                                    (used for testing or incremental construction).
            ifc_guid (Optional[str]): IFC GlobalId for traceability to source model.
            local_axis (Optional[tuple]): Local axis orientation vector (x, y, z) for the member.
            pin_jointed (bool): Its IFC PredefinedType is PIN_JOINED_MEMBER,
                TENSION_MEMBER or COMPRESSION_MEMBER: it carries axial force
                only, so its connections must release its bending
                (``Extractor`` checks it).
            carries (Optional[str]): ``"tension"`` for a TENSION_MEMBER and
                ``"compression"`` for a COMPRESSION_MEMBER, which carry only
                that: results with the other in them are refused
                (``analysis/one_way_members.py``). None for both.

        Raises:
            ValueError: If any of the required parameters are invalid.
        """
        if carries not in (None, "tension", "compression"):
            raise ValueError(f"carries is tension, compression or None: {carries!r}")
        # Set section property first
        self.section = section
        self.local_axis = local_axis
        self.pin_jointed = pin_jointed
        self.carries = carries
        # Surface members it is tied to along its length (set by the writer)
        self.tied_to_surface_members: List[str] = []

        # Initialize parent with common properties
        super().__init__(id, "curve", geometry, material, allow_none_props, ifc_guid)

        # Validate section if not bypassing validation
        if not allow_none_props:
            self._validate_section(section)

    def validate(self) -> bool:
        """
        Validate curve member properties.

        Returns:
            bool: True if validation passes.

        Raises:
            ValueError: If any property is invalid.
        """
        super().validate()
        self._validate_section(self.section, self._allow_validation_bypass)
        return True

    def _validate_section(self, section: Any, allow_none_props: bool = False) -> None:
        """
        Validate section properties.

        Args:
            section (Any): Section properties to validate.
            allow_none_props (bool): If True, allows None value for section.

        Raises:
            ValueError: If the section is invalid.
        """
        if section is None and not allow_none_props:
            raise ValueError("Section cannot be None for a curve member")


# How many times thinner than itself the shell of a membrane is, of a material
# as many times stiffer and denser: bending stiffness 1% of its own shell's,
# in-plane stiffness and mass as they are (94g.48, known_limitations.md)
MEMBRANE_THINNING = 10.0


class SurfaceMember(StructuralMember):
    """
    Representation of a structural surface member (wall, slab, etc.).

    This class extends the base StructuralMember to represent surface elements
    like walls and slabs, adding thickness properties.

    Attributes:
        thickness (Any): Thickness property for the surface member.
    """

    def __init__(
        self,
        id: str,
        geometry: Any,
        material: Any,
        thickness: Any,
        allow_none_props: bool = False,
        ifc_guid: Optional[str] = None,
    ) -> None:
        """
        Initialize a surface member.

        Args:
            id (str): Unique identifier for the member.
            geometry (Any): Geometry representation of the member.
            material (Any): Material properties of the member.
            thickness (Any): Thickness property of the surface member.
            allow_none_props (bool): If True, allows None values for material and thickness
                                    (used for testing or incremental construction).
            ifc_guid (Optional[str]): IFC GlobalId for traceability to source model.

        Raises:
            ValueError: If any of the required parameters are invalid.
        """
        # Set thickness property first
        self.thickness = thickness
        # IFC's local z in global axes, where the file gives one: the normal
        # of the face's plane, whatever the face's SameSense (7hq)
        self.normal: Optional[List[float]] = None
        # Local x in global axes: that of the face's plane, or the one
        # IfcAxis2Placement3D implies for a face without a plane. A material
        # that is not isotropic has its axis 1 along it
        self.local_x: Optional[List[float]] = None
        # Origin of its local axes in global axes: the Location of its face's
        # plane, or of the placement of a face without a plane. Locations on
        # the surface (of a varying load, say) are measured from it
        self.origin: Optional[List[float]] = None
        # The outlines of its openings, each a list of corners like geometry
        self.holes: List[List[List[float]]] = []
        # Whether it carries force in its plane only (MEMBRANE_ELEMENT): it is
        # analysed as a shell MEMBRANE_THINNING times thinner and stiffer
        self.membrane: bool = False

        # Initialize parent with common properties
        super().__init__(id, "surface", geometry, material, allow_none_props, ifc_guid)

        # Validate thickness if not bypassing validation
        if not allow_none_props:
            self._validate_thickness(thickness)

    def point_at(self, x: float, y: float) -> Optional[np.ndarray]:
        """The point at local x and y on the surface, in global axes.

        IFC gives locations on a surface item in its local axes (those of
        its face's plane: ``origin``, ``local_x`` and y = z × x), in metres
        here. None when the member has no such axes.
        """
        if self.origin is None or self.local_x is None or self.normal is None:
            return None
        x_axis = np.array(self.local_x, dtype=float)
        y_axis = np.cross(np.array(self.normal, dtype=float), x_axis)
        return np.array(self.origin, dtype=float) + x * x_axis + y * y_axis

    def validate(self) -> bool:
        """
        Validate surface member properties.

        Returns:
            bool: True if validation passes.

        Raises:
            ValueError: If any property is invalid.
        """
        super().validate()
        self._validate_thickness(self.thickness, self._allow_validation_bypass)
        return True

    def _validate_thickness(
        self, thickness: Any, allow_none_props: bool = False
    ) -> None:
        """
        Validate thickness property.

        Args:
            thickness (Any): Thickness property to validate.
            allow_none_props (bool): If True, allows None value for thickness.

        Raises:
            ValueError: If the thickness is invalid.
        """
        if thickness is None and not allow_none_props:
            raise ValueError("Thickness cannot be None for a surface member")


class BearingEdge:
    """A line of a load-transfer surface that takes its load.

    An ``IfcStructuralCurveConnection`` joined to the surface that also joins
    a member, or has an AppliedCondition (``ifc/load_transfer.py``).

    Attributes:
        connection_id: GlobalId of the curve connection.
        start, end: Its ends, in metres in global axes.
        member_ids: The members (other than load-transfer surfaces) it joins.
        supported: Whether it has an AppliedCondition.
    """

    def __init__(
        self,
        connection_id: str,
        start: List[float],
        end: List[float],
        member_ids: List[str],
        supported: bool,
    ) -> None:
        self.connection_id = connection_id
        self.start = [float(v) for v in start]
        self.end = [float(v) for v in end]
        self.member_ids = list(member_ids)
        self.supported = supported


class LoadTransferSurface(SurfaceMember):
    """A surface that adds no stiffness and passes its load to its edges.

    IFC: an ``IfcStructuralSurfaceMember`` USERDEFINED with ObjectType
    LOAD_TRANSFER. It is not meshed and is not one of the model's members:
    its loads become line loads on the members along its bearing edges
    before the model is meshed (``ifc/load_transfer.py``). Its stiffness is
    never used; a material with a density and a thickness give it a weight
    and a mass, which go to its edges as its loads do.

    Attributes:
        bearing_edges: The edges that take its load.
        mass_per_area: Its density times its thickness, kg/m², or None
            without a material or a thickness.
        weightless_material: The name of its material when that has no
            density and the surface has a thickness, else None.
    """

    def __init__(self, id: str, geometry: Any, ifc_guid: Optional[str] = None) -> None:
        super().__init__(
            id, geometry, None, None, allow_none_props=True, ifc_guid=ifc_guid
        )
        self.bearing_edges: List[BearingEdge] = []
        self.mass_per_area: Optional[float] = None
        self.weightless_material: Optional[str] = None
