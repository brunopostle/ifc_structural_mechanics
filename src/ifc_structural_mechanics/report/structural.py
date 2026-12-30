"""The Markdown of a structural analysis report, from ``results.json``.

Every number comes from ``results.json``; the IFC file, when given, only
names the members and supports and says which items it is unsure of
(``Pset_Uncertainty``, ``ifc/uncertainty.py``). The sections present are those the results
have: loads, equilibrium, displacements, reactions and member forces of a
static analysis, the buckling factors of a buckling analysis, the natural
frequencies of a modal one. What the report must say is in
``docs/design/report.md``.
"""

import datetime
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..utils.messages import KINDS
from .markdown import escape, factor, front_matter, number, table

# The member quantities reported: heading, unit, the keys in a member's
# result, the factor from SI to the unit, and whether a surface member has it
MEMBER_QUANTITIES: Tuple[Tuple[str, str, Tuple[str, ...], float, bool], ...] = (
    ("Tension", "kN", ("section_forces", "max_tension_N"), 1e-3, False),
    ("Compression", "kN", ("section_forces", "max_compression_N"), 1e-3, False),
    ("Vf1", "kN", ("section_forces", "max_Vf1_N"), 1e-3, False),
    ("Vf2", "kN", ("section_forces", "max_Vf2_N"), 1e-3, False),
    ("T", "kNm", ("section_forces", "max_T_Nm"), 1e-3, False),
    ("Mf1", "kNm", ("section_forces", "max_Mf1_Nm"), 1e-3, False),
    ("Mf2", "kNm", ("section_forces", "max_Mf2_Nm"), 1e-3, False),
    ("Displacement", "mm", ("max_displacement_m",), 1e3, True),
    ("Normal stress", "MPa", ("max_normal_stress_Pa",), 1e-6, False),
    ("Von Mises stress", "MPa", ("max_von_mises_Pa",), 1e-6, True),
)

# Headings of Appendix A, short enough for its columns
SHORT = {
    "Tension": "Tens.",
    "Compression": "Comp.",
    "Displacement": "Disp.",
    "Normal stress": "Normal",
    "Von Mises stress": "Mises",
}

# Appendix A lists every member of a kind up to this many; past it, the
# members among the APPENDIX_TOP largest of any quantity (all in members.csv)
APPENDIX_ROWS = 50
APPENDIX_TOP = 10

NBSP = "\u00a0"

# After the label of a member or support the file is unsure of
UNCERTAIN = "\u2020"
# The range diameters of Pset_Uncertainty, in the order they are listed
UNCERTAIN_LENGTHS = (
    "LinearUncertainty",
    "HorizontalUncertainty",
    "OrthogonalUncertainty",
    "VerticalUncertainty",
)

REACTION_KEYS = ("fx_N", "fy_N", "fz_N", "mx_Nm", "my_Nm", "mz_Nm")

ANALYSIS_TYPES = {
    "linear_static": "linear static",
    "linear_buckling": "linear buckling",
    "modal": "modal (natural frequencies)",
}


@dataclass
class Picture:
    """A picture drawn for the report.

    Attributes:
        path: Its path relative to the report.
        caption: What it shows.
    """

    path: str
    caption: str


#: The share of the mass a mode has to move to be in the table of earthquakes
LEAST_MASS_SHOWN = 0.01


