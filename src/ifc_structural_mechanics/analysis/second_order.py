"""Second-order runs: their loads and their imperfect geometry (cmk6).

Each load combination with ``second_order`` (``ifc/second_order.py``) is
solved by itself after the first-order analysis: the same model, its nodes
moved by the imperfections, one ``*STEP, NLGEOM`` with its load cases times
their factors, in a directory of its own. Its results replace the sum of its
load cases' that a first-order combination has. Only combinations: a
nonlinear result cannot be added to others, so second order is for the loads
that act together, and a load case by itself is a combination of it alone.

CalculiX's NLGEOM is large-deformation analysis, which for the small
rotations of a structure in service is second-order theory (measured on a
pin-ended column against e0 / (1 - N / Ncr) to 0.5% at 0.8 Ncr,
``docs/design/known_limitations.md``). Above the critical load it finds the
large deflection the structure takes, not a failure.
"""

import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from ..domain.second_order import SecondOrder, second_order_of
from ..utils.error_handling import AnalysisError
from .buckling_loads import (
    BucklingLoadSet,
    _combination_names,
    _combination_set,
)

#: Load increments of a second-order step: CalculiX starts with a tenth of the
#: load and takes no more than that at a time, so the path to the load is
#: followed (measured on the column: one increment of the whole load finds the
#: same answer at 0.3 Ncr, and may jump past a limit point)
INCREMENT = 0.1


def second_order_sets(model: Any) -> List[Tuple[BucklingLoadSet, SecondOrder]]:
    """The load combinations analysed to second order, each as the set of
    loads its run applies, with its settings.

    A combination none of whose load cases has loads has no run, as it has
    no first-order results (``W-LOD-004``).

    Raises:
        AnalysisError: ``E-LOD-017`` for one with support displacements or
            temperature loads whose imperfection is a buckling mode: the
            buckling run of its loads cannot take them.
    """
    cases = [g for g in model.load_groups if g.is_load_case and g.has_actions]
    by_id = {g.id: g for g in cases}
    sets: List[Tuple[BucklingLoadSet, SecondOrder]] = []
    for combination, name in _combination_names(model):
        settings = second_order_of(combination)
        if settings is None:
            continue
        found = _combination_set(combination, name, by_id)
        if found is not None:
            sets.append((found, settings))
    for load_set, settings in sets:
        if not settings.buckling_amplitude:
            continue
        groups = [by_id[g] for g in load_set.factors]
        moved = [d.id for g in groups for d in g.support_displacements]
        heated = [t.id for g in groups for t in g.temperature_loads]
        if moved or heated:
            first = (moved or heated)[0]
            raise AnalysisError(
                f"{load_set.name} takes the shape of a buckling mode of its "
                "loads as its imperfection, and has "
                + (f"{len(moved)} support displacement(s) " if moved else "")
                + ("and " if moved and heated else "")
                + (f"{len(heated)} temperature load(s) " if heated else "")
                + f"(the first is {first}), which a buckling analysis does "
                "not take: CalculiX scales the loads of a buckling step, not "
                "what its supports or temperatures are given.",
                code="E-LOD-017",
                ifc_guids=[load_set.ifc_guid or ""] + moved + heated,
            )
    return sets


def member_axes(
    geometry: Any, frame: Optional[Sequence[Sequence[float]]]
) -> Optional[Dict[str, List[float]]]:
    """A curve member's axes, as ``section_axes`` in results.json gives them.

    ``x`` runs from the first point of the member's geometry to the last;
    ``1`` is the section's first direction, as analysed (the second of the
    element's ``beam_section_frames``), made square to ``x``; ``2 = x cross
    1``. None without a frame or a length.
    """
    if frame is None or not isinstance(geometry, (list, tuple)):
        return None
    try:
        x = [float(b) - float(a) for a, b in zip(geometry[0], geometry[-1])]
    except (TypeError, ValueError, IndexError):
        return None
    length = math.sqrt(sum(v * v for v in x))
    if length < 1e-12:
        return None
    x = [v / length for v in x]
    d1 = [float(v) for v in frame[1]]
    dot = sum(a * b for a, b in zip(x, d1))
    d1 = [a - dot * b for a, b in zip(d1, x)]
    norm = math.sqrt(sum(v * v for v in d1))
    if norm < 1e-9:
        return None
    d1 = [v / norm for v in d1]
    d2 = [
        x[1] * d1[2] - x[2] * d1[1],
        x[2] * d1[0] - x[0] * d1[2],
        x[0] * d1[1] - x[1] * d1[0],
    ]
    return {"x": x, "1": d1, "2": d2}


