"""JSON results exporter for ifc_structural_mechanics.

Consumes a ``StructuralModel`` (post-analysis, with node/element memberships
registered) and the ``parsed_results`` dict returned by ``ResultsParser``, and
writes a ``results.json`` file keyed to IFC GlobalIds.

The schema, what each value means and its changelog are in
``docs/results_schema.md``, and as a JSON Schema in ``results_schema.json``
beside this module (``results_schema()``). Bump
``ResultsExporter.SCHEMA_VERSION`` and add a line to the changelog there
whenever what is written changes, and change the JSON Schema with it: every
file the tests write is validated against it. ``run`` and ``warnings`` are
added by ``api.structural_analysis.analyze_ifc()``.
"""

import json
import logging
import math
import re
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from ..analysis.boundary_condition_handling import (
    combination_conversion,
    load_conversion,
    mass_conversion,
    released_rotation_axes,
    self_weight_conversion,
    support_displacement_values,
)
from ..analysis.buckling_loads import ALL_LOADS, BucklingLoadSet, governing_set
from ..analysis.lateral_torsional import critical_moment, moment_factor
from ..analysis.plausibility import BALANCE_LIMIT, BALANCE_NOISE_N
from ..analysis.second_order import member_axes
from ..analysis.section_forces import _stations
from ..analysis.superposition import (
    NodeField,
    combine_node_fields,
    combine_results,
    magnitudes,
)
from ..domain.structural_member import MEMBRANE_THINNING
from ..utils.error_handling import ResultProcessingError
from . import envelopes
from .surface_fields import DISPLACEMENT_KEYS, FORCE_KEYS, SurfaceMesh, rounded

logger = logging.getLogger(__name__)

# A JSON list of numbers (or null) as json.dumps indents it
_NUMBER_LIST = re.compile(
    r"\[\s*((?:-?[\d.eE+-]+|null|NaN|-?Infinity)(?:,\s*(?:-?[\d.eE+-]+|null|NaN|-?Infinity))*)\s*\]"
)


def results_schema() -> Dict[str, Any]:
    """The JSON Schema (draft 2020-12) of the ``results.json`` this version writes.

    It describes exactly ``ResultsExporter.SCHEMA_VERSION``: a key it does
    not know is an error, so validate a file with the schema of its own
    ``schema_version``. A reader of 1.x ignores keys it does not know.
    """
    from importlib.resources import files

    text = files(__package__).joinpath("results_schema.json").read_text("utf-8")
    return json.loads(text)


def combination_factors(
    model: Any, combinations: Optional[Sequence[Any]] = None
) -> List[Tuple[str, str, Dict[str, float]]]:
    """``(name, GlobalId, {load case name: factor})`` of each combination.

    A second combination of one name has its GlobalId added to it.
    """
    listed: List[Tuple[str, str, Dict[str, float]]] = []
    names: set = set()
    for combination in (
        model.load_combinations if combinations is None else combinations
    ):
        name = combination.name
        if name in names:
            name = f"{name} ({combination.id})"
        names.add(name)
        factors: Dict[str, float] = {}
        for group_id, factor in combination.load_groups.items():
            group = model.get_load_group(group_id)
            case = group.name if group is not None else group_id
            factors[case] = factors.get(case, 0.0) + float(factor)
        listed.append((name, combination.id, factors))
    return listed


