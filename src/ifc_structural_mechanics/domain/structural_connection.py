"""
Structural connection classes for the IFC structural analysis extension.

This module provides classes for representing different types of structural connections
in the domain model. These connections define how structural members are connected
to each other.
"""

import logging
from typing import Dict, List, Optional

from ifc_structural_mechanics.domain.base_entity import DomainEntity


class StructuralConnection(DomainEntity):
    """Base class for structural connections between members with stiffness support."""

    def __init__(self, id: str, connection_type: str, ifc_guid: Optional[str] = None):
        """
        Initialize a structural connection.

        Args:
            id: Unique identifier for the connection
            connection_type: "point" or "rigid" (``analyze_connection_type()``)
            ifc_guid: IFC GlobalId for traceability to source model
        """
        # Initialize instance variables first
        self.connected_members: List[str] = []  # List of member IDs
        self.stiffness_properties: Optional[Dict[str, float]] = None

        # NEW: Traceability fields for error propagation
        self.ifc_guid: Optional[str] = ifc_guid
        self.mesh_entity_ids: List[str] = []
        self.analysis_element_ids: List[int] = []

        # Per-member rotational end-releases read from
        # IfcRelConnectsStructuralMember.AppliedCondition.
        # Maps member IFC GlobalId → list of released DOF numbers (4, 5, or 6),
        # numbered in the axes held in release_axes_by_member.
        # Empty dict means no releases (fully rigid connection).
        self.released_dofs_by_member: Dict[str, List[int]] = {}
        # Axes each member's release is expressed in: member IFC GlobalId →
        # three unit vectors (local x, y, z), or None for the global axes.
        self.release_axes_by_member: Dict[str, Optional[List[List[float]]]] = {}
        # Translations a member is free in at a support of it alone (1, 2, 3),
        # in the same axes: the support does not hold them.
        self.released_translations_by_member: Dict[str, List[int]] = {}

        # Axes the support condition (stiffness_properties) is expressed in:
        # three unit vectors, local x, y and z, in global coordinates. None
        # means the global axes. IFC gives a line support in the axes of its
        # edge (x along it), so "drx" there is rotation about the edge.
        self.local_axes: Optional[List[List[float]]] = None

        # Then call parent constructor - bypass validation until members are connected
        super().__init__(
            id=id, entity_type=connection_type, allow_validation_bypass=True
        )

    def connect_member(self, member_id: str) -> None:
        """
        Connect a member to this connection.

        Args:
            member_id: ID of the member to connect
        """
        if member_id not in self.connected_members:
            self.connected_members.append(member_id)

    def disconnect_member(self, member_id: str) -> None:
        """
        Disconnect a member from this connection.

        Args:
            member_id: ID of the member to disconnect
        """
        if member_id in self.connected_members:
            self.connected_members.remove(member_id)

    def set_stiffness_properties(self, stiffness: Dict[str, float]) -> None:
        """
        Set connection stiffness properties.

        Args:
            stiffness: Dictionary of stiffness values in SI units
        """
        self.stiffness_properties = stiffness.copy() if stiffness else None

    def get_stiffness_properties(self) -> Optional[Dict[str, float]]:
        """
        Get connection stiffness properties.

        Returns:
            Dictionary of stiffness values in SI units, or None if not set
        """
        return self.stiffness_properties.copy() if self.stiffness_properties else None

    def has_stiffness_properties(self) -> bool:
        """
        Check if connection has stiffness properties.

        Returns:
            True if stiffness properties are defined, False otherwise
        """
        return (
            self.stiffness_properties is not None and len(self.stiffness_properties) > 0
        )

    def validate(self) -> bool:
        """
        Validate the connection with enhanced debugging.

        Returns:
            True if the connection is valid, False otherwise
        """
        logger = logging.getLogger(__name__)

        # Raises ValueError on a connection with no position or members
        base_valid = bool(super().validate())

        # STIFFNESS VALIDATION with detailed debugging
        stiffness_valid = True
        if self.stiffness_properties:
            logger.debug(
                f"Connection {self.id}: Validating stiffness properties: {self.stiffness_properties}"
            )

            for key, value in self.stiffness_properties.items():
                logger.debug(
                    f"Connection {self.id}: Checking stiffness {key}={value} (type: {type(value)})"
                )

                # Check if value is a number
                if not isinstance(value, (int, float)):
                    logger.error(
                        f"Connection {self.id}: Stiffness {key} is not numeric: {value} (type: {type(value)})"
                    )
                    stiffness_valid = False
                    break

                # Check for special float values
                if isinstance(value, float):
                    import math

                    if math.isnan(value):
                        logger.error(f"Connection {self.id}: Stiffness {key} is NaN")
                        stiffness_valid = False
                        break
                    if math.isinf(value):
                        logger.error(
                            f"Connection {self.id}: Stiffness {key} is infinite"
                        )
                        stiffness_valid = False
                        break

                # Check reasonable range
                if not (-1e20 <= value <= 1e20):
                    logger.error(
                        f"Connection {self.id}: Stiffness {key} out of range: {value}"
                    )
                    stiffness_valid = False
                    break

            logger.debug(
                f"Connection {self.id}: Stiffness validation result: {stiffness_valid}"
            )
        else:
            logger.debug(f"Connection {self.id}: No stiffness properties to validate")

        # OVERALL RESULT
        overall_valid = base_valid and stiffness_valid
        logger.debug(
            f"Connection {self.id}: Overall validation - base={base_valid}, stiffness={stiffness_valid}, result={overall_valid}"
        )

        if not overall_valid:
            logger.error(f"Connection {self.id}: VALIDATION FAILED")
            logger.error(f"  - Base valid: {base_valid}")
            logger.error(f"  - Stiffness valid: {stiffness_valid}")
            if self.stiffness_properties:
                logger.error(f"  - Stiffness data: {self.stiffness_properties}")

        return overall_valid


