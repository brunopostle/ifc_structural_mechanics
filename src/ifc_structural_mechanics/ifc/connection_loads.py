"""Loads along curve connections, put on the members along them.

IFC4 (``IfcStructuralCurveAction``): "A curve action may be connected with a
curve member or curve connection, or surface member or surface connection."
A load along a curve connection, such as a line load on the edge of a plate,
acts on the members the connection joins there. Each part of the connection
goes to the first curve member joined to it that runs along it there (the
load on that member, ``LineLoad.samples``), else to a surface member joined
to it whose face it lies in, as on the edge of a plate or along a line across
a slab (``LineLoad.along_surface``, meshed into the surface: the writer shares
the load out over the edges of the shells along it). A part no member takes
is an error (``E-LOD-018``): its load would pass to a support, or nowhere,
through no element of the analysis. This is the rule ``load_transfer.py``
uses for the edges of load-transfer surfaces.

A load in local axes is in the connection's own (``local_axes``: x along its
edge, z towards its ``Axis``) and is turned to global axes here, as the
members it goes to have axes of their own.
"""

from typing import Dict, List, Optional, Tuple

import numpy as np

from ..domain.load import LineLoad, PointLoad
from ..domain.structural_member import CurveMember, SurfaceMember
from ..domain.structural_model import StructuralModel
from ..utils.error_handling import ModelExtractionError
from .load_transfer import (
    ALONG_TOLERANCE,
    _face_frame,
    _in_plane,
    _on_face,
    _outline,
)


def place_connection_loads(model: StructuralModel) -> None:
    """Replace each load along a curve connection with loads on the members
    along it.

    A load in several load groups is the same object in each, and so are the
    loads it becomes.

    Raises:
        ModelExtractionError: ``E-LOD-018`` for a part of a connection with
            load that no member joined to it takes, ``E-LOD-002`` for a
            half-wave or DISCRETE load on a connection, ``E-LOD-004`` for a
            load in local axes of a connection that has none, ``E-LOD-005``
            for a moment about the normal of a surface member.
    """
    done: Dict[int, List[LineLoad]] = {}
    for group in model.load_groups:
        loads = []
        for load in group.loads:
            connection = _curve_connection(model, load)
            if connection is None:
                loads.append(load)
                continue
            if id(load) not in done:
                try:
                    done[id(load)] = _place(model, connection, load)
                except ModelExtractionError as error:
                    load_id = getattr(load, "action_id", None) or load.id
                    raise ModelExtractionError(
                        f"Load {load_id} cannot be analysed. {error.message}",
                        code=error.code,
                        ifc_guids=[load_id, connection.id, *error.ifc_guids],
                    ) from error
            loads.extend(done[id(load)])
        group.loads = loads


def _curve_connection(model: StructuralModel, load):
    """The curve connection a load acts along, None if it acts on none."""
    reference = getattr(load, "member_reference", None)
    if not reference or model.get_member(reference) is not None:
        return None
    connection = model.get_connection(reference)
    if connection is None or getattr(connection, "edge", None) is None:
        return None
    return connection


