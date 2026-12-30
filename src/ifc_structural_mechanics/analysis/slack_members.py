"""Which one-way members are slack under each set of loads (``94g.52``).

A strap (TENSION_MEMBER) that the linear analysis has in compression goes
slack: its ends come nearer than its length and it carries nothing. That is
the same bar with an unstressed length shorter by the slack, and likewise a
COMPRESSION_MEMBER in tension is one longer by the gap that opens. So the
structure with slack members is the linear one with a change of length in
each of them, and needs no member taken out and no analysis repeated:

* one more CalculiX run, only when some axial force has the wrong sign, of
  the same model with a step per one-way member that changes its length by
  ``UNIT_SLACK_M`` (as a uniform temperature would, ``unit_steps()``);
* for each load combination (or load case, in a file without combinations)
  the changes of length that leave no force of the wrong sign, and are not
  zero only in members whose force then is: a linear complementarity problem
  (``solve()``). Its matrix is symmetric and positive semidefinite, so where
  the structure can stand, the forces are the only ones there are, whatever
  order members are taken out in;
* the results are those of the load cases times their factors and of the
  unit steps times the slack, added up as any combination's are.

Where nothing solves it, the structure cannot carry the loads with the
members slack, and the results are refused (``E-RES-009``).
"""

import copy
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from ..domain.load import LoadGroup, TemperatureLoad
from ..utils.error_handling import AnalysisError
from .one_way_members import MODEL_FORCE_SHARE, NOISE_N, one_way_members
from .superposition import combine_results

#: The change of length of a member in its step
UNIT_SLACK_M = 1.0e-3
#: The expansion coefficient the run gives the one-way members, and only
#: them: with the temperature it makes the change of length, and is in nothing
#: else. The file's own temperature loads are not in the run.
_EXPANSION = 1.0e-5
#: A force under this fraction of what the change of length would give the
#: member between fixed ends is none: nothing in the structure resists it
#: (the solver writes six figures)
_NO_RESISTANCE = 1.0e-5
#: How much a member's force from its own change of length may vary along it
#: and still be one force: the stresses it is integrated from are good to
#: about a thousandth
_UNIFORM = 1.0e-2


class Slack(NamedTuple):
    """The slack members under one set of loads.

    Attributes:
        amounts: How slack each is, in m, by member id.
        relieved: The largest force of the wrong sign the linear analysis
            had in each, in N.
    """

    amounts: Dict[str, float]
    relieved: Dict[str, float]


def step_name(member_id: str) -> str:
    """The name of a member's unit step, which no load case has."""
    return f"slack:{member_id}"


def _length(member: Any) -> float:
    start, end = (np.array(member.geometry[i], dtype=float) for i in (0, -1))
    return float(np.linalg.norm(end - start))


def _sign(member: Any) -> float:
    """What its axial force times is positive for one it can carry."""
    return 1.0 if member.carries == "tension" else -1.0


def prepare_run(model: Any) -> Any:
    """The model of the unit steps: a copy of *model*, not meshed yet.

    It keeps its load groups, which the mesh and the holds of a plane
    structure go by, and applies none of them.
    """
    run = copy.deepcopy(model)
    materials: Dict[int, Any] = {}
    for member in run.members:
        if getattr(member, "carries", None):
            material = copy.copy(member.material)
            material.id = f"{material.id}_ONE_WAY"
            material.thermal_expansion_coefficient = _EXPANSION
            member.material = material
        elif getattr(member, "material", None) is not None:
            material = materials.setdefault(
                id(member.material), copy.copy(member.material)
            )
            material.thermal_expansion_coefficient = None
            member.material = material
    run.unit_slack_steps = unit_steps(run)
    return run


def unit_steps(model: Any) -> List[LoadGroup]:
    """A step per one-way member: a tie shortened, a strut lengthened."""
    steps = []
    for member in one_way_members(model):
        strain = -_sign(member) * UNIT_SLACK_M / _length(member)
        group = LoadGroup(id=step_name(member.id), name=step_name(member.id))
        group.add_load(
            TemperatureLoad(
                id=step_name(member.id),
                member_id=member.id,
                delta_t_constant=strain / _EXPANSION,
            )
        )
        steps.append(group)
    return steps


