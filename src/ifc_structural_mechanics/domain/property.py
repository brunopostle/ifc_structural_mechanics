"""
Property classes for structural domain model.

This module provides classes for material, section, and thickness properties
used in structural analysis models.
"""

import math
from typing import Dict, List, Optional, Sequence, Tuple, Union

from ifc_structural_mechanics.converters.profile_geometry import (
    outline_properties,
    principal_axes,
)


class Material:
    """Material property class for structural analysis.

    Represents the material properties used in structural analysis,
    including basic mechanical properties and optional thermal properties.

    Attributes:
        id (str): Unique identifier for the material
        name (str): Name of the material
        density (float): Density of the material in kg/m³
        elastic_modulus (float): Young's modulus in N/m²
        poisson_ratio (float): Poisson's ratio (dimensionless)
        thermal_expansion_coefficient (Optional[float]): Coefficient of thermal expansion in 1/K
        yield_strength (Optional[float]): Yield strength in N/m²
        ultimate_strength (Optional[float]): Ultimate strength in N/m²
        shear_modulus (Optional[float]): Shear modulus in N/m² that the file
            gives independently of the other two, for a material that is not
            isotropic (wood, plywood); None for an isotropic one
    """

    def __init__(
        self,
        id: str,
        name: str,
        density: float,
        elastic_modulus: float,
        poisson_ratio: float,
        thermal_expansion_coefficient: Optional[float] = None,
        yield_strength: Optional[float] = None,
        ultimate_strength: Optional[float] = None,
        shear_modulus: Optional[float] = None,
    ):
        """Initialize a Material with its properties.

        Args:
            id (str): Unique identifier for the material
            name (str): Name of the material
            density (float): Density of the material in kg/m³
            elastic_modulus (float): Young's modulus in N/m²
            poisson_ratio (float): Poisson's ratio (dimensionless)
            thermal_expansion_coefficient (Optional[float], optional): Coefficient of thermal
                expansion in 1/K. Defaults to None.
            yield_strength (Optional[float], optional): Yield strength in N/m². Defaults to None.
            ultimate_strength (Optional[float], optional): Ultimate strength in N/m².
                Defaults to None.
            shear_modulus (Optional[float], optional): Shear modulus in N/m²
                independent of the other two moduli. Defaults to None, for
                ``E / 2 (1 + nu)``.

        Raises:
            ValueError: If required properties have invalid values
        """
        self.id = id
        self.name = name
        self.density = density
        self.elastic_modulus = elastic_modulus
        self.poisson_ratio = poisson_ratio
        self.thermal_expansion_coefficient = thermal_expansion_coefficient
        self.yield_strength = yield_strength
        self.ultimate_strength = ultimate_strength
        self.shear_modulus = shear_modulus

        self._validate()

    def _validate(self) -> None:
        """Validate material properties.

        Raises:
            ValueError: If material properties have invalid values
        """
        if not self.id:
            raise ValueError("Material ID cannot be empty")

        if not self.name:
            raise ValueError("Material name cannot be empty")

        # None: the file gives no density and the member weighs nothing
        if self.density is not None and self.density <= 0:
            raise ValueError(f"Density must be positive, got {self.density}")

        if self.elastic_modulus <= 0:
            raise ValueError(
                f"Elastic modulus must be positive, got {self.elastic_modulus}"
            )

        if not -1.0 < self.poisson_ratio < 0.5:
            raise ValueError(
                f"Poisson's ratio must be between -1.0 and 0.5, got {self.poisson_ratio}"
            )

        if (
            self.thermal_expansion_coefficient is not None
            and self.thermal_expansion_coefficient < 0
        ):
            raise ValueError(
                f"Thermal expansion coefficient cannot be negative, "
                f"got {self.thermal_expansion_coefficient}"
            )

        if self.shear_modulus is not None and not self.shear_modulus > 0:
            raise ValueError(
                f"Shear modulus must be positive, got {self.shear_modulus}"
            )

        if self.yield_strength is not None and self.yield_strength <= 0:
            raise ValueError(
                f"Yield strength must be positive, got {self.yield_strength}"
            )

        if self.ultimate_strength is not None and self.ultimate_strength <= 0:
            raise ValueError(
                f"Ultimate strength must be positive, got {self.ultimate_strength}"
            )

    def get_shear_modulus(self) -> float:
        """The shear modulus: the one given, else ``E / 2 (1 + nu)``.

        Returns:
            float: Shear modulus in N/m²
        """
        if self.shear_modulus is not None:
            return self.shear_modulus
        return self.elastic_modulus / (2 * (1 + self.poisson_ratio))

    def get_bulk_modulus(self) -> float:
        """Calculate bulk modulus from elastic modulus and Poisson's ratio.

        Returns:
            float: Bulk modulus in N/m²
        """
        return self.elastic_modulus / (3 * (1 - 2 * self.poisson_ratio))

    def get_lame_parameters(self) -> Tuple[float, float]:
        """Calculate Lamé parameters from elastic modulus and Poisson's ratio.

        Returns:
            Tuple[float, float]: Lamé parameters (lambda, mu) in N/m²
        """
        mu = self.elastic_modulus / (2 * (1 + self.poisson_ratio))
        lambda_param = (self.elastic_modulus * self.poisson_ratio) / (
            (1 + self.poisson_ratio) * (1 - 2 * self.poisson_ratio)
        )
        return lambda_param, mu

    def as_dict(self) -> Dict[str, Union[str, float, None]]:
        """Return material properties as a dictionary.

        Returns:
            Dict[str, Union[str, float, None]]: Dictionary of material properties
        """
        return {
            "id": self.id,
            "name": self.name,
            "density": self.density,
            "elastic_modulus": self.elastic_modulus,
            "poisson_ratio": self.poisson_ratio,
            "thermal_expansion_coefficient": self.thermal_expansion_coefficient,
            "yield_strength": self.yield_strength,
            "ultimate_strength": self.ultimate_strength,
            "shear_modulus": self.shear_modulus,
        }