def _place(model: StructuralModel, connection, load) -> List[LineLoad]:
    if isinstance(load, PointLoad):
        raise ModelExtractionError(
            f"It is a series of point forces (DISCRETE) along the curve "
            f"connection {connection.id}; along a connection only a force per "
            "length is supported.",
            code="E-LOD-002",
        )
    if not isinstance(load, LineLoad):
        raise ModelExtractionError(
            f"It is a {type(load).__name__} on the curve connection "
            f"{connection.id}; along a connection only a force per length is "
            "supported.",
            code="E-LOD-001",
        )
    if getattr(load, "half_wave", None):
        raise ModelExtractionError(
            f"Its distribution is {load.half_wave.upper()} along the curve "
            f"connection {connection.id}; along a connection CONST, LINEAR and "
            "POLYGONAL are supported.",
            code="E-LOD-002",
        )
    start = np.array(connection.edge[0], dtype=float)
    end = np.array(connection.edge[1], dtype=float)
    length = float(np.linalg.norm(end - start))
    unit = (end - start) / length
    axes = _axes(connection, load)

    def turned(vector) -> np.ndarray:
        vector = np.array(vector, dtype=float)
        return vector if axes is None else axes.T @ vector

    if load.samples:
        forces = [(float(at), turned(v)) for at, v in load.samples]
    else:
        force = turned(load.magnitude)
        forces = [(0.0, force), (length, force)]
    moment = getattr(load, "moment", None)
    moments = None
    if moment is not None and np.any(np.abs(moment) > 1e-30):
        moments = [(0.0, turned(moment)), (length, turned(moment))]

    runs, faces, others = _members_along(model, connection, start, unit, length)
    # Pieces of the connection between the ends of the curve members on it,
    # where it crosses the outline of a face or of an opening in it, and
    # where its load changes slope
    cuts = sorted(
        {0.0, length}
        | {v for _, a, b in runs for v in (a, b) if 0.0 < v < length}
        | {v for face in faces for v in _crossings(face, start, unit, length)}
        | {at for at, _ in forces if 0.0 < at < length}
    )
    pieces: Dict[str, List[Tuple[float, float]]] = {}
    members: Dict[str, object] = {}
    for low, high in zip(cuts, cuts[1:]):
        if high - low <= 1e-12 or not (
            _loaded(forces, low, high) or (moments and _loaded(moments, low, high))
        ):
            continue
        owner = next(
            (
                m
                for m, a, b in runs
                if a <= low + ALONG_TOLERANCE and b >= high - ALONG_TOLERANCE
            ),
            None,
        )
        if owner is None:
            middle = start + 0.5 * (low + high) * unit
            owner = next((f for f in faces if _on_face(f, middle)), None)
        if owner is None:
            raise _uncovered(connection, others, low, high)
        pieces.setdefault(owner.id, []).append((low, high))
        members[owner.id] = owner

    load_id = getattr(load, "action_id", None) or load.id
    result = []
    for member_id, owned in pieces.items():
        member = members[member_id]
        along_surface = isinstance(member, SurfaceMember)
        if along_surface:
            ends = [start, end]
        else:
            ends = [
                np.array(member.geometry[0], dtype=float),
                np.array(member.geometry[-1], dtype=float),
            ]
        origin = ends[0]
        axis = ends[1] - origin
        axis = axis / np.linalg.norm(axis)

        def distance(s: float) -> float:
            return float((start + s * unit - origin) @ axis)

        samples = _restricted(forces, owned, distance)
        moment_samples = _restricted(moments, owned, distance) if moments else None
        if along_surface and moment_samples:
            _check_in_plane_moments(connection, member, moment_samples)
        member_length = float(np.linalg.norm(ends[1] - ends[0]))
        mean = _integral(samples) / member_length
        line_load = LineLoad(
            id=load.id if len(pieces) == 1 else f"{load.id}>{member_id}",
            magnitude=mean,
            direction=mean if np.any(mean) else np.array([0.0, 0.0, -1.0]),
            start_position=ends[0].tolist(),
            end_position=ends[1].tolist(),
        )
        line_load.samples = samples
        line_load.moment_samples = moment_samples
        line_load.member_reference = member_id
        line_load.acts_on = getattr(load, "acts_on", None)
        line_load.action_id = load_id
        line_load.along_surface = along_surface
        line_load.coordinate_system = "global"
        result.append(line_load)
    return result


def _axes(connection, load) -> Optional[np.ndarray]:
    """The connection's axes (rows) a load in local axes is in; None for a
    load in global axes."""
    if getattr(load, "coordinate_system", "global") != "local":
        return None
    axes = getattr(connection, "local_axes", None)
    try:
        axes = np.array(axes, dtype=float)
    except (TypeError, ValueError):
        axes = None
    if axes is None or axes.shape != (3, 3):
        raise ModelExtractionError(
            f"It is given in local coordinates of the curve connection "
            f"{connection.id}, which has no axes (no Axis).",
            code="E-LOD-004",
        )
    return axes


def _members_along(model, connection, start, unit, length):
    """The curve members joined to a connection that run along it, as
    ``(member, from, to)`` in metres from its start; the surface members
    whose plane it lies in; and the other members it joins."""
    runs, faces, others = [], [], []
    for member_id in connection.connected_members:
        member = model.get_member(member_id)
        if isinstance(member, SurfaceMember):
            if _in_plane(member, start, start + length * unit):
                faces.append(member)
            else:
                others.append(member_id)
            continue
        if not isinstance(member, CurveMember):
            others.append(member_id)
            continue
        ends = np.array([member.geometry[0], member.geometry[-1]], dtype=float)
        offsets = ends - start
        across = offsets - np.outer(offsets @ unit, unit)
        if np.linalg.norm(across, axis=1).max() > ALONG_TOLERANCE:
            others.append(member_id)
            continue
        low, high = sorted(float(v) for v in offsets @ unit)
        if high - low > 1e-9:
            runs.append((member, low, high))
        else:
            others.append(member_id)
    return runs, faces, others