def lemke(matrix: np.ndarray, constant: np.ndarray) -> Optional[np.ndarray]:
    """``z >= 0`` with ``w = matrix z + constant >= 0`` and ``z . w = 0``.

    Lemke's method. With a positive semidefinite matrix it ends either at a
    solution or, None, where there is none.
    """
    size = len(constant)
    if not size or float(constant.min()) >= 0.0:
        return np.zeros(size)
    # Columns: w, z, the artificial variable, the constant
    table = np.hstack(
        [np.eye(size), -matrix, -np.ones((size, 1)), constant[:, None]]
    ).astype(float)
    artificial = 2 * size
    basis = list(range(size))
    row = int(np.argmin(constant))
    entering = artificial
    for _ in range(50 * (size + 1)):
        table[row] /= table[row, entering]
        others = np.arange(size) != row
        table[others] -= np.outer(table[others, entering], table[row])
        leaving, basis[row] = basis[row], entering
        if leaving == artificial:
            solution = np.zeros(2 * size + 1)
            solution[basis] = table[:, -1]
            return np.maximum(solution[size:artificial], 0.0)
        entering = leaving + size if leaving < size else leaving - size
        column = table[:, entering]
        positive = column > 1e-11
        if not positive.any():
            return None
        ratios = np.full(size, np.inf)
        ratios[positive] = np.maximum(table[positive, -1], 0.0) / column[positive]
        ties = np.flatnonzero(ratios <= ratios.min() + 1e-12)
        # The artificial variable leaves as soon as it can
        row = next((int(i) for i in ties if basis[i] == artificial), int(ties[0]))
    return None


def wrong_forces(
    members: Sequence[Any], linear: Mapping[str, np.ndarray], largest: float
) -> bool:
    """Whether any member has an axial force it cannot carry."""
    noise = max(MODEL_FORCE_SHARE * largest, NOISE_N)
    return any(float((_sign(m) * linear[m.id]).min()) < -noise for m in members)


def solve(
    members: Sequence[Any],
    linear: Mapping[str, np.ndarray],
    units: Mapping[str, Mapping[str, np.ndarray]],
    largest: float,
) -> Optional[Slack]:
    """The slack of each member under one set of loads.

    Args:
        members: The one-way members.
        linear: Each one's axial force along it (N, tension positive), as the
            linear analysis has it.
        units: ``{member whose length changes: {member: axial force}}``, as
            the unit steps have it, at the same places.
        largest: The largest force in the model, for what is rounding.

    Returns:
        None when the structure cannot carry the loads with members slack.
    """
    noise = max(MODEL_FORCE_SHARE * largest, NOISE_N)
    signs = np.array([_sign(m) for m in members])
    wrong = np.array([float((s * linear[m.id]).min()) for s, m in zip(signs, members)])
    if not wrong_forces(members, linear, largest):
        return Slack({}, {})
    # A member between fixed ends: more than the structure can give it
    fixed = np.array(
        [
            m.material.elastic_modulus * m.section.area * UNIT_SLACK_M / _length(m)
            for m in members
        ]
    )
    matrix = np.array(
        [
            [s * float(np.mean(units[other.id][m.id])) for other in members]
            for s, m in zip(signs, members)
        ]
    )
    # The changes are of one length, so by reciprocity the forces are the same
    # both ways round
    matrix = (matrix + matrix.T) / 2.0
    scale = 1.0 / np.sqrt(fixed)
    scaled = matrix * np.outer(scale, scale)
    scaled[np.abs(scaled) < _NO_RESISTANCE] = 0.0
    constant = np.where(np.abs(wrong) <= noise, 0.0, wrong) * scale
    size = float(np.abs(constant).max())
    found = lemke(scaled, constant / size)
    if found is None:
        return None
    factors = found * size * scale
    slack = Slack({}, {})
    for index, member in enumerate(members):
        relief = factors[index] * fixed[index]
        if relief <= noise:
            continue
        own = units[member.id][member.id]
        if np.ptp(own) > _UNIFORM * fixed[index]:
            # Joined to something along its length: slack in a part of it
            return None
        slack.amounts[member.id] = float(factors[index] * UNIT_SLACK_M)
        slack.relieved[member.id] = max(-float(wrong[index]), 0.0)
    return slack


