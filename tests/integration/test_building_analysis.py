"""
Regression test: End-to-end building model analysis.

Runs building_02 through the full pipeline (extract → mesh → write → solve → parse)
and checks that results are physically reasonable. This catches catastrophic
regressions like the mesh disconnectivity bug (6.74e+11 m displacements).

Also includes a faster slab_01 test for use without the @slow marker.
"""

import logging
import math
import os
import shutil

import ifcopenshell
import numpy as np
import pytest

from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

logger = logging.getLogger(__name__)

IFC_MODELS_DIR = os.path.join("examples", "analysis-models", "ifcFiles")

CCX_AVAILABLE = shutil.which("ccx") is not None

SLAB_01 = os.path.join(IFC_MODELS_DIR, "slab_01.ifc")
BUILDING_01 = os.path.join(IFC_MODELS_DIR, "building_01.ifc")
BUILDING_02 = os.path.join(IFC_MODELS_DIR, "building_02.ifc")


def _max_displacement(result: dict) -> float:
    """Largest nodal displacement magnitude over all load cases, in metres."""
    displacements = result["parsed_results"]["displacement"]
    assert displacements, "No displacement results were parsed"
    return max(r.get_magnitude() for r in displacements)


def _total_reaction(result: dict) -> np.ndarray:
    """Sum of reaction force vectors over all parsed reaction records, in N."""
    reactions = result["parsed_results"]["reaction"]
    assert reactions, "No reaction results were parsed"
    return np.sum([r.get_forces() for r in reactions], axis=0)


def _get_ifc_path(path: str) -> str:
    if not os.path.exists(path):
        pytest.skip(f"IFC file not found: {path}")
    return path


@pytest.mark.skipif(not CCX_AVAILABLE, reason="CalculiX (ccx) not installed")
class TestSlabAnalysis:
    """End-to-end test for slab_01 (simpler, faster than building)."""

    @pytest.fixture(scope="class")
    def slab_result(self, tmp_path_factory):
        return analyze_ifc(
            ifc_path=_get_ifc_path(SLAB_01),
            output_dir=str(tmp_path_factory.mktemp("slab_01")),
            mesh_size=0.5,
        )

    def test_slab_analysis_succeeds(self, slab_result):
        """slab_01 analysis should succeed."""
        assert (
            slab_result["status"] == "success"
        ), f"Analysis failed: {slab_result.get('errors', [])}"

    def test_slab_displacement_reasonable(self, slab_result):
        """slab_01 deflects under self-weight by a fraction of a millimetre."""
        max_disp = _max_displacement(slab_result)
        logger.info(f"slab_01 max displacement: {max_disp:.6f} m")
        assert 1e-5 < max_disp < 1e-2

    def test_slab_reactions_balance_self_weight(self, slab_result):
        """slab_01 reactions equal its weight: 5 x 3 x 0.2 m at 7.8 kg/m3.

        The IFC material is deliberately light (7.8 kg/m3, E = 210 MPa); a
        reaction in the hundreds of kN means the default steel was used.
        CalculiX omits the load that lands on restrained nodes, hence the
        loose lower bound at this mesh size.
        """
        total = _total_reaction(slab_result)
        logger.info(f"slab_01 total reaction: {total} N")
        weight = 5.0 * 3.0 * 0.2 * 7.8 * 9.81
        assert 0.85 * weight < total[2] <= 1.001 * weight
        assert abs(total[0]) < 1.0 and abs(total[1]) < 1.0


def _nodes_and_rigid_links(inp_path: str):
    """Node positions and the node pairs of the rigid links of an input file."""
    nodes, links, block = {}, [], None
    with open(inp_path) as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("*"):
                keyword = line.upper()
                if keyword == "*NODE" or keyword.startswith("*NODE,"):
                    block = "nodes"
                elif keyword.startswith("*ELEMENT") and "RIGID_LINK" in keyword:
                    block = "links"
                else:
                    block = None
            elif block == "nodes" and line:
                number, *position = line.split(",")
                nodes[int(number)] = tuple(float(v) for v in position[:3])
            elif block == "links" and line:
                _, first, second = (int(v) for v in line.split(",")[:3])
                links.append((first, second))
    return nodes, links


