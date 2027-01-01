"""Modal response spectrum analysis (40dt.1, ISM #6).

A load case with a response spectrum (``ifc/response_spectrum.py``) shakes the
structure along one global axis. CalculiX has no such analysis, so:

* a modal run finds the modes, with the mass of a modal analysis
  (``--mass-from`` included), on the mesh of the main run;
* the same run writes the stresses and support forces of each mode's shape. A
  shape is what the mode's own inertia forces do to the structure, ``K phi =
  omega² M phi``, so these times ``Gamma Sa(T) / omega²`` are the results of a
  static step loaded with ``Gamma Sa(T) M phi``, and no such step is solved
  (40dt.5: each would factorise the matrix again). Everything is worked out
  for a mode as for a load case, by the same code, which has to know the
  forces. ``M`` is the consistent mass of the input file's own elements
  (``InputMass``), and the mass it says each mode moves is compared with
  CalculiX's (``E-EQK-004``);
* the mass no mode moves (``ResidualMass``) is a static step of its own;
* the modes are combined, value by value, by CQC or SRSS (``combine()``).

The result is a magnitude: how large each value gets, not a state of the
structure, and it has no sign. Giving it that of the largest mode, as some
programs do, is not safe: two directions with factors then subtract where
their signs differ. So the directions in a load combination add up as
magnitudes, and the combination has two results, its other load cases plus the
earthquake and less it (``+E`` and ``-E``), whose envelope holds every sign.
Values that have no sign (a von Mises stress, the largest along a member) are
the other load cases' plus the earthquake's in both, which none can pass.
"""

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from ..domain.response_spectrum import ResponseSpectrum, response_spectrum_of
from ..export.envelopes import _sampler, _stations
from ..utils.error_handling import AnalysisError
from ..utils.messages import warning
from .frd_fields import NodeValues, read_node_values
from .input_mass import InputMassError, read_input_mass
from .superposition import NodeField, magnitudes

#: A mode that moves a smaller share of the mass than this is left out
NEGLIGIBLE_MASS = 1e-6
#: The share of the mass the modes have to move (EN 1998-1 4.3.3.3.1(3),
#: ASCE 7-22 12.9.1.1), short of which there is a warning
ENOUGH_MASS = 0.9
#: How far the mass a mode moves may differ from CalculiX's, over the whole mass
MASS_TOLERANCE = 0.02
#: Accelerations between which the largest of a spectrum is believable, m/s²
PLAUSIBLE = (0.05, 100.0)
#: The two results of a load combination with an earthquake
SIGNS = (("+", 1.0), ("-", -1.0))


def earthquake_cases(model: Any) -> List[Any]:
    """The load cases that are an earthquake given as a response spectrum."""
    return [g for g in model.load_groups if response_spectrum_of(g) is not None]


def result_name(combination: str, sign: str) -> str:
    """The name of one of the two results of a combination."""
    return f"{combination} {sign}E"


def correlation(
    periods: Sequence[float], rule: str, damping: Optional[float]
) -> np.ndarray:
    """How much two modes are at their largest together, for every pair.

    CQC (Der Kiureghian, EN 1998-1 4.3.3.3.2(3)) with the one damping ratio
    of every mode; the unit matrix for SRSS.
    """
    size = len(periods)
    if rule == "SRSS":
        return np.eye(size)
    t = np.asarray(periods, dtype=float)
    r = t[:, None] / t[None, :]
    z = float(damping or 0.0)
    return (
        8.0
        * z**2
        * (1.0 + r)
        * r**1.5
        / ((1.0 - r**2) ** 2 + 4.0 * z**2 * r * (1.0 + r) ** 2)
    )


@dataclass
class Mode:
    """A mode of the modal run, and what it does along each axis."""

    number: int
    period: float
    #: (its share of the mass along x, y, z), CalculiX's effective mass
    effective_mass: np.ndarray
    #: Gamma along x, y and z, CalculiX's, of the shape as it scales it
    participation: np.ndarray
    #: ``M phi`` on each node
    inertia: Dict[int, np.ndarray] = field(repr=False, default_factory=dict)

    @property
    def name(self) -> str:
        """What its results are called, as those of a load case are."""
        return f"earthquake:mode {self.number}"

    @property
    def stiffness(self) -> float:
        """``omega²``: the shape is held by this times ``M phi``."""
        return (2.0 * np.pi / self.period) ** 2


