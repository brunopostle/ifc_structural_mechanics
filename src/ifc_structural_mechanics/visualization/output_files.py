"""The files of an analysis, read for drawing.

An output directory of ``analyze_ifc()`` holds what a picture needs:

- ``analysis.inp``, the mesh as written: beams and shells, the elements of
  each member (a ``** Member <id>`` comment names each member's set), the
  nodes of each support (``BC_<id>``) and the nodal forces of each step;
- ``analysis.frd``, the solver's results, on the solids CalculiX expands the
  beams and shells into. Each solid keeps the number of the element it came
  from, and each of its nodes belongs to the node of that element it is
  nearest to, so a beam or shell node has the result nodes of its
  cross-section or thickness: its displacement is their mean, its stress
  the largest of theirs;
- ``results.json``, the load cases, combinations and modes by name, the
  section force diagrams, the supports and their reactions.

Nothing here needs PyVista: cells are given as VTK cell type numbers.
"""

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from ..analysis.buckling_loads import load_scale_of_line
from ..analysis.results_parser import ResultsParser, _parse_frd_data_line
from ..domain.structural_member import MEMBRANE_THINNING

# VTK cell types
VTK_LINE = 3
VTK_TRIANGLE = 5
VTK_QUADRATIC_EDGE = 21
VTK_QUADRATIC_TRIANGLE = 22
SURFACE_CELLS = (VTK_TRIANGLE, VTK_QUADRATIC_TRIANGLE)

# CalculiX element types and the VTK cells drawn for them, with the order of
# their nodes in the VTK cell. CalculiX lists a three-node beam as (start,
# middle, end) and VTK wants (start, end, middle); a six-node triangle is the
# same in both. A spring or a point mass has one node and nothing to draw.
CALCULIX_CELLS = {
    "B31": (VTK_LINE, (0, 1)),
    "U1": (VTK_LINE, (0, 1)),
    "B32R": (VTK_QUADRATIC_EDGE, (0, 2, 1)),
    "S3": (VTK_TRIANGLE, (0, 1, 2)),
    "S6": (VTK_QUADRATIC_TRIANGLE, (0, 1, 2, 3, 4, 5)),
}
NOT_DRAWN = {"SPRING1", "MASS"}

_MEMBER_COMMENT = re.compile(r"^\*\*\s*Member\s+(\S+)\s*$")


