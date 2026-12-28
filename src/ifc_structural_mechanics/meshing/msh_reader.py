"""Read a Gmsh mesh file through the gmsh Python API (am7w).

The writer once read the ``.msh`` with meshio, which is no longer maintained
(Fedora dropped it). This gives the same data in the same order meshio gave:
the nodes in the order of their tags, numbered from 0; a block of cells for each
element type of each geometry entity, in the order of the entities; the
physical group of each block's cells (``cell_data["gmsh:physical"]``, 0 for
none); and the physical groups by name (``field_data``, ``{name: [tag, dim]}``).
"""

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple, Union

import gmsh
import numpy as np

from ..utils.error_handling import MeshingError

# Gmsh element types by number, under meshio's names (the writer's
# ELEMENT_TYPE_MAPPING); the order of the nodes is Gmsh's for each
GMSH_ELEMENT_TYPES = {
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
class CellBlock:
    """The cells of one element type: ``data`` holds a row of node indices each."""

    type: str
    data: np.ndarray


class Mesh:
    """Nodes, cell blocks and physical groups of a mesh.

    Args:
        points: An array of node coordinates, a row each.
        cells: Cell blocks, or ``(type, data)`` pairs.
        cell_data: Per cell block arrays by name: ``"gmsh:physical"``.
        field_data: ``{name: [tag, dim]}`` of the physical groups.
    """

    def __init__(
        self,
        points: Sequence,
        cells: Sequence[Union[CellBlock, Tuple[str, Sequence]]],
        cell_data: Dict[str, List[np.ndarray]] = None,
        field_data: Dict[str, List[int]] = None,
    ):
        self.points = np.asarray(points, dtype=float)
        self.cells = [
            (
                block
                if isinstance(block, CellBlock)
                else CellBlock(block[0], np.asarray(block[1], dtype=int))
            )
            for block in cells
        ]
        self.cell_data = dict(cell_data or {})
        self.field_data = dict(field_data or {})


def read_msh(path: str) -> Mesh:
    """Read a mesh file Gmsh wrote.

    Read into a model of its own, so that a Gmsh session already open keeps its
    current model; Gmsh is started for the reading and stopped after when it
    is not running.

    Raises:
        MeshingError: ``E-MSH-001`` if Gmsh cannot read the file.
    """
    started = not gmsh.isInitialized()
    if started:
        gmsh.initialize()
        gmsh.option.setNumber("General.Terminal", 0)
    previous = gmsh.model.getCurrent()
    gmsh.model.add("ism-read-msh")
    try:
        try:
            gmsh.merge(path)
        except Exception as error:
            raise MeshingError(
                f"Gmsh cannot read the mesh file {path}: {error}", code="E-MSH-001"
            ) from error
        return _current_mesh()
    finally:
        gmsh.model.remove()
        if started:
            gmsh.finalize()
        elif previous:
            gmsh.model.setCurrent(previous)


def _current_mesh() -> Mesh:
    """The mesh of the current Gmsh model."""
    node_tags, coords, _ = gmsh.model.mesh.getNodes()
    node_tags = np.asarray(node_tags, dtype=np.int64)
    points = np.asarray(coords, dtype=float).reshape(-1, 3)
    # Gmsh lists the nodes by entity; numbered in the order of their tags, as
    # in the file Gmsh wrote
    order = np.argsort(node_tags, kind="stable")
    node_tags, points = node_tags[order], points[order]
    # Node tags to their place in the file
    index = np.full(int(node_tags.max()) + 1 if len(node_tags) else 1, -1, np.int64)
    index[node_tags] = np.arange(len(node_tags))

    cells: List[CellBlock] = []
    physical: List[np.ndarray] = []
    for dim, tag in gmsh.model.getEntities():
        groups = gmsh.model.getPhysicalGroupsForEntity(dim, tag)
        group = int(groups[0]) if len(groups) else 0
        types, _, element_nodes = gmsh.model.mesh.getElements(dim, tag)
        for element_type, nodes in zip(types, element_nodes):
            name = GMSH_ELEMENT_TYPES.get(int(element_type))
            if name is None:
                raise MeshingError(
                    f"The mesh has elements of Gmsh type {int(element_type)}, "
                    "which the analysis does not read.",
                    code="E-MSH-001",
                )
            per = gmsh.model.mesh.getElementProperties(int(element_type))[3]
            data = index[np.asarray(nodes, dtype=np.int64)].reshape(-1, per)
            cells.append(CellBlock(name, data))
            physical.append(np.full(len(data), group, dtype=int))

    field_data = {
        gmsh.model.getPhysicalName(dim, tag): [int(tag), int(dim)]
        for dim, tag in gmsh.model.getPhysicalGroups()
        if gmsh.model.getPhysicalName(dim, tag)
    }
    return Mesh(points, cells, {"gmsh:physical": physical}, field_data)