def _crossings(member, start: np.ndarray, unit: np.ndarray, length: float):
    """Where along a line in a surface member's plane it crosses the outline
    of the member or of an opening in it, in metres from ``start``."""
    origin, axes = _face_frame(member)

    def flat(points) -> np.ndarray:
        return (np.array(points, dtype=float) - origin) @ axes[:2].T

    a = flat([start])[0]
    d = flat([start + length * unit])[0] - a
    loops = [_outline(member), *(getattr(member, "holes", None) or [])]
    found = []
    for loop in loops:
        loop = flat(loop)
        for p, q in zip(loop, np.roll(loop, -1, axis=0)):
            e = q - p
            denominator = d[0] * e[1] - d[1] * e[0]
            if abs(denominator) < 1e-12:
                continue  # parallel: along the outline, no crossing
            w = p - a
            t = (w[0] * e[1] - w[1] * e[0]) / denominator
            u = (w[0] * d[1] - w[1] * d[0]) / denominator
            if 0.0 < t < 1.0 and -1e-9 <= u <= 1.0 + 1e-9:
                found.append(t * length)
    return found


def _value(samples, s: float) -> np.ndarray:
    """The value at ``s`` of a load linear between its samples, nothing
    outside them; at a step, the mean of the two sides is not wanted, so
    this is only asked inside a piece."""
    places = [at for at, _ in samples]
    if s < places[0] - 1e-12 or s > places[-1] + 1e-12:
        return np.zeros(3)
    for (a, va), (b, vb) in zip(samples, samples[1:]):
        if a - 1e-12 <= s <= b + 1e-12:
            if b - a <= 1e-12:
                continue
            t = min(max((s - a) / (b - a), 0.0), 1.0)
            return (1.0 - t) * va + t * vb
    return np.array(samples[-1][1], dtype=float)


def _loaded(samples, low: float, high: float) -> bool:
    """Whether a load has any value between ``low`` and ``high``."""
    points = [low, high] + [at for at, _ in samples if low < at < high]
    inner = [low + (high - low) * f for f in (0.25, 0.5, 0.75)]
    return any(np.any(np.abs(_value(samples, s)) > 1e-30) for s in points + inner)


def _restricted(samples, owned, distance) -> List[Tuple[float, np.ndarray]]:
    """A load's samples over the pieces of a connection one member takes,
    nothing between them, as distances along the member."""
    zero = np.zeros(3)
    pieces = []
    for low, high in owned:
        inner = [at for at, _ in samples if low < at < high]
        piece = [(s, _value(samples, s)) for s in [low, *inner, high]]
        # Just inside the ends, not the value of the next piece at a step
        span = high - low
        piece[0] = (low, _value(samples, low + 1e-9 * span))
        piece[-1] = (high, _value(samples, high - 1e-9 * span))
        piece = [(low, zero), *piece, (high, zero)]
        piece = [(distance(s), np.array(v, dtype=float)) for s, v in piece]
        if piece[0][0] > piece[-1][0]:
            piece.reverse()  # the member runs the other way
        pieces.append(piece)
    pieces.sort(key=lambda piece: piece[0][0])
    return [item for piece in pieces for item in piece]


def _integral(samples) -> np.ndarray:
    total = np.zeros(3)
    for (a, va), (b, vb) in zip(samples, samples[1:]):
        total += 0.5 * (va + vb) * (b - a)
    return total


def _check_in_plane_moments(connection, member, moment_samples) -> None:
    """Refuse a moment about the normal of the surface member a connection
    lies in: shells have no stiffness against it."""
    normal = _face_frame(member)[1][2]
    moments = np.array([m for _, m in moment_samples], dtype=float)
    about_normal = np.abs(moments @ normal).max()
    if about_normal > 1e-6 * max(float(np.linalg.norm(moments, axis=1).max()), 1e-9):
        raise ModelExtractionError(
            f"It applies a moment along the curve connection {connection.id} "
            f"about the normal of the surface member {member.id} it lies in, "
            "which shells have no stiffness against.",
            code="E-LOD-005",
            ifc_guids=[member.id],
        )


def _uncovered(connection, others, low: float, high: float):
    if others:
        why = (
            f"it joins {', '.join(others)}, which neither run along it as "
            "curve members nor have it in their face as surface members"
        )
    elif connection.connected_members:
        why = "no member joined to it runs along it or has it in its face there"
    else:
        why = "it joins no member"
    return ModelExtractionError(
        f"It acts along the curve connection {connection.id} from {low:.3f} to "
        f"{high:.3f} m along it, and {why}. The load would reach no element.",
        code="E-LOD-018",
        ifc_guids=list(others),
    )