#: How close a node of the second-order run must be to the node of the
#: buckling run of the same number, relative to its distance from the origin
#: (1 m at least): the same mesh, its input file's ``*NODE`` written to seven
#: figures
SAME_NODE = 1e-6


@dataclass
class ModeShape:
    """A buckling mode as an imperfection: how far it moves each node.

    Attributes:
        mode: Its number in the buckling run.
        factor: Its buckling factor.
        amplitude_m: ``BucklingAmplitude``: how far the node it moves most
            is moved, signed.
        input_file: The buckling run's input file, relative to the output
            directory.
        positions: Each node's position in the buckling run.
        offsets: How far each node is moved: the mode scaled to the
            amplitude.
    """

    mode: int
    factor: float
    amplitude_m: float
    input_file: str
    positions: Dict[int, np.ndarray] = field(default_factory=dict)
    offsets: Dict[int, np.ndarray] = field(default_factory=dict)

    def record(self) -> Dict[str, Any]:
        """What results.json says of it."""
        return {
            "mode": self.mode,
            "factor": self.factor,
            "amplitude_m": self.amplitude_m,
            "input_file": self.input_file,
        }


def buckling_mode_shape(
    inp_file: str,
    frd_file: str,
    dat_file: str,
    settings: SecondOrder,
    name: str,
    input_file: str,
    ifc_guid: Optional[str] = None,
) -> ModeShape:
    """The mode ``settings.buckling_mode`` of a buckling run of one set of
    loads, scaled so the node it moves most moves by the amplitude.

    The mode is on the nodes of the solids CalculiX expands beams and shells
    into; each belongs to the node of its own element it is nearest to, and
    a node moves by the mean of its own (as ``ifc-analysis plot`` draws a
    mode).

    Args:
        inp_file: The buckling run's input file.
        frd_file: Its result file.
        dat_file: Its ``.dat`` file, with the buckling factors.
        settings: The combination's ``SecondOrder``.
        name: The combination's name, for messages.
        input_file: ``inp_file`` as results.json gives it.
        ifc_guid: The combination's GlobalId, for messages.

    Raises:
        AnalysisError: ``E-SLV-009`` when the run has no such mode, or its
            factor is not positive.
    """
    from ..visualization.output_files import (
        InputMesh,
        ResultFile,
        attribute_result_nodes,
        mean_on_input_nodes,
    )
    from .results_parser import ResultsParser

    wanted = settings.buckling_mode
    steps = ResultsParser().parse_buckling_eigenvalues(dat_file)
    factors = dict(steps[0]) if steps else {}
    factor = factors.get(wanted)
    mesh = InputMesh(inp_file)
    frd = ResultFile(frd_file)
    blocks = frd.offsets("DISP")
    # The step's displacements under its loads come first, then its modes
    if factor is None or factor <= 0.0 or wanted >= len(blocks):
        raise AnalysisError(
            f"{name} takes the shape of buckling mode {wanted} as its "
            "imperfection, and the buckling analysis of its loads "
            + (
                f"found {len(factors)} mode(s)"
                if factor is None or wanted >= len(blocks)
                else f"gives mode {wanted} the factor {factor:g}: it buckles "
                "under the loads reversed"
            )
            + f" ({os.path.basename(inp_file)}).",
            code="E-SLV-009",
            ifc_guids=[ifc_guid] if ifc_guid else [],
        )
    shape = mean_on_input_nodes(
        mesh, attribute_result_nodes(mesh, frd), frd.read(blocks[wanted]), 3
    )
    largest = float(np.max(np.linalg.norm(shape, axis=1), initial=0.0))
    if largest <= 0.0:
        raise AnalysisError(
            f"Buckling mode {wanted} of {name} moves no node "
            f"({os.path.basename(inp_file)}).",
            code="E-SLV-009",
            ifc_guids=[ifc_guid] if ifc_guid else [],
        )
    scale = settings.buckling_amplitude / largest
    return ModeShape(
        mode=wanted,
        factor=float(factor),
        amplitude_m=settings.buckling_amplitude,
        input_file=input_file,
        positions={
            int(n): np.array(p, dtype=float) for n, p in zip(mesh.node_ids, mesh.points)
        },
        offsets={int(n): scale * v for n, v in zip(mesh.node_ids, shape)},
    )


