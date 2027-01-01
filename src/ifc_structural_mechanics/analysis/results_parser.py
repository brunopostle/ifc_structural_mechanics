"""
CalculiX results parser module for the IFC structural analysis extension.

This module provides functionality to parse CalculiX result files (.frd, .dat)
and convert them into domain model result objects.
"""

import logging
import os
import re
import traceback
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from ..domain.result import (
    DisplacementResult,
    ReactionForceResult,
    Result,
    StrainResult,
    StressResult,
)
from ..domain.structural_model import StructuralModel
from ..utils.error_handling import ResultProcessingError
from ..utils.messages import record_warning
from .buckling_loads import ALL_LOADS, governing_set, written_load_scale
from .frd_fields import NodeValues, read_node_values
from .plausibility import BALANCE_LIMIT, BALANCE_NOISE_N
from .section_forces import element_section_forces
from .superposition import NodeField, magnitudes, von_mises
from .user_element_forces import u1_nodal_forces, u1_section_forces

# Configure logging
logger = logging.getLogger(__name__)


# Numbers in an FRD line, which may run together. CalculiX writes them as
# %12.5E, which leaves a space before a positive one where the C library gives
# two exponent digits (Linux) and none where it gives three (Windows builds:
# "3.20000E+0000.00000E+000-1.17290E-001"). So an exponent ends where the next
# number's "d." begins, else "E+0001.5" would be read as E+0001.
_FRD_EXPONENT = r"[EeDd][+-]?\d+?(?=\d\.|\D|$)"
_FRD_VALUE_RE = re.compile(rf"[+-]?(?:\d+\.\d+(?:{_FRD_EXPONENT})?|\d+{_FRD_EXPONENT})")


def _parse_frd_data_line(raw_line):
    """Parse an FRD data line using fixed-width node ID and regex for values.

    FRD format: chars 0-2 = " -1", chars 3-12 = node ID (10 chars),
    chars 13+ = values (may run together without spaces when negative).

    Returns:
        Tuple of (node_id_str, list_of_float_values)
    """
    node_id = raw_line[3:13].strip()
    values_str = raw_line[13:]
    matches = _FRD_VALUE_RE.findall(values_str)
    values = [float(m.replace("D", "E").replace("d", "e")) for m in matches]
    return node_id, values


# The same numbers, or the end of a line, so a whole block is read at once
_FRD_TOKEN_RE = re.compile(rf"\n|{_FRD_VALUE_RE.pattern}")


def _parse_frd_data_lines(raw_lines):
    """Parse several FRD data lines at once, as ``_parse_frd_data_line`` does.

    One regular expression over the text of them all and one conversion to
    float is several times faster than a search per line, which was most of
    the time it took to read a result file.

    Args:
        raw_lines: The ``-1`` lines, as in the file.

    Returns:
        Tuple of (list of node or element id strings, list of value lists).
    """
    if not raw_lines:
        return [], []
    ids = [line[3:13].strip() for line in raw_lines]
    text = "\n".join(line[13:].rstrip("\n") for line in raw_lines) + "\n"
    tokens = _FRD_TOKEN_RE.findall(text.replace("D", "E").replace("d", "e"))
    numbers = list(map(float, filter("\n".__ne__, tokens)))
    rows = []
    start = 0
    previous = -1
    for end in [i for i, token in enumerate(tokens) if token == "\n"]:
        count = end - previous - 1
        rows.append(numbers[start : start + count])
        start += count
        previous = end
    return ids, rows


def _frd_result_blocks(lines, is_wanted):
    """The data lines of each result block of an FRD file that is wanted.

    Args:
        lines: The lines of the file.
        is_wanted: Called with the stripped ``-4`` line that opens a block.

    Yields:
        The ``-1`` lines of each wanted block, in the order of the file.
    """
    i = 0
    count = len(lines)
    while i < count:
        line = lines[i].strip()
        i += 1
        if not (line.startswith("-4") and is_wanted(line)):
            continue
        data = []
        while i < count:
            line = lines[i].lstrip()
            i += 1
            if line.startswith("-3"):
                break
            if line.startswith("-1"):
                data.append(lines[i - 1])
        yield data


