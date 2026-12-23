"""Turn a mesh of planar faces into an IFC structural analysis model of plates.

Each face becomes an ``IfcStructuralSurfaceMember`` (SHELL) with its own
thickness, and each edge that two or more faces share becomes one
``IfcStructuralCurveConnection`` joining all of them. Faces share their
``IfcVertexPoint`` and ``IfcEdge`` entities, so the topology of the file is
that of the mesh.

In Blender (Blender's Python must be able to import ifcopenshell)::

    blender shell.blend --background --python scripts/mesh_to_structural.py -- \\
        --object Shell --output shell.ifc --young 2.1e11 --poisson 0.3 \\
        --density 7850 --thickness 0.08

Or from Blender's Text Editor, with the values in ``SETTINGS`` below and the
mesh the active object.

What the mesh says:

* **Thickness** of a face, in metres: a float face attribute ``thickness``
  if the mesh has one, else a custom property ``thickness`` on the face's
  Blender material, else ``--thickness``. A face with none of them is an
  error.
* **Hinges**: edges marked sharp (``--hinge-mark seam`` for seams,
  ``attribute`` for a boolean edge attribute ``hinge``, ``none`` for no
  hinges) release every plate along them in rotation about the edge.
  Other shared edges are rigid joints.
* **Line supports**: edges with the boolean edge attribute
  ``support_fixed`` are held in all six directions, those with
  ``support_pinned`` in translation only (in Edit Mode, select the edges and
  Mesh > Set Attribute).
* **Point supports**: vertices in the vertex group ``Fixed`` or ``Pinned``.

Units are metres (Blender's unit scale is applied); the object's transform
is applied. The mesh is written as it is: a face that is not planar, two
vertices at the same place, or a vertex lying on another face's edge
(a T-junction) is reported and nothing is written.

Without Blender, ``build_model()`` takes vertices and faces directly.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import ifcopenshell
import ifcopenshell.api.context
import ifcopenshell.api.material
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.structural
import ifcopenshell.api.unit
import ifcopenshell.guid
import numpy as np

# Used in Blender's Text Editor, where there are no command-line arguments,
# and as the defaults of the command line.
SETTINGS = {
    "object": None,  # None: the active object
    "output": None,  # None: <blend file>_structural.ifc
    "name": None,  # the analysis model's name; None: the object's
    "thickness": None,  # metres, for faces with no thickness of their own
    "material_name": "Steel",
    "young": None,  # Pa
    "poisson": None,
    "density": None,  # kg/m³, optional
    "hinge_mark": "sharp",  # sharp, seam, attribute ("hinge") or none
    "fixed_group": "Fixed",
    "pinned_group": "Pinned",
    "planarity_tolerance": 1e-4,  # metres
    "merge_tolerance": 1e-6,  # metres
}

FIXED = (True,) * 6
PINNED = (True, True, True, False, False, False)


class MeshError(ValueError):
    """The mesh cannot be turned into plates as it is."""


@dataclass
class StructuralMaterial:
    """The one material of the plates."""

    name: str
    young_modulus: float
    poisson_ratio: float
    mass_density: Optional[float] = None


def build_model(
    vertices: Sequence[Sequence[float]],
    faces: Sequence[Sequence[int]],
    thicknesses: Sequence[float],
    material: StructuralMaterial,
    hinged_edges: Iterable[Tuple[int, int]] = (),
    supports: Optional[Dict[int, Tuple[bool, ...]]] = None,
    edge_supports: Optional[Dict[Tuple[int, int], Tuple[bool, ...]]] = None,
    name: str = "Shell",
    face_names: Optional[Sequence[str]] = None,
    planarity_tolerance: float = 1e-4,
    merge_tolerance: float = 1e-6,
) -> ifcopenshell.file:
    """Write a structural analysis model of plates, one per face.

    Args:
        vertices: Vertex positions in metres.
        faces: Each face's vertex indices, in order round it.
        thicknesses: Each face's thickness in metres.
        material: The plates' material.
        hinged_edges: Pairs of vertex indices: edges about which every plate
            along them is free to rotate.
        supports: Point supports: vertex index to six booleans
            (translations x, y, z, rotations x, y, z; True where held).
            Only ``FIXED`` and ``PINNED`` are accepted.
        edge_supports: Line supports: pairs of vertex indices, edges of
            faces, to ``FIXED`` or ``PINNED`` (the same in every direction,
            so the axes of the edge do not matter). A point support at an
            end of a line support with the same condition adds nothing and
            is not written.
        name: The analysis model's name.
        face_names: Each plate's name; "Plate <n>" when left out. The face
            index goes in each plate's Description
            ("Face <n>") either way.
        planarity_tolerance: How far, in metres, a face's vertices may lie
            off its plane.
        merge_tolerance: Vertices closer than this, in metres, are taken for
            unmerged duplicates.

    Returns:
        The IFC4 file.

    Raises:
        MeshError: With every face, vertex or edge at fault.
    """
    points = np.asarray(vertices, dtype=float)
    faces = [list(f) for f in faces]
    supports = {i: tuple(c) for i, c in (supports or {}).items()}
    edge_supports = {_key(*e): tuple(c) for e, c in (edge_supports or {}).items()}
    if len(thicknesses) != len(faces):
        raise MeshError(f"{len(thicknesses)} thicknesses for {len(faces)} faces.")
    for where, condition in list(supports.items()) + list(edge_supports.items()):
        if condition not in (FIXED, PINNED):
            raise MeshError(
                f"Support at {where} must be fixed or pinned, not {condition}."
            )

    planes = _check_mesh(
        points, faces, thicknesses, planarity_tolerance, merge_tolerance
    )

    edge_faces: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for face_index, face in enumerate(faces):
        for a, b in _face_edges(face):
            edge_faces[_key(a, b)].append(face_index)
    hinged = {_key(a, b) for a, b in hinged_edges}
    for kind, edges in (("Hinged", hinged), ("Supported", set(edge_supports))):
        unknown = sorted(edges - set(edge_faces))
        if unknown:
            raise MeshError(
                f"{kind} edges that are not edges of any face: {unknown[:10]}."
            )

    writer = _Writer(name, material)
    plates = []
    for face_index, face in enumerate(faces):
        plate_name = face_names[face_index] if face_names else f"Plate {face_index}"
        plates.append(
            writer.plate(
                points,
                face,
                planes[face_index],
                thicknesses[face_index],
                plate_name,
                f"Face {face_index}",
            )
        )

    items = list(plates)
    held_by_edges: Dict[int, set] = defaultdict(set)
    for (a, b), along in sorted(edge_faces.items()):
        condition = edge_supports.get((a, b))
        if condition is not None:
            held_by_edges[a].add(condition)
            held_by_edges[b].add(condition)
        elif len(along) == 1:
            continue  # a free boundary edge
        connection = writer.edge_connection(
            points, a, b, planes[along[0]][1], condition
        )
        items.append(connection)
        for face_index in along:
            release = None
            if (a, b) in hinged:
                release = points[b] - points[a]
            writer.connect(plates[face_index], connection, planes[face_index], release)

    for index, condition in sorted(supports.items()):
        if condition in held_by_edges[index]:
            continue
        connection = writer.point_connection(points, index, condition)
        items.append(connection)
        for face_index, face in enumerate(faces):
            if index in face:
                writer.connect(plates[face_index], connection, None, None)

    ifcopenshell.api.structural.assign_structural_analysis_model(
        writer.model, products=items, structural_analysis_model=writer.analysis
    )
    return writer.model


def _key(a: int, b: int) -> Tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _face_edges(face: Sequence[int]) -> List[Tuple[int, int]]:
    return [(face[i], face[(i + 1) % len(face)]) for i in range(len(face))]


def _check_mesh(points, faces, thicknesses, planarity_tolerance, merge_tolerance):
    """Each face's plane (origin, normal, local x), or MeshError with every fault."""
    problems = []
    planes = []
    used = sorted({i for face in faces for i in face})
    if used and (used[0] < 0 or used[-1] >= len(points)):
        raise MeshError("Faces refer to vertices that do not exist.")

    for face_index, face in enumerate(faces):
        if len(face) < 3 or len(set(face)) != len(face):
            problems.append(f"face {face_index} has repeated or too few vertices")
            planes.append(None)
            continue
        if not thicknesses[face_index] or thicknesses[face_index] <= 0:
            problems.append(f"face {face_index} has no thickness")
        corners = points[face]
        # Newell's normal: right for any planar polygon, convex or not
        normal = np.zeros(3)
        for p, q in zip(corners, np.roll(corners, -1, axis=0)):
            normal += np.cross(p, q)
        area = np.linalg.norm(normal) / 2
        if area < merge_tolerance**2:
            problems.append(f"face {face_index} has no area")
            planes.append(None)
            continue
        normal /= 2 * area
        centre = corners.mean(axis=0)
        off = float(np.max(np.abs((corners - centre) @ normal)))
        if off > planarity_tolerance:
            problems.append(
                f"face {face_index} is not planar: a vertex is {off * 1000:.2f} mm "
                "off its plane"
            )
        x_axis = corners[1] - corners[0]
        x_axis -= (x_axis @ normal) * normal
        planes.append((corners[0], normal, x_axis / np.linalg.norm(x_axis)))

    # Unmerged duplicates
    order = np.lexsort(points[used].T[::-1]) if used else []
    sorted_used = [used[i] for i in order]
    duplicates = []
    for i, a in enumerate(sorted_used):
        for b in sorted_used[i + 1 :]:
            if points[b][0] - points[a][0] > merge_tolerance:
                break
            if np.linalg.norm(points[a] - points[b]) <= merge_tolerance:
                duplicates.append((a, b))
    if duplicates:
        problems.append(
            f"{len(duplicates)} pairs of vertices at the same place (Merge by "
            f"Distance in Blender), first {duplicates[:5]}"
        )

    # T-junctions: a vertex on the inside of an edge it is not an end of
    edges = {_key(a, b) for face in faces for a, b in _face_edges(face)}
    used_points = points[used]
    junctions = []
    for a, b in sorted(edges):
        start, direction = points[a], points[b] - points[a]
        length_sq = direction @ direction
        if length_sq == 0:
            continue
        t = (used_points - start) @ direction / length_sq
        near = np.linalg.norm(start + np.outer(t, direction) - used_points, axis=1)
        tolerance = max(merge_tolerance, planarity_tolerance)
        inside = (t > 1e-9) & (t < 1 - 1e-9) & (near <= tolerance)
        for i in np.nonzero(inside)[0]:
            if used[i] not in (a, b):
                junctions.append((used[i], (a, b)))
    if junctions:
        problems.append(
            f"{len(junctions)} vertices lie on an edge they are not an end of "
            "(T-junctions: the faces there do not share that edge; split it), "
            f"first (vertex, edge) {junctions[:5]}"
        )

    if problems:
        raise MeshError(
            "The mesh cannot be turned into plates:\n  " + "\n  ".join(problems)
        )
    return planes


