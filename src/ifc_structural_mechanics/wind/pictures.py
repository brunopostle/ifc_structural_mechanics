"""Pictures of a finished CFD case for the wind report, drawn with PyVista.

Each direction gets the pictures ``docs/design/wind.md`` lists: Cp on the
surfaces seen from upwind and from downwind, the wind speed in a vertical plane
along the wind and in a horizontal plane at half the height, streamlines, and
the design pressures the load case was made from. They are read from the
case's foamToVTK output (``internal.vtu`` with U, ``boundary/buildings*.vtp``
with pStatic and Cp), worked out in the CFD frame (wind along +x) and drawn in
the model's axes, with an arrow for the wind and one for true north.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Sequence, Union

import numpy as np

from .mapping import vtk_step

WINDOW = (1600, 1000)
# Streamlines start on a rake this many building lengths upstream
RAKE_UPSTREAM = 0.6
# The planes show this much air round the building, in building sizes
PLANE_UPSTREAM = 1.0
PLANE_DOWNSTREAM = 3.0
PLANE_ACROSS = 1.5
PLANE_HEIGHT = 2.5


@dataclass
class Picture:
    """A picture written for the report.

    Attributes:
        path: The PNG file.
        caption: What it shows, for the report.
    """

    path: Path
    caption: str


def cannot_render() -> Optional[str]:
    """Why PyVista cannot draw off screen here, or None when it can."""
    try:
        import pyvista as pv
    except ImportError:
        return "PyVista is not installed (pip install 'ifc-structural-mechanics[wind]')"
    try:
        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        plotter.screenshot()
        plotter.close()
    except Exception as error:  # noqa: BLE001 - any failure means no rendering
        return f"PyVista cannot render off screen: {error}"
    return None


def _read(case: Path):
    """The air and the building surfaces of the case's last time, CFD frame."""
    import pyvista as pv

    step = vtk_step(case)
    internal = step / "internal.vtu"
    if not internal.exists():
        raise FileNotFoundError(f"{internal} is missing")
    vtps = sorted((step / "boundary").glob("buildings*.vtp"))
    if not vtps:
        raise FileNotFoundError(f"{step / 'boundary'} has no buildings*.vtp")
    air = pv.read(str(internal))
    if "U" not in air.cell_data:
        raise ValueError(f"{internal} has no cell data U")
    air.cell_data["speed"] = np.linalg.norm(air.cell_data["U"], axis=1)
    surfaces = [pv.read(str(v)) for v in vtps]
    for surface, path in zip(surfaces, vtps):
        for name in ("pStatic", "Cp"):
            if name not in surface.cell_data:
                raise ValueError(f"{path} has no cell data {name}")
    return air, surfaces


def _in_box(mesh: Any, lower: np.ndarray, upper: np.ndarray) -> Any:
    """The part of mesh inside an axis-aligned box, cut at its sides."""
    if mesh.n_cells == 0:
        return mesh
    bounds = (lower[0], upper[0], lower[1], upper[1], lower[2], upper[2])
    return mesh.clip_box([float(v) for v in bounds], invert=False)


def _turned(mesh: Any, direction: float) -> Any:
    """A copy of a CFD-frame mesh in the model's axes."""
    return mesh.rotate_z(direction, point=(0.0, 0.0, 0.0), inplace=False)


