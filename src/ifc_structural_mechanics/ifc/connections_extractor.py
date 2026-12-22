"""
Structural connection extractor for IFC structural analysis models.

This module contains the ConnectionsExtractor class which is responsible for
extracting structural connections from IFC files and converting them into
domain model objects.
"""

import logging
from typing import Dict, List, Optional, Set, Tuple, Union

import ifcopenshell
import numpy as np

from ..analysis.boundary_condition_handling import _RIGID_STIFFNESS_THRESHOLD
from ..domain.structural_connection import (
    StructuralConnection,
    create_connection,
)
from ..utils.error_handling import ModelExtractionError
from ..utils.messages import warning
from .entity_identifier import (
    get_connection_input,  # Integration with get_connection_input function
)
from .entity_identifier import (
    analyze_connection_type,
    edge_without_length,
    face_loops,
    find_connected_elements,
    get_coordinate,
    get_item_transformation,
    get_representation,
    implied_face_axes,
    is_load_transfer_surface,
    missing_edge_message,
    transform_vectors,
    unchained_edge_loops,
)

# Updated imports to use existing domain model
from .reading import open_ifc


def _alike_in_every_direction(stiffness: Optional[dict]) -> bool:
    """Whether a condition holds the same in every direction, so its axes do
    not matter: dx, dy and dz alike, and drx, dry and drz alike."""
    stiffness = stiffness or {}
    for keys in (("dx", "dy", "dz"), ("drx", "dry", "drz")):
        values = [float(stiffness.get(key, 0.0) or 0.0) for key in keys]
        if max(values) - min(values) > 1e-9 * max(1.0, max(values)):
            return False
    return True


