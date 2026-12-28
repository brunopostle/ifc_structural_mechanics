"""The mesh file read through the gmsh API, as meshio read it (am7w)."""

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from ifc_structural_mechanics.meshing.msh_reader import Mesh, read_msh  # noqa: E402
from ifc_structural_mechanics.utils.error_handling import MeshingError  # noqa: E402

# Two named groups; the end nodes are on point entities Gmsh lists first
MSH = """\
$MeshFormat
2.2 0 8
$EndMeshFormat
$PhysicalNames
2
1 1 "B1"
1 2 "B1||B2"
$EndPhysicalNames
$Nodes
5
1 0.0 0.0 0.0
2 0.5 0.0 0.0
3 1.0 0.0 0.0
4 1.5 0.0 0.0
5 2.0 0.0 0.0
$EndNodes
$Elements
5
1 15 2 0 1 1
2 15 2 0 2 5
3 8 2 1 1 1 3 2
4 8 2 2 2 3 5 4
5 1 2 0 3 1 5
$EndElements
"""


@pytest.fixture
def msh(tmp_path):
    path = tmp_path / "mesh.msh"
    path.write_text(MSH)
    return str(path)


def test_nodes_in_the_order_of_their_tags(msh):
    mesh = read_msh(msh)
    assert mesh.points[:, 0].tolist() == [0.0, 0.5, 1.0, 1.5, 2.0]


def test_blocks_by_entity_with_their_groups(msh):
    mesh = read_msh(msh)
    blocks = [(b.type, b.data.tolist()) for b in mesh.cells]
    assert blocks == [
        ("vertex", [[0]]),
        ("vertex", [[4]]),
        # Gmsh's order, ends then middle; the writer reorders them
        ("line3", [[0, 2, 1]]),
        ("line3", [[2, 4, 3]]),
        ("line", [[0, 4]]),
    ]
    assert [t.tolist() for t in mesh.cell_data["gmsh:physical"]] == [
        [0],
        [0],
        [1],
        [2],
        [0],
    ]
    assert mesh.field_data == {"B1": [1, 1], "B1||B2": [2, 1]}


def test_gmsh_is_left_as_it_was(msh):
    assert not gmsh.isInitialized()
    read_msh(msh)
    assert not gmsh.isInitialized()
    gmsh.initialize()
    try:
        gmsh.model.add("meshing")
        read_msh(msh)
        assert gmsh.model.getCurrent() == "meshing"
        assert "ism-read-msh" not in gmsh.model.list()
    finally:
        gmsh.finalize()


def test_unreadable_file_is_a_meshing_error(tmp_path):
    path = tmp_path / "broken.msh"
    path.write_text("not a mesh\n")
    with pytest.raises(MeshingError) as error:
        read_msh(str(path))
    assert error.value.code == "E-MSH-001"
    assert not gmsh.isInitialized()


def test_mesh_takes_pairs_of_type_and_cells():
    mesh = Mesh(np.zeros((2, 3)), [("line", [[0, 1]])])
    assert mesh.cells[0].type == "line"
    assert mesh.cells[0].data.tolist() == [[0, 1]]
    assert mesh.cell_data == {} and mesh.field_data == {}