class _Scene:
    """What every picture of one direction shares."""

    def __init__(self, surfaces, direction: float, north: float, label: str):
        self.direction = direction
        self.north = north
        self.label = label
        points = np.concatenate([np.asarray(s.points) for s in surfaces])
        self.lower, self.upper = points.min(0), points.max(0)
        self.size = np.maximum(self.upper - self.lower, 1e-6)
        self.centre = 0.5 * (self.lower + self.upper)
        self.ground = min(float(self.lower[2]), 0.0)
        self.height = float(self.upper[2]) - self.ground
        a = np.radians(direction)
        self.wind = np.array([np.cos(a), np.sin(a), 0.0])
        self.across = np.array([-np.sin(a), np.cos(a), 0.0])
        self.model_centre = _turn(self.centre, direction)

    def plotter(self):
        import pyvista as pv

        return pv.Plotter(off_screen=True, window_size=list(WINDOW))

    def arrows(self, plotter) -> None:
        """The wind's way and true north, in the model's axes.

        Above the building and to the side every view is seen from, so they
        stand clear of the building and of the planes through its middle.
        """
        reach = 0.3 * float(self.size.max())
        side = -self.across * (0.5 * float(self.size[1]) + 0.5 * reach)
        top = np.array([0.0, 0.0, self.ground + 1.15 * self.height + 0.2 * reach])
        start = self.model_centre * np.array([1.0, 1.0, 0.0]) + side + top
        start = start - self.wind * (0.5 * float(self.size[0]) + reach)
        a = np.radians(self.north)
        north = np.array([np.cos(a), np.sin(a), 0.0])
        north_start = self.model_centre * np.array([1.0, 1.0, 0.0]) + side + top
        north_start = north_start + self.wind * (0.5 * float(self.size[0]) + reach)
        plotter.add_arrows(
            np.array([start, north_start]),
            np.array([self.wind, north]),
            mag=reach,
            color="black",
        )
        plotter.add_point_labels(
            np.array([start + self.wind * reach, north_start + north * reach]),
            ["wind", "N"],
            font_size=20,
            text_color="black",
            shape=None,
            show_points=False,
            always_visible=True,
        )

    def finish(self, plotter, title: str, view, viewup=(0.0, 0.0, 1.0), zoom=1.2):
        plotter.add_text(f"{self.label}: {title}", font_size=12)
        plotter.view_vector(tuple(float(v) for v in view), viewup=viewup)
        plotter.reset_camera()
        plotter.camera.zoom(zoom)
        plotter.show_axes()

    def upwind_view(self) -> np.ndarray:
        return -self.wind - 0.8 * self.across + np.array([0.0, 0.0, 0.5])

    def downwind_view(self) -> np.ndarray:
        return self.wind + 0.8 * self.across + np.array([0.0, 0.0, 0.5])


def _turn(point: np.ndarray, direction: float) -> np.ndarray:
    a = np.radians(direction)
    x, y, z = point
    return np.array([x * np.cos(a) - y * np.sin(a), x * np.sin(a) + y * np.cos(a), z])


def _symmetric_limit(values: np.ndarray) -> float:
    """The 99th percentile of |values|, so a few corner cells do not wash out."""
    values = np.abs(np.asarray(values, dtype=float))
    if values.size == 0:
        return 1.0
    return float(np.percentile(values, 99)) or float(values.max()) or 1.0


def _surface_picture(
    scene: _Scene,
    surfaces: Sequence[Any],
    values: Sequence[np.ndarray],
    path: Path,
    title: str,
    bar: str,
    view: np.ndarray,
) -> None:
    limit = _symmetric_limit(np.concatenate(values))
    plotter = scene.plotter()
    for surface, value in zip(surfaces, values):
        shown = _turned(surface, scene.direction)
        shown.cell_data["shown"] = value
        plotter.add_mesh(
            shown,
            scalars="shown",
            preference="cell",
            cmap="RdBu_r",
            clim=(-limit, limit),
            scalar_bar_args={"title": bar},
        )
    scene.arrows(plotter)
    scene.finish(plotter, title, view)
    plotter.screenshot(str(path))
    plotter.close()


def _building(plotter, scene: _Scene, surfaces) -> None:
    for surface in surfaces:
        plotter.add_mesh(_turned(surface, scene.direction), color="lightgrey")