@dataclass
class Modes:
    """The modes of the modal run and the mass they move."""

    modes: List[Mode]
    #: The mass free to move along x, y and z, CalculiX's, kg
    total_mass: np.ndarray
    #: ``M r``: the mass moving as one along each axis, ``{node: (3, 3)}``
    rigid: Dict[int, np.ndarray] = field(repr=False, default_factory=dict)
    positions: Dict[int, np.ndarray] = field(repr=False, default_factory=dict)


def _mean_on_input_nodes(
    count: int, pairs: Tuple[np.ndarray, np.ndarray], found: NodeValues
) -> np.ndarray:
    """``mean_on_input_nodes()`` of a set of displacements read into arrays."""
    rows, result_nodes = pairs
    at = np.minimum(np.searchsorted(found.nodes, result_nodes), len(found.nodes) - 1)
    values = found.values[at, :3] * (found.nodes[at] == result_nodes)[:, None]
    shares = np.maximum(np.bincount(rows, minlength=count), 1)
    return np.stack(
        [np.bincount(rows, values[:, i], count) / shares for i in range(3)], axis=1
    )


def read_modes(inp_file: str, frd_file: str, modal: Mapping[str, Any]) -> Modes:
    """The modes of a modal run, with their inertia forces.

    Args:
        inp_file: The run's input file, for its mesh and its mass.
        frd_file: Its result file: a set of displacements per mode, on the
            solids beams and shells are expanded into, whose mean over a node
            is the node's.
        modal: ``ResultsParser.parse_frequencies()`` of it.

    Raises:
        AnalysisError: ``E-EQK-004`` when the mass a mode moves is not what
            CalculiX says it is, or cannot be worked out; ``E-EQK-003`` for
            a mode that is no vibration.
    """
    from ..visualization.output_files import (
        InputMesh,
        ResultFile,
        attribute_result_nodes,
    )

    mesh = InputMesh(inp_file)
    frd = ResultFile(frd_file)
    blocks = read_node_values(frd_file, ("DISP",))["DISP"]
    listed = list(modal.get("modes") or [])
    totals = np.array((modal.get("total_effective_mass") or [0.0] * 6)[:3], float)
    if not listed or len(blocks) < len(listed) or not totals.any():
        raise AnalysisError(
            "The modal run of the response spectrum analysis gave no modes with "
            "the mass they move.",
            code="E-EQK-004",
        )
    pairs = attribute_result_nodes(mesh, frd)
    shapes = np.array(
        [
            _mean_on_input_nodes(len(mesh.node_ids), pairs, block)
            for block in blocks[: len(listed)]
        ]
    )
    count = len(listed)
    # Every mode and the three rigid movements at once, one row a movement
    moves = np.concatenate(
        [shapes, np.broadcast_to(np.eye(3)[:, None, :], (3, shapes.shape[1], 3))]
    )
    try:
        inertia = read_input_mass(inp_file).inertia_forces(
            {int(n): moves[:, i].ravel() for i, n in enumerate(mesh.node_ids)}
        )
    except InputMassError as error:
        raise AnalysisError(
            f"The mass of the modal run cannot be read: {error}", code="E-EQK-004"
        ) from error
    forces = {node: f.reshape(count + 3, 3) for node, f in inertia.items()}
    along = sum(forces.values())
    modes = []
    for i, entry in enumerate(listed):
        frequency = float(entry["frequency"])
        if frequency <= 0.0 or float(entry["eigenvalue"]) <= 0.0:
            raise AnalysisError(
                f"Mode {entry['mode']} is a movement the structure does not "
                "resist, not a vibration, so an earthquake has no largest "
                "effect on it.",
                code="E-EQK-003",
            )
        # CalculiX scales each mode to a modal mass of 1, rotations about the
        # members' axes included, which the nodes' translations have not: a
        # mode that twists a column would have none by them
        participation = np.array(entry.get("participation") or [0.0] * 6, float)[:3]
        moved = participation * along[i]  # type: ignore[index]
        effective = np.array(entry.get("effective_mass") or [0.0] * 6, float)[:3]
        off = float(np.abs(moved - effective).max())
        if off > MASS_TOLERANCE * float(totals.max()):
            raise AnalysisError(
                f"Mode {entry['mode']} moves "
                + ", ".join(f"{v:.4g}" for v in moved)
                + " kg along x, y and z by the masses its inertia forces are "
                "worked out from, and "
                + ", ".join(f"{v:.4g}" for v in effective)
                + " kg by CalculiX.",
                code="E-EQK-004",
            )
        modes.append(
            Mode(
                int(entry["mode"]),
                1.0 / frequency,
                effective,
                participation,
                {node: f[i] for node, f in forces.items()},
            )
        )
    return Modes(
        modes,
        totals,
        {node: f[count:] for node, f in forces.items()},
        {int(n): p for n, p in zip(mesh.node_ids, mesh.points)},
    )