class Results:
    """``results.json`` with the lookups the report needs.

    Args:
        data: The parsed ``results.json``.
        names: Each GlobalId's Name in the IFC file, when it was given.
        uncertainty: The ``StatedUncertainty`` (``ifc/uncertainty.py``) of
            the items and loads analysed, when the IFC file was given; None
            when it was not read.
    """

    def __init__(
        self,
        data: Dict[str, Any],
        names: Optional[Dict[str, str]] = None,
        uncertainty: Optional[Sequence[Any]] = None,
    ):
        self.data = data
        self.names = names or {}
        self.uncertainty = None if uncertainty is None else list(uncertainty)
        self.uncertain = {u.ifc_guid: u for u in self.uncertainty or []}
        # A Name that several members, or several supports, share ("Unnamed"
        # on every support) does not say which is which: those are labelled
        # by id
        self.shared: set = set()
        for group in (self.members, self.supports):
            by_name: Dict[str, List[str]] = {}
            for entity in group:
                guid = entity.get("ifc_guid") or entity.get("id")
                name = self.names.get(guid)
                if name:
                    by_name.setdefault(name, []).append(guid)
            for guids in by_name.values():
                if len(guids) > 1:
                    self.shared.update(guids)
        self.cases: List[str] = list(data.get("load_cases") or [])
        solved = (data.get("global_reactions") or {}).get("by_load_combination") or {}
        self.combinations: List[Dict[str, Any]] = list(
            data.get("load_combinations") or []
        )
        self.solved_combinations: List[str] = [
            c["name"] for c in self.combinations if c["name"] in solved
        ]

    @property
    def analysis_type(self) -> str:
        return self.data.get("analysis_type") or "linear_static"

    @property
    def members(self) -> List[Dict[str, Any]]:
        return list(self.data.get("members") or [])

    @property
    def supports(self) -> List[Dict[str, Any]]:
        return list(self.data.get("supports") or [])

    def label(self, entity: Dict[str, Any]) -> str:
        """An entity's Name in the IFC file, else its id; its id as well
        when other members, or other supports, have the same Name."""
        guid = entity.get("ifc_guid") or entity.get("id")
        name = self.names.get(guid)
        if not name or guid in self.shared:
            return str(entity.get("id") or guid)
        return name

    def marked(self, entity: Dict[str, Any]) -> str:
        """``label()``, with a dagger when the file is unsure of the entity."""
        guid = entity.get("ifc_guid") or entity.get("id")
        label = self.label(entity)
        return f"{label}{NBSP}{UNCERTAIN}" if guid in self.uncertain else label

    def any_marked(self, entities: Sequence[Dict[str, Any]]) -> bool:
        """Whether the file is unsure of any of the entities."""
        return any(
            (e.get("ifc_guid") or e.get("id")) in self.uncertain for e in entities
        )

    def result_names(self) -> List[str]:
        """The load cases and the combinations that have results."""
        return self.cases + self.solved_combinations

    def earthquake_combinations(self) -> List[str]:
        """The combinations' results that are with an earthquake."""
        return [
            c["name"]
            for c in self.combinations
            if c.get("analysis") == "response_spectrum"
        ]

    def purposes(self) -> List[str]:
        """The Purposes of the combinations with results, in file order."""
        found: List[str] = []
        for c in self.combinations:
            p = c.get("purpose")
            if p and c["name"] in self.solved_combinations and p not in found:
                found.append(p)
        return found

    def of_purpose(self, purpose: str) -> List[str]:
        return [
            c["name"]
            for c in self.combinations
            if c.get("purpose") == purpose and c["name"] in self.solved_combinations
        ]

    def member_result(self, member: Dict[str, Any], name: str) -> Dict[str, Any]:
        """A member's values under a load case or combination."""
        if name in self.cases:
            return (member.get("by_load_case") or {}).get(name) or {}
        return (member.get("by_load_combination") or {}).get(name) or {}

    def support_result(self, support: Dict[str, Any], name: str) -> Dict[str, Any]:
        if name in self.cases:
            return (support.get("by_load_case") or {}).get(name) or {}
        return (support.get("by_load_combination") or {}).get(name) or {}

    def global_result(self, key: str, name: str) -> Dict[str, Any]:
        """``global_reactions`` or ``global_displacements`` of one result."""
        section = self.data.get(key) or {}
        if name in self.cases:
            return (section.get("by_load_case") or {}).get(name) or {}
        return (section.get("by_load_combination") or {}).get(name) or {}


def _get(values: Dict[str, Any], keys: Sequence[str]) -> Optional[float]:
    for key in keys:
        if not isinstance(values, dict) or key not in values:
            return None
        values = values[key]
    return values if isinstance(values, (int, float)) else None


def largest(
    results: Results,
    members: Sequence[Dict[str, Any]],
    keys: Sequence[str],
    names: Sequence[str],
) -> Optional[Tuple[float, Dict[str, Any], str]]:
    """The largest value of *keys* over the members and results named, with
    the member and the result it is from."""
    best: Optional[Tuple[float, Dict[str, Any], str]] = None
    for member in members:
        for name in names:
            value = _get(results.member_result(member, name), keys)
            if value is not None and (best is None or value > best[0]):
                best = (value, member, name)
    return best


def _kn(value: Optional[float], reference: float = 0.0) -> str:
    return number(None if value is None else value / 1000.0, reference=reference)


def _vector_kn(values: Optional[Sequence[float]]) -> List[str]:
    if values is None:
        return ["n/c"] * 3
    reference = max(abs(v) for v in values) / 1000.0
    return [_kn(v, reference) for v in values]


def _created(results: Results) -> str:
    created = (results.data.get("run") or {}).get("created")
    if not created:
        return datetime.date.today().isoformat()
    return str(created)[:10]


def _heading(results: Results) -> List[str]:
    data = results.data
    run = data.get("run") or {}
    source = (run.get("input_file") or {}).get("name") or "the model"
    model = data.get("model") or {}
    library = run.get("library") or {}
    solver = run.get("solver") or {}
    named = (
        f"{model['name']} (`{model['id']}`)"
        if model.get("name")
        else (f"`{model.get('id')}`")
    )
    return [
        f"# Structural analysis: {escape(source)}",
        "",
        f"Analysis model {escape(named)}, analysed on {_created(results)} by "
        f"{library.get('name', 'ifc_structural_mechanics')} "
        f"{library.get('version', '')} with {solver.get('name', 'CalculiX')} "
        f"{solver.get('version', '')}, both open source. Every number here is "
        "from the analysis's `results.json`.",
        "",
    ]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _summary(results: Results) -> List[str]:
    members = results.members
    curves = sum(1 for m in members if m.get("type") == "curve")
    surfaces = sum(1 for m in members if m.get("type") == "surface")
    lines = [
        "## Summary",
        "",
        f"- Analysis: {ANALYSIS_TYPES.get(results.analysis_type, results.analysis_type)}.",
        f"- Model: {_count(curves, 'curve member')}, "
        f"{_count(surfaces, 'surface member')}"
        + (
            f", {_count(len(results.supports), 'support')}; "
            f"{_count(len(results.cases), 'load case')}, "
            f"{_count(len(results.solved_combinations), 'load combination')}."
            if results.analysis_type == "linear_static"
            else "."
        ),
    ]
    if results.analysis_type == "linear_static":
        lines += _static_summary(results)
    elif results.analysis_type == "linear_buckling":
        buckling = results.data.get("buckling") or {}
        modes = [m for m in buckling.get("modes") or [] if m.get("factor", 0) > 0]
        if modes:
            lines.append(
                f"- Lowest buckling factor: {number(modes[0]['factor'])}, of "
                f"{escape(buckling.get('reference_load_case'))}."
            )
    elif results.analysis_type == "modal":
        modes = (results.data.get("modal") or {}).get("modes") or []
        if modes:
            lines.append(
                f"- Lowest natural frequency: {number(modes[0]['frequency_Hz'])} Hz."
            )
    lines.append(f"- {_uncertainty_sentence(results)}")
    warnings = results.data.get("warnings") or []
    codes = sorted({w["code"] for w in warnings})
    lines.append(
        f"- Warnings: {len(codes)}"
        + (f" ({', '.join(codes)}), under Warnings." if codes else ".")
    )
    if results.analysis_type == "linear_static":
        lines.append(f"- {_limits_sentence(results)}")
    return lines + [""]


