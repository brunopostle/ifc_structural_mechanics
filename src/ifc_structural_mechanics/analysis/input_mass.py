"""The mass of the structure as the CalculiX input file gives it (h0j).

The weight CalculiX applies under ``*DLOAD GRAV``, and the mass of a modal
analysis, come from the input file's elements, sections and materials, not from
the members: an equivalent rectangle has a density scaled to keep the weight per
length, an opening is meshed as a hole, an element two members overlap on is the
first one's, a U1 element weighs its ``SECTION=GENERAL`` area. This reads them
back from what was written, apart from the writer, so that a member weighed
wrongly shows when it is compared with the file's (``ifc.load_totals``).

An element's mass is its density times its length and section area (``RECT a, b``
as ``a b``; ``GENERAL`` by its first value), or its area and thickness: the
section's, or where the ``*SHELL SECTION`` has the parameter ``NODAL THICKNESS``
that of each node (``*NODAL THICKNESS``), shared over the nodes as a uniform load
is. Without the parameter CalculiX takes the section's and the nodal values do
nothing: ``building_01``'s reactions under self-weight are those of the sections'
thicknesses, where the writer gives a node on two slabs the larger. Elements are straight-sided as the mesh
writes them: a beam's length is through its middle node, a shell's area is that
of its corner nodes.
"""

from typing import Dict, List, Optional, Tuple

import numpy as np

from ..utils.vectors import cross3

_BEAMS = {"B31": 2, "B32": 3, "B32R": 3, "U1": 2}
_SHELLS = {"S3": 3, "S6": 6}
# The share of a shell's area at each node, for a thickness that varies: the
# work-equivalent shares of a uniform load
_SHELL_SHARES = {
    3: (1 / 3, 1 / 3, 1 / 3),
    6: (0.0, 0.0, 0.0, 1 / 3, 1 / 3, 1 / 3),
}
# The consistent mass matrix of an element of mass 1 spread evenly over it,
# in the order the input file lists its nodes (a B32's middle one second)
_LINE2 = np.array([[2, 1], [1, 2]]) / 6.0
_LINE3 = np.array([[4, 2, -1], [2, 16, 2], [-1, 2, 4]]) / 30.0
_CONSISTENT = {
    "B31": _LINE2,
    "U1": _LINE2,
    "B32": _LINE3,
    "B32R": _LINE3,
    "S3": np.array([[2, 1, 1], [1, 2, 1], [1, 1, 2]]) / 12.0,
    "S6": np.array(
        [
            [6, -1, -1, 0, -4, 0],
            [-1, 6, -1, 0, 0, -4],
            [-1, -1, 6, -4, 0, 0],
            [0, 0, -4, 32, 16, 16],
            [-4, 0, 0, 16, 32, 16],
            [0, -4, 0, 16, 16, 32],
        ]
    )
    / 180.0,
}
_MEMBER_COMMENT = "** Member "


class InputMassError(Exception):
    """An input file whose mass cannot be read."""


def _options(line: str) -> Dict[str, str]:
    """The options of a keyword line, names in upper case."""
    found = {}
    for part in line.split(",")[1:]:
        name, _, value = part.partition("=")
        found[name.strip().upper()] = value.strip()
    return found


def _numbers(line: str) -> List[float]:
    return [float(v) for v in line.split(",") if v.strip()]