class _Writer:
    """The IFC file and the entities shared between plates."""

    def __init__(self, name: str, material: StructuralMaterial):
        model = ifcopenshell.file(schema="IFC4")
        self.model = model
        project = ifcopenshell.api.root.create_entity(model, "IfcProject", name=name)
        metre = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
        ifcopenshell.api.unit.assign_unit(model, units=[metre])
        body = ifcopenshell.api.context.add_context(model, context_type="Model")
        self.context = ifcopenshell.api.context.add_context(
            model,
            context_type="Model",
            context_identifier="Reference",
            target_view="GRAPH_VIEW",
            parent=body,
        )
        self.analysis = ifcopenshell.api.structural.add_structural_analysis_model(model)
        self.analysis.Name = name
        ifcopenshell.api.project.assign_declaration(
            model, definitions=[self.analysis], relating_context=project
        )

        self.material = ifcopenshell.api.material.add_material(
            model, name=material.name, category="steel"
        )
        mechanical = ifcopenshell.api.pset.add_pset(
            model, product=self.material, name="Pset_MaterialMechanical"
        )
        ifcopenshell.api.pset.edit_pset(
            model,
            pset=mechanical,
            properties={
                "YoungModulus": float(material.young_modulus),
                "PoissonRatio": float(material.poisson_ratio),
            },
        )
        if material.mass_density is not None:
            common = ifcopenshell.api.pset.add_pset(
                model, product=self.material, name="Pset_MaterialCommon"
            )
            ifcopenshell.api.pset.edit_pset(
                model,
                pset=common,
                properties={"MassDensity": float(material.mass_density)},
            )
        self.plates_with_material = []
        self.vertices: Dict[int, ifcopenshell.entity_instance] = {}
        self.edges: Dict[Tuple[int, int], ifcopenshell.entity_instance] = {}

    def _placement(self):
        create = self.model.create_entity
        return create(
            "IfcLocalPlacement",
            RelativePlacement=create(
                "IfcAxis2Placement3D", create("IfcCartesianPoint", (0.0, 0.0, 0.0))
            ),
        )

    def _direction(self, vector):
        return self.model.create_entity(
            "IfcDirection",
            [float(v) for v in np.asarray(vector) / np.linalg.norm(vector)],
        )

    def _shape(self, kind, item):
        representation = self.model.create_entity(
            "IfcTopologyRepresentation", self.context, "Reference", kind, [item]
        )
        return self.model.create_entity(
            "IfcProductDefinitionShape", Representations=[representation]
        )

    def vertex(self, points, index):
        if index not in self.vertices:
            point = self.model.create_entity(
                "IfcCartesianPoint", [float(v) for v in points[index]]
            )
            self.vertices[index] = self.model.create_entity("IfcVertexPoint", point)
        return self.vertices[index]

    def edge(self, points, a, b):
        """The shared IfcEdge from the lower vertex index to the higher."""
        key = _key(a, b)
        if key not in self.edges:
            self.edges[key] = self.model.create_entity(
                "IfcEdge", self.vertex(points, key[0]), self.vertex(points, key[1])
            )
        return self.edges[key]

    def plate(self, points, face, plane, thickness, name, description):
        create = self.model.create_entity
        origin, normal, x_axis = plane
        loop = create(
            "IfcEdgeLoop",
            [
                create("IfcOrientedEdge", None, None, self.edge(points, a, b), a < b)
                for a, b in _face_edges(face)
            ],
        )
        surface = create(
            "IfcPlane",
            create(
                "IfcAxis2Placement3D",
                create("IfcCartesianPoint", [float(v) for v in origin]),
                self._direction(normal),
                self._direction(x_axis),
            ),
        )
        item = create(
            "IfcFaceSurface", [create("IfcFaceOuterBound", loop, True)], surface, True
        )
        plate = ifcopenshell.api.root.create_entity(
            self.model, "IfcStructuralSurfaceMember", predefined_type="SHELL", name=name
        )
        plate.Description = description
        plate.Thickness = float(thickness)
        plate.ObjectPlacement = self._placement()
        plate.Representation = self._shape("Face", item)
        ifcopenshell.api.material.assign_material(
            self.model, products=[plate], type="IfcMaterial", material=self.material
        )
        return plate

    def edge_connection(self, points, a, b, normal, condition):
        """A curve connection along an edge, a line support with a condition."""
        connection = ifcopenshell.api.root.create_entity(
            self.model, "IfcStructuralCurveConnection", name=f"Edge {a}-{b}"
        )
        connection.ObjectPlacement = self._placement()
        # Local z on the side of the first face's normal, square to the edge
        connection.Axis = self._direction(normal)
        connection.Representation = self._shape("Edge", self.edge(points, a, b))
        if condition is not None:
            connection.AppliedCondition = self._edge_condition("Support", condition)
        return connection

    def point_connection(self, points, index, condition):
        create = self.model.create_entity
        connection = ifcopenshell.api.root.create_entity(
            self.model, "IfcStructuralPointConnection", name=f"Vertex {index}"
        )
        connection.ObjectPlacement = self._placement()
        connection.Representation = self._shape("Vertex", self.vertex(points, index))
        connection.AppliedCondition = create(
            "IfcBoundaryNodeCondition",
            "Support",
            *[create("IfcBoolean", bool(held)) for held in condition],
        )
        return connection

    def _edge_condition(self, name, held):
        create = self.model.create_entity
        return create(
            "IfcBoundaryEdgeCondition",
            name,
            *[create("IfcBoolean", bool(flag)) for flag in held],
        )

    def connect(self, plate, connection, plane, release):
        """Join a plate to a connection, released about ``release`` if given.

        The relation's ConditionCoordinateSystem is in the plate's own axes
        (those of its face's plane), with local x along the edge.
        """
        relation = ifcopenshell.api.structural.add_structural_member_connection(
            self.model,
            relating_structural_member=plate,
            related_structural_connection=connection,
        )
        if release is None:
            return relation
        _, normal, x_axis = plane
        axes = np.array([x_axis, np.cross(normal, x_axis), normal])
        local_edge = axes @ (release / np.linalg.norm(release))
        create = self.model.create_entity
        relation.ConditionCoordinateSystem = create(
            "IfcAxis2Placement3D",
            create("IfcCartesianPoint", (0.0, 0.0, 0.0)),
            self._direction((0.0, 0.0, 1.0)),
            self._direction(local_edge),
        )
        relation.AppliedCondition = self._edge_condition(
            "Hinge", (True, True, True, False, True, True)
        )
        return relation


