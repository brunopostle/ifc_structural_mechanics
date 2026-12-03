"""Surface members whose outlines nearly meet (510, E-MSH-008).

balrobs' portal of shell plates: column webs drawn up to a corner of the
rafter web they overlap, a hundredth of a millimetre off. Gmsh keeps both
points and meshes the gap with slivers, and CalculiX stopped with "ERROR in
gen3dnor: size of estimated", naming no member. The writer now stops first
and names them.
"""

from pathlib import Path

import ifcopenshell
import ifcopenshell.guid
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

SLAB = (
    Path(__file__).parents[2]
    / "examples"
    / "analysis-models"
    / "ifcFiles"
    / "slab_01.ifc"
)
SLAB_GUID = "3qaNpNbVT2Kf8aKyv$kyqF"


def _with_a_plate(tmp_path, gap: float):
    """slab_01 (5 m x 3 m) with a coplanar plate over part of it, its corner
    ``gap`` above the slab's corner at (5, 3) and its edge from there running
    back into the slab at 45 degrees."""
    model = ifcopenshell.open(str(SLAB))
    slab = model.by_type("IfcStructuralSurfaceMember")[0]
    representation = slab.Representation.Representations[0]
    corners = [(2.5, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 3.0 + gap, 0.0)]
    corners.append((2.5, 0.5 + gap, 0.0))
    vertices = [
        model.create_entity(
            "IfcVertexPoint", model.create_entity("IfcCartesianPoint", corner)
        )
        for corner in corners
    ]
    edges = [
        model.create_entity(
            "IfcOrientedEdge",
            None,
            None,
            model.create_entity("IfcEdge", vertices[i], vertices[(i + 1) % 4]),
            True,
        )
        for i in range(4)
    ]
    face = model.create_entity(
        "IfcFaceSurface",
        [
            model.create_entity(
                "IfcFaceBound", model.create_entity("IfcEdgeLoop", edges), True
            )
        ],
        representation.Items[0].FaceSurface,
        True,
    )
    shape = model.create_entity(
        "IfcProductDefinitionShape",
        None,
        None,
        [
            model.create_entity(
                "IfcTopologyRepresentation",
                representation.ContextOfItems,
                "Reference",
                "Face",
                [face],
            )
        ],
    )
    plate = model.create_entity(
        "IfcStructuralSurfaceMember",
        ifcopenshell.guid.new(),
        slab.OwnerHistory,
        "Plate",
        None,
        None,
        slab.ObjectPlacement,
        shape,
        "SHELL",
        0.2,
    )
    for relation in model.get_inverse(slab):
        if relation.is_a("IfcRelAssignsToGroup") or relation.is_a(
            "IfcRelAssociatesMaterial"
        ):
            relation.RelatedObjects = list(relation.RelatedObjects) + [plate]
    path = tmp_path / f"plate_{gap:g}.ifc"
    model.write(str(path))
    return str(path), plate.GlobalId


def test_a_corner_a_hundredth_of_a_millimetre_off_is_named(tmp_path):
    path, plate = _with_a_plate(tmp_path, 5e-6)
    result = analyze_ifc(path, str(tmp_path / "out"), gravity=True)
    assert result["status"] == "failed"
    [error] = result["errors"]
    assert error["code"] == "E-MSH-008"
    assert "(5, 3, 0)" in error["message"]
    assert sorted(error["ifc_guids"]) == sorted([plate, SLAB_GUID])


@pytest.mark.loads_differ
def test_the_same_plate_on_the_corner_is_analysed(tmp_path):
    path, plate = _with_a_plate(tmp_path, 0.0)
    result = analyze_ifc(path, str(tmp_path / "out"), gravity=True)
    assert result["status"] == "success", result["errors"]
    codes = [w["code"] for w in result["warnings"]]
    assert "W-MSH-001" in codes
    # The mesh has one layer where the two lie: the plate's weight is not in
    # it, and the self-weight check says so (h0j)
    [weight] = [w for w in result["warnings"] if w["code"] == "W-LOD-015"]
    assert plate in weight["ifc_guids"]
