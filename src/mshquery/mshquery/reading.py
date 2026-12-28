"""Read a Gmsh .msh file through the gmsh Python API.

Apart from the library's own reader on purpose, as mshquery shares no code
with it. Nodes are numbered from 1 in the order of their tags and elements from 1
across the blocks, a block for each element type of each geometry entity, in
the order of the entities.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# Gmsh element types by number, by their usual names
ELEMENT_TYPES = {
    1: "line",
    2: "triangle",
    3: "quad",
    4: "tetra",
    5: "hexahedron",
    6: "wedge",
    7: "pyramid",
    8: "line3",
    9: "triangle6",
    10: "quad9",
    11: "tetra10",
    15: "vertex",
    16: "quad8",
}


@dataclass
class Block:
    """The elements of one type in one entity: a row of 0-based node indices each."""

    type: str
    data: np.ndarray


@dataclass
class Mesh:
    """What mshquery reads of a mesh file.

    ``field_data`` is ``{name: (tag, dim)}`` of the named physical groups, and
    ``cell_sets`` ``{name: [mask for each block]}``, which elements are in each.
    """

    points: np.ndarray
    cells: list[Block]
    field_data: dict[str, tuple[int, int]] = field(default_factory=dict)
    cell_sets: dict[str, list[np.ndarray]] = field(default_factory=dict)


def read(path: str) -> Mesh:
    """Read a mesh file with Gmsh, started for it and stopped after."""
    import gmsh

    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.merge(path)
        return _mesh(gmsh)
    finally:
        gmsh.finalize()


def _mesh(gmsh) -> Mesh:
    tags, coords, _ = gmsh.model.mesh.getNodes()
    tags = np.asarray(tags, dtype=np.int64)
    points = np.asarray(coords, dtype=float).reshape(-1, 3)
    order = np.argsort(tags, kind="stable")  # Gmsh lists them by entity
    tags, points = tags[order], points[order]
    index = np.full(int(tags.max()) + 1 if len(tags) else 1, -1, dtype=np.int64)
    index[tags] = np.arange(len(tags))

    names = {
        (dim, tag): gmsh.model.getPhysicalName(dim, tag)
        for dim, tag in gmsh.model.getPhysicalGroups()
    }
    names = {key: name for key, name in names.items() if name}

    cells: list[Block] = []
    groups_of_block: list[set[str]] = []
    for dim, tag in gmsh.model.getEntities():
        groups = {
            names[(dim, int(group))]
            for group in gmsh.model.getPhysicalGroupsForEntity(dim, tag)
            if (dim, int(group)) in names
        }
        types, _, element_nodes = gmsh.model.mesh.getElements(dim, tag)
        for element_type, nodes in zip(types, element_nodes):
            element_type = int(element_type)
            per = gmsh.model.mesh.getElementProperties(element_type)[3]
            name = ELEMENT_TYPES.get(element_type, f"gmsh{element_type}")
            data = index[np.asarray(nodes, dtype=np.int64)].reshape(-1, per)
            cells.append(Block(name, data))
            groups_of_block.append(groups)

    cell_sets = {
        name: [
            np.full(len(block.data), name in groups, dtype=bool)
            for block, groups in zip(cells, groups_of_block)
        ]
        for name in names.values()
    }
    field_data = {name: (tag, dim) for (dim, tag), name in names.items()}
    return Mesh(points, cells, field_data, cell_sets)