def _plane_picture(
    scene: _Scene, air: Any, surfaces, plane: Any, path: Path, title: str, view, up
) -> None:
    top = float(air.cell_data["speed"].max()) or 1.0
    plotter = scene.plotter()
    _building(plotter, scene, surfaces)
    shown = _turned(plane, scene.direction)
    plotter.add_mesh(
        shown,
        scalars="speed",
        preference="cell",
        cmap="turbo",
        clim=(0.0, top),
        scalar_bar_args={"title": "Wind speed (m/s)"},
    )
    scene.arrows(plotter)
    scene.finish(plotter, title, view, viewup=up, zoom=1.0)
    plotter.screenshot(str(path))
    plotter.close()


def direction_pictures(
    case: Path,
    out_dir: Path,
    prefix: str,
    direction: float,
    north: float,
    label: str,
    pressure_factors: Union[float, np.ndarray, None] = None,
) -> List[Picture]:
    """Draw the pictures of one direction's finished case.

    Args:
        case: The case directory.
        out_dir: Where the PNG files go.
        prefix: Starts each file's name, so directions do not overwrite each
            other.
        direction: The way the wind blows, anticlockwise from the model's +x.
        north: True north, degrees anticlockwise from the model's +x.
        label: Names the direction in each picture's title.
        pressure_factors: The factor from each CFD face's mean pressure to
            its design pressure, one for all or one a face in the order
            ``read_case()`` gives them; None to leave that picture out.

    Returns:
        The pictures, in the order the report shows them.

    Raises:
        FileNotFoundError, ValueError: For a case without the output the
            pictures need.
    """
    with _quiet_vtk():
        return _direction_pictures(
            Path(case),
            Path(out_dir),
            prefix,
            direction,
            north,
            label,
            pressure_factors,
        )


@contextmanager
def _quiet_vtk():
    """VTK's log off: slicing a polyhedral cell it cannot triangulate warns."""
    try:
        from vtkmodules.vtkCommonCore import vtkLogger
    except ImportError:
        yield
        return
    before = vtkLogger.GetCurrentVerbosityCutoff()
    vtkLogger.SetStderrVerbosity(vtkLogger.VERBOSITY_ERROR)
    try:
        yield
    finally:
        vtkLogger.SetStderrVerbosity(before)


