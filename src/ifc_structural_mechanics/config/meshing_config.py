from typing import Any, Dict, List

from .base_config import BaseConfig


class MeshingConfig(BaseConfig):
    """How to mesh: element sizes, local sizes and element order."""

    ELEMENT_TYPES = {
        "curve_members": [
            "1D_linear",  # 2-node linear element
            "1D_quadratic",  # 3-node quadratic element
        ],
        "surface_members": [
            "2D_linear_triangle",  # 3-node linear triangle
            "2D_linear_quadrilateral",  # 4-node linear quadrilateral
            "2D_quadratic_triangle",  # 6-node quadratic triangle
            "2D_quadratic_quadrilateral",  # 8-node quadratic quadrilateral
        ],
    }

    def _get_default_config(self) -> Dict[str, Any]:
        return {
            "global_settings": {
                "default_element_size": 0.1,  # metres
                "max_element_size": 1.0,
                "min_element_size": 0.01,
            },
            "member_types": {
                "curve_members": {"element_type": "1D_quadratic", "element_size": 0.1},
                "surface_members": {
                    "element_type": "2D_quadratic_triangle",
                    "element_size": 0.1,
                },
            },
        }

    def get_element_size(self, member_type: str) -> float:
        """
        Get the element size for a specific member type.

        Args:
            member_type (str): Type of structural member.

        Returns:
            float: Recommended element size.

        Raises:
            ValueError: If the member type is not configured.
        """
        if member_type not in self._config["member_types"]:
            raise ValueError(f"No configuration found for member type: {member_type}")

        return self._config["member_types"][member_type]["element_size"]

    def get_default_element_size(self) -> float:
        """
        Get the global default element size.

        Returns:
            float: The size for mesh points that belong to no member.
        """
        return float(self._config["global_settings"]["default_element_size"])

    def get_element_type(self, member_type: str) -> str:
        """
        Get the element type for a specific member type.

        Args:
            member_type (str): Type of structural member.

        Returns:
            str: Recommended element type.

        Raises:
            ValueError: If the member type is not configured.
        """
        if member_type not in self._config["member_types"]:
            raise ValueError(f"No configuration found for member type: {member_type}")

        return self._config["member_types"][member_type]["element_type"]

    def get_element_order(self) -> int:
        """
        Get the polynomial order Gmsh should mesh with.

        Gmsh has one element order for the whole mesh, so the mesh is second
        order as soon as either member type asks for a quadratic element.
        Linear shells (S3) are far too stiff in bending on a practical mesh,
        which is why quadratic is the default.

        Returns:
            int: 2 if any member type uses a quadratic element, otherwise 1.
        """
        for member_config in self._config["member_types"].values():
            if "quadratic" in str(member_config.get("element_type", "")):
                return 2
        return 1

    def set_element_order(self, order: int) -> None:
        """
        Use linear (1) or quadratic (2) elements for every member type.

        Args:
            order (int): 1 for B31 beams and S3 shells, 2 for B32R and S6.

        Raises:
            ValueError: If order is neither 1 nor 2.
        """
        if order not in (1, 2):
            raise ValueError(f"element order must be 1 or 2, got {order}")
        kind = "quadratic" if order == 2 else "linear"
        self.set_element_type("curve_members", f"1D_{kind}")
        self.set_element_type("surface_members", f"2D_{kind}_triangle")

    def set_element_size(self, member_type: str, element_size: float):
        """
        Set the element size for one member type (the analysis sets both
        alike, by ``set_default_mesh_size``).

        Args:
            member_type (str): Type of structural member.
            element_size (float): Desired element size.

        Raises:
            ValueError: If the member type is not configured or size is invalid.
        """
        if member_type not in self._config["member_types"]:
            raise ValueError(f"No configuration found for member type: {member_type}")

        # Validate element size against global settings
        global_settings = self._config["global_settings"]
        min_size = global_settings["min_element_size"]
        max_size = global_settings["max_element_size"]

        if not (min_size <= element_size <= max_size):
            raise ValueError(
                f"Invalid element size. " f"Must be between {min_size} and {max_size}"
            )

        # Update element size
        self._config["member_types"][member_type]["element_size"] = element_size

    def set_element_type(self, member_type: str, element_type: str):
        """
        Set the element type for a specific member type.

        Args:
            member_type (str): Type of structural member.
            element_type (str): Desired element type.

        Raises:
            ValueError: If the member type or element type is invalid.
        """
        if member_type not in self._config["member_types"]:
            raise ValueError(f"No configuration found for member type: {member_type}")

        # Validate element type
        valid_types = self.ELEMENT_TYPES.get(member_type, [])
        if element_type not in valid_types:
            raise ValueError(
                f"Invalid element type for {member_type}: {element_type}. "
                f"Valid types: {valid_types}"
            )

        # Update element type
        self._config["member_types"][member_type]["element_type"] = element_type

    def set_local_element_size(
        self, ifc_guid: str, element_size: float, from_file: bool = False
    ) -> None:
        """Ask for a finer mesh at one member or connection.

        The element size is ``element_size`` on the member or connection with
        the GlobalId ``ifc_guid``, and grows from there to the size around it.
        ``min_element_size`` is lowered to it if need be, as Gmsh would
        otherwise make no element smaller than that.

        Args:
            ifc_guid: The GlobalId of a structural member or connection of the
                analysis model.
            element_size: Element size there, in metres. Must be positive.
            from_file: Whether the file gave it (``BBIM_Meshing``) rather
                than the user: one that would change nothing is then left
                out with a warning, not refused.

        Raises:
            ValueError: If ``element_size`` is not positive.
        """
        if not element_size > 0:
            raise ValueError(
                f"The mesh size at {ifc_guid} must be positive, got {element_size}"
            )
        self._config.setdefault("local_sizes", {})[ifc_guid] = float(element_size)
        from_files = self._config.setdefault("local_sizes_from_file", [])
        if from_file and ifc_guid not in from_files:
            from_files.append(ifc_guid)
        elif not from_file and ifc_guid in from_files:
            from_files.remove(ifc_guid)
        settings = self._config["global_settings"]
        settings["min_element_size"] = min(
            settings["min_element_size"], float(element_size)
        )

    def get_local_element_sizes(self) -> Dict[str, float]:
        """The local element sizes asked for, by GlobalId (a copy)."""
        return dict(self._config.get("local_sizes", {}))

    def get_local_sizes_from_file(self) -> List[str]:
        """The GlobalIds whose local size the file gave (a copy)."""
        return list(self._config.get("local_sizes_from_file", []))

    def get_min_element_size(self) -> float:
        """
        Get the minimum element size allowed for meshing.

        Returns:
            float: Minimum element size.
        """
        return self._config["global_settings"]["min_element_size"]

    def get_max_element_size(self) -> float:
        """
        Get the maximum element size allowed for meshing.

        Returns:
            float: Maximum element size.
        """
        return self._config["global_settings"]["max_element_size"]

    def set_default_mesh_size(self, mesh_size: float) -> None:
        """Set the default element size for all member types.

        Updates global_settings.default_element_size, max_element_size (if the
        new size exceeds the current maximum), and element_size for every
        member type. A finer mesh at a member is a local size
        (``set_local_element_size``), which lowers the minimum.

        Args:
            mesh_size: Target element size in metres.  Must be positive.

        Raises:
            ValueError: If mesh_size is not positive, or below the minimum.
        """
        if mesh_size <= 0:
            raise ValueError(f"mesh_size must be positive, got {mesh_size}")
        gs = self._config["global_settings"]
        if mesh_size < gs["min_element_size"]:
            raise ValueError(
                f"mesh_size must be at least {gs['min_element_size']} m, "
                f"got {mesh_size}"
            )
        gs["default_element_size"] = mesh_size
        if mesh_size > gs["max_element_size"]:
            gs["max_element_size"] = mesh_size
        for member_type in self._config["member_types"]:
            self._config["member_types"][member_type]["element_size"] = mesh_size