def same_mesh(first: Any, second: Any, run: str = "the slack members") -> None:
    """Refuse a run whose result nodes are not those of the main one.

    Args:
        first, second: The two runs' ``ResultsParser``.
        run: What the second is for, for the message.

    Raises:
        AnalysisError: ``E-MSH-010``.
    """
    a, b = first.node_coordinates, second.node_coordinates
    if (
        first.element_nodes == second.element_nodes
        and a.keys() == b.keys()
        and all(np.allclose(a[n], b[n], rtol=1e-5, atol=1e-6) for n in a)
    ):
        return
    raise AnalysisError(
        f"The run for {run} was meshed differently from the analysis whose "
        "results it is added to.",
        code="E-MSH-010",
    )


def merged_results(main: Mapping[str, Any], units: Mapping[str, Any]) -> Dict[str, Any]:
    """The results of the load cases with those of the unit steps after them."""
    merged = dict(main)
    for kind, values in units.items():
        if isinstance(values, list) and isinstance(main.get(kind, []), list):
            merged[kind] = [*main.get(kind, []), *values]
    return merged


def unit_factors(slack: Slack) -> Dict[str, float]:
    """The factor of each unit step in a set of loads' results."""
    return {step_name(m): v / UNIT_SLACK_M for m, v in slack.amounts.items()}


def replace_case(
    parsed: Mapping[str, Any], merged: Mapping[str, Any], case: str, slack: Slack
) -> Dict[str, Any]:
    """*parsed* with one load case's results those with its members slack."""
    combined = combine_results(merged, {case: 1.0, **unit_factors(slack)}, case)[0]
    replaced = dict(parsed)
    for kind in ("displacement", "stress", "reaction"):
        kept = [r for r in parsed.get(kind, []) if r.metadata.get("load_case") != case]
        replaced[kind] = kept + combined[kind]
    replaced["section_forces"] = [
        r for r in parsed.get("section_forces", []) if r.get("load_case") != case
    ] + combined["section_forces"]
    # A step each, which the exporter goes by the order of
    for kind in (
        "support_node_forces",
        "support_node_moments",
        "spring_node_displacements",
    ):
        own = {step["load_case"]: step for step in combined[kind]}
        replaced[kind] = [
            own.get(step["load_case"], step) for step in parsed.get(kind) or []
        ]
    return replaced


def record(
    model: Any,
    input_file: str,
    kind: str,
    found: Mapping[str, Tuple[Optional[str], Slack]],
) -> Dict[str, Any]:
    """``slack_members`` of results.json.

    Args:
        model: The domain model.
        input_file: That of the unit steps, relative to the output directory.
        kind: ``"load_combination"`` or ``"load_case"``: what *found* is by.
        found: ``{name: (GlobalId, its slack members)}``.
    """
    members = {m.id: m for m in one_way_members(model)}
    order = list(members)

    def guid(member_id: str) -> str:
        return members[member_id].ifc_guid or member_id

    return {
        "input_file": input_file,
        "unit_slack_m": UNIT_SLACK_M,
        "steps": [guid(m) for m in order],
        "of": kind,
        "sets": [
            {
                "name": name,
                "ifc_guid": set_guid,
                "members": [
                    {
                        "ifc_guid": guid(m),
                        "carries": members[m].carries,
                        "slack_m": amount,
                    }
                    for m, amount in slack.amounts.items()
                ],
            }
            for name, (set_guid, slack) in found.items()
        ],
    }