UNCERTAIN_KINDS = ("member", "connection", "load")


def _uncertainty_sentence(results: Results) -> str:
    if results.uncertainty is None:
        return (
            "Uncertainty: not read, as the report was built without the IFC "
            "file (`ifc-analysis report --ifc`), which may mark members, "
            "connections or loads as assumed (`Pset_Uncertainty`)."
        )
    if not results.uncertainty:
        return (
            "Uncertainty: the file marks no member, connection or load as "
            "uncertain (`Pset_Uncertainty`)."
        )
    counts = [
        _count(sum(1 for u in results.uncertainty if u.kind == kind), kind)
        for kind in UNCERTAIN_KINDS
        if any(u.kind == kind for u in results.uncertainty)
    ]
    listed = ", ".join(counts[:-1]) + " and " + counts[-1] if counts[1:] else counts[0]
    return (
        f"Uncertainty: the file marks {listed} as uncertain "
        f"(`Pset_Uncertainty`; {UNCERTAIN} in the tables, see Uncertainty)."
    )


def _limits_sentence(results: Results) -> str:
    limits = results.data.get("limits") or {}
    if not limits:
        return (
            "No limits were given, so no member is checked against one: the "
            "results say nothing about whether the members are strong or stiff "
            "enough."
        )
    failing = [m for m in results.members if m.get("status") == "fail"]
    return (
        f"Limits: {', '.join(f'{k} {v:g}' for k, v in limits.items())}; "
        f"{_count(len(failing), 'member')} over one."
    )


def _static_summary(results: Results) -> List[str]:
    lines = []
    names = results.result_names()
    found = largest(results, results.members, ("max_displacement_m",), names)
    if found:
        value, member, name = found
        lines.append(
            f"- Largest displacement: {number(value * 1e3)} mm, in "
            f"{escape(results.label(member))} under {escape(name)}."
        )
    worst = None
    for name in names:
        entry = results.global_result("global_reactions", name)
        applied = entry.get("applied_load_N")
        if applied is None or entry.get("imbalance_N") is None:
            continue
        size = max(sum(v * v for v in applied) ** 0.5, 1.0)
        ratio = entry["imbalance_N"] / size
        if worst is None or ratio > worst[0]:
            worst = (ratio, name)
    if worst is not None:
        if len(names) == 1:
            lines.append(
                "- Equilibrium: what the reactions leave over is "
                f"{_ratio(worst[0])} of the load (see Equilibrium)."
            )
        else:
            every = (
                "every load case and combination"
                if results.solved_combinations
                else "every load case"
            )
            lines.append(
                "- Equilibrium: what the reactions leave over is "
                f"{_ratio(worst[0])} of the load in {every}, the most in "
                f"{escape(worst[1])} (see Equilibrium)."
            )
    return lines


def _ratio(ratio: float) -> str:
    """A small share as under 1 in a power of ten, or a percentage."""
    if ratio >= 1e-3:
        return f"{100 * ratio:.2g}%"
    exponent = min(9, math.floor(-math.log10(max(ratio, 1e-12))))
    return f"under 1 in {10 ** exponent:,}"


def _analysis(results: Results) -> List[str]:
    data = results.data
    run = data.get("run") or {}
    rows = [
        ("Input file", f"{run.get('input_file', {}).get('name')}"),
        ("Its SHA-256", f"`{run.get('input_file', {}).get('sha256')}`"),
        ("results.json schema", data.get("schema_version")),
        ("Analysed", run.get("created")),
    ]
    for key, value in (run.get("settings") or {}).items():
        if isinstance(value, dict):
            value = ", ".join(f"{k}: {v}" for k, v in value.items()) or "none"
        elif isinstance(value, list):
            value = ", ".join(str(v) for v in value) or "none"
        rows.append((f"`{key}`", value))
    return ["## Analysis", ""] + table(("Setting", "Value"), rows)