class InputMass:
    """The elements, sections and materials of an input file, weighed.

    Attributes:
        element_masses: element number → mass, kg.
        member_elements: member id (the ``** Member <id>`` before its set) →
            its element numbers.
        user_elements: the numbers of the U1 elements, whose weight is
            written as forces on their nodes and not by ``*DLOAD GRAV``.
        point_masses: node → mass of the ``MASS`` elements on it, kg.
    """

    def __init__(self, path: str):
        self._nodes: Dict[int, np.ndarray] = {}
        self._elements: Dict[int, Tuple[str, List[int]]] = {}
        self._sets: Dict[str, List[int]] = {}
        self._densities: Dict[str, float] = {}
        self._nodal_thickness: Dict[int, float] = {}
        # (element set, material, keyword, area or thickness, by nodes)
        self._sections: List[Tuple[str, str, str, float, bool]] = []
        self.member_elements: Dict[str, List[int]] = {}
        self.point_masses: Dict[int, float] = {}
        self._read(path)
        self.user_elements = {
            number for number, (kind, _) in self._elements.items() if kind == "U1"
        }
        self.element_masses = self._weigh()

    def _read(self, path: str) -> None:
        keyword, options = "", {}
        material = ""
        member: Optional[str] = None
        pending: List[int] = []
        with open(path) as file:
            lines = [line.strip() for line in file]
        index = 0
        while index < len(lines):
            line = lines[index]
            index += 1
            if not line:
                continue
            if line.startswith("**"):
                if line.startswith(_MEMBER_COMMENT):
                    member = line[len(_MEMBER_COMMENT) :].strip()
                continue
            if line.startswith("*"):
                keyword = line.split(",")[0].strip().upper()
                options = _options(line)
                if keyword == "*ELSET":
                    name = options.get("ELSET", "").upper()
                    self._sets.setdefault(name, [])
                    if member is not None:
                        self.member_elements[member] = self._sets[name]
                        member = None
                elif keyword in ("*BEAM SECTION", "*SHELL SECTION"):
                    # The first data line has the section's size
                    data = lines[index] if index < len(lines) else ""
                    index += 1
                    values = _numbers(data)
                    kind = options.get("SECTION", "").upper()
                    if keyword == "*SHELL SECTION":
                        measure = values[0]
                    elif kind == "RECT":
                        measure = values[0] * values[1]
                    elif kind == "GENERAL":
                        measure = values[0]
                    else:
                        raise InputMassError(f"a beam section of kind {kind}")
                    self._sections.append(
                        (
                            options.get("ELSET", "").upper(),
                            options.get("MATERIAL", "").upper(),
                            keyword,
                            measure,
                            "NODAL THICKNESS" in options,
                        )
                    )
                elif keyword == "*MATERIAL":
                    material = options.get("NAME", "").upper()
                elif keyword == "*DENSITY":
                    data = lines[index] if index < len(lines) else ""
                    index += 1
                    self._densities[material] = _numbers(data)[0]
                elif keyword == "*MASS":
                    data = lines[index] if index < len(lines) else ""
                    index += 1
                    for number in self._sets[options.get("ELSET", "").upper()]:
                        node = self._elements[number][1][0]
                        self.point_masses[node] = (
                            self.point_masses.get(node, 0.0) + _numbers(data)[0]
                        )
                continue
            if keyword == "*NODE":
                values = _numbers(line)
                self._nodes[int(values[0])] = np.array(values[1:4], dtype=float)
            elif keyword == "*ELEMENT":
                kind = options.get("TYPE", "").upper()
                pending.extend(int(v) for v in _numbers(line))
                if line.endswith(","):
                    continue
                self._elements[pending[0]] = (kind, pending[1:])
                if "ELSET" in options:
                    self._sets.setdefault(options["ELSET"].upper(), []).append(
                        pending[0]
                    )
                pending = []
            elif keyword == "*ELSET":
                name = options.get("ELSET", "").upper()
                values = [int(v) for v in _numbers(line)]
                if "GENERATE" in options:
                    first, last, *step = values
                    values = list(range(first, last + 1, step[0] if step else 1))
                self._sets[name].extend(values)
            elif keyword == "*NODAL THICKNESS":
                values = _numbers(line)
                self._nodal_thickness[int(values[0])] = values[1]

    def _measure(
        self, number: int, thickness: Optional[float], by_nodes: bool = False
    ) -> float:
        """An element's length, or its area times its thickness (``thickness``
        None for a beam), the nodes' where ``by_nodes``."""
        kind, nodes = self._elements[number]
        points = [self._nodes[node] for node in nodes]
        if kind in _BEAMS:
            if len(points) != _BEAMS[kind]:
                raise InputMassError(f"element {number} has {len(points)} nodes")
            return float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())
        if kind not in _SHELLS or len(points) != _SHELLS[kind]:
            raise InputMassError(f"element {number} is a {kind}")
        area = float(
            np.linalg.norm(cross3(points[1] - points[0], points[2] - points[0]))
        )
        area /= 2.0
        if not by_nodes:
            return area * float(thickness or 0.0)
        mean = 0.0
        for node, share in zip(nodes, _SHELL_SHARES[len(nodes)]):
            mean += share * (self._nodal_thickness.get(node) or thickness or 0.0)
        return area * mean

    def _weigh(self) -> Dict[int, float]:
        masses: Dict[int, float] = {}
        for elset, material, keyword, measure, by_nodes in self._sections:
            if material not in self._densities:
                raise InputMassError(f"material {material} has no *DENSITY")
            if elset not in self._sets:
                raise InputMassError(f"no element set {elset}")
            density = self._densities[material]
            for number in self._sets[elset]:
                if number in masses:
                    raise InputMassError(f"element {number} has two sections")
                if keyword == "*SHELL SECTION":
                    masses[number] = density * self._measure(number, measure, by_nodes)
                else:
                    masses[number] = density * measure * self._measure(number, None)
        return masses

    def inertia_forces(
        self, accelerations: Dict[int, np.ndarray]
    ) -> Dict[int, np.ndarray]:
        """The force on each node of the mass moving with *accelerations*.

        ``M a`` with the elements' consistent mass, the acceleration within
        an element being that of its nodes by its shape functions, and the
        point masses. An element's mass is spread evenly over it, and has no
        moment of inertia about its own axis.

        Args:
            accelerations: Each node's, any vectors of one size; a node left
                out does not move.
        """
        forces: Dict[int, np.ndarray] = {}
        for number, mass in self.element_masses.items():
            kind, nodes = self._elements[number]
            if not mass or not any(node in accelerations for node in nodes):
                continue
            still = np.zeros_like(next(iter(accelerations.values())), dtype=float)
            moving = np.array([accelerations.get(node, still) for node in nodes])
            for node, force in zip(nodes, mass * _CONSISTENT[kind] @ moving):
                forces[node] = forces.get(node, 0.0) + force
        for node, mass in self.point_masses.items():
            if node in accelerations:
                forces[node] = forces.get(node, 0.0) + mass * accelerations[node]
        return forces

    def member_mass(self, member_id: str) -> float:
        """The mass of a member's elements, kg."""
        return sum(
            self.element_masses.get(number, 0.0)
            for number in self.member_elements.get(member_id, [])
        )

    def weighed_by_gravity(self) -> float:
        """The mass that ``*DLOAD GRAV`` on every element weighs, kg: that of the
        elements other than U1."""
        return sum(
            mass
            for number, mass in self.element_masses.items()
            if number not in self.user_elements
        )


def read_input_mass(path: str) -> InputMass:
    """Weigh an input file's elements (see ``InputMass``).

    Raises:
        InputMassError: For an element, section or material it cannot weigh.
    """
    try:
        return InputMass(path)
    except (KeyError, IndexError, ValueError) as error:
        raise InputMassError(f"{type(error).__name__}: {error}") from error
