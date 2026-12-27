"""The whole load of each load case as the IFC file states it (7fo).

The writer records what CalculiX is given (``StructuralModel.applied_action_totals``);
this works the same out from the file's actions, by another route, so that a load
lost, doubled, moved or scaled between the two shows when they are compared
(``W-LOD-014``). The route is apart from ``LoadsExtractor``: the load cases and the
actions in them, their values, the units of loads, a load case's Coefficient,
projected lengths and areas, how a value is spread along a member and where a point
load acts are read here again from the file. What is shared is the reading of the
items themselves (a member's ends, a face's corners and openings, an item's local
axes, from the extracted members and connections), the unit scales the file declares
(``Extractor._get_unit_scales()``) and the placement helpers of ``entity_identifier``:
an error there would show in both and is not what this looks for.

Each action is counted as a force and its moment about the origin of the global axes:

* a point force at its point, with its moments;
* a force per length times the length of its member (as seen along the force where
  the action says PROJECTED_LENGTH), at the centroid of its distribution: a half
  wave by its mean, a LINEAR or POLYGONAL configuration piece by piece, a DISCRETE
  one as its point forces;
* a force per area times the area of its face less the openings (as seen along the
  force where projected), at the face's centroid; a BILINEAR one, the plane through
  its three values, integrated over the face less the openings, and a DISCRETE one
  as its point forces, at their locations in the face's axes.

Self-weight is counted apart (``h0j``): ``member_masses()`` weighs each member as
the file gives it, its length times its section's area or its face less the
openings times its thickness, times its material's density, and each load case
has the acceleration its SelfWeightCoefficients and Coefficient give it, read here
again. The section's area and the density are the extracted ones: what is checked
is how the writer turns them into the solver's elements, sections and materials
(``analysis/input_mass.py`` reads them back from the input file). Temperature and
support displacement give no load. An action of any other kind is not counted and
named, and the load case it is in is not compared.

A load combination's factors are read again too (``hhi``), by another route than
``LoadsExtractor.extract_load_combinations()``: up from each load case through
the groups it is assigned to, instead of down from each combination
(``load_combination_factors()``).
"""

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from ..analysis.boundary_condition_handling import STANDARD_GRAVITY, _surface_axes
from ..domain.structural_member import LoadTransferSurface
from .analysis_models import _actions, acted_on
from .entity_identifier import (
    get_item_transformation,
    get_representation,
    get_transformation,
    transform_vectors,
)
from .loads_extractor import (
    _analysis_models,
    _shared_placement,
    global_axes_placement,
    is_load_case_entity,
)

_FORCES = ("ForceX", "ForceY", "ForceZ")
_MOMENTS = ("MomentX", "MomentY", "MomentZ")
_LINEAR_FORCES = ("LinearForceX", "LinearForceY", "LinearForceZ")
_LINEAR_MOMENTS = ("LinearMomentX", "LinearMomentY", "LinearMomentZ")
_PLANAR_FORCES = ("PlanarForceX", "PlanarForceY", "PlanarForceZ")
# The mean of a half wave as a share of its peak
_HALF_WAVE_MEANS = {"SINUS": 2.0 / np.pi, "PARABOLA": 2.0 / 3.0}
# Loads that put no force on the structure
_NO_FORCE = (
    "IfcStructuralLoadTemperature",
    "IfcStructuralLoadSingleDisplacement",
)


class _NotCounted(Exception):
    """An action this does not count."""


class _Scales:
    """The SI factor of each kind of load value, as the file declares it, else made
    of its force and length units."""

    def __init__(self, unit_scales: Dict[str, float]):
        self.length = unit_scales.get("LENGTHUNIT", 1.0)
        force = unit_scales.get("FORCEUNIT", 1.0)
        self.force = force
        self.torque = unit_scales.get("TORQUEUNIT", force * self.length)
        self.linear_force = unit_scales.get("LINEARFORCEUNIT", force / self.length)
        self.linear_moment = unit_scales.get("LINEARMOMENTUNIT", force)
        self.planar_force = unit_scales.get("PLANARFORCEUNIT", force / self.length**2)


def _values(load: Any, names: Tuple[str, str, str]) -> np.ndarray:
    return np.array([float(getattr(load, name, None) or 0.0) for name in names])