def load_movement_moment(
    inp_file: str,
    frd_file: str,
    loads: Mapping[int, Tuple[Sequence[float], Sequence[float]]],
) -> Optional[np.ndarray]:
    """The moment about the origin of a run's loads moving with the
    structure, ``[mx, my, mz]``: of each force from where the file puts it
    to where the run leaves its node, by the imperfections and then the
    displacements (cmk6.1).

    Added to the moment of the loads where the file puts them, it gives
    what the reactions of a second-order run balance. The loaded nodes are
    not in the result file: each node of the solids CalculiX expands an
    element into belongs to the node of that element it is nearest to, and
    a node moves by the mean of its own (``attribute_result_nodes()``).

    Args:
        inp_file: The run's input file, its nodes where the imperfections
            put them.
        frd_file: Its result file; the last displacements in it are those
            of the end of the run's one step.
        loads: The step's ``StructuralModel.loaded_node_forces``.

    Returns:
        None when a loaded node has no result node, or the file no
        displacements.
    """
    from ..visualization.output_files import (
        InputMesh,
        ResultFile,
        attribute_result_nodes,
        mean_on_input_nodes,
    )

    mesh = InputMesh(inp_file)
    frd = ResultFile(frd_file)
    blocks = frd.offsets("DISP")
    pairs = attribute_result_nodes(mesh, frd)
    found = {int(mesh.node_ids[row]) for row in pairs[0]}
    if not blocks or any(int(node) not in found for node in loads):
        return None
    moved = mean_on_input_nodes(mesh, pairs, frd.read(blocks[-1]), 3)
    moment = np.zeros(3)
    for node, (position, force) in loads.items():
        row = mesh.index(node)
        movement = mesh.points[row] + moved[row] - np.array(position, dtype=float)
        moment += np.cross(movement, np.array(force, dtype=float))
    return moment


def support_movement_moment(
    model: Any,
    load_set: BucklingLoadSet,
    supports: Sequence[Mapping[str, Any]],
) -> Optional[np.ndarray]:
    """The moment about the origin of a run's reactions moving with their
    supports, ``[mx, my, mz]``: each support's reaction times the
    translation its load cases prescribe, times their factors (cmk6.3),
    and the translation its imperfections give it
    (``StructuralModel.support_node_offsets``).

    Added to the moment of the reactions where the supports are, it gives
    their moment where the run leaves them.

    Args:
        model: The run's model, its supports written
            (``StructuralModel.support_nodes``).
        load_set: The run's loads.
        supports: The run's ``supports`` in results.json.

    Returns:
        None when a moved support has no reaction in ``supports``, is
        turned and has more than one node, which then move apart, or has
        nodes the imperfections move apart.
    """
    from .boundary_condition_handling import support_displacement_values

    moved: Dict[str, np.ndarray] = {}
    for group, case in support_displacement_values(model).items():
        factor = load_set.factors.get(group)
        if factor is None:
            continue
        for (set_name, dof), value in case.items():
            vector = moved.setdefault(set_name[len("BC_") :], np.zeros(6))
            vector[dof - 1] += factor * value
    records = getattr(model, "support_nodes", None) or {}
    # The imperfections move a support as well (a sway above the lowest
    # support), all its nodes alike or the share of each is not known
    offsets = getattr(model, "support_node_offsets", None) or {}
    for connection, record in records.items():
        moves = [offsets[n] for n in record.get("nodes", ()) if n in offsets]
        if not moves:
            continue
        if len(moves) < len(record["nodes"]) or np.ptp(moves, axis=0).max() > 1e-12:
            return None
        vector = moved.setdefault(connection, np.zeros(6))
        vector[:3] += np.array(moves[0], dtype=float)
    by_id = {entry.get("id"): entry for entry in supports}
    moment = np.zeros(3)
    for connection, vector in moved.items():
        if np.any(vector[3:]) and len(records.get(connection, {}).get("nodes", ())) > 1:
            return None
        reaction = by_id.get(connection, {}).get("by_load_case", {}).get(load_set.name)
        if reaction is None:
            return None
        force = np.array([reaction[f"f{a}_N"] for a in "xyz"], dtype=float)
        moment += np.cross(vector[:3], force)
    return moment