class PointConnection(StructuralConnection):
    """A point connection between structural members."""

    def __init__(self, id: str, position: List[float], ifc_guid: Optional[str] = None):
        self.position = position
        super().__init__(id, "point", ifc_guid)

    def validate(self) -> bool:
        base_valid = super().validate()
        position_valid = (
            isinstance(self.position, list)
            and len(self.position) == 3
            and all(isinstance(p, (int, float)) for p in self.position)
        )
        return base_valid and position_valid


class RigidConnection(StructuralConnection):
    """A rigid connection between structural members."""

    def __init__(
        self,
        id: str,
        position: Optional[List[float]] = None,
        ifc_guid: Optional[str] = None,
    ):
        self.position = position
        super().__init__(id, "rigid", ifc_guid)

    def validate(self) -> bool:
        base_valid = super().validate()
        position_valid = True

        if self.position is not None:
            position_valid = (
                isinstance(self.position, list)
                and len(self.position) == 3
                and all(isinstance(p, (int, float)) for p in self.position)
            )

        return base_valid and position_valid


def create_connection(
    connection_id: str,
    position: List[float],
    stiffness: Optional[Dict[str, float]],
    connection_type: str,
    ifc_guid: Optional[str] = None,
) -> StructuralConnection:
    """A connection of the type ``analyze_connection_type()`` gives.

    Args:
        connection_id: Its id.
        position: Its position, or the middle of its edge or face.
        stiffness: Its support condition in SI units, None for a joint.
        connection_type: "rigid" for a curve or surface connection, else "point".
        ifc_guid: The GlobalId it comes from.
    """
    if not isinstance(position, (list, tuple)) or len(position) != 3:
        raise ValueError(f"Connection {connection_id} has no position")
    position = [float(p) for p in position]
    if connection_type == "rigid":
        conn: StructuralConnection = RigidConnection(connection_id, position, ifc_guid)
    else:
        conn = PointConnection(connection_id, position, ifc_guid)
    if stiffness:
        conn.set_stiffness_properties(stiffness)
    return conn