# Blender -------------------------------------------------------------------


def _blender_arguments(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="blender file.blend --background --python mesh_to_structural.py --",
        description="Turn a mesh of planar faces into IFC structural plates.",
    )
    parser.add_argument("--object", default=SETTINGS["object"])
    parser.add_argument("--output", default=SETTINGS["output"])
    parser.add_argument("--name", default=SETTINGS["name"])
    parser.add_argument("--thickness", type=float, default=SETTINGS["thickness"])
    parser.add_argument("--material-name", default=SETTINGS["material_name"])
    parser.add_argument("--young", type=float, default=SETTINGS["young"])
    parser.add_argument("--poisson", type=float, default=SETTINGS["poisson"])
    parser.add_argument("--density", type=float, default=SETTINGS["density"])
    parser.add_argument(
        "--hinge-mark",
        choices=("sharp", "seam", "attribute", "none"),
        default=SETTINGS["hinge_mark"],
    )
    parser.add_argument("--fixed-group", default=SETTINGS["fixed_group"])
    parser.add_argument("--pinned-group", default=SETTINGS["pinned_group"])
    parser.add_argument(
        "--planarity-tolerance", type=float, default=SETTINGS["planarity_tolerance"]
    )
    parser.add_argument(
        "--merge-tolerance", type=float, default=SETTINGS["merge_tolerance"]
    )
    arguments = parser.parse_args(argv)
    if arguments.young is None or arguments.poisson is None:
        parser.error("--young and --poisson are required (SETTINGS in the Text Editor)")
    return arguments


