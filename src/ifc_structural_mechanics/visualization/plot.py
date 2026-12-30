"""Pictures of an analysis, drawn with PyVista.

``render()`` draws one picture of an output directory (``AnalysisOutput``):

- a deformed shape over the undeformed model, coloured by the size of the
  displacement or by von Mises stress, for a load case, a combination or a
  mode;
- or a section force diagram (N, Vf1, Vf2, T, Mf1, Mf2) along every curve
  member, drawn from ``results.json`` on the side of the section axis it
  refers to, so that a bending moment is on the tension side;
- or a translation along every curve member (ux, uy, uz), from their
  ``deflected_shapes``, drawn along the global axis it is in;
- or a contour of a force or moment per unit width over the surface members
  (nx, ny, nxy, mx, my, mxy, vx, vy), from their ``surface_fields``;
- or, for any of the last three, the envelope point by point over the load
  combinations (``location_envelopes``), labelled with the combination each
  extreme is from;
- with the supports, the reactions (forces as arrows, moments at supports
  that hold or spring a rotation as curved arrows) and the loads written to
  the solver, and each member's local axes;
- with the global axes in a corner, so that a symmetric model can be told
  one side from the other.

The deformation is scaled up so that the largest is a fixed share of the
model's size, and the picture says by how much.
"""

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

try:
    import pyvista as pv

    PYVISTA_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on the environment
    PYVISTA_AVAILABLE = False

from .output_files import (
    SURFACE_CELLS,
    VTK_QUADRATIC_EDGE,
    VTK_QUADRATIC_TRIANGLE,
    AnalysisOutput,
)

FIELDS = ("displacement", "von_mises")
DIAGRAMS = ("N", "Vf1", "Vf2", "T", "Mf1", "Mf2")
SURFACE_FORCES = ("nx", "ny", "nxy", "mx", "my", "mxy", "vx", "vy")
DEFLECTIONS = ("ux", "uy", "uz")
ENVELOPES = ("both", "max", "min")
VIEWS = ("auto", "iso", "xy", "xz", "yz")
# The value of a member's envelope a field's governing combination is found by
_GOVERNED_BY = {
    "displacement": "max_displacement_m",
    "von_mises": "max_von_mises_Pa",
    "N": "max_N_N",
    "Vf1": "max_Vf1_N",
    "Vf2": "max_Vf2_N",
    "T": "max_T_Nm",
    "Mf1": "max_Mf1_Nm",
    "Mf2": "max_Mf2_Nm",
}

# Diagram name, unit factor and unit; the axis of the section it is drawn along
_DIAGRAM_KEYS = {
    "N": ("N_N", 1e-3, "kN", "1"),
    "Vf1": ("Vf1_N", 1e-3, "kN", "1"),
    "Vf2": ("Vf2_N", 1e-3, "kN", "2"),
    "T": ("T_Nm", 1e-3, "kN·m", "1"),
    "Mf1": ("Mf1_Nm", 1e-3, "kN·m", "1"),
    "Mf2": ("Mf2_Nm", 1e-3, "kN·m", "2"),
}
# Translation along the curve members: key of deflected_shapes, unit factor,
# unit and the global axis it is drawn along
_DEFLECTION_KEYS = {
    "ux": ("ux_m", 1e3, "mm", 0),
    "uy": ("uy_m", 1e3, "mm", 1),
    "uz": ("uz_m", 1e3, "mm", 2),
}
_DIAGRAM_TITLES = {
    "ux": "Displacement ux",
    "uy": "Displacement uy",
    "uz": "Displacement uz",
    "N": "Axial force N",
    "Vf1": "Shear force Vf1",
    "Vf2": "Shear force Vf2",
    "T": "Torque T",
    "Mf1": "Bending moment Mf1",
    "Mf2": "Bending moment Mf2",
}

# Contour name: key of surface_fields, unit factor and unit, title
_SURFACE_KEYS = {
    "nx": ("nx_N_per_m", 1e-3, "kN/m", "Membrane force nx"),
    "ny": ("ny_N_per_m", 1e-3, "kN/m", "Membrane force ny"),
    "nxy": ("nxy_N_per_m", 1e-3, "kN/m", "Membrane shear nxy"),
    "mx": ("mx_Nm_per_m", 1e-3, "kN·m/m", "Plate moment mx"),
    "my": ("my_Nm_per_m", 1e-3, "kN·m/m", "Plate moment my"),
    "mxy": ("mxy_Nm_per_m", 1e-3, "kN·m/m", "Twisting moment mxy"),
    "vx": ("vx_N_per_m", 1e-3, "kN/m", "Transverse shear vx"),
    "vy": ("vy_N_per_m", 1e-3, "kN/m", "Transverse shear vy"),
}
_SURFACE_SIGNS = {
    "n": "tension positive",
    "m": "positive when the z side is in tension",
    "v": "from the moments by equilibrium",
}

# Share of the model's size that the largest of each thing is drawn as
_DEFORMATION_SHARE = 0.06
_DIAGRAM_SHARE = 0.12
_ARROW_SHARE = 0.15
_GLYPH_SHARE = 0.012
_AXES_SHARE = 0.05
_MOMENT_SHARE = 0.04
# Loads on surface members are summed over cells of this share of the loaded
# surface's longest side, and a sum under this share of the largest is not
# drawn: one arrow a node hid a shell of sliver plates (9,160 arrows). A cell
# is at least _LOAD_CELL_ELEMENTS elements across: cells the size of the
# nodes' spacing drew a uniform load as arrows of every length (a six-node
# triangle's corners carry none of it)
_LOAD_CELLS = 12
_LOAD_CELL_ELEMENTS = 2
_LOAD_ARROW_FLOOR = 0.1

_GHOST = "#9aa0a6"
_MEMBER = "#5f6368"
_SUPPORT = "#1a73e8"
_REACTION = "#188038"
_LOAD = "#d93025"
_TEXT = "#202124"
_AXIS_COLOURS = ("#d93025", "#188038", "#1a73e8")


def _require_pyvista() -> None:
    if not PYVISTA_AVAILABLE:
        raise ImportError(
            "Plotting needs PyVista: pip install 'ifc_structural_mechanics[viz]'"
        )


def _linear_cells(
    cells: Sequence[Tuple[int, List[int]]],
) -> Tuple[List[List[int]], List[List[int]], List[List[int]]]:
    """Split quadratic cells into linear ones through all their nodes.

    Returns:
        Line segments, triangles, and the segments of the triangles' edges.
    """
    segments, triangles, edges = [], [], []
    for cell_type, nodes in cells:
        if cell_type == VTK_QUADRATIC_EDGE:
            start, end, middle = nodes
            segments += [[start, middle], [middle, end]]
        elif cell_type == VTK_QUADRATIC_TRIANGLE:
            a, b, c, ab, bc, ca = nodes
            triangles += [[a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]]
            edges += [[a, ab], [ab, b], [b, bc], [bc, c], [c, ca], [ca, a]]
        elif cell_type in SURFACE_CELLS:
            a, b, c = nodes
            triangles.append([a, b, c])
            edges += [[a, b], [b, c], [c, a]]
        else:
            segments.append(list(nodes))
    # Neighbouring triangles share an edge: once each
    edges = [list(edge) for edge in sorted({tuple(sorted(e)) for e in edges})]
    return segments, triangles, edges


def _poly(points: np.ndarray, lines=(), faces=()) -> "pv.PolyData":
    """Lines or faces on points, with no vertex cells (PyVista gives a bare
    set of points one per point, which draws every node as a dot)."""
    cells = {}
    if len(lines):
        cells["lines"] = np.hstack([[len(c)] + list(c) for c in lines])
    if len(faces):
        cells["faces"] = np.hstack([[len(c)] + list(c) for c in faces])
    return pv.PolyData(np.asarray(points, dtype=float), **cells)


def _size(points: np.ndarray) -> float:
    extent = points.max(axis=0) - points.min(axis=0)
    return float(np.linalg.norm(extent)) or 1.0


def _flat_axis(points: np.ndarray) -> Optional[int]:
    """The axis a plane model is flat along; for a model along one axis, the
    horizontal one of the two, so that it is seen from the side."""
    extent = points.max(axis=0) - points.min(axis=0)
    flat = [axis for axis in range(3) if extent[axis] <= 0.02 * extent.max()]
    if len(flat) == 2:
        flat = [axis for axis in flat if axis != 2]
    return flat[0] if len(flat) == 1 else None