class ResultsParser:
    """
    Parser for CalculiX result files.

    This class handles reading CalculiX result files (.frd, .dat) and converting the
    results into domain model result objects.
    """

    def __init__(
        self,
        domain_model: Optional[StructuralModel] = None,
        load_case_names: Optional[List[str]] = None,
        buckling_load_sets: Optional[List[str]] = None,
        node_fields: bool = False,
    ):
        """
        Initialize the results parser.

        Args:
            domain_model (Optional[StructuralModel]): The domain model to associate
                results with. If provided, results will be mapped to domain entities.
            load_case_names (Optional[List[str]]): Ordered list of load case names,
                one per *STEP in the FRD file. Used to tag results with their load
                case label.
            buckling_load_sets (Optional[List[str]]): For a buckling analysis,
                the name of the loads of each *BUCKLE step, in order
                (``analysis/buckling_loads.py``); ``load_case_names`` is then
                left out, as a step has a set of results per mode.
            node_fields (bool): Read the displacements and stresses into
                arrays, ``self.node_fields``, and make no result object of
                them: for many steps, such as an earthquake's modes, which
                are named by ``load_case_names`` and are no mode shapes here
                (``analysis/response_spectrum.py``).
        """
        self.domain_model = domain_model
        self.load_case_names: Optional[List[str]] = load_case_names
        self.buckling_load_sets: Optional[List[str]] = buckling_load_sets
        self._as_node_fields = node_fields
        # {"displacement" or "stress": {case: NodeField}} of the last files
        # parsed, with node_fields
        self.node_fields: Dict[str, Dict[str, NodeField]] = {}
        # Node IDs of each element, and node positions, in the last FRD file
        # parsed
        self.element_nodes: Dict[int, List[int]] = {}
        self.node_coordinates: Dict[int, List[float]] = {}

    def parse_displacements(self, frd_file: str) -> List[DisplacementResult]:
        """
        Parse displacement results from FRD file.

        Args:
            frd_file (str): Path to the FRD file.

        Returns:
            List[DisplacementResult]: List of displacement result objects.

        Raises:
            ResultProcessingError: If displacement results cannot be parsed.
        """
        try:
            logger.debug(f"Parsing displacement results from {frd_file}")
            displacements = []

            # First, check if the file exists
            if not os.path.exists(frd_file):
                logger.warning(f"FRD file not found: {frd_file}")
                return displacements

            # Read the FRD file
            try:
                content = self.parse_file_content(frd_file)
                logger.debug(f"FRD file size: {len(content)} bytes")
                lines = content.splitlines()
            except (FileNotFoundError, IOError) as e:
                logger.warning(f"Error reading FRD file: {str(e)}")
                return displacements

            step_index = 0  # Tracks which *STEP we are in (for load case labelling)
            for block in _frd_result_blocks(lines, lambda line: "DISP" in line):
                if self.load_case_names and step_index < len(self.load_case_names):
                    load_case = self.load_case_names[step_index]
                else:
                    load_case = f"step_{step_index + 1}"
                for node_id, values in zip(*_parse_frd_data_lines(block)):
                    if len(values) < 3:
                        continue
                    result = DisplacementResult(reference_element=node_id)
                    result.values.update(
                        tx=values[0],
                        ty=values[1],
                        tz=values[2],
                        rx=values[3] if len(values) >= 6 else 0.0,
                        ry=values[4] if len(values) >= 6 else 0.0,
                        rz=values[5] if len(values) >= 6 else 0.0,
                    )
                    result.metadata["load_case"] = load_case
                    displacements.append(result)
                step_index += 1

            logger.info(f"Parsed {len(displacements)} displacement results")
            return displacements

        except ResultProcessingError:
            raise
        except Exception as e:
            logger.error(f"Error parsing displacement results: {str(e)}")
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise ResultProcessingError(
                f"The displacements cannot be read from the result file: "
                f"{type(e).__name__}: {e}",
                code="E-RES-001",
            ) from e

    def parse_node_coordinates(self, frd_file: str) -> Dict[int, List[float]]:
        """Read the node block of an FRD file.

        These are the nodes results are reported on, including the ones
        CalculiX creates when it expands beams and shells into solids.

        Args:
            frd_file (str): Path to the FRD file.

        Returns:
            Dict[int, List[float]]: Position of each node; empty if the file
            is missing or has no node block.
        """
        coordinates: Dict[int, List[float]] = {}
        if not os.path.exists(frd_file):
            return coordinates
        in_block = False
        data = []
        with open(frd_file, "r") as fh:
            for line in fh:
                if not in_block:
                    in_block = line.startswith("    2C")
                    continue
                if line.startswith(" -1"):
                    data.append(line)
                elif line.startswith(" -3"):
                    break
        # Not by 12-character columns: a Windows build's numbers are 12 or 13
        # wide (_FRD_VALUE_RE)
        for node, values in zip(*_parse_frd_data_lines(data)):
            coordinates[int(node)] = values[:3]
        return coordinates

    def parse_element_nodes(self, frd_file: str) -> Dict[int, List[int]]:
        """Read the element connectivity block of an FRD file.

        CalculiX reports beam and shell results on the solid elements it
        expands them into. Those keep the number of the element they came
        from, so this is the link from an input element to the result nodes.

        Args:
            frd_file (str): Path to the FRD file.

        Returns:
            Dict[int, List[int]]: Node IDs of each element; empty if the file
            is missing or has no element block.
        """
        element_nodes: Dict[int, List[int]] = {}
        if not os.path.exists(frd_file):
            return element_nodes
        in_block = False
        current: Optional[List[int]] = None
        with open(frd_file, "r") as fh:
            for line in fh:
                if not in_block:
                    in_block = line.startswith("    3C")
                    continue
                if line.startswith(" -1"):
                    current = element_nodes.setdefault(int(line[3:13]), [])
                elif line.startswith(" -2") and current is not None:
                    body = line[3:].rstrip("\n")
                    current.extend(
                        int(body[i : i + 10])
                        for i in range(0, len(body), 10)
                        if body[i : i + 10].strip()
                    )
                elif line.startswith(" -3"):
                    break
        return element_nodes

    def parse_stresses(self, frd_file: str) -> List[StressResult]:
        """
        Parse stress results from FRD file.

        Args:
            frd_file (str): Path to the FRD file.

        Returns:
            List[StressResult]: List of stress result objects.

        Raises:
            ResultProcessingError: If stress results cannot be parsed.
        """
        try:
            logger.debug(f"Parsing stress results from {frd_file}")

            # Read the FRD file
            try:
                content = self.parse_file_content(frd_file)
                lines = content.splitlines()
            except (FileNotFoundError, IOError) as e:
                logger.error(f"Error reading FRD file: {str(e)}")
                raise ResultProcessingError(
                    f"The result file with the stresses cannot be read: {e}",
                    code="E-RES-001",
                ) from e

            stresses = []
            names = self.load_case_names or []
            step_index = 0  # one stress block per *STEP, as for displacements
            for block in _frd_result_blocks(lines, lambda line: "STRESS" in line):
                load_case = (
                    names[step_index]
                    if step_index < len(names)
                    else f"step_{step_index + 1}"
                )
                for element_id, values in zip(*_parse_frd_data_lines(block)):
                    if len(values) < 6:
                        continue
                    result = StressResult(reference_element=element_id)
                    result.values.update(
                        sxx=values[0],
                        syy=values[1],
                        szz=values[2],
                        sxy=values[3],
                        syz=values[4],
                        sxz=values[5],
                    )
                    result.metadata["load_case"] = load_case
                    stresses.append(result)
                step_index += 1

            logger.info(f"Parsed {len(stresses)} stress results")
            return stresses

        except ResultProcessingError:
            raise
        except Exception as e:
            logger.error(f"Error parsing stress results: {str(e)}")
            raise ResultProcessingError(
                f"The stresses cannot be read from the result file: "
                f"{type(e).__name__}: {e}",
                code="E-RES-001",
            ) from e

    def parse_strains(self, frd_file: str) -> List[StrainResult]:
        """
        Parse strain results from FRD file.

        Args:
            frd_file (str): Path to the FRD file.

        Returns:
            List[StrainResult]: List of strain result objects.

        Raises:
            ResultProcessingError: If strain results cannot be parsed.
        """
        try:
            logger.debug(f"Parsing strain results from {frd_file}")

            # Read the FRD file
            try:
                content = self.parse_file_content(frd_file)
                lines = content.splitlines()
            except (FileNotFoundError, IOError) as e:
                logger.error(f"Error reading FRD file: {str(e)}")
                raise ResultProcessingError(
                    f"The result file with the strains cannot be read: {e}",
                    code="E-RES-001",
                ) from e

            strains = []
            for block in _frd_result_blocks(lines, lambda line: "STRAIN" in line):
                for element_id, values in zip(*_parse_frd_data_lines(block)):
                    if len(values) < 6:
                        continue
                    result = StrainResult(reference_element=element_id)
                    result.values.update(
                        exx=values[0],
                        eyy=values[1],
                        ezz=values[2],
                        exy=values[3],
                        eyz=values[4],
                        exz=values[5],
                    )
                    strains.append(result)

            logger.info(f"Parsed {len(strains)} strain results")
            return strains

        except ResultProcessingError:
            raise
        except Exception as e:
            logger.error(f"Error parsing strain results: {str(e)}")
            raise ResultProcessingError(
                f"The strains cannot be read from the result file: "
                f"{type(e).__name__}: {e}",
                code="E-RES-001",
            ) from e

    def parse_reactions(self, dat_file: str) -> List[ReactionForceResult]:
        """
        Parse reaction force results from DAT file.

        Args:
            dat_file (str): Path to the DAT file.

        Returns:
            List[ReactionForceResult]: List of reaction force result objects.

        Raises:
            ResultProcessingError: If reaction forces cannot be parsed.
        """
        try:
            logger.debug(f"Parsing reaction forces from {dat_file}")
            reactions = []

            # Check if the file exists
            if not os.path.exists(dat_file):
                logger.warning(f"DAT file not found: {dat_file}")
                return reactions

            # Read the DAT file
            try:
                content = self.parse_file_content(dat_file)
                lines = content.splitlines()
            except (FileNotFoundError, IOError) as e:
                logger.warning(f"Error reading DAT file: {str(e)}")
                return reactions

            # Log the sections found in the file for debugging
            section_markers = []
            in_forces_section = False
            for i, line in enumerate(lines[:100]):  # Check first 100 lines
                if "forces" in line.lower() and any(
                    kw in line.lower() for kw in ["fx", "fy", "fz", "mx", "my", "mz"]
                ):
                    section_markers.append(f"Line {i}: {line.strip()}")
                    in_forces_section = True
                elif in_forces_section and not line.strip():
                    in_forces_section = False

            logger.debug(f"DAT file sections: {', '.join(section_markers)}")

            # Find the line with the node header
            node_header_found = False
            in_force_section = False

            for i, line in enumerate(lines):
                line_lower = line.lower()

                # Look for section header with force components
                if "forces" in line_lower and any(
                    marker in line_lower for marker in ["fx", "fy", "fz"]
                ):
                    logger.debug(f"Found forces section at line {i}: {line}")
                    in_force_section = True
                    continue

                # Skip header line with column names
                if (
                    in_force_section
                    and "node" in line_lower
                    and any(marker in line_lower for marker in ["fx", "fy", "fz"])
                ):
                    logger.debug(f"Found force header at line {i}: {line}")
                    node_header_found = True
                    continue

                # Parse data lines
                if node_header_found:
                    # Skip empty lines or total force line
                    if not line.strip() or "total" in line.lower():
                        # End of section
                        in_force_section = False
                        node_header_found = False
                        continue

                    # Try to parse reaction force line
                    try:
                        parts = line.strip().split()
                        logger.debug(f"Parsing reaction line: {line}")

                        if len(parts) >= 7:  # node + 3 forces + 3 moments
                            node_id = parts[0]

                            # Parse forces and moments
                            forces = [float(parts[j + 1]) for j in range(3)]
                            moments = [float(parts[j + 4]) for j in range(3)]

                            # Create reaction force result
                            result = ReactionForceResult(reference_element=node_id)
                            result.set_forces(forces)
                            result.set_moments(moments)

                            reactions.append(result)
                            logger.debug(
                                f"Added reaction for node {node_id}: forces={forces}, moments={moments}"
                            )
                        else:
                            logger.warning(
                                f"Not enough values in reaction line: {line}"
                            )
                    except (ValueError, IndexError) as e:
                        logger.warning(
                            f"Error parsing reaction line: {line}, error: {e}"
                        )

            # If no results found, try to parse total reactions (TOTALS=ONLY format)
            if not reactions:
                logger.debug(
                    "No individual nodal reactions found, trying to parse total reactions"
                )
                reactions = self._parse_total_reactions(lines)

            # If still no results, try alternative formats
            if not reactions:
                logger.debug("No reaction forces found, trying alternative formats")
                reactions = self._parse_reactions_alternative_format(lines)

            logger.info(f"Parsed {len(reactions)} reaction force results")
            return reactions

        except ResultProcessingError:
            raise
        except Exception as e:
            logger.error(f"Error parsing reaction forces: {str(e)}")
            raise ResultProcessingError(
                f"The support forces cannot be read from the result file: "
                f"{type(e).__name__}: {e}",
                code="E-RES-001",
            ) from e

    def parse_node_forces(self, dat_file: str) -> List[Dict]:
        """Read the force on each support node, per step, from a DAT file.

        ``*NODE PRINT, TOTALS=YES`` with ``RF`` writes, for every step, a
        block headed ``forces (fx,fy,fz) for set ...`` with one line per node.
        There are no moments: CalculiX's beam and shell nodes have none.

        Args:
            dat_file (str): Path to the DAT file.

        Returns:
            List[Dict]: One record per step, in step order, with ``load_case``
            and ``forces``, a dict of node number to ``[fx, fy, fz]``. Empty
            if the file is missing or prints no nodal forces.
        """
        if not os.path.exists(dat_file):
            return []
        steps: List[Dict] = []
        current: Optional[Dict[int, List[float]]] = None
        names = self.load_case_names or []
        with open(dat_file, "r") as file:
            for line in file:
                text = line.strip()
                lowered = text.lower()
                if lowered.startswith("forces (fx,fy,fz)"):
                    current = {}
                    index = len(steps)
                    steps.append(
                        {
                            "load_case": (
                                names[index]
                                if index < len(names)
                                else f"step_{index + 1}"
                            ),
                            "forces": current,
                        }
                    )
                    continue
                if current is None or not text:
                    continue
                parts = text.split()
                try:
                    node = int(parts[0])
                    current[node] = [float(value) for value in parts[1:4]]
                except (ValueError, IndexError):
                    current = None  # the block has ended
                    continue
                if len(current[node]) != 3:
                    raise ResultProcessingError(
                        f"Cannot read the support force line {text!r} in {dat_file}",
                        code="E-RES-001",
                    )
        return steps

    def parse_spring_displacements(self, dat_file: str) -> List[Dict]:
        """Read the displacements of the springs' own nodes, per step.

        Each spring of an elastic support is on a node of its own whose first
        translation is what the spring resists (see
        ``UnifiedCalculixWriter._build_support_springs``); the steps print
        them as ``displacements (vx,vy,vz) for set SPRING_NODES``.

        Returns:
            One record per step, in step order, with ``load_case`` and
            ``displacements``, a dict of node number to ``[ux, uy, uz]``.
            Empty if the file is missing or the model has no springs.
        """
        if not os.path.exists(dat_file):
            return []
        steps: List[Dict] = []
        current: Optional[Dict[int, List[float]]] = None
        names = self.load_case_names or []
        with open(dat_file, "r") as file:
            for line in file:
                text = line.strip()
                lowered = text.lower()
                if lowered.startswith("displacements (vx,vy,vz) for set spring_nodes"):
                    current = {}
                    index = len(steps)
                    steps.append(
                        {
                            "load_case": (
                                names[index]
                                if index < len(names)
                                else f"step_{index + 1}"
                            ),
                            "displacements": current,
                        }
                    )
                    continue
                if current is None or not text:
                    continue
                parts = text.split()
                try:
                    node = int(parts[0])
                    values = [float(value) for value in parts[1:4]]
                except (ValueError, IndexError):
                    current = None  # the block has ended
                    continue
                if len(values) != 3:
                    raise ResultProcessingError(
                        f"Cannot read the spring displacement line {text!r} "
                        f"in {dat_file}",
                        code="E-RES-001",
                    )
                current[node] = values
        return steps

    # The forces of a support node's expanded nodes have to add up to the
    # force printed for the node itself, to this share of the largest force
    # in the step or of the forces added, which are a large couple where the
    # node takes a moment (the result file has six figures)
    _NODE_FORCE_TOLERANCE = 1e-4

    def _fields_of(
        self, sets: Dict[str, List[NodeValues]]
    ) -> Dict[str, Dict[str, NodeField]]:
        """The displacements and stresses of each step, as the exporter takes
        them (``ResultsExporter``)."""
        names = self.load_case_names or []
        fields: Dict[str, Dict[str, NodeField]] = {}
        row_of: Dict[int, int] = {}
        nodes = np.zeros(0, dtype=np.int64)
        for kind, name, width, size in (
            ("displacement", "DISP", 3, magnitudes),
            ("stress", "STRESS", 6, von_mises),
        ):
            fields[kind] = {}
            for index, found in enumerate(sets[name]):
                if not np.array_equal(found.nodes, nodes):
                    nodes = found.nodes
                    row_of = {int(n): i for i, n in enumerate(nodes)}
                if found.values.shape[1] < width:
                    raise ResultProcessingError(
                        f"A set of results ({name}) in the result file has "
                        f"{found.values.shape[1]} value(s) a node, not {width}.",
                        code="E-RES-001",
                    )
                values = found.values[:, :width]
                case = names[index] if index < len(names) else f"step_{index + 1}"
                fields[kind][case] = NodeField(row_of, nodes, values, size(values))
        return fields

    def parse_support_node_moments(
        self,
        frd_file: str,
        node_forces: Optional[List[Dict]] = None,
        forces: Optional[List[NodeValues]] = None,
    ) -> List[Dict]:
        """The moment each support node takes, per step, from an FRD file.

        CalculiX gives a beam or shell node no moment. With ``RF`` under
        ``*NODE FILE`` it does write the force on every node of the solids it
        expands the elements into, and the forces on the ones that belong to
        a support node, taken about that node, are the moment the support
        takes there: a clamped end, a clamped slab edge and a support that a
        member runs on past alike. An expanded node belongs to the node of
        its element that it is nearest to.

        CalculiX 2.21 and earlier misreport these forces at a clamped member
        end, as they do the force printed for the node; whoever uses the
        moments has to check the forces first.

        Args:
            frd_file (str): Path to the FRD file.
            forces: The ``FORC`` sets of the file, where they have been read
                (``read_node_values()``).
            node_forces: What ``parse_node_forces`` returned. A node whose
                expanded nodes do not add up to its printed force was not
                attributed correctly and gets no moment.

        Returns:
            List[Dict]: One record per step, in step order, with ``load_case``
            and ``moments``, a dict of node number to ``[mx, my, mz]`` about
            the node. A node with an element the result file does not list (a
            user element) is left out. Empty if the model records no support
            node elements or the file has no forces.
        """
        recorded = getattr(self.domain_model, "support_node_elements", None)
        if not isinstance(recorded, dict) or not recorded:
            return []
        if not os.path.exists(frd_file) or not self.element_nodes:
            return []
        arms: Dict[int, Dict[int, np.ndarray]] = {}
        for node, (position, elements) in recorded.items():
            if not elements or any(e not in self.element_nodes for e in elements):
                continue
            own = np.array(position, dtype=float)
            expanded: Dict[int, np.ndarray] = {}
            for elem_id, others in elements.items():
                rest = np.array(others, dtype=float).reshape(-1, 3)
                for result_node in self.element_nodes[elem_id]:
                    point = self.node_coordinates.get(result_node)
                    if point is None:
                        continue
                    arm = np.array(point, dtype=float) - own
                    reach = np.linalg.norm(rest - np.array(point), axis=1)
                    if not len(reach) or np.linalg.norm(arm) < reach.min():
                        expanded[result_node] = arm
            arms[node] = expanded
        wanted = {n for expanded in arms.values() for n in expanded}

        blocks: List[Dict[int, List[float]]] = []
        current: Optional[Dict[int, List[float]]] = None
        for found in forces or ():
            rows = np.flatnonzero(np.isin(found.nodes, list(wanted)))
            blocks.append(
                {int(found.nodes[i]): found.values[i, :3].tolist() for i in rows}
            )
        with open(frd_file if forces is None else os.devnull, "r") as fh:
            for line in fh:
                if line.startswith(" -4"):
                    current = {} if line[5:13].strip() == "FORC" else None
                    if current is not None:
                        blocks.append(current)
                elif current is None:
                    continue
                elif line.startswith(" -1"):
                    result_node = int(line[3:13])
                    if result_node in wanted:
                        current[result_node] = _parse_frd_data_line(line)[1][:3]
                elif line.startswith(" -3"):
                    current = None

        names = self.load_case_names or []
        steps: List[Dict] = []
        for index, block in enumerate(blocks):
            printed = (
                node_forces[index]["forces"]
                if node_forces and index < len(node_forces)
                else None
            )
            largest = max(
                (float(np.linalg.norm(f)) for f in (printed or {}).values()),
                default=0.0,
            )
            moments: Dict[int, List[float]] = {}
            for node, expanded in arms.items():
                if any(n not in block for n in expanded):
                    continue
                force = np.zeros(3)
                moment = np.zeros(3)
                added = 0.0
                for result_node, arm in expanded.items():
                    nodal = np.array(block[result_node], dtype=float)
                    force += nodal
                    moment += np.cross(arm, nodal)
                    added += float(np.linalg.norm(nodal))
                if printed is not None:
                    if node not in printed:
                        continue
                    apart = float(np.linalg.norm(force - np.array(printed[node])))
                    if apart > self._NODE_FORCE_TOLERANCE * max(largest, added):
                        logger.warning(
                            f"The forces on the expanded nodes of support node "
                            f"{node} add up to {force.tolist()}, not to the "
                            f"{printed[node]} printed for it: no moment is "
                            "taken from them."
                        )
                        continue
                moments[node] = [float(v) for v in moment]
            steps.append(
                {
                    "load_case": (
                        names[index] if index < len(names) else f"step_{index + 1}"
                    ),
                    "moments": moments,
                }
            )
        return steps

    def _correct_user_element_forces(self, parsed_results: Dict[str, Any]) -> None:
        """Put right the forces CalculiX printed at support nodes of U1 elements.

        CalculiX adds a U1 element's end forces to its nodes with the wrong
        sign at the element's first node, and from a recovery that does not
        match the element (``aiz.19``; see ``user_element_forces``). At a
        support node where only U1 elements meet, the force and the moment
        inside the structure are worked out from the elements' stiffness and
        the solver's displacements instead, and the printed total for the
        support nodes is corrected by as much. A node where U1 elements meet
        other elements (only possible on a patched CalculiX) is left alone.
        """
        elements = getattr(self.domain_model, "user_elements", None)
        recorded = getattr(self.domain_model, "support_node_elements", None)
        steps = parsed_results.get("support_node_forces") or []
        if not isinstance(elements, dict) or not elements or not steps:
            return
        if not isinstance(recorded, dict):
            return
        nodes = {
            node
            for node, (_, at_node) in recorded.items()
            if at_node and all(e in elements for e in at_node)
        }
        if not nodes:
            return
        involved = {
            n
            for element in elements.values()
            if nodes.intersection(element["nodes"])
            for n in element["nodes"]
        }
        by_case: Dict[str, Dict[int, List[float]]] = {}
        for result in parsed_results.get("displacement", []):
            node = int(result.reference_element)
            if node in involved:
                case = result.metadata.get("load_case")
                by_case.setdefault(case, {})[node] = list(
                    result.get_translations()
                ) + list(result.get_rotations())

        moment_steps = parsed_results.get("support_node_moments") or []
        if len(moment_steps) != len(steps):
            moment_steps = [
                {"load_case": step["load_case"], "moments": {}} for step in steps
            ]
            parsed_results["support_node_moments"] = moment_steps
        totals = [
            r
            for r in parsed_results.get("reaction", [])
            if getattr(r, "reference_element", None) == "TOTAL"
        ]
        worked_out: List[Dict[int, np.ndarray]] = []
        changes: List[np.ndarray] = []
        for step in steps:
            moved = by_case.get(step["load_case"], {})
            missing = involved - set(moved)
            if missing:
                raise ResultProcessingError(
                    f"Load case {step['load_case']}: the result file has no "
                    f"displacement for node(s) {sorted(missing)[:5]} of the U1 "
                    "elements at the supports, so their reactions cannot be "
                    "worked out.",
                    code="E-RES-004",
                )
            forces = {
                node: force
                for node, force in u1_nodal_forces(elements, moved, nodes).items()
                if node in step["forces"]
            }
            worked_out.append(forces)
            changes.append(
                sum(
                    (
                        force[:3] - np.array(step["forces"][node], dtype=float)
                        for node, force in forces.items()
                    ),
                    np.zeros(3),
                )
            )

        # The matrix is CalculiX's as of 2.23. Statics says which is right:
        # the reactions have to balance the loads
        ours = [self._balances(i, totals, change) for i, change in enumerate(changes)]
        solver = [self._balances(i, totals, np.zeros(3)) for i in range(len(steps))]
        if not all(ours) and all(solver):
            self._warn(
                "W-RES-004",
                "The solver's own forces at the supports of U1 elements "
                "balance the loads and those worked out from the U1 stiffness "
                "do not: this version of CalculiX has changed its U1 element, "
                "and the solver's forces are given, with no moments. Report "
                "it: analysis/user_element_forces.py needs bringing up to date.",
            )
            return
        if not all(ours):
            self._warn(
                "W-RES-003",
                "The forces at the supports of U1 elements, worked out from "
                "the U1 stiffness of CalculiX 2.23 because the solver's are "
                "wrong, do not balance the loads (nor do the solver's): this "
                "version of CalculiX may have a different U1 element. Do not "
                "rely on the reactions.",
            )
        elif all(solver):
            self._warn(
                "W-RES-005",
                "The solver's own forces at the supports of U1 elements "
                "balance the loads: this version of CalculiX has put right "
                "what 2.23 gets wrong there. The reactions given are worked "
                "out from the U1 stiffness and agree with them.",
            )
        for index, step in enumerate(steps):
            for node, force in worked_out[index].items():
                step["forces"][node] = [float(v) for v in force[:3]]
                moment_steps[index]["moments"][node] = [float(v) for v in force[3:]]
            if index < len(totals):
                total = totals[index]
                total.set_forces(
                    [float(v) for v in np.array(total.get_forces()) + changes[index]]
                )

    def _balances(
        self, index: int, totals: List[ReactionForceResult], change: np.ndarray
    ) -> bool:
        """Whether the printed total of step ``index``, changed by ``change``,
        balances the step's loads. True when the loads are not known."""
        loads = getattr(self.domain_model, "applied_load_totals", None)
        on_nodes = getattr(self.domain_model, "support_node_loads", None)
        if not isinstance(loads, list) or index >= len(loads) or index >= len(totals):
            return True
        load = np.array(loads[index][:3], dtype=float)
        reaction = np.array(totals[index].get_forces(), dtype=float) + change
        if isinstance(on_nodes, list) and index < len(on_nodes):
            for node_load in on_nodes[index].values():
                reaction -= np.array(node_load[:3], dtype=float)
        size = max(float(np.linalg.norm(load)), float(np.linalg.norm(reaction)))
        return float(np.linalg.norm(reaction + load)) <= max(
            BALANCE_NOISE_N, BALANCE_LIMIT * size
        )

    def _warn(self, code: str, message: str) -> None:
        """A warning for the results; ``code`` is one of ``utils.messages.KINDS``."""
        record_warning(self.domain_model, code, message)

    def _parse_total_reactions(self, lines: List[str]) -> List[ReactionForceResult]:
        """
        Parse total reaction forces from CalculiX TOTALS=ONLY format.

        When CalculiX is run with *NODE PRINT, TOTALS=ONLY, it outputs only
        the sum of all reaction forces, not individual nodal values. This is
        useful for equilibrium checking.

        Format:
            total force (fx,fy,fz) for set ALL_BC_NODES and time  0.1000000E+01

                    0.000000E+00  0.000000E+00  -4.000000E+04

        Args:
            lines (List[str]): The lines of the DAT file.

        Returns:
            List[ReactionForceResult]: One total per step, in step order, each
            tagged with its load case name in ``metadata["load_case"]``.
        """
        reactions = []

        for i, line in enumerate(lines):
            line_lower = line.lower()

            # Look for total force line
            if "total force" in line_lower and (
                "fx" in line_lower or "fy" in line_lower or "fz" in line_lower
            ):
                logger.debug(f"Found total force line at {i}: {line.strip()}")

                # The next non-empty line should have the force values
                for j in range(i + 1, min(i + 5, len(lines))):
                    value_line = lines[j].strip()

                    if not value_line:
                        continue

                    try:
                        # Parse the force values
                        parts = value_line.split()
                        if len(parts) >= 3:
                            forces = [float(parts[k]) for k in range(3)]

                            # Create a single reaction force result for the totals
                            # Use "TOTAL" as reference element to indicate this is summed
                            result = ReactionForceResult(reference_element="TOTAL")
                            result.set_forces(forces)
                            result.set_moments(
                                [0.0, 0.0, 0.0]
                            )  # Totals don't include moments typically
                            step = len(reactions)
                            names = self.load_case_names or []
                            result.add_metadata(
                                "load_case",
                                (
                                    names[step]
                                    if step < len(names)
                                    else f"step_{step + 1}"
                                ),
                            )

                            reactions.append(result)
                            logger.info(f"Parsed total reaction forces: {forces}")
                            break
                    except (ValueError, IndexError) as e:
                        logger.warning(
                            f"Error parsing total force values: {value_line}, error: {e}"
                        )

        return reactions

    def _parse_reactions_alternative_format(
        self, lines: List[str]
    ) -> List[ReactionForceResult]:
        """
        Parse reaction forces from alternative formats in the data lines.

        Args:
            lines (List[str]): The lines of the DAT file.

        Returns:
            List[ReactionForceResult]: List of reaction force result objects.
        """
        reactions = []

        # Look for alternative format sections
        for i, line in enumerate(lines):
            line_lower = line.lower()

            # Sometimes reactions are listed as "print fs"
            if "print fs" in line_lower or "print f" in line_lower:
                logger.debug(f"Found alternative reaction section at line {i}: {line}")

                # Parse the next lines for reaction data
                for j in range(i + 1, min(i + 20, len(lines))):
                    data_line = lines[j].strip()

                    # Skip empty lines or headers
                    if not data_line or not data_line[0].isdigit():
                        continue

                    try:
                        parts = data_line.split()
                        if len(parts) >= 4:  # At least node_id + 3 forces
                            node_id = parts[0]
                            forces = [float(parts[j + 1]) for j in range(3)]
                            moments = [
                                0.0,
                                0.0,
                                0.0,
                            ]  # Default if not available

                            # Extract moments if available
                            if len(parts) >= 7:
                                moments = [float(parts[j + 4]) for j in range(3)]

                            result = ReactionForceResult(reference_element=node_id)
                            result.set_forces(forces)
                            result.set_moments(moments)

                            reactions.append(result)
                            logger.debug(
                                f"Added reaction from alternative format for node {node_id}"
                            )
                    except (ValueError, IndexError) as e:
                        logger.warning(
                            f"Error parsing alternative reaction line: {data_line}, error: {e}"
                        )

        return reactions

    @staticmethod
    def parse_file_content(file_path: str) -> str:
        """Return the text of a result file.

        Args:
            file_path (str): Path to the file to read.

        Returns:
            str: The content of the file.
        """
        with open(file_path, "r") as f:
            return f.read()

    def parse_buckling_eigenvalues(
        self, dat_file: str
    ) -> List[List[Tuple[int, float]]]:
        """Parse the buckling factors of each *BUCKLE step from a .dat file.

        CalculiX writes the factors of each step under a heading of their
        own, ``B U C K L I N G   F A C T O R   O U T P U T``, a data line
        per mode: its number and its factor. They are of the loads in the
        input file beside it, which may say that it has the loads given
        times a scale (``buckling_loads.BUCKLING_LOAD_SCALE``): the factors
        returned are of the loads given.

        Args:
            dat_file: Path to the .dat file produced by CalculiX.

        Returns:
            For each *BUCKLE step in order, its ``(mode, factor)`` pairs.

        Raises:
            ResultProcessingError: When the input file of an analysis whose
                sets of loads are known is not there to say its scale.
        """
        steps: List[List[Tuple[int, float]]] = []
        if not os.path.exists(dat_file):
            logger.warning(f"DAT file not found: {dat_file}")
            return steps

        try:
            with open(dat_file) as f:
                in_block = False
                for line in f:
                    # CalculiX writes the section header with spaced letters:
                    # "B U C K L I N G   F A C T O R   O U T P U T"
                    if "B U C K L I N G" in line or "BUCKLING FACTOR" in line:
                        if not in_block:
                            steps.append([])
                        in_block = True
                        continue
                    if in_block:
                        parts = line.split()
                        if len(parts) == 2:
                            try:
                                steps[-1].append((int(parts[0]), float(parts[1])))
                            except ValueError:
                                pass  # Non-data line — skip, don't end block
                        elif parts and steps[-1]:
                            # End block only after data is collected so column
                            # headers ("MODE NO  BUCKLING") don't prematurely stop
                            in_block = False
        except (IOError, OSError) as e:
            logger.warning(f"Error reading DAT file {dat_file}: {e}")

        scale = self._buckling_load_scale(dat_file) if any(steps) else 1.0
        steps = [[(mode, f * scale) for mode, f in step] for step in steps if step]
        logger.info(
            f"Parsed the buckling factors of {len(steps)} step(s) from {dat_file}"
        )
        return steps

    def _buckling_load_scale(self, dat_file: str) -> float:
        """What the loads of a buckling analysis were written times."""
        inp_file = os.path.splitext(dat_file)[0] + ".inp"
        if os.path.exists(inp_file):
            return written_load_scale(inp_file)
        if self.buckling_load_sets:
            raise ResultProcessingError(
                f"The input file {inp_file} is not beside the results of the "
                "buckling analysis: it says what the loads were written times, "
                "which the factors are of.",
                code="E-RES-008",
            )
        return 1.0

    # The blocks of a *FREQUENCY step in the .dat file, by their headings
    _FREQUENCY_BLOCKS = {
        "E I G E N V A L U E   O U T P U T": "eigenvalues",
        "P A R T I C I P A T I O N   F A C T O R S": "participation",
        "E F F E C T I V E   M O D A L   M A S S": "effective_mass",
        "T O T A L   E F F E C T I V E   M A S S": "total_effective_mass",
        "F R A C T I O N   O F   T O T A L S": "fraction",
    }

    def parse_frequencies(self, dat_file: str) -> Dict[str, Any]:
        """Read the modes of a ``*FREQUENCY`` step from a CalculiX .dat file.

        CalculiX prints, mode by mode, the eigenvalue (omega squared), the
        angular frequency and the frequency (real parts; a negative
        eigenvalue has an imaginary angular frequency instead), then the
        participation factors and the effective modal masses for the three
        translations and the three rotations about the global origin, and
        the total effective mass, which is the mass of every node free to
        move that way.

        Args:
            dat_file: Path to the .dat file produced by CalculiX.

        Returns:
            ``{"modes": [...], "total_effective_mass": [6 values]}``, each
            mode a dict with ``mode``, ``eigenvalue``, ``angular_frequency``
            (rad/s), ``frequency`` (Hz), ``imaginary_angular_frequency``,
            ``participation`` and ``effective_mass`` (6 values each, where
            printed). Empty when the file has no eigenvalue output.
        """
        modes: Dict[int, Dict[str, Any]] = {}
        totals: List[float] = []
        block = None
        with open(dat_file) as f:
            for line in f:
                heading = next(
                    (
                        name
                        for text, name in self._FREQUENCY_BLOCKS.items()
                        if text in line
                    ),
                    None,
                )
                if heading is not None:
                    block = heading
                    continue
                if "S T E P" in line:
                    block = None
                    continue
                parts = line.split()
                if block is None or not parts:
                    continue
                try:
                    values = [float(v) for v in parts[1:]]
                    number = int(parts[0])
                except ValueError:
                    if block == "total_effective_mass" and len(parts) == 6:
                        try:
                            totals = [float(v) for v in parts]
                        except ValueError:
                            pass
                    continue
                if block == "eigenvalues" and len(values) == 4:
                    modes[number] = {
                        "mode": number,
                        "eigenvalue": values[0],
                        "angular_frequency": values[1],
                        "frequency": values[2],
                        "imaginary_angular_frequency": values[3],
                    }
                elif block in ("participation", "effective_mass") and len(values) == 6:
                    if number in modes:
                        modes[number][block] = values
        logger.info(f"Parsed {len(modes)} modes from {dat_file}")
        if not modes:
            return {}
        return {
            "modes": [modes[n] for n in sorted(modes)],
            "total_effective_mass": totals,
        }

    def parse_beam_section_forces(self, dat_file: str) -> List[Dict]:
        """Parse beam section forces from the CalculiX DAT file.

        CalculiX writes beam section forces when ``*EL PRINT, ELSET=EALL`` / ``SF``
        appears in the input.  The DAT block looks like::

            beam section forces and moments

             element no.  integ. pt. no.     N          T         Mf1        Mf2        Vf1        Vf2
                  1           1       1.234E+03  0.000E+00  ...

        Column order is N (axial), T (torsion), Mf1/Mf2 (bending moments),
        Vf1/Vf2 (shear forces).  The exact column headers vary across CalculiX
        versions; this parser uses positional extraction after detecting the block.

        Returns:
            List of dicts with keys: ``element_id`` (int), ``integ_pt`` (int),
            ``N`` (float), ``T`` (float), ``Mf1`` (float), ``Mf2`` (float),
            ``Vf1`` (float), ``Vf2`` (float), ``load_case`` (str).
        """
        results: List[Dict] = []
        if not os.path.exists(dat_file):
            return results

        try:
            with open(dat_file) as fh:
                lines = fh.readlines()
        except (IOError, OSError) as e:
            logger.warning(f"Could not read DAT file for section forces: {e}")
            return results

        step_index = 0
        in_block = False
        past_header = False

        for line in lines:
            stripped = line.strip()

            # Detect a new step boundary so we can label results by load case
            if stripped.lower().startswith("step") and stripped.lower() != "step":
                step_index += 1
                in_block = False
                past_header = False
                continue

            # Detect the section-force block header
            if "beam section forces" in stripped.lower():
                in_block = True
                past_header = False
                continue

            if not in_block:
                continue

            # Skip the column-header line (contains letters like N, T, Mf1…)
            if not past_header:
                if stripped and not stripped[0].isdigit() and not stripped[0] == "-":
                    continue  # still a header line
                past_header = True

            # Empty line signals end of this block
            if not stripped:
                if past_header:
                    in_block = False
                    past_header = False
                continue

            # Parse a data line: elem_no  integ_pt  N  T  Mf1  Mf2  Vf1  Vf2
            parts = stripped.split()
            if len(parts) < 4:
                continue
            try:
                elem_id = int(parts[0])
                integ_pt = int(parts[1])
                floats = [float(p) for p in parts[2:]]
            except (ValueError, IndexError):
                continue

            # Map positional floats to named quantities
            # CalculiX B31 SF output order: N, T, Mf1, Mf2, Vf1, Vf2
            lc_name = (
                self.load_case_names[step_index - 1]
                if self.load_case_names and 0 < step_index <= len(self.load_case_names)
                else (f"step_{step_index}" if step_index else "_combined")
            )
            entry: Dict = {
                "element_id": elem_id,
                "integ_pt": integ_pt,
                "N": floats[0] if len(floats) > 0 else 0.0,
                "T": floats[1] if len(floats) > 1 else 0.0,
                "Mf1": floats[2] if len(floats) > 2 else 0.0,
                "Mf2": floats[3] if len(floats) > 3 else 0.0,
                "Vf1": floats[4] if len(floats) > 4 else 0.0,
                "Vf2": floats[5] if len(floats) > 5 else 0.0,
                "load_case": lc_name,
            }
            results.append(entry)

        logger.info(f"Parsed {len(results)} beam section force records from {dat_file}")
        return results

    def parse_results(self, result_files: Dict[str, str]) -> Dict[str, List[Result]]:
        """
        Parse all result files and create domain model result objects.

        Args:
            result_files (Dict[str, str]): Dictionary of result file paths by type.

        Returns:
            Dict[str, List[Result]]: Dictionary of parsed results by result type.

        Raises:
            ResultProcessingError: If result files cannot be parsed.
        """
        self.element_nodes = {}
        self.node_coordinates = {}
        parsed_results = {
            "displacement": [],
            "stress": [],
            "reaction": [],
            "buckling": [],
            "modal": {},
            "mode_shapes": [],
            "section_forces": [],
            "support_node_forces": [],
            "support_node_moments": [],
            "spring_node_displacements": [],
        }

        try:
            # An analysis that wrote no displacements has no results; an
            # empty set would read as a structure that does not move
            if "results" not in result_files:
                raise ResultProcessingError(
                    "CalculiX wrote no result file (.frd), so there are no "
                    "results to read.",
                    code="E-RES-002",
                )

            # Parse FRD file for displacements and stresses
            if "results" in result_files:
                frd_file = result_files["results"]
                logger.info(f"Parsing FRD file: {frd_file}")

                # Parse displacement results
                sets: Optional[Dict[str, List[NodeValues]]] = None
                if self._as_node_fields:
                    sets = read_node_values(frd_file, ("DISP", "STRESS", "FORC"))
                    self.node_fields = self._fields_of(sets)
                    displacements = []
                else:
                    displacements = self.parse_displacements(frd_file)
                if not displacements and not self.node_fields.get("displacement"):
                    raise ResultProcessingError(
                        f"The result file {frd_file} holds no displacements.",
                        code="E-RES-002",
                    )
                parsed_results["displacement"].extend(displacements)

                # Parse stress results
                if sets is None:
                    parsed_results["stress"].extend(self.parse_stresses(frd_file))

                # Element connectivity, for attributing results to members
                self.element_nodes = self.parse_element_nodes(frd_file)
                self.node_coordinates = self.parse_node_coordinates(frd_file)

            # Parse DAT file for reaction forces and buckling eigenvalues
            if "data" in result_files:
                dat_file = result_files["data"]
                logger.info(f"Parsing DAT file: {dat_file}")

                # Parse reaction forces
                reactions = self.parse_reactions(dat_file)
                parsed_results["reaction"].extend(reactions)
                parsed_results["support_node_forces"] = self.parse_node_forces(dat_file)
                parsed_results["spring_node_displacements"] = (
                    self.parse_spring_displacements(dat_file)
                )
                if "results" in result_files:
                    parsed_results["support_node_moments"] = (
                        self.parse_support_node_moments(
                            result_files["results"],
                            parsed_results["support_node_forces"],
                            None if sets is None else sets["FORC"],
                        )
                    )
                self._correct_user_element_forces(parsed_results)

                # Parse buckling eigenvalues (non-empty only for buckling analyses)
                eigenvalues = self.parse_buckling_eigenvalues(dat_file)
                parsed_results["buckling"].extend(eigenvalues)
                if eigenvalues:
                    self._set_mode_shapes_apart(
                        parsed_results,
                        eigenvalues,
                        self.buckling_load_sets or [ALL_LOADS],
                        self._buckling_load_scale(dat_file),
                    )

                # The modes of a modal analysis: every set of displacements
                # in the result file is the shape of one
                modal = self.parse_frequencies(dat_file)
                if modal:
                    parsed_results["modal"] = modal
                    if not self._as_node_fields:
                        self._take_mode_shapes(parsed_results, modal["modes"])

                # Parse beam section forces (written by *EL PRINT, SF)
                section_forces = self.parse_beam_section_forces(dat_file)
                parsed_results["section_forces"].extend(section_forces)

            # Beam section forces, integrated from the stresses of the solids
            # the beams were expanded into
            computed = self.compute_beam_section_forces(
                parsed_results["stress"],
                # A second-order run's stresses are on the deformed solid
                (
                    parsed_results["displacement"]
                    if getattr(self.domain_model, "second_order_run", None)
                    else None
                ),
            )
            if computed:
                parsed_results["section_forces"] = computed
            # and for U1 elements, from their stiffness
            parsed_results["section_forces"].extend(
                self.compute_user_element_section_forces(parsed_results["displacement"])
            )

            # Map results to domain model entities if a model is provided
            if self.domain_model:
                self._map_results_to_domain(parsed_results)

            return parsed_results

        except ResultProcessingError:
            raise
        except Exception as e:
            raise ResultProcessingError(
                f"The result files cannot be read: {type(e).__name__}: {e}",
                code="E-RES-001",
            ) from e

    @staticmethod
    def _set_mode_shapes_apart(
        parsed_results: Dict[str, List],
        steps: List[List[Tuple[int, float]]],
        names: List[str],
        scale: float = 1.0,
    ) -> None:
        """Move the mode shapes of a buckling analysis out of the displacements.

        The result file of each ``*BUCKLE`` step has the displacements under
        the loads of the step first, and then one set per mode: its shape,
        on a scale of the solver's own. Those are not displacements, and
        read as load cases they are a structure moving by some arbitrary
        amount. The displacements are named after the step's loads
        (*names*); the shapes of the governing step, the one that buckles
        first, are kept as ``Mode <n>``, as those of a modal analysis are.
        The others are in the result file only. The displacements are put
        back to the loads given: the file has them under those times *scale*.

        Raises:
            ResultProcessingError: When the result file does not have a set
                of displacements under each step's loads and one per mode.
        """
        displacements = parsed_results["displacement"]
        blocks: List[Any] = []
        for result in displacements:
            label = result.metadata.get("load_case")
            if label not in blocks:
                blocks.append(label)
        expected = sum(1 + len(step) for step in steps)
        if len(names) != len(steps) or len(blocks) != expected:
            raise ResultProcessingError(
                f"The buckling analysis has {len(names)} set(s) of loads, and "
                f"CalculiX reported the factors of {len(steps)} step(s) and "
                f"{len(blocks)} set(s) of displacements, where {expected} "
                "were expected.",
                code="E-RES-008",
            )
        governing = governing_set(steps)
        governing = 0 if governing is None else governing
        rename: Dict[Any, Tuple[str, bool]] = {}
        index = 0
        for number, (name, step) in enumerate(zip(names, steps)):
            rename[blocks[index]] = (name, False)
            for mode, _ in step:
                index += 1
                if number == governing:
                    rename[blocks[index]] = (f"Mode {mode}", True)
            index += 1
        kept: List[Any] = []
        shapes: List[Any] = []
        for result in displacements:
            new = rename.get(result.metadata.get("load_case"))
            if new is None:
                continue
            result.add_metadata("load_case", new[0])
            if not new[1] and scale != 1.0:
                for key, value in result.values.items():
                    result.values[key] = value / scale
            (shapes if new[1] else kept).append(result)
        parsed_results["displacement"] = kept
        parsed_results["mode_shapes"] = shapes

    @staticmethod
    def _take_mode_shapes(parsed_results: Dict[str, Any], modes: List[Dict]) -> None:
        """Move the displacements of a modal analysis to its mode shapes.

        The result file of a ``*FREQUENCY`` step has one set of
        displacements per mode, in mode order, each scaled so that its
        generalised mass is one. They are shapes, not displacements, and
        are named ``Mode <n>``.
        """
        names = {f"step_{i + 1}": f"Mode {m['mode']}" for i, m in enumerate(modes)}
        for result in parsed_results["displacement"]:
            step = result.metadata.get("load_case")
            result.add_metadata("load_case", names.get(step, step))
        parsed_results["mode_shapes"] = parsed_results["displacement"]
        parsed_results["displacement"] = []

    def compute_beam_section_forces(
        self,
        stresses: List[StressResult],
        displacements: Optional[List[DisplacementResult]] = None,
    ) -> List[Dict]:
        """Integrate section forces for every beam element with a known frame.

        Uses the element connectivity and node positions of the last FRD file
        parsed and the section axes the input writer recorded in the model
        (``StructuralModel.beam_section_frames``). See
        ``analysis/section_forces.py`` for the method and the conventions.

        Args:
            stresses (List[StressResult]): Nodal stresses, tagged by load case.
            displacements: The nodal displacements of a geometrically
                nonlinear run, tagged the same way: each cross-section is
                then taken on the deformed solid, as the plane its nodes
                moved to (``element_section_forces``).

        Each element's axis is turned to point the way its member does,
        from the first point of the member's geometry to the last, so that
        the signs of shear and torque are the same all along a member.

        Returns:
            List[Dict]: One record per element, cross-section and load case,
            with ``element_id``, ``load_case``, ``position``, ``distance``
            (along the member from its start; absent if the element belongs to
            no member), ``N``, ``Vf1``, ``Vf2``, ``T``, ``Mf1`` and ``Mf2``,
            and ``centre``, ``force`` and ``moment`` in global axes. The ends
            of an element under a load that varies along it have
            ``end_correction`` as well, what is to be added there to the force
            and the moment (``StructuralModel.element_end_corrections``).
            Empty when the model has no beam frames or the file no
            connectivity.
        """
        frames = getattr(self.domain_model, "beam_section_frames", None) or {}
        if not isinstance(frames, dict) or not frames or not self.element_nodes:
            return []
        wanted = {node for elem in frames for node in self.element_nodes.get(elem, ())}
        components = ("sxx", "syy", "szz", "sxy", "syz", "sxz")
        by_case: Dict[str, Dict[int, List[float]]] = {}
        for result in stresses:
            try:
                node = int(result.reference_element)
            except (TypeError, ValueError):
                continue
            if node not in wanted:
                continue
            case = result.metadata.get("load_case", "_combined")
            by_case.setdefault(case, {})[node] = [
                result.values.get(name, 0.0) for name in components
            ]
        for case, field in self.node_fields.get("stress", {}).items():
            by_case[case] = {
                node: field.values[field.row_of[node]].tolist()
                for node in wanted
                if node in field.row_of
            }

        moved: Dict[str, Dict[int, List[float]]] = {}
        for result in displacements or ():
            try:
                node = int(result.reference_element)
            except (TypeError, ValueError):
                continue
            if node in wanted:
                case = result.metadata.get("load_case", "_combined")
                moved.setdefault(case, {})[node] = result.get_translations()

        # Member direction and start point of each element, where known
        directed: Dict[int, tuple] = {}
        owners = getattr(self.domain_model, "analysis_element_to_member", None) or {}
        for elem, (axis, direction_1) in frames.items():
            start, along = self._member_start_and_direction(owners.get(elem))
            if along is not None and float(np.dot(along, axis)) < 0:
                axis = tuple(-float(v) for v in axis)
            directed[elem] = (axis, direction_1, start, along)

        if not by_case:
            # A buckling or modal run, which has no stresses
            return []
        corrections = getattr(self.domain_model, "element_end_corrections", None)
        if not isinstance(corrections, list) or not any(corrections):
            corrections = [{}] * len(by_case)
        elif len(corrections) != len(by_case):
            raise ResultProcessingError(
                f"The loads along the beam elements were recorded for "
                f"{len(corrections)} step(s) and the result file has "
                f"{len(by_case)} load case(s), so the forces at the ends of the "
                "elements cannot be worked out.",
                code="E-RES-004",
            )

        records: List[Dict] = []
        for corrected, (case, nodal) in zip(corrections, by_case.items()):
            for elem, (axis, direction_1, start, along) in directed.items():
                nodes = self.element_nodes.get(elem)
                if not nodes:
                    continue
                for forces in element_section_forces(
                    nodes,
                    self.node_coordinates,
                    nodal,
                    axis,
                    direction_1,
                    moved.get(case, {}) if displacements is not None else None,
                ):
                    centre = forces["centre"]
                    if start is not None:
                        forces["distance"] = float(np.dot(centre - start, along))
                    if elem in corrected and forces["position"] != 0.0:
                        direction, values = corrected[elem]
                        at_start = forces["position"] < 0.0
                        if float(np.dot(direction, axis)) < 0.0:
                            # What is beyond a cross-section is the other part
                            values = [-v for v in values[6:] + values[:6]]
                        forces["end_correction"] = (
                            values[:6] if at_start else values[6:]
                        )
                    records.append({"element_id": elem, "load_case": case, **forces})
        return records

    def compute_user_element_section_forces(
        self, displacements: List[DisplacementResult]
    ) -> List[Dict]:
        """Section forces of every U1 element, from its stiffness.

        CalculiX writes no stresses for U1 elements, and the section forces
        it prints for them are wrong (``aiz.19``). They are worked out from
        the element's stiffness and the displacements of its nodes, less its
        share of the loads along it (``StructuralModel.user_element_loads``,
        one per step in the order of the load cases in the result file); see
        ``user_element_forces.u1_section_forces``. Records are those of
        ``compute_beam_section_forces``, axes turned the same way, with no
        middle cross-section.

        Args:
            displacements: Nodal displacements and rotations, by load case.

        Returns:
            List[Dict]: One record per element, end and load case.

        Raises:
            ResultProcessingError: If a node of a U1 element has no
                displacement, or the loads recorded are not one per load case.
        """
        elements = getattr(self.domain_model, "user_elements", None)
        if not isinstance(elements, dict) or not elements:
            return []
        frames = getattr(self.domain_model, "beam_section_frames", None) or {}
        involved = {node for element in elements.values() for node in element["nodes"]}
        cases: List[str] = []
        moved: Dict[str, Dict[int, List[float]]] = {}
        for result in displacements:
            case = result.metadata.get("load_case", "_combined")
            if case not in moved:
                cases.append(case)
                moved[case] = {}
            node = int(result.reference_element)
            if node in involved:
                moved[case][node] = list(result.get_translations()) + list(
                    result.get_rotations()
                )
        loads = getattr(self.domain_model, "user_element_loads", None)
        if not isinstance(loads, list) or len(loads) != len(cases):
            raise ResultProcessingError(
                f"The loads along the U1 elements were recorded for "
                f"{len(loads) if isinstance(loads, list) else 0} step(s) and the "
                f"result file has {len(cases)} load case(s), so their section "
                "forces cannot be worked out.",
                code="E-RES-004",
            )

        owners = getattr(self.domain_model, "analysis_element_to_member", None) or {}
        records: List[Dict] = []
        for index, case in enumerate(cases):
            missing = involved - set(moved[case])
            if missing:
                raise ResultProcessingError(
                    f"Load case {case}: the result file has no displacement for "
                    f"node(s) {sorted(missing)[:5]} of U1 elements, so their "
                    "section forces cannot be worked out.",
                    code="E-RES-004",
                )
            for elem, element in elements.items():
                start, along = self._member_start_and_direction(owners.get(elem))
                axis = np.array(frames.get(elem, (None,))[0] or (), dtype=float)
                if axis.size != 3:
                    first, last = (np.array(p, float) for p in element["positions"])
                    axis = last - first
                if along is not None and float(np.dot(along, axis)) < 0:
                    axis = -axis
                for forces in u1_section_forces(
                    element, moved[case], loads[index].get(elem), axis
                ):
                    if start is not None:
                        forces["distance"] = float(
                            np.dot(np.array(forces["centre"]) - start, along)
                        )
                    records.append({"element_id": elem, "load_case": case, **forces})
        return records

    def _member_start_and_direction(self, member_id: Optional[str]) -> tuple:
        """The first point of a member's geometry and its direction to the last.

        ``(None, None)`` if the member is not known or has no length.
        """
        member = self.domain_model.get_member(member_id or "")
        geometry = getattr(member, "geometry", None)
        if not isinstance(geometry, (list, tuple)) or len(geometry) < 2:
            return None, None
        try:
            start = np.array(geometry[0], dtype=float)
            along = np.array(geometry[-1], dtype=float) - start
        except (TypeError, ValueError):
            return None, None
        length = float(np.linalg.norm(along))
        if length < 1e-12:
            return None, None
        return start, along / length

    def _map_results_to_domain(self, results: Dict[str, List[Result]]) -> None:
        """
        Map results to domain model entities.

        Args:
            results (Dict[str, List[Result]]): Dictionary of results by type.
        """
        if not self.domain_model:
            logger.warning("No domain model provided, skipping result mapping")
            return

        logger.debug("Mapping results to domain model entities")

        try:
            # Clear existing results if needed
            self.domain_model.results.clear()

            # Add all results to the domain model
            invalid: Dict[str, int] = {}
            for result_type, result_list in results.items():
                for result in result_list:
                    if not hasattr(result, "validate"):
                        continue  # eigenvalue tuples, section force records
                    if result.validate():
                        self.domain_model.results.append(result)
                    else:
                        invalid[result_type] = invalid.get(result_type, 0) + 1

        except ResultProcessingError:
            raise
        except Exception as e:
            raise ResultProcessingError(
                f"The results cannot be given to the members they belong to: "
                f"{type(e).__name__}: {e}",
                code="E-RES-001",
            ) from e

        if invalid:
            counts = ", ".join(f"{n} {kind}" for kind, n in sorted(invalid.items()))
            message = (
                f"Results the solver wrote that do not pass validation were "
                f"left out: {counts}."
            )
            self._warn("W-RES-002", message)