class InputMesh:
    """The nodes, elements, sets and nodal loads of a CalculiX input file.

    Attributes:
        node_ids: Node numbers, ascending.
        points: Their coordinates, one row each, in the same order.
        elements: ``{element number: (VTK cell type, node numbers)}`` with
            the nodes in VTK's order.
        member_elements: ``{member id: [element numbers]}``, from the sets
            the writer names after each member.
        node_sets: ``{set name: [node numbers]}``.
        step_loads: Per step, ``{node number: force}``: the forces of
            ``*CLOAD`` on the translations, in N, added up per node, as
            given: without the scale of a buckling analysis's.
        load_scale: What the loads in the file are written times: 1 but in
            a buckling analysis (``buckling_loads.BUCKLING_LOAD_SCALE``).
    """

    def __init__(self, inp_file: str):
        nodes: Dict[int, List[float]] = {}
        self.elements: Dict[int, Tuple[int, List[int]]] = {}
        self.member_elements: Dict[str, List[int]] = {}
        self.node_sets: Dict[str, List[int]] = {}
        self.step_loads: List[Dict[int, np.ndarray]] = []
        self.load_scale = 1.0
        element_sets: Dict[str, List[int]] = {}

        keyword = None
        options: Dict[str, str] = {}
        member = None
        current_set: Optional[List[int]] = None
        pending: List[str] = []
        with open(inp_file) as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                if line.startswith("**"):
                    found = _MEMBER_COMMENT.match(line)
                    if found:
                        member = found.group(1)
                    else:
                        self.load_scale = load_scale_of_line(line) or self.load_scale
                    continue
                if line.startswith("*"):
                    parts = [part.strip() for part in line.split(",")]
                    keyword = parts[0].upper()
                    options = {
                        key.strip().upper(): value.strip()
                        for key, _, value in (part.partition("=") for part in parts[1:])
                    }
                    current_set = None
                    if keyword == "*ELSET":
                        name = options.get("ELSET", "")
                        current_set = element_sets.setdefault(name, [])
                        if member is not None:
                            self.member_elements[member] = current_set
                        member = None
                    elif keyword == "*NSET":
                        name = options.get("NSET", "")
                        current_set = self.node_sets.setdefault(name, [])
                    elif keyword == "*STEP":
                        self.step_loads.append({})
                    continue
                values = [v.strip() for v in line.split(",") if v.strip()]
                if keyword == "*NODE":
                    nodes[int(values[0])] = [float(v) for v in values[1:4]]
                elif keyword == "*ELEMENT":
                    pending.extend(values)
                    if line.endswith(","):
                        continue
                    self._add_element(options.get("TYPE", "").upper(), pending)
                    pending = []
                elif current_set is not None:
                    current_set.extend(int(v) for v in values if v.isdigit())
                elif keyword == "*CLOAD" and self.step_loads:
                    self._add_load(values)

        self.node_ids = np.array(sorted(nodes), dtype=int)
        self.points = np.array([nodes[n] for n in self.node_ids], dtype=float).reshape(
            -1, 3
        )
        self._index = {int(n): i for i, n in enumerate(self.node_ids)}

    def _add_element(self, element_type: str, values: List[str]) -> None:
        numbers = [int(v) for v in values]
        if element_type in NOT_DRAWN:
            return
        if element_type not in CALCULIX_CELLS:
            raise ValueError(f"Element type {element_type} cannot be drawn")
        cell_type, order = CALCULIX_CELLS[element_type]
        self.elements[numbers[0]] = (cell_type, [numbers[1:][k] for k in order])

    def _add_load(self, values: List[str]) -> None:
        dof = int(values[1])
        if dof > 3:
            return
        targets = (
            [int(values[0])]
            if values[0].isdigit()
            else self.node_sets.get(values[0], [])
        )
        loads = self.step_loads[-1]
        for node in targets:
            force = loads.setdefault(node, np.zeros(3))
            force[dof - 1] += float(values[2]) / self.load_scale

    def index(self, node: int) -> int:
        """The row of a node number in ``points``."""
        return self._index[node]

    def indices(self, nodes) -> np.ndarray:
        """The rows of several node numbers."""
        return np.array([self._index[n] for n in nodes], dtype=int)


class ResultFile:
    """The node coordinates, elements and result blocks of an FRD file.

    The file is scanned once; a block's values are read when asked for.
    """

    def __init__(self, frd_file: str):
        self.path = frd_file
        self.coordinates: Dict[int, np.ndarray] = {}
        # (name, offset of its first line) of every result block, in order
        self.blocks: List[Tuple[str, int]] = []
        in_nodes = False
        offset = 0
        with open(frd_file, "rb") as fh:
            for raw in fh:
                start = offset
                offset += len(raw)
                if raw.startswith(b"    2C"):
                    in_nodes = True
                elif in_nodes:
                    if raw.startswith(b" -1"):
                        _, values = _parse_frd_data_line(raw.decode())
                        self.coordinates[int(raw[3:13])] = np.array(values[:3])
                    elif raw.startswith(b" -3"):
                        in_nodes = False
                elif raw.startswith(b" -4"):
                    self.blocks.append((raw[5:13].decode().strip(), start))
        self.element_nodes = ResultsParser().parse_element_nodes(frd_file)

    def offsets(self, name: str) -> List[int]:
        """Where each block of this name starts, in order."""
        return [offset for block, offset in self.blocks if block == name]

    def read(self, offset: int) -> Dict[int, np.ndarray]:
        """The values of the block at ``offset``, by node number."""
        values: Dict[int, np.ndarray] = {}
        with open(self.path, "rb") as fh:
            fh.seek(offset)
            fh.readline()
            for raw in fh:
                if raw.startswith(b" -3"):
                    break
                if raw.startswith(b" -1"):
                    node, numbers = _parse_frd_data_line(raw.decode())
                    values[int(node)] = np.array(numbers, dtype=float)
        return values


def von_mises(components: np.ndarray) -> np.ndarray:
    """Von Mises stress of rows of (xx, yy, zz, xy, yz, zx)."""
    sxx, syy, szz, sxy, syz, szx = components.T
    return np.sqrt(
        0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
        + 3.0 * (sxy**2 + syz**2 + szx**2)
    )