def _count(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def _case_label(case, combination, mode, output: AnalysisOutput) -> str:
    load_set = output.buckling_set(case, combination)
    if mode is not None:
        modes = load_set["modes"] if load_set else output.modes
        entry = modes[mode - 1] if mode - 1 < len(modes) else {}
        if "frequency_Hz" in entry:
            return f"Mode {mode}: {entry['frequency_Hz']:.4g} Hz"
        under = f" of {_set_label(load_set, terms=False)}" if load_set else ""
        if "factor" in entry:
            return f"Buckling mode {mode}{under}: load factor {entry['factor']:.4g}"
        return f"Mode {mode}{under}"
    if load_set is not None:
        return f"Loads of the buckling analysis: {_set_label(load_set)}"
    if combination is not None:
        factors = output.load_combinations[combination]
        terms = " + ".join(f"{f:g} × {name}" for name, f in factors.items())
        order = ", second order" if output.second_order_run(combination) else ""
        if output.is_earthquake(combination):
            order = " with an earthquake, the largest or smallest of each value"
        slack = _slack_label(output, None, combination)
        return f"Load combination{order}: {combination} = {terms}{slack}"
    return f"Load case: {case}{_slack_label(output, case, None)}"


def _slack_label(output: AnalysisOutput, case, combination) -> str:
    count = len(output.slack_members(case, combination))
    return f", {count} member{'' if count == 1 else 's'} slack" if count else ""


def _set_label(load_set: dict, terms: bool = True) -> str:
    """A buckling set of loads by name, a combination with its terms."""
    kind = load_set.get("kind")
    if kind == "load_combination" and not terms:
        return f"load combination {load_set['name']}"
    if kind == "load_combination":
        terms = " + ".join(
            f"{f:g} × {name}" for name, f in load_set.get("factors", {}).items()
        )
        return f"load combination {load_set['name']}" + (f" = {terms}" if terms else "")
    if kind == "load_case":
        return f"load case {load_set['name']}"
    return load_set["name"]


def _default_case(
    output: AnalysisOutput, case, combination, mode, loads=False, field="displacement"
):
    """A mode for a modal or buckling analysis, else the first load case.

    In a buckling analysis a case or combination names a set of loads, and
    its first mode is drawn unless its loads are (ISM #5): the
    displacements of its step are only what the buckling is found from.
    """
    if (
        output.analysis_type == "linear_buckling"
        and mode is None
        and not loads
        and field == "displacement"
        and output.modes
    ):
        mode = 1
    if case is None and combination is None and mode is None:
        if output.modes:
            mode = 1
        elif output.load_cases:
            case = output.load_cases[0]
        else:
            raise ValueError("The analysis has no load case and no mode")
    return case, combination, mode


def render(
    output: AnalysisOutput,
    case: Optional[str] = None,
    combination: Optional[str] = None,
    mode: Optional[int] = None,
    field: str = "displacement",
    scale: Optional[float] = None,
    supports: bool = True,
    reactions: bool = False,
    reaction_components: Optional[str] = None,
    loads: bool = False,
    edges: bool = False,
    view: str = "auto",
    title: Optional[str] = None,
    window_size: Tuple[int, int] = (1600, 1000),
    off_screen: bool = False,
    axes: bool = False,
    purpose: Optional[str] = None,
    envelope: Optional[str] = None,
    clim: Optional[Tuple[Optional[float], float]] = None,
) -> "pv.Plotter":
    """Draw one picture of an analysis.

    Args:
        output: The analysis.
        case, combination, mode: What to draw; by default mode 1 of a modal
            or buckling analysis, else the first load case.
        purpose: Draw instead the load combination of this Purpose that
            governs *field*: the one whose largest value of it, over every
            member, is largest (``purpose_envelopes``). With *envelope*, the
            envelope over the combinations of this Purpose.
        envelope: Draw the envelope point by point over the load
            combinations (``location_envelopes``) instead of one: ``both``
            the largest and smallest at each point of a diagram or
            translation, ``max`` or ``min`` one of them (the only choices
            for a surface field).
        field: ``displacement`` or ``von_mises`` to colour a deformed shape,
            one of ``DIAGRAMS`` for a section force diagram, one of
            ``DEFLECTIONS`` for a translation along the curve members, or one
            of ``SURFACE_FORCES`` for a contour over the surface members, in
            each member's ``surface_axes``.
        scale: Deformation scale factor (displacement fields), or length per
            unit force (diagrams, in m per N or N·m); automatic by default.
        supports: Draw the supports.
        reactions: Draw the reactions at the supports (load cases and
            combinations): forces as arrows, and moments where a support
            holds a rotation or has a rotational spring as curved arrows.
        reaction_components: Draw each reaction force and moment as its components
            instead: ``global`` along the global axes, ``support`` along each
            support's own axes (its ``axes`` in results.json; global axes for
            a support that has none). Implies ``reactions``. A moment
            component is a straight double-headed arrow, unless it lies
            along the axis a plane model is flat in.
        loads: Draw the nodal forces written to the solver, on the
            undeformed model instead of a deformed shape.
        edges: Draw the edges of the shell elements.
        view: ``auto`` looks across a plane model and at any other from above
            at an angle; or ``iso``, ``xy``, ``xz``, ``yz``.
        title: First line of the caption; the model's name by default.
        window_size: Size of the picture in pixels.
        off_screen: Render without a window (for screenshots).
        axes: Draw each member's local axes at its middle: a curve member's
            ``section_axes`` (x, 1, 2), a surface member's ``surface_axes``
            (x, y, z), red, green and blue.
        clim: The range of the colours of the field, (low, high) in the units
            of its colour bar, instead of its whole range: a peak at a support
            left the rest of a model one colour (o34). Values above are drawn
            magenta and below green, and the caption gives the whole range.
            A low of None is the field's own: 0 for one that is never
            negative, else -high.

    Returns:
        The plotter, to ``show()`` or ``screenshot()``.
    """
    _require_pyvista()
    every_field = FIELDS + DIAGRAMS + DEFLECTIONS + SURFACE_FORCES
    if field not in every_field:
        raise ValueError(f"field must be one of {every_field}")
    if reaction_components not in (None,) + REACTION_AXES:
        raise ValueError(f"reaction_components must be one of {REACTION_AXES}")
    governs = None
    if envelope is not None:
        reactions = reactions or reaction_components is not None
        _check_envelope(envelope, field, case, combination, mode, reactions)
        if loads:
            raise ValueError(
                "An envelope is of no one combination: draw the loads of one "
                "with --combination"
            )
    elif purpose is not None:
        if case is not None or combination is not None or mode is not None:
            raise ValueError(
                "A Purpose chooses the load combination: give no "
                "load case, combination or mode with it"
            )
        if field not in _GOVERNED_BY:
            raise ValueError(
                f"A Purpose's combination governs {', '.join(_GOVERNED_BY)}; "
                f"no envelope of {field} is kept"
            )
        combination = output.governing_combination(purpose, _GOVERNED_BY[field])
        governs = f"Governs {field} of Purpose {purpose}"
    if envelope is None:
        case, combination, mode = _default_case(
            output, case, combination, mode, loads, field
        )
    if (field in DIAGRAMS or field in DEFLECTIONS) and mode is not None:
        raise ValueError("A mode shape has no section forces")
    if field == "von_mises" and mode is not None:
        raise ValueError("A mode shape has no stresses")
    if field in SURFACE_FORCES and mode is not None:
        raise ValueError("A mode shape has no forces per unit width")
    if clim is not None and (
        (loads and mode is None and field in FIELDS)
        or (envelope is not None and field == "displacement")
    ):
        raise ValueError("--clim sets the colours of a field; this picture has none")

    points = output.mesh.points
    cells = [cell for group in output.member_cells().values() for cell in group]
    drawn = sorted({n for _, nodes in cells for n in nodes})
    size = _size(points[drawn] if drawn else points)
    segments, triangles, shell_edges = _linear_cells(cells)

    plotter = pv.Plotter(off_screen=off_screen, window_size=list(window_size))
    plotter.set_background("white")
    # SSAA draws through an offscreen framebuffer several times the window's
    # size, which some Windows OpenGL drivers refuse in an interactive window
    # (vtkOpenGLFramebufferObject FRAMEBUFFER_INCOMPLETE_ATTACHMENT, bd7,
    # balrobs 2026-11-28); FXAA has no such buffer and looked the same to him.
    # Screenshots keep SSAA: they are the documentation's pictures.
    plotter.enable_anti_aliasing("ssaa" if off_screen else "fxaa")

    caption: List[str] = []
    if envelope is not None and field == "displacement":
        # Only the reactions' envelope (_check_envelope)
        _draw_model(plotter, points, segments, triangles, shell_edges, edges, size)
    elif field in DIAGRAMS or field in DEFLECTIONS:
        _draw_model(plotter, points, segments, triangles, shell_edges, edges, size)
        curves = (
            _envelope_curves(output, field, envelope, purpose)
            if envelope is not None
            else _curves(output, field, case, combination)
        )
        caption += _draw_diagrams(plotter, field, curves, scale, size, clim)
    elif field in SURFACE_FORCES:
        _draw_model(plotter, points, segments, [], [], False, size)
        caption += _draw_surface_forces(
            plotter, output, field, case, combination, edges, envelope, purpose, clim
        )
    elif loads and mode is None:
        # Loads on the undeformed model: a deformed one moved away from where
        # they act and hid them (p3q); the shells half see-through so that
        # loads on their far side show, unless coloured by their loads
        on_surfaces = _surface_load_intensity(
            output, output.applied_loads(case, combination)
        )
        _draw_model(
            plotter,
            points,
            segments,
            [] if on_surfaces else triangles,
            shell_edges,
            edges,
            size,
        )
        caption.append("Model drawn undeformed, with the loads")
    else:
        caption += _draw_deformed(
            plotter,
            output,
            points,
            (segments, triangles, shell_edges),
            field,
            (case, combination, mode),
            scale,
            edges,
            size,
            clim,
        )
    if supports:
        _draw_supports(plotter, output, size)
    if envelope is not None:
        if reactions:
            caption += _draw_reaction_envelope(
                plotter, output, envelope, purpose, reaction_components, size
            )
    elif reaction_components is not None and mode is None:
        caption += _draw_reaction_components(
            plotter, output, case, combination, reaction_components, size
        )
    elif reactions and mode is None:
        caption += _draw_reactions(plotter, output, case, combination, size)
    if (
        envelope is None
        and (reactions or reaction_components is not None)
        and mode is None
    ):
        caption += _draw_reaction_moments(
            plotter, output, case, combination, reaction_components, size
        )
    if loads and mode is None:
        caption += _draw_loads(plotter, output, case, combination, size)
    if axes:
        caption += _draw_member_axes(plotter, output, size)
    plotter.add_axes(color=_TEXT)

    name = title or output.results.get("model", {}).get("name") or "Model"
    source = output.results.get("run", {}).get("input_file", {}).get("name")
    counts = (
        f"{_count(len(output.members()), 'member')} · "
        f"{_count(len(drawn), 'node')} · {_count(len(cells), 'element')}"
    )
    lines = (
        [
            name + (f" ({source})" if source and source not in name else ""),
            (
                _envelope_label(envelope, purpose)
                if envelope is not None
                else _case_label(case, combination, mode, output)
            ),
        ]
        + ([governs] if governs else [])
        + caption
        + [counts]
    )
    plotter.add_text("\n".join(lines), position="upper_left", font_size=11, color=_TEXT)
    _set_view(plotter, points[drawn] if drawn else points, view)
    return plotter


def _check_envelope(envelope, field, case, combination, mode, reactions) -> None:
    if envelope not in ENVELOPES:
        raise ValueError(f"envelope must be one of {ENVELOPES}")
    if case is not None or combination is not None or mode is not None:
        raise ValueError(
            "An envelope is over the load combinations: give no load case, "
            "combination or mode with it"
        )
    if field in SURFACE_FORCES:
        if envelope == "both":
            raise ValueError(
                "A surface field's envelope is drawn one side at a time: " "max or min"
            )
    elif field == "displacement" and reactions:
        return  # The reactions' envelope alone
    elif field not in DIAGRAMS and field not in DEFLECTIONS:
        raise ValueError(
            "An envelope is drawn of a section force (--field Mf1 ...), a "
            "translation along the curve members (--field uz ...), a surface "
            f"field (--field mx ...) or the reactions (--reactions), not of {field}"
        )


def _envelope_label(envelope: str, purpose: Optional[str]) -> str:
    over = (
        f"the load combinations of Purpose {purpose}"
        if purpose is not None
        else "every load combination"
    )
    which = {
        "both": "Largest and smallest",
        "max": "Largest",
        "min": "Smallest",
    }[envelope]
    return f"Envelope: {which} at each point over {over}"


def _draw_model(plotter, points, segments, triangles, shell_edges, edges, size):
    """The undeformed model in grey, under a diagram."""
    if segments:
        plotter.add_mesh(
            _poly(points, lines=segments),
            color=_MEMBER,
            line_width=3,
            render_lines_as_tubes=True,
        )
    if triangles:
        plotter.add_mesh(_poly(points, faces=triangles), color="#dadce0", opacity=0.45)
        if edges:
            plotter.add_mesh(
                _poly(points, lines=shell_edges), color=_GHOST, line_width=1
            )


# Colours of values beyond a range given with clim
_ABOVE = "#ff00ff"
_BELOW = "#00c853"


def _colour_range(default, clim, values, unit: str):
    """The colour range of a field, the options of ``add_mesh`` that colour
    values beyond it, and the caption line saying so (``render()``'s clim).

    Args:
        default: The range drawn without clim, [low, high].
        clim: (low, high) asked for, or None.
        values: Every value drawn.
        unit: Of the values, for the caption.

    Returns:
        (range, options, caption line or None).

    Raises:
        ValueError: For a range whose low is not below its high.
    """
    if clim is None:
        return default, {}, None
    low, high = clim
    if low is None:
        low = default[0] if default[0] >= 0 else -high
    if not low < high:
        raise ValueError(
            f"--clim: the low end, {low:g}, must be below the high, {high:g}"
        )
    finite = np.asarray(values, dtype=float)
    finite = finite[np.isfinite(finite)]
    smallest = float(finite.min()) if finite.size else 0.0
    largest = float(finite.max()) if finite.size else 0.0
    options = {}
    beyond = []
    if largest > high:
        options["above_color"] = _ABOVE
        beyond.append("above in magenta")
    if smallest < low:
        options["below_color"] = _BELOW
        beyond.append("below in green")
    line = (
        f"Colours from {low:.4g} to {high:.4g} {unit}, of values from "
        f"{smallest:.4g} to {largest:.4g} {unit}"
    )
    if beyond:
        line += "; " + " and ".join(beyond)
    return [low, high], options, line


def _bar_labels(bar_args, options):
    """The colour bar's boxes for values beyond its range."""
    bar_args = dict(bar_args)
    if "above_color" in options:
        bar_args["above_label"] = "above"
    if "below_color" in options:
        bar_args["below_label"] = "below"
    return bar_args


def _draw_deformed(
    plotter, output, points, linear, field, what, scale, edges, size, clim=None
) -> List[str]:
    segments, triangles, shell_edges = linear
    case, combination, mode = what
    displacement = output.displacement(case, combination, mode)
    magnitude = np.linalg.norm(displacement, axis=1)
    largest = float(magnitude.max())
    if scale is None:
        scale = _DEFORMATION_SHARE * size / largest if largest > 0 else 1.0
    moved = points + scale * displacement

    if field == "von_mises":
        values = output.von_mises(case, combination) / 1e6
        bar = "von Mises stress (MPa)"
        caption = [f"Largest von Mises stress {values.max():.4g} MPa"]
    elif mode is not None:
        values = magnitude / largest if largest > 0 else magnitude
        bar = "Mode shape (relative)"
        caption = []
    else:
        values = magnitude * 1e3
        bar = "Displacement (mm)"
        caption = [f"Largest displacement {largest * 1e3:.4g} mm"]
    caption.append(f"Deformation drawn × {scale:,.3g}")

    # The undeformed model, ghosted
    if segments:
        plotter.add_mesh(_poly(points, lines=segments), color=_GHOST, line_width=1)
    if triangles:
        # Only the outline of the shells: all their edges would hide the rest
        outline = _poly(points, faces=triangles).extract_feature_edges(
            boundary_edges=True,
            feature_edges=False,
            manifold_edges=False,
            non_manifold_edges=True,
        )
        plotter.add_mesh(outline, color=_GHOST, line_width=1)

    bar_args = {
        "title": bar,
        "vertical": True,
        "position_x": 0.87,
        "position_y": 0.2,
        "height": 0.6,
        "width": 0.05,
        "color": _TEXT,
        "fmt": "%.3g",
    }
    unit = {"von_mises": "MPa", "displacement": "mm"}.get(field, "")
    if mode is not None:
        unit = ""
    clim, beyond, line = _colour_range(
        [0.0, float(values.max()) or 1.0], clim, values, unit
    )
    if line:
        caption.append(line)
    bar_args = _bar_labels(bar_args, beyond)
    if triangles:
        shells = _poly(moved, faces=triangles)
        shells["value"] = values
        plotter.add_mesh(
            shells,
            scalars="value",
            cmap="viridis",
            clim=clim,
            **beyond,
            smooth_shading=True,
            # A node where a wall meets a slab is lit as part of each: their
            # mean normal drew a band like a crack along the joint (er0)
            split_sharp_edges=True,
            scalar_bar_args=bar_args,
        )
        if edges:
            plotter.add_mesh(
                _poly(moved, lines=shell_edges),
                color="#202124",
                line_width=1,
                opacity=0.3,
            )
    if segments:
        lines = _poly(moved, lines=segments)
        lines["value"] = values
        plotter.add_mesh(
            lines,
            scalars="value",
            cmap="viridis",
            clim=clim,
            **beyond,
            line_width=5,
            render_lines_as_tubes=True,
            show_scalar_bar=not triangles,
            scalar_bar_args=bar_args,
        )
    return caption


def _draw_surface_forces(
    plotter,
    output,
    field,
    case,
    combination,
    edges,
    envelope=None,
    purpose=None,
    clim=None,
) -> List[str]:
    """A force or moment per unit width over the surface members, undeformed.

    Each member is drawn with its own values: where two meet, a point is in
    each, with each one's value in its own axes. The colours are symmetric
    about zero, and the largest value of either sign is labelled; in an
    envelope (``max`` or ``min``), with the combination it is from.
    """
    key, factor, unit, title = _SURFACE_KEYS[field]
    if envelope is not None:
        found = output.surface_envelope(key, envelope, purpose)
    else:
        found = [
            entry + (None,) for entry in output.surface_forces(key, case, combination)
        ]
    points, faces, values, owners, names = [], [], [], [], []
    count = 0
    for member, member_points, triangles, member_values, member_names in found:
        points.append(member_points)
        faces += (triangles + count).tolist()
        values.append(member_values * factor)
        owners += [member["id"]] * len(member_points)
        names += member_names or [None] * len(member_points)
        count += len(member_points)
    every_point = np.vstack(points)
    every_value = np.concatenate(values)
    limit = float(np.abs(every_value).max()) or 1.0
    colours, beyond, range_line = _colour_range(
        [-limit, limit], clim, every_value, unit
    )
    surface = _poly(every_point, faces=faces)
    surface["value"] = every_value
    plotter.add_mesh(
        surface,
        scalars="value",
        cmap="RdBu_r",
        clim=colours,
        **beyond,
        split_sharp_edges=True,
        scalar_bar_args=_bar_labels(
            {
                "title": f"{title} ({unit})",
                "vertical": True,
                "position_x": 0.87,
                "position_y": 0.2,
                "height": 0.6,
                "width": 0.05,
                "color": _TEXT,
                "fmt": "%.3g",
            },
            beyond,
        ),
    )
    if edges:
        lines = sorted(
            {tuple(sorted((t[i], t[(i + 1) % 3]))) for t in faces for i in range(3)}
        )
        plotter.add_mesh(
            _poly(every_point, lines=lines), color=_TEXT, line_width=1, opacity=0.3
        )
    caption, labels, label_points = [], [], []
    for word, k in (
        ("Largest", int(np.argmax(every_value))),
        ("Smallest", int(np.argmin(every_value))),
    ):
        value = float(every_value[k])
        if abs(value) > 1e-3 * limit:
            from_combination = f", {names[k]}" if names[k] is not None else ""
            caption.append(
                f"{word} {field} {value:.4g} {unit} ({owners[k]}{from_combination})"
            )
            labels.append(f"{value:.4g}" + (f" ({names[k]})" if names[k] else ""))
            label_points.append(every_point[k])
    if label_points:
        plotter.add_point_labels(
            np.array(label_points),
            labels,
            font_size=14,
            text_color=_TEXT,
            shape_opacity=0.6,
            shape_color="white",
            show_points=False,
            always_visible=True,
        )
    caption.append(
        f"{field} per unit width in each surface member's x, y, z (--axes), "
        f"{_SURFACE_SIGNS[field[0]]}"
    )
    if range_line:
        caption.append(range_line)
    return caption


def _curves(output, field, case, combination) -> list:
    """What a diagram of one load case or combination draws: for each curve
    member ``(member, start, x, across, distances, values, None)``; an
    envelope's has ``(side, combinations)`` in place of None."""
    curves = []
    if field in DEFLECTIONS:
        key, _, _, axis = _DEFLECTION_KEYS[field]
        across = np.eye(3)[axis]
        for member, distance, values in output.deflections(key, case, combination):
            start, x = _member_line(output, member)
            if start is not None:
                curves.append((member, start, x, across, distance, values, None))
        name = combination if combination is not None else case
        if not curves:
            raise ValueError(f"No {field} along a curve member for {name!r}")
        return curves
    key, _, _, axis_name = _DIAGRAM_KEYS[field]
    source = (
        "section_force_diagrams_by_combination"
        if combination is not None
        else "section_force_diagrams"
    )
    name = combination if combination is not None else case
    for member in output.members("curve"):
        diagram = member.get(source, {}).get(name)
        start = output.member_start(member)
        axes = member.get("section_axes", {})
        if not diagram or start is None or key not in diagram:
            continue
        curves.append(
            (
                member,
                start,
                np.array(axes["x"], dtype=float),
                np.array(axes[axis_name], dtype=float),
                np.array(diagram["distance_m"], dtype=float),
                np.array(diagram[key], dtype=float),
                None,
            )
        )
    if not curves:
        raise ValueError(f"No {field} diagram for {name!r} in results.json")
    return curves


def _member_line(output, member):
    """A curve member's start and the direction of its ``x``: that of its
    ``section_axes``, else from its first result node to its last."""
    start = output.member_start(member)
    axes = member.get("section_axes")
    if start is None:
        return None, None
    if axes:
        return start, np.array(axes["x"], dtype=float)
    shape = next(iter(member.get("deflected_shapes", {}).values()), None)
    nodes = [n for _, cell in output.member_cells().get(member["id"], []) for n in cell]
    if not nodes or not shape:
        return None, None
    far = output.mesh.points[output.mesh.indices(nodes)]
    end = far[np.argmax(np.linalg.norm(far - start, axis=1))]
    length = np.linalg.norm(end - start)
    return (start, (end - start) / length) if length > 0 else (None, None)


def _envelope_curves(output, field, envelope, purpose) -> list:
    """The curves of an envelope: the largest and smallest at each point
    (one of them for ``max`` or ``min``), with the combination of each."""
    if field in DEFLECTIONS:
        key, _, _, axis = _DEFLECTION_KEYS[field]
        block = "deflected_shapes"
    else:
        key, _, _, axis_name = _DIAGRAM_KEYS[field]
        block = "section_forces"
    sides = ("max", "min") if envelope == "both" else (envelope,)
    curves = []
    for member in output.members("curve"):
        values = output.location_envelope(member, purpose).get(block, {})
        if key not in values:
            continue
        if field in DEFLECTIONS:
            start, x = _member_line(output, member)
            across = np.eye(3)[axis]
        else:
            start = output.member_start(member)
            axes = member.get("section_axes", {})
            x = np.array(axes.get("x", [1, 0, 0]), dtype=float)
            across = np.array(axes.get(axis_name, [0, 0, 1]), dtype=float)
        if start is None:
            continue
        distance = np.array(values["distance_m"], dtype=float)
        for side in sides:
            curves.append(
                (
                    member,
                    start,
                    x,
                    across,
                    distance,
                    np.array(values[key][side], dtype=float),
                    (side, output.combination_names(values[key][f"{side}_from"])),
                )
            )
    if not curves:
        over = f"Purpose {purpose!r}" if purpose is not None else "the combinations"
        raise ValueError(f"No envelope of {field} over {over} in results.json")
    return curves


def _draw_diagrams(plotter, field, curves, scale, size, clim=None) -> List[str]:
    """Diagrams along the curve members, filled between each member's line
    and its values offset along ``across``; labelled with the largest of
    each, and with the combination it is from in an envelope."""
    if field in DEFLECTIONS:
        _, factor, unit, axis = _DEFLECTION_KEYS[field]
    else:
        _, factor, unit, axis_name = _DIAGRAM_KEYS[field]
    drawn = curves
    largest = max(float(np.abs(curve[5]).max()) for curve in drawn)
    if scale is None:
        scale = _DIAGRAM_SHARE * size / largest if largest > 0 else 1.0

    labels, label_points = [], []
    # On a large model only the largest of either sign is labelled
    extremes: Dict[str, Tuple[float, np.ndarray, str]] = {}
    limit = largest * factor
    # One mesh for all the fills and one for all the outlines: a mesh per
    # member takes a minute to draw on a model of a thousand
    fill_points: List[np.ndarray] = []
    fill_values: List[np.ndarray] = []
    quads: List[List[int]] = []
    outlines: List[List[int]] = []
    count = 0
    for member, start, x, across, distance, values, of_envelope in drawn:
        side, names = of_envelope if of_envelope is not None else (None, None)
        base = start + np.outer(distance, x)
        tip = base + np.outer(values * scale, across)
        n = len(distance)
        quads += [
            [count + i, count + i + 1, count + n + i + 1, count + n + i]
            for i in range(n - 1)
        ]
        outlines.append(list(range(count + n, count + 2 * n)))
        fill_points += [base, tip]
        fill_values += [values, values]
        count += 2 * n
        if len(drawn) <= 16:
            # An envelope's largest at its top and smallest at its bottom
            k = int(
                np.argmax(values)
                if side == "max"
                else np.argmin(values) if side == "min" else np.argmax(np.abs(values))
            )
            label = _value_label(values[k] * factor, names, k)
            if abs(values[k]) > 1e-3 * largest and not any(
                text == label and np.allclose(point, tip[k])
                for text, point in zip(labels, label_points)
            ):
                labels.append(label)
                label_points.append(tip[k])
        for sign, k in (("+", int(np.argmax(values))), ("-", int(np.argmin(values)))):
            value = float(values[k])
            if (value > 0) == (sign == "+") and abs(value) > abs(
                extremes.get(sign, (0.0, None, ""))[0]
            ):
                extremes[sign] = (value, tip[k], _value_label(value * factor, names, k))
    fill = _poly(np.vstack(fill_points), faces=quads)
    fill["value"] = np.concatenate(fill_values) * factor
    colours, beyond, range_line = _colour_range(
        [-limit, limit] if limit > 0 else [-1, 1], clim, fill["value"], unit
    )
    plotter.add_mesh(
        fill,
        scalars="value",
        cmap="RdBu_r",
        clim=colours,
        **beyond,
        opacity=0.9,
        scalar_bar_args=_bar_labels(
            {
                "title": f"{_DIAGRAM_TITLES[field]} ({unit})",
                "vertical": True,
                "position_x": 0.87,
                "position_y": 0.2,
                "height": 0.6,
                "width": 0.05,
                "color": _TEXT,
                "fmt": "%.3g",
            },
            beyond,
        ),
    )
    plotter.add_mesh(
        _poly(np.vstack(fill_points), lines=outlines), color=_TEXT, line_width=1
    )
    if len(drawn) > 16:
        for value, point, label in extremes.values():
            if abs(value) > 1e-3 * largest:
                labels.append(label)
                label_points.append(point)
    if labels:
        plotter.add_point_labels(
            np.array(label_points),
            labels,
            font_size=14,
            text_color=_TEXT,
            shape_opacity=0.6,
            shape_color="white",
            show_points=False,
            always_visible=True,
        )
    if field in DEFLECTIONS:
        side = f"along global {'XYZ'[axis]}"
    elif field.startswith("Mf"):
        side = "on the tension side"
    else:
        side = f"on the +{axis_name} side of each section where positive"
    return [
        f"{_DIAGRAM_TITLES[field]}, largest {largest * factor:.4g} {unit}, "
        f"drawn {side}"
    ] + ([range_line] if range_line else [])


def _value_label(value: float, names: Optional[List[str]], k: int) -> str:
    """A value, and in an envelope the combination it is from."""
    return f"{value:.4g}" + (f" ({names[k]})" if names is not None else "")


def _draw_supports(plotter, output, size) -> None:
    """A cube where a support holds a rotation, a sphere on a spring, a cone
    where it holds translations only; one mesh of each."""
    radius = _GLYPH_SHARE * size
    found = output.support_nodes()
    rows_of: Dict[str, List[int]] = {"fixed": [], "spring": [], "pinned": []}
    for support in output.results.get("supports", []):
        rows = found.get(support["id"])
        if rows is None:
            continue
        if set(support.get("restrained", [])) & {"rx", "ry", "rz"}:
            rows_of["fixed"] += list(rows)
        elif support.get("springs"):
            rows_of["spring"] += list(rows)
        else:
            rows_of["pinned"] += list(rows)
    glyphs = {
        "fixed": pv.Cube(x_length=2 * radius, y_length=2 * radius, z_length=2 * radius),
        "spring": pv.Sphere(radius=radius),
        "pinned": pv.Cone(direction=(0, 0, 1), height=2 * radius, radius=radius),
    }
    for kind, rows in rows_of.items():
        if rows:
            cloud = pv.PolyData(output.mesh.points[rows] - [0, 0, radius])
            plotter.add_mesh(
                cloud.glyph(geom=glyphs[kind], orient=False, scale=False),
                color=_SUPPORT,
            )


def _member_middle(output, member) -> Optional[np.ndarray]:
    """The node of a member nearest the middle of its nodes."""
    rows = sorted(
        {
            row
            for _, nodes in output.member_cells().get(member["id"], [])
            for row in nodes
        }
    )
    if not rows:
        return None
    points = output.mesh.points[rows]
    middle = points.mean(axis=0)
    return points[int(np.argmin(np.linalg.norm(points - middle, axis=1)))]


def _draw_member_axes(plotter, output, size) -> List[str]:
    """Each member's local axes at its middle, one set of arrows a colour."""
    length = _AXES_SHARE * size
    tails: Dict[int, List[np.ndarray]] = {0: [], 1: [], 2: []}
    directions: Dict[int, List[np.ndarray]] = {0: [], 1: [], 2: []}
    kinds = set()
    for member in output.members():
        if member.get("type") == "curve":
            axes, names = member.get("section_axes"), ("x", "1", "2")
        else:
            axes, names = member.get("surface_axes"), ("x", "y", "z")
        middle = _member_middle(output, member)
        if not axes or middle is None:
            continue
        kinds.add(member.get("type"))
        for i, name in enumerate(names):
            direction = np.array(axes[name], dtype=float)
            tails[i].append(middle)
            directions[i].append(direction / np.linalg.norm(direction))
    if not kinds:
        return []
    for i, color in enumerate(_AXIS_COLOURS):
        heads = np.array(tails[i]) + np.array(directions[i]) * length
        _arrows(plotter, heads, directions[i], length, color, size)
    names = []
    if "curve" in kinds:
        names.append("x, 1, 2 of curve members")
    if "surface" in kinds:
        names.append("x, y, z of surface members")
    return [f"Local axes: {' and '.join(names)} (red, green, blue)"]


def _arrows(plotter, heads, vectors, length, color, size, labels=None):
    """Arrows of ``length`` per unit of force ending at ``heads``: one mesh
    of shafts and one of heads of a fixed size."""
    heads = np.asarray(heads, dtype=float)
    vectors = np.asarray(vectors, dtype=float)
    norms = np.linalg.norm(vectors, axis=1)
    keep = norms > 1e-6 * norms.max()
    heads, vectors, norms = heads[keep], vectors[keep], norms[keep]
    tails = heads - vectors * length
    tip = 0.02 * size
    # The shafts stop where the cones start
    ends = heads - vectors / norms[:, None] * np.minimum(tip, norms * length)[:, None]
    shafts = _poly(
        np.vstack([tails, ends]),
        lines=[[i, len(tails) + i] for i in range(len(tails))],
    )
    plotter.add_mesh(shafts, color=color, line_width=4)
    cloud = pv.PolyData(ends)
    cloud["direction"] = vectors / norms[:, None]
    cone = pv.Cone(
        center=(tip / 2, 0, 0), direction=(1, 0, 0), height=tip, radius=tip / 3
    )
    plotter.add_mesh(
        cloud.glyph(geom=cone, orient="direction", scale=False), color=color
    )
    if labels:
        # A label starts at its point, on the shaft: the spaces put the text
        # beside it on the screen, whichever way the model is viewed
        plotter.add_point_labels(
            np.array([t for t, _ in labels]),
            ["   " + text for _, text in labels],
            font_size=12,
            text_color=color,
            shape_opacity=0.0,
            show_points=False,
            always_visible=True,
        )


# A reaction smaller than this share of the largest is the solver's round-off
_REACTION_NOISE = 1e-6


def _carried_reactions(results, case, combination):
    """The reaction forces at the supports, without those that are round-off.

    A support that carries nothing reports a force of the order of 1e-9 of the
    others (hmy): drawn and labelled, it looks like a result.

    Returns:
        The positions of the supports that carry a force, the forces in N,
        and the number of supports that carry nothing.
    """
    key = "by_load_combination" if combination is not None else "by_load_case"
    name = combination if combination is not None else case
    tails, vectors = [], []
    for support in results.get("supports", []):
        values = support.get(key, {}).get(name)
        if not values or "fx_N" not in values:
            continue
        vectors.append(np.array([values["fx_N"], values["fy_N"], values["fz_N"]]))
        tails.append(np.array(support["position_m"], dtype=float))
    largest = max((float(np.linalg.norm(v)) for v in vectors), default=0.0)
    carried = [
        (p, v)
        for p, v in zip(tails, vectors)
        if np.linalg.norm(v) > _REACTION_NOISE * largest
    ]
    return (
        [p for p, _ in carried],
        [v for _, v in carried],
        len(vectors) - len(carried),
    )


def _draw_reactions(plotter, output, case, combination, size) -> List[str]:
    tails, vectors, idle = _carried_reactions(output.results, case, combination)
    nothing = f", {_count(idle, 'support')} carrying nothing" if idle else ""
    if not vectors:
        return [f"Reactions: none{nothing}"] if idle else []
    labels = []
    largest = max(float(np.linalg.norm(v)) for v in vectors)
    length = _ARROW_SHARE * size / largest
    # Drawn pushing on the structure from outside, ending at the support
    if len(vectors) <= 12:
        labels = [
            (p - v * length, f"{np.linalg.norm(v) / 1e3:.4g} kN")
            for p, v in zip(tails, vectors)
        ]
    # Stopping short of the support's glyph, which would hide the head
    gap = 2.5 * _GLYPH_SHARE * size
    heads = [
        p - v / max(np.linalg.norm(v), 1e-30) * gap for p, v in zip(tails, vectors)
    ]
    if labels:
        labels = [
            (h - v * length, text) for h, v, (_, text) in zip(heads, vectors, labels)
        ]
    _arrows(plotter, heads, vectors, length, _REACTION, size, labels)
    return [f"Reactions (green), largest {largest / 1e3:.4g} kN{nothing}"]


# How a support's moments were had (``moments`` in results.json) when it holds
# a rotation or has a rotational spring: the others are the moment of its
# forces about its middle, which drawn would look like a clamped support
_HELD_MOMENTS = ("solver", "member_end_forces", "springs")


def _reaction_moments(results, case, combination, axes=None):
    """The reaction moments at the supports that hold or spring a rotation.

    Robert's suggestion (2026-12-05): the moments at fixed ends, restrained
    rotations and rotational springs, beside the forces.

    Args:
        axes: None for each moment as a whole, ``global`` or ``support`` for
            its components along those axes (as ``_reaction_components``).

    Returns:
        The positions of the moments, the moments as vectors in global axes
        in N·m, their names (``M``, or ``Mx``...), and the number of supports
        holding a rotation whose moments are not known (``not_computed``, or
        forces ``unreliable``). A moment of round-off size, 1e-6 of the
        largest moment or of the largest force times the model's span, is
        left out: a freed rotation carries nothing.
    """
    key = "by_load_combination" if combination is not None else "by_load_case"
    name = combination if combination is not None else case
    found, unknown = [], 0
    forces, places = [], []
    for support in results.get("supports", []):
        values = support.get(key, {}).get(name)
        if not values or "fx_N" not in values:
            continue
        position = np.array(support["position_m"], dtype=float)
        forces.append(np.array([values["fx_N"], values["fy_N"], values["fz_N"]]))
        places.append(position)
        held = support.get("moments") in _HELD_MOMENTS
        holds = (
            held
            or bool(set(support.get("restrained", [])) & {"rx", "ry", "rz"})
            or any(k.get("kind") == "rotation" for k in support.get("springs", []))
        )
        if not holds:
            continue
        if not held or "mx_Nm" not in values:
            unknown += 1
            continue
        frame = support.get("axes") if axes == "support" else None
        local = support.get(key + "_in_axes", {}).get(name) if frame else None
        if local is None or "mx_Nm" not in local:
            frame, local = None, values
        moment = np.array([values["mx_Nm"], values["my_Nm"], values["mz_Nm"]])
        if axes is None:
            found.append((position, moment, moment, "M"))
            continue
        rows = (
            np.array([frame[a] for a in "xyz"], dtype=float)
            if frame is not None
            else np.eye(3)
        )
        for axis, row in zip("xyz", rows):
            component = float(local[f"m{axis}_Nm"])
            found.append((position, moment, component * row, f"M{axis}"))
    span = float(np.ptp(np.array(places), axis=0).max()) if len(places) > 1 else 1.0
    largest = max(
        [float(np.linalg.norm(m)) for _, m, _, _ in found]
        + [float(np.linalg.norm(f)) * span for f in forces]
        + [0.0]
    )
    kept = [
        (p, v, n)
        for p, _, v, n in found
        if np.linalg.norm(v) > _REACTION_NOISE * largest
    ]
    return (
        [p for p, _, _ in kept],
        [v for _, v, _ in kept],
        [n for *_, n in kept],
        unknown,
    )


def _draw_reaction_moments(plotter, output, case, combination, axes, size):
    """Each reaction moment, labelled with its value: as a whole, a curved
    arrow of a fixed size around its support turning by the right-hand rule;
    as components (``axes``), a straight double-headed arrow along each,
    shorter and thinner than the force arrows so that those stay foremost
    (0li: arcs about three axes at a support crowded it). A component along
    the axis a plane model is flat in stays an arc: seen across the plane,
    its arrow would point at the viewer."""
    points, moments, names, unknown = _reaction_moments(
        output.results, case, combination, axes
    )
    lines = []
    if moments:
        largest = max(float(np.linalg.norm(m)) for m in moments)
        arcs = list(range(len(moments)))
        if axes is not None:
            flat = _flat_axis(output.mesh.points)
            arcs = [
                i
                for i, m in enumerate(moments)
                if flat is not None
                and abs(m[flat]) > np.cos(np.radians(10.0)) * np.linalg.norm(m)
            ]
        vectors = [i for i in range(len(moments)) if i not in arcs]
        if arcs:
            _draw_moment_arcs(
                plotter,
                output,
                (case, combination, axes),
                [points[i] for i in arcs],
                [moments[i] for i in arcs],
                [names[i] for i in arcs],
                size,
            )
        if vectors:
            tails, forces, _, _ = _reaction_components(
                output.results, case, combination, axes
            )
            _draw_moment_vectors(
                plotter,
                [points[i] for i in vectors],
                [moments[i] for i in vectors],
                [names[i] for i in vectors],
                (largest, list(zip(tails, forces))),
                size,
            )
        kind = "moments" if axes is None else "moment components"
        drawn = " and ".join(
            way
            for way, which in (("curved", arcs), ("double-headed", vectors))
            if which
        )
        lines.append(
            f"Reaction {kind} (green, {drawn}, right-hand rule), "
            f"largest {largest / 1e3:.4g} kN·m"
        )
    if unknown:
        lines.append(
            f"Moments not known at {_count(unknown, 'support')} holding a rotation"
        )
    return lines


def _draw_moment_arcs(plotter, output, what, points, moments, names, size):
    case, combination, axes = what
    radius = _MOMENT_SHARE * size
    labels = []
    arcs, ends, directions = [], [], []
    busy = _busy_directions(output, case, combination, axes, points, radius)
    many = 12 if axes is None else 36
    for point, moment, name in zip(points, moments, names):
        avoid = busy.get(tuple(np.round(point, 9)), [])
        arc, end, direction, start = _moment_arc(point, moment, radius, size, avoid)
        arcs.append(arc)
        ends.append(end)
        directions.append(direction)
        if len(moments) <= many:
            text = f"{np.linalg.norm(moment) / 1e3:.4g} kN·m"
            labels.append((start, text if name == "M" else f"{name} {text}"))
    _curved_arrows(plotter, arcs, ends, directions, size, labels)


# Share of the force arrows' length the largest moment vector is drawn as
_MOMENT_VECTOR_SHARE = 0.6


def _draw_moment_vectors(
    plotter, points, moments, names, scale_and_forces, size, suffixes=None
):
    """Straight arrows with two heads from each support along its moment
    components, one mesh of shafts and one of heads.

    A component shares its line with a force component, whose arrow may come
    in from the side the moment points to: each moment's label is past its
    head or at the middle of its shaft, whichever is farther from the labels
    of the forces at its support (as ``_draw_reaction_components`` places
    them, at the tails of their arrows).
    """
    largest, forces = scale_and_forces
    length = _MOMENT_VECTOR_SHARE * _ARROW_SHARE * size / largest
    gap = 2.5 * _GLYPH_SHARE * size
    taken = []
    if forces:
        per_force = _ARROW_SHARE * size / max(np.linalg.norm(f) for _, f in forces)
        taken = [
            (p, p - f / np.linalg.norm(f) * gap - f * per_force) for p, f in forces
        ]
    tip = 0.02 * size
    tails, heads, units = [], [], []
    labels = []
    for point, moment, name in zip(points, moments, names):
        norm = float(np.linalg.norm(moment))
        unit = moment / norm
        tail = point + unit * gap
        head = tail + moment * length
        # Never shorter than its two heads
        if np.linalg.norm(head - tail) < 2.5 * tip:
            head = tail + unit * 2.5 * tip
        tails.append(tail)
        heads.append(head)
        units.append(unit)
        if len(moments) <= 36:
            near = [label for where, label in taken if np.allclose(where, point)]
            at = max(
                (head + unit * tip, (tail + head) / 2),
                key=lambda c: min(
                    (float(np.linalg.norm(c - n)) for n in near), default=np.inf
                ),
            )
            suffix = suffixes[len(labels)] if suffixes else ""
            labels.append((at, f"{name} {norm / 1e3:.4g} kN·m{suffix}"))
    heads_at = np.array(heads)
    units_at = np.array(units)
    ends = heads_at - units_at * 2 * tip
    plotter.add_mesh(
        _poly(
            np.vstack([tails, ends]),
            lines=[[i, len(tails) + i] for i in range(len(tails))],
        ),
        color=_REACTION,
        line_width=2,
    )
    cloud = pv.PolyData(np.vstack([ends, ends + units_at * tip]))
    cloud["direction"] = np.vstack([units_at, units_at])
    cone = pv.Cone(
        center=(tip / 2, 0, 0), direction=(1, 0, 0), height=tip, radius=tip / 3
    )
    plotter.add_mesh(
        cloud.glyph(geom=cone, orient="direction", scale=False), color=_REACTION
    )
    if labels:
        # A label starts at its point, on the shaft: the spaces put the text
        # beside it on the screen, whichever way the model is viewed
        plotter.add_point_labels(
            np.array([t for t, _ in labels]),
            ["   " + text for _, text in labels],
            font_size=12,
            text_color=_REACTION,
            shape_opacity=0.0,
            show_points=False,
            always_visible=True,
        )


# The angle a moment's curved arrow turns through
_ARC_RADIANS = 1.5 * np.pi


def _busy_directions(output, case, combination, axes, points, radius):
    """At each support with a moment, the directions its moment's label
    should keep clear of: where its force arrows come from, their labels at
    their tails, and the members that meet there."""
    if axes is None:
        tails, vectors, _ = _carried_reactions(output.results, case, combination)
    else:
        tails, vectors, _, _ = _reaction_components(
            output.results, case, combination, axes
        )
    busy: Dict[tuple, List[np.ndarray]] = {}
    for point in points:
        busy.setdefault(tuple(np.round(point, 9)), [])
    for tail, vector in zip(tails, vectors):
        key = tuple(np.round(tail, 9))
        if key in busy:
            busy[key].append(-np.asarray(vector, dtype=float))
    nodes = output.mesh.points
    for key, directions in busy.items():
        offsets = nodes - np.array(key)
        distances = np.linalg.norm(offsets, axis=1)
        near = (distances > 1e-9) & (distances < 3 * radius)
        directions += list(offsets[near])
    return busy


def _moment_arc(point, moment, radius, size, avoid=()):
    """A curved arrow about ``moment`` around ``point``, its label in the
    gap it leaves, turned away from the directions in ``avoid`` if one of
    them lies in it.

    Returns:
        The points of the arc, the point its head starts at, the direction
        the head points along, and where its label goes.
    """
    axis = moment / np.linalg.norm(moment)
    # Starting from the global axis most nearly across the moment
    across = np.eye(3)[int(np.argmin(np.abs(axis)))]
    u = across - axis * float(across @ axis)
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    gap = (_ARC_RADIANS + 2 * np.pi) / 2
    # The gap is turned only if something lies within 30 degrees of it, to the
    # direction in the moment's plane farthest in angle from all there is to
    # avoid: elsewhere it is where a section force diagram rarely is
    clear = []
    for a in avoid:
        flat = np.asarray(a, dtype=float) - axis * float(np.asarray(a) @ axis)
        if np.linalg.norm(flat) > 1e-9:
            clear.append(flat / np.linalg.norm(flat))
    usual = np.cos(gap) * u + np.sin(gap) * v
    if clear and (np.array(clear) @ usual).max() > np.cos(np.radians(30.0)):
        turns = gap + np.radians(np.arange(0.0, 360.0, 15.0))
        candidates = np.outer(np.cos(turns), u) + np.outer(np.sin(turns), v)
        score = (candidates @ np.array(clear).T).max(axis=1)
        facing = candidates[int(np.argmin(score))]
        # Turn the arc so that its gap faces that way
        u = np.cos(gap) * facing - np.sin(gap) * np.cross(axis, facing)
        v = np.cross(axis, u)
    tip = 0.02 * size
    # The arc stops where the head starts
    angles = np.linspace(0.0, _ARC_RADIANS - tip / radius, 40)
    arc = point + radius * (np.outer(np.cos(angles), u) + np.outer(np.sin(angles), v))
    last = angles[-1]
    direction = -np.sin(last) * u + np.cos(last) * v
    label = point + 1.3 * radius * (np.cos(gap) * u + np.sin(gap) * v)
    return arc, arc[-1], direction, label


def _curved_arrows(plotter, arcs, ends, directions, size, labels):
    """Arcs as one mesh, their heads as one mesh of cones."""
    points = np.vstack(arcs)
    lines, first = [], 0
    for arc in arcs:
        lines.append(list(range(first, first + len(arc))))
        first += len(arc)
    plotter.add_mesh(_poly(points, lines=lines), color=_REACTION, line_width=4)
    tip = 0.02 * size
    cloud = pv.PolyData(np.array(ends))
    cloud["direction"] = np.array(directions)
    cone = pv.Cone(
        center=(tip / 2, 0, 0), direction=(1, 0, 0), height=tip, radius=tip / 3
    )
    plotter.add_mesh(
        cloud.glyph(geom=cone, orient="direction", scale=False), color=_REACTION
    )
    if labels:
        # A label starts at its point, on the shaft: the spaces put the text
        # beside it on the screen, whichever way the model is viewed
        plotter.add_point_labels(
            np.array([t for t, _ in labels]),
            ["   " + text for _, text in labels],
            font_size=12,
            text_color=_REACTION,
            shape_opacity=0.0,
            show_points=False,
            always_visible=True,
        )


# What ``reaction_components`` may be
REACTION_AXES = ("global", "support")


def _reaction_components(results, case, combination, axes):
    """The reaction forces at the supports split along axes.

    Robert's question (2026-12-03): how much does a support take in its
    sliding and normal directions, without opening results.json.

    Args:
        axes: ``global``, or ``support`` for each support's own axes (from
            ``axes`` and ``by_load_case_in_axes``; global for a support that
            has none, whose axes those are).

    Returns:
        The positions of the components, the components as vectors in global
        axes in N, their names (``Fx``...), and the number of supports that
        carry nothing. A component of round-off size (``_REACTION_NOISE`` of
        the largest reaction) is left out: a freed direction carries nothing.
    """
    tails, vectors, idle = _carried_reactions(results, case, combination)
    key = "by_load_combination" if combination is not None else "by_load_case"
    name = combination if combination is not None else case
    largest = max((float(np.linalg.norm(v)) for v in vectors), default=0.0)
    points, parts, names = [], [], []
    for support in results.get("supports", []):
        whole = support.get(key, {}).get(name)
        if not whole or "fx_N" not in whole:
            continue
        force = np.array([whole["fx_N"], whole["fy_N"], whole["fz_N"]])
        if np.linalg.norm(force) <= _REACTION_NOISE * largest:
            continue
        position = np.array(support["position_m"], dtype=float)
        frame = support.get("axes") if axes == "support" else None
        values = (
            support.get(key + "_in_axes", {}).get(name) if frame is not None else None
        )
        if values is None or "fx_N" not in values:
            frame = None
            values = whole
        rows = (
            np.array([frame[a] for a in "xyz"], dtype=float)
            if frame is not None
            else np.eye(3)
        )
        for axis, row in zip("xyz", rows):
            component = float(values[f"f{axis}_N"])
            if abs(component) > _REACTION_NOISE * largest:
                points.append(position)
                parts.append(component * row)
                names.append(f"F{axis}")
    return points, parts, names, idle


def _draw_reaction_components(
    plotter, output, case, combination, axes, size
) -> List[str]:
    tails, vectors, names, idle = _reaction_components(
        output.results, case, combination, axes
    )
    nothing = f", {_count(idle, 'support')} carrying nothing" if idle else ""
    if not vectors:
        return [f"Reactions: none{nothing}"] if idle else []
    largest = max(float(np.linalg.norm(v)) for v in vectors)
    length = _ARROW_SHARE * size / largest
    gap = 2.5 * _GLYPH_SHARE * size
    heads = [
        p - v / max(np.linalg.norm(v), 1e-30) * gap for p, v in zip(tails, vectors)
    ]
    labels = []
    if len(vectors) <= 36:
        labels = [
            (h - v * length, f"{n} {np.linalg.norm(v) / 1e3:.4g} kN")
            for h, v, n in zip(heads, vectors, names)
        ]
    _arrows(plotter, heads, vectors, length, _REACTION, size, labels)
    where = "global axes" if axes == "global" else "each support's axes"
    return [
        f"Reaction components (green) in {where}, largest "
        f"{largest / 1e3:.4g} kN{nothing}"
    ]


def _reaction_envelope(results, envelope, purpose, axes):
    """The components of the reactions' envelope (``location_envelopes``):
    at each support, the largest and smallest of each force and moment
    component over the combinations (of *purpose*), along the global axes,
    or the support's own (*axes* ``support``) where it has them.

    Returns:
        Forces and moments, each a list of ``(position, vector, name, side,
        combination, value)``: vectors in global axes, in N and N·m, and the
        signed value along the component's axis. A moment is
        given only at a support that holds a rotation or springs it and whose
        moments are known (as ``_reaction_moments``). Components of round-off
        size (``_REACTION_NOISE`` of the largest) are left out, and a
        smallest equal to the largest is given once.
    """
    sides = ("max", "min") if envelope == "both" else (envelope,)
    names = [c["name"] for c in results.get("load_combinations", [])]
    forces, moments = [], []
    for support in results.get("supports", []):
        groups = support.get("location_envelopes", {})
        group = (
            groups.get("all")
            if purpose is None
            else groups.get("by_purpose", {}).get(purpose)
        )
        if not group:
            continue
        frame = support.get("axes") if axes == "support" else None
        values = group.get("reactions_in_axes") if frame is not None else None
        if not values:
            frame, values = None, group.get("reactions", {})
        rows = (
            np.array([frame[a] for a in "xyz"], dtype=float)
            if frame is not None
            else np.eye(3)
        )
        position = np.array(support["position_m"], dtype=float)
        held = support.get("moments") in _HELD_MOMENTS
        for kind, found in (("f", forces), ("m", moments)):
            if kind == "m" and not held:
                continue
            for axis, row in zip("xyz", rows):
                key = f"{kind}{axis}_N" + ("m" if kind == "m" else "")
                extremes = values.get(key)
                if extremes is None:
                    continue
                for side in sides:
                    value = float(extremes[side])
                    if side == "min" and "max" in sides and value == extremes["max"]:
                        continue
                    found.append(
                        (
                            position,
                            value * row,
                            f"{kind.upper()}{axis}",
                            side,
                            names[extremes[f"{side}_from"]],
                            value,
                        )
                    )
    # A moment is round-off against the largest moment, or the largest force
    # times the model's span (as _reaction_moments)
    places = [p for p, *_ in forces]
    span = float(np.ptp(np.array(places), axis=0).max()) if len(places) > 1 else 1.0
    largest_force = max((float(np.linalg.norm(v)) for _, v, *_ in forces), default=0.0)
    largest_moment = max(
        [float(np.linalg.norm(v)) for _, v, *_ in moments] + [largest_force * span]
    )
    return (
        [f for f in forces if np.linalg.norm(f[1]) > _REACTION_NOISE * largest_force],
        [m for m in moments if np.linalg.norm(m[1]) > _REACTION_NOISE * largest_moment],
    )


def _draw_reaction_envelope(plotter, output, envelope, purpose, axes, size):
    """The reactions' envelope as components, each arrow labelled with its
    value, whether it is the largest or smallest, and its combination."""
    if purpose is not None and purpose not in output.purposes:
        raise ValueError(
            f"No load combination has the Purpose {purpose!r}: "
            f"{output.purposes or 'none has one'}"
        )
    forces, moments = _reaction_envelope(output.results, envelope, purpose, axes)
    if not forces and not moments:
        return ["Reactions: no envelope in results.json"]
    lines = []
    where = "each support's axes" if axes == "support" else "global axes"
    over = "largest and smallest" if envelope == "both" else f"{envelope}imum"
    gap = 2.5 * _GLYPH_SHARE * size
    if forces:
        largest = max(float(np.linalg.norm(v)) for _, v, *_ in forces)
        length = _ARROW_SHARE * size / largest
        heads = [p - v / np.linalg.norm(v) * gap for p, v, *_ in forces]
        labels = []
        if len(forces) <= 36:
            labels = [
                (
                    h - v * length,
                    f"{n} {side} {value / 1e3:.4g} kN ({c})",
                )
                for h, (_, v, n, side, c, value) in zip(heads, forces)
            ]
        _arrows(
            plotter, heads, [v for _, v, *_ in forces], length, _REACTION, size, labels
        )
        lines.append(
            f"Reaction components (green) in {where}, the {over} of each, "
            f"largest {largest / 1e3:.4g} kN"
        )
    if moments:
        largest_moment = max(float(np.linalg.norm(v)) for _, v, *_ in moments)
        _draw_moment_vectors(
            plotter,
            [p for p, *_ in moments],
            [v for _, v, *_ in moments],
            [f"{n} {side}" for _, _, n, side, *_ in moments],
            (largest_moment, [(p, v) for p, v, *_ in forces]),
            size,
            suffixes=[f" ({c})" for *_, c, _ in moments],
        )
        lines.append(
            f"Reaction moment components (green, double-headed, right-hand "
            f"rule), largest {largest_moment / 1e3:.4g} kN·m"
        )
    return lines


def _surface_load_intensity(output, applied) -> Optional[dict]:
    """The nodal loads on the surface members, as load per unit area.

    Each node's force is shared among the shell elements around it by their
    areas, and a member's load per unit area is the sum of its elements'
    shares over its area: a uniform pressure written as consistent nodal
    loads (a six-node triangle's corners none, its middles a third each)
    comes back as the pressure. Per element the loads of point actions show
    as speckle (the wind's 0.5 m bins), so each member has one value.

    Returns:
        None when no load is on a surface member's node; else ``members``,
        ``{member id: (linear triangles, mean force per unit area, N/m²)}``,
        and ``on_shells``, the rows of the loaded nodes that are on them.
    """
    points = output.mesh.points
    elements = []  # (member id, VTK cell type, node rows, the corners first)
    for member, cells in output.member_cells().items():
        for cell_type, nodes in cells:
            if cell_type in SURFACE_CELLS:
                elements.append((member, cell_type, nodes))
    around: Dict[int, List[int]] = {}
    for e, (_, _, nodes) in enumerate(elements):
        for node in nodes:
            around.setdefault(node, []).append(e)
    on_shells = [row for row in applied if row in around]
    if not on_shells:
        return None
    area = np.array(
        [
            0.5
            * np.linalg.norm(
                np.cross(
                    points[nodes[1]] - points[nodes[0]],
                    points[nodes[2]] - points[nodes[0]],
                )
            )
            for _, _, nodes in elements
        ]
    )
    share = np.zeros((len(elements), 3))
    for row in on_shells:
        near = around[row]
        weights = area[near] / area[near].sum()
        share[near] += np.outer(weights, applied[row])
    members: Dict[str, list] = {}
    for e, (member, cell_type, nodes) in enumerate(elements):
        entry = members.setdefault(member, [[], np.zeros(3), 0.0])
        entry[0].append((cell_type, nodes))
        entry[1] += share[e]
        entry[2] += area[e]
    loaded = sorted({e for row in on_shells for e in around[row]})
    return {
        # Each element's middle, area and share of the loads, for arrows
        "elements": (
            np.array([points[nodes[:3]].mean(axis=0) for _, _, nodes in elements]),
            area,
            share,
        ),
        # The side of a square of the loaded elements' median area
        "element_size": float(np.sqrt(np.median(area[loaded]))),
        "members": {
            member: (
                _linear_cells(cells)[1],
                force / total if total > 0 else np.zeros(3),
            )
            for member, (cells, force, total) in members.items()
        },
        "on_shells": on_shells,
    }


def _summed_over_cells(middles, forces, areas, cells: int, smallest: float = 0.0):
    """Elements' forces and areas summed over a grid of cubes by where their
    middles are, ``cells`` along the longest side of the middles and no
    smaller than ``smallest``.

    Returns:
        Each cell's middle (of its elements by area), its force per unit
        area, and the cubes' side.
    """
    low = middles.min(axis=0)
    side = max(float((middles.max(axis=0) - low).max()) / cells, smallest) or 1.0
    keys = np.floor((middles - low) / side).astype(int)
    sums: Dict[tuple, list] = {}
    for key, force, area, point in zip(map(tuple, keys), forces, areas, middles):
        entry = sums.setdefault(key, [np.zeros(3), np.zeros(3), 0.0])
        entry[0] += force
        entry[1] += area * point
        entry[2] += area
    kept = [e for e in sums.values() if e[2] > 0]
    centres = np.array([e[1] / e[2] for e in kept])
    per_area = np.array([e[0] / e[2] for e in kept])
    return centres, per_area, side


def _draw_surface_loads(plotter, output, applied, intensity, size) -> List[str]:
    """Each surface member coloured by its mean load per unit area, and the
    loads on them summed over cells as arrows, small sums left out."""
    points = output.mesh.points
    faces, values, owners = [], [], []
    for member, (triangles, force) in intensity["members"].items():
        value = float(np.linalg.norm(force)) * 1e-3
        faces += triangles
        values += [value if value > 0 else np.nan] * len(triangles)
        owners.append((value, member))
    surface = _poly(points, faces=faces)
    surface.cell_data["load"] = np.array(values)
    largest, member = max(owners)
    plotter.add_mesh(
        surface,
        scalars="load",
        cmap="magma_r",
        clim=[0.0, largest or 1.0],
        nan_color="#dadce0",
        split_sharp_edges=True,
        scalar_bar_args={
            "title": "Load (kN/m²)",
            "vertical": True,
            "position_x": 0.87,
            "position_y": 0.2,
            "height": 0.6,
            "width": 0.05,
            "color": _TEXT,
            "fmt": "%.3g",
        },
    )
    # The elements' shares of the loads, by where they are, over their area:
    # binned by node, a uniform pressure (none on a six-node triangle's
    # corners) drew arrows of every length, and point loads on corners spikes
    middles, areas, shares = intensity["elements"]
    heads, per_area, side = _summed_over_cells(
        middles,
        shares,
        areas,
        _LOAD_CELLS,
        _LOAD_CELL_ELEMENTS * intensity["element_size"],
    )
    norms = np.linalg.norm(per_area, axis=1)
    keep = norms >= _LOAD_ARROW_FLOOR * norms.max()
    _arrows(
        plotter,
        heads[keep],
        per_area[keep],
        _ARROW_SHARE * size / norms.max(),
        _LOAD,
        size,
    )
    return [
        f"Load per unit area on the surface members (colour), each member's "
        f"mean: largest {largest:.4g} kN/m² ({member})",
        f"Load per unit area over cells of {side:.3g} m (red): "
        f"{_count(int(keep.sum()), 'arrow')}, largest {norms.max() / 1e3:.4g} kN/m²; "
        f"under {_LOAD_ARROW_FLOOR:.0%} of it not drawn",
    ]


def _draw_loads(plotter, output, case, combination, size) -> List[str]:
    applied = output.applied_loads(case, combination)
    lines = []
    if applied:
        intensity = _surface_load_intensity(output, applied)
        on_shells = set(intensity["on_shells"]) if intensity else set()
        if intensity:
            lines += _draw_surface_loads(plotter, output, applied, intensity, size)
        rows = [row for row in applied if row not in on_shells]
        if rows:
            vectors = [applied[row] for row in rows]
            largest = max(float(np.linalg.norm(v)) for v in vectors)
            length = _ARROW_SHARE * size / largest if largest > 0 else 0.0
            _arrows(plotter, output.mesh.points[rows], vectors, length, _LOAD, size)
            lines.append(
                f"Nodal loads (red): {_count(len(rows), 'node')}"
                + (" off the surface members" if on_shells else "")
            )
        total = np.sum(list(applied.values()), axis=0)
        lines.append(f"Total of the nodal loads {np.linalg.norm(total) / 1e3:,.4g} kN")
    if output.self_weight(case, combination):
        lines.append("Self-weight included (not drawn)")
    return lines


def _set_view(plotter, points: np.ndarray, view: str) -> None:
    if view == "auto":
        flat = _flat_axis(points)
        view = {0: "yz", 1: "xz", 2: "xy"}.get(flat, "iso")
    if view == "iso":
        plotter.view_vector((1.0, -1.6, 0.9), viewup=(0, 0, 1))
    elif view == "xz":
        plotter.view_xz()
        plotter.enable_parallel_projection()
    elif view == "yz":
        plotter.view_yz()
        plotter.enable_parallel_projection()
    elif view == "xy":
        plotter.view_xy()
        plotter.enable_parallel_projection()
    else:
        raise ValueError(f"view must be one of {VIEWS}")
    plotter.reset_camera()
    plotter.camera.zoom(1.15)


def plot(
    directory: str,
    screenshot: Optional[str] = None,
    html: Optional[str] = None,
    **options,
) -> Optional[str]:
    """Draw an analysis on screen, or save the picture.

    Args:
        directory: The output directory of the analysis.
        screenshot: Write a PNG here instead of opening a window.
        html: Write an interactive HTML page here (needs ``trame``).
        **options: Passed to ``render()``.

    Returns:
        The path written, if any.
    """
    output = AnalysisOutput(directory)
    off_screen = bool(screenshot or html)
    plotter = render(output, off_screen=off_screen, **options)
    if screenshot:
        plotter.screenshot(screenshot)
        plotter.close()
        return screenshot
    if html:
        try:
            plotter.export_html(html)
        except ImportError as error:
            raise ImportError(
                "Writing HTML needs trame: pip install trame trame-vtk"
            ) from error
        finally:
            plotter.close()
        return html
    plotter.show()
    return None