class Section:
    """Cross-section property class for structural curve members.

    Represents the cross-section properties of structural curve members
    such as beams and columns.

    Attributes:
        id (str): Unique identifier for the section
        name (str): Name of the section
        section_type (str): Type of section (e.g., "rectangular", "I", "circular")
        area (float): Cross-sectional area in m²
        dimensions (Dict[str, float]): Dictionary of dimensions specific to the section type
    """

    def __init__(
        self,
        id: str,
        name: str,
        section_type: str,
        area: float,
        dimensions: Dict[str, float],
        allow_incomplete_dims: bool = False,
        approximations: Optional[List[str]] = None,
    ):
        """Initialize a Section with its properties.

        Args:
            id (str): Unique identifier for the section
            name (str): Name of the section
            section_type (str): Type of section (e.g., "rectangular", "I", "circular")
            area (float): Cross-sectional area in m²
            dimensions (Dict[str, float]): Dictionary of dimensions specific to the section type
            allow_incomplete_dims (bool): If True, allows incomplete dimensions (for testing)
            approximations (List[str]): Human-readable descriptions of any fidelity losses
                applied when mapping the original profile to this Section.

        Raises:
            ValueError: If required properties have invalid values
        """
        self.id = id
        self.name = name
        self.section_type = section_type.lower()
        self.area = area
        self.dimensions = dimensions
        self.allow_incomplete_dims = allow_incomplete_dims
        self.approximations: List[str] = list(approximations) if approximations else []
        #: Where the centroid lies from the member's reference curve, in m
        #: along its local y and z (94g.35). IFC puts the profile's origin on
        #: the curve, and an asymmetric profile's centroid is not there.
        self.centroid_offset: Tuple[float, float] = (0.0, 0.0)
        #: Distances from the centroid to the farthest fibre along the depth
        #: (local z) and across the width (local y), where the outline gives
        #: them; ``get_extreme_fibre_distances()`` goes by them first
        self.fibre_distances: Optional[Tuple[float, float]] = None
        #: How far the section is turned about the member's x from its local
        #: axes to its principal axes, in radians, right-handed: its first
        #: direction is the local z turned by it (94g.37). Zero for a section
        #: symmetric about either axis; an angle has one. Once turned
        #: (``turn_to_principal_axes()``) the second moments, shear areas and
        #: fibre distances are about the principal axes.
        self.principal_angle: float = 0.0
        #: ``∫ y z dA`` about the centroid in the member's local y and z, in
        #: m4; it stays so when the section is turned
        self.product_of_inertia: float = 0.0
        #: Symmetric about both its axes: an I is, unless it is an
        #: asymmetric I with flanges that differ (its dimensions are their
        #: means); lateral-torsional buckling is worked out only for these
        #: (``analysis/lateral_torsional.py``)
        self.doubly_symmetric: bool = self.section_type == "i"

        self._validate()
        self._calculate_properties()

    def _validate(self) -> None:
        """Validate section properties.

        Raises:
            ValueError: If section properties have invalid values
        """
        if not self.id:
            raise ValueError("Section ID cannot be empty")

        if not self.name:
            raise ValueError("Section name cannot be empty")

        if not self.section_type:
            raise ValueError("Section type cannot be empty")

        if self.area <= 0:
            raise ValueError(f"Area must be positive, got {self.area}")

        if not self.dimensions:
            raise ValueError("Dimensions dictionary cannot be empty")

        # Skip detailed dimension validation for testing
        if self.allow_incomplete_dims:
            return

        # Validate dimensions based on section_type
        if self.section_type == "rectangular":
            required_dims = ["width", "height"]
        elif self.section_type == "circular":
            required_dims = ["radius"]
        elif self.section_type == "i":
            required_dims = ["width", "height", "web_thickness", "flange_thickness"]
        elif self.section_type == "t":
            required_dims = ["width", "height", "web_thickness", "flange_thickness"]
        elif self.section_type == "l":
            required_dims = ["width", "height", "thickness"]
        elif self.section_type == "c":
            required_dims = ["width", "height", "web_thickness", "flange_thickness"]
        elif self.section_type == "hollow_rectangular":
            required_dims = ["outer_width", "outer_height", "thickness"]
        elif self.section_type == "hollow_circular":
            required_dims = ["outer_radius", "thickness"]
        else:
            required_dims = []

        for dim in required_dims:
            if dim not in self.dimensions:
                raise ValueError(
                    f"Required dimension '{dim}' missing for {self.section_type} section"
                )
            if self.dimensions[dim] <= 0:
                raise ValueError(
                    f"Dimension '{dim}' must be positive, got {self.dimensions[dim]}"
                )

    def _calculate_properties(self) -> None:
        """Calculate section properties based on section type and dimensions."""
        # Skip property calculation for incomplete test sections
        if self.allow_incomplete_dims:
            # Initialize basic properties with null values for testing
            self.moment_of_inertia_y = None
            self.moment_of_inertia_z = None
            self.torsional_constant = None
            self.warping_constant = None
            self.shear_area_y = None
            self.shear_area_z = None
            return

        # Normal calculation for complete sections
        if self.section_type == "rectangular":
            self._calculate_rectangular_properties()
        elif self.section_type == "circular":
            self._calculate_circular_properties()
        elif self.section_type == "i":
            self._calculate_i_properties()
        elif self.section_type == "t":
            self._calculate_t_properties()
        elif self.section_type == "l":
            self._calculate_l_properties()
        elif self.section_type == "c":
            self._calculate_c_properties()
        elif self.section_type == "hollow_rectangular":
            self._calculate_hollow_rectangular_properties()
        elif self.section_type == "hollow_circular":
            self._calculate_hollow_circular_properties()
        else:
            # For custom sections, only store the provided area
            self.moment_of_inertia_y = None
            self.moment_of_inertia_z = None
            self.torsional_constant = None
            self.warping_constant = None
            self.shear_area_y = None
            self.shear_area_z = None

    def _calculate_rectangular_properties(self) -> None:
        """Calculate properties for rectangular section."""
        b = self.dimensions["width"]
        h = self.dimensions["height"]

        # Calculate moments of inertia
        self.moment_of_inertia_y = (b * h**3) / 12  # About y-axis (strong axis)
        self.moment_of_inertia_z = (h * b**3) / 12  # About z-axis (weak axis)

        # Saint-Venant's torsion constant, from the half sides (Roark): within
        # 0.5 % for any proportion
        long_half, short_half = max(b, h) / 2, min(b, h) / 2
        self.torsional_constant = (long_half * short_half**3) * (
            16 / 3
            - 3.36
            * (short_half / long_half)
            * (1 - short_half**4 / (12 * long_half**4))
        )

        # Warping constant (not commonly used for rectangular sections)
        self.warping_constant = None

        # Shear areas
        self.shear_area_y = 5 / 6 * self.area  # Approximation for rectangular
        self.shear_area_z = 5 / 6 * self.area  # Approximation for rectangular

    def _calculate_circular_properties(self) -> None:
        """Calculate properties for circular section."""
        r = self.dimensions["radius"]

        # Calculate moments of inertia (same in both directions for circular)
        self.moment_of_inertia_y = (math.pi * r**4) / 4
        self.moment_of_inertia_z = self.moment_of_inertia_y

        # Calculate torsional constant (equals polar moment of inertia for circular)
        self.torsional_constant = (math.pi * r**4) / 2

        # Warping constant (zero for circular sections)
        self.warping_constant = 0

        # Shear areas
        self.shear_area_y = 0.9 * self.area  # Approximation for circular
        self.shear_area_z = 0.9 * self.area  # Approximation for circular

    @staticmethod
    def _inertia_of_rectangles(
        rectangles: List[Tuple[float, float, float, float]],
    ) -> Tuple[float, float, float]:
        """Return centroidal ``(Iy, Iz, Iyz)`` of a section built from rectangles.

        Each rectangle is ``(y_min, y_max, z_min, z_max)`` in the section plane,
        with y across the width (IFC profile X) and z up the depth (IFC profile
        Y). ``Iy`` is the second moment about the centroidal y axis (resists
        bending in the depth direction), ``Iz`` about the centroidal z axis, and
        ``Iyz`` the product of inertia. Exact for any union of non-overlapping
        axis-aligned rectangles.
        """
        area = sum((y1 - y0) * (z1 - z0) for y0, y1, z0, z1 in rectangles)
        cy = sum((y1 - y0) * (z1 - z0) * (y0 + y1) / 2 for y0, y1, z0, z1 in rectangles)
        cz = sum((y1 - y0) * (z1 - z0) * (z0 + z1) / 2 for y0, y1, z0, z1 in rectangles)
        cy, cz = cy / area, cz / area
        i_y = i_z = i_yz = 0.0
        for y0, y1, z0, z1 in rectangles:
            w, d = y1 - y0, z1 - z0
            dy, dz = (y0 + y1) / 2 - cy, (z0 + z1) / 2 - cz
            i_y += w * d**3 / 12 + w * d * dz**2
            i_z += d * w**3 / 12 + w * d * dy**2
            i_yz += w * d * dy * dz
        return i_y, i_z, i_yz

    def _calculate_i_properties(self) -> None:
        """Calculate properties for I-section."""
        b = self.dimensions["width"]
        h = self.dimensions["height"]
        tw = self.dimensions["web_thickness"]
        tf = self.dimensions["flange_thickness"]

        # Two flanges and a web, centred on the origin
        self.moment_of_inertia_y, self.moment_of_inertia_z, _ = (
            self._inertia_of_rectangles(
                [
                    (-b / 2, b / 2, h / 2 - tf, h / 2),
                    (-b / 2, b / 2, -h / 2, -h / 2 + tf),
                    (-tw / 2, tw / 2, -h / 2 + tf, h / 2 - tf),
                ]
            )
        )

        # Approximate torsional constant
        self.torsional_constant = (1 / 3) * (b * tf**3 * 2 + (h - 2 * tf) * tw**3)

        # Warping constant - complex calculation, simplified approximation
        self.warping_constant = (tf * b**3 * (h - tf) ** 2) / 24

        # Shear areas - approximate
        self.shear_area_y = h * tw  # Web area for y-direction
        self.shear_area_z = 2 * b * tf  # Flange area for z-direction

    def _calculate_t_properties(self) -> None:
        """Calculate properties for T-section."""
        b = self.dimensions["width"]
        h = self.dimensions["height"]
        tw = self.dimensions["web_thickness"]
        tf = self.dimensions["flange_thickness"]

        # Flange on top of a web
        self.moment_of_inertia_y, self.moment_of_inertia_z, _ = (
            self._inertia_of_rectangles(
                [
                    (-b / 2, b / 2, h - tf, h),
                    (-tw / 2, tw / 2, 0.0, h - tf),
                ]
            )
        )

        # Approximate torsional constant
        self.torsional_constant = (1 / 3) * (b * tf**3 + (h - tf) * tw**3)

        # Warping constant - simplified approximation
        self.warping_constant = (b**3 * tf * (h - tf) ** 2) / 12

        # Shear areas - approximate
        self.shear_area_y = tw * (h - tf)  # Web area for y-direction
        self.shear_area_z = b * tf  # Flange area for z-direction

    def _calculate_l_properties(self) -> None:
        """Calculate properties for L-section (angle)."""
        w = self.dimensions["width"]
        h = self.dimensions["height"]
        t = self.dimensions["thickness"]

        # Vertical leg plus the rest of the horizontal leg. The values are
        # about the geometric (leg-parallel) centroidal axes. The extractor
        # takes them from the outline instead and turns the section to its
        # principal axes (turn_to_principal_axes(), 94g.37).
        self.moment_of_inertia_y, self.moment_of_inertia_z, _ = (
            self._inertia_of_rectangles(
                [
                    (0.0, t, 0.0, h),
                    (t, w, 0.0, t),
                ]
            )
        )

        # Approximate torsional constant
        self.torsional_constant = (1 / 3) * t**3 * (w + h - t)

        # Warping constant - simplified approximation
        self.warping_constant = (t * (w**2 * h**2) * (w + h)) / 36

        # Shear areas - approximate
        self.shear_area_y = 2 / 3 * t * h  # Approximation
        self.shear_area_z = 2 / 3 * t * w  # Approximation

    def _calculate_c_properties(self) -> None:
        """Calculate properties for C-section (channel)."""
        b = self.dimensions["width"]
        h = self.dimensions["height"]
        tw = self.dimensions["web_thickness"]
        tf = self.dimensions["flange_thickness"]

        # Full-depth web with a flange at top and bottom
        self.moment_of_inertia_y, self.moment_of_inertia_z, _ = (
            self._inertia_of_rectangles(
                [
                    (0.0, tw, 0.0, h),
                    (tw, b, 0.0, tf),
                    (tw, b, h - tf, h),
                ]
            )
        )

        # Approximate torsional constant
        self.torsional_constant = (1 / 3) * (h * tw**3 + 2 * b * tf**3)

        # Warping constant - simplified approximation
        self.warping_constant = (h**2 * b**2 * tf) / 6

        # Shear areas - approximate
        self.shear_area_y = h * tw  # Web area for y-direction
        self.shear_area_z = 2 * b * tf  # Flange area for z-direction

    def _calculate_hollow_rectangular_properties(self) -> None:
        """Calculate properties for hollow rectangular section."""
        bo = self.dimensions["outer_width"]
        ho = self.dimensions["outer_height"]
        t = self.dimensions["thickness"]

        # Calculate inner dimensions
        bi = bo - 2 * t
        hi = ho - 2 * t

        # Check if dimensions are valid
        if bi <= 0 or hi <= 0:
            raise ValueError(
                "Thickness too large for hollow rectangular section dimensions"
            )

        # Calculate moments of inertia
        self.moment_of_inertia_y = (bo * ho**3) / 12 - (bi * hi**3) / 12
        self.moment_of_inertia_z = (ho * bo**3) / 12 - (hi * bi**3) / 12

        # Torsional constant of a thin-walled closed section (Bredt):
        # 4 Am^2 t / perimeter, on the wall's centre line
        self.torsional_constant = (
            2 * t * (bo - t) ** 2 * (ho - t) ** 2 / (bo + ho - 2 * t)
        )

        # Warping constant - simplified approximation
        self.warping_constant = None  # Complex calculation

        # Shear areas - approximate
        self.shear_area_y = 2 * (ho * t)  # Approximation
        self.shear_area_z = 2 * (bo * t)  # Approximation

    def _calculate_hollow_circular_properties(self) -> None:
        """Calculate properties for hollow circular section."""
        ro = self.dimensions["outer_radius"]
        t = self.dimensions["thickness"]

        # Calculate inner radius
        ri = ro - t

        # Check if dimensions are valid
        if ri <= 0:
            raise ValueError(
                "Thickness too large for hollow circular section dimensions"
            )

        # Calculate moments of inertia (same in both directions for circular)
        self.moment_of_inertia_y = (math.pi / 4) * (ro**4 - ri**4)
        self.moment_of_inertia_z = self.moment_of_inertia_y

        # Calculate torsional constant
        self.torsional_constant = (math.pi / 2) * (ro**4 - ri**4)

        # Warping constant (zero for circular sections)
        self.warping_constant = 0

        # Shear areas: Cowper's coefficient for a hollow circle at nu = 0.3,
        # which runs from 0.89 for a solid bar to 0.53 for a thin tube
        m2 = (ri / ro) ** 2
        coefficient = 7.8 * (1 + m2) ** 2 / (8.8 * (1 + m2) ** 2 + 23.6 * m2)
        self.shear_area_y = coefficient * self.area
        self.shear_area_z = coefficient * self.area

    def get_radius_of_gyration(self) -> Tuple[float, float]:
        """Calculate radii of gyration about principal axes.

        Returns:
            Tuple[float, float]: Radii of gyration (ry, rz) in m
        """
        if not hasattr(self, "moment_of_inertia_y") or not hasattr(
            self, "moment_of_inertia_z"
        ):
            return None, None

        if self.moment_of_inertia_y is None or self.moment_of_inertia_z is None:
            return None, None

        ry = math.sqrt(self.moment_of_inertia_y / self.area)
        rz = math.sqrt(self.moment_of_inertia_z / self.area)
        return ry, rz

    def get_section_modulus(self) -> Tuple[float, float]:
        """Calculate section moduli about principal axes.

        Returns:
            Tuple[float, float]: Section moduli (Wy, Wz) in m³
        """
        if not hasattr(self, "moment_of_inertia_y") or not hasattr(
            self, "moment_of_inertia_z"
        ):
            return None, None

        if self.moment_of_inertia_y is None or self.moment_of_inertia_z is None:
            return None, None

        # For simple sections, approximate using standard formulas
        if self.section_type == "rectangular":
            h = self.dimensions["height"]
            b = self.dimensions["width"]
            wy = self.moment_of_inertia_y / (h / 2)
            wz = self.moment_of_inertia_z / (b / 2)
        elif self.section_type == "circular":
            r = self.dimensions["radius"]
            wy = wz = self.moment_of_inertia_y / r
        else:
            # For complex sections, this is a simplification
            # A more accurate calculation would consider the distance to extreme fibers
            wy = None
            wz = None

        return wy, wz

    def is_turned_by(self, product_of_inertia: float) -> bool:
        """Whether a product of inertia turns this section's principal axes.

        One within rounding of the second moments (1e-9 of them) does not:
        a symmetric outline's is about 1e-16 of them, not zero.
        """
        i_y = self.moment_of_inertia_y
        i_z = self.moment_of_inertia_z
        if not i_y or not i_z:
            return False
        return abs(product_of_inertia) > 1e-9 * (i_y + i_z)

    def turn_to_principal_axes(self, outline: Sequence[Tuple[float, float]]) -> None:
        """Put the section on its principal axes, if they are not its local ones.

        A section with a product of inertia about the member's local y and z
        bends sideways under a load along either: an angle loaded along a leg
        moves across it too, and is less stiff than either leg-parallel
        second moment says. About its principal axes it bends as any other,
        so it is analysed about them (94g.37): ``principal_angle`` is set, the
        second moments become the principal ones, the shear areas are turned
        with them (their flexibilities as a tensor) and the fibre distances
        are taken again from the outline.

        It goes by ``product_of_inertia`` and does nothing when that is
        negligible or the section is already turned.

        Args:
            outline: The profile's outline, x along local y and y along local
                z, in m (``converters.profile_geometry``)
        """
        i_y = self.moment_of_inertia_y
        i_z = self.moment_of_inertia_z
        product = self.product_of_inertia
        if self.principal_angle or not self.is_turned_by(product):
            return
        angle, i_1, i_2 = principal_axes(i_y, i_z, product)
        cos, sin = math.cos(angle), math.sin(angle)
        self.principal_angle = angle
        self.moment_of_inertia_y = i_1
        self.moment_of_inertia_z = i_2
        if self.shear_area_y and self.shear_area_z:
            along_depth, across = 1.0 / self.shear_area_y, 1.0 / self.shear_area_z
            self.shear_area_y = 1.0 / (cos * cos * along_depth + sin * sin * across)
            self.shear_area_z = 1.0 / (sin * sin * along_depth + cos * cos * across)
        if outline:
            cx, cy = outline_properties(outline).centroid
            first, second = (-sin, cos), (cos, sin)
            self.fibre_distances = tuple(
                max(abs((x - cx) * u + (y - cy) * v) for x, y in outline)
                for u, v in (first, second)
            )

    def get_extreme_fibre_distances(self) -> Tuple[Optional[float], Optional[float]]:
        """Return distances from neutral axis to extreme fibres (y_max, z_max) in m.

        Used for utilisation ratio calculation: σ_max = |N|/A + |My|/Iy*y_max + |Mz|/Iz*z_max.
        Returns (None, None) when the section geometry is unknown.
        """
        if self.fibre_distances is not None:
            return self.fibre_distances
        d = self.dimensions
        t = self.section_type
        if t == "rectangular":
            return d["height"] / 2, d["width"] / 2
        elif t == "circular":
            r = d["radius"]
            return r, r
        elif t in ("i", "c"):
            return d["height"] / 2, d["width"] / 2
        elif t == "t":
            # Asymmetric — use larger of the two sides from centroid
            tf, h = d["flange_thickness"], d["height"]
            tw = d["web_thickness"]
            b = d["width"]
            Af = b * tf
            Aw = tw * (h - tf)
            y_centroid = (Af * (h - tf / 2) + Aw * (h - tf) / 2) / (Af + Aw)
            return max(y_centroid, h - y_centroid), b / 2
        elif t == "l":
            return d["height"] / 2, d["width"] / 2
        elif t in ("pipe", "hollow_circular"):
            r = d.get("outer_radius", d.get("radius", None))
            if r is None:
                return None, None
            return r, r
        elif t in ("box", "hollow_rectangular"):
            ho = d.get("height", d.get("outer_height", None))
            wo = d.get("width", d.get("outer_width", None))
            if ho is None or wo is None:
                return None, None
            return ho / 2, wo / 2
        return None, None

    def get_depths(self) -> Tuple[Optional[float], Optional[float]]:
        """Overall size of the section along the member's local y and z, in m.

        The profile's depth (``height``) lies along local z and its width
        along local y. None where the section type has no such dimensions.
        """
        d = self.dimensions
        t = self.section_type
        if t in ("circular",):
            return 2 * d["radius"], 2 * d["radius"]
        if t in ("pipe", "hollow_circular"):
            r = d.get("outer_radius", d.get("radius"))
            return (2 * r, 2 * r) if r else (None, None)
        if t in ("box", "hollow_rectangular"):
            return (
                d.get("width", d.get("outer_width")),
                d.get("height", d.get("outer_height")),
            )
        if t in ("rectangular", "i", "t", "l", "c"):
            return d.get("width"), d.get("height")
        return None, None

    @classmethod
    def create_rectangular_section(
        cls, id: str, name: str, width: float, height: float
    ) -> "Section":
        """Create a rectangular section.

        Args:
            id (str): Unique identifier for the section
            name (str): Name of the section
            width (float): Width of the section in m
            height (float): Height of the section in m

        Returns:
            Section: A Section object with rectangular properties
        """
        area = width * height
        dimensions = {"width": width, "height": height}
        return cls(id, name, "rectangular", area, dimensions)

    @classmethod
    def create_circular_section(cls, id: str, name: str, radius: float) -> "Section":
        """Create a circular section.

        Args:
            id (str): Unique identifier for the section
            name (str): Name of the section
            radius (float): Radius of the section in m

        Returns:
            Section: A Section object with circular properties
        """
        area = math.pi * radius**2
        dimensions = {"radius": radius}
        return cls(id, name, "circular", area, dimensions)

    @classmethod
    def create_i_section(
        cls,
        id: str,
        name: str,
        width: float,
        height: float,
        web_thickness: float,
        flange_thickness: float,
    ) -> "Section":
        """Create an I-section.

        Args:
            id (str): Unique identifier for the section
            name (str): Name of the section
            width (float): Width of the section in m
            height (float): Height of the section in m
            web_thickness (float): Thickness of the web in m
            flange_thickness (float): Thickness of the flanges in m

        Returns:
            Section: A Section object with I-section properties
        """
        # Calculate area: 2 flanges + 1 web
        flange_area = width * flange_thickness * 2
        web_area = web_thickness * (height - 2 * flange_thickness)
        area = flange_area + web_area

        dimensions = {
            "width": width,
            "height": height,
            "web_thickness": web_thickness,
            "flange_thickness": flange_thickness,
        }

        return cls(id, name, "i", area, dimensions)

    @classmethod
    def create_t_section(
        cls,
        id: str,
        name: str,
        width: float,
        height: float,
        web_thickness: float,
        flange_thickness: float,
    ) -> "Section":
        """Create a T-section.

        Args:
            id (str): Unique identifier for the section
            name (str): Name of the section
            width (float): Width of the section in m
            height (float): Height of the section in m
            web_thickness (float): Thickness of the web in m
            flange_thickness (float): Thickness of the flange in m

        Returns:
            Section: A Section object with T-section properties
        """
        # Calculate area: 1 flange + 1 web
        flange_area = width * flange_thickness
        web_area = web_thickness * (height - flange_thickness)
        area = flange_area + web_area

        dimensions = {
            "width": width,
            "height": height,
            "web_thickness": web_thickness,
            "flange_thickness": flange_thickness,
        }

        return cls(id, name, "t", area, dimensions)

    @classmethod
    def create_hollow_rectangular_section(
        cls,
        id: str,
        name: str,
        outer_width: float,
        outer_height: float,
        thickness: float,
    ) -> "Section":
        """Create a hollow rectangular section.

        Args:
            id (str): Unique identifier for the section
            name (str): Name of the section
            outer_width (float): Outer width of the section in m
            outer_height (float): Outer height of the section in m
            thickness (float): Wall thickness in m

        Returns:
            Section: A Section object with hollow rectangular properties
        """
        # Calculate inner dimensions
        inner_width = outer_width - 2 * thickness
        inner_height = outer_height - 2 * thickness

        if inner_width <= 0 or inner_height <= 0:
            raise ValueError("Thickness too large for given dimensions")

        # Calculate area
        area = outer_width * outer_height - inner_width * inner_height

        dimensions = {
            "outer_width": outer_width,
            "outer_height": outer_height,
            "thickness": thickness,
        }

        return cls(id, name, "hollow_rectangular", area, dimensions)

    @classmethod
    def create_hollow_circular_section(
        cls, id: str, name: str, outer_radius: float, thickness: float
    ) -> "Section":
        """Create a hollow circular section.

        Args:
            id (str): Unique identifier for the section
            name (str): Name of the section
            outer_radius (float): Outer radius of the section in m
            thickness (float): Wall thickness in m

        Returns:
            Section: A Section object with hollow circular properties
        """
        # Calculate inner radius
        inner_radius = outer_radius - thickness

        if inner_radius <= 0:
            raise ValueError("Thickness too large for given radius")

        # Calculate area
        area = math.pi * (outer_radius**2 - inner_radius**2)

        dimensions = {
            "outer_radius": outer_radius,
            "thickness": thickness,
        }

        return cls(id, name, "hollow_circular", area, dimensions)

    def as_dict(self) -> Dict[str, Union[str, float, Dict[str, float], None]]:
        """Return section properties as a dictionary.

        Returns:
            Dict[str, Union[str, float, Dict[str, float], None]]: Dictionary of section properties
        """
        result = {
            "id": self.id,
            "name": self.name,
            "section_type": self.section_type,
            "area": self.area,
            "dimensions": self.dimensions,
        }

        # Add calculated properties if they exist
        if hasattr(self, "moment_of_inertia_y"):
            result["moment_of_inertia_y"] = self.moment_of_inertia_y

        if hasattr(self, "moment_of_inertia_z"):
            result["moment_of_inertia_z"] = self.moment_of_inertia_z

        if hasattr(self, "torsional_constant"):
            result["torsional_constant"] = self.torsional_constant

        if hasattr(self, "warping_constant") and self.warping_constant is not None:
            result["warping_constant"] = self.warping_constant

        if hasattr(self, "shear_area_y") and self.shear_area_y is not None:
            result["shear_area_y"] = self.shear_area_y

        if hasattr(self, "shear_area_z") and self.shear_area_z is not None:
            result["shear_area_z"] = self.shear_area_z

        return result