@dataclass
class CasePlan:
    """What one earthquake takes of the modes and of the residual mass.

    Attributes:
        case: The load case.
        spectrum: Its response spectrum.
        factors: ``{step name: factor}`` for each of its modes, in order, and
            the residual mass's.
        periods: The period of each step; None for the residual mass.
        accelerations: ``{mode number: m/s²}``.
        mass_fraction: The share of the mass its modes move.
    """

    case: Any
    spectrum: ResponseSpectrum
    factors: Dict[str, float] = field(default_factory=dict)
    periods: List[Optional[float]] = field(default_factory=list)
    accelerations: Dict[int, float] = field(default_factory=dict)
    mass_fraction: float = 0.0

    def correlation(self) -> np.ndarray:
        """That of its steps; the residual mass is with no mode."""
        rows = [i for i, t in enumerate(self.periods) if t is not None]
        whole = np.eye(len(self.periods))
        if rows:
            whole[np.ix_(rows, rows)] = correlation(
                [t for t in self.periods if t is not None],
                self.spectrum.rule,
                self.spectrum.damping,
            )
        return whole


def plan(
    modes: Modes, cases: Sequence[Any]
) -> Tuple[List[CasePlan], Dict[str, float], Dict[str, Dict[int, np.ndarray]]]:
    """How far each mode goes, what each earthquake takes of them, and the
    steps of the residual mass.

    A mode goes as far as the earthquake that moves it most takes it, and the
    others take a share of that.

    Returns:
        A plan per load case, ``{mode's name: how many times its shape}``, and
        ``{step name: {node: force N}}`` of the residual masses.

    Raises:
        AnalysisError: ``E-EQK-003`` for a mode with a period the spectrum
            does not go to, or an earthquake along an axis no mode moves
            along.
    """
    plans = [CasePlan(case, response_spectrum_of(case)) for case in cases]  # type: ignore
    wanted: Dict[str, Dict[int, float]] = {}
    for p in plans:
        axis = p.spectrum.axis
        amounts: Dict[int, float] = {}
        total = float(modes.total_mass[axis])
        for mode in modes.modes:
            share = float(mode.effective_mass[axis]) / total if total > 0.0 else 0.0
            p.mass_fraction += share
            if share < NEGLIGIBLE_MASS:
                continue
            if not p.spectrum.covers(mode.period):
                first, last = p.spectrum.points[0][0], p.spectrum.points[-1][0]
                raise AnalysisError(
                    f"The spectrum of {p.case.name} goes from {first:g} to "
                    f"{last:g} s, and mode {mode.number} has a period of "
                    f"{mode.period:.4g} s and moves {share:.2%} of the mass "
                    f"along {p.spectrum.direction}.",
                    code="E-EQK-003",
                    ifc_guids=[p.case.id],
                )
            acceleration = p.spectrum.acceleration(mode.period)
            p.accelerations[mode.number] = acceleration
            amounts[mode.number] = float(mode.participation[axis]) * acceleration
        if not amounts:
            raise AnalysisError(
                f"No mode found moves any mass along {p.spectrum.direction}, the "
                f"direction of {p.case.name}: ask for more modes (--modes).",
                code="E-EQK-003",
                ifc_guids=[p.case.id],
            )
        wanted[p.case.id] = amounts
    amplitudes: Dict[str, float] = {}
    for mode in modes.modes:
        taken = [wanted[p.case.id].get(mode.number, 0.0) for p in plans]
        largest = max(abs(v) for v in taken)
        if largest <= 0.0:
            continue
        amplitudes[mode.name] = largest / mode.stiffness
        for p, amount in zip(plans, taken):
            if amount:
                p.factors[mode.name] = amount / largest
                p.periods.append(mode.period)
    steps: Dict[str, Dict[int, np.ndarray]] = {}
    for p in plans:
        if not p.spectrum.residual_mass:
            continue
        axis = p.spectrum.axis
        name = f"earthquake:residual mass of {p.case.id}"
        first = p.spectrum.points[0][1]
        left = {}
        for node, rigid in modes.rigid.items():
            moved = sum(m.participation[axis] * m.inertia[node] for m in modes.modes)
            left[node] = first * (rigid[axis] - moved)
        if any(np.any(f) for f in left.values()):
            steps[name] = left
            p.factors[name] = 1.0
            p.periods.append(None)
    return plans, amplitudes, steps