def _polygon(points: List[List[float]]) -> Tuple[np.ndarray, np.ndarray]:
    """The vector area of a plane polygon and its centroid."""
    corners = np.array(points, dtype=float)
    first = corners[0]
    area = np.zeros(3)
    for a, b in zip(corners[1:-1], corners[2:]):
        area += np.cross(a - first, b - first) / 2.0
    size = float(np.linalg.norm(area))
    if size < 1e-30:
        return area, corners.mean(axis=0)
    normal = area / size
    weighted = np.zeros(3)
    for a, b in zip(corners[1:-1], corners[2:]):
        signed = float(np.cross(a - first, b - first) @ normal) / 2.0
        weighted += signed * (first + a + b) / 3.0
    return area, weighted / size


class _Counter:
    """Counts the actions of one file over the members of its extracted model."""

    def __init__(self, domain_model: Any, unit_scales: Dict[str, float]):
        self.model = domain_model
        self.scales = _Scales(unit_scales)

    # -- items ------------------------------------------------------------

    def _item(self, item: Any) -> Any:
        """The extracted member or load-transfer surface of an item."""
        member = self.model.get_member(item.GlobalId)
        if member is None and hasattr(self.model, "get_load_transfer_surface"):
            member = self.model.get_load_transfer_surface(item.GlobalId)
        return member

    def _member(self, item: Any, kind: str) -> Any:
        member = self._item(item)
        if member is None or getattr(member, "entity_type", None) != kind:
            raise _NotCounted(f"it acts on {item.GlobalId}, not a {kind} member")
        return member

    def _local_axes(self, item: Any) -> np.ndarray:
        """An item's local axes, as rows in global axes."""
        member = self._item(item)
        axes = None
        if member is not None:
            axes = getattr(member, "local_axis", None)
            if axes is None:
                axes = _surface_axes(member)
        else:
            connection = self.model.get_connection(item.GlobalId)
            if connection is not None:
                axes = getattr(connection, "local_axes", None)
                if axes is None and getattr(connection, "edge", None) is None:
                    return np.eye(3)
        if axes is None:
            raise _NotCounted(f"its item {item.GlobalId} has no local axes")
        axes = np.array(axes, dtype=float)
        if axes.shape != (3, 3):
            raise _NotCounted(f"its item {item.GlobalId} has no local axes")
        return axes

    def _to_global(self, action: Any, item: Any, vector: np.ndarray) -> np.ndarray:
        if getattr(action, "GlobalOrLocal", None) == "LOCAL_COORDS":
            return self._local_axes(item).T @ vector
        transformation = get_transformation(global_axes_placement(action))
        if not transformation:
            return vector
        return np.array(
            transform_vectors(
                [list(vector)], transformation, include_translation=False
            )[0],
            dtype=float,
        )

    def _point(self, action: Any, item: Any) -> np.ndarray:
        """Where a point action acts: its own vertex, else its item's."""
        for owner in (action, item):
            rep = get_representation(owner, "Vertex")
            for vertex in getattr(rep, "Items", None) or []:
                coords = getattr(
                    getattr(vertex, "VertexGeometry", None), "Coordinates", None
                )
                if coords:
                    padded = [float(c) * self.scales.length for c in coords] + [
                        0.0,
                        0.0,
                    ]
                    return np.array(
                        transform_vectors(
                            [padded[:3]],
                            get_item_transformation(owner, self.scales.length),
                        )[0],
                        dtype=float,
                    )
        raise _NotCounted("it has no point to act at")

    # -- actions ----------------------------------------------------------

    def resultant(self, action: Any) -> Tuple[np.ndarray, np.ndarray, float]:
        """Force and moment about the origin of an action, in N and N·m, and the
        part of the force applied at points (which may be moved to a node)."""
        item = acted_on(action)
        if item is None:
            raise _NotCounted("it acts on no item")
        load = action.AppliedLoad
        if load is None:
            raise _NotCounted("it has no AppliedLoad")
        if any(load.is_a(kind) for kind in _NO_FORCE):
            return np.zeros(3), np.zeros(3), 0.0
        distribution = getattr(action, "PredefinedType", None) or "CONST"
        if load.is_a("IfcStructuralLoadConfiguration") and distribution == "CONST":
            values = load.Values or ()
            if len(values) == 1 and not load.Locations:
                load = values[0]
        if action.is_a("IfcStructuralPointAction"):
            return self._point_action(action, item, load)
        if action.is_a("IfcStructuralCurveAction"):
            return self._curve_action(action, item, load, distribution)
        if action.is_a("IfcStructuralSurfaceAction"):
            if distribution in ("BILINEAR", "DISCRETE"):
                return self._varying_surface_action(action, item, load, distribution)
            return self._surface_action(action, item, load)
        raise _NotCounted(f"it is an {action.is_a()}")

    def _point_force(
        self, action: Any, item: Any, load: Any, where: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        if not load.is_a("IfcStructuralLoadSingleForce"):
            raise _NotCounted(f"its point load is an {load.is_a()}")
        force = self._to_global(
            action, item, _values(load, _FORCES) * self.scales.force
        )
        moment = self._to_global(
            action, item, _values(load, _MOMENTS) * self.scales.torque
        )
        return force, moment + np.cross(where, force)

    def _point_action(self, action, item, load):
        force, moment = self._point_force(action, item, load, self._point(action, item))
        return force, moment, float(np.linalg.norm(force))

    def _curve_action(self, action, item, load, distribution):
        connection = self.model.get_connection(item.GlobalId)
        if getattr(connection, "edge", None) is not None:
            # Along a curve connection (connection_loads.py)
            start, end = (np.array(p, dtype=float) for p in connection.edge)
        else:
            member = self._member(item, "curve")
            points = np.array(member.geometry, dtype=float)
            start, end = points[0], points[-1]
        axis = end - start
        length = float(np.linalg.norm(axis))
        if length < 1e-12:
            raise _NotCounted(f"its member {item.GlobalId} has no length")
        tangent = axis / length
        projected = getattr(action, "ProjectedOrTrue", None) == "PROJECTED_LENGTH"

        def per_length(value: Any) -> np.ndarray:
            if not value.is_a("IfcStructuralLoadLinearForce"):
                raise _NotCounted(f"its load along the member is an {value.is_a()}")
            force = self._to_global(
                action, item, _values(value, _LINEAR_FORCES) * self.scales.linear_force
            )
            size = float(np.linalg.norm(force))
            if projected and size > 0.0:
                along = float(force @ tangent) / size
                force = force * np.sqrt(max(0.0, 1.0 - along * along))
            return force

        if load.is_a("IfcStructuralLoadConfiguration"):
            values = list(load.Values or ())
            if load.Locations is not None:
                places = [float(at[0]) * self.scales.length for at in load.Locations]
            elif len(values) == 2:
                places = [0.0, length]
            else:
                raise _NotCounted("its values have no locations")
            if distribution == "DISCRETE":
                force, moment, at_points = np.zeros(3), np.zeros(3), 0.0
                for value, place in zip(values, places):
                    f, m = self._point_force(
                        action, item, value, start + tangent * place
                    )
                    force, moment = force + f, moment + m
                    at_points += float(np.linalg.norm(f))
                return force, moment, at_points
            if distribution not in ("LINEAR", "POLYGONAL"):
                raise _NotCounted(f"its distribution is {distribution}")
            forces = [per_length(value) for value in values]
            force, moment = np.zeros(3), np.zeros(3)
            for (a, wa), (b, wb) in zip(
                zip(places, forces), zip(places[1:], forces[1:])
            ):
                step = b - a
                force += (wa + wb) * step / 2.0
                # ∫ s w(s) ds over the piece, w linear from wa at a to wb at b
                first = step * (a * (2.0 * wa + wb) + b * (wa + 2.0 * wb)) / 6.0
                moment += np.cross(start, (wa + wb) * step / 2.0) + np.cross(
                    tangent, first
                )
            return force, moment, 0.0

        share = 1.0
        if distribution in _HALF_WAVE_MEANS:
            share = _HALF_WAVE_MEANS[distribution]
        elif distribution != "CONST":
            raise _NotCounted(f"its distribution is {distribution} with one value")
        force = per_length(load) * length * share
        turning = (
            self._to_global(
                action, item, _values(load, _LINEAR_MOMENTS) * self.scales.linear_moment
            )
            * length
        )
        middle = (start + end) / 2.0
        return force, turning + np.cross(middle, force), 0.0

    def _surface_action(self, action, item, load):
        if not load.is_a("IfcStructuralLoadPlanarForce"):
            raise _NotCounted(f"its load over the face is an {load.is_a()}")
        member = self._member(item, "surface")
        geometry = member.geometry
        if isinstance(geometry, dict):
            boundaries = geometry.get("boundaries") or []
            geometry = boundaries[0] if boundaries else []
        area, centroid = _polygon(geometry)
        first_moment = float(np.linalg.norm(area)) * centroid
        size = float(np.linalg.norm(area))
        for hole in getattr(member, "holes", None) or []:
            hole_area, hole_centroid = _polygon(hole)
            hole_size = float(np.linalg.norm(hole_area))
            size -= hole_size
            first_moment = first_moment - hole_size * hole_centroid
        if size <= 0.0:
            raise _NotCounted(f"its face {item.GlobalId} has no area")
        centroid = first_moment / size
        force = self._to_global(
            action, item, _values(load, _PLANAR_FORCES) * self.scales.planar_force
        )
        if getattr(action, "ProjectedOrTrue", None) == "PROJECTED_LENGTH":
            magnitude = float(np.linalg.norm(force))
            normal = area / float(np.linalg.norm(area))
            if magnitude > 0.0:
                force = force * abs(float(force @ normal)) / magnitude
        force = force * size
        return force, np.cross(centroid, force), 0.0

    def _surface_frame(self, member: Any, item: Any) -> Tuple[np.ndarray, np.ndarray]:
        """Origin and local axes (rows) of a surface member, where locations on
        it are measured."""
        axes = _surface_axes(member)
        origin = getattr(member, "origin", None)
        if axes is None or origin is None:
            raise _NotCounted(f"its face {item.GlobalId} has no local axes")
        return np.array(origin, dtype=float), np.array(axes, dtype=float)

    def _varying_surface_action(self, action, item, load, distribution):
        """A BILINEAR action as the plane through its three values over the face
        less its openings; a DISCRETE one as its point forces."""
        member = self._member(item, "surface")
        if not load.is_a("IfcStructuralLoadConfiguration") or not load.Locations:
            raise _NotCounted(f"its {distribution} load has no locations")
        origin, axes = self._surface_frame(member, item)
        places = [
            origin
            + float(at[0]) * self.scales.length * axes[0]
            + float(at[1]) * self.scales.length * axes[1]
            for at in load.Locations
        ]
        values = list(load.Values or ())
        if distribution == "DISCRETE":
            force, moment = np.zeros(3), np.zeros(3)
            for value, place in zip(values, places):
                f, m = self._point_force(action, item, value, place)
                force, moment = force + f, moment + m
            # Shared out by shape functions: the moment as well as the force
            return force, moment, 0.0

        if len(values) != 3 or not all(
            v.is_a("IfcStructuralLoadPlanarForce") for v in values
        ):
            raise _NotCounted("its BILINEAR load is not three planar forces")
        geometry = member.geometry
        if isinstance(geometry, dict):
            boundaries = geometry.get("boundaries") or []
            geometry = boundaries[0] if boundaries else []
        outline_area, _ = _polygon(geometry)
        normal = outline_area / float(np.linalg.norm(outline_area))
        forces = [
            self._to_global(
                action, item, _values(value, _PLANAR_FORCES) * self.scales.planar_force
            )
            for value in values
        ]
        if getattr(action, "ProjectedOrTrue", None) == "PROJECTED_LENGTH":
            forces = [
                f * abs(float(f @ normal)) / size if (size := np.linalg.norm(f)) else f
                for f in forces
            ]
        # The load at p is c0 + c1 u + c2 v, u and v along the face's axes
        local = np.array([[1.0, *((p - origin) @ axes[:2].T)] for p in places])
        coefficients = np.linalg.solve(local, np.array(forces))

        def load_at(point: np.ndarray) -> np.ndarray:
            u, v = (point - origin) @ axes[:2].T
            return coefficients[0] + u * coefficients[1] + v * coefficients[2]

        force, moment = np.zeros(3), np.zeros(3)
        loops = [(geometry, 1.0)] + [
            (hole, -1.0) for hole in getattr(member, "holes", None) or []
        ]
        for loop, sense in loops:
            corners = np.array(loop, dtype=float)
            loop_force, loop_moment, loop_area = np.zeros(3), np.zeros(3), 0.0
            for a, b in zip(corners[1:-1], corners[2:]):
                c = corners[0]
                signed = float(np.cross(a - c, b - c) @ normal) / 2.0
                loop_area += signed
                # Midpoints of the sides: exact for the quadratic p × load(p)
                for p in ((c + a) / 2.0, (a + b) / 2.0, (b + c) / 2.0):
                    w = load_at(p)
                    loop_force += signed / 3.0 * w
                    loop_moment += signed / 3.0 * np.cross(p, w)
            # Each loop as a positive area, the openings taken away
            orientation = sense * (1.0 if loop_area >= 0.0 else -1.0)
            force += orientation * loop_force
            moment += orientation * loop_moment
        return force, moment, 0.0


def load_case_totals(
    ifc: Any, domain_model: Any, unit_scales: Dict[str, float]
) -> Dict[str, Dict[str, Any]]:
    """The whole load of each load case of the model, as the file states it.

    Args:
        ifc: The IFC file.
        domain_model: The extracted model: its load cases say which of the file's
            are analysed, its members and connections where the actions act.
        unit_scales: The SI factors of the units the file declares.

    Returns:
        ``{load case GlobalId, or "" for every load group of a model with no
        load case: {"force_N": [fx, fy, fz], "moment_Nm": [mx, my, mz],
        "scale_N": sum of the sizes of the actions' forces, "point_force_N": that of
        the forces applied at points, "not_counted": [(GlobalId, why)]}}``, the
        Coefficient of the load case included, and for a load case
        "self_weight_acceleration": ``[ax, ay, az]`` in m/s², the members' weight
        it includes (self-weight asked for with --gravity is not the file's).
    """
    counter = _Counter(domain_model, unit_scales)
    groups = []
    for group in getattr(domain_model, "load_groups", None) or []:
        try:
            groups.append((group, ifc.by_guid(group.id)))
        except RuntimeError:
            continue
    totals: Dict[str, Dict[str, Any]] = {}
    cases = [(group, entity) for group, entity in groups if group.is_load_case]
    for group, entity in cases:
        coefficient = 1.0 if entity.Coefficient is None else float(entity.Coefficient)
        totals[group.id] = _total(counter, _actions(entity), coefficient)
        # In the axes of the analysis model's SharedPlacement
        shares = getattr(entity, "SelfWeightCoefficients", None) or (0.0, 0.0, 0.0)
        shares = transform_vectors(
            [[float(share) for share in shares]],
            get_transformation(_shared_placement(_analysis_models(entity))),
            include_translation=False,
        )[0]
        totals[group.id]["self_weight_acceleration"] = [
            STANDARD_GRAVITY * coefficient * float(share) for share in shares
        ]
    if not cases and groups:
        # The writer's one step of every load group (``_write_analysis_steps``).
        # An action in no load group is not applied, and W-LOD-002 says so
        actions = [action for _, entity in groups for action in _actions(entity)]
        totals[""] = _total(counter, actions, 1.0)
    return totals


def load_combination_factors(
    ifc: Any, domain_model: Any
) -> Dict[str, Dict[str, float]]:
    """The factor of each load case in each load combination, read again.

    From each load case of the model up through the load groups it is
    assigned to (``HasAssignments``), to the load combinations above them:
    an ``IfcRelAssignsToGroupByFactor`` gives its ``Factor``, any other
    assignment 1; a load group passed through on the way (IFC2X3's
    LOAD_COMBINATION_GROUP, RFEM's LOAD_GROUP terms) its ``Coefficient``; the
    combination its own. A load case reached more than one way has its factors
    added. A load case grouped by another load case is that one's: the way up
    stops at a load case.

    Args:
        ifc: The IFC file.
        domain_model: The extracted model: its load cases and combinations.

    Returns:
        ``{combination GlobalId: {load case GlobalId: factor}}`` for each of the
        model's combinations; a load case's own Coefficient is not in the
        factor, being in its results.
    """
    combinations = {
        combination.id for combination in getattr(domain_model, "load_combinations", [])
    }
    factors: Dict[str, Dict[str, float]] = {key: {} for key in combinations}
    for group in getattr(domain_model, "load_groups", None) or []:
        if not group.is_load_case:
            continue
        try:
            case = ifc.by_guid(group.id)
        except RuntimeError:
            continue
        # (entity, factor so far, GlobalIds passed through)
        pending = [(case, 1.0, (case.GlobalId,))]
        while pending:
            entity, factor, path = pending.pop()
            for rel in getattr(entity, "HasAssignments", None) or ():
                if not rel.is_a("IfcRelAssignsToGroup"):
                    continue
                above = rel.RelatingGroup
                if (
                    above is None
                    or not above.is_a("IfcStructuralLoadGroup")
                    or above.GlobalId in path
                    or is_load_case_entity(above)
                ):
                    continue
                share = factor
                if rel.is_a("IfcRelAssignsToGroupByFactor"):
                    share *= float(rel.Factor)
                coefficient = getattr(above, "Coefficient", None)
                share *= 1.0 if coefficient is None else float(coefficient)
                if above.PredefinedType == "LOAD_COMBINATION":
                    if above.GlobalId in factors:
                        found = factors[above.GlobalId]
                        found[group.id] = found.get(group.id, 0.0) + share
                else:
                    pending.append((above, share, path + (above.GlobalId,)))
    return factors


# Factors that differ by less than this share are the same, read two ways
FACTOR_TOLERANCE = 1.0e-9


def differing_factors(used: Dict[str, Any], read: Dict[str, float]) -> List[str]:
    """The load cases whose factor in a combination differs between the
    results' and the file's read again, in order of GlobalId."""
    differ = []
    for case in sorted(set(used) | set(read)):
        a, b = float(used.get(case, 0.0)), float(read.get(case, 0.0))
        if abs(a - b) > FACTOR_TOLERANCE * max(1.0, abs(a), abs(b)):
            differ.append(case)
    return differ


def member_masses(domain_model: Any) -> Dict[str, Optional[float]]:
    """The mass of each member as the file gives it, in kg.

    A curve member's length times its section's area, a surface member's face
    less its openings times its thickness, times the density of its material;
    None for a member with no density, section or thickness. A load-transfer
    surface's face less its openings times its ``mass_per_area``, as its
    weight is analysed.
    """
    masses: Dict[str, Optional[float]] = {}
    for member in getattr(domain_model, "members", None) or []:
        density = getattr(getattr(member, "material", None), "density", None)
        measure: Optional[float] = None
        if getattr(member, "entity_type", None) == "curve":
            area = getattr(getattr(member, "section", None), "area", None)
            points = np.array(member.geometry, dtype=float)
            if area is not None and len(points) >= 2:
                length = float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())
                measure = length * float(area)
        else:
            thickness = getattr(getattr(member, "thickness", None), "value", None)
            if isinstance(member, LoadTransferSurface):
                density, thickness = member.mass_per_area, 1.0
            geometry = member.geometry
            if isinstance(geometry, dict):
                boundaries = geometry.get("boundaries") or []
                geometry = boundaries[0] if boundaries else []
            if thickness is not None and len(geometry or []) >= 3:
                face = float(np.linalg.norm(_polygon(geometry)[0]))
                for hole in getattr(member, "holes", None) or []:
                    face -= float(np.linalg.norm(_polygon(hole)[0]))
                measure = face * float(thickness)
        masses[member.id] = (
            None if density is None or measure is None else float(density) * measure
        )
    return masses