def blender_main(argv: List[str]) -> str:
    """Convert a Blender mesh object; return the path written."""
    import os

    import bpy

    arguments = _blender_arguments(argv)
    obj = (
        bpy.data.objects[arguments.object]
        if arguments.object
        else bpy.context.active_object
    )
    if obj is None or obj.type != "MESH":
        raise MeshError("Name a mesh object with --object, or make one active.")

    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        scale = bpy.context.scene.unit_settings.scale_length or 1.0
        matrix = obj.matrix_world
        # Blender keeps single-precision coordinates: write the shortest
        # decimal of each (0.4, not 0.4000000059604645)
        vertices = [
            tuple(
                float(np.format_float_positional(np.float32(c))) for c in matrix @ v.co
            )
            for v in mesh.vertices
        ]
        if scale != 1.0:
            vertices = [tuple(scale * c for c in v) for v in vertices]
        faces = [list(p.vertices) for p in mesh.polygons]

        attribute = mesh.attributes.get("thickness")
        if attribute is not None and attribute.domain != "FACE":
            raise MeshError("The attribute 'thickness' must be on faces.")
        thicknesses = []
        for polygon in mesh.polygons:
            value = None
            if attribute is not None:
                value = attribute.data[polygon.index].value
            elif polygon.material_index < len(obj.material_slots):
                material = obj.material_slots[polygon.material_index].material
                if material is not None and "thickness" in material:
                    value = float(material["thickness"])
            if not value:
                value = arguments.thickness
            thicknesses.append(value)
        missing = [i for i, t in enumerate(thicknesses) if not t]
        if missing:
            raise MeshError(
                f"{len(missing)} faces have no thickness (first {missing[:10]}): "
                "give --thickness, a 'thickness' face attribute or a 'thickness' "
                "custom property on their materials."
            )

        def marked_edges(attribute_name):
            """Edges whose boolean edge attribute is set."""
            found = mesh.attributes.get(attribute_name)
            if found is None:
                return []
            if found.domain != "EDGE" or found.data_type != "BOOLEAN":
                raise MeshError(
                    f"The attribute '{attribute_name}' must be a boolean on edges."
                )
            return [tuple(e.vertices) for e in mesh.edges if found.data[e.index].value]

        if arguments.hinge_mark == "attribute":
            hinged = marked_edges("hinge")
        elif arguments.hinge_mark == "none":
            hinged = []
        else:
            flag = "use_edge_sharp" if arguments.hinge_mark == "sharp" else "use_seam"
            hinged = [tuple(e.vertices) for e in mesh.edges if getattr(e, flag)]

        edge_supports = {}
        for attribute_name, condition in (
            ("support_fixed", FIXED),
            ("support_pinned", PINNED),
        ):
            for edge in marked_edges(attribute_name):
                if edge in edge_supports and edge_supports[edge] != condition:
                    raise MeshError(f"Edge {edge} is both fixed and pinned.")
                edge_supports[edge] = condition

        supports = {}
        for group_name, condition in (
            (arguments.fixed_group, FIXED),
            (arguments.pinned_group, PINNED),
        ):
            group = obj.vertex_groups.get(group_name)
            if group is None:
                continue
            for vertex in mesh.vertices:
                if any(g.group == group.index and g.weight > 0 for g in vertex.groups):
                    if vertex.index in supports and supports[vertex.index] != condition:
                        raise MeshError(
                            f"Vertex {vertex.index} is in both {arguments.fixed_group} "
                            f"and {arguments.pinned_group}."
                        )
                    supports[vertex.index] = condition
    finally:
        evaluated.to_mesh_clear()

    material = StructuralMaterial(
        arguments.material_name, arguments.young, arguments.poisson, arguments.density
    )
    model = build_model(
        vertices,
        faces,
        thicknesses,
        material,
        hinged_edges=hinged,
        supports=supports,
        edge_supports=edge_supports,
        name=arguments.name or obj.name,
        face_names=[f"{obj.name} face {i}" for i in range(len(faces))],
        planarity_tolerance=arguments.planarity_tolerance,
        merge_tolerance=arguments.merge_tolerance,
    )
    output = arguments.output
    if not output:
        blend = bpy.data.filepath
        if not blend:
            raise MeshError("Give --output: the .blend file has not been saved.")
        output = os.path.splitext(blend)[0] + "_structural.ifc"
    model.write(output)
    print(
        f"Wrote {output}: {len(faces)} plates, "
        f"{len(model.by_type('IfcStructuralCurveConnection'))} edge connections, "
        f"{len(hinged)} hinged edges, {len(edge_supports)} supported edges, "
        f"{len(supports)} supported vertices"
    )
    return output


if __name__ == "__main__":
    import importlib.util

    if importlib.util.find_spec("bpy") is None:
        sys.exit("Run this in Blender, or import build_model() from it.")
    blender_main(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