def record_mode_forces(model: Any, modes: Modes) -> None:
    """Record in the model of the modal run the forces that hold each mode's
    shape, ``omega² M phi``, as the input writer does the loads of a step
    (``write_analysis_steps()``): the reactions are worked out with them.

    Their total, which the solver's reactions are checked against, is
    CalculiX's own, ``omega² Gamma`` (within 1e-4 of its reactions): that of
    ``InputMass``'s forces is 0.1% off for the modes of a slab, whose
    mass has a thickness in the solver."""
    held = {n for r in model.support_nodes.values() for n in r["nodes"]}
    model.support_node_loads = []
    model.applied_load_totals = []
    model.applied_load_moments = []
    model.applied_action_totals = []
    for mode in modes.modes:
        nodes = list(mode.inertia)
        forces = mode.stiffness * np.array([mode.inertia[n] for n in nodes])
        places = np.array([modes.positions[n] for n in nodes])
        total = (mode.stiffness * mode.participation).tolist()
        moment = np.cross(places, forces).sum(axis=0).tolist()
        model.support_node_loads.append(
            {n: f.tolist() + [0.0] * 9 for n, f in zip(nodes, forces) if n in held}
        )
        model.applied_load_totals.append(total)
        model.applied_load_moments.append(moment)
        model.applied_action_totals.append(total + moment)
    model.step_load_cases = [None] * len(modes.modes)


def add_step_records(model: Any, run: Any) -> None:
    """Put what the input writer recorded of the steps of *run* after that of
    *model*, as ``merged_results()`` does their results."""
    for name in (
        "support_node_loads",
        "applied_load_totals",
        "applied_load_moments",
        "applied_action_totals",
        "step_load_cases",
    ):
        getattr(model, name).extend(getattr(run, name))


def times(
    fields: Mapping[str, NodeField], amplitudes: Mapping[str, float]
) -> Dict[str, NodeField]:
    """The results at the nodes of each step, times its amplitude."""
    return {
        name: fields[name]._replace(
            values=amplitude * fields[name].values,
            scalar=abs(amplitude) * fields[name].scalar,
        )
        for name, amplitude in amplitudes.items()
        if name in fields
    }


def prepare_residual_run(model: Any, steps: Dict[str, Dict[int, np.ndarray]]) -> Any:
    """The model of the run for the residual mass: a copy of *model*, not
    meshed yet, with those steps. Its load groups stay, for the mesh and the
    holds of a plane structure go by them, and none is applied."""
    run = copy.deepcopy(model)
    for group in run.load_groups:
        group.temperature_loads = []
        group.support_displacements = []
    run.residual_mass_steps = steps
    return run


# ----------------------------------------------------------------------
# Results as trees of numbers
# ----------------------------------------------------------------------