def _uncertainty(results: Results) -> List[str]:
    stated = results.uncertainty
    if not stated:
        return []
    lines = [
        "## Uncertainty",
        "",
        "The members, connections and loads the file says it is unsure of, "
        "with how it arrived at them (`Pset_Uncertainty`: its "
        "`UncertaintyBasis`, MEASUREMENT, ASSESSMENT, ESTIMATE, ...) and why. "
        "The analysis takes them as the file gives them; the results that "
        f"rest on them are only as sure as they are. Members and supports "
        f"among them are marked {UNCERTAIN} in the tables below.",
        "",
    ]
    lengths = [
        key for key in UNCERTAIN_LENGTHS if any(key in u.lengths_m for u in stated)
    ]
    headings = ["Item", "Kind", "Basis", "Description"] + [
        f"{key[: -len('Uncertainty')]} (mm)" for key in lengths
    ]
    rows = []
    for u in stated:
        label = u.name if u.name and u.ifc_guid not in results.shared else None
        item = f"{label} (`{u.ifc_guid}`)" if label else f"`{u.ifc_guid}`"
        rows.append(
            [item, u.kind, u.basis or "not given", u.description or ""]
            + [
                # As the file gives it, as a factor is
                factor(round(u.lengths_m[key] * 1e3, 6)) if key in u.lengths_m else ""
                for key in lengths
            ]
        )
    return lines + table(headings, rows)


def _loads(results: Results) -> List[str]:
    lines = [
        "## Loads",
        "",
        "The whole load of each load case as given to the solver, self-weight "
        "included where the case includes it, along the global axes.",
        "",
    ]
    guids = results.data.get("load_case_ifc_guids") or {}
    coefficients = results.data.get("load_case_coefficients") or {}
    rows = []
    for name in results.cases:
        entry = results.global_result("global_reactions", name)
        weight = entry.get("self_weight_conversion")
        rows.append(
            [
                name if guids.get(name) else f"{name} (made by the analysis)",
                "yes" if weight else "no",
                factor(coefficients.get(name, 1.0)),
            ]
            + _vector_kn(entry.get("applied_load_N"))
        )
    lines += table(
        ("Load case", "Self-weight", "Coefficient", "Fx (kN)", "Fy (kN)", "Fz (kN)"),
        rows,
    )
    if results.combinations:
        lines += ["### Load combinations", ""]
        rows = []
        spectra = results.data.get("response_spectrum") or {}
        earthquakes = {c["name"] for c in spectra.get("load_cases") or []}
        for c in results.combinations:
            factors = c.get("factors") or {}
            terms = " + ".join(
                f"{factor(f)} {case}"
                for case, f in factors.items()
                if case not in earthquakes
            )
            shaken = " + ".join(
                f"{factor(abs(f))} {case}"
                for case, f in factors.items()
                if case in earthquakes and f
            )
            if shaken:
                sign = "+" if c.get("earthquake") == "+" else "-"
                terms = f"{terms} {sign} ({shaken})".strip()
            empty = c.get("cases_without_loads") or []
            if empty:
                terms += f" ({', '.join(empty)} without loads)"
            if c["name"] not in results.solved_combinations:
                terms += "; no results (no loads)"
            rows.append((c["name"], c.get("purpose") or "", terms))
        lines += table(("Combination", "Purpose", "Load cases times factors"), rows)
    return lines + _earthquakes(results) + _slack_members(results)


def _earthquakes(results: Results) -> List[str]:
    """How each earthquake given as a response spectrum was worked out."""
    spectra = results.data.get("response_spectrum") or {}
    cases = spectra.get("load_cases") or []
    if not cases:
        return []
    lines = [
        "### Earthquakes",
        "",
        "These load cases are an earthquake given as a response spectrum: the "
        "largest effect of each mode of the structure at the spectrum's "
        "acceleration for its period, the modes combined by the rule named. "
        "The spectrum is the file's, with whatever behaviour factor and "
        "importance are in it. The results are magnitudes, with no sign, and "
        "the largest values are not reached together. A load combination with an "
        "earthquake has two results, with the magnitudes of its earthquakes "
        "added (+E) and taken off (-E); displacements and stresses given as "
        "sizes are the sum of sizes in both.",
        "",
    ]
    rows = []
    for c in cases:
        reactions = c["global_reactions"]
        along = reactions.get(f"f{c['direction'].lower()}_N")
        rows.append(
            (
                c["name"],
                c["direction"],
                c["rule"]
                + (f", damping {c['damping_ratio']:g}" if c["damping_ratio"] else ""),
                len(c["modes"]),
                f"{c['mass_fraction']:.1%}"
                + (", the rest added" if c["residual_mass"] else ""),
                _kn(along),
                number(c["global_displacements"]["max_displacement_m"] * 1e3),
            )
        )
    lines += table(
        (
            "Load case",
            "Along",
            "Modes by",
            "Modes",
            "Mass they move",
            "Base shear (kN)",
            "Largest displacement (mm)",
        ),
        rows,
    )
    masses = spectra.get("load_masses") or []
    lines += [
        "The mass is the members'"
        + (
            " and that of "
            + ", ".join(f"{factor(m['factor'])} {m['load_case']}" for m in masses)
            if masses
            else ""
        )
        + f". The modes that move over {LEAST_MASS_SHOWN:.0%} of it, and the base "
        "shear of each:",
        "",
    ]
    lines += table(
        ("Load case", "Mode", "Period (s)", "Sa (m/s²)", "Mass", "Shear (kN)"),
        [
            (
                c["name"],
                m["mode"],
                number(m["period_s"]),
                number(m["acceleration_m_s2"]),
                f"{m['mass_fraction']:.1%}",
                _kn(m["base_shear_N"]),
            )
            for c in cases
            for m in c["modes"]
            if m["mass_fraction"] > LEAST_MASS_SHOWN
        ],
    )
    return lines


