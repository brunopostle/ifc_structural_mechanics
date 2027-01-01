"""The loads a buckling analysis finds the factors of (bqj).

A buckling factor is what a set of loads has to be multiplied by for the
model to buckle. Load cases that are alternatives (wind or snow) mean nothing
together, so each load combination gets a ``*BUCKLE`` step of its own: each of
its load cases times its factor, self-weight included. A file with no
combinations has a step per load case, and one with no load case either a step
with every load in it, as before.

CalculiX solves each ``*BUCKLE`` step of an input file on its own (measured on
2.23: the same column with its load doubled in a second step has half the
factor), and it adds the loads written to one node in one step.

A step whose only load is self-weight (``*DLOAD`` GRAV) is written after every
step with point loads: CalculiX 2.21 and some builds of 2.23 crash with a
double free on a ``*BUCKLE`` step with ``*CLOAD`` after one with gravity
alone (measured 2026-11-28 on a user's portal with a load case per step;
stock 2.23 from conda-forge does not). Gravity steps last, or one after
another, run on all of them.

The loads are written times ``BUCKLING_LOAD_SCALE``, and the factors and
displacements read are put back to the loads given (``slbo``). CalculiX
looks for the factors f of largest ``|f / (f - 1)|`` (``arpackbu.c``, its
shift is 1 and no input changes it), which are the lowest only when every
factor is over 1: one under 0.5 comes after all the higher modes and is
never found. Under 2.5 times its Euler load a column got the factor of its
second mode, 1.48, where the first is 0.39.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..utils.error_handling import AnalysisError
from ..utils.messages import warning

# Name of the one set of loads of a model with no load case: every load of it
ALL_LOADS = "Reference loads"
# The load case of --gravity, which no combination includes
GRAVITY = "Gravity"

#: What the loads of a ``*BUCKLE`` step are written times. Factors down to
#: half of it are found; the smaller it is, the more a high factor suffers from
#: rounding (docs/design/known_limitations.md has the measurements).
BUCKLING_LOAD_SCALE = 0.01

_LOAD_SCALE = "** The loads of the buckling steps are written times"
_LOAD_SCALE_LINE = re.compile(re.escape(_LOAD_SCALE) + r"\s+(\S+)")


def load_scale_comment(scale: float) -> str:
    """The comment line of an input file that says what its loads are times."""
    return (
        f"{_LOAD_SCALE} {scale:g} : the factors and\n"
        "** displacements CalculiX gives are of those (buckling_loads.py)\n"
    )


def load_scale_of_line(line: str) -> Optional[float]:
    """The scale a line of an input file states, None for any other line."""
    found = _LOAD_SCALE_LINE.match(line.strip())
    return float(found.group(1)) if found else None


def written_load_scale(inp_file: str) -> float:
    """What the loads in an input file are times: 1 when it does not say, as
    one written by hand or before the loads were scaled."""
    with open(inp_file) as fh:
        for line in fh:
            if line.startswith(_LOAD_SCALE):
                scale = load_scale_of_line(line)
                if scale is not None:
                    return scale
    return 1.0


@dataclass
class BucklingLoadSet:
    """The loads of one ``*BUCKLE`` step.

    Attributes:
        name: What the results under these loads are called: the name of the
            combination or load case.
        kind: ``"load_combination"``, ``"load_case"`` or ``"all_loads"``.
        ifc_guid: The GlobalId of the combination or load case; None for one
            the analysis made itself (``Gravity``, ``Reference loads``).
        factors: ``{load group id: factor}``; empty for ``all_loads``.
        case_factors: ``{load case name: factor}``, as ``results.json`` lists
            a combination's.
        gravity: The factor of the self-weight asked for with ``--gravity``.
    """

    name: str
    kind: str
    ifc_guid: Optional[str] = None
    factors: Dict[str, float] = field(default_factory=dict)
    case_factors: Dict[str, float] = field(default_factory=dict)
    gravity: float = 0.0


def buckling_load_sets(
    model: Any,
    gravity: bool = False,
    combinations: Optional[Sequence[str]] = None,
    load_cases: Optional[Sequence[str]] = None,
) -> Tuple[List[BucklingLoadSet], List[Dict[str, Any]]]:
    """The sets of loads to find the buckling factors of, and warnings.

    Args:
        model: The ``StructuralModel``.
        gravity: Whether self-weight was asked for (``--gravity``): a load
            case of its own, ``Gravity``, which no combination includes.
        combinations: The names of the combinations to analyse; with
            ``load_cases``, only those named are. None for the default:
            every combination, or every load case when there is none.
        load_cases: The names of the load cases to analyse by themselves.

    Returns:
        The sets in the order their steps are written, and the warnings.

    Raises:
        AnalysisError: For a name that is not a combination or load case of
            the file with loads (``E-LOD-009``).
    """
    cases = [g for g in model.load_groups if g.is_load_case and g.has_actions]
    by_id = {g.id: g for g in cases}
    named = _combination_names(model)
    warnings: List[Dict[str, Any]] = []

    if combinations is None and load_cases is None:
        sets: List[BucklingLoadSet] = []
        idle = []
        for combination, name in named:
            found = _combination_set(combination, name, by_id)
            if found is None:
                idle.append(combination)
            else:
                sets.append(found)
        if idle:
            warnings.append(
                warning(
                    "W-LOD-012",
                    f"{len(idle)} load combination(s) include no load case "
                    "with loads and have no buckling factors: "
                    + ", ".join(c.name for c in idle[:3])
                    + (" ..." if len(idle) > 3 else "")
                    + ".",
                    ifc_guids=[c.id for c in idle],
                )
            )
        if not named:
            sets = [_case_set(case) for case in cases]
        if gravity:
            sets.append(BucklingLoadSet(GRAVITY, "load_case", gravity=1.0))
        if not sets:
            sets = [BucklingLoadSet(ALL_LOADS, "all_loads")]
        return _weight_alone_last(_named_apart(sets), model), warnings

    sets = []
    unknown = []
    for wanted in combinations or ():
        matches = [(c, n) for c, n in named if wanted in (c.name, n)]
        if len(matches) != 1:
            unknown.append(f"combination {wanted!r}")
            continue
        found = _combination_set(*matches[0], by_id)
        if found is None:
            unknown.append(f"combination {wanted!r} (it includes no load case)")
        else:
            sets.append(found)
    for wanted in load_cases or ():
        if wanted == GRAVITY and gravity:
            sets.append(BucklingLoadSet(GRAVITY, "load_case", gravity=1.0))
            continue
        matches = [case for case in cases if case.name == wanted]
        if len(matches) != 1:
            unknown.append(f"load case {wanted!r}")
        else:
            sets.append(_case_set(matches[0]))
    if unknown:
        raise AnalysisError(
            "The buckling analysis was asked for loads the file does not have "
            "as a single load combination or a load case with loads: "
            + ", ".join(unknown)
            + ". Combinations: "
            + (", ".join(n for _, n in named) or "none")
            + "; load cases: "
            + (", ".join(c.name for c in cases) or "none")
            + ".",
            code="E-LOD-009",
        )
    return _weight_alone_last(_named_apart(sets), model), warnings


def _weight_alone_last(
    sets: List[BucklingLoadSet], model: Any
) -> List[BucklingLoadSet]:
    """The sets, those whose only load is self-weight after the others.

    CalculiX 2.21 crashes on a ``*BUCKLE`` step with point loads after one
    with gravity alone (see the module's docstring). The order is otherwise
    kept: the sets' results are found in it.
    """
    groups = {g.id: g for g in model.load_groups}

    def weight_alone(load_set: BucklingLoadSet) -> bool:
        if load_set.kind == "all_loads":
            return not any(g.actions for g in model.load_groups)
        return not any(
            groups[group_id].actions
            for group_id in load_set.factors
            if group_id in groups
        )

    return [s for s in sets if not weight_alone(s)] + [
        s for s in sets if weight_alone(s)
    ]


def _named_apart(sets: List[BucklingLoadSet]) -> List[BucklingLoadSet]:
    """The sets, each once, with a name of its own: the results under them
    are known by it. A load case of a combination's name is told apart by
    what it is."""
    unique: List[BucklingLoadSet] = []
    for load_set in sets:
        if any(
            (s.kind, s.ifc_guid, s.name)
            == (load_set.kind, load_set.ifc_guid, load_set.name)
            for s in unique
        ):
            continue
        if any(s.name == load_set.name for s in unique):
            load_set.name = f"{load_set.name} ({load_set.kind.replace('_', ' ')})"
        unique.append(load_set)
    return unique


def _combination_names(model: Any) -> List[Tuple[Any, str]]:
    """Each combination with its name in the results: two of one name are
    told apart by their GlobalId, as ``ResultsExporter`` does."""
    named = []
    seen: set = set()
    for combination in getattr(model, "load_combinations", None) or []:
        name = combination.name
        if name in seen:
            name = f"{name} ({combination.id})"
        seen.add(name)
        named.append((combination, name))
    return named


def _combination_set(
    combination: Any, name: str, cases: Dict[str, Any]
) -> Optional[BucklingLoadSet]:
    """A combination's loads, or None when none of its load cases has any."""
    factors: Dict[str, float] = {}
    case_factors: Dict[str, float] = {}
    for group_id, factor in combination.load_groups.items():
        if group_id in cases:
            factors[group_id] = factors.get(group_id, 0.0) + float(factor)
            case = cases[group_id].name
            case_factors[case] = case_factors.get(case, 0.0) + float(factor)
    if not factors:
        return None
    return BucklingLoadSet(
        name, "load_combination", combination.id, factors, case_factors
    )


def _case_set(case: Any) -> BucklingLoadSet:
    return BucklingLoadSet(case.name, "load_case", case.id, {case.id: 1.0})


def governing_set(factors: Sequence[Sequence[Tuple[int, float]]]) -> Optional[int]:
    """The index of the set that buckles first: whose least positive factor
    is the least. None when no set has a positive factor.

    A negative factor is a buckling of the loads reversed, which is not what
    a combination stands for.
    """
    least: Optional[Tuple[float, int]] = None
    for index, modes in enumerate(factors):
        positive = [factor for _, factor in modes if factor > 0.0]
        if positive and (least is None or min(positive) < least[0]):
            least = (min(positive), index)
    return None if least is None else least[1]