class ResultsExporter:
    """Export post-analysis results to a GlobalId-keyed JSON file.

    Args:
        domain_model: The ``StructuralModel`` after analysis, with
            ``node_to_member`` and ``analysis_element_to_member`` populated.
        parsed_results: Dict returned by ``ResultsParser.parse_results()``.
            Expected keys: ``"displacement"``, ``"stress"``, ``"reaction"``.
        limits: Optional dict of pass/fail thresholds, e.g.
            ``{"max_von_mises_Pa": 250e6, "max_displacement_m": 0.02}``.
        element_nodes: Node IDs of each element in the result file, from
            ``ResultsParser.element_nodes``. Without it results are attributed
            through the mesh nodes alone, which misses expanded elements.
        load_combinations: The ``LoadCombination`` objects to give results
            for, by adding up their load cases. Only for a linear analysis
            with a step per load case.
        analysis_type: ``"linear_static"``, ``"linear_buckling"`` or
            ``"modal"``.
        node_coordinates: Node positions from the result file
            (``ResultsParser.node_coordinates``), for the deflected shapes of
            curve members; without them there are none.
        second_order: The load combinations analysed to second order
            (``analysis/second_order.py``), by name: ``{"ifc_guid",
            "record", "results"}``, ``results`` the ``build()`` of the
            exporter of its own run, None when it did not converge. They
            are its results, in place of the sum of its load cases'.
        slack_members: ``slack_members`` of the results
            (``analysis/slack_members.py``), when some are slack.
        slack_results: ``{name: results}`` of each load combination with
            slack members (``combined()``), in place of the sum of its load
            cases'.
        earthquakes: The load cases that are an earthquake, combined over
            their modes (``analysis/response_spectrum.py``). A load
            combination with one has two results, with it added and taken
            off.
    """

    SCHEMA_VERSION = "1.42"

    # A mode below this frequency (a period of 100 s) is a movement the
    # structure does not resist: no building sways that slowly, and a
    # mechanism comes out of the solver at a ten-thousandth of a hertz or
    # with a negative eigenvalue (measured)
    MECHANISM_FREQUENCY_HZ = 0.01

    def __init__(
        self,
        domain_model,
        parsed_results: Dict[str, List],
        limits: Optional[Dict[str, float]] = None,
        element_nodes: Optional[Dict[int, List[int]]] = None,
        load_combinations: Optional[List] = None,
        analysis_type: str = "linear_static",
        node_coordinates: Optional[Dict[int, List[float]]] = None,
        second_order: Optional[Dict[str, Dict[str, Any]]] = None,
        slack_members: Optional[Dict[str, Any]] = None,
        slack_results: Optional[Dict[str, Dict[str, Any]]] = None,
        earthquakes: Optional[Any] = None,
        node_fields: Optional[Dict[str, Dict[str, NodeField]]] = None,
    ):
        self.model = domain_model
        self.second_order = dict(second_order or {})
        self.slack_members = slack_members
        self.slack_results = dict(slack_results or {})
        self.earthquakes = earthquakes
        # Combinations whose results are not the sum of their load cases':
        # name -> results, None when a run found none
        self._own_results: Dict[str, Optional[Dict[str, Any]]] = {
            **{name: run["results"] for name, run in self.second_order.items()},
            **self.slack_results,
        }
        self.node_coordinates = node_coordinates or {}
        self.analysis_type = analysis_type
        self.parsed_results = parsed_results
        self.limits = limits or {}
        self.element_nodes = element_nodes or {}
        self._elements_at_node: Optional[Dict[int, List[int]]] = None
        self.load_combinations = list(load_combinations or [])
        # What each solver step put on the structure, in step order
        self._support_node_loads = getattr(domain_model, "support_node_loads", None)
        self._applied_load_totals = getattr(domain_model, "applied_load_totals", None)
        self._applied_load_moments = getattr(domain_model, "applied_load_moments", None)
        # {kind: {case: NodeField}} of "displacement" and "stress" (_field)
        self._fields: Dict[str, Dict[str, NodeField]] = dict(node_fields or {})
        # Given, not read from parsed_results, in a combination's exporter
        self._fields_given = node_fields is not None
        # The rows of each member's nodes in a NodeField, by its row_of
        self._rows_cache: Dict[Tuple[int, str], np.ndarray] = {}
        self._link_node_cache: Optional[set] = None
        self._mesh_nodes: Optional[Dict[str, set]] = None
        self._translations: Dict[str, Dict[int, List[Tuple[str, List[float]]]]] = {}
        self._section_force_records: Optional[Dict[int, List[Dict]]] = None
        self._any_end_corrections: Optional[bool] = None
        self._member_record_cache: Dict[frozenset, Dict[str, List[Dict]]] = {}
        self._surface_meshes: Dict[str, Optional[SurfaceMesh]] = {}
        # On for the exporter of one load combination, which gives only what
        # is not linear in the load (_add_one_combination)
        self._for_a_combination = False
        # and with the fields that are linear in the load as well, for one
        # that is not the sum of its load cases (combined())
        self._with_shapes = False
        self._by_case_cache: Dict[str, Dict[str, Dict[int, List[float]]]] = {}
        self._indexed_cache: Dict[str, List[Tuple[int, str, Any, List[float]]]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @staticmethod
    def write(data: Dict[str, Any], output_path: str) -> None:
        """Write a results dict to *output_path* as JSON.

        Indented, but a list of numbers on one line: the diagrams, shapes
        and fields are long lists, and a number on a line of its own took
        23 bytes.
        """
        text = _NUMBER_LIST.sub(
            lambda found: "[" + re.sub(r"\s+", " ", found.group(1)) + "]",
            json.dumps(data, indent=2),
        )
        with open(output_path, "w") as fh:
            fh.write(text)
        logger.info(f"Wrote results JSON: {output_path}")

    def build(self) -> Dict[str, Any]:
        """The results as the dict that ``write()`` writes."""
        load_cases = self._load_case_names()
        supports = self._supports()
        data = {
            "schema_version": self.SCHEMA_VERSION,
            "units": {
                "length": "m",
                "force": "N",
                "moment": "N*m",
                "stress": "Pa",
                "displacement": "m",
                "frequency": "Hz",
                "mass": "kg",
            },
            "model": {
                "id": self.model.id,
                "name": self.model.name or "",
            },
            "analysis_type": self.analysis_type,
            "limits": dict(self.limits),
            "load_cases": load_cases,
            "members": [self._member_entry(m) for m in self.model.members],
            "global_displacements": self._global_displacements(),
            "global_reactions": self._global_reactions(supports),
            "supports": supports,
        }
        if self.analysis_type == "linear_buckling":
            data["buckling"] = self._buckling(load_cases)
            self._scale_buckling_shapes(data["members"])
        if self.analysis_type == "modal":
            data["modal"] = self._modal()
        self._add_load_combinations(data)
        data["load_case_ifc_guids"] = self._load_case_guids(load_cases)
        coefficients = self._load_case_coefficients(load_cases)
        if coefficients:
            data["load_case_coefficients"] = coefficients
        data["ifc_result_group"] = {
            "theory_type": self._IFC_THEORY.get(self.analysis_type, "NOTDEFINED"),
            # A load case with slack members cannot be added to others
            "is_linear": (self.slack_members or {}).get("of") != "load_case",
        }
        if self.second_order:
            data["second_order"] = [
                {
                    "name": name,
                    "ifc_guid": run["ifc_guid"],
                    "converged": run["results"] is not None,
                    **run["record"],
                }
                for name, run in self.second_order.items()
            ]
        if self.slack_members:
            data["slack_members"] = self.slack_members
        if self.earthquakes is not None:
            self._add_earthquakes(data)
        if not self._for_a_combination or self._with_shapes:
            connections = self._connections(data)
            if connections:
                data["connections"] = connections
            self._own_connections(data)
        return data

    def _own_connections(self, data: Dict[str, Any]) -> None:
        """How the connections move in each combination analysed to second
        order or with slack members: as its own results have it, not its load
        cases' added up."""
        for name, results in self._own_results.items():
            own = {
                entry["id"]: entry.get("by_load_case", {}).get(name)
                for entry in (results or {}).get("connections", [])
            }
            for entry in data.get("connections", []):
                moved = own.get(entry["id"])
                if moved is not None:
                    entry.setdefault("by_load_combination", {})[name] = moved
                elif name in entry.get("by_load_combination", {}):
                    del entry["by_load_combination"][name]

    # IfcAnalysisTheoryTypeEnum of the results. A buckling analysis's results
    # are the displacements under its reference loads, which are first order;
    # its factors are not results of a load group. A modal analysis has none.
    _IFC_THEORY = {
        "linear_static": "FIRST_ORDER_THEORY",
        "linear_buckling": "FIRST_ORDER_THEORY",
    }

    def _load_case_guids(self, load_cases: List[str]) -> Dict[str, Optional[str]]:
        """The GlobalId of the ``IfcStructuralLoadCase`` of each load case.

        None for one the analysis made itself (``Gravity``, the reference
        loads of a buckling analysis). In a buckling analysis a set of
        results may be a combination's, and has its GlobalId.
        """
        groups = {
            group.name: group.id
            for group in getattr(self.model, "load_groups", [])
            if getattr(group, "is_load_case", False)
        }
        # Those of a buckling analysis are under its sets of loads, which
        # may be combinations
        if self.analysis_type == "linear_buckling":
            for load_set in getattr(self.model, "buckling_load_sets", None) or []:
                groups[load_set.name] = load_set.ifc_guid
        return {case: groups.get(case) for case in load_cases}

    def _load_case_coefficients(self, load_cases: List[str]) -> Dict[str, float]:
        """The Coefficient of each load case that has one other than 1.

        Its results are those of its loads times it (r37). Empty when no
        load case of the results has one.
        """
        coefficients = {
            group.name: float(getattr(group, "coefficient", 1.0))
            for group in getattr(self.model, "load_groups", [])
            if getattr(group, "is_load_case", False)
        }
        return {
            case: coefficients[case]
            for case in load_cases
            if coefficients.get(case, 1.0) != 1.0
        }

    def _connections(self, data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """How each point connection moves, per load case and combination.

        Taken from the deflected shapes of the curve members joined there:
        the point of each member's axis nearest the connection, carried out
        to the connection as a rigid body (a member that stops short of its
        joint is joined to it by a stiff link). The translation is the mean
        over those members; the rotation that of the members not released
        there or held by a spring (``3ic``), absent where every member is
        (a pin has no one rotation). A
        connection with no curve member that has a deflected shape is left
        out. A combination's are its cases' times their factors, as the
        movement is linear in the load; a rotation only where each of its
        cases has one.
        """
        shapes_of = {
            member.id: (member, entry)
            for member, entry in zip(self.model.members, data["members"])
            if entry.get("deflected_shapes")
        }
        listed = []
        for conn in self.model.connections:
            if getattr(conn, "edge", None) is not None:
                continue
            if getattr(conn, "face", None) is not None:
                continue
            try:
                point = np.array([float(v) for v in conn.position])
            except (TypeError, ValueError):
                continue
            joined = [
                shapes_of[m] for m in (conn.connected_members or []) if m in shapes_of
            ]
            if not joined:
                continue
            entry: Dict[str, Any] = {
                "ifc_guid": getattr(conn, "ifc_guid", None),
                "id": conn.id,
                "position_m": [float(v) for v in point],
            }
            cases = sorted({c for _, e in joined for c in e["deflected_shapes"]})
            values = {}
            for case in cases:
                moved = self._connection_movement(conn, point, joined, case)
                if moved is not None:
                    values[case] = moved
            if not values:
                continue
            entry["by_load_case"] = values
            combined = {}
            for combination in data.get("load_combinations", []):
                parts = [
                    (factor, values[case])
                    for case, factor in combination["factors"].items()
                    if case in values
                ]
                if not parts:
                    continue
                moved = {
                    key: [float(sum(f * v[key][i] for f, v in parts)) for i in range(3)]
                    for key in ("translation_m", "rotation_rad")
                    if all(key in v for _, v in parts)
                }
                combined[combination["name"]] = moved
            if combined:
                entry["by_load_combination"] = combined
            listed.append(entry)
        return listed

    @staticmethod
    def _connection_movement(
        conn, point: np.ndarray, joined: list, case: str
    ) -> Optional[Dict[str, List[float]]]:
        """The translation and rotation of a connection in one case."""
        translations, rotations = [], []
        for member, entry in joined:
            shape = entry["deflected_shapes"].get(case)
            geometry = getattr(member, "geometry", None)
            if not shape or not isinstance(geometry, (list, tuple)):
                continue
            start = np.array(geometry[0], dtype=float)
            along = np.array(geometry[-1], dtype=float) - start
            along /= np.linalg.norm(along)
            places = [start + d * along for d in shape["distance_m"]]
            i = int(np.argmin([np.linalg.norm(point - p) for p in places]))
            u = np.array([shape[k][i] for k in ("ux_m", "uy_m", "uz_m")])
            if "rx_rad" in shape:
                turn = np.array([shape[k][i] for k in ("rx_rad", "ry_rad", "rz_rad")])
                u = u + np.cross(turn, point - places[i])
                released = len(released_rotation_axes(conn, member.id))
                springs = getattr(conn, "rotational_stiffness_by_member", None) or {}
                # A member held by a spring turns by more than the joint does
                if not released and not springs.get(member.id):
                    rotations.append(turn)
            elif np.linalg.norm(point - places[i]) > 1e-6:
                continue  # no rotation to carry it out to the connection
            translations.append(u)
        if not translations:
            return None
        moved = {"translation_m": [float(v) for v in np.mean(translations, axis=0)]}
        if rotations:
            moved["rotation_rad"] = [float(v) for v in np.mean(rotations, axis=0)]
        return moved

    @staticmethod
    def _scale_buckling_shapes(members: List[Dict[str, Any]]) -> None:
        """Scale each buckling mode to a largest translation of one.

        CalculiX gives the shapes of a buckling analysis a scale of its own,
        which means nothing to a reader (measured: 5.6e-4 for the first mode
        of a column, 2.3e-5 for its tenth). Each mode is divided by its
        largest translation along any curve member or over any surface
        member, so that its shapes can be drawn and compared.
        """
        keys = ("mode_shapes", "surface_mode_shapes")
        largest: Dict[str, float] = defaultdict(float)
        for member in members:
            for key in keys:
                for mode, shape in member.get(key, {}).items():
                    for x, y, z in zip(shape["ux_m"], shape["uy_m"], shape["uz_m"]):
                        size = math.sqrt(x * x + y * y + z * z)
                        largest[mode] = max(largest[mode], size)
        for member in members:
            for key in keys:
                for mode, shape in member.get(key, {}).items():
                    if largest[mode] <= 0.0:
                        continue
                    for name, values in shape.items():
                        if name != "distance_m":
                            shape[name] = [v / largest[mode] for v in values]

    _TRANSLATIONS = ("x", "y", "z")
    _ROTATIONS = ("rx", "ry", "rz")

    def _modal(self) -> Dict[str, Any]:
        """Return the modes of a modal analysis, lowest frequency first.

        Effective masses about the rotations are moments of inertia about
        the global axes through the origin, as CalculiX gives them. The mass
        fraction is what the modes found add up to, over the total
        effective mass: the mass of every node free to move that way.
        """
        modal = self.parsed_results.get("modal") or {}
        if not modal.get("modes"):
            raise ResultProcessingError(
                "The modal analysis ran but the solver reported no modes.",
                code="E-RES-007",
            )

        def split(values) -> Tuple[Dict[str, float], Dict[str, float]]:
            values = [float(v) for v in values or ()]
            if len(values) != 6:
                return {}, {}
            return (
                dict(zip(self._TRANSLATIONS, values[:3])),
                dict(zip(self._ROTATIONS, values[3:])),
            )

        modes = []
        sums = np.zeros(6)
        for mode in modal["modes"]:
            frequency = float(mode["frequency"])
            mechanism = (
                float(mode["eigenvalue"]) <= 0.0
                or frequency < self.MECHANISM_FREQUENCY_HZ
            )
            entry: Dict[str, Any] = {
                "mode": int(mode["mode"]),
                "frequency_Hz": frequency,
                "period_s": None if mechanism else 1.0 / frequency,
                "angular_frequency_rad_s": float(mode["angular_frequency"]),
                "eigenvalue": float(mode["eigenvalue"]),
                "mechanism": mechanism,
            }
            factors = mode.get("participation")
            if factors:
                entry["participation_factors"] = {
                    name: float(v)
                    for name, v in zip(self._TRANSLATIONS + self._ROTATIONS, factors)
                }
            masses, inertias = split(mode.get("effective_mass"))
            if masses:
                entry["effective_mass_kg"] = masses
                entry["effective_mass_moment_kgm2"] = inertias
                sums += np.array(mode["effective_mass"], dtype=float)
            modes.append(entry)

        load_masses = getattr(self.model, "load_masses", None) or []
        result: Dict[str, Any] = {
            "mass_source": "materials and loads" if load_masses else "materials",
            "modes": modes,
        }
        if load_masses:
            result["load_masses"] = [
                {
                    "load_case": record.load_case,
                    "factor": record.factor,
                    "mass_kg": record.mass_kg,
                    "nodes": record.nodes,
                    **({"left_out": dict(record.left_out)} if record.left_out else {}),
                }
                for record in load_masses
            ]
        conversion = mass_conversion(self.model)
        if conversion is not None:
            result["mass_conversion"] = conversion
        totals = [float(v) for v in modal.get("total_effective_mass") or ()]
        if len(totals) == 6:
            masses, inertias = split(totals)
            result["total_effective_mass_kg"] = masses
            result["total_effective_mass_moment_kgm2"] = inertias
            result["mass_fraction"] = {
                name: (float(found / total) if total > 0 else None)
                for name, found, total in zip(
                    self._TRANSLATIONS + self._ROTATIONS, sums, totals
                )
            }
        return result

    def _buckling(self, load_cases: List[str]) -> Dict[str, Any]:
        """Return the buckling factors of each set of loads, lowest first.

        ``reference_load_case`` and ``modes`` are those of the governing set,
        the one that buckles first; the members' ``mode_shapes`` are its
        modes. ``load_sets`` has every set, in the order of its step.
        """
        steps = self.parsed_results.get("buckling") or []
        if not any(steps):
            raise ResultProcessingError(
                "The buckling analysis ran but the solver reported no "
                "buckling factors.",
                code="E-RES-005",
            )
        sets = list(getattr(self.model, "buckling_load_sets", None) or [])
        if not sets and len(steps) == 1:
            # One step whose loads were not recorded: every load at once
            sets = [BucklingLoadSet((load_cases or [ALL_LOADS])[0], "all_loads")]
        if len(sets) != len(steps):
            raise ResultProcessingError(
                f"The buckling analysis has {len(sets)} set(s) of loads and "
                f"CalculiX reported the factors of {len(steps)} step(s).",
                code="E-RES-008",
            )
        governing = governing_set(steps)
        governing = 0 if governing is None else governing
        listed = []
        for index, (load_set, step) in enumerate(zip(sets, steps)):
            entry: Dict[str, Any] = {
                "name": load_set.name,
                "kind": load_set.kind,
                "ifc_guid": load_set.ifc_guid,
            }
            if load_set.kind == "load_combination":
                entry["factors"] = dict(load_set.case_factors)
            entry["modes"] = self._buckling_modes(step)
            entry["governing"] = index == governing
            listed.append(entry)
        return {
            "reference_load_case": sets[governing].name,
            "modes": listed[governing]["modes"],
            "load_sets": listed,
        }

    @staticmethod
    def _buckling_modes(step: List[Tuple[int, float]]) -> List[Dict[str, Any]]:
        return [
            {"mode": int(mode), "factor": float(factor)}
            for mode, factor in sorted(step)
        ]

    # ------------------------------------------------------------------
    # Load combinations
    # ------------------------------------------------------------------

    def _add_load_combinations(self, data: Dict[str, Any]) -> None:
        """Add the results of each load combination to *data*.

        A combination's results are those of its load cases, each multiplied
        by its factor and added (``analysis/superposition.py``); everything
        that is not linear in the load is then worked out from the sums by
        this class, run on them as it is run on a load case. One combination
        is held at a time.
        """
        if not self.load_combinations:
            return
        solved = set(data["load_cases"])
        listed: List[Dict[str, Any]] = []
        solved_combinations: set = set()
        shaking = self.earthquakes.trees if self.earthquakes is not None else {}
        for combination, (name, _, factors) in zip(
            self.load_combinations,
            combination_factors(self.model, self.load_combinations),
        ):
            without_loads = [
                case for case in factors if case not in solved and case not in shaking
            ]
            entry: Dict[str, Any] = {
                "name": name,
                "ifc_guid": combination.id,
                "factors": factors,
                "purpose": getattr(combination, "purpose", None),
            }
            if without_loads:
                entry["cases_without_loads"] = without_loads
            active = {c: f for c, f in factors.items() if c in solved}
            shaken = {c: f for c, f in factors.items() if c in shaking and f}
            if shaken:
                for own_name, sign, own in self._shaken(name, active, shaken):
                    listed.append(
                        {
                            **entry,
                            "name": own_name,
                            "analysis": "response_spectrum",
                            "earthquake": sign,
                        }
                    )
                    self._own_results[own_name] = own
                    self._add_one_combination(data, own_name, active, None, own)
                    solved_combinations.add(own_name)
                continue
            listed.append(entry)
            if name in self._own_results:
                # Its own nonlinear run, not a sum (none when it did not
                # converge), or its load cases' with members slack
                entry["analysis"] = (
                    "second_order" if name in self.second_order else "slack_members"
                )
                own = self._own_results[name]
                if own is not None:
                    self._add_one_combination(data, name, active, combination, own)
                    solved_combinations.add(name)
            elif active:
                self._add_one_combination(data, name, active, combination)
                solved_combinations.add(name)
        data["load_combinations"] = listed
        purposes: Dict[str, List[str]] = defaultdict(list)
        for entry in listed:
            if entry["purpose"] is not None:
                purposes[entry["purpose"]].append(entry["name"])

        for member in data["members"]:
            by_combination = member.get("by_load_combination")
            if not by_combination:
                continue
            envelope, governing = self._member_envelope(by_combination)
            member["combination_envelope"] = envelope
            member["combination_governing"] = governing
            if self._status(envelope) == "fail":
                member["status"] = "fail"
            by_purpose: Dict[str, Any] = {}
            governing_by_purpose: Dict[str, Any] = {}
            for purpose, names in purposes.items():
                chosen = {n: by_combination[n] for n in names if n in by_combination}
                if chosen:
                    by_purpose[purpose], governing_by_purpose[purpose] = (
                        self._member_envelope(chosen)
                    )
            if by_purpose:
                member["purpose_envelopes"] = by_purpose
                member["purpose_governing"] = governing_by_purpose
        # A second-order combination's fields are those of its own run, and
        # one's with slack members those with them slack
        own_runs = {
            name: results["members"]
            for name, results in self._own_results.items()
            if results is not None
        }
        # The run's deflected shapes and surface fields, which the sum of
        # its load cases' is not (schema 1.36; ISM #4, the plot drew the sum)
        for name, run_members in own_runs.items():
            for member, own in zip(data["members"], run_members):
                for key in ("deflected_shapes", "surface_fields"):
                    value = own.get(key, {}).get(name)
                    if value is not None:
                        member.setdefault(f"{key}_by_combination", {})[name] = value
        self._add_location_envelopes(
            data, listed, purposes, solved_combinations, own_runs
        )

    def _shaken(
        self, name: str, others: Dict[str, float], shaken: Dict[str, float]
    ) -> List[Tuple[str, str, Dict[str, Any]]]:
        """The two results of a combination with an earthquake: ``(name,
        "+" or "-", results)``, in the form ``combined()`` gives.

        Args:
            name: The combination's name.
            others: Its other load cases with results, and their factors.
            shaken: Its earthquakes and their factors, whose sign means
                nothing.
        """
        from ..analysis import response_spectrum as spectrum

        found = self.earthquakes
        assert found is not None
        linear = spectrum.tree(self.combined(name, others), name) if others else None
        earthquake = spectrum.add_up([(f, found.trees[c]) for c, f in shaken.items()])
        fields: Dict[str, Optional[NodeField]] = {}
        for kind, by_case in (
            ("displacement", found.displacements),
            ("stress", found.stresses),
        ):
            fields[kind] = None
            if all(c in by_case for c in shaken):
                fields[kind] = spectrum.add_fields(
                    (
                        combine_node_fields(self._field(kind), others, name, kind)
                        if others
                        else None
                    ),
                    [(f, by_case[c]) for c, f in shaken.items()],
                )
        results = []
        for sign, factor in spectrum.SIGNS:
            own_name = spectrum.result_name(name, sign)
            whole = spectrum.with_earthquake(linear, earthquake, factor)
            results.append((own_name, sign, self._from_tree(own_name, whole, fields)))
        return results

    def _from_tree(
        self,
        name: str,
        whole: Dict[str, Any],
        fields: Dict[str, Optional[NodeField]],
    ) -> Dict[str, Any]:
        """The results of an earthquake, alone or in a combination, as an
        exporter's by load case, under *name*.

        The largest section forces along a member are those of its diagram,
        and the largest displacement and stress those of *fields*, where
        the tree has only a value they do not pass.
        """
        from ..analysis import response_spectrum as spectrum

        part = ResultsExporter(
            self.model, {}, element_nodes=self.element_nodes, limits=self.limits
        )
        part._fields = {
            kind: {name: field} if field is not None else {}
            for kind, field in fields.items()
        }
        part._fields_given = True
        part._link_node_cache = self._link_nodes()
        part._mesh_nodes = self._mesh_nodes
        members = []
        for member, numbers in zip(self.model.members, whole["members"]):
            entry = {
                key: {name: spectrum.untree(value)} for key, value in numbers.items()
            }
            values = entry.get("by_load_case", {}).get(name)
            if values is not None:
                diagram = entry.get("section_force_diagrams")
                if diagram:
                    values["section_forces"] = self._member_section_forces(
                        set(), diagram
                    )[name]
                nodes = self._member_result_nodes(
                    member.id, set(getattr(member, "analysis_element_ids", []))
                )
                moved = part._member_max("displacement", member.id, nodes)
                if name in moved:
                    values["max_displacement_m"] = moved[name]
                stressed = part._member_stresses(member.id, nodes).get(name, {})
                if "max_von_mises_Pa" in values:  # none for a section's rectangle
                    values.update(stressed)
            members.append(entry)
        return {
            "members": members,
            "supports": [
                {
                    key: (
                        value
                        if isinstance(value, str)
                        else {name: spectrum.untree(value)}
                    )
                    for key, value in numbers.items()
                }
                for numbers in whole["supports"]
            ],
            "connections": [
                {
                    "id": numbers["id"],
                    "by_load_case": {name: spectrum.untree(numbers["by_load_case"])},
                }
                for numbers in whole["connections"]
                if "by_load_case" in numbers
            ],
            "global_reactions": {
                "by_load_case": {name: spectrum.untree(whole["global_reactions"])}
            },
            "global_displacements": part._global_displacements(),
        }

    def _add_earthquakes(self, data: Dict[str, Any]) -> None:
        """Add how each earthquake was worked out and its own results, by the
        name of its load case (schema 1.41)."""
        found = self.earthquakes
        assert found is not None
        record = dict(found.record)
        record["load_cases"] = [dict(case) for case in record["load_cases"]]
        for case in record["load_cases"]:
            name = case["name"]
            own = self._from_tree(
                name,
                found.trees[name],
                {
                    "displacement": found.displacements[name],
                    "stress": found.stresses.get(name),
                },
            )
            case["global_displacements"] = own["global_displacements"].get(
                "by_load_case", {}
            )[name]
            case["global_reactions"] = own["global_reactions"]["by_load_case"][name]
            for entry, results in zip(data["members"], own["members"]):
                values = {
                    key: results[part][name]
                    for key, part in (
                        ("envelope", "by_load_case"),
                        ("section_force_diagram", "section_force_diagrams"),
                        ("deflected_shape", "deflected_shapes"),
                        ("surface_field", "surface_fields"),
                    )
                    if part in results
                }
                entry.setdefault("by_response_spectrum", {})[name] = values
            for entry, results in zip(data["supports"], own["supports"]):
                for key, part in (
                    ("by_response_spectrum", "by_load_case"),
                    ("by_response_spectrum_in_axes", "by_load_case_in_axes"),
                ):
                    if part in results:
                        entry.setdefault(key, {})[name] = results[part][name]
        data["response_spectrum"] = record

    @staticmethod
    def _add_location_envelopes(
        data: Dict[str, Any],
        listed: List[Dict[str, Any]],
        purposes: Dict[str, List[str]],
        solved_combinations: set,
        own_runs: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    ) -> None:
        """Envelopes point by point (schema 1.30): over every combination
        and over those of each Purpose, at each station of a curve member,
        each point of a surface member's mesh and for each support's
        reactions, with the index in ``load_combinations`` of the
        combination each value is from (``export/envelopes.py``).
        """
        index = {entry["name"]: i for i, entry in enumerate(listed)}
        groups: Dict[str, List[str]] = {
            "all": [e["name"] for e in listed if e["name"] in solved_combinations]
        }
        groups.update(
            {
                f"purpose:{p}": [n for n in names if n in solved_combinations]
                for p, names in purposes.items()
            }
        )

        def arrange(made: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
            arranged: Dict[str, Any] = {}
            for group, values in made.items():
                if not values:
                    continue
                if group == "all":
                    arranged["all"] = values
                else:
                    arranged.setdefault("by_purpose", {})[group[8:]] = values
            return arranged

        surface_keys = DISPLACEMENT_KEYS + FORCE_KEYS
        solved = set(data["load_cases"])
        own_runs = own_runs or {}
        for position, member in enumerate(data["members"]):
            diagrams = member.get("section_force_diagrams_by_combination", {})
            made: Dict[str, Dict[str, Any]] = {}
            for group, names in groups.items():
                values: Dict[str, Any] = {}
                chosen = {index[n]: diagrams[n] for n in names if n in diagrams}
                envelope = envelopes.diagram_envelope(chosen)
                if envelope is not None:
                    values["section_forces"] = envelope
                for key, by_case, keys in (
                    ("deflected_shapes", "deflected_shapes", envelopes.SHAPE_KEYS),
                    ("surface_fields", "surface_fields", surface_keys),
                ):
                    cases = member.get(by_case)
                    if not cases:
                        continue
                    combined = {}
                    for name in names:
                        factors = {
                            case: factor
                            for case, factor in listed[index[name]]["factors"].items()
                            if case in solved
                        }
                        if name in own_runs:
                            fields = envelopes.combined_fields(
                                own_runs[name][position].get(by_case, {}),
                                {name: 1.0},
                                keys,
                            )
                        else:
                            fields = envelopes.combined_fields(cases, factors, keys)
                        if fields is None:
                            # A case without them: no envelope rather than
                            # one that leaves a combination out
                            combined = {}
                            break
                        combined[index[name]] = fields
                    envelope = envelopes.field_envelope(combined, keys)
                    if envelope is not None:
                        if key == "deflected_shapes":
                            first = next(iter(cases.values()))
                            envelope = {"distance_m": first["distance_m"], **envelope}
                        values[key] = envelope
                made[group] = values
            arranged = arrange(made)
            if arranged:
                member["location_envelopes"] = arranged

        for support in data["supports"]:
            made = {}
            for group, names in groups.items():
                values = {}
                for key, target in (
                    ("by_load_combination", "reactions"),
                    ("by_load_combination_in_axes", "reactions_in_axes"),
                ):
                    given = support.get(key, {})
                    chosen = {index[n]: given[n] for n in names if n in given}
                    if chosen:
                        values[target] = envelopes.value_envelope(chosen)
                made[group] = values
            arranged = arrange(made)
            if arranged:
                support["location_envelopes"] = arranged

    @classmethod
    def _member_envelope(
        cls, by_combination: Dict[str, Dict[str, Any]]
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """The envelope of a member's results over some combinations, and the
        combination each of its values is from (the first, where two give it).
        """
        envelope, governing = cls._governed_envelope(
            {
                name: {k: v for k, v in d.items() if isinstance(v, float)}
                for name, d in by_combination.items()
            }
        )
        forces = {
            name: d["section_forces"]
            for name, d in by_combination.items()
            if "section_forces" in d
        }
        if forces:
            envelope["section_forces"], governing["section_forces"] = (
                cls._governed_envelope(forces)
            )
        return envelope, governing

    @staticmethod
    def _governed_envelope(
        by_name: Dict[str, Dict[str, float]],
    ) -> Tuple[Dict[str, float], Dict[str, str]]:
        """The largest of each value over *by_name*, and whose it is."""
        envelope: Dict[str, float] = {}
        governing: Dict[str, str] = {}
        for name, values in by_name.items():
            for key, value in values.items():
                if key not in envelope or value > envelope[key]:
                    envelope[key] = value
                    governing[key] = name
        return envelope, governing

    def _add_one_combination(
        self,
        data: Dict[str, Any],
        name: str,
        factors: Dict[str, float],
        combination: Any = None,
        result: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Put a combination's results into *data*: the sum of its load
        cases', or *result*, the results of its own run, which has them
        under its name as a load case."""
        if result is None:
            result = self._combined(name, factors)
        self._put_combination(data, name, factors, combination, result)

    def combined(self, name: str, factors: Dict[str, float]) -> Dict[str, Any]:
        """The results of a sum of steps under *name*, with the shapes and
        fields a combination leaves to its load cases."""
        return self._combined(name, factors, with_shapes=True)

    def _combined(
        self, name: str, factors: Dict[str, float], with_shapes: bool = False
    ) -> Dict[str, Any]:
        """The results of a combination as the sum of its load cases'."""
        combined, node_loads, load_totals, load_moments = combine_results(
            self.parsed_results,
            factors,
            name,
            self._support_node_loads,
            self._applied_load_totals,
            self._applied_load_moments,
            node_results=False,
        )
        fields: Dict[str, Dict[str, NodeField]] = {}
        for kind in ("displacement", "stress"):
            field = combine_node_fields(self._field(kind), factors, name, kind)
            fields[kind] = {name: field} if field is not None else {}
        part = ResultsExporter(
            self.model,
            combined,
            limits=self.limits,
            element_nodes=self.element_nodes,
            node_coordinates=self.node_coordinates,
        )
        part._support_node_loads = node_loads
        part._applied_load_totals = load_totals
        part._applied_load_moments = load_moments
        part._mesh_nodes = self._mesh_nodes
        part._surface_meshes = self._surface_meshes
        part._fields = fields
        part._fields_given = True
        part._rows_cache = self._rows_cache
        part._link_node_cache = self._link_nodes()
        part._for_a_combination = True
        part._with_shapes = with_shapes
        return part.build()

    def _put_combination(
        self,
        data: Dict[str, Any],
        name: str,
        factors: Dict[str, float],
        combination: Any,
        result: Dict[str, Any],
    ) -> None:
        for member, combined_member in zip(data["members"], result["members"]):
            values = combined_member.get("by_load_case", {}).get(name)
            if values is not None:
                member.setdefault("by_load_combination", {})[name] = values
            # Deflected shapes and surface fields are not given for
            # combinations: they are linear in the load, and building_02's
            # 16 combinations made them 13.5 and 12.5 MB more. A diagram is
            # not: its jumps are found again in the sum
            diagram = combined_member.get("section_force_diagrams", {}).get(name)
            if diagram is not None:
                member.setdefault("section_force_diagrams_by_combination", {})[
                    name
                ] = diagram

        for block in ("global_displacements", "global_reactions"):
            values = result.get(block, {}).get("by_load_case", {}).get(name)
            if values is not None:
                data[block].setdefault("by_load_combination", {})[name] = values
        # Its load as added up against the file's, factors read again (hhi)
        reactions = data["global_reactions"].get("by_load_combination", {}).get(name)
        if reactions is not None and combination is not None:
            case_names = {
                group.id: group.name for group in getattr(self.model, "load_groups", [])
            }
            reactions.update(
                combination_conversion(self.model, combination, case_names)
            )

        for support, combined_support in zip(data["supports"], result["supports"]):
            moved = support.get("prescribed_displacements")
            if moved:
                vector = np.zeros(6)
                for case, factor in factors.items():
                    values = moved["by_load_case"].get(case)
                    if values is not None:
                        vector += factor * np.array(
                            values["translation_m"] + values["rotation_rad"]
                        )
                if np.any(vector):
                    moved.setdefault("by_load_combination", {})[name] = (
                        self._displacement_values(vector)
                    )
            for key in ("by_load_case", "by_load_case_in_axes"):
                values = combined_support.get(key, {}).get(name)
                if values is not None:
                    target = key.replace("load_case", "load_combination")
                    support.setdefault(target, {})[name] = values
            # A reaction the solver got wrong in a load case is wrong in the
            # combination; one it only gets wrong added up is as unusable
            if combined_support["forces"] != "solver" and support["forces"] == "solver":
                support["forces"] = combined_support["forces"]
            if combined_support["moments"] != support["moments"] == "solver":
                support["moments"] = combined_support["moments"]

    def axial_forces(self, members: Sequence[Any]) -> Dict[str, Dict[str, np.ndarray]]:
        """``{member id: {load case: axial force}}`` at the cross-sections of
        each of *members* that has section forces, tension positive (N)."""
        found: Dict[str, Dict[str, np.ndarray]] = {}
        for member in members:
            records = self._member_records(
                set(getattr(member, "analysis_element_ids", [])), member
            )
            by_case = {
                case: np.array([float(r.get("N", 0.0)) for r in listed])
                for case, listed in records.items()
                if listed
            }
            if by_case:
                found[member.id] = by_case
        return found

    def append_steps(self, model: Any) -> None:
        """Take the loads of another run's steps after this one's own, whose
        results follow them in ``parsed_results``."""
        for name in (
            "support_node_loads",
            "applied_load_totals",
            "applied_load_moments",
        ):
            own, more = getattr(self, f"_{name}"), getattr(model, name, None)
            if isinstance(own, list) and isinstance(more, list):
                setattr(self, f"_{name}", [*own, *more])

    # ------------------------------------------------------------------
    # Load case helpers
    # ------------------------------------------------------------------

    def _load_case_names(self) -> List[str]:
        """Return ordered unique load case names from displacement results."""
        if self._fields_given:
            return list(self._fields["displacement"])
        seen: set = set()
        names: List[str] = []
        for r in self.parsed_results.get("displacement", []):
            lc = r.metadata.get("load_case", "")
            if lc and lc not in seen:
                names.append(lc)
                seen.add(lc)
        return names

    # ------------------------------------------------------------------
    # Per-member entry
    # ------------------------------------------------------------------

    def _member_entry(self, member) -> Dict[str, Any]:
        member_id = member.id
        elem_ids: set = set(getattr(member, "analysis_element_ids", []))
        node_ids = self._member_result_nodes(member_id, elem_ids)

        # A member analysed as an equivalent rectangle has that rectangle's
        # stresses in the result file, not its own.
        equivalent = member_id in (
            getattr(self.model, "equivalent_section_members", None) or ()
        )
        disp_by_lc = self._member_displacements(member_id, node_ids)
        stress_by_lc = {} if equivalent else self._member_stresses(member_id, node_ids)
        diagrams = self._member_diagrams(elem_ids, member)
        sf_by_lc = self._member_section_forces(elem_ids, diagrams)
        util_by_lc = self._member_utilisation(elem_ids, member)
        ltb_by_lc = self._lateral_torsional_buckling(member, diagrams)

        # Merge into per-load-case dict
        all_lcs = set(disp_by_lc) | set(stress_by_lc) | set(sf_by_lc)
        by_load_case: Dict[str, Any] = {}
        for lc in sorted(all_lcs):
            entry: Dict[str, Any] = {}
            if lc in disp_by_lc:
                entry.update(disp_by_lc[lc])
            if lc in stress_by_lc:
                entry.update(stress_by_lc[lc])
            if lc in sf_by_lc:
                entry["section_forces"] = sf_by_lc[lc]
            if lc in util_by_lc:
                entry.update(util_by_lc[lc])
            if lc in ltb_by_lc:
                entry["lateral_torsional_buckling"] = ltb_by_lc[lc]
            by_load_case[lc] = entry

        # Envelope across all load cases
        envelope = self._envelope(
            {
                lc: {k: v for k, v in d.items() if isinstance(v, float)}
                for lc, d in by_load_case.items()
            }
        )

        if sf_by_lc:
            envelope["section_forces"] = self._envelope(sf_by_lc)

        status = self._status(envelope)

        result: Dict[str, Any] = {
            "ifc_guid": getattr(member, "ifc_guid", None),
            "id": member_id,
            "type": getattr(member, "entity_type", "unknown"),
            "status": status,
        }
        if equivalent:
            result["section_model"] = "equivalent_rectangle"
        elif getattr(member, "membrane", False) is True:
            result["section_model"] = "membrane"
        tied_to = getattr(member, "tied_to_surface_members", None)
        if tied_to:
            result["tied_to_surface_members"] = list(tied_to)
        if envelope:
            result["envelope"] = envelope
        if by_load_case:
            result["by_load_case"] = by_load_case
        if diagrams:
            axes = self._member_axes(member, elem_ids)
            if axes:
                result["section_axes"] = axes
            result["section_force_diagrams"] = diagrams
        if self._for_a_combination and not self._with_shapes:
            return result
        shapes = self._member_deflections(member, elem_ids)
        if shapes:
            result["deflected_shapes"] = shapes
        modes = self._member_deflections(member, elem_ids, kind="mode_shapes")
        if modes:
            result["mode_shapes"] = modes
        if getattr(member, "entity_type", None) == "surface":
            result.update(self._surface_entry(member))
        return result

    def _surface_mesh(self, member) -> Optional[SurfaceMesh]:
        """A surface member's mesh with its solid nodes placed, built once."""
        if member.id not in self._surface_meshes:
            shells = getattr(self.model, "shell_elements", None) or {}
            elements = {
                elem: nodes
                for elem, (owner, nodes) in shells.items()
                if owner == member.id
            }
            mesh = None
            if elements and self.node_coordinates:
                mesh = SurfaceMesh(
                    elements,
                    self.model.shell_node_positions,
                    self.element_nodes,
                    self.node_coordinates,
                    getattr(member, "normal", None),
                )
                if mesh.axes is None or not len(mesh.solid):
                    mesh = None
            self._surface_meshes[member.id] = mesh
        return self._surface_meshes[member.id]

    _STRESS_COMPONENTS = ("sxx", "syy", "szz", "sxy", "syz", "sxz")

    def _indexed(self, kind: str) -> List[Tuple[int, str, Any, List[float]]]:
        """``(node, case, result, values)`` of each result of a kind with a
        node number, read once for the indices below, which share ``values``
        and must not change them: the translations of ``"displacement"`` or
        ``"mode_shapes"``, or the six stress components of ``"stress"``."""
        if kind not in self._indexed_cache:
            rows = []
            for r in self.parsed_results.get(kind, []):
                try:
                    node = int(r.reference_element)
                except (TypeError, ValueError):
                    continue
                if kind == "stress":
                    values = [r.values.get(c, 0.0) for c in self._STRESS_COMPONENTS]
                else:
                    values = r.get_translations()
                case = r.metadata.get("load_case", "_combined")
                rows.append((node, case, r, values))
            self._indexed_cache[kind] = rows
        return self._indexed_cache[kind]

    def _by_case(self, kind: str) -> Dict[str, Dict[int, List[float]]]:
        """``{case: {node: values}}``: translations of ``"displacement"`` or
        ``"mode_shapes"``, or the six stress components of ``"stress"``."""
        if kind not in self._by_case_cache:
            cases: Dict[str, Dict[int, List[float]]] = defaultdict(dict)
            for node, case, _, values in self._indexed(kind):
                cases[case][node] = values
            self._by_case_cache[kind] = cases
        return self._by_case_cache[kind]

    def _surface_entry(self, member) -> Dict[str, Any]:
        """The mesh, axes and fields of a surface member (schema 1.13).

        See ``export/surface_fields.py``. Values have six significant
        figures, as the result file does.
        """
        mesh = self._surface_mesh(member)
        if mesh is None:
            return {}
        entry: Dict[str, Any] = {
            "surface_mesh": {
                "points_m": [rounded(p) for p in mesh.points],
                "triangles": [list(t) for t in mesh.triangles],
            },
            "surface_axes": {
                axis: [float(v) for v in row] for axis, row in zip("xyz", mesh.axes)
            },
        }
        stresses = self._by_case("stress")
        fields: Dict[str, Dict[str, List[float]]] = {}
        for case, translations in self._by_case("displacement").items():
            moved = mesh.displacements(translations)
            if moved is None:
                continue
            values = {k: rounded(moved[:, i]) for i, k in enumerate(DISPLACEMENT_KEYS)}
            forces = mesh.forces(stresses.get(case, {}))
            if forces is not None:
                values.update(
                    {k: rounded(forces[:, i]) for i, k in enumerate(FORCE_KEYS)}
                )
            fields[case] = values
        if fields:
            entry["surface_fields"] = fields
        shapes: Dict[str, Dict[str, List[float]]] = {}
        for mode, translations in self._by_case("mode_shapes").items():
            moved = mesh.displacements(translations)
            if moved is not None:
                shapes[mode] = {
                    k: [float(v) for v in moved[:, i]]
                    for i, k in enumerate(DISPLACEMENT_KEYS)
                }
        if shapes:
            entry["surface_mode_shapes"] = shapes
        return entry

    def _member_deflections(
        self, member, elem_ids: set, kind: str = "displacement"
    ) -> Dict[str, Dict[str, List[float]]]:
        """How a curve member's axis moves and its cross-sections turn, per case.

        With ``kind="mode_shapes"`` the same for each mode shape of a
        buckling or modal analysis, by its name (``Mode <n>``).

        At each cross-section of each expanded element (both ends, and the
        middle of a quadratic one) the movement of its nodes is fitted with
        that of a rigid body: a translation of its centre and a rotation
        about it, in global axes. The faces of a beam move by more than its
        axis does when it turns, so this is the axis, not the largest
        displacement of the member. A cross-section two elements share is
        listed once, with the mean of the two.

        A member whose elements the result file does not expand (U1 user
        elements) has the translations of its own nodes and no rotations.

        Returns:
            ``{case: {"distance_m": [...], "ux_m": ..., "uy_m": ...,
            "uz_m": ..., "rx_rad": ..., "ry_rad": ..., "rz_rad": ...}}``,
            ordered by distance from the member's start; empty for a surface
            member or without node positions.
        """
        if getattr(member, "entity_type", None) != "curve" or not self.node_coordinates:
            return {}
        geometry = getattr(member, "geometry", None)
        try:
            start = np.array(geometry[0], dtype=float)
            along = np.array(geometry[-1], dtype=float) - start
        except (TypeError, ValueError, IndexError):
            return {}
        length = float(np.linalg.norm(along))
        if length < 1e-12:
            return {}
        along /= length
        translations = self._translation_index(kind)
        if not translations:
            return {}

        # (distance, nodes, their offsets from the centre) per cross-section
        sections = []
        for elem_id in sorted(elem_ids):
            nodes = self.element_nodes.get(elem_id)
            if not nodes:
                continue
            try:
                points = np.array([self.node_coordinates[n] for n in nodes], float)
            except KeyError:
                continue
            for _, indices in _stations((points - start) @ along):
                centre = points[indices].mean(axis=0)
                sections.append(
                    (
                        float((centre - start) @ along),
                        [nodes[i] for i in indices],
                        points[indices] - centre,
                    )
                )
        rotations = bool(sections)
        if not sections:
            for node in sorted(self._mesh_nodes_by_member().get(member.id, ())):
                point = self.node_coordinates.get(node)
                if point is not None:
                    offset = np.array(point, float) - start
                    sections.append((float(offset @ along), [node], np.zeros((1, 3))))
        if not sections:
            return {}

        # The fit of a rigid movement to each cross-section's nodes
        fits = []
        for _, _, offsets in sections:
            if rotations:
                rows = np.zeros((3 * len(offsets), 6))
                for i, (x, y, z) in enumerate(offsets):
                    rows[3 * i : 3 * i + 3, :3] = np.eye(3)
                    # rotation x offset, as a matrix acting on the rotation
                    rows[3 * i : 3 * i + 3, 3:] = [[0, z, -y], [-z, 0, x], [y, -x, 0]]
                fits.append(np.linalg.pinv(rows))
            else:
                fits.append(None)

        by_case: Dict[str, Dict[float, List[np.ndarray]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for (distance, nodes, _), fit in zip(sections, fits):
            moved: Dict[str, List[List[float]]] = defaultdict(list)
            for node in nodes:
                for case, vector in translations.get(node, ()):
                    moved[case].append(vector)
            key = round(distance, 6)
            for case, vectors in moved.items():
                if len(vectors) != len(nodes):
                    continue
                values = np.array(vectors, float).ravel()
                motion = fit @ values if fit is not None else values
                by_case[case][key].append(motion)

        names = ("ux_m", "uy_m", "uz_m", "rx_rad", "ry_rad", "rz_rad")
        shapes: Dict[str, Dict[str, List[float]]] = {}
        for case, stations in by_case.items():
            ordered = sorted(stations)
            means = [np.mean(stations[d], axis=0) for d in ordered]
            shape: Dict[str, List[float]] = {"distance_m": [float(d) for d in ordered]}
            for k, name in enumerate(names[: 6 if rotations else 3]):
                shape[name] = [float(m[k]) for m in means]
            shapes[case] = shape
        return shapes

    def _member_result_nodes(self, member_id: str, elem_ids: set) -> set:
        """Return the result-file nodes that carry this member's results.

        The nodes of the member's elements as the result file lists them. If
        any of its elements is not listed there, the member's mesh nodes are
        added, since such an element is reported on the nodes it was given.
        """
        node_ids: set = set()
        listed = True
        for elem_id in elem_ids:
            nodes = self.element_nodes.get(elem_id)
            if nodes is None:
                listed = False
            else:
                node_ids.update(nodes)
        if not listed or not elem_ids:
            node_ids.update(self._mesh_nodes_by_member().get(member_id, ()))
        return node_ids

    def _mesh_nodes_by_member(self) -> Dict[str, set]:
        """Return ``{member_id: mesh node IDs}``, built once."""
        if self._mesh_nodes is None:
            by_member = getattr(self.model, "member_nodes", None)
            if isinstance(by_member, dict) and by_member:
                self._mesh_nodes = {
                    mid: {int(n) for n in nodes} for mid, nodes in by_member.items()
                }
            else:
                self._mesh_nodes = defaultdict(set)
                for nid, mid in self.model.node_to_member.items():
                    self._mesh_nodes[mid].add(int(nid))
        return self._mesh_nodes

    def _field(self, kind: str) -> Dict[str, NodeField]:
        """``{case: NodeField}`` of ``"displacement"`` or ``"stress"``, built
        once: the scalar of each node as ``DisplacementResult.get_magnitude()``
        or ``StressResult.get_von_mises_stress()`` gives it (NaN where that
        cannot be worked out). Cases on the same nodes share ``row_of``."""
        if kind in self._fields:
            return self._fields[kind]
        by_case: Dict[str, List[Tuple[int, Any, List[float]]]] = defaultdict(list)
        for nid, case, r, values in self._indexed(kind):
            by_case[case].append((nid, r, values))
        shared: Dict[bytes, Tuple[Dict[int, int], np.ndarray]] = {}
        field: Dict[str, NodeField] = {}
        for case, rows in by_case.items():
            rows.sort(key=lambda row: row[0])
            nodes = np.array([nid for nid, _, _ in rows], dtype=np.int64)
            key = nodes.tobytes()
            if key not in shared:
                shared[key] = ({int(n): i for i, n in enumerate(nodes)}, nodes)
            row_of, nodes = shared[key]
            width = 6 if kind == "stress" else 3
            values = np.array([v for _, _, v in rows], dtype=float).reshape(-1, width)
            scalar = np.empty(len(rows))
            missing = None
            for i, (_, r, v) in enumerate(rows):
                if kind == "stress":
                    if missing is None:
                        missing = next(
                            (c for c in self._STRESS_COMPONENTS if c not in r.values),
                            None,
                        )
                    try:
                        scalar[i] = r.get_von_mises_stress()
                    except (ValueError, KeyError):
                        scalar[i] = np.nan
                else:
                    # DisplacementResult.get_magnitude(), without reading the
                    # translations again
                    tx, ty, tz = v
                    scalar[i] = math.sqrt(sum([tx * tx, ty * ty, tz * tz]))
            field[case] = NodeField(row_of, nodes, values, scalar, missing)
        self._fields[kind] = field
        return field

    def _rows(self, field: NodeField, member_id: str, node_ids: set) -> np.ndarray:
        """The rows of *field* of a member's nodes that have a result, in the
        order of *node_ids*; kept for the other cases and combinations."""
        key = (id(field.row_of), member_id)
        rows = self._rows_cache.get(key)
        if rows is None:
            row_of = field.row_of
            rows = np.array([row_of[n] for n in node_ids if n in row_of], dtype=np.intp)
            self._rows_cache[key] = rows
        return rows

    def _member_max(self, kind: str, member_id: str, node_ids: set) -> Dict[str, float]:
        """Return the per-load-case maximum of *kind* over the given nodes."""
        maxima: Dict[str, float] = {}
        for case, field in self._field(kind).items():
            values = field.scalar[self._rows(field, member_id, node_ids)]
            values = values[~np.isnan(values)]
            if len(values):
                maxima[case] = float(values.max())
        return maxima

    def _translation_index(
        self, kind: str = "displacement"
    ) -> Dict[int, List[Tuple[str, List[float]]]]:
        """Return ``{node_id: [(load_case, [tx, ty, tz]), ...]}``, built once.

        ``kind`` is ``"displacement"`` or ``"mode_shapes"``, whose sets are
        named by mode.
        """
        if kind not in self._translations:
            index: Dict[int, List[Tuple[str, List[float]]]] = defaultdict(list)
            for nid, case, _, values in self._indexed(kind):
                index[nid].append((case, values))
            self._translations[kind] = index
        return self._translations[kind]

    def _member_displacements(
        self, member_id: str, node_ids: set
    ) -> Dict[str, Dict[str, float]]:
        """Return per-load-case displacement stats for the given node set.

        ``max_displacement_m`` is the largest displacement of any of the
        member's points. ``max_relative_displacement_m`` is the largest
        difference between two of its points in any one global direction: it
        leaves out a translation of the member as a whole, but not a turn.
        ``max_distortion_m`` is the same difference once the member's rigid
        motion, the translation and small rotation that fit its points best,
        is taken off: how much it changes shape (``_distortion()``).
        """
        stats = {
            lc: {"max_displacement_m": value}
            for lc, value in self._member_max(
                "displacement", member_id, node_ids
            ).items()
        }
        for lc, field in self._field("displacement").items():
            if lc not in stats:
                continue
            rows = self._rows(field, member_id, node_ids)
            values = field.values[rows]
            stats[lc]["max_relative_displacement_m"] = float(
                np.max(values.max(axis=0) - values.min(axis=0))
            )
            distortion = self._distortion(field.nodes[rows], values)
            if distortion is not None:
                stats[lc]["max_distortion_m"] = distortion
        return stats

    def _distortion(
        self, nodes: np.ndarray, translations: np.ndarray
    ) -> Optional[float]:
        """Return how much the points *nodes* moved by *translations* change
        shape.

        The rigid motion (rotation and translation) that takes the points
        where they went best, in least squares (Kabsch), is taken off, and the
        largest difference between two of the points in any one global
        direction is returned, as for ``max_relative_displacement_m``. An
        unloaded overhang turning with the span beside it does not change
        shape; a cantilever does, by about a fifth of its tip deflection (the
        rest is the turn that fits its bent shape best). ``None`` without the
        positions of all the points.
        """
        coordinates = self.node_coordinates
        if any(int(n) not in coordinates for n in nodes):
            return None
        before = np.array([coordinates[int(n)] for n in nodes], float)
        after = before + translations
        before -= before.mean(axis=0)
        after -= after.mean(axis=0)
        u, _, vt = np.linalg.svd(before.T @ after)
        turn = np.eye(3)
        turn[2, 2] = np.sign(np.linalg.det(vt.T @ u.T)) or 1.0
        rotation = vt.T @ turn @ u.T
        residual = after - before @ rotation.T
        return float(np.max(residual.max(axis=0) - residual.min(axis=0)))

    def _member_stresses(
        self, member_id: str, node_ids: set
    ) -> Dict[str, Dict[str, float]]:
        """Return per-load-case von Mises stats for the given node set.

        Node IDs that don't appear in ``node_ids`` (e.g. CalculiX-expanded
        beam brick nodes) are silently skipped. A membrane's are those of its
        own thickness: the solver's shell is thinner (``MEMBRANE_THINNING``).
        """
        member = self.model.get_member(member_id)
        membrane = getattr(member, "membrane", False) is True
        thinning = MEMBRANE_THINNING if membrane else 1.0
        return {
            lc: {"max_von_mises_Pa": value / thinning}
            for lc, value in self._member_max("stress", member_id, node_ids).items()
        }

    _FORCE_KEYS = (
        ("N", "max_N_N"),
        ("T", "max_T_Nm"),
        ("Mf1", "max_Mf1_Nm"),
        ("Mf2", "max_Mf2_Nm"),
        ("Vf1", "max_Vf1_N"),
        ("Vf2", "max_Vf2_N"),
    )

    def _section_force_index(self) -> Dict[int, List[Dict]]:
        """Return ``{element_id: [section force records]}``, built once."""
        if self._section_force_records is None:
            index: Dict[int, List[Dict]] = defaultdict(list)
            for rec in self.parsed_results.get("section_forces", []):
                if isinstance(rec, dict) and "element_id" in rec:
                    index[rec["element_id"]].append(rec)
            self._section_force_records = index
        return self._section_force_records

    def _member_section_forces(
        self, elem_ids: set, diagrams: Optional[Dict[str, Dict]] = None
    ) -> Dict[str, Dict[str, float]]:
        """Return per-load-case section force envelopes for the given element set.

        The largest magnitude of N, T, Mf1, Mf2, Vf1 and Vf2 over every
        cross-section of the member's elements, per load case, and the
        largest tension and compression. The maxima need not occur at the
        same cross-section. Where a load case has a diagram in ``diagrams``
        the values are its own: where a force jumps it has the value on each
        side, and the cross-sections have their mean (an applied moment of
        1000 N·m in the middle of a beam is 500 on each side and nothing in
        the mean; next to a point load the mean can be the larger).
        """
        index = self._section_force_index()
        result: Dict[str, Dict[str, float]] = {}
        for elem_id in elem_ids:
            for rec in index.get(elem_id, ()):
                if rec.get("load_case", "_combined") in (diagrams or {}):
                    continue
                entry = result.setdefault(
                    rec.get("load_case", "_combined"),
                    {
                        **{name: 0.0 for _, name in self._FORCE_KEYS},
                        "max_tension_N": 0.0,
                        "max_compression_N": 0.0,
                    },
                )
                for key, name in self._FORCE_KEYS:
                    entry[name] = max(entry[name], abs(rec.get(key, 0.0)))
                axial = rec.get("N", 0.0)
                entry["max_tension_N"] = max(entry["max_tension_N"], axial)
                entry["max_compression_N"] = max(entry["max_compression_N"], -axial)
        names = dict(self._DIAGRAM_KEYS)
        for case, diagram in (diagrams or {}).items():
            entry = result.setdefault(
                case,
                {
                    **{name: 0.0 for _, name in self._FORCE_KEYS},
                    "max_tension_N": 0.0,
                    "max_compression_N": 0.0,
                },
            )
            for key, name in self._FORCE_KEYS:
                values = diagram.get(names.get(key, ""), ())
                entry[name] = max([entry[name]] + [abs(v) for v in values])
            for axial in diagram.get("N_N", ()):
                entry["max_tension_N"] = max(entry["max_tension_N"], axial)
                entry["max_compression_N"] = max(entry["max_compression_N"], -axial)
        return result

    _DIAGRAM_KEYS = (
        ("N", "N_N"),
        ("Vf1", "Vf1_N"),
        ("Vf2", "Vf2_N"),
        ("T", "T_Nm"),
        ("Mf1", "Mf1_Nm"),
        ("Mf2", "Mf2_Nm"),
    )

    def _member_records(self, elem_ids: set, member=None) -> Dict[str, List[Dict]]:
        """The section force records of a member's elements, per load case.

        Copies: those placed along the member (``distance``) have the jumps
        that nodal averaging smooths out put back and the error of the
        element's linear stress under a load along it taken off (see
        ``_restore_jumps()``) and the forces at its ends put right where the
        load varies (``_end_corrections()``), and are sorted along the member, the
        end of one element before the start of the next. Those with no place are as the
        solver gave them. Built once per set of elements.
        """
        key = frozenset(elem_ids)
        cached = self._member_record_cache.get(key)
        if cached is not None:
            return cached
        index = self._section_force_index()
        placed: Dict[str, List[Dict]] = defaultdict(list)
        unplaced: Dict[str, List[Dict]] = defaultdict(list)
        for elem_id in elem_ids:
            for rec in index.get(elem_id, ()):
                case = rec.get("load_case", "_combined")
                (placed if "distance" in rec else unplaced)[case].append(dict(rec))
        axes = self._member_axes(member, elem_ids) if member is not None else None
        shared_nodes = self._ends_shared(elem_ids) if placed else {}
        by_case: Dict[str, List[Dict]] = {}
        for case, records in placed.items():
            shared = self._shared_sides(shared_nodes, records)
            records.sort(key=lambda r: (round(r["distance"], 9), -r["position"]))
            scales = {
                key: max((abs(r.get(key, 0.0)) for r in records), default=0.0)
                for key, _ in self._DIAGRAM_KEYS
            }
            corrections = self._end_corrections(records, shared_nodes, shared, scales)
            self._restore_jumps(records, scales, shared, axes, corrections)
            if member is not None and getattr(member, "tied_to_surface_members", None):
                self._join_tie_knots(records, member, axes)
            by_case[case] = records
        for case, records in unplaced.items():
            by_case.setdefault(case, []).extend(records)
        self._member_record_cache[key] = by_case
        return by_case

    def _end_corrections(
        self,
        records: List[Dict],
        shared_nodes: Dict[int, List[int]],
        shared: set,
        scales: Dict[str, float],
    ) -> List[Tuple[Dict, np.ndarray, np.ndarray]]:
        """What puts right the forces at the ends of elements whose load varies.

        The solver's force is a straight line along a quadratic element, and
        under a load that varies along it the force is a curve: the line is
        short of it at the heavy end, by 6% at the support of a beam of two
        elements under a triangular load (``94g.56``). The writer knows by how
        much, from the loads it gave the element's nodes
        (``_note_end_corrections()``). Where the solver averaged two elements
        its value is out by the mean of theirs. The torque goes the same way;
        the bending moments are right already (``_correct_curvature()``).

        Returns:
            ``(record, own, mean)`` for each end cross-section with one: the
            correction of its own element's line, and of the solver's value.

        A cross-section's neighbour is the end of the next element of the
        member, when the two have one value, or an element of a member in line
        with it (``shared``, ``_shared_sides()``). Each correction is as what
        the part beyond the cross-section along this member does to the part
        before it. Empty when no load varies along an element here.
        """
        if self._any_end_corrections is None:
            self._any_end_corrections = any(
                "end_correction" in record
                for found in self._section_force_index().values()
                for record in found
            )
        if not self._any_end_corrections:
            return []
        none = np.zeros(6)
        neighbours: Dict[int, List[np.ndarray]] = {}
        for left, right in zip(records, records[1:]):
            if (
                left["position"] == 1.0
                and right["position"] == -1.0
                and left["element_id"] != right["element_id"]
                and abs(left["distance"] - right["distance"]) < 1e-9
                and all(
                    abs(left.get(key, 0.0) - right.get(key, 0.0)) <= 1e-9 * scales[key]
                    for key, _ in self._DIAGRAM_KEYS
                )
            ):
                for one, other in ((left, right), (right, left)):
                    neighbours.setdefault(id(one), []).append(
                        np.array(other.get("end_correction", none), dtype=float)
                    )
        own_elements = {record["element_id"] for record in records}
        for record in records:
            side = (record["element_id"], record["position"])
            if record["position"] == 0.0 or side not in shared:
                continue
            others = {
                element
                for node in shared_nodes.get(record["element_id"], ())
                for element in (self._elements_at_node or {}).get(node, ())
                if element not in own_elements
            }
            place = np.array(record["centre"], dtype=float)
            for element in sorted(others):
                for other in self._section_force_index().get(element, ()):
                    if (
                        other.get("load_case", "_combined")
                        != record.get("load_case", "_combined")
                        or other.get("position") not in (-1.0, 1.0)
                        or np.linalg.norm(
                            np.array(other["centre"], dtype=float) - place
                        )
                        > 1e-6
                    ):
                        continue
                    # A member that runs the other way ends here as well
                    turned = -1.0 if other["position"] == record["position"] else 1.0
                    neighbours.setdefault(id(record), []).append(
                        turned
                        * np.array(other.get("end_correction", none), dtype=float)
                    )
        corrected = []
        for record in records:
            if record["position"] == 0.0:
                continue
            values = [np.array(record.get("end_correction", none), dtype=float)]
            values += neighbours.get(id(record), [])
            if any(value.any() for value in values):
                corrected.append((record, values[0], np.mean(values, axis=0)))
        return corrected

    def _add_forces(
        self,
        record: Dict,
        amount: np.ndarray,
        axes: Optional[Dict[str, List[float]]],
    ) -> None:
        """Add a force and a torque, ``[fx, fy, fz, mx, my, mz]`` in global
        axes, to a record's (its bending moments are left alone)."""
        if axes is None:
            return
        for key in self._JUMPING_FORCES:
            vector, axis, sign = self._VECTOR_PARTS[key]
            part = amount[:3] if vector == "force" else amount[3:]
            self._shift(record, key, sign * float(np.dot(part, axes[axis])), axes)

    # How far along a member something has to be from a cross-section, and
    # how far from its axis, to leave the knot there to the tie alone
    _TIE_KNOT_STATION_M = 0.01
    _TIE_KNOT_REACH_M = 1.0

    def _join_tie_knots(
        self,
        records: List[Dict],
        member,
        axes: Optional[Dict[str, List[float]]],
    ) -> None:
        """One value at each cross-section a tie alone splits, in place.

        A member tied to a surface along its length is tied at every node,
        which makes each a knot: the elements on either side keep their own
        nodes, and the solver's values there are one-sided. Each tie brings
        in at a point what the surface passes along the member's length, and
        through an eccentric link (a downstand beam) that is a moment as well,
        its force times the link's length: ``Mf1`` of balrobs' 300 x 400 beam
        under a 240 mm slab, 0.32 m below it, stepped by 8 kN·m at every
        element end at a 0.25 m mesh, by 24 kN·m at 1 m (``swo``). The steps
        are the mesh's, not the structure's, whose diagram is smooth (RFEM's
        is). The mean of the two sides is that diagram's value there: the
        means and the middles make a smooth curve, -14.27 kN·m at midspan for
        RFEM's 14.48.

        A cross-section where anything else acts keeps its two sides: another
        curve member within ``_TIE_KNOT_REACH_M`` of the axis there (a column
        under the beam, a beam framing in), a point connection or a point
        load. Those jumps are the structure's.
        """
        try:
            start = np.array(member.geometry[0], dtype=float)
            along = np.array(member.geometry[-1], dtype=float) - start
            along = along / np.linalg.norm(along)
        except (TypeError, ValueError, IndexError, AttributeError):
            return
        stations = self._stations_acted_on(member, start, along)

        def clear(distance: float) -> bool:
            return all(
                abs(distance - station) > self._TIE_KNOT_STATION_M
                for station in stations
            )

        for left, right in zip(records, records[1:]):
            if (
                left.get("position") != 1.0
                or right.get("position") != -1.0
                or left.get("element_id") == right.get("element_id")
                or abs(left["distance"] - right["distance"]) >= 1e-9
                or not clear(left["distance"])
            ):
                continue
            for key, _ in self._DIAGRAM_KEYS:
                gap = right.get(key, 0.0) - left.get(key, 0.0)
                self._shift(left, key, gap / 2.0, axes)
                self._shift(right, key, -gap / 2.0, axes)

    def _stations_acted_on(
        self, member, start: np.ndarray, along: np.ndarray
    ) -> List[float]:
        """Where along a member other members, point connections and point
        loads come within ``_TIE_KNOT_REACH_M`` of its axis."""
        from ..domain.load import PointLoad

        reach = self._TIE_KNOT_REACH_M
        stations: List[float] = []

        def near(point) -> None:
            offset = np.array(point, dtype=float) - start
            station = float(np.dot(offset, along))
            if np.linalg.norm(offset - station * along) <= reach:
                stations.append(station)

        for other in self.model.members:
            if other is member or getattr(other, "entity_type", None) != "curve":
                continue
            points = [np.array(p, dtype=float) for p in (other.geometry or [])]
            for a, b in zip(points, points[1:]):
                near(a)
                near(b)
                # The point of a segment nearest the axis, where it crosses
                d = b - a
                w = a - start
                bd, dd, wd, wb = (
                    float(np.dot(along, d)),
                    float(np.dot(d, d)),
                    float(np.dot(w, d)),
                    float(np.dot(w, along)),
                )
                denominator = dd - bd * bd
                if dd > 0.0 and denominator > 1e-12 * dd:
                    t = min(1.0, max(0.0, (bd * wb - wd) / denominator))
                    near(a + t * d)
        for connection in self.model.connections:
            if getattr(connection, "edge", None) or getattr(connection, "face", None):
                continue
            position = getattr(connection, "position", None)
            if position is not None:
                near(position)
        for group in self.model.load_groups:
            for load in group.loads:
                if isinstance(load, PointLoad) and load.position is not None:
                    near(load.position)
        for load in getattr(member, "loads", None) or []:
            if isinstance(load, PointLoad) and load.position is not None:
                near(load.position)
        return stations

    def _member_diagrams(
        self, elem_ids: set, member=None
    ) -> Dict[str, Dict[str, List[float]]]:
        """Section forces along the member, per load case, with their signs.

        Each diagram is a set of parallel lists ordered by ``distance_m`` from
        the member's start. Two entries at one distance are the values just
        before and just after it, where a force jumps (a point load, a
        support, another member framing in). Where neighbouring elements
        agree, the cross-section they share is listed once.
        """
        diagrams: Dict[str, Dict[str, List[float]]] = {}
        for case, records in self._member_records(elem_ids, member).items():
            records = [r for r in records if "distance" in r]
            if not records:
                continue
            scale = max(
                (
                    abs(r.get(key, 0.0))
                    for r in records
                    for key, _ in self._DIAGRAM_KEYS
                ),
                default=0.0,
            )
            kept: List[Dict] = []
            for rec in records:
                previous = kept[-1] if kept else None
                if (
                    previous is not None
                    and abs(rec["distance"] - previous["distance"]) < 1e-9
                    and all(
                        abs(rec.get(key, 0.0) - previous.get(key, 0.0)) <= 1e-6 * scale
                        for key, _ in self._DIAGRAM_KEYS
                    )
                ):
                    continue
                kept.append(rec)
            diagram = {"distance_m": [r["distance"] for r in kept]}
            for key, name in self._DIAGRAM_KEYS:
                diagram[name] = [r.get(key, 0.0) for r in kept]
            diagrams[case] = diagram
        return diagrams

    # A jump smaller than this fraction of a force's largest value along the
    # member is taken to be noise and left averaged.
    _JUMP_FRACTION = 0.02
    # Forces that vary linearly along a member between loads, so that a step
    # out of line with the others is a jump.
    _JUMPING_FORCES = ("N", "Vf1", "Vf2", "T")
    # A bending moment changes by its shear force per metre, so a change that
    # the shear does not account for is a jump: an applied moment.
    _MOMENTS_AND_SHEARS = (("Mf1", "Vf1"), ("Mf2", "Vf2"))

    # Where each section force lies in the record's vectors, in the axes of
    # ``_member_axes()``: force = N x + Vf1 e1 + Vf2 e2 and
    # moment = T x + Mf2 e1 - Mf1 e2 (``analysis/section_forces.py``)
    _VECTOR_PARTS = {
        "N": ("force", "x", 1.0),
        "Vf1": ("force", "1", 1.0),
        "Vf2": ("force", "2", 1.0),
        "T": ("moment", "x", 1.0),
        "Mf2": ("moment", "1", 1.0),
        "Mf1": ("moment", "2", -1.0),
    }

    @classmethod
    def _shift(
        cls,
        record: Dict,
        key: str,
        amount: float,
        axes: Optional[Dict[str, List[float]]],
    ) -> None:
        """Change one section force of a record, and its vector with it.

        The vectors are what a support is checked against (``_member_ends_at()``):
        a jump restored in ``Vf1`` alone once left the averaged force in the
        vector, and at a support between two members in line their ends
        cancelled, the reaction coming out as zero.
        """
        if not amount:
            return
        record[key] = record.get(key, 0.0) + amount
        vector, axis, sign = cls._VECTOR_PARTS[key]
        if axes is not None and vector in record:
            record[vector] = [
                float(v) + sign * amount * d for v, d in zip(record[vector], axes[axis])
            ]

    def _ends_shared(self, elem_ids: set) -> Dict[int, List[int]]:
        """Elements of a member that share nodes with an element of another,
        with those nodes.

        Members in line that are joined rigidly are expanded into solids that
        share the nodes of the cross-section between them, as two elements of
        one member do, and the solver's stress there is the mean of the two.
        (Members at an angle meet in a knot and keep their own nodes.)
        """
        if self._elements_at_node is None:
            at_node: Dict[int, List[int]] = defaultdict(list)
            for element, nodes in self.element_nodes.items():
                for node in nodes:
                    at_node[node].append(element)
            self._elements_at_node = at_node
        shared: Dict[int, List[int]] = {}
        for element in elem_ids:
            for node in self.element_nodes.get(element, ()):
                if any(other not in elem_ids for other in self._elements_at_node[node]):
                    shared.setdefault(element, []).append(node)
        return shared

    def _shared_sides(
        self, shared_nodes: Dict[int, List[int]], records: List[Dict]
    ) -> set:
        """``(element, position)`` of the end cross-sections that are shared.

        A node shared with another member is at the end of its element it is
        nearest to. A member of one element was once taken to be shared at
        both ends when it was at one, and kept the solver's mean with its
        neighbour there (a Gerber beam's 0.8 m hinged overhang, 2026-11-11).
        Where a position cannot be had, both ends are.
        """
        centres: Dict[int, Dict[float, np.ndarray]] = defaultdict(dict)
        for record in records:
            if record.get("position") in (-1.0, 1.0) and "centre" in record:
                centres[record["element_id"]][record["position"]] = np.array(
                    record["centre"], dtype=float
                )
        sides = set()
        for element, nodes in shared_nodes.items():
            ends = centres.get(element, {})
            for node in nodes:
                place = self.node_coordinates.get(node)
                if len(ends) < 2 or place is None:
                    sides.update({(element, -1.0), (element, 1.0)})
                    continue
                point = np.array(place, dtype=float)
                sides.add(
                    (
                        element,
                        min(ends, key=lambda p: float(np.linalg.norm(point - ends[p]))),
                    )
                )
        return sides

    def _restore_jumps(
        self,
        records: List[Dict],
        scales: Dict[str, float],
        shared_ends: Optional[set] = None,
        axes: Optional[Dict[str, List[float]]] = None,
        corrections: Sequence[Tuple[Dict, np.ndarray, np.ndarray]] = (),
    ) -> None:
        """Put back the jumps that nodal averaging smooths out, in place.

        Two elements in line share the nodes of the cross-section between
        them, and the solver reports one averaged stress there. Under a point
        load the shear is then the mean of its values on the two sides, and a
        diagram shows a ramp where there is a step; under an applied moment
        the bending moment is, and the diagram passes through nothing where
        it should reach half the moment on each side.

        The middle cross-section of a quadratic element is its own, and a
        force there is the mean of the element's own values at its two ends,
        less what the load does to it by varying along the element. Where the
        solver's value at an end is the mean with a neighbour's, the middle
        is out by a quarter of the jump there, which ``_jumps_between()``
        looks for. Nothing is assumed of the load along the member: the
        slopes between middles were once compared with their median, which
        put a step at every element end under a load that varied or stopped
        part of the way (``aiz.84``).

        A bending moment changes by its shear force per metre, which the
        middles on either side give, so a change the shear does not account
        for is a jump. The averaged value is replaced by one on each side,
        half the jump apart, when the jump is more than ``_JUMP_FRACTION`` of
        the force's largest value. Two quadratic elements are enough; linear
        elements have no middle cross-section and are left as they are.

        The end of a member that runs on into another in line
        (``shared_ends``: ``(element, position)`` of the end cross-sections
        that share nodes with another member's, ``_shared_sides()``) is
        averaged with that member, which is not in ``records``. It is treated
        as one more cross-section with a jump to find. A member of one
        element has it found too, when its other end is its own.

        Once the shear forces are one-sided, the bending moments are put
        right where a load acts along an element (``_correct_curvature()``),
        before their own jumps are looked for. ``axes`` (``_member_axes()``)
        lets the moment vectors follow.

        Where a load varies along an element (``corrections``,
        ``_end_corrections()``) the jumps are looked for with the ends put
        right, and each middle by the mean of its element's two, so that only
        a jump leaves it off the mean of its ends: the errors of the lines
        once left a step of 188 N in the shear of a beam of four elements
        under a sine wave. The moments then go by each element's own line,
        which is kept as ``line_force`` for ``_node_force()``, and the ends
        are put right last.
        """
        middles = sorted(
            (r for r in records if r["position"] == 0.0), key=lambda r: r["distance"]
        )
        ends = {(r["element_id"], r["position"]): r for r in records}
        if not middles:
            self._correct_curvature(middles, ends, axes)
            return
        pairs = [
            (a, b, b["distance"] - a["distance"])
            for a, b in zip(middles, middles[1:])
            if b["distance"] - a["distance"] > 1e-12
        ]

        def interface(a: Dict, b: Dict, key: str):
            """The records of the cross-section two elements share, if they do."""
            left = ends.get((a["element_id"], 1.0))
            right = ends.get((b["element_id"], -1.0))
            if left is None or right is None:
                return None
            shared = (
                abs(left["distance"] - right["distance"]) < 1e-9
                and abs(left.get(key, 0.0) - right.get(key, 0.0)) <= 1e-9 * scales[key]
            )
            # Separate nodes: the values are already one-sided
            return (left, right) if shared else None

        def set_apart(left: Dict, right: Dict, key: str, jump: float) -> None:
            if abs(jump) > self._JUMP_FRACTION * scales[key]:
                self._shift(left, key, -jump / 2.0, axes)
                self._shift(right, key, jump / 2.0, axes)

        # The outermost cross-sections, where they are shared with a member
        # that runs on: (record, its element's own middle)
        outer = []
        outer_start = outer_end = None
        for middle, position in ((middles[0], -1.0), (middles[-1], 1.0)):
            record = ends.get((middle["element_id"], position))
            if record is not None and (middle["element_id"], position) in (
                shared_ends or ()
            ):
                outer.append((record, middle))
                if position < 0.0:
                    outer_start = record
                else:
                    outer_end = record

        at_middles: Dict[int, np.ndarray] = {}
        for record, own, _ in corrections:
            element = record["element_id"]
            at_middles[element] = at_middles.get(element, np.zeros(6)) + own / 2.0
        for record, _, mean in corrections:
            self._add_forces(record, mean, axes)
        for middle in middles:
            if middle["element_id"] in at_middles:
                self._add_forces(middle, at_middles[middle["element_id"]], axes)

        for key in self._JUMPING_FORCES:
            if scales.get(key, 0.0) <= 0.0:
                continue
            # What the middle of each element has over the mean of its ends
            excess: List[Optional[float]] = []
            lengths: List[float] = []
            for middle in middles:
                first = ends.get((middle["element_id"], -1.0))
                last = ends.get((middle["element_id"], 1.0))
                length = (
                    0.0
                    if first is None or last is None
                    else last["distance"] - first["distance"]
                )
                lengths.append(length)
                if first is None or last is None or length <= 1e-12:
                    excess.append(None)
                else:
                    excess.append(
                        middle.get(key, 0.0)
                        - 0.5 * (first.get(key, 0.0) + last.get(key, 0.0))
                    )
            between = [interface(a, b, key) for a, b in zip(middles, middles[1:])]
            jumps = self._jumps_between(
                excess,
                lengths,
                outer_start is not None,
                outer_end is not None,
                self._JUMP_FRACTION * scales[key],
            )
            for n, found in enumerate(between):
                if found and jumps.get(n):
                    set_apart(*found, key, jumps[n])
            for record, n, side in (
                (outer_start, -1, 1.0),
                (outer_end, len(between), -1.0),
            ):
                # Half of the jump is this member's side of it
                if record is not None and (
                    abs(jumps.get(n, 0.0)) > 2.0 * self._JUMP_FRACTION * scales[key]
                ):
                    self._shift(record, key, side * jumps[n] / 2.0, axes)

        # Each element's own line again
        for middle in middles:
            if middle["element_id"] in at_middles:
                self._add_forces(middle, -at_middles[middle["element_id"]], axes)
        for record, own, _ in corrections:
            self._add_forces(record, -own, axes)
            if "force" in record:
                record["line_force"] = list(record["force"])

        self._correct_curvature(middles, ends, axes)

        for moment, shear in self._MOMENTS_AND_SHEARS:
            if scales.get(moment, 0.0) <= 0.0:
                continue
            # Whether the moment rises or falls with a positive shear: as
            # most stretches have it, since one with a jump in it says
            # nothing
            changes = sorted(
                (b.get(moment, 0.0) - a.get(moment, 0.0))
                * (a.get(shear, 0.0) + b.get(shear, 0.0))
                for a, b, _ in pairs
            )
            sign = -1.0 if changes and changes[len(changes) // 2] < 0.0 else 1.0
            for a, b, gap in pairs:
                found = interface(a, b, moment)
                if not found:
                    continue
                # The shear on each side, as restored above, with its middle
                left, right = found
                at = left["distance"]
                sheared = (
                    sign
                    * 0.5
                    * (
                        (a.get(shear, 0.0) + left.get(shear, 0.0))
                        * (at - a["distance"])
                        + (right.get(shear, 0.0) + b.get(shear, 0.0))
                        * (b["distance"] - at)
                    )
                )
                jump = b.get(moment, 0.0) - a.get(moment, 0.0) - sheared
                set_apart(*found, moment, jump)
            for record, middle in outer:
                # The solver's value there is the mean with the other member,
                # never this one's own, however close: always the value this
                # member's middle leads to. A threshold once kept the mean
                # where the two sides were 0.5% apart, and the moment over a
                # support was 24 700 at one member's end and 24 830 at the
                # other's for 24 765 (``Two_Span_Beam.ifc``)
                reach = record["distance"] - middle["distance"]
                mean_shear = 0.5 * (middle.get(shear, 0.0) + record.get(shear, 0.0))
                value = middle.get(moment, 0.0) + sign * mean_shear * reach
                self._shift(record, moment, value - record.get(moment, 0.0), axes)

        for record, own, _ in corrections:
            self._add_forces(record, own, axes)

    @classmethod
    def _correct_curvature(
        cls,
        middles: List[Dict],
        ends: Dict[Tuple[int, float], Dict],
        axes: Optional[Dict[str, List[float]]],
    ) -> None:
        """Take off the error of a linear stress where the moment is curved.

        A quadratic beam element is expanded into solids with two integration
        points along it, and the stress at its nodes is the straight line
        through those. Under a load along the element the bending moment is a
        parabola, ``M'' = dV/dx``, and the line through its values at the two
        points is above it by ``M'' h² / 12`` at the ends and below it by
        ``M'' h² / 24`` at the middle (``aiz.89``: 46 N·m at the fixed ends of
        ``beam_01`` at a 0.5 m mesh). The shear of such a load is a straight
        line, which the element has right, so ``M'' h²`` is the change of the
        element's own shear times its length: nothing is assumed of the load.

        The shear must be one-sided first: where the solver averaged it with
        a neighbour's under a point load, the element's change of shear would
        include half the jump. A cross-section two elements share keeps one
        value, put right by the mean of the two errors, so that a jump in the
        moment there is still found. With dM/dx = V in these axes, ``Mf1``
        goes with ``Vf1`` and ``Mf2`` with ``Vf2``.
        """
        # The correction of each element's ends and middle, per moment
        fixes: Dict[int, Dict[str, float]] = {}
        for middle in middles:
            first = ends.get((middle["element_id"], -1.0))
            last = ends.get((middle["element_id"], 1.0))
            if first is None or last is None:
                continue
            length = last["distance"] - first["distance"]
            if length <= 1e-12:
                continue
            fixes[middle["element_id"]] = {
                moment: (last.get(shear, 0.0) - first.get(shear, 0.0)) * length
                for moment, shear in cls._MOMENTS_AND_SHEARS
            }

        def shift(record: Dict, moment: str, amount: float) -> None:
            cls._shift(record, moment, amount, axes)

        # The start of the next element at the end of each, and back
        by_place = {
            (round(r["distance"], 9), r["position"]): r
            for r in ends.values()
            if r["position"] != 0.0
        }
        partner = {
            id(r): by_place.get((round(r["distance"], 9), -r["position"]))
            for r in ends.values()
            if r["position"] != 0.0
        }

        planned: List[Tuple[Dict, str, float]] = []
        for element, fix in fixes.items():
            middle = next(m for m in middles if m["element_id"] == element)
            for moment, curvature in fix.items():
                planned.append((middle, moment, -curvature / 24.0))
                for position in (-1.0, 1.0):
                    record = ends[(element, position)]
                    other = partner.get(id(record))
                    own = curvature / 12.0
                    if other is not None and abs(
                        other.get(moment, 0.0) - record.get(moment, 0.0)
                    ) <= 1e-9 * max(abs(record.get(moment, 0.0)), 1.0):
                        theirs = fixes.get(other["element_id"], {}).get(moment)
                        if theirs is not None:
                            own = 0.5 * (curvature + theirs) / 12.0
                    planned.append((record, moment, own))
        for record, moment, amount in planned:
            shift(record, moment, amount)

    # How many cross-sections say what is usual for the one in their middle
    _JUMP_WINDOW = 7

    @classmethod
    def _jumps_between(
        cls,
        excess: List[Optional[float]],
        lengths: List[float],
        start_shared: bool,
        end_shared: bool,
        tolerance: float,
    ) -> Dict[int, float]:
        """The jumps of a force at the cross-sections between elements.

        ``excess[e]`` is what the force at the middle of element ``e`` has
        over the mean of the solver's values at its ends, and ``lengths[e]``
        its length. With ``J[n]`` the jump between elements ``n`` and
        ``n + 1`` (the value after less the value before), an element's own
        ends are the solver's values with half a jump taken off or put on,
        and::

            4 excess[e] = J[e - 1] - J[e] + (what the load does in e)

        The load's part is half the change of the load per metre times the
        square of the element's length: nothing under a uniform load or
        none, whether it covers the member or not, and in proportion to the
        squares of the lengths where the load varies linearly. Added up from
        the start of the member, the left sides are then on a straight line
        against the sum of those squares, except at a cross-section with a
        jump, which is off the line by the jump.

        The line is looked for among the ``_JUMP_WINDOW`` cross-sections
        around each one, so that it follows a load that curves: the one
        through two of them that has the most of them within half of
        ``tolerance``, fitted to those. When that is not more than half of
        them the line says nothing, and no jump is given: a member tied to a
        slab at every node has a force coming in at each of them, the middle
        ones as well.

        A member with fewer than four elements has too few for that: the
        line then goes through its two ends, where they have no jump to
        find, and is level through one (the load uniform along the member).
        One element is enough for a jump at one end. The end of a member that runs on
        into another (``start_shared``, ``end_shared``) is a cross-section
        ``-1`` or ``len(excess) - 1`` with a jump of its own.

        Returns the jump at every cross-section, small or not; none where a
        value is missing.
        """
        count = len(excess)
        if count < 1 or any(value is None for value in excess):
            return {}
        # At cross-section n - 1, for n from 0: the sum so far and where it
        # is plotted
        sums, places = [0.0], [0.0]
        for value, length in zip(excess, lengths):
            sums.append(sums[-1] + 4.0 * value)
            places.append(places[-1] + length**2)

        usual: List[float] = []
        if count >= 4:
            usual = cls._lines_most_are_on(places, sums, 0.5 * tolerance)
        elif not start_shared and not end_shared:
            usual = [sums[-1] * place / places[-1] for place in places]
        elif not start_shared:
            usual = [0.0] * (count + 1)
        elif not end_shared:
            usual = [sums[-1]] * (count + 1)
        else:
            return {}
        return {n - 1: usual[n] - sums[n] for n in range(count + 1)}

    @classmethod
    def _lines_most_are_on(
        cls, xs: List[float], ys: List[float], band: float
    ) -> List[float]:
        """For each point, the line most of the points around it are on.

        Each point has the ``_JUMP_WINDOW`` points around it (those at an
        end, the first or last that many). Of the lines through two of them,
        the one with the most of them within ``band`` is kept, the closest
        one of several, and fitted to those by least squares. Returns its
        value at each point, or the point's own value where the line has no
        more than half of the points on it.
        """
        x, y = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
        width = min(cls._JUMP_WINDOW, len(x))
        first = np.clip(np.arange(len(x)) - width // 2, 0, len(x) - width)
        window = first[:, None] + np.arange(width)[None, :]
        wx, wy = x[window], y[window]
        one, other = np.triu_indices(width, 1)
        slope = (wy[:, other] - wy[:, one]) / (wx[:, other] - wx[:, one])
        # Windows, lines, points
        off = np.abs(
            wy[:, None, :]
            - wy[:, one, None]
            - slope[:, :, None] * (wx[:, None, :] - wx[:, one, None])
        )
        on = off <= band
        # The number on the line first, how close they are second
        score = on.sum(axis=2) - (off * on).sum(axis=2) / (band * width + 1e-300)
        best = np.argmax(score, axis=1)
        rows = np.arange(len(x))
        weight = on[rows, best, :].astype(float)
        number = weight.sum(axis=1)
        mean_x = (weight * wx).sum(axis=1) / number
        mean_y = (weight * wy).sum(axis=1) / number
        spread = (weight * (wx - mean_x[:, None]) ** 2).sum(axis=1)
        fitted = (weight * (wx - mean_x[:, None]) * (wy - mean_y[:, None])).sum(
            axis=1
        ) / np.where(spread > 0.0, spread, 1.0)
        value = mean_y + fitted * (x - mean_x)
        return [float(v) for v in np.where(2 * number > width, value, y)]

    def _member_axes(self, member, elem_ids: set) -> Optional[Dict[str, List[float]]]:
        """The axes section forces are given in: ``x``, ``1`` and ``2``.

        ``x`` runs from the first point of the member's geometry to the last;
        ``1`` is the section's first direction, as analysed; ``2 = x cross 1``.
        """
        frames = getattr(self.model, "beam_section_frames", None) or {}
        frame = next((frames[e] for e in sorted(elem_ids) if e in frames), None)
        return member_axes(getattr(member, "geometry", None), frame)

    def _member_utilisation(self, elem_ids: set, member) -> Dict[str, Dict[str, float]]:
        """Largest normal stress in the member's real section, per load case.

        At each cross-section the axial force and the two bending moments are
        combined at the extreme fibres of the section the member really has::

            sigma = |N| / A + |Mf1| / Iy * y_max + |Mf2| / Iz * z_max

        and the largest over the member is ``max_normal_stress_Pa``. This is
        the only stress a member analysed as an equivalent rectangle has.
        Shear and torsion are not in it. When the material has a yield
        strength, ``utilisation_ratio`` is that stress divided by it.
        """
        section = getattr(member, "section", None)
        if section is None:
            return {}
        area = getattr(section, "area", None)
        iy = getattr(section, "moment_of_inertia_y", None)
        iz = getattr(section, "moment_of_inertia_z", None)
        if not area or not iy or not iz:
            return {}
        try:
            y_max, z_max = section.get_extreme_fibre_distances()
        except (AttributeError, KeyError, TypeError):
            return {}
        if y_max is None or z_max is None:
            return {}

        stress: Dict[str, float] = {}
        for case, records in self._member_records(elem_ids, member).items():
            for rec in records:
                sigma = (
                    abs(rec.get("N", 0.0)) / area
                    + abs(rec.get("Mf1", 0.0)) / iy * y_max
                    + abs(rec.get("Mf2", 0.0)) / iz * z_max
                )
                stress[case] = max(stress.get(case, 0.0), sigma)

        yield_strength = getattr(
            getattr(member, "material", None), "yield_strength", None
        )
        result: Dict[str, Dict[str, float]] = {}
        for case, sigma in stress.items():
            result[case] = {"max_normal_stress_Pa": sigma}
            if yield_strength:
                result[case]["utilisation_ratio"] = sigma / float(yield_strength)
        return result

    def _lateral_torsional_buckling(
        self, member, diagrams: Dict[str, Dict[str, List[float]]]
    ) -> Dict[str, Dict[str, float]]:
        """The critical moment of a doubly symmetric I member, per load case.

        ``analysis/lateral_torsional.py`` (``1b2``): from the real section and
        the member's length, with ``C1`` from its strong-axis moment diagram,
        ``Mf1``; ``factor`` is the critical moment over the largest moment.
        Only the members the writer chose in a static analysis
        (``StructuralModel.lateral_torsional_members``), and not where the
        member has no moment to speak of.
        """
        chosen = getattr(self.model, "lateral_torsional_members", None) or {}
        properties = chosen.get(member.id)
        if properties is None:
            return {}
        result: Dict[str, Dict[str, float]] = {}
        for case, diagram in diagrams.items():
            moments = diagram["Mf1_Nm"]
            c1 = moment_factor(diagram["distance_m"], moments)
            if c1 is None:
                continue
            moment = critical_moment(properties, c1)
            largest = max(abs(m) for m in moments)
            if largest < 1e-6 * moment:
                continue
            result[case] = {
                "critical_moment_Nm": moment,
                "moment_factor_C1": c1,
                "factor": moment / largest,
            }
        return result

    @staticmethod
    def _envelope(by_load_case: Dict[str, Dict[str, float]]) -> Dict[str, float]:
        """Compute the envelope (max across all load cases) for each metric."""
        combined: Dict[str, List[float]] = defaultdict(list)
        for lc_data in by_load_case.values():
            for key, val in lc_data.items():
                combined[key].append(val)
        return {key: max(vals) for key, vals in combined.items()}

    def _status(self, envelope: Dict[str, float]) -> str:
        """Return 'fail', 'warning', or 'ok' based on user-supplied limits."""
        if not self.limits:
            return "ok"
        for key, limit in self.limits.items():
            value = envelope.get(key, 0.0)
            if isinstance(value, (int, float)) and value > limit:
                return "fail"
        return "ok"

    # ------------------------------------------------------------------
    # Global displacement stats
    # ------------------------------------------------------------------

    def _link_nodes(self) -> set:
        """Result nodes of elements that belong to no member, and of no member.

        The stiff links, the arms of hinges and supports and the links that
        make knots are expanded into solids as members are, with faces up to
        a quarter of a metre from their axis, which a rotation moves further
        than the structure. They are not part of it (``aiz.92``).
        """
        if self._link_node_cache is None:
            owned = getattr(self.model, "analysis_element_to_member", None) or {}
            if not self.element_nodes or not owned:
                self._link_node_cache = set()
            else:
                members: set = set()
                others: set = set()
                for elem_id, nodes in self.element_nodes.items():
                    (members if elem_id in owned else others).update(nodes)
                self._link_node_cache = others - members
        return self._link_node_cache

    def _global_displacements(self) -> Dict[str, Any]:
        links = np.array(sorted(int(node) for node in self._link_nodes()), np.int64)

        def _stats(field: NodeField) -> Optional[Dict[str, float]]:
            translations = field.values
            if len(links):
                translations = translations[~np.isin(field.nodes, links)]
            if not len(translations):
                return None
            stats: Dict[str, float] = {
                "max_displacement_m": float(magnitudes(translations).max())
            }
            along = np.abs(translations).max(axis=0)
            for key, value in zip(("max_tx_m", "max_ty_m", "max_tz_m"), along):
                if value > 0:
                    stats[key] = float(value)
            return stats

        by_lc = {
            lc: s
            for lc, field in self._field("displacement").items()
            for s in [_stats(field)]
            if s is not None
        }
        if not by_lc:
            return {}
        envelope = {
            key: max(s.get(key, 0.0) for s in by_lc.values())
            for key in ("max_displacement_m", "max_tx_m", "max_ty_m", "max_tz_m")
        }
        envelope = {
            key: value
            for key, value in envelope.items()
            if value > 0 or key == "max_displacement_m"
        }
        out: Dict[str, Any] = {"envelope": envelope}
        by_load_case = {lc: s for lc, s in by_lc.items() if lc != "_combined"}
        if by_load_case:
            out["by_load_case"] = by_load_case
        return out

    # ------------------------------------------------------------------
    # Reactions at each support
    # ------------------------------------------------------------------

    # A support further than this inside a member's length is not at its end:
    # the member runs on past it, and its end forces are not the support's
    _END_TOLERANCE = 1e-3

    def _supports(self) -> List[Dict[str, Any]]:
        """The reaction at every support, per load case.

        Forces are the solver's, summed over the nodes the support restrains.
        A node several supports hold is shared among them
        (``_shared_support_nodes()``).
        """
        recorded = getattr(self.model, "support_nodes", None) or {}
        steps = self.parsed_results.get("support_node_forces") or []
        if not isinstance(recorded, dict) or not recorded or not steps:
            return []
        shares = self._shared_support_nodes(recorded)

        def entries(trusted: bool) -> List[Dict[str, Any]]:
            found = []
            for connection in self.model.connections:
                record = recorded.get(connection.id)
                if not record:
                    continue
                found.append(
                    self._support_entry(
                        connection,
                        record,
                        dict(record["nodes"]),
                        steps,
                        trusted,
                        shares.get(connection.id, {}),
                    )
                )
            return found

        # Where the solver's reactions do not balance the loads, those at
        # member ends that hold a rotation are replaced. If the whole then
        # balances, the solver was right at the other supports
        supports = entries(trusted=True)
        if all(
            self._reactions_balance(index)
            or self._supports_balance(supports, index, step["load_case"])
            for index, step in enumerate(steps)
        ):
            return supports
        return entries(trusted=False)

    # The forces at the ends of members are good to about 1 %; with some of
    # the supports' forces taken from there, the whole balances the loads
    # this closely or the solver's figure at another support is wrong too
    _REPLACED_BALANCE_LIMIT = 0.01

    def _shared_support_nodes(
        self, recorded: Dict[str, Dict]
    ) -> Dict[str, Dict[int, Tuple[np.ndarray, np.ndarray]]]:
        """Each support's share of the nodes it holds with other supports.

        Where supports meet (two line supports at a corner, a beam's end
        bearing there), the force at the node is theirs together, and nothing
        in the file says how it divides. It is shared out by what each holds:
        support i takes ``P_i pinv(sum P_j)`` of it, ``P`` the projection onto
        the directions a support holds rigidly, so a direction several hold is
        divided equally among them and one that a single support holds is
        that support's alone. Rotations likewise. Giving the node to the first
        support in the file made a symmetric slab's reactions point-symmetric
        (``3rm``: 100 and 49 kN where RFEM gives 74.6 and 74.6, the mean).

        Returns ``{support id: {node: (force share, moment share)}}`` for the
        nodes held by more than one support; the others are wholly their
        support's.
        """
        holders: Dict[int, List[str]] = {}
        for connection in self.model.connections:
            record = recorded.get(connection.id)
            if not record:
                continue
            for node in record["nodes"]:
                holders.setdefault(node, []).append(connection.id)
        projections = {
            support_id: (
                self._projection(record, "translations", 1),
                self._projection(record, "rotations", 4),
            )
            for support_id, record in recorded.items()
            if record
        }
        shares: Dict[str, Dict[int, Tuple[np.ndarray, np.ndarray]]] = {}
        for node, ids in holders.items():
            if len(ids) < 2:
                continue
            force_sum = np.linalg.pinv(sum(projections[i][0] for i in ids))
            moment_sum = np.linalg.pinv(sum(projections[i][1] for i in ids))
            for support_id in ids:
                hold, turn = projections[support_id]
                shares.setdefault(support_id, {})[node] = (
                    hold @ force_sum,
                    turn @ moment_sum,
                )
        return shares

    def _supports_balance(
        self, supports: List[Dict[str, Any]], step_index: int, case: str
    ) -> bool:
        """Whether the supports' forces balance the loads of one step."""
        loads = self._applied_load_totals
        if not isinstance(loads, list) or step_index >= len(loads):
            return False
        load = np.array(loads[step_index], dtype=float)
        whole = self._force_of_supports(supports, case)
        if whole is None:
            return False
        size = max(float(np.linalg.norm(load)), float(np.linalg.norm(whole)))
        return float(np.linalg.norm(whole + load)) <= max(
            BALANCE_NOISE_N, self._REPLACED_BALANCE_LIMIT * size
        )

    @staticmethod
    def _force_of_supports(
        supports: List[Dict[str, Any]], case: str
    ) -> Optional[np.ndarray]:
        """The forces of all the supports in one load case, added up."""
        whole = np.zeros(3)
        for support in supports:
            values = support.get("by_load_case", {}).get(case)
            if values is None:
                return None
            whole += [values["fx_N"], values["fy_N"], values["fz_N"]]
        return whole

    def _support_entry(
        self,
        connection,
        record: Dict,
        nodes: Dict[int, tuple],
        steps: List[Dict],
        trusted: bool = True,
        shared: Optional[Dict[int, Tuple[np.ndarray, np.ndarray]]] = None,
    ) -> Dict[str, Any]:
        """One support's reactions.

        ``trusted`` says the solver's forces are right at a support that has
        no member end to check them against, in a load case its reactions do
        not balance: see ``_supports``. ``shared`` has its share of the nodes
        it holds with other supports (``_shared_support_nodes()``).
        """
        shared = shared or {}
        edge = getattr(connection, "edge", None)
        face = getattr(connection, "face", None)
        if face is not None:
            kind = "surface"
            position = np.mean(np.array(face, dtype=float), axis=0)
        elif edge is not None and len(edge) == 2:
            kind = "line"
            position = (np.array(edge[0], float) + np.array(edge[1], float)) / 2.0
        else:
            kind = "point"
            position = np.array(connection.position, dtype=float)
        springs = record.get("springs") or []
        # What the support holds rigidly, as projections onto those
        # directions, and what it resists at all, springs included
        rigid = self._projection(record, "translations", 1)
        turn_rigid = self._projection(record, "rotations", 4)
        hold, turn = rigid, turn_rigid
        if springs:
            hold = self._projection(
                {
                    "translations": [r for r in rigid if r.any()]
                    + [s["direction"] for s in springs if s["kind"] == "translation"]
                },
                "translations",
                1,
            )
            turn = self._projection(
                {
                    "rotations": [r for r in turn_rigid if r.any()]
                    + [s["direction"] for s in springs if s["kind"] == "rotation"]
                },
                "rotations",
                4,
            )
        held_rotations = bool(turn_rigid.any())

        entry: Dict[str, Any] = {
            "ifc_guid": getattr(connection, "ifc_guid", None),
            "id": connection.id,
            "type": kind,
            "position_m": [float(v) for v in position],
            "restrained": self._held_names(rigid, turn_rigid, np.eye(3)),
        }
        if springs:
            entry["springs"] = self._spring_conditions(connection, kind)
        entry["forces"] = "solver"
        # The ends of its members are the whole force at a node, not a
        # support's share of it: where it shares one they check nothing
        ends = (
            (None if shared else self._member_ends_at(connection, position, nodes))
            if held_rotations
            else {}
        )
        balanced = all(self._reactions_balance(index) for index in range(len(steps)))
        # The solver is known to go wrong at member ends that hold a
        # rotation; a support with those is not taken on trust
        balanced = balanced or (trusted and not ends)

        # Per load case: the solver's force, the moment of its nodal forces,
        # and what the ends of the members give for both
        solved: List[Tuple[np.ndarray, Optional[np.ndarray]]] = []
        at_ends: List[Optional[Tuple[np.ndarray, np.ndarray]]] = []
        # The solver's forces are not to be trusted at this support
        mistaken = not balanced
        for index, step in enumerate(steps):
            applied = self._loads_on_support_nodes(index)
            applied_moments = self._moments_on_support_nodes(index)
            pushed = self._point_forces_on_support_nodes(index)
            couples = self._support_node_moments(index, nodes) if balanced else None
            force = np.zeros(3)
            moment = np.zeros(3)
            for node, xyz in nodes.items():
                # The solver gives the force inside the structure at the
                # node; the reaction is that less the load applied there
                nodal = np.array(step["forces"].get(node, (0.0, 0.0, 0.0)))
                nodal = nodal - np.array(applied.get(node, (0.0, 0.0, 0.0)))
                for spring in springs:
                    if spring["node"] == node:
                        # The solver's force at a node a spring holds has the
                        # spring's push on it, which is taken from its
                        # displacement instead
                        nodal = nodal - self._spring_push_on_node(
                            spring, step["load_case"]
                        )
                if node in shared:
                    nodal = shared[node][0] @ nodal
                force += nodal
                moment += np.cross(np.array(xyz) - position, nodal)
            for spring in springs:
                pushed_by, turned_by = self._spring_reaction(spring, step["load_case"])
                force += pushed_by
                moment += turned_by + np.cross(
                    np.array(spring["position"], dtype=float) - position, pushed_by
                )
            nodal_moment: Optional[np.ndarray] = moment
            if held_rotations:
                # A node that takes a moment has it in the forces on the
                # nodes it was expanded into, with every moment applied there
                nodal_moment = None
                if couples is not None:
                    nodal_moment = moment.copy()
                    for node in nodes:
                        couple = couples[node] - self._all_moments_on_support_node(
                            index, node
                        )
                        if node in shared:
                            couple = shared[node][1] @ couple
                        nodal_moment += couple
            solved.append((force, nodal_moment))
            if not held_rotations or ends is None:
                at_ends.append(None)
                continue
            end_force = np.zeros(3)
            end_moment = np.zeros(3)
            found = [
                (sign, records[step["load_case"]])
                for sign, records in ends.values()
                if step["load_case"] in records
            ]
            # The elements' forces on the node, less every load applied there;
            # without them the forces at the ends, which have the node's share
            # of the loads along the members already
            on_node = all(rec.get("node_force") is not None for _, rec in found)
            for sign, rec in found:
                arm = np.array(rec["centre"]) - position
                end_force += sign * np.array(rec["node_force" if on_node else "force"])
                end_moment += sign * (
                    np.array(rec["moment"]) + np.cross(arm, np.array(rec["force"]))
                )
            # The support takes that, less a point force or a moment
            # applied at its own node, and only resists what it holds
            loads_there = applied if on_node else pushed
            for node in nodes:
                end_force -= np.array(loads_there.get(node, (0.0, 0.0, 0.0)))
                end_moment -= np.array(applied_moments.get(node, (0.0, 0.0, 0.0)))
            held_force = hold @ end_force
            at_ends.append((held_force, turn @ end_moment))
            apart = float(np.linalg.norm(force - held_force))
            size = max(np.linalg.norm(force), np.linalg.norm(held_force))
            if apart > max(BALANCE_NOISE_N, self._SOLVER_FORCE_TOLERANCE * size):
                mistaken = True

        from_solver = not mistaken and all(m is not None for _, m in solved)
        if not held_rotations and turn.any():
            entry["moments"] = "springs"
        elif not held_rotations:
            entry["moments"] = "none_restrained"
        elif from_solver:
            entry["moments"] = "solver"
        elif ends is not None:
            entry["moments"] = "member_end_forces"
        else:
            entry["moments"] = "not_computed"

        by_load_case: Dict[str, Dict[str, float]] = {}
        for index, step in enumerate(steps):
            force, nodal_moment = solved[index]
            moment = nodal_moment if entry["moments"] != "member_end_forces" else None
            ended = at_ends[index]
            if ended is not None:
                held_force, end_moment = ended
                if moment is None:
                    moment = end_moment
                apart = float(np.linalg.norm(force - held_force))
                size = max(np.linalg.norm(force), np.linalg.norm(held_force))
                if not self._reactions_balance(index) or apart > max(
                    BALANCE_NOISE_N, self._SOLVER_FORCE_TOLERANCE * size
                ):
                    # The solver's force here is wrong (see
                    # ``_reactions_balance``); the member ends' is not
                    force = held_force
                    entry["forces"] = "member_end_forces"
            values = {
                "fx_N": float(force[0]),
                "fy_N": float(force[1]),
                "fz_N": float(force[2]),
            }
            if entry["moments"] != "not_computed" and moment is not None:
                values.update(
                    mx_Nm=float(moment[0]),
                    my_Nm=float(moment[1]),
                    mz_Nm=float(moment[2]),
                )
            values["resultant_N"] = float(np.linalg.norm(force))
            by_load_case[step["load_case"]] = values
        entry["by_load_case"] = by_load_case
        moved = self._prescribed_displacements(connection.id)
        if moved:
            entry["prescribed_displacements"] = {
                "by_load_case": {
                    case: self._displacement_values(vector)
                    for case, vector in moved.items()
                }
            }
        if held_rotations and entry["forces"] == "solver" and not balanced:
            entry["forces"] = "unreliable"

        axes = getattr(connection, "local_axes", None)
        if axes is not None:
            rotation = np.array(axes, dtype=float)
            entry["axes"] = {
                name: [float(v) for v in row] for name, row in zip("xyz", rotation)
            }
            entry["restrained_in_axes"] = self._held_names(rigid, turn_rigid, rotation)
            entry["by_load_case_in_axes"] = {
                case: self._in_axes(values, rotation)
                for case, values in by_load_case.items()
            }
        return entry

    def _prescribed_displacements(self, connection_id: str) -> Dict[str, np.ndarray]:
        """What each load case moves a support by, in global axes.

        Returns ``{load case name: [ux, uy, uz, rx, ry, rz]}`` for the cases
        that move it; the values are those the solver was given.
        """
        if not hasattr(self, "_support_displacements"):
            names = {g.id: g.name for g in self.model.load_groups}
            self._support_displacements = {
                names.get(group_id, group_id): values
                for group_id, values in support_displacement_values(self.model).items()
            }
        moved: Dict[str, np.ndarray] = {}
        for case, values in self._support_displacements.items():
            vector = np.zeros(6)
            for (set_name, dof), value in values.items():
                if set_name == f"BC_{connection_id}":
                    vector[dof - 1] += value
            if np.any(vector):
                moved[case] = vector
        return moved

    @staticmethod
    def _displacement_values(vector: np.ndarray) -> Dict[str, List[float]]:
        return {
            "translation_m": [float(v) for v in vector[:3]],
            "rotation_rad": [float(v) for v in vector[3:]],
        }

    @staticmethod
    def _projection(record: Dict, key: str, first_dof: int) -> np.ndarray:
        """The projection onto the directions a support holds.

        ``record[key]`` has them as rows; a record without it holds the
        global directions of its ``dofs``.
        """
        if key in record:
            rows = np.array(record[key], dtype=float).reshape(-1, 3)
        else:
            rows = np.eye(3)[
                [d - first_dof for d in record["dofs"] if 0 <= d - first_dof < 3]
            ]
        if rows.shape[0] == 0:
            return np.zeros((3, 3))
        _, singular, vh = np.linalg.svd(rows, full_matrices=False)
        basis = vh[singular > 1e-9]
        return basis.T @ basis

    def _spring_reaction(
        self, spring: Dict[str, Any], case: str
    ) -> Tuple[np.ndarray, np.ndarray]:
        """The force and the moment one spring of a support exerts.

        Its node's first translation is what it resists (see
        ``UnifiedCalculixWriter._build_support_springs``): a translation
        along ``direction``, or a rotation about it.

        Returns:
            The force, at the spring's ``position``, and the moment.

        Raises:
            ResultProcessingError: If the solver printed no displacement for
                the spring's node in this load case.
        """
        moved = None
        for step in self.parsed_results.get("spring_node_displacements") or []:
            if step["load_case"] == case:
                moved = step["displacements"].get(spring["spring_node"])
                break
        if moved is None:
            raise ResultProcessingError(
                f"The solver printed no displacement for the spring node "
                f"{spring['spring_node']} of an elastic support in load case "
                f"{case}, so its reaction is not known.",
                code="E-RES-006",
            )
        value = -float(spring["stiffness"]) * float(moved[0])
        direction = np.array(spring["direction"], dtype=float)
        if spring["kind"] == "rotation":
            return np.zeros(3), value * direction
        return value * direction, np.zeros(3)

    def _elastic_correction(self, step_index: int) -> np.ndarray:
        """What the springs add to the solver's total reaction in one step.

        The solver's total is of the forces at ``ALL_BC_NODES``, which has
        the springs' own nodes, where it prints each spring's force along
        the first global axis. Those are taken off and the springs' forces
        added from their displacements, and at a node a spring holds that
        is also held rigidly, what the spring's equation pushes it with
        (``_spring_push_on_node``) is taken off the solver's force there.
        """
        total = np.zeros(3)
        recorded = getattr(self.model, "support_nodes", None) or {}
        steps = self.parsed_results.get("support_node_forces") or []
        if not isinstance(recorded, dict) or step_index >= len(steps):
            return total
        step = steps[step_index]
        for record in recorded.values():
            for spring in record.get("springs") or []:
                total += self._spring_reaction(spring, step["load_case"])[0]
                # The solver prints the spring's own force at its node, along
                # the node's first axis, whatever the spring's direction
                total -= np.array(
                    step["forces"].get(spring["spring_node"], (0.0, 0.0, 0.0))
                )
                if spring["node"] in record["nodes"]:
                    total -= self._spring_push_on_node(spring, step["load_case"])
        return total

    def _spring_push_on_node(self, spring: Dict[str, Any], case: str) -> np.ndarray:
        """The force the equation of a spring puts on the node it holds.

        That of a translational spring is the spring's force. A rotational
        one acts through an arm, and the equation pushes the node across the
        arm and the tip back, a couple; the node's share is the moment over
        the arm's length.
        """
        force, moment = self._spring_reaction(spring, case)
        if spring["kind"] != "rotation":
            return force
        across = np.array(spring["across"], dtype=float)
        size = float(np.dot(moment, np.array(spring["direction"], dtype=float)))
        return -size / float(spring["arm_length"]) * across

    def _spring_conditions(self, connection, kind: str) -> List[Dict[str, Any]]:
        """The springs of a support as its condition gives them, in global axes."""
        from ..analysis.boundary_condition_handling import support_springs

        per = {"point": "", "line": "/m", "surface": "/m2"}[kind]
        translations, rotations = support_springs(connection)
        return [
            {
                "kind": name,
                "direction": [float(v) for v in direction],
                "stiffness": float(stiffness),
                "unit": unit + per,
            }
            for name, unit, found in (
                ("translation", "N/m", translations),
                ("rotation", "N*m/rad", rotations),
            )
            for direction, stiffness in found
        ]

    @staticmethod
    def _held_names(hold: np.ndarray, turn: np.ndarray, axes: np.ndarray) -> List[str]:
        """Which of three axes a support holds outright, as tx .. rz."""
        return [
            kind + name
            for kind, projection in (("t", hold), ("r", turn))
            for name, axis in zip("xyz", axes)
            if float(axis @ projection @ axis) > 1.0 - 1e-6
        ]

    # The force at a support that holds a rotation is also known from the
    # ends of its members, to about 1 %. Further apart than this, the
    # solver's figure is taken to be wrong.
    _SOLVER_FORCE_TOLERANCE = 0.03

    def _reactions_balance(self, step_index: int) -> bool:
        """Whether the solver's reactions balance the loads of one step.

        They have to. CalculiX 2.21 and earlier misreport the force at a
        support that holds a member's rotation: the same input gives the same
        displacements as 2.23, and reactions that are wrong by anything up to
        the size of the load. The errors of two supports can cancel, so each
        such support is also checked against the ends of its members.
        """
        totals = [
            r
            for r in self.parsed_results.get("reaction", [])
            if getattr(r, "reference_element", None) == "TOTAL"
        ]
        loads = self._applied_load_totals
        if (
            not isinstance(loads, list)
            or step_index >= len(loads)
            or step_index >= len(totals)
        ):
            return True
        applied = self._loads_on_support_nodes(step_index).values()
        load = loads[step_index]
        elastic = self._elastic_correction(step_index)
        reaction = [
            value - sum(node_load[axis] for node_load in applied) + elastic[axis]
            for axis, value in enumerate(totals[step_index].get_forces())
        ]
        imbalance = math.sqrt(sum((r + a) ** 2 for r, a in zip(reaction, load)))
        size = max(
            math.sqrt(sum(v * v for v in load)),
            math.sqrt(sum(v * v for v in reaction)),
        )
        return imbalance <= max(BALANCE_NOISE_N, BALANCE_LIMIT * size)

    def _loads_on_support_nodes(self, step_index: int) -> Dict[int, List[float]]:
        """Forces applied directly at support nodes in one step, by node."""
        recorded = self._support_node_loads
        if not isinstance(recorded, list) or step_index >= len(recorded):
            return {}
        return {node: list(load[:3]) for node, load in recorded[step_index].items()}

    def _moments_on_support_nodes(self, step_index: int) -> Dict[int, List[float]]:
        """Moments applied directly at support nodes in one step, by node."""
        recorded = self._support_node_loads
        if not isinstance(recorded, list) or step_index >= len(recorded):
            return {}
        return {
            node: list(load[3:6])
            for node, load in recorded[step_index].items()
            if len(load) >= 6
        }

    def _support_node_moments(
        self, step_index: int, nodes: Dict[int, tuple]
    ) -> Optional[Dict[int, np.ndarray]]:
        """The moment the solver's forces give at each of a support's nodes.

        About the node itself, from the forces on the nodes it was expanded
        into (``ResultsParser.parse_support_node_moments``). None unless
        every node has one.
        """
        steps = self.parsed_results.get("support_node_moments") or []
        if step_index >= len(steps):
            return None
        moments = steps[step_index]["moments"]
        if not nodes or any(node not in moments for node in nodes):
            return None
        return {node: np.array(moments[node], dtype=float) for node in nodes}

    def _all_moments_on_support_node(self, step_index: int, node: int) -> np.ndarray:
        """Every moment applied at a support node in one step.

        Point moments and the node's share of moments per length: the forces
        on the node's expanded nodes have neither where the support holds the
        rotation, and both where it does not.
        """
        recorded = self._support_node_loads
        if not isinstance(recorded, list) or step_index >= len(recorded):
            return np.zeros(3)
        load = list(recorded[step_index].get(node, ()))
        load += [0.0] * (9 - len(load))
        return np.array(load[3:6]) + np.array(load[6:9])

    def _point_forces_on_support_nodes(self, step_index: int) -> Dict[int, List[float]]:
        """Point forces applied directly at support nodes in one step.

        Without a node's share of the loads along its members: the section
        forces at the end of a member have those, and have nothing of a
        point load that the support takes.
        """
        recorded = self._support_node_loads
        if not isinstance(recorded, list) or step_index >= len(recorded):
            return {}
        return {
            node: list(load[9:12])
            for node, load in recorded[step_index].items()
            if len(load) >= 12
        }

    @staticmethod
    def _in_axes(values: Dict[str, float], rotation: np.ndarray) -> Dict[str, float]:
        """The components of a reaction along three given axes."""
        turned: Dict[str, float] = {}
        for keys in (("fx_N", "fy_N", "fz_N"), ("mx_Nm", "my_Nm", "mz_Nm")):
            if keys[0] not in values:
                continue
            vector = rotation @ np.array([values[key] for key in keys])
            turned.update({key: float(v) for key, v in zip(keys, vector)})
        return turned

    def _member_ends_at(
        self, connection, position: np.ndarray, nodes: Iterable[int] = ()
    ) -> Optional[Dict]:
        """The member ends a support holds, for its reaction moments.

        Those of the members it names, and of every member with an element at
        one of its nodes: the solver's force there has theirs too, a member
        tied to a node the support holds as much as one sharing it
        (``aiz.107``; it was once taken for the solver's mistake and replaced
        by the support's own member alone).

        Returns ``{member_id: (sign, {load_case: record})}`` with the section
        force record of the end cross-section nearest the support and the sign
        that turns it into what the support exerts on the member: the record
        is what the part beyond the cross-section exerts on the part before,
        so +1 at a member's far end and -1 at its start. The record has
        ``node_force`` as well (``_node_force()``) where its element is on a
        node of the support itself.

        None when the moments cannot be had this way: the support connects no
        member, a member that is not a curve member, has no section forces
        or is tied to a surface member, or one that runs on past the support.
        """
        member_ids = list(getattr(connection, "connected_members", None) or [])
        if not member_ids:
            return None
        at_nodes = getattr(self.model, "support_node_elements", None) or {}
        owners = getattr(self.model, "analysis_element_to_member", None) or {}
        on_support = {e for n in nodes for e in at_nodes.get(n, (None, {}))[1]}
        for node in nodes:
            for element in at_nodes.get(node, (None, {}))[1]:
                member_id = owners.get(element)
                if member_id is not None and member_id not in member_ids:
                    member_ids.append(member_id)
        ends: Dict[str, tuple] = {}
        for member_id in member_ids:
            member = self.model.get_member(member_id)
            if member is None or getattr(member, "entity_type", None) != "curve":
                return None
            # Tied to a surface along its length, a member has its share of
            # the force only, and the surface brings the rest to the support
            if getattr(member, "tied_to_surface_members", None):
                return None
            elem_ids = set(getattr(member, "analysis_element_ids", []))
            by_case = {
                case: placed
                for case, records in self._member_records(elem_ids, member).items()
                if (placed := [r for r in records if "distance" in r and "moment" in r])
            }
            if not by_case:
                return None
            geometry = getattr(member, "geometry", None)
            try:
                start = np.array(geometry[0], dtype=float)
                along = np.array(geometry[-1], dtype=float) - start
                along = along / np.linalg.norm(along)
            except (TypeError, ValueError, IndexError):
                return None
            # Where the support is along the member; an end zone or an
            # eccentricity moves it sideways or beyond an end, never inside
            station = float(np.dot(position - start, along))
            sign = None
            chosen: Dict[str, Dict] = {}
            for case, records in by_case.items():
                first = min(records, key=lambda r: r["distance"])
                last = max(records, key=lambda r: r["distance"])
                if (
                    first["distance"] + self._END_TOLERANCE
                    < station
                    < last["distance"] - self._END_TOLERANCE
                ):
                    return None
                at_start = abs(station - first["distance"]) <= abs(
                    station - last["distance"]
                )
                sign = -1.0 if at_start else 1.0
                end = first if at_start else last
                chosen[case] = dict(end)
                # A link between the element and the support's node has the
                # end's loads on a node of the element's own
                if end.get("element_id") in on_support:
                    chosen[case]["node_force"] = self._node_force(end, records)
            ends[member_id] = (sign, chosen)
        return ends

    @staticmethod
    def _node_force(end: Dict, records: List[Dict]) -> Optional[np.ndarray]:
        """What the element at a member's end puts on its end node.

        The force integrated at the end of a quadratic element is the node's
        only where the load is the same all along the element: under one
        that varies it is out by the load on the end node less a quarter of
        that on the middle one (``94g.55``). The force is a straight line
        along the element, ``a`` at its middle and ``a + b`` at the end, and
        the element's own shape functions make that ``a + 2 b / 3`` on the
        node, whatever the load. None for an element with no cross-section
        at its middle.
        """
        for record in records:
            if (
                record.get("position") == 0.0
                and record.get("element_id") == end.get("element_id")
                and "force" in record
            ):
                middle = np.array(record["force"], dtype=float)
                line_end = np.array(end.get("line_force", end["force"]), dtype=float)
                return middle + 2.0 / 3.0 * (line_end - middle)
        return None

    # ------------------------------------------------------------------
    # Global reactions
    # ------------------------------------------------------------------

    def _global_reactions(
        self, supports: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """The whole reaction of each load case.

        Args:
            supports: What ``_supports()`` returned, when it has been called
                already.
        """
        reaction_results = self.parsed_results.get("reaction", [])
        if not reaction_results:
            return {}

        totals = [r for r in reaction_results if r.reference_element == "TOTAL"]
        if not totals:
            return {}
        if supports is None:
            supports = self._supports()

        def _entry(index: int, case: str) -> Dict[str, Any]:
            # The solver's total is of the forces inside the structure at
            # the support nodes: a load applied at one of them in a
            # restrained direction is missing from it, and has to be taken
            # off to get the reaction (see ``_StepLoadRecorder``)
            applied = self._loads_on_support_nodes(index).values()
            elastic = self._elastic_correction(index)
            forces = [
                value - sum(load[axis] for load in applied) + float(elastic[axis])
                for axis, value in enumerate(totals[index].get_forces())
            ]
            # Where the solver's total does not balance the loads and the
            # supports it had wrong could all be replaced, the total is that
            # of the supports. One that balances is kept: the errors of two
            # supports can cancel, and it is then exact where theirs is not
            source = "solver"
            kinds = {support["forces"] for support in supports}
            if (
                "member_end_forces" in kinds
                and "unreliable" not in kinds
                and not self._reactions_balance(index)
            ):
                whole = self._force_of_supports(supports, case)
                if whole is not None and self._supports_balance(supports, index, case):
                    forces = [float(v) for v in whole]
                    source = "supports"
            entry: Dict[str, Any] = {
                "forces": source,
                "fx_N": forces[0],
                "fy_N": forces[1],
                "fz_N": forces[2],
            }
            moment = self._moment_about_origin(supports, case)
            if moment is not None:
                entry.update(
                    mx_Nm=float(moment[0]),
                    my_Nm=float(moment[1]),
                    mz_Nm=float(moment[2]),
                )
            entry["resultant_N"] = math.sqrt(sum(f * f for f in forces))
            loads = self._applied_load_totals
            if isinstance(loads, list) and index < len(loads):
                load = loads[index]
                entry["applied_load_N"] = [float(v) for v in load]
                entry["imbalance_N"] = math.sqrt(
                    sum((f + a) ** 2 for f, a in zip(forces, load))
                )
            turning = self._applied_load_moments
            if (
                moment is not None
                and isinstance(turning, list)
                and index < len(turning)
                and turning[index] is not None
            ):
                entry["applied_moment_Nm"] = [float(v) for v in turning[index]]
                entry["moment_imbalance_Nm"] = float(
                    np.linalg.norm(moment + np.array(turning[index], dtype=float))
                )
            # The load as written against the file's (7fo); a combination's
            # are those of its cases
            if not self._for_a_combination:
                conversion = load_conversion(self.model, index)
                if conversion is not None:
                    entry["load_conversion"] = conversion
                weight = self_weight_conversion(self.model, index)
                if weight is not None:
                    entry["self_weight_conversion"] = weight
            return entry

        names = [
            r.metadata.get("load_case", f"step_{i + 1}") for i, r in enumerate(totals)
        ]
        by_load_case = {name: _entry(i, name) for i, name in enumerate(names)}
        reactions: Dict[str, Any] = {"by_load_case": by_load_case}
        # One load case: its total is the total. With several there is no
        # single figure, since each case is analysed on its own.
        if len(totals) == 1:
            reactions["total"] = _entry(0, names[0])
        return reactions

    @staticmethod
    def _moment_about_origin(
        supports: List[Dict[str, Any]], case: str
    ) -> Optional[np.ndarray]:
        """The moment of the reactions of one load case about the origin.

        Each support's moment, and that of its force at the support's
        position. None when a support has no moment, or there is no support
        to add up: the solver has no figure of its own for this.
        """
        if not supports:
            return None
        moment = np.zeros(3)
        for support in supports:
            values = support.get("by_load_case", {}).get(case)
            if values is None or "mx_Nm" not in values:
                return None
            force = [values["fx_N"], values["fy_N"], values["fz_N"]]
            moment += np.cross(np.array(support["position_m"], dtype=float), force)
            moment += [values["mx_Nm"], values["my_Nm"], values["mz_Nm"]]
        return moment