def _slack_members(results: Results) -> List[str]:
    """The one-way members that carry nothing, by set of loads."""
    slack = results.data.get("slack_members") or {}
    if not slack.get("sets"):
        return []
    combined = slack["of"] == "load_combination"
    what = "combination" if combined else "load case"
    lines = [
        "### Slack members",
        "",
        "These members carry tension only or compression only, and the loads "
        f"would put the other in them, so under the {what} they carry nothing "
        "but their own loads. *Slack* is how much nearer their ends are than "
        "their length (further apart, for one that carries compression)."
        + (
            " The combination's results are with them slack, and are not the "
            "sum of its load cases'."
            if combined
            else ""
        ),
        "",
    ]
    of_guid = {m.get("ifc_guid") or m.get("id"): m for m in results.members}
    rows = [
        (
            entry["name"],
            results.label(of_guid[member["ifc_guid"]]),
            member["carries"],
            f"{1000.0 * member['slack_m']:.3g}",
        )
        for entry in slack["sets"]
        for member in entry["members"]
    ]
    return lines + table((what.capitalize(), "Member", "Carries", "Slack (mm)"), rows)


def _equilibrium(results: Results) -> List[str]:
    lines = [
        "## Equilibrium",
        "",
        "The reactions added up against the loads, for each load case and "
        "combination: what is left should be nothing beside the load. *File* "
        "compares the loads given to the solver with the file's own, worked out "
        "apart from the reading of the loads (`load_conversion`).",
        "",
    ]
    rows = []
    for name in results.result_names():
        e = results.global_result("global_reactions", name)
        applied = e.get("applied_load_N")
        size = None if applied is None else sum(v * v for v in applied) ** 0.5
        conversion = e.get("load_conversion")
        if conversion is None:
            agrees = "n/c"
        else:
            agrees = "agrees" if conversion.get("within_tolerance") else "**differs**"
        rows.append(
            [
                name,
                _kn(size),
                _kn(e.get("resultant_N")),
                number(e.get("imbalance_N"), 2),
                number(e.get("moment_imbalance_Nm"), 2),
                agrees,
                e.get("forces", "solver"),
            ]
        )
    lines += table(
        (
            "Result",
            "Load (kN)",
            "Reaction (kN)",
            "Left over (N)",
            "Moment left over (Nm)",
            "File",
            "Forces from",
        ),
        rows,
    )
    if any(row[-1] != "solver" for row in rows):
        lines += [
            "*Forces from* `supports`: the solver's total did not balance, and "
            "the supports' own forces, some from the member ends, are added up "
            "instead (`docs/results_schema.md`).",
            "",
        ]
    return lines


def _displacements(results: Results) -> List[str]:
    lines = [
        "## Displacements",
        "",
        "The largest translation of any node, and the largest along each global "
        "axis.",
        "",
    ]
    rows = []
    for name in results.result_names():
        e = results.global_result("global_displacements", name)
        reference = (e.get("max_displacement_m") or 0.0) * 1e3
        rows.append(
            [name]
            + [
                number(None if e.get(k) is None else e[k] * 1e3, reference=reference)
                for k in ("max_displacement_m", "max_tx_m", "max_ty_m", "max_tz_m")
            ]
        )
    return lines + table(("Result", "Largest (mm)", "x (mm)", "y (mm)", "z (mm)"), rows)


def support_extremes(
    results: Results, support: Dict[str, Any]
) -> Dict[str, Tuple[Optional[float], str, Optional[float], str]]:
    """Each reaction component's largest and smallest over every result,
    with the result each is from."""
    found: Dict[str, Tuple[Optional[float], str, Optional[float], str]] = {}
    for key in REACTION_KEYS:
        hi: Tuple[Optional[float], str] = (None, "")
        lo: Tuple[Optional[float], str] = (None, "")
        for name in results.result_names():
            value = results.support_result(support, name).get(key)
            if value is None:
                continue
            if hi[0] is None or value > hi[0]:
                hi = (value, name)
            if lo[0] is None or value < lo[0]:
                lo = (value, name)
        found[key] = (hi[0], hi[1], lo[0], lo[1])
    return found


def _position(support: Dict[str, Any]) -> str:
    position = support.get("position_m")
    if not position:
        return "n/c"
    return ", ".join(f"{v:.3f}" for v in position)


def _holds(support: Dict[str, Any]) -> str:
    held = support.get("restrained") or []
    if set(held) == {"tx", "ty", "tz", "rx", "ry", "rz"}:
        return "all six"
    return ", ".join(held) or "springs"


def _from(value: str, name: str) -> str:
    """A value and the result it is from, the name kept on one line (a
    no-break space) so that a narrow column does not split "(Wind / 330)"."""
    return f"{value} ({name.replace(' ', NBSP)})"