def attribute_result_nodes(
    mesh: InputMesh, frd: ResultFile
) -> Tuple[np.ndarray, np.ndarray]:
    """Pairs (input node row, result node number) covering every node.

    Each node of a solid CalculiX expanded an element into belongs to the
    node of that element it is nearest to. A node of an element the result
    file does not list (U1) keeps its own number.
    """
    rows: List[int] = []
    result_nodes: List[int] = []
    covered = set()
    for element, (_, own) in mesh.elements.items():
        expanded = frd.element_nodes.get(element)
        if not expanded:
            continue
        own_points = mesh.points[mesh.indices(own)]
        found = [n for n in expanded if n in frd.coordinates]
        if not found:
            continue
        points = np.array([frd.coordinates[n] for n in found])
        distance = np.linalg.norm(points[:, None, :] - own_points[None, :, :], axis=2)
        for result_node, nearest in zip(found, np.argmin(distance, axis=1)):
            key = (own[nearest], result_node)
            if key not in covered:
                covered.add(key)
                rows.append(mesh.index(own[nearest]))
                result_nodes.append(result_node)
    mapped = set(rows)
    for row, node in enumerate(mesh.node_ids):
        if row not in mapped and int(node) in frd.coordinates:
            rows.append(row)
            result_nodes.append(int(node))
    return np.array(rows, dtype=int), np.array(result_nodes, dtype=int)


def mean_on_input_nodes(
    mesh: InputMesh,
    pairs: Tuple[np.ndarray, np.ndarray],
    block: Dict[int, np.ndarray],
    width: int,
) -> np.ndarray:
    """A result block on the input nodes, one row each: the mean over the
    result nodes paired with each (``attribute_result_nodes()``), zero for
    a node with none."""
    rows, result_nodes = pairs
    empty = np.zeros(width)
    values = np.array([block.get(int(n), empty)[:width] for n in result_nodes])
    values = values.reshape(-1, width)
    total = np.zeros((len(mesh.node_ids), width))
    count = np.zeros(len(mesh.node_ids))
    np.add.at(total, rows, values)
    np.add.at(count, rows, 1.0)
    return total / np.maximum(count, 1.0)[:, None]