class Thickness:
    """Thickness property class for structural surface members.

    Represents the thickness properties of structural surface members
    such as walls, slabs, and shells.

    Attributes:
        id (str): Unique identifier for the thickness property
        name (str): Name of the thickness property
        value (float): Nominal thickness value in m
        is_variable (bool): Whether the thickness is variable across the surface
        min_value (Optional[float]): Minimum thickness value for variable thickness
        max_value (Optional[float]): Maximum thickness value for variable thickness
    """

    def __init__(
        self,
        id: str,
        name: str,
        value: float,
        is_variable: bool = False,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
    ):
        """Initialize a Thickness with its properties.

        Args:
            id (str): Unique identifier for the thickness property
            name (str): Name of the thickness property
            value (float): Nominal thickness value in m
            is_variable (bool, optional): Whether the thickness is variable across the surface.
                Defaults to False.
            min_value (Optional[float], optional): Minimum thickness value for variable thickness.
                Defaults to None.
            max_value (Optional[float], optional): Maximum thickness value for variable thickness.
                Defaults to None.

        Raises:
            ValueError: If required properties have invalid values
        """
        self.id = id
        self.name = name
        self.value = value
        self.is_variable = is_variable
        self.min_value = min_value
        self.max_value = max_value

        self._validate()

    def _validate(self) -> None:
        """Validate thickness properties.

        Raises:
            ValueError: If thickness properties have invalid values
        """
        if not self.id:
            raise ValueError("Thickness ID cannot be empty")

        if not self.name:
            raise ValueError("Thickness name cannot be empty")

        if self.value <= 0:
            raise ValueError(f"Thickness value must be positive, got {self.value}")

        if self.is_variable:
            if self.min_value is None or self.max_value is None:
                raise ValueError(
                    "Min and max values must be provided for variable thickness"
                )
            if self.min_value <= 0:
                raise ValueError(
                    f"Minimum thickness value must be positive, got {self.min_value}"
                )
            if self.max_value <= 0:
                raise ValueError(
                    f"Maximum thickness value must be positive, got {self.max_value}"
                )
            if self.min_value > self.max_value:
                raise ValueError(
                    f"Minimum thickness ({self.min_value}) cannot be greater than "
                    f"maximum thickness ({self.max_value})"
                )
            if not self.min_value <= self.value <= self.max_value:
                raise ValueError(
                    f"Nominal thickness ({self.value}) must be between "
                    f"minimum ({self.min_value}) and maximum ({self.max_value})"
                )

    def get_average_value(self) -> float:
        """Get the average thickness value.

        Returns:
            float: Average thickness value in m. For constant thickness, returns the nominal value.
                For variable thickness, returns the average of min and max values.
        """
        if not self.is_variable:
            return self.value
        return (self.min_value + self.max_value) / 2

    def as_dict(self) -> Dict[str, Union[str, float, bool, None]]:
        """Return thickness properties as a dictionary.

        Returns:
            Dict[str, Union[str, float, bool, None]]: Dictionary of thickness properties
        """
        return {
            "id": self.id,
            "name": self.name,
            "value": self.value,
            "is_variable": self.is_variable,
            "min_value": self.min_value,
            "max_value": self.max_value,
        }