def imperfection_offsets(
    settings: SecondOrder,
    nodes: Mapping[int, Sequence[float]],
    members: Mapping[str, Any],
    member_nodes: Mapping[str, Sequence[int]],
    member_frames: Mapping[str, Optional[Sequence[Sequence[float]]]],
    support_nodes: Sequence[int],
    mode_shape: Optional[ModeShape] = None,
) -> Tuple[Dict[int, np.ndarray], Dict[str, Any]]:
    """How far each node moves, and what was done, for results.json.

    Sway moves every node by the inclination times its height above the
    lowest support node (the lowest node, without supports). A bow moves the
    nodes of each of its members by ``ratio * L * sin(pi t)`` along the
    member's section axis, ``t`` the node's place along the line between its
    ends; their ends do not move. A buckling mode moves each node as it moved
    it in the buckling run, whose mesh is this one.

    Args:
        settings: The load group's ``SecondOrder``.
        nodes: Every node's position.
        members: The curve members by id.
        member_nodes: The nodes of each member's elements.
        member_frames: A ``beam_section_frames`` entry of each member.
        support_nodes: The nodes of the supports.
        mode_shape: A buckling mode that moves the nodes.

    Raises:
        AnalysisError: ``E-SEC-011`` for a bowed member whose axes are not
            known (it has no beam elements). ``E-MSH-010`` when the nodes are
            not those of the buckling run.
    """
    offsets: Dict[int, np.ndarray] = {}
    record: Dict[str, Any] = {"sway": [float(v) for v in settings.sway]}
    if any(settings.sway):
        heights = [nodes[n][2] for n in support_nodes if n in nodes] or [
            p[2] for p in nodes.values()
        ]
        base = min(heights)
        record["sway_base_z_m"] = float(base)
        lean = np.array([settings.sway[0], settings.sway[1], 0.0])
        for node, position in nodes.items():
            offsets[node] = lean * (float(position[2]) - base)
    bows = []
    for bow in settings.bows:
        largest = 0.0
        for member_id in bow.members:
            member = members[member_id]
            axes = member_axes(member.geometry, member_frames.get(member_id))
            if axes is None:
                raise AnalysisError(
                    f"Member {member_id} is bowed by group {bow.group} and its "
                    "section axes are not known: it has no beam elements to "
                    "bow along them.",
                    code="E-SEC-011",
                    ifc_guids=[
                        getattr(member, "ifc_guid", None) or member_id,
                        bow.group,
                    ],
                )
            start = np.array(member.geometry[0], dtype=float)
            end = np.array(member.geometry[-1], dtype=float)
            length = float(np.linalg.norm(end - start))
            along = (end - start) / length
            way = np.array(axes[str(bow.axis)]) * bow.ratio * length
            for node in member_nodes.get(member_id, ()):
                t = float(np.dot(np.array(nodes[node], dtype=float) - start, along))
                t = min(max(t / length, 0.0), 1.0)
                move = way * math.sin(math.pi * t)
                offsets[node] = offsets.get(node, np.zeros(3)) + move
            largest = max(largest, abs(bow.ratio) * length)
        bows.append(
            {
                "group": bow.group,
                "ratio": bow.ratio,
                "axis": bow.axis,
                "members": [
                    getattr(members[m], "ifc_guid", None) or m for m in bow.members
                ],
                "largest_bow_m": largest,
            }
        )
    if bows:
        record["bows"] = bows
    if mode_shape is not None:
        moved = [
            n
            for n, p in nodes.items()
            if n not in mode_shape.positions
            or np.max(np.abs(np.array(p, dtype=float) - mode_shape.positions[n]))
            > SAME_NODE * max(1.0, float(np.max(np.abs(mode_shape.positions[n]))))
        ]
        if moved or len(nodes) != len(mode_shape.positions):
            raise AnalysisError(
                "The second-order run was meshed differently from the "
                "buckling run whose mode it takes as its imperfection: "
                f"{len(moved)} of its {len(nodes)} nodes are not where the "
                f"buckling run's {len(mode_shape.positions)} were"
                + (f" (the first is node {moved[0]})" if moved else "")
                + ".",
                code="E-MSH-010",
            )
        for node, move in mode_shape.offsets.items():
            offsets[node] = offsets.get(node, np.zeros(3)) + move
        record["buckling_mode"] = mode_shape.record()
    record["largest_offset_m"] = float(
        max((float(np.linalg.norm(v)) for v in offsets.values()), default=0.0)
    )
    return offsets, record