def _reactions(results: Results) -> List[str]:
    supports = results.supports
    if not supports:
        return []
    names = results.result_names()
    single = len(names) == 1
    lines = [
        "## Support reactions",
        "",
        "The supports, numbered for the table of reactions below, with what "
        "each holds and where it is: the middle of a line support's edge, the "
        "mean of the corners of a surface support's face.",
        "",
    ]
    # The supports apart from their reactions: a GlobalId cannot wrap, and
    # beside six columns of reactions it ran into the next (sliver_shell)
    lines += table(
        ("No.", "Support", "Holds", "At x, y, z (m)"),
        [
            (str(i), results.marked(s), _holds(s), _position(s))
            for i, s in enumerate(supports, 1)
        ],
    )
    lines += [
        "The force and moment each support gives the structure, along the "
        "global axes, "
        + (
            f"under {escape(names[0])}. "
            if single
            else "largest and smallest over every load case and combination, "
            "with the result each is from; *all* when every result gives the "
            "same. "
        )
        + "Moments are about the support's position. The reactions of every "
        "support under every result, with its GlobalId, are in "
        "`tables/support_reactions.csv`.",
        "",
    ]
    reference = {
        key: max(
            (
                abs(results.support_result(s, n).get(key) or 0.0)
                for s in supports
                for n in names
            ),
            default=0.0,
        )
        / 1000.0
        for key in REACTION_KEYS
    }
    rows = []
    for i, s in enumerate(supports, 1):
        extremes = support_extremes(results, s)
        largest_row = [str(i)] + ([] if single else ["largest"])
        smallest_row = ["", "smallest"]
        for key in REACTION_KEYS:
            hi, hi_name, lo, lo_name = extremes[key]
            if hi is None:
                largest_row.append("n/c")
                smallest_row.append("n/c")
                continue
            ref = reference[key]
            high, low = _kn(hi, ref), _kn(lo, ref)
            if single:
                largest_row.append(high)
            elif high == low:
                same = high if high == "0" else f"{high} (all)"
                largest_row.append(same)
                smallest_row.append(same)
            else:
                largest_row.append(high if high == "0" else _from(high, hi_name))
                smallest_row.append(low if low == "0" else _from(low, lo_name))
        rows.append(largest_row)
        if not single:
            rows.append(smallest_row)
    lines += table(
        ("No.",)
        + (() if single else ("",))
        + ("Fx (kN)", "Fy (kN)", "Fz (kN)", "Mx (kNm)", "My (kNm)", "Mz (kNm)"),
        rows,
    )
    notes = []
    for i, s in enumerate(supports, 1):
        if s.get("forces") not in (None, "solver"):
            notes.append(f"{i} ({results.label(s)}): forces from {s['forces']}")
        if s.get("moments") == "not_computed":
            notes.append(f"{i} ({results.label(s)}): moments not computed (n/c)")
    if notes:
        lines += [
            "Where the reactions do not come from the solver as it gives them "
            "(`docs/results_schema.md`): " + "; ".join(escape(n) for n in notes) + ".",
            "",
        ]
    return lines


def _members(results: Results) -> List[str]:
    members = results.members
    if not members:
        return []
    lines = [
        "## Members",
        "",
        "The largest of each quantity over every member, and the member and "
        "load case or combination it is in. Section forces are sizes, the "
        "largest along the member: N, the shear forces Vf1 along the section's "
        "first axis (its depth) and Vf2 across it, the torque T, and the "
        "bending moments Mf1 (stress varying over the depth) and Mf2. "
        "Appendix A has each member's largest values, of a model of many "
        "members those of the largest only.",
        "",
    ]
    lines += _governing(results, results.result_names())
    for purpose in results.purposes():
        lines += [f"### Combinations of Purpose {escape(purpose)}", ""]
        lines += _governing(results, results.of_purpose(purpose))
    rectangles = [
        m for m in members if m.get("section_model") == "equivalent_rectangle"
    ]
    if rectangles:
        lines += [
            f"{_count(len(rectangles), 'member')} with a section that is not a "
            "solid rectangle are analysed as an equivalent rectangle of the same "
            "area and second moments (`W-SEC-002`): their stresses are the "
            "rectangle's, not the section's; their forces and displacements are "
            "the section's.",
            "",
        ]
    thinned = [m for m in members if m.get("section_model") == "membrane"]
    if thinned:
        lines += [
            f"{_count(len(thinned), 'member')} of PredefinedType MEMBRANE_ELEMENT "
            "carry force in their plane only: they are analysed as shells with "
            "1% of the bending stiffness of their thickness.",
            "",
        ]
    return lines


def _by_unit(values: Dict[str, Optional[float]]) -> Dict[str, float]:
    """The largest size of each unit's quantities: a column is rounded to the
    decimals of the largest of its unit, so that a torque that is solver
    noise beside the bending moments prints 0."""
    out: Dict[str, float] = {}
    for heading, unit, *_ in MEMBER_QUANTITIES:
        value = values.get(heading)
        if value is not None:
            out[unit] = max(out.get(unit, 0.0), abs(value))
    return out


def _governing(results: Results, names: Sequence[str]) -> List[str]:
    found_all = {}
    for heading, unit, keys, scale, on_surfaces in MEMBER_QUANTITIES:
        found = largest(results, results.members, keys, names)
        if found is not None:
            found_all[heading] = (found[0] * scale, found[1], found[2], unit)
    units = _by_unit({h: f[0] for h, f in found_all.items()})
    rows = []
    for heading, (value, member, name, unit) in found_all.items():
        rows.append(
            (
                f"{heading} ({unit})",
                number(value, reference=units[unit]),
                results.marked(member),
                name,
            )
        )
    if not rows:
        return ["No member results.", ""]
    return table(("Quantity", "Largest", "Member", "Under"), rows)