def _direction_pictures(
    case: Path,
    out_dir: Path,
    prefix: str,
    direction: float,
    north: float,
    label: str,
    pressure_factors: Union[float, np.ndarray, None],
) -> List[Picture]:
    air, surfaces = _read(case)
    scene = _Scene(surfaces, direction, north, label)
    out_dir.mkdir(parents=True, exist_ok=True)
    pictures: List[Picture] = []

    def path(name: str) -> Path:
        return out_dir / f"{prefix}_{name}.png"

    cp = [np.asarray(s.cell_data["Cp"], dtype=float) for s in surfaces]
    for side, view in (
        ("upwind", scene.upwind_view()),
        ("downwind", scene.downwind_view()),
    ):
        _surface_picture(
            scene,
            surfaces,
            cp,
            path(f"cp_{side}"),
            f"pressure coefficient seen from {side}",
            "Cp (red pressure, blue suction)",
            view,
        )
        pictures.append(
            Picture(
                path(f"cp_{side}"),
                f"Mean pressure coefficient Cp on the surfaces, seen from {side}.",
            )
        )

    size, lower, upper = scene.size, scene.lower, scene.upper
    box_lower = np.array(
        [
            lower[0] - PLANE_UPSTREAM * size.max(),
            lower[1] - PLANE_ACROSS * size.max(),
            scene.ground,
        ]
    )
    box_upper = np.array(
        [
            upper[0] + PLANE_DOWNSTREAM * size.max(),
            upper[1] + PLANE_ACROSS * size.max(),
            scene.ground + PLANE_HEIGHT * scene.height,
        ]
    )
    vertical = _in_box(
        air.slice(normal=(0.0, 1.0, 0.0), origin=tuple(scene.centre)),
        box_lower,
        box_upper,
    )
    middle = scene.ground + 0.5 * scene.height
    horizontal = _in_box(
        air.slice(normal=(0.0, 0.0, 1.0), origin=(*scene.centre[:2], middle)),
        box_lower,
        box_upper,
    )
    # Looking along the cross-wind axis the wind runs left to right; from
    # above, with the cross-wind axis up the picture, it runs left to right
    _plane_picture(
        scene,
        air,
        surfaces,
        vertical,
        path("speed_vertical"),
        "wind speed in a vertical plane along the wind",
        -scene.across,
        (0.0, 0.0, 1.0),
    )
    pictures.append(
        Picture(
            path("speed_vertical"),
            "Wind speed in the vertical plane along the wind through the middle "
            "of the building.",
        )
    )
    _plane_picture(
        scene,
        air,
        surfaces,
        horizontal,
        path("speed_horizontal"),
        f"wind speed at {middle - scene.ground:.3g} m above the ground",
        (0.0, 0.0, 1.0),
        tuple(scene.across),
    )
    pictures.append(
        Picture(
            path("speed_horizontal"),
            f"Wind speed in a horizontal plane at half the height, "
            f"{middle - scene.ground:.3g} m above the ground.",
        )
    )

    _streamlines(scene, air, surfaces, path("streamlines"))
    pictures.append(
        Picture(
            path("streamlines"),
            "Streamlines from a rake upstream, coloured by wind speed.",
        )
    )

    if pressure_factors is not None:
        pressure = np.concatenate(
            [np.asarray(s.cell_data["pStatic"], dtype=float) for s in surfaces]
        )
        factors = np.atleast_1d(np.asarray(pressure_factors, dtype=float))
        if factors.size not in (1, pressure.size):
            raise ValueError(
                f"{factors.size} design factors for {pressure.size} CFD faces"
            )
        pressure = pressure * factors
        values, start = [], 0
        for surface in surfaces:
            values.append(pressure[start : start + surface.n_cells])
            start += surface.n_cells
        _surface_picture(
            scene,
            surfaces,
            values,
            path("design_pressure"),
            "design pressure of the load case",
            "Design pressure (Pa)",
            scene.upwind_view(),
        )
        pictures.append(
            Picture(
                path("design_pressure"),
                "The design pressure on each CFD face, from which the load "
                "case's forces were binned onto the members (positive presses "
                "on the surface).",
            )
        )
    return pictures


def _streamlines(scene: _Scene, air: Any, surfaces, path: Path) -> None:
    size, lower, upper = scene.size, scene.lower, scene.upper
    ys = np.linspace(lower[1] - 0.3 * size[1], upper[1] + 0.3 * size[1], 26)
    zs = np.linspace(
        scene.ground + 0.03 * scene.height, scene.ground + 1.15 * scene.height, 18
    )
    x = lower[0] - RAKE_UPSTREAM * size.max()
    import pyvista as pv

    seeds = pv.PolyData(np.array([[x, y, z] for y in ys for z in zs]))
    points = air.cell_data_to_point_data()
    lines = points.streamlines_from_source(
        seeds,
        vectors="U",
        max_length=4.0 * float(size.max()),
        integration_direction="forward",
        max_step_length=float(size.max()) / 50.0,
        integrator_type=45,
    )
    # Interpolation in polyhedral cells can give speeds faster than any cell:
    # the colours stop at the fastest cell
    top = float(air.cell_data["speed"].max()) or 1.0
    plotter = scene.plotter()
    _building(plotter, scene, surfaces)
    if lines.n_points:
        lines.point_data["speed"] = np.linalg.norm(lines.point_data["U"], axis=1)
        plotter.add_mesh(
            _turned(lines, scene.direction),
            scalars="speed",
            line_width=2,
            cmap="turbo",
            clim=(0.0, top),
            scalar_bar_args={"title": "Wind speed (m/s)"},
        )
    scene.arrows(plotter)
    scene.finish(plotter, "streamlines", scene.upwind_view(), zoom=1.3)
    plotter.screenshot(str(path))
    plotter.close()