class ConnectionsExtractor:
    """
    Extracts structural connections from IFC models with stiffness properties.
    """

    def __init__(
        self,
        ifc_file: Union[str, ifcopenshell.file],
        unit_scales: Optional[Dict[str, float]] = None,
    ):
        """
        Initialize a ConnectionsExtractor.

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
        self.force_scale = self.unit_scales.get("FORCEUNIT", 1.0)

        # Warnings for the results (``utils.messages.warning``)
        self.warnings: List[Dict] = []
        self._faces_without_surface: List[str] = []
        self._curves_without_axis: List[str] = []
        self._unchained_faces: List[str] = []
        self._idle_connections: List[str] = []
        # Stiffness units that depend on the length unit and that the file
        # does not declare, with the connections read in them (94g.32)
        self.undeclared_units: Dict[str, List[str]] = {}

    def _note_undeclared_units(self, ifc_connection, units: Set[str]) -> None:
        """Note a connection whose stiffness is in a unit the file does not declare."""
        for unit in sorted(units):
            found = self.undeclared_units.setdefault(unit, [])
            if ifc_connection.GlobalId not in found:
                found.append(ifc_connection.GlobalId)

    def extract_connection(self, ifc_connection) -> Optional[StructuralConnection]:
        """The domain connection of an IFC connection, None if it does nothing.

        A surface connection with no AppliedCondition joined to one member or
        none supports nothing and joins nothing: RFEM writes one for every
        surface member. It is left out, with ``W-SUP-009``, as the structure
        is the same without it.

        Raises:
            ModelExtractionError: As ``_create_domain_connection``.
        """
        if self._joins_nothing(ifc_connection):
            self._note_idle_connection(ifc_connection.GlobalId)
            return None
        if self._only_bears_load_transfer(ifc_connection):
            return None
        return self._create_domain_connection(ifc_connection)

    @staticmethod
    def _only_bears_load_transfer(ifc_connection) -> bool:
        """Whether a connection only says where load-transfer surfaces bear.

        A connection joined to a load-transfer surface, with no
        AppliedCondition and fewer than two other members, joins and supports
        nothing in the meshed model: what it says, which edge of the surface
        takes load, is read by ``ifc/load_transfer.py``.
        """
        if ifc_connection.AppliedCondition:
            return False
        joined = [
            rel.RelatingStructuralMember
            for rel in getattr(ifc_connection, "ConnectsStructuralMembers", None) or []
            if rel.RelatingStructuralMember is not None
        ]
        panels = [m for m in joined if is_load_transfer_surface(m)]
        return bool(panels) and len(set(joined) - set(panels)) < 2

    @staticmethod
    def _joined_members(ifc_connection) -> List[str]:
        """The GlobalIds of the members a connection joins, less load-transfer
        surfaces: they are not meshed, and what their joins say is read by
        ``ifc/load_transfer.py``."""
        panels = {
            rel.RelatingStructuralMember.GlobalId
            for rel in getattr(ifc_connection, "ConnectsStructuralMembers", None) or []
            if is_load_transfer_surface(rel.RelatingStructuralMember)
        }
        return [m for m in find_connected_elements(ifc_connection) if m not in panels]

    @staticmethod
    def _joins_nothing(ifc_connection) -> bool:
        """Whether a connection is a surface one that supports and joins nothing."""
        if not ifc_connection.is_a("IfcStructuralSurfaceConnection"):
            return False
        if ifc_connection.AppliedCondition:
            return False
        members = {
            rel.RelatingStructuralMember
            for rel in getattr(ifc_connection, "ConnectsStructuralMembers", None) or []
        }
        return len(members) < 2

    def _note_idle_connection(self, connection_id: str) -> None:
        """One W-SUP-009 for every connection left out as doing nothing."""
        found = self._idle_connections
        if connection_id not in found:
            found.append(connection_id)
        self.warnings = [w for w in self.warnings if w["code"] != "W-SUP-009"]
        self.warnings.append(
            warning(
                "W-SUP-009",
                f"{len(found)} surface connection(s) have no AppliedCondition "
                f"and are joined to one member or none ({', '.join(found[:3])}"
                f"{', ...' if len(found) > 3 else ''}); they support and join "
                "nothing, and are left out.",
                ifc_guids=found,
            )
        )

    def _create_domain_connection(self, ifc_connection) -> StructuralConnection:
        """
        Create a domain connection object from an IFC connection entity.

        Args:
            ifc_connection: IFC connection entity

        Returns:
            Domain connection object with stiffness properties

        Raises:
            ModelExtractionError: If the connection cannot be read or is of a
                kind the analysis does not support. A connection is never left
                out: the structure would be a different one.
        """
        connection_id = getattr(ifc_connection, "GlobalId", None) or "?"
        try:
            return self._build_domain_connection(ifc_connection)
        except ModelExtractionError as error:
            raise ModelExtractionError(
                f"Connection {connection_id} cannot be analysed. {error.message}",
                code=error.code,
                ifc_guids=[connection_id, *error.ifc_guids],
            ) from error
        except Exception as error:
            raise ModelExtractionError(
                f"Connection {connection_id} cannot be read from the IFC file: "
                f"{type(error).__name__}: {error}",
                code="E-IFC-005",
                ifc_guids=[connection_id],
            ) from error

    def _build_domain_connection(self, ifc_connection) -> StructuralConnection:
        """Create the domain connection; see ``_create_domain_connection``."""
        if not (
            ifc_connection.is_a("IfcStructuralPointConnection")
            or ifc_connection.is_a("IfcStructuralCurveConnection")
            or ifc_connection.is_a("IfcStructuralSurfaceConnection")
        ):
            raise ModelExtractionError(
                f"It is an {ifc_connection.is_a()}; only point, curve and "
                "surface connections are supported.",
                code="E-SUP-006",
            )
        if ifc_connection.is_a("IfcStructuralSurfaceConnection"):
            return self._build_surface_connection(ifc_connection)

        # Extract basic connection information
        connection_id = ifc_connection.GlobalId
        connection_type = analyze_connection_type(ifc_connection)

        # Extract geometry and position
        position = self._extract_position(ifc_connection)

        # Extract stiffness properties using get_connection_input
        undeclared: Set[str] = set()
        stiffness_props = get_connection_input(
            ifc_connection,
            self._determine_geometry_type(ifc_connection),
            self.length_scale,
            self.force_scale,
            self.unit_scales,
            undeclared,
        )
        self._note_undeclared_units(ifc_connection, undeclared)

        # CREATE CONNECTION WITHOUT VALIDATION
        connection = None
        # Extract IFC GUID for traceability
        ifc_guid = (
            ifc_connection.GlobalId if hasattr(ifc_connection, "GlobalId") else None
        )

        if ifc_connection.is_a("IfcStructuralPointConnection"):
            connection = create_connection(
                connection_id, position, stiffness_props, connection_type, ifc_guid
            )

        elif ifc_connection.is_a("IfcStructuralCurveConnection"):
            # Handle curve connections
            representation = get_representation(ifc_connection, "Edge")
            if representation:
                geometry = self._extract_geometry(representation)
                geometry = self._apply_transformations(geometry, ifc_connection)

                if not (
                    isinstance(geometry, list)
                    and len(geometry) >= 2
                    and all(isinstance(g, list) for g in geometry)
                ):
                    raise ModelExtractionError(
                        "The ends of its edge cannot be read.", code="E-SUP-005"
                    )
                no_length = edge_without_length(geometry[0], geometry[1], "connection")
                if no_length:
                    raise ModelExtractionError(no_length, code="E-SUP-005")
                midpoint = [(geometry[0][i] + geometry[1][i]) / 2 for i in range(3)]

                connection = create_connection(
                    connection_id,
                    midpoint,
                    stiffness_props,
                    connection_type,
                    ifc_guid,
                )
                # Keep the edge itself: a line support or line joint acts
                # along its whole length, not at its midpoint.
                connection.edge = [
                    [float(v) for v in geometry[0]],
                    [float(v) for v in geometry[1]],
                ]
            else:
                raise ModelExtractionError(
                    missing_edge_message(ifc_connection, "connection"),
                    code="E-SUP-005",
                )

        for member_id in self._joined_members(ifc_connection):
            connection.connect_member(member_id)

        connection.local_axes = self._extract_local_axes(
            ifc_connection, getattr(connection, "edge", None), stiffness_props
        )

        # Extract per-member rotational end-releases from AppliedCondition
        release_axes: dict = {}
        translations: dict = {}
        springs: dict = {}
        end_releases = self._extract_end_releases(
            ifc_connection, release_axes, translations, springs
        )
        connection.released_translations_by_member = translations
        connection.release_axes_by_member = release_axes
        connection.rotational_stiffness_by_member = springs
        if end_releases:
            connection.released_dofs_by_member = end_releases
            self.logger.debug(
                f"Connection {connection_id} has end-releases: {end_releases}"
            )

        if not connection.validate():
            raise ModelExtractionError("It does not pass validation.", code="E-SUP-007")
        return connection

    def _build_surface_connection(self, ifc_connection) -> StructuralConnection:
        """Create the domain connection of an ``IfcStructuralSurfaceConnection``.

        Its face is the outline of the area it supports, in metres and global
        coordinates (``connection.face``); its position is the face's centre.
        The condition (``IfcBoundaryFaceCondition``) is a stiffness per area
        along each axis of the face's surface: those of the ``Position`` of
        its ``IfcPlane``, z across the face.

        Raises:
            ModelExtractionError: If its face cannot be read, it has no
                condition, or its condition treats the directions differently
                and its face has no plane to give them.
        """
        representation = get_representation(ifc_connection, "Face")
        if not representation or not representation.Items:
            raise ModelExtractionError(
                "It has no face representation.", code="E-SUP-004"
            )
        item = representation.Items[0]
        if not item.is_a("IfcFace"):
            raise ModelExtractionError(
                f"Its face representation is an {item.is_a()}, not a face.",
                code="E-SUP-004",
            )
        corners = self._face_corners(item)
        if unchained_edge_loops(item):
            self._note_unchained_face(ifc_connection.GlobalId)
        transformation = get_item_transformation(ifc_connection, self.length_scale)
        face = [[float(v) * self.length_scale for v in corner] for corner in corners]
        if transformation:
            face = transform_vectors(face, transformation)
        face = [[float(v) for v in corner] for corner in face]
        if len(face) < 3:
            raise ModelExtractionError(
                "Its face has fewer than three corners.", code="E-SUP-004"
            )
        centre = np.mean(np.array(face, dtype=float), axis=0)
        normal = np.zeros(3)
        for i in range(len(face)):
            normal += np.cross(face[i], face[(i + 1) % len(face)])
        if np.linalg.norm(normal) < 1e-12:
            raise ModelExtractionError("Its face has no area.", code="E-SUP-004")
        normal = normal / np.linalg.norm(normal)
        if max(abs(float(np.dot(np.array(c) - centre, normal))) for c in face) > 1e-3:
            raise ModelExtractionError("Its face is not plane.", code="E-SUP-004")

        if not ifc_connection.AppliedCondition:
            raise ModelExtractionError(
                "It has no AppliedCondition, so it supports nothing; a surface "
                "connection cannot join members.",
                code="E-SUP-004",
            )
        undeclared: Set[str] = set()
        stiffness = get_connection_input(
            ifc_connection,
            "surface",
            self.length_scale,
            self.force_scale,
            self.unit_scales,
            undeclared,
        )
        self._note_undeclared_units(ifc_connection, undeclared)
        connection = create_connection(
            ifc_connection.GlobalId,
            [float(v) for v in centre],
            stiffness,
            "rigid",
            ifc_connection.GlobalId,
        )
        connection.face = face
        connection.local_axes = self._face_axes(
            item, transformation, stiffness, corners, ifc_connection.GlobalId
        )
        for member_id in self._joined_members(ifc_connection):
            connection.connect_member(member_id)
        # Members are joined rigidly here: refuses any member-side release
        self._extract_end_releases(ifc_connection)
        if not connection.validate():
            raise ModelExtractionError("It does not pass validation.", code="E-SUP-007")
        return connection

    @staticmethod
    def _face_corners(face) -> List[List[float]]:
        """The corners of the outer bound of an ``IfcFace``, in the file's units.

        Raises:
            ModelExtractionError: If a corner has no coordinates, or the bound
                is neither a list of edges nor a polygon.
        """
        try:
            points, holes = face_loops(face)
        except ValueError as error:
            raise ModelExtractionError(str(error), code="E-SUP-004") from error
        if holes:
            raise ModelExtractionError(
                "Its face has an opening (more than one bound), which is not "
                "supported.",
                code="E-SUP-004",
            )
        return [list(point) for point in points]

    def _face_axes(
        self, face, transformation, stiffness, corners, connection_id
    ) -> Optional[List[List[float]]]:
        """The axes a face condition is in: those of its plane's ``Position``.

        A plain ``IfcFace`` (no surface) whose condition treats the
        directions differently is in the axes of the plane through its
        ``corners`` (file units, its own axes), with W-IFC-004. None (the
        global axes) when the face has no plane and the condition treats the
        three directions alike, where the axes do not matter.

        Raises:
            ModelExtractionError: If the condition treats the directions
                differently and the face has a surface that is not a plane.
        """
        surface = getattr(face, "FaceSurface", None)
        values = [(stiffness or {}).get(key, 0.0) for key in ("dx", "dy", "dz")]
        alike = max(values) - min(values) <= 1e-9 * max(1.0, max(values))
        if not face.is_a("IfcFaceSurface") and not alike:
            # A plain IfcFace: the plane through its corners (W-IFC-004)
            try:
                x_axis, z_axis = implied_face_axes(
                    [[float(v) * self.length_scale for v in c] for c in corners]
                )
            except ValueError as error:
                raise ModelExtractionError(str(error), code="E-SUP-004") from error
            if transformation:
                rotation = np.array(transformation["rotationMatrix"], dtype=float)
                z_axis, x_axis = rotation.dot(z_axis), rotation.dot(x_axis)
            self._note_face_without_surface(connection_id)
            return self._orthonormal_axes(x_axis, z_axis)
        if surface is None or not surface.is_a("IfcPlane"):
            if not alike:
                raise ModelExtractionError(
                    "Its condition differs between directions, and its face has "
                    "no plane whose axes would give them.",
                    code="E-SUP-004",
                )
            return None
        position = surface.Position
        z_axis = np.array(
            position.Axis.DirectionRatios if position.Axis else (0.0, 0.0, 1.0),
            dtype=float,
        )
        x_axis = np.array(
            (
                position.RefDirection.DirectionRatios
                if position.RefDirection
                else (1.0, 0.0, 0.0)
            ),
            dtype=float,
        )
        if transformation:
            rotation = np.array(transformation["rotationMatrix"], dtype=float)
            z_axis, x_axis = rotation.dot(z_axis), rotation.dot(x_axis)
        axes = self._orthonormal_axes(x_axis, z_axis)
        if axes is None:
            raise ModelExtractionError(
                "The axes of its face's plane are degenerate.", code="E-SUP-004"
            )
        return axes

    def _extract_local_axes(
        self,
        ifc_connection,
        edge: Optional[List[List[float]]] = None,
        stiffness: Optional[dict] = None,
    ) -> Optional[List[List[float]]]:
        """Return the axes a connection's AppliedCondition is expressed in.

        * ``IfcStructuralPointConnection``: its ``ConditionCoordinateSystem``;
          the axes of its placement when it has none.
        * ``IfcStructuralCurveConnection`` in IFC4: local x runs along the
          edge and ``Axis`` gives the side local z is on, so local y = z
          cross x. In IFC2X3, which has no ``Axis``, the axes of its
          placement ("a coordinate system which is derived from the local
          coordinate system defined by this instance").

        Returns:
            Three unit vectors (local x, y, z) in global coordinates, or None
            for the global axes.

        Raises:
            ModelExtractionError: ``E-SUP-010`` for an IFC4 curve connection
                whose ``Axis`` runs along its edge and whose condition
                (``stiffness``) is not the same in every direction: its axes
                would be made up. One with no ``Axis`` (which IFC4 requires)
                is read as in IFC2X3, with ``W-SUP-010``.
        """
        try:
            rotation = None
            transformation = get_item_transformation(ifc_connection)
            if transformation:
                rotation = np.array(transformation["rotationMatrix"], dtype=float)

            if ifc_connection.is_a("IfcStructuralPointConnection"):
                axes = getattr(ifc_connection, "ConditionCoordinateSystem", None)
                if not axes and rotation is None:
                    return None
                # With no system of its own, the axes of its placement
                z_axis = np.array(
                    (
                        axes.Axis.DirectionRatios
                        if axes and axes.Axis
                        else (0.0, 0.0, 1.0)
                    ),
                    dtype=float,
                )
                x_axis = np.array(
                    (
                        axes.RefDirection.DirectionRatios
                        if axes and axes.RefDirection
                        else (1.0, 0.0, 0.0)
                    ),
                    dtype=float,
                )
                if rotation is not None:
                    z_axis, x_axis = rotation.dot(z_axis), rotation.dot(x_axis)
            elif ifc_connection.is_a("IfcStructuralCurveConnection"):
                axis = getattr(ifc_connection, "Axis", None)
                if not axis:
                    # IFC2X3 has no Axis: the axes of its placement. IFC4
                    # requires one; without it, read as IFC2X3 is (W-SUP-010)
                    alike = _alike_in_every_direction(stiffness)
                    if hasattr(ifc_connection, "Axis") and not alike:
                        self._note_curve_without_axis(ifc_connection.GlobalId)
                    if rotation is None or alike:
                        return None
                    return self._orthonormal_axes(rotation[:, 0], rotation[:, 2])
                axes = None
                if edge and len(edge) == 2:
                    x_axis = np.array(edge[1], dtype=float) - np.array(
                        edge[0], dtype=float
                    )
                    z_axis = np.array(axis.DirectionRatios, dtype=float)
                    if rotation is not None:
                        z_axis = rotation.dot(z_axis)
                    axes = self._orthonormal_axes(x_axis, z_axis)
                if axes is None and not _alike_in_every_direction(stiffness):
                    raise ModelExtractionError(
                        "Its condition is not the same in every direction, "
                        f"and its Axis {tuple(axis.DirectionRatios)} runs along "
                        "its edge, so the directions of its local y and z are not "
                        "known. Axis gives the side local z is on, across the "
                        "edge.",
                        code="E-SUP-010",
                    )
                return axes
            else:
                return None

            return self._orthonormal_axes(x_axis, z_axis)
        except ModelExtractionError:
            raise
        except Exception as e:
            raise ModelExtractionError(
                f"Could not read the local axes of connection {getattr(ifc_connection, 'GlobalId', '?')}: {e}",
                code="E-IFC-005",
            ) from e

    def _note_unchained_face(self, connection_id: str) -> None:
        """One W-IFC-008 for every surface connection whose edges are out of order."""
        found = self._unchained_faces
        if connection_id not in found:
            found.append(connection_id)
        self.warnings = [w for w in self.warnings if w["code"] != "W-IFC-008"]
        self.warnings.append(
            warning(
                "W-IFC-008",
                f"{len(found)} surface connection(s) have an outline whose "
                f"edges are out of order ({', '.join(found[:3])}"
                f"{', ...' if len(found) > 3 else ''}), where IFC wants each "
                "to start where the one before ends. Each outline is read by "
                "following its edges end to end.",
                ifc_guids=found,
            )
        )

    def _note_curve_without_axis(self, connection_id: str) -> None:
        """One W-SUP-010 for every IFC4 curve connection read with no Axis."""
        found = self._curves_without_axis
        if connection_id not in found:
            found.append(connection_id)
        self.warnings = [w for w in self.warnings if w["code"] != "W-SUP-010"]
        self.warnings.append(
            warning(
                "W-SUP-010",
                f"{len(found)} curve connection(s) have no Axis "
                f"({', '.join(found[:3])}{', ...' if len(found) > 3 else ''}), "
                "which IFC4 requires, and a condition that is not the same in "
                "every direction. Each is read in the axes of its placement, as "
                "in IFC2X3.",
                ifc_guids=found,
            )
        )

    def _note_face_without_surface(self, connection_id: str) -> None:
        """One W-IFC-004 for every surface connection read on its corners."""
        found = self._faces_without_surface
        if connection_id not in found:
            found.append(connection_id)
        self.warnings = [w for w in self.warnings if w["code"] != "W-IFC-004"]
        self.warnings.append(
            warning(
                "W-IFC-004",
                f"{len(found)} surface connection(s) are an IfcFace with no "
                f"surface ({', '.join(found[:3])}"
                f"{', ...' if len(found) > 3 else ''}), where IFC wants an "
                "IfcFaceSurface, and their condition differs between directions. "
                "Each is read in the axes of the plane through its corners.",
                ifc_guids=found,
            )
        )

    @staticmethod
    def _orthonormal_axes(x_axis, z_axis) -> Optional[List[List[float]]]:
        """Return unit x, y, z axes from an x direction and an approximate z.

        z is made perpendicular to x and y = z cross x, the IFC convention for
        both placements and member axes. None if the directions are degenerate.
        """
        x_axis = np.array(x_axis, dtype=float)
        z_axis = np.array(z_axis, dtype=float)
        x_len = np.linalg.norm(x_axis)
        if x_len < 1e-12:
            return None
        x_axis = x_axis / x_len
        z_axis = z_axis - np.dot(z_axis, x_axis) * x_axis
        z_len = np.linalg.norm(z_axis)
        if z_len < 1e-9:
            return None
        z_axis = z_axis / z_len
        y_axis = np.cross(z_axis, x_axis)
        return [[float(v) for v in a] for a in (x_axis, y_axis, z_axis)]

    def _member_axes(self, member) -> Optional[List[List[float]]]:
        """A structural member's local axes as rows in global axes, or None.

        A curve member: x from the start of its edge to the end, z towards
        its ``Axis``. A surface member: the axes of the plane of its face
        (``MembersExtractor._surface_normal()`` and ``_surface_local_x()``).
        Either is turned by the member's placement. Otherwise the axes of the
        placement; None when those are the global axes.
        """
        if member is None:
            return None
        transformation = get_item_transformation(member)

        def placed(vector):
            if not transformation:
                return np.array(vector, dtype=float)
            return transformation["rotationMatrix"].dot(np.array(vector, dtype=float))

        if member.is_a("IfcStructuralCurveMember"):
            representation = get_representation(member, "Edge")
            axis = getattr(member, "Axis", None)
            if not representation or not axis:
                return None
            geometry = self._extract_geometry(representation)
            if not isinstance(geometry, list) or len(geometry) < 2:
                return None
            x_axis = np.array(geometry[-1], dtype=float) - np.array(
                geometry[0], dtype=float
            )
            return self._orthonormal_axes(placed(x_axis), placed(axis.DirectionRatios))
        if member.is_a("IfcStructuralSurfaceMember"):
            from .members_extractor import MembersExtractor

            representation = get_representation(member, "Face")
            if representation:
                normal = MembersExtractor._surface_normal(
                    representation, transformation
                )
                local_x = MembersExtractor._surface_local_x(
                    representation, transformation, normal
                )
                if normal is not None and local_x is not None:
                    return self._orthonormal_axes(local_x, normal)
        if not transformation:
            return None
        return self._orthonormal_axes(placed((1.0, 0.0, 0.0)), placed((0.0, 0.0, 1.0)))

    def _extract_release_axes(self, relation) -> Optional[List[List[float]]]:
        """Return the axes a member-side AppliedCondition is expressed in.

        That is the relation's ``ConditionCoordinateSystem``, which IFC puts
        "relative to the local coordinate system of RelatingStructuralMember":
        its directions are in the member's own axes, as ifc2ca reads them
        (``wfk``; the analysis-models files were in global axes until
        3bc8656). Without one, IFC implies the member's own axes. A curve
        member's run along it, with ``Axis`` giving the side z is on; a
        surface member's are those of the plane of its face.

        Returns:
            Three unit vectors (local x, y, z) in global coordinates, or None
            when they are the global axes or cannot be determined.
        """
        try:
            member = getattr(relation, "RelatingStructuralMember", None)
            member_axes = self._member_axes(member)
            axes = getattr(relation, "ConditionCoordinateSystem", None)
            if axes:
                z_axis = axes.Axis.DirectionRatios if axes.Axis else (0.0, 0.0, 1.0)
                x_axis = (
                    axes.RefDirection.DirectionRatios
                    if axes.RefDirection
                    else (1.0, 0.0, 0.0)
                )
                if member_axes is None:
                    return self._orthonormal_axes(x_axis, z_axis)
                rows = np.array(member_axes, dtype=float)
                return self._orthonormal_axes(
                    rows.T @ np.array(x_axis, dtype=float),
                    rows.T @ np.array(z_axis, dtype=float),
                )
            if member is None or not member.is_a("IfcStructuralCurveMember"):
                return None
            return member_axes
        except ModelExtractionError:
            raise
        except Exception as e:
            raise ModelExtractionError(
                f"Could not read the axes of relation {getattr(relation, 'GlobalId', '?')}: {e}",
                code="E-IFC-005",
            ) from e

    def _extract_end_releases(
        self,
        ifc_connection,
        axes_by_member: Optional[dict] = None,
        translations_by_member: Optional[dict] = None,
        springs_by_member: Optional[dict] = None,
    ) -> dict:
        """Return per-member released rotation DOFs from AppliedCondition.

        Reads ``IfcRelConnectsStructuralMember.AppliedCondition`` for each
        relationship; see ``_member_side_releases`` for what is read and what
        is refused.

        Args:
            ifc_connection: IFC connection entity.
            axes_by_member: If given, filled with the axes each member's
                release is expressed in (see ``_extract_release_axes``).
            translations_by_member: If given, filled with the translations
                each member is released in (1, 2, 3), in those axes.
            springs_by_member: If given, filled with the rotations each member
                is held in by a spring, ``{4|5|6: N*m/rad}``, in those axes.

        Returns:
            Dict mapping member IFC GlobalId → list of released DOF numbers
            (4 = Rx, 5 = Ry, 6 = Rz) in those axes. Empty dict when no releases.
        """
        result: dict = {}
        if not hasattr(ifc_connection, "ConnectsStructuralMembers"):
            return result
        for rel in ifc_connection.ConnectsStructuralMembers:
            condition = getattr(rel, "AppliedCondition", None)
            if condition is None:
                continue
            # Get the member GlobalId from the relationship
            member = getattr(rel, "RelatingStructuralMember", None)
            if member is None:
                continue
            member_id = getattr(member, "GlobalId", None)
            if member_id is None:
                continue
            rotations, translations, springs = self._member_side_releases(
                ifc_connection, rel, condition
            )
            if rotations:
                result[member_id] = rotations
            if translations and translations_by_member is not None:
                translations_by_member[member_id] = translations
            if springs and springs_by_member is not None:
                springs_by_member[member_id] = springs
            if not (rotations or translations or springs):
                continue
            partial = 0 < len(translations) < 3
            if axes_by_member is None and not partial:
                continue
            axes = self._extract_release_axes(rel)
            if (
                partial
                and axes is None
                and getattr(rel, "ConditionCoordinateSystem", None) is None
            ):
                raise ModelExtractionError(
                    f"The AppliedCondition of its relation to member {member_id} "
                    f"({rel.GlobalId}) releases some translations and not "
                    "others, and neither the relation's "
                    "ConditionCoordinateSystem nor the member gives the axes "
                    "they are in.",
                    code="E-JNT-007",
                    ifc_guids=[member_id],
                )
            if axes_by_member is not None:
                axes_by_member[member_id] = axes
        return result

    def _member_side_releases(
        self, ifc_connection, rel, condition
    ) -> Tuple[List[int], List[int], Dict[int, float]]:
        """Return what a member-side condition releases.

        A value is rigid when it is absent or ``True`` (or -1 in IFC2X3, or
        at least ``_RIGID_STIFFNESS_THRESHOLD``) and free when it is
        ``False`` or zero. A free rotation is a hinge at a point or curve
        connection. A finite rotational stiffness at a point connection
        joining two members or more is a semi-rigid joint, a spring between
        the member end and the joint (``3ic``). A free translation is read
        only where a support holds that one member, which then does not hold
        it in that direction, as it does not hold a released rotation
        (``support_restraint``). Anything else is a joint the analysis cannot
        make yet, and is an error rather than a rigid joint: a finite
        stiffness at a support of one member, along a curve connection or of
        a translation, a translation released between members, and any
        release at a surface connection.

        Returns:
            The rotations released (4, 5, 6), the translations (1, 2, 3), and
            the rotations held by a spring, ``{dof: N*m/rad}``.

        Raises:
            ModelExtractionError: ``E-JNT-007``, naming the member (the
                caller adds the connection).
        """
        member = rel.RelatingStructuralMember

        def value(name):
            attr = getattr(condition, name, None)
            return getattr(attr, "wrappedValue", attr)

        def refuse(what):
            raise ModelExtractionError(
                f"The AppliedCondition of its relation to member "
                f"{member.GlobalId} ({rel.GlobalId}) {what}, which cannot be "
                "analysed yet. Joined rigidly instead it would be another "
                "structure.",
                code="E-JNT-007",
                ifc_guids=[member.GlobalId],
            )

        surface = ifc_connection.is_a("IfcStructuralSurfaceConnection")
        point = ifc_connection.is_a("IfcStructuralPointConnection")
        ifc2x3 = getattr(getattr(condition, "file", None), "schema", None) == "IFC2X3"
        joins_members = len(ifc_connection.ConnectsStructuralMembers) > 1
        springs: Dict[int, float] = {}
        supports_it_alone = (
            getattr(ifc_connection, "AppliedCondition", None) is not None
            and len(ifc_connection.ConnectsStructuralMembers) == 1
        )
        rotations: List[int] = []
        translations: List[int] = []
        for kind, released, names in (
            (
                "translation",
                translations,
                (
                    "TranslationalStiffness{}",
                    "TranslationalStiffnessByLength{}",
                    "TranslationalStiffnessByArea{}",
                ),
            ),
            (
                "rotation",
                rotations,
                # IfcBoundaryNodeCondition and IfcBoundaryEdgeCondition name
                # the same thing differently.
                ("RotationalStiffness{}", "RotationalStiffnessByLength{}"),
            ),
        ):
            for dof, axis_name in enumerate("XYZ", 1 if kind == "translation" else 4):
                for pattern in names:
                    name = pattern.format(axis_name)
                    given = value(name)
                    if given is None or given is True or (ifc2x3 and given == -1):
                        continue
                    if not (given is False or given == 0.0):
                        stiffness = self._rotational_stiffness_si(
                            ifc_connection, float(given)
                        )
                        if stiffness >= _RIGID_STIFFNESS_THRESHOLD:
                            continue
                        if not (
                            kind == "rotation"
                            and point
                            and joins_members
                            and stiffness > 0.0
                        ):
                            refuse(
                                f"gives {name} a stiffness of {given!r}: a "
                                "semi-rigid joint, which is modelled only "
                                "for a rotation at a point connection "
                                "joining two members or more"
                            )
                        springs[dof] = stiffness
                        break
                    if surface:
                        refuse(
                            f"releases {name} at a surface connection, where "
                            "members are joined rigidly"
                        )
                    if kind == "translation" and not supports_it_alone:
                        refuse(
                            f"releases {name}: the member slides at a joint "
                            "that is not a support of it alone"
                        )
                    released.append(dof)
                    break
        return rotations, translations, springs

    def _rotational_stiffness_si(self, ifc_connection, value: float) -> float:
        """A member-side rotational stiffness at a point in N*m/rad.

        In the file's ROTATIONALSTIFFNESSUNIT, else in its force unit times
        its length unit per its plane angle unit, as ifcopenshell.util.unit
        composes it, which is then noted as undeclared (``94g.32``).
        """
        unit = "ROTATIONALSTIFFNESSUNIT"
        declared = (getattr(self, "unit_scales", None) or {}).get(unit)
        if declared is not None:
            return value * declared
        if value != 0.0 and hasattr(self, "undeclared_units"):
            self._note_undeclared_units(ifc_connection, {unit})
        angle_scale = (getattr(self, "unit_scales", None) or {}).get(
            "PLANEANGLEUNIT", 1.0
        )
        return value * self.force_scale * self.length_scale / angle_scale

    def _determine_geometry_type(self, ifc_connection) -> str:
        """
        Determine the geometry type for stiffness extraction.

        Args:
            ifc_connection: IFC connection entity

        Returns:
            Geometry type string ("point", "line", or "surface")
        """
        if ifc_connection.is_a("IfcStructuralPointConnection"):
            return "point"
        elif ifc_connection.is_a("IfcStructuralCurveConnection"):
            return "line"
        elif ifc_connection.is_a("IfcStructuralSurfaceConnection"):
            return "surface"
        else:
            self.logger.warning(
                f"Unknown connection type {ifc_connection.is_a()}, defaulting to 'point'"
            )
            return "point"

    def _extract_position(self, ifc_connection) -> List[float]:
        """
        Extract the position of a connection from its IFC representation.

        For structural connections, the position is typically stored in the
        TopologyRepresentation (VertexPoint geometry), not the ObjectPlacement.
        The ObjectPlacement is often at the origin (0,0,0) with the actual
        coordinates stored in the topology.

        Args:
            ifc_connection: IFC connection entity

        Returns:
            [x, y, z] position coordinates in SI units
        """
        # Method 1: Extract from TopologyRepresentation (VertexPoint geometry)
        # This is the primary method for structural connections
        representation = None
        if ifc_connection.is_a("IfcStructuralPointConnection"):
            representation = get_representation(ifc_connection, "Vertex")
        elif ifc_connection.is_a("IfcStructuralCurveConnection"):
            representation = get_representation(ifc_connection, "Edge")

        self.logger.debug(
            f"Connection {ifc_connection.GlobalId}: representation = {representation}"
        )

        if representation and representation.Items:
            geometry = self._extract_geometry(representation)
            self.logger.debug(
                f"Connection {ifc_connection.GlobalId}: geometry = {geometry}"
            )

            if isinstance(geometry, list) and len(geometry) > 0:
                if all(isinstance(g, list) for g in geometry):
                    # For curves or faces, use first point and convert to SI units
                    result = [g * self.length_scale for g in geometry[0]]
                    self.logger.debug(
                        f"Connection {ifc_connection.GlobalId}: Method 1 result (nested list) = {result}"
                    )
                    return result
                else:
                    # For points, convert to SI units; the vertex is in the
                    # axes of the connection's placement
                    result = transform_vectors(
                        [[g * self.length_scale for g in geometry]],
                        get_item_transformation(ifc_connection, self.length_scale),
                    )[0]
                    self.logger.debug(
                        f"Connection {ifc_connection.GlobalId}: Method 1 result (flat list) = {result}"
                    )
                    return result

        # Method 2: Fallback to ObjectPlacement if TopologyRepresentation not available
        transformation = get_item_transformation(ifc_connection, self.length_scale)
        # Structural connections often have a placement at the origin and
        # their real position in the topology, so the origin tells nothing
        if transformation is not None and np.any(transformation["location"] != 0.0):
            return [float(c) for c in transformation["location"]]

        raise ModelExtractionError(
            "Its position cannot be found: it has no vertex or edge "
            "representation and no placement away from the origin.",
            code="E-SUP-003",
        )

    def _extract_geometry(self, representation):
        """
        Extract geometry from a representation.

        Args:
            representation: IFC representation

        Returns:
            Geometry data (will be scaled to SI units by the calling method),
            or None when the representation holds no point, edge or face
        """
        if not representation or not representation.Items:
            return None

        item = representation.Items[0]

        if item.is_a("IfcEdge"):
            start_coord = get_coordinate(item.EdgeStart.VertexGeometry)
            end_coord = get_coordinate(item.EdgeEnd.VertexGeometry)
            if start_coord and end_coord:
                return [start_coord, end_coord]

        elif item.is_a("IfcFaceSurface"):
            if hasattr(item, "Bounds") and item.Bounds and len(item.Bounds) > 0:
                if hasattr(item.Bounds[0], "Bound") and hasattr(
                    item.Bounds[0].Bound, "EdgeList"
                ):
                    edges = item.Bounds[0].Bound.EdgeList
                    coords = []
                    for edge in edges:
                        if hasattr(edge, "EdgeElement") and hasattr(
                            edge.EdgeElement, "EdgeStart"
                        ):
                            coord = get_coordinate(
                                edge.EdgeElement.EdgeStart.VertexGeometry
                            )
                            if coord:
                                coords.append(coord)
                    return coords

        elif item.is_a("IfcVertexPoint"):
            if hasattr(item, "VertexGeometry"):
                coord = get_coordinate(item.VertexGeometry)
                if coord:
                    return coord

        return None

    def _apply_transformations(self, geometry, ifc_connection):
        """
        Apply unit scaling and transformations to geometry.

        Args:
            geometry: Raw geometry data
            ifc_connection: IFC connection entity

        Returns:
            Transformed geometry in SI units
        """
        # Apply transformation if available
        # In the file's own unit here; the scale follows
        transformation = get_item_transformation(ifc_connection)

        if transformation and geometry:
            geometry = transform_vectors(geometry, transformation)

        # Apply unit scale to geometry
        if isinstance(geometry, list):
            if all(isinstance(g, list) for g in geometry):
                # List of points
                geometry = [
                    [c * self.length_scale for c in point] for point in geometry
                ]
            else:
                # Single point
                geometry = [c * self.length_scale for c in geometry]

        return geometry