def member_envelope(
    results: Results, member: Dict[str, Any]
) -> Dict[str, Optional[float]]:
    """Each quantity's largest over every result, in the report's units."""
    names = results.result_names()
    out: Dict[str, Optional[float]] = {}
    for heading, unit, keys, scale, on_surfaces in MEMBER_QUANTITIES:
        found = largest(results, [member], keys, names)
        out[heading] = None if found is None else found[0] * scale
    return out


def _member_appendix(results: Results) -> List[str]:
    members = results.members
    if not members:
        return []
    curves = [m for m in members if m.get("type") == "curve"]
    surfaces = [m for m in members if m.get("type") == "surface"]
    limits = bool(results.data.get("limits"))
    lines = [
        "## Appendix A: members",
        "",
        "Each member's largest values over every load case and combination. "
        "Every member, with its GlobalId, is in `tables/members.csv`.",
        "",
    ]
    if curves:
        quantities = [q for q in MEMBER_QUANTITIES]
        curves, note = _appendix_rows(results, curves, quantities, "curve")
        headings = ["Member"] + [f"{SHORT.get(h, h)} ({u})" for h, u, *_ in quantities]
        if limits:
            headings.append("Status")
        rows = []
        envelopes = [member_envelope(results, m) for m in curves]
        units: Dict[str, float] = {}
        for e in envelopes:
            for unit, size in _by_unit(e).items():
                units[unit] = max(units.get(unit, 0.0), size)
        reference = {h: units.get(u, 0.0) for h, u, *_ in quantities}
        for m, e in zip(curves, envelopes):
            row = [results.marked(m)] + [
                number(e[h], reference=reference[h]) for h, *_ in quantities
            ]
            if limits:
                row.append(m.get("status", ""))
            rows.append(row)
        lines += ["### Curve members", ""] + note + table(headings, rows)
        lines += [
            "Tens. and Comp.: the largest tension and compression; Disp.: the "
            "largest displacement; Normal and Mises: the largest normal and von "
            "Mises stress.",
            "",
        ]
    if surfaces:
        quantities = [q for q in MEMBER_QUANTITIES if q[4]]
        surfaces, note = _appendix_rows(results, surfaces, quantities, "surface")
        headings = ["Member"] + [f"{h} ({u})" for h, u, *_ in quantities]
        if limits:
            headings.append("Status")
        rows = []
        for m in surfaces:
            e = member_envelope(results, m)
            row = [results.marked(m)] + [number(e[h]) for h, *_ in quantities]
            if limits:
                row.append(m.get("status", ""))
            rows.append(row)
        lines += ["### Surface members", ""] + note + table(headings, rows)
        lines += [
            "The forces and moments per unit width over each surface member "
            "are in `results.json` (`surface_fields`) and are drawn by "
            "`ifc-analysis plot --field mx` and the like.",
            "",
        ]
    return lines