def _eccentric_ends(ifc_path: str, inp_path: str):
    """Whether the rigid links join every eccentric member end to its joint.

    Returns the number of `IfcRelConnectsWithEccentricity` in the file, the
    (member, connection) names of the ends that are not joined, and the names
    of the connections that no member reaches. Such a connection has no node:
    the links run from the nearest of its member ends to the others, one
    fewer than there are ends, and they are as rigid a joint as links to a
    node at the connection would be.
    """
    nodes, links = _nodes_and_rigid_links(inp_path)

    def key(point):
        return tuple(round(c, 5) for c in point)

    group = {}

    def find(point):
        while group.get(point, point) != point:
            point = group[point]
        return point

    for first, second in links:
        group[find(key(nodes[first]))] = find(key(nodes[second]))
    in_mesh = {key(position) for position in nodes.values()}

    def metres(vertex):
        return tuple(c / 1000.0 for c in vertex.VertexGeometry.Coordinates)

    ends_at = {}
    # The file must outlive its entities, or they are deleted with it
    model = ifcopenshell.open(ifc_path)
    relations = model.by_type("IfcRelConnectsWithEccentricity")
    for relation in relations:
        member = relation.RelatingStructuralMember
        connection = relation.RelatedStructuralConnection
        edge = member.Representation.Representations[0].Items[0]
        joint = metres(connection.Representation.Representations[0].Items[0])
        end = min(
            (metres(edge.EdgeStart), metres(edge.EdgeEnd)),
            key=lambda point: math.dist(point, joint),
        )
        assert 0.1 < math.dist(end, joint) < 1.0
        ends_at.setdefault((connection.Name, key(joint)), []).append(
            (member.Name, key(end))
        )

    unjoined, hubs = [], []
    for (connection, joint), ends in ends_at.items():
        if joint in in_mesh:
            target = find(joint)
        else:
            hubs.append(connection)
            target = find(ends[0][1])
            if len(ends) < 2:
                unjoined.append((ends[0][0], connection))
        for member, end in ends:
            if end not in in_mesh or find(end) != target:
                unjoined.append((member, connection))
    return len(relations), unjoined, sorted(hubs)


@pytest.mark.skipif(not CCX_AVAILABLE, reason="CalculiX (ccx) not installed")
class TestBuilding01Joints:
    """building_01 has rigid end zones: members that stop short of their joint.

    Its columns end 450 or 600 mm below the joint and its beams 225 mm from
    the column axis, each with an `IfcRelConnectsWithEccentricity`. Two beams
    lie wholly inside longer ones, which once cost the four beams framing in
    beside them their end element, and with it their joint (`aiz.87`).
    """

    # Three of its overlapped members take no part (W-MSH-002), so the
    # self-weight given to the solver is 1.4% short of the file's (W-LOD-015)
    @pytest.mark.loads_differ
    def test_every_member_end_is_joined_to_its_connection(self, tmp_path):
        ifc_path = _get_ifc_path(BUILDING_01)
        output_dir = str(tmp_path / "building_01")
        result = analyze_ifc(ifc_path, output_dir, mesh_size=1.0)
        assert result["status"] == "success", result.get("errors")

        inp_path = os.path.join(output_dir, "analysis.inp")
        relations, unjoined, hubs = _eccentric_ends(ifc_path, inp_path)
        assert relations == 48
        assert not unjoined
        # Every joint has a member that reaches it: a link for each end
        assert not hubs
        assert len(_nodes_and_rigid_links(inp_path)[1]) == 48


@pytest.mark.slow
class TestBuildingAnalysis:
    """End-to-end regression test for building_02 (shared session run)."""

    def test_building_analysis_succeeds(self, building_02_run):
        """building_02 analysis should succeed."""
        result, _ = building_02_run
        assert (
            result["status"] == "success"
        ), f"Analysis failed: {result.get('errors', [])}"

    def test_every_member_end_is_joined_to_its_connection(self, building_02_run):
        """Its 117 eccentric ends are all joined, with 115 links (`aiz.88`).

        Connections 48 and 49 have four members each and none reaches them:
        the end of a beam 150 mm away is the joint, and the other three are
        linked to it.
        """
        _, output_dir = building_02_run
        inp_path = os.path.join(output_dir, "analysis.inp")
        relations, unjoined, hubs = _eccentric_ends(
            _get_ifc_path(BUILDING_02), inp_path
        )
        assert relations == 117
        assert not unjoined
        assert hubs == ["48", "49"]
        assert len(_nodes_and_rigid_links(inp_path)[1]) == 115

    def test_building_displacement_reasonable(self, building_02_run):
        """building_02 max displacement should be < 1.0m (not kilometres)."""
        result, _ = building_02_run
        max_disp = _max_displacement(result)
        logger.info(f"building_02 max displacement: {max_disp:.4f} m")
        assert 0 < max_disp < 1.0

    def test_building_reactions_plausible(self, building_02_run):
        """building_02 reactions carry a building's worth of vertical load."""
        result, _ = building_02_run
        total = _total_reaction(result)
        logger.info(f"building_02 total reaction: {total} N")
        assert abs(total[2]) > 1e6