#: What of an exporter's results is worked out for an earthquake, by where it
#: is: each is by load case
_MEMBER_PARTS = (
    "by_load_case",
    "section_force_diagrams",
    "deflected_shapes",
    "surface_fields",
)
_SUPPORT_PARTS = ("by_load_case", "by_load_case_in_axes")
#: Not of an earthquake: a formula for the moments that act together (an
#: envelope's do not), and a comparison with loads of the file
_LEFT_OUT = {
    "lateral_torsional_buckling",
    "applied_load_N",
    "imbalance_N",
    "applied_moment_Nm",
    "moment_imbalance_Nm",
    "load_conversion",
    "self_weight_conversion",
}
_PLACES = {"distance_m"}
_NO_SIGN = re.compile(r"^(max_|utilisation_ratio$|resultant_N$)")


def tree(results: Mapping[str, Any], name: str) -> Dict[str, Any]:
    """The numbers of one step (or sum of steps) of an exporter's
    ``combined()`` results, lists as arrays."""

    def numbers(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: numbers(v) for k, v in value.items() if k not in _LEFT_OUT}
        if isinstance(value, list):
            return np.asarray(value, dtype=float)
        return value

    def parts(entry: Mapping[str, Any], keys: Sequence[str]) -> Dict[str, Any]:
        return {
            key: numbers(entry[key][name])
            for key in keys
            if name in (entry.get(key) or {})
        }

    return {
        "members": [parts(m, _MEMBER_PARTS) for m in results["members"]],
        "supports": [
            {
                **parts(s, _SUPPORT_PARTS),
                "forces": s["forces"],
                "moments": s["moments"],
            }
            for s in results["supports"]
        ],
        "connections": [
            {"id": c["id"], **parts(c, ("by_load_case",))}
            for c in results.get("connections") or []
        ],
        "global_reactions": numbers(
            results["global_reactions"].get("by_load_case", {}).get(name, {})
        ),
    }


def _together(
    trees: Sequence[Any], leaf: Callable[[Optional[str], List[Any]], Any], key=None
) -> Any:
    """One tree of several of the same form, each leaf by *leaf* of its key
    and its values. A key that any of them lacks is left out."""
    first = trees[0]
    if isinstance(first, dict):
        if "distance_m" in first:
            trees = _at_the_same_stations(trees)
            first = trees[0]
        return {
            k: _together([t[k] for t in trees], leaf, k)
            for k in first
            if all(k in t for t in trees)
        }
    if isinstance(first, list):
        return [_together(list(entries), leaf, key) for entries in zip(*trees)]
    if isinstance(first, str):
        # How a support's reactions are known: one that is not the solver's in
        # any of them is not in the sum
        return next((t for t in trees if t != "solver"), first)
    if key in _PLACES or first is None:
        return first
    return leaf(key, list(trees))


