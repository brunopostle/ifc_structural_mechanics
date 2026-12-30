"""
Domain model for structural analysis.

This module contains the StructuralModel class which serves as the container for
all structural elements, connections, loads, and other entities in the structural
analysis model.
"""

from typing import Any, Dict, List, Optional


class StructuralModel:
    """
    Container for a complete structural analysis model.

    The StructuralModel class serves as the main container for all structural elements,
    connections, loads, and other entities in the structural analysis model. It provides
    methods for adding and removing elements, as well as accessing them by ID.

    Attributes:
        id (str): Unique identifier for the model.
        name (Optional[str]): Name of the model.
        description (Optional[str]): Description of the model.
        members (List): List of structural members in the model.
        connections (List): List of structural connections in the model.
        load_groups (List): List of load groups in the model.
        load_combinations (List): List of load combinations in the model.
        results (List): List of analysis results for the model.
    """

    def __init__(
        self, id: str, name: Optional[str] = None, description: Optional[str] = None
    ):
        """
        Initialize a new StructuralModel.

        Args:
            id (str): Unique identifier for the model.
            name (Optional[str], optional): Name of the model. Defaults to None.
            description (Optional[str], optional): Description of the model. Defaults to None.

        Raises:
            ValueError: If id is empty or None.
        """
        if not id:
            raise ValueError("Model ID cannot be empty or None")

        self.id = id
        self.name = name
        self.description = description
        self.members = []
        self.connections = []
        # Surfaces that pass their load to their edges, not meshed
        # (``LoadTransferSurface``)
        self.load_transfer_surfaces = []
        # Load case id → how far, as a moment about any point in N·m, the
        # nearest-edge rule moves the loads of its load-transfer surfaces
        # (``ifc/load_transfer.py``): allowed in the check of the loads
        # written against the file's (W-LOD-014)
        self.load_transfer_moment_Nm: Dict[str, float] = {}
        # The weight of the load-transfer surfaces that have one, as it goes
        # to their edges: axis (0, 1, 2) → the line loads of an acceleration
        # of 1 m/s² along it, written with each step's self-weight
        self.load_transfer_weight: Dict[int, List[Any]] = {}
        # Load-transfer surface id → its mass, kg
        self.load_transfer_masses: Dict[str, float] = {}
        # The mass the writer put on nodes for them in a modal analysis, kg
        self.load_transfer_mass_written: float = 0.0
        # Warnings raised while writing the analysis input, in result format
        self.analysis_warnings = []
        self.load_groups = []
        self.load_combinations = []
        self.results = []

        # NEW: Reverse lookup indices for error propagation (IFC GUID traceability)
        self.analysis_element_to_member: Dict[int, str] = {}  # element_id → member.id
        self.analysis_element_to_connection: Dict[int, str] = (
            {}
        )  # element_id → connection.id
        self.mesh_entity_to_member: Dict[str, str] = {}  # gmsh_id → member.id
        self.mesh_entity_to_connection: Dict[str, str] = {}  # gmsh_id → connection.id
        self.node_to_member: Dict[int, str] = {}  # node_id → member.id
        # (member id, connection id) of each joint the file relates with an
        # IfcRelConnectsWithEccentricity: an offset there is stated (set by
        # ifc/eccentricity.py)
        self.eccentric_joints: set = set()
        # Members analysed with a rectangle of equivalent stiffness in place
        # of their own section; set by the input writer
        self.equivalent_section_members: set = set()
        # The doubly symmetric I members given a lateral-torsional critical
        # moment in a static analysis, with what the formula needs (set by
        # the writer, analysis/lateral_torsional.py)
        self.lateral_torsional_members: Dict[str, Any] = {}
        # analysis element ID → (member axis, section 1-direction) as written
        # on its beam section card; set by the input writer
        self.beam_section_frames: Dict[int, tuple] = {}
        # analysis element ID → (member id, its nodes in CalculiX's order)
        # for every shell element, and the position of each of their nodes:
        # the exporter gives surface members' fields on this mesh; set by
        # the input writer
        self.shell_elements: Dict[int, tuple] = {}
        self.shell_node_positions: Dict[int, tuple] = {}
        # analysis element ID → its nodes, their positions, section,
        # 1-direction and material, as written, for every U1 element: the
        # results parser works out their nodal forces; set by the input writer
        self.user_elements: Dict[int, Dict] = {}
        # Per analysis step, what each U1 element gives its two nodes of the
        # loads along it, {element: [fx, fy, fz, mx, my, mz] at the first
        # node, then at the second}; set by the input writer
        self.user_element_loads: List[Dict[int, List[float]]] = []
        # Per analysis step, what loads that vary along quadratic beam
        # elements put right at their ends, {element: (direction from its
        # first node to its last, [fx, fy, fz, mx, my, mz] at the first, then
        # at the last)}; set by the input writer (_note_end_corrections)
        self.element_end_corrections: List[Dict[int, tuple]] = []
        # connection.id → {"nodes": {node: (x, y, z)}, "dofs": [1..6]} for
        # every support, as written to the solver; set by the input writer
        self.support_nodes: Dict[str, Dict] = {}
        # support node → (its position, {analysis element ID: positions of
        # the element's other nodes}) for every element at the node, links
        # included; set by the input writer
        self.support_node_elements: Dict[int, tuple] = {}
        # Of a second-order run only, support node → how far its
        # imperfections move it (x, y, z); set by the input writer
        self.support_node_offsets: Dict[int, tuple] = {}
        # Per analysis step, the load applied directly at each support node,
        # {node: [fx, fy, fz, mx, my, mz, sx, sy, sz, px, py, pz]}: s is its
        # share of moments per length, p what of the force is point loads;
        # set by the input writer
        self.support_node_loads: List[Dict[int, List[float]]] = []
        # Per analysis step, the whole applied load [fx, fy, fz]; set by the
        # input writer
        self.applied_load_totals: List[List[float]] = []
        # Per analysis step, the moment of the applied load about the origin
        # [mx, my, mz], None where it could not be had; set by the input
        # writer
        self.applied_load_moments: List[Optional[List[float]]] = []
        # Of a second-order run only, per analysis step, {node: (position,
        # [fx, fy, fz])} of every loaded node, the position where the file
        # puts it; set by the input writer
        self.loaded_node_forces: List[Dict[int, tuple]] = []
        # Per analysis step, what of the applied load comes from the file's
        # actions, self-weight left out: [fx, fy, fz, mx, my, mz] about the
        # origin, None where it could not be had; set by the input writer
        self.applied_action_totals: List[Optional[List[float]]] = []
        # Per analysis step, the GlobalId of its load case, None for a step
        # of no one load case; set by the input writer
        self.step_load_cases: List[Optional[str]] = []
        # Per load case GlobalId, its actions' whole load as the IFC file
        # states it (``ifc.load_totals.load_case_totals()``); set by the
        # Extractor
        self.ifc_load_totals: Dict[str, Dict[str, Any]] = {}
        # member.id → its mass as the file gives it, kg, None where it has
        # none (``ifc.load_totals.member_masses()``); set by the Extractor
        self.ifc_member_masses: Dict[str, Optional[float]] = {}
        # combination GlobalId → {load case GlobalId: factor}, read apart from
        # LoadsExtractor (``ifc.load_totals.load_combination_factors()``); set
        # by the Extractor
        self.ifc_combination_factors: Dict[str, Dict[str, float]] = {}
        # The mesh the analysis model asks for in BBIM_Meshing: any of
        # mesh_size_m, element_order, local_mesh_sizes_m
        # (``ifc.mesh_settings``); set by the Extractor
        self.mesh_settings: Dict[str, Any] = {}
        # Per analysis step, the self-weight written: {"gravity": [ax, ay, az]
        # of *DLOAD GRAV or None, "user_weight": the acceleration of the U1
        # weight or None, "nodal_N": [fx, fy, fz] of the U1 weight written on
        # nodes}; set by the input writer
        self.step_self_weight: List[Dict[str, Any]] = []
        # Members that lost elements to an overlapping member (W-MSH-001)
        self.overlapping_members: List[str] = []
        # member.id → its mesh nodes; a node at a joint belongs to several
        self.member_nodes: Dict[str, set] = {}

    def add_member(self, member) -> None:
        """
        Add a structural member to the model.

        Args:
            member: The structural member to add.

        Raises:
            ValueError: If a member with the same ID already exists in the model.
        """
        if self._get_element_by_id(self.members, member.id) is not None:
            raise ValueError(
                f"Member with ID '{member.id}' already exists in the model"
            )

        self.members.append(member)

    def get_member(self, member_id: str):
        """
        Get a structural member by its ID.

        Args:
            member_id (str): The ID of the member to get.

        Returns:
            The member if found, None otherwise.
        """
        return self._get_element_by_id(self.members, member_id)

    def add_load_transfer_surface(self, surface) -> None:
        """Add a load-transfer surface (``LoadTransferSurface``)."""
        if self.get_load_transfer_surface(surface.id) is not None or (
            self.get_member(surface.id) is not None
        ):
            raise ValueError(
                f"Member with ID '{surface.id}' already exists in the model"
            )
        self.load_transfer_surfaces.append(surface)

    def get_load_transfer_surface(self, surface_id: str):
        """The load-transfer surface of an id, None if there is none."""
        return self._get_element_by_id(self.load_transfer_surfaces, surface_id)

    def add_connection(self, connection) -> None:
        """
        Add a structural connection to the model.

        Args:
            connection: The structural connection to add.

        Raises:
            ValueError: If a connection with the same ID already exists in the model.
        """
        if self._get_element_by_id(self.connections, connection.id) is not None:
            raise ValueError(
                f"Connection with ID '{connection.id}' already exists in the model"
            )

        self.connections.append(connection)

    def get_connection(self, connection_id: str):
        """
        Get a structural connection by its ID.

        Args:
            connection_id (str): The ID of the connection to get.

        Returns:
            The connection if found, None otherwise.
        """
        return self._get_element_by_id(self.connections, connection_id)

    def add_load_group(self, load_group) -> None:
        """
        Add a load group to the model.

        Args:
            load_group: The load group to add.

        Raises:
            ValueError: If a load group with the same ID already exists in the model.
        """
        if self._get_element_by_id(self.load_groups, load_group.id) is not None:
            raise ValueError(
                f"Load group with ID '{load_group.id}' already exists in the model"
            )

        self.load_groups.append(load_group)

    def get_load_group(self, load_group_id: str):
        """
        Get a load group by its ID.

        Args:
            load_group_id (str): The ID of the load group to get.

        Returns:
            The load group if found, None otherwise.
        """
        return self._get_element_by_id(self.load_groups, load_group_id)

    def add_load_combination(self, load_combination) -> None:
        """
        Add a load combination to the model.

        Args:
            load_combination: The load combination to add.

        Raises:
            ValueError: If a load combination with the same ID already exists in the model.
        """
        if (
            self._get_element_by_id(self.load_combinations, load_combination.id)
            is not None
        ):
            raise ValueError(
                f"Load combination with ID '{load_combination.id}' already exists in the model"
            )

        self.load_combinations.append(load_combination)

    def _get_element_by_id(self, element_list: List, element_id: str):
        """
        Get an element from a list by its ID.

        Args:
            element_list (List): The list of elements to search.
            element_id (str): The ID of the element to find.

        Returns:
            The element if found, None otherwise.
        """
        for element in element_list:
            if element.id == element_id:
                return element
        return None

    # NEW: Traceability methods for error propagation
    def register_mesh_entities(
        self, entity_id: str, mesh_ids: List[str], entity_type: str = "member"
    ) -> None:
        """
        Register mesh entity IDs for a domain entity (member or connection).

        Called by meshing module to record relationships between domain entities
        and their corresponding mesh entities.

        Args:
            entity_id: ID of the domain entity (member or connection)
            mesh_ids: List of mesh entity IDs (e.g., Gmsh entity tags)
            entity_type: Type of entity ("member" or "connection")

        Raises:
            ValueError: If entity is not found or entity_type is invalid
        """
        if entity_type == "member":
            member = self.get_member(entity_id)
            if not member:
                raise ValueError(f"Member with ID '{entity_id}' not found in model")
            member.mesh_entity_ids.extend(mesh_ids)
            for mesh_id in mesh_ids:
                self.mesh_entity_to_member[mesh_id] = entity_id
        elif entity_type == "connection":
            connection = self.get_connection(entity_id)
            if not connection:
                raise ValueError(f"Connection with ID '{entity_id}' not found in model")
            connection.mesh_entity_ids.extend(mesh_ids)
            for mesh_id in mesh_ids:
                self.mesh_entity_to_connection[mesh_id] = entity_id
        else:
            raise ValueError(
                f"Invalid entity_type: {entity_type}. Must be 'member' or 'connection'"
            )

    def register_analysis_elements(
        self, entity_id: str, element_ids: List[int], entity_type: str = "member"
    ) -> None:
        """
        Register analysis element IDs for a domain entity (member or connection).

        Called by analysis module to record relationships between domain entities
        and their corresponding analysis elements.

        Args:
            entity_id: ID of the domain entity (member or connection)
            element_ids: List of analysis element IDs (e.g., CalculiX element IDs)
            entity_type: Type of entity ("member" or "connection")

        Raises:
            ValueError: If entity is not found or entity_type is invalid
        """
        if entity_type == "member":
            member = self.get_member(entity_id)
            if not member:
                raise ValueError(f"Member with ID '{entity_id}' not found in model")
            member.analysis_element_ids.extend(element_ids)
            for elem_id in element_ids:
                self.analysis_element_to_member[elem_id] = entity_id
        elif entity_type == "connection":
            connection = self.get_connection(entity_id)
            if not connection:
                raise ValueError(f"Connection with ID '{entity_id}' not found in model")
            connection.analysis_element_ids.extend(element_ids)
            for elem_id in element_ids:
                self.analysis_element_to_connection[elem_id] = entity_id
        else:
            raise ValueError(
                f"Invalid entity_type: {entity_type}. Must be 'member' or 'connection'"
            )

    def register_node_memberships(self, node_ids: List[int], member_id: str) -> None:
        """
        Register the mesh nodes that belong to a structural member.

        Called by the meshing module after element-to-member mapping is complete,
        so that result exporters can map node-based FRD results to IFC entities.

        Args:
            node_ids: List of CalculiX node IDs belonging to this member.
            member_id: ID of the domain member that owns these nodes.
        """
        for node_id in node_ids:
            self.node_to_member[node_id] = member_id
        if node_ids:
            self.member_nodes.setdefault(member_id, set()).update(node_ids)

    def set_analysis_elements(self, member_id: str, element_ids: List[int]) -> None:
        """Replace the analysis element IDs of a member with its final list.

        Elements are registered as they are mapped, but later steps split,
        retype and reassign them. The input writer calls this once the element
        sets are final, so that results can be attributed element by element.

        Args:
            member_id: ID of the domain member.
            element_ids: The elements that make up the member in the input file.
        """
        member = self.get_member(member_id)
        if not member:
            raise ValueError(f"Member with ID '{member_id}' not found in model")
        for elem_id in member.analysis_element_ids:
            if self.analysis_element_to_member.get(elem_id) == member_id:
                del self.analysis_element_to_member[elem_id]
        member.analysis_element_ids = list(element_ids)
        for elem_id in element_ids:
            self.analysis_element_to_member[elem_id] = member_id