def _total(counter: _Counter, actions: List[Any], coefficient: float) -> Dict[str, Any]:
    """The whole load of some actions, each counted once."""
    force, moment = np.zeros(3), np.zeros(3)
    scale = points = 0.0
    not_counted: List[Tuple[str, str]] = []
    seen = set()
    for action in actions:
        if not action.is_a("IfcStructuralAction") or action.id() in seen:
            continue
        seen.add(action.id())
        try:
            f, m, p = counter.resultant(action)
        except _NotCounted as why:
            not_counted.append((action.GlobalId, str(why)))
            continue
        force += coefficient * f
        moment += coefficient * m
        scale += abs(coefficient) * float(np.linalg.norm(f))
        points += abs(coefficient) * p
    return {
        "force_N": [float(v) for v in force],
        "moment_Nm": [float(v) for v in moment],
        "scale_N": scale,
        "point_force_N": points,
        "not_counted": not_counted,
    }


def model_extent(domain_model: Any) -> Optional[float]:
    """The diagonal of the box around the members, in metres."""
    corners: List[List[float]] = []
    for member in getattr(domain_model, "members", None) or []:
        geometry = member.geometry
        if isinstance(geometry, dict):
            boundaries = geometry.get("boundaries") or []
            geometry = boundaries[0] if boundaries else []
        corners.extend(list(map(float, point[:3])) for point in geometry or [])
    if len(corners) < 2:
        return None
    array = np.array(corners)
    return float(np.linalg.norm(array.max(axis=0) - array.min(axis=0)))