def _at_the_same_stations(diagrams: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Diagrams along one member given at every station of any of them, twice
    where any jumps."""
    first = diagrams[0]["distance_m"]
    if all(np.array_equal(d["distance_m"], first) for d in diagrams):
        return list(diagrams)
    stations = _stations([{"distance_m": list(d["distance_m"])} for d in diagrams])
    at = np.array([distance for distance, _ in stations])
    sampled = []
    for diagram in diagrams:
        sample = _sampler(diagram["distance_m"], stations)
        sampled.append(
            {k: at if k == "distance_m" else sample(v) for k, v in diagram.items()}
        )
    return sampled


def _root_sum(values: np.ndarray, rho: np.ndarray) -> np.ndarray:
    """``sqrt(sum rho_ij v_i v_j)`` over the first axis."""
    squared = np.einsum("i...,ij,j...->...", values, rho, values)
    return np.sqrt(np.maximum(squared, 0.0))


def combine(trees: Mapping[str, Dict[str, Any]], case_plan: CasePlan) -> Dict[str, Any]:
    """The magnitude of an earthquake's results, from its steps'.

    Each value of each step is multiplied by the step's factor and combined
    with those of the others. A value with no sign is combined as it is,
    which is not under the magnitude: the largest along a member need not be
    at one place in every mode.
    """
    rho = case_plan.correlation()
    factors = np.array(list(case_plan.factors.values()))

    def leaf(key: Optional[str], values: List[Any]) -> Any:
        steps = np.array(values, dtype=float)
        weights = np.abs(factors) if _NO_SIGN.match(key or "") else factors
        found = _root_sum(steps * weights.reshape((-1,) + (1,) * (steps.ndim - 1)), rho)
        return found if np.ndim(found) else float(found)

    return _with_resultants(
        _together([trees[name] for name in case_plan.factors], leaf)
    )


def _with_resultants(results: Dict[str, Any]) -> Dict[str, Any]:
    """A resultant from its components' magnitudes."""
    reactions = [r for s in results["supports"] for r in s.values() if r]
    for reaction in [*reactions, results["global_reactions"]]:
        if isinstance(reaction, dict) and "resultant_N" in reaction:
            reaction["resultant_N"] = float(
                np.linalg.norm([reaction[f"f{a}_N"] for a in "xyz"])
            )
    return results


def add_up(parts: Sequence[Tuple[float, Dict[str, Any]]]) -> Dict[str, Any]:
    """Magnitudes of several earthquakes, each times its factor's size."""

    def leaf(key: Optional[str], values: List[Any]) -> Any:
        return sum(abs(f) * v for (f, _), v in zip(parts, values))

    return _with_resultants(_together([t for _, t in parts], leaf))


def with_earthquake(
    others: Optional[Dict[str, Any]], earthquake: Dict[str, Any], sign: float
) -> Dict[str, Any]:
    """The results of a combination: its other load cases', *others* (None
    when it has none), plus the earthquake or less it."""

    def alone(key: Optional[str], values: List[Any]) -> Any:
        return values[0] if _NO_SIGN.match(key or "") else sign * values[0]

    def leaf(key: Optional[str], values: List[Any]) -> Any:
        return values[0] + (1.0 if _NO_SIGN.match(key or "") else sign) * values[1]

    if others is None:
        return _together([earthquake], alone)
    whole = _together([others, earthquake], leaf)
    # The largest resultant of any signs, the same in both results
    for reaction, other, shaken in [
        (
            whole["global_reactions"],
            others["global_reactions"],
            earthquake["global_reactions"],
        ),
        *(
            (support[key], others["supports"][i][key], earthquake["supports"][i][key])
            for i, support in enumerate(whole["supports"])
            for key in _SUPPORT_PARTS
            if key in support
        ),
    ]:
        if "resultant_N" in reaction:
            reaction["resultant_N"] = float(
                np.linalg.norm(
                    [abs(other[f"f{a}_N"]) + shaken[f"f{a}_N"] for a in "xyz"]
                )
            )
    return whole


def untree(value: Any) -> Any:
    """A tree with its arrays as lists, for results.json."""
    if isinstance(value, dict):
        return {k: untree(v) for k, v in value.items()}
    if isinstance(value, list):
        return [untree(v) for v in value]
    if isinstance(value, np.ndarray):
        return [float(v) for v in value]
    return value


# ----------------------------------------------------------------------
# Results at nodes, for the largest of a member
# ----------------------------------------------------------------------


def combine_displacements(
    fields: Mapping[str, NodeField], case_plan: CasePlan
) -> NodeField:
    """How far each node moves: the magnitude along each axis, and of their
    resultant."""
    names = list(case_plan.factors)
    first = fields[names[0]]
    steps = np.array([case_plan.factors[n] * fields[n].values for n in names])
    values = _root_sum(steps, case_plan.correlation())
    return NodeField(first.row_of, first.nodes, values, magnitudes(values))


def combine_stresses(
    fields: Mapping[str, NodeField], case_plan: CasePlan
) -> Optional[NodeField]:
    """The von Mises stress of each node, by combining its square, which is
    quadratic in the components: not that of their magnitudes, which are not
    reached together."""
    names = list(case_plan.factors)
    if any(n not in fields or not len(fields[n].nodes) for n in names):
        return None
    first = fields[names[0]]
    steps = np.array([case_plan.factors[n] * fields[n].values for n in names])
    direct = steps[..., :3]
    # sigma . A . sigma with these as the coordinates: von Mises squared
    coordinates = np.concatenate(
        [
            np.sqrt(0.5) * (direct - np.roll(direct, -1, axis=-1)),
            np.sqrt(3.0) * steps[..., 3:],
        ],
        axis=-1,
    )
    parts = _root_sum(coordinates, case_plan.correlation())
    return NodeField(
        first.row_of,
        first.nodes,
        _root_sum(steps, case_plan.correlation()),
        np.sqrt((parts**2).sum(axis=-1)),
    )


def add_fields(
    others: Optional[NodeField], parts: Sequence[Tuple[float, NodeField]]
) -> NodeField:
    """The size of each node's result in a combination: the other load
    cases' and each earthquake's times its factor. No result passes it."""
    first = parts[0][1]
    values = sum(abs(f) * p.values for f, p in parts)
    scalar = sum(abs(f) * p.scalar for f, p in parts)
    if others is not None:
        values = np.abs(others.values) + values
        scalar = others.scalar + scalar
    return NodeField(first.row_of, first.nodes, values, scalar)  # type: ignore


# ----------------------------------------------------------------------
# What is said of it
# ----------------------------------------------------------------------


@dataclass
class Earthquakes:
    """The earthquakes of a file, combined over their modes.

    Attributes:
        record: ``response_spectrum`` of results.json, without the results.
        trees: ``{load case name: its results}`` (``combine()``).
        displacements: ``{load case name: NodeField}``.
        stresses: The same, for those with stresses.
    """

    record: Dict[str, Any]
    trees: Dict[str, Dict[str, Any]]
    displacements: Dict[str, NodeField]
    stresses: Dict[str, NodeField]


def case_record(p: CasePlan, modes: Modes) -> Dict[str, Any]:
    """What results.json says of how one earthquake was worked out."""
    axis = p.spectrum.axis
    total = float(modes.total_mass[axis])
    return {
        "name": p.case.name,
        "ifc_guid": p.case.id,
        "direction": p.spectrum.direction,
        "rule": p.spectrum.rule,
        "damping_ratio": p.spectrum.damping,
        "residual_mass": p.spectrum.residual_mass,
        "spectrum": {
            "period_s": [t for t, _ in p.spectrum.points],
            "acceleration_m_s2": [a for _, a in p.spectrum.points],
        },
        "mass_fraction": p.mass_fraction,
        "modes": [
            {
                "mode": m.number,
                "period_s": m.period,
                "acceleration_m_s2": p.accelerations[m.number],
                "effective_mass_kg": float(m.effective_mass[axis]),
                "mass_fraction": float(m.effective_mass[axis]) / total,
                "base_shear_N": float(m.effective_mass[axis])
                * p.accelerations[m.number],
            }
            for m in modes.modes
            if m.number in p.accelerations
        ],
    }


def spectrum_warnings(
    plans: Sequence[CasePlan], not_mass: Sequence[str], num_modes: int
) -> List[Dict[str, Any]]:
    """What a user has to know of the earthquakes' results.

    Args:
        plans: The earthquakes.
        not_mass: The load cases with loads that are not mass.
        num_modes: How many modes were asked for.
    """
    found = []
    short = [
        p
        for p in plans
        if p.mass_fraction < ENOUGH_MASS and not p.spectrum.residual_mass
    ]
    if short:
        found.append(
            warning(
                "W-EQK-001",
                f"The {num_modes} modes found move less than {ENOUGH_MASS:.0%} of "
                "the mass: "
                + ", ".join(
                    f"{p.mass_fraction:.0%} along {p.spectrum.direction} "
                    f"({p.case.name})"
                    for p in short
                )
                + ". The effect of the rest is left out.",
                ifc_guids=[p.case.id for p in short],
            )
        )
    if not_mass:
        found.append(
            warning(
                "W-EQK-002",
                f"The earthquake shakes none of the mass of {len(not_mass)} load "
                "case(s): "
                + ", ".join(not_mass[:3])
                + (" ..." if len(not_mass) > 3 else "")
                + ". They are taken as mass when named (--mass-from).",
            )
        )
    odd = [
        p
        for p in plans
        if not PLAUSIBLE[0] <= max(a for _, a in p.spectrum.points) <= PLAUSIBLE[1]
    ]
    if odd:
        largest = max(a for _, a in odd[0].spectrum.points)
        found.append(
            warning(
                "W-EQK-004",
                f"The largest acceleration of the spectrum of {odd[0].case.name} "
                f"is {largest:.3g} m/s², {largest / 9.80665:.2g} g.",
                ifc_guids=[p.case.id for p in odd],
            )
        )
    return found