def _appendix_rows(
    results: Results,
    members: List[Dict[str, Any]],
    quantities: Sequence[Tuple[str, str, Tuple[str, ...], float, bool]],
    kind: str,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The members of a kind Appendix A lists, and a note when not all: past
    ``APPENDIX_ROWS``, those among the ``APPENDIX_TOP`` largest of any
    quantity, in file order, so that the table is pages, not tens of them."""
    if len(members) <= APPENDIX_ROWS:
        return members, []
    envelopes = [member_envelope(results, m) for m in members]
    units: Dict[str, float] = {}
    for e in envelopes:
        for unit, size in _by_unit(e).items():
            units[unit] = max(units.get(unit, 0.0), size)
    keep = set()
    for heading, unit, *_ in quantities:
        # A value that prints 0 beside the largest of its unit is not large
        ranked = sorted(
            (
                i
                for i, e in enumerate(envelopes)
                if e[heading] is not None
                and number(e[heading], reference=units.get(unit, 0.0)) != "0"
            ),
            key=lambda i: -abs(envelopes[i][heading]),
        )
        keep.update(ranked[:APPENDIX_TOP])
    listed = [m for i, m in enumerate(members) if i in keep]
    note = [
        f"{len(listed)} of the {len(members)} {kind} members: those among the "
        f"{APPENDIX_TOP} largest of any quantity below. Every one is in "
        "`tables/members.csv`.",
        "",
    ]
    return listed, note


def _buckling(results: Results) -> List[str]:
    buckling = results.data.get("buckling")
    if not buckling:
        return []
    lines = [
        "## Buckling",
        "",
        "Each set of loads by itself: the factor its loads have to be "
        "multiplied by for the model to buckle, lowest first. The governing set "
        "buckles first. A negative factor is a buckling with the loads "
        "reversed.",
        "",
    ]
    rows = []
    for s in buckling.get("load_sets") or []:
        positive = [m["factor"] for m in s.get("modes") or [] if m["factor"] > 0]
        rows.append(
            (
                s["name"],
                s.get("kind", "").replace("_", " "),
                number(min(positive)) if positive else "none positive",
                "**yes**" if s.get("governing") else "",
            )
        )
    lines += table(("Set of loads", "Kind", "Lowest factor", "Governing"), rows)
    modes = buckling.get("modes") or []
    if modes:
        lines += [
            f"### Modes of {escape(buckling.get('reference_load_case'))}",
            "",
        ]
        lines += table(
            ("Mode", "Factor"), ((m["mode"], number(m["factor"])) for m in modes)
        )
    return lines


def _modal(results: Results) -> List[str]:
    modal = results.data.get("modal")
    if not modal:
        return []
    mass = modal.get("mass_conversion") or {}
    source = modal.get("mass_source", "materials")
    lines = [
        "## Natural frequencies",
        "",
        f"Mass from the {source}"
        + (
            f": {number(mass['written_mass_kg'] / 1000.0)} t given to the solver"
            if mass.get("written_mass_kg") is not None
            else ""
        )
        + ". The effective mass of each mode along each global axis, as a "
        "share of the mass free to move that way, and the sum so far; a design "
        "code usually asks for 90% in each direction that matters.",
        "",
    ]
    total = modal.get("total_effective_mass_kg") or {}
    rows = []
    sums = {"x": 0.0, "y": 0.0, "z": 0.0}
    for m in modal.get("modes") or []:
        row = [
            str(m["mode"]) + (" (mechanism)" if m.get("mechanism") else ""),
            number(m.get("frequency_Hz")),
            number(m.get("period_s")),
        ]
        for axis in ("x", "y", "z"):
            share = None
            if total.get(axis):
                share = (m.get("effective_mass_kg") or {}).get(axis, 0.0) / total[axis]
                sums[axis] += share
            row.append(
                "n/c"
                if share is None
                else f"{100 * share:.1f}% ({100 * sums[axis]:.1f}%)"
            )
        rows.append(row)
    lines += table(("Mode", "Frequency (Hz)", "Period (s)", "x", "y", "z"), rows)
    loads = modal.get("load_masses") or []
    if loads:
        lines += ["Load cases taken as mass as well:", ""]
        lines += table(
            ("Load case", "Factor", "Mass (t)"),
            (
                (
                    m.get("load_case", ""),
                    number(m.get("factor")),
                    number((m.get("mass_kg") or 0.0) / 1000.0),
                )
                for m in loads
            ),
        )
    return lines


def _pictures(pictures: Sequence[Picture], why_none: Optional[str]) -> List[str]:
    lines = ["## Pictures", ""]
    if not pictures:
        lines += [
            f"No pictures: {escape(why_none or 'none were drawn')} (`W-REP-001`). "
            "`ifc-analysis report` draws them again where PyVista can render.",
            "",
        ]
        return lines
    for picture in pictures:
        lines += [f"![{escape(picture.caption)}]({picture.path})", ""]
    return lines


def _warnings(results: Results) -> List[str]:
    warnings = results.data.get("warnings") or []
    lines = ["## Warnings", ""]
    if not warnings:
        return lines + ["None.", ""]
    lines += [
        "What the analysis approximated or assumed, and anything else to check. "
        "What each code means and what to do: `docs/messages.md`.",
        "",
    ]
    for w in warnings:
        title = w.get("title") or (KINDS[w["code"]].title if w["code"] in KINDS else "")
        guids = w.get("ifc_guids") or []
        about = (
            f" ({len(guids)} {'entity' if len(guids) == 1 else 'entities'})"
            if guids
            else ""
        )
        lines.append(
            f"- **{w['code']}** {escape(title)}{about}: {escape(w.get('message', ''))}"
        )
    return lines + [""]


def _limits(results: Results) -> List[str]:
    lines = [
        "## Limits",
        "",
        "**What the results depend on.** The analysis is linear and first "
        "order: the deformations are small, the materials elastic, and the "
        "loads act on the structure as it was before it moved. Members are "
        "the analysis model's idealisation of the building, beams and columns "
        "as lines and slabs and walls as surfaces, joined as the file's "
        "connections say. Each part of the analysis is checked against hand "
        "calculations and other programs in the validation "
        "report of ifc_structural_mechanics (`docs/validation_report.md`), on "
        "every commit.",
        "",
        "**Not included:** second-order effects (P-delta), plasticity, "
        "cracking, creep, dynamic response to loads in time, and the design "
        "checks of any code (resistance of sections, connections, stability "
        "of members by code formula). The analysis does not find the "
        "lateral-torsional buckling of open sections (`results.json` has the "
        "elastic critical moment of doubly symmetric I members by formula, "
        "`lateral_torsional_buckling`).",
        "",
        "**The engineer must still check:** that the analysis model is the "
        "building (supports, joints, sections, materials, loads; the pictures "
        "help); the warnings above; that the load combinations are those the "
        "design code asks for; and the members against the code, with the "
        "forces and displacements above.",
        "",
    ]
    return lines


def report_text(
    results: Results,
    pictures: Sequence[Picture] = (),
    why_no_pictures: Optional[str] = None,
) -> str:
    """The Markdown of the report."""
    lines = front_matter() + _heading(results) + _summary(results)
    lines += _analysis(results) + _uncertainty(results)
    if results.analysis_type == "linear_static":
        lines += _loads(results) + _equilibrium(results) + _displacements(results)
        lines += _reactions(results) + _members(results)
    elif results.analysis_type == "linear_buckling":
        lines += _buckling(results)
    elif results.analysis_type == "modal":
        lines += _modal(results)
    lines += _pictures(pictures, why_no_pictures)
    lines += _warnings(results) + _limits(results)
    if results.analysis_type == "linear_static":
        lines += _member_appendix(results)
    return "\n".join(lines).rstrip() + "\n"