class AnalysisOutput:
    """An output directory of ``analyze_ifc()``, read for drawing.

    Args:
        directory: Holds ``analysis.inp``, ``analysis.frd`` and
            ``results.json``.

    Raises:
        FileNotFoundError: If one of them is missing.
    """

    def __init__(self, directory: str):
        self.directory = directory
        paths = {
            name: os.path.join(directory, name)
            for name in ("analysis.inp", "analysis.frd", "results.json")
        }
        for name, path in paths.items():
            if not os.path.exists(path):
                models = sorted(
                    entry
                    for entry in (
                        os.listdir(directory) if os.path.isdir(directory) else []
                    )
                    if os.path.exists(os.path.join(directory, entry, "results.json"))
                )
                each = (
                    "; it holds the analyses of several analysis models, one "
                    f"in each of: {', '.join(models)}"
                    if models
                    else ""
                )
                raise FileNotFoundError(
                    f"{path} not found: not the output directory of an "
                    f"analysis{each}"
                )
        with open(paths["results.json"]) as fh:
            self.results = json.load(fh)
        self.mesh = InputMesh(paths["analysis.inp"])
        self.frd = ResultFile(paths["analysis.frd"])
        self._pairs = self._attribute_result_nodes()

    # ------------------------------------------------------------------
    # What there is to draw
    # ------------------------------------------------------------------

    @property
    def analysis_type(self) -> str:
        return self.results.get("analysis_type", "linear_static")

    @property
    def load_cases(self) -> List[str]:
        return list(self.results.get("load_cases", []))

    @property
    def load_combinations(self) -> Dict[str, Dict[str, float]]:
        return {
            combination["name"]: combination["factors"]
            for combination in self.results.get("load_combinations", [])
        }

    @property
    def purposes(self) -> List[str]:
        """The Purposes of the load combinations, in the order first given."""
        found: List[str] = []
        for combination in self.results.get("load_combinations", []):
            purpose = combination.get("purpose")
            if purpose is not None and purpose not in found:
                found.append(purpose)
        return found

    def governing_combination(self, purpose: str, key: str) -> str:
        """The load combination of a Purpose that gives the largest *key* of
        any member, from their ``purpose_envelopes`` and ``purpose_governing``.

        *key* is a key of a member's envelope, or of its ``section_forces``
        (``max_Mf1_Nm``).
        """
        if purpose not in self.purposes:
            raise ValueError(
                f"No load combination has the Purpose {purpose!r}: "
                f"{self.purposes or 'none has one'}"
            )
        best: Optional[Tuple[float, str]] = None
        for member in self.members():
            envelope = member.get("purpose_envelopes", {}).get(purpose, {})
            governing = member.get("purpose_governing", {}).get(purpose, {})
            if key not in envelope:
                envelope = envelope.get("section_forces", {})
                governing = governing.get("section_forces", {})
            if key in envelope and (best is None or envelope[key] > best[0]):
                best = (envelope[key], governing[key])
        if best is None:
            raise ValueError(
                f"No member has a {key} under the load combinations of the "
                f"Purpose {purpose!r}"
            )
        return best[1]

    def location_envelope(
        self, member: dict, purpose: Optional[str] = None
    ) -> Dict[str, Any]:
        """A member's envelope point by point (``location_envelopes``) over
        every load combination, or over those of *purpose*."""
        if purpose is not None and purpose not in self.purposes:
            raise ValueError(
                f"No load combination has the Purpose {purpose!r}: "
                f"{self.purposes or 'none has one'}"
            )
        envelopes = member.get("location_envelopes", {})
        if purpose is None:
            return envelopes.get("all", {})
        return envelopes.get("by_purpose", {}).get(purpose, {})

    def combination_names(self, indices) -> List[str]:
        """The names of load combinations by their index in results.json."""
        listed = self.results.get("load_combinations", [])
        return [listed[i]["name"] for i in indices]

    def deflections(
        self, key: str, case: Optional[str] = None, combination: Optional[str] = None
    ) -> List[Tuple[dict, np.ndarray, np.ndarray]]:
        """A translation along each curve member, from its ``deflected_shapes``
        (load cases; a combination is its cases' times their factors, one
        analysed to second order its ``deflected_shapes_by_combination``).

        Returns:
            ``(member, distances, values)`` for each curve member that has it.
        """
        factors = self._factors(case, combination)
        found = []
        if self.has_own_results(combination):
            # Its own (schema 1.36), not the sum of its cases'
            for member in self.members("curve"):
                shape = member.get("deflected_shapes_by_combination", {}).get(
                    combination, {}
                )
                if key in shape:
                    found.append(
                        (
                            member,
                            np.array(shape["distance_m"], dtype=float),
                            np.array(shape[key], dtype=float),
                        )
                    )
            return found
        for member in self.members("curve"):
            shapes = member.get("deflected_shapes", {})
            if not shapes or not all(key in shapes.get(n, {}) for n in factors):
                continue
            first = shapes[next(iter(factors))]
            values = sum(
                factor * np.array(shapes[name][key], dtype=float)
                for name, factor in factors.items()
            )
            found.append((member, np.array(first["distance_m"], dtype=float), values))
        return found

    def surface_envelope(
        self, key: str, which: str, purpose: Optional[str] = None
    ) -> List[Tuple[dict, np.ndarray, np.ndarray, np.ndarray, List[str]]]:
        """The largest (*which* ``max``) or smallest (``min``) value of a
        surface field at each point of each surface member, over every load
        combination or those of *purpose*, from ``location_envelopes``.

        Returns:
            ``(member, points, triangles, values, combinations)`` for each
            surface member that has it, the combination each value is from.

        Raises:
            ValueError: If no surface member has the envelope.
        """
        found = []
        for member in self.members("surface"):
            mesh = member.get("surface_mesh")
            fields = self.location_envelope(member, purpose).get("surface_fields", {})
            if not mesh or key not in fields:
                continue
            found.append(
                (
                    member,
                    np.array(mesh["points_m"], dtype=float).reshape(-1, 3),
                    np.array(mesh["triangles"], dtype=int).reshape(-1, 3),
                    np.array(fields[key][which], dtype=float),
                    self.combination_names(fields[key][f"{which}_from"]),
                )
            )
        if not found:
            raise ValueError(
                f"No surface member has an envelope of {key} in results.json"
            )
        return found

    @property
    def modes(self) -> List[dict]:
        """The modes of a modal analysis or the buckling factors of a
        buckling one, as ``results.json`` has them."""
        if self.analysis_type == "modal":
            return list(self.results.get("modal", {}).get("modes", []))
        if self.analysis_type == "linear_buckling":
            return list(self.results.get("buckling", {}).get("modes", []))
        return []

    def members(self, kind: Optional[str] = None) -> List[dict]:
        """The members of ``results.json`` that have elements in the mesh."""
        return [
            member
            for member in self.results.get("members", [])
            if member["id"] in self.mesh.member_elements
            and (kind is None or member.get("type") == kind)
        ]

    def member_cells(self) -> Dict[str, List[Tuple[int, List[int]]]]:
        """``{member id: [(VTK cell type, node rows)]}``."""
        cells = {}
        for member_id, elements in self.mesh.member_elements.items():
            cells[member_id] = [
                (
                    self.mesh.elements[e][0],
                    list(self.mesh.indices(self.mesh.elements[e][1])),
                )
                for e in elements
                if e in self.mesh.elements
            ]
        return cells

    def support_nodes(self) -> Dict[str, np.ndarray]:
        """``{support id: node rows}``, from the writer's ``BC_<id>`` sets."""
        found = {}
        for support in self.results.get("supports", []):
            nodes = self.mesh.node_sets.get(f"BC_{support['id']}")
            if nodes:
                found[support["id"]] = self.mesh.indices(nodes)
        return found

    def member_start(self, member: dict) -> Optional[np.ndarray]:
        """Where a curve member's section force diagrams start.

        Their distances run from the first point of the member's edge along
        ``section_axes["x"]``: the node of its elements least far along it.
        """
        axis = member.get("section_axes", {}).get("x")
        elements = self.mesh.member_elements.get(member["id"], [])
        nodes = {
            n
            for e in elements
            if e in self.mesh.elements
            for n in self.mesh.elements[e][1]
        }
        if axis is None or not nodes:
            return None
        points = self.mesh.points[self.mesh.indices(sorted(nodes))]
        return points[int(np.argmin(points @ np.array(axis, dtype=float)))]

    # ------------------------------------------------------------------
    # Fields on the input nodes
    # ------------------------------------------------------------------

    def _attribute_result_nodes(self) -> Tuple[np.ndarray, np.ndarray]:
        """Pairs (input node row, result node number): see
        ``attribute_result_nodes()``."""
        return attribute_result_nodes(self.mesh, self.frd)

    def buckling_set(
        self, case: Optional[str] = None, combination: Optional[str] = None
    ) -> Optional[dict]:
        """The set of loads of a buckling analysis a case or combination
        names, as ``results.json`` has it; the governing one for neither.

        Each set is a step of its own, under a combination's loads or a load
        case's, and has modes of its own. None for another analysis, or a
        buckling one from before schema 1.17 (one step).
        """
        if self.analysis_type != "linear_buckling":
            return None
        sets = self.results.get("buckling", {}).get("load_sets") or []
        if not sets:
            return None
        name = combination if combination is not None else case
        for load_set in sets:
            if load_set["name"] == name or (name is None and load_set["governing"]):
                return load_set
        raise ValueError(f"No buckling loads {name!r}: {[s['name'] for s in sets]}")

    def _block_index(
        self, case: Optional[str], mode: Optional[int], buckling: Optional[str] = None
    ) -> int:
        """Which displacement or stress block a case or mode is; a buckling
        mode is of the set of loads named *buckling*, the governing set's
        when None."""
        if mode is not None:
            if self.analysis_type not in ("modal", "linear_buckling"):
                raise ValueError(f"No mode {mode}: a {self.analysis_type} analysis")
            count = len(self.frd.offsets("DISP"))
            if self.analysis_type == "linear_buckling":
                # Each step has the displacements under its loads first, then
                # its modes
                first, count = self._buckling_blocks(buckling)
            else:
                first = 0
            if not 1 <= mode <= count:
                raise ValueError(f"No mode {mode}: the analysis has {count}")
            return first + mode - 1
        if case not in self.load_cases:
            spectra = self.results.get("response_spectrum") or {}
            if any(c["name"] == case for c in spectra.get("load_cases") or []):
                raise ValueError(
                    f"{case!r} is an earthquake given as a response spectrum, "
                    "with no loads or deformed shape of its own. Plot a load "
                    "combination that includes it, with --field."
                )
            raise ValueError(f"No load case {case!r}: {self.load_cases or 'none'}")
        if self.analysis_type == "linear_buckling":
            return self._buckling_blocks(case)[0] - 1
        return self.load_cases.index(case)

    def _step_index(self, case: str) -> int:
        """Which step of the input file has a case's loads. A buckling step
        has a block per mode as well, so its first block is not its number."""
        block = self._block_index(case, None)
        sets = self.results.get("buckling", {}).get("load_sets")
        if self.analysis_type == "linear_buckling" and sets:
            return [load_set["name"] for load_set in sets].index(case)
        return block

    def _buckling_blocks(self, case: Optional[str] = None) -> Tuple[int, int]:
        """The block of the first mode of a buckling step, and how many modes
        it has: of the step under *case*'s loads, or of the governing step.

        Each step has a block under its loads and then one per mode.
        """
        sets = self.results.get("buckling", {}).get("load_sets")
        if not sets:
            # Before schema 1.17: one step
            return 1, len(self.frd.offsets("DISP")) - 1
        first = 0
        for load_set in sets:
            if load_set["name"] == case or (case is None and load_set["governing"]):
                return first + 1, len(load_set["modes"])
            first += 1 + len(load_set["modes"])
        raise ValueError(f"No buckling loads {case!r}")

    def second_order_run(self, combination: Optional[str]) -> Optional[dict]:
        """The entry of ``second_order`` of a load combination analysed to
        second order, None for any other."""
        if combination is None:
            return None
        for run in self.results.get("second_order") or []:
            if run.get("name") == combination:
                return run
        return None

    def slack_members(
        self, case: Optional[str] = None, combination: Optional[str] = None
    ) -> List[dict]:
        """The members slack under a load combination, or a load case of a
        file without combinations: ``slack_members`` in results.json. A case
        may have the name of a combination, and has none of its."""
        slack = self.results.get("slack_members") or {}
        combined = combination is not None
        if slack.get("of") != ("load_combination" if combined else "load_case"):
            return []
        for entry in slack["sets"]:
            if entry["name"] == (combination if combined else case):
                return entry["members"]
        return []

    def has_own_results(self, combination: Optional[str]) -> bool:
        """Whether a combination's results are its own and not the sum of its
        load cases': one analysed to second order, with slack members or with
        an earthquake."""
        return (
            self.second_order_run(combination) is not None
            or self.is_earthquake(combination)
            or (
                combination is not None
                and bool(self.slack_members(combination=combination))
            )
        )

    def is_earthquake(self, combination: Optional[str]) -> bool:
        """Whether a combination's results are the largest or smallest with
        an earthquake given as a response spectrum."""
        return combination is not None and any(
            c.get("analysis") == "response_spectrum" and c["name"] == combination
            for c in self.results.get("load_combinations") or []
        )

    def _refuse_earthquake(self, combination: Optional[str], what: str) -> None:
        """Raise ValueError for what an earthquake's results do not have."""
        if self.is_earthquake(combination):
            raise ValueError(
                f"{combination!r} has no {what}: the results of an earthquake "
                "given as a response spectrum are how large each value gets, not "
                "at one time. Plot a field along the members (--field), or a "
                "load case or combination without the earthquake."
            )

    def _add_slack(
        self,
        values: np.ndarray,
        block: str,
        case: Optional[str],
        combination: Optional[str],
    ) -> np.ndarray:
        """*values* of a *block* on the paired result nodes with what the
        slack members under the loads change: their unit steps' (a run on the
        same mesh) times how slack they are.

        Raises:
            ValueError: If the run's result file is missing.
        """
        members = self.slack_members(case, combination)
        if not members:
            return values
        run = self.results["slack_members"]
        inp = os.path.join(self.directory, run["input_file"])
        path = os.path.splitext(inp)[0] + ".frd"
        if not os.path.exists(path):
            raise ValueError(f"{path} not found: the unit steps of the slack members")
        frd = self.__dict__.get("_slack_frd") or ResultFile(path)
        self._slack_frd = frd
        offsets = frd.offsets(block)
        width = values.shape[1]
        empty = np.zeros(width)
        for member in members:
            step = frd.read(offsets[run["steps"].index(member["ifc_guid"])])
            unit = [step.get(int(n), empty)[:width] for n in self._pairs[1]]
            values = values + member["slack_m"] / run["unit_slack_m"] * np.array(unit)
        return values

    def _run_files(
        self, combination: Optional[str]
    ) -> Optional[Tuple[InputMesh, ResultFile, Tuple[np.ndarray, np.ndarray]]]:
        """The input mesh, result file and node pairs of a combination's
        second-order run, whose displacements and stresses are its own and
        not the sum of its load cases' (ISM #4); None for any other.

        Raises:
            ValueError: If the run did not converge, its files are missing,
                or its mesh has other nodes than the first-order one.
        """
        run = self.second_order_run(combination)
        if run is None:
            return None
        cache = self.__dict__.setdefault("_runs", {})
        if combination in cache:
            return cache[combination]
        if not run.get("converged") or not run.get("input_file"):
            raise ValueError(
                f"The second-order run of {combination!r} did not converge: "
                "it has no results"
            )
        inp = os.path.join(self.directory, run["input_file"])
        frd_path = os.path.splitext(inp)[0] + ".frd"
        for path in (inp, frd_path):
            if not os.path.exists(path):
                raise ValueError(
                    f"{path} not found: the second-order run of {combination!r}"
                )
        mesh = InputMesh(inp)
        if list(mesh.node_ids) != list(self.mesh.node_ids):
            raise ValueError(
                f"The second-order run of {combination!r} has other nodes than "
                "the first-order analysis: it cannot be drawn on its mesh"
            )
        frd = ResultFile(frd_path)
        cache[combination] = (mesh, frd, attribute_result_nodes(mesh, frd))
        return cache[combination]

    def _run_block(
        self, combination: Optional[str], name: str, width: int
    ) -> Optional[Tuple[np.ndarray, np.ndarray]]:
        """The last *name* block of a combination's second-order run, on the
        result nodes paired with input nodes, with their input node rows;
        None for a combination not analysed to second order."""
        files = self._run_files(combination)
        if files is None:
            return None
        _, frd, (rows, result_nodes) = files
        offsets = frd.offsets(name)
        if not offsets:
            raise ValueError(
                f"The second-order run of {combination!r} has no {name} block"
            )
        block = frd.read(offsets[-1])
        empty = np.zeros(width)
        values = np.array([block.get(int(n), empty)[:width] for n in result_nodes])
        return rows, values.reshape(-1, width)

    def _factors(
        self, case: Optional[str], combination: Optional[str]
    ) -> Dict[str, float]:
        if self.analysis_type == "linear_buckling" and combination is not None:
            # A combination is a set of loads of its own, solved in its step
            return {self.buckling_set(combination=combination)["name"]: 1.0}
        if combination is not None:
            if combination not in self.load_combinations:
                raise ValueError(
                    f"No load combination {combination!r}: "
                    f"{list(self.load_combinations) or 'none'}"
                )
            return self.load_combinations[combination]
        return {case: 1.0}

    def surface_forces(
        self, key: str, case: Optional[str] = None, combination: Optional[str] = None
    ) -> List[Tuple[dict, np.ndarray, np.ndarray, np.ndarray]]:
        """A force or moment per unit width over each surface member.

        From ``results.json``: each member's ``surface_mesh`` and its
        ``surface_fields`` under *key* (``mx_Nm_per_m`` and the like), in its
        own ``surface_axes``. They are given for load cases; a combination is
        its cases' times their factors, as for any field linear in the load.

        Returns:
            ``(member, points, triangles, values)`` for each surface member
            that has the field, points in m and values in SI.

        Raises:
            ValueError: If no surface member has the field for the case or
                combination.
        """
        factors = self._factors(case, combination)
        own_run = self.has_own_results(combination)
        found = []
        for member in self.members("surface"):
            mesh = member.get("surface_mesh")
            fields = member.get("surface_fields", {})
            if own_run:
                # Its own run's (schema 1.36), not the sum of its cases'
                fields = {
                    combination: member.get("surface_fields_by_combination", {}).get(
                        combination, {}
                    )
                }
                factors = {combination: 1.0}
            if not mesh or not all(key in fields.get(n, {}) for n in factors):
                continue
            values = sum(
                factor * np.array(fields[name][key], dtype=float)
                for name, factor in factors.items()
            )
            found.append(
                (
                    member,
                    np.array(mesh["points_m"], dtype=float).reshape(-1, 3),
                    np.array(mesh["triangles"], dtype=int).reshape(-1, 3),
                    values,
                )
            )
        if not found:
            name = combination if combination is not None else case
            raise ValueError(
                f"No surface member has {key} for {name!r} in results.json"
            )
        return found

    def _on_nodes(self, name: str, index: int, width: int) -> np.ndarray:
        """A block's values on the result nodes paired with input nodes."""
        offsets = self.frd.offsets(name)
        if index >= len(offsets):
            raise ValueError(f"The result file has no {name} block {index + 1}")
        block = self.frd.read(offsets[index])
        empty = np.zeros(width)
        return np.array(
            [block.get(int(n), empty)[:width] for n in self._pairs[1]]
        ).reshape(-1, width)

    def displacement(
        self,
        case: Optional[str] = None,
        combination: Optional[str] = None,
        mode: Optional[int] = None,
    ) -> np.ndarray:
        """Displacement of every input node, one row each, in m.

        With slack members, theirs is added (``_add_slack()``).

        The mean over a node's cross-section is the movement of its axis. A
        combination is its load cases' displacements times their factors,
        one analysed to second order its own run's, from the geometry its
        imperfections moved the nodes to.
        """
        if mode is None:
            self._refuse_earthquake(combination, "deformed shape")
        rows, _ = self._pairs
        values = np.zeros((len(rows), 3))
        own = self._run_block(combination, "DISP", 3) if mode is None else None
        if own is not None:
            rows, values = own
        elif mode is not None:
            load_set = self.buckling_set(case, combination)
            values = self._on_nodes(
                "DISP",
                self._block_index(None, mode, load_set and load_set["name"]),
                3,
            )
        else:
            for name, factor in self._factors(case, combination).items():
                # A buckling step's are under its loads as written
                values = values + factor / self.mesh.load_scale * self._on_nodes(
                    "DISP", self._block_index(name, None), 3
                )
            values = self._add_slack(values, "DISP", case, combination)
        total = np.zeros((len(self.mesh.node_ids), 3))
        count = np.zeros(len(self.mesh.node_ids))
        np.add.at(total, rows, values)
        np.add.at(count, rows, 1.0)
        return total / np.maximum(count, 1.0)[:, None]

    def von_mises(
        self, case: Optional[str] = None, combination: Optional[str] = None
    ) -> np.ndarray:
        """The largest von Mises stress over each input node's result nodes,
        in Pa. A combination adds the stress components first; one analysed
        to second order has its own run's. A membrane's are those of its own
        thickness, not of the thinner shell it is analysed as."""
        self._refuse_earthquake(combination, "stresses at one time")
        rows, _ = self._pairs
        components = np.zeros((len(rows), 6))
        own = self._run_block(combination, "STRESS", 6)
        if own is not None:
            rows, components = own
        else:
            for name, factor in self._factors(case, combination).items():
                components = components + factor * self._on_nodes(
                    "STRESS", self._block_index(name, None), 6
                )
            components = self._add_slack(components, "STRESS", case, combination)
        largest = np.zeros(len(self.mesh.node_ids))
        values = von_mises(components)
        thinned = {
            node
            for member in self.members("surface")
            if member.get("section_model") == "membrane"
            for element in self.mesh.member_elements.get(member["id"], [])
            for node in self.frd.element_nodes.get(element, ())
        }
        if thinned:  # never in a second-order run, which refuses membranes
            values = np.where(
                np.isin(self._pairs[1], list(thinned)),
                values / MEMBRANE_THINNING,
                values,
            )
        np.maximum.at(largest, rows, values)
        return largest

    def applied_loads(
        self, case: Optional[str] = None, combination: Optional[str] = None
    ) -> Dict[int, np.ndarray]:
        """``{node row: force in N}`` written to the solver for a case, or
        the sum of a combination's; self-weight is not among them."""
        self._refuse_earthquake(combination, "one set of loads")
        loads: Dict[int, np.ndarray] = {}
        files = self._run_files(combination)
        if files is not None:
            # Its one step has the combination's loads times their factors
            for node, force in (files[0].step_loads or [{}])[0].items():
                row = self.mesh.index(node)
                loads[row] = loads.get(row, np.zeros(3)) + force
            return loads
        for name, factor in self._factors(case, combination).items():
            step = self._step_index(name)
            if step >= len(self.mesh.step_loads):
                continue
            for node, force in self.mesh.step_loads[step].items():
                row = self.mesh.index(node)
                loads[row] = loads.get(row, np.zeros(3)) + factor * force
        return loads

    def self_weight(self, case: Optional[str], combination: Optional[str]) -> bool:
        """Whether a case, or a case of a combination, includes self-weight:
        a ``GRAV`` load in its step."""
        names = self._factors(case, combination)
        return any(name in self._steps_with_weight() for name in names)

    def _steps_with_weight(self) -> set:
        if not hasattr(self, "_weighted"):
            weighted = set()
            step = -1
            with open(os.path.join(self.directory, "analysis.inp")) as fh:
                for line in fh:
                    if line.upper().startswith("*STEP"):
                        step += 1
                    elif ", GRAV," in line.upper() and 0 <= step < len(self.load_cases):
                        weighted.add(self.load_cases[step])
            self._weighted = weighted
        return self._weighted
