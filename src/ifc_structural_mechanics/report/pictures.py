"""The pictures of a structural analysis report, through ``visualization/``.

Which pictures depend on what the results have: the loads of each load case
and the deformed shape, bending moments and slab moments of the result that
moves most in a static analysis; the first modes of a modal analysis; the
first mode of the governing set of loads of a buckling analysis.
"""

import logging
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from .structural import Picture, Results, largest

logger = logging.getLogger(__name__)

PICTURES = "pictures"

# How many modes of a modal analysis are drawn
MODES_DRAWN = 3


def cannot_render() -> Optional[str]:
    """Why PyVista cannot draw off screen here, or None when it can."""
    try:
        import pyvista as pv
    except ImportError:
        return "PyVista is not installed (pip install 'ifc-structural-mechanics[viz]')"
    try:
        plotter = pv.Plotter(off_screen=True, window_size=[64, 64])
        plotter.screenshot()
        plotter.close()
    except Exception as error:  # noqa: BLE001 - any failure means no rendering
        return f"PyVista cannot render off screen: {error}"
    return None


def _file_name(text: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in text.lower())


def planned(results: Results) -> List[Tuple[str, str, dict]]:
    """The pictures to draw: file name, caption, and ``render()``'s options."""
    pictures: List[Tuple[str, str, dict]] = []
    if results.analysis_type == "modal":
        modes = (results.data.get("modal") or {}).get("modes") or []
        for m in [m for m in modes if not m.get("mechanism")][:MODES_DRAWN]:
            pictures.append(
                (
                    f"mode_{m['mode']}.png",
                    f"Mode {m['mode']}, {m['frequency_Hz']:.3g} Hz",
                    {"mode": m["mode"]},
                )
            )
        return pictures
    if results.analysis_type == "linear_buckling":
        buckling = results.data.get("buckling") or {}
        modes = [m for m in buckling.get("modes") or [] if m.get("factor", 0) > 0]
        if modes:
            pictures.append(
                (
                    "buckling_mode.png",
                    f"Buckling mode {modes[0]['mode']} of "
                    f"{buckling.get('reference_load_case')}, factor "
                    f"{modes[0]['factor']:.3g}",
                    {"mode": modes[0]["mode"]},
                )
            )
        return pictures
    for case in results.cases:
        pictures.append(
            (
                f"loads_{_file_name(case)}.png",
                f"The loads of {case} as given to the solver",
                {"case": case, "loads": True},
            )
        )
    # An earthquake has no deformed shape: how far each point moves is not at
    # one time
    names = results.result_names()
    shaken = results.earthquake_combinations()
    still = largest(
        results,
        results.members,
        ("max_displacement_m",),
        [n for n in names if n not in shaken],
    )
    if still is not None:
        name = still[2]
        pictures.append(
            (
                "deformed.png",
                f"Deformed shape and reactions under {name}, which moves most"
                + (" of those without an earthquake" if shaken else ""),
                {
                    "case" if name in results.cases else "combination": name,
                    "reactions": True,
                },
            )
        )
    found = largest(results, results.members, ("max_displacement_m",), names)
    if found is None:
        return pictures
    name = found[2]
    which = {"case": name} if name in results.cases else {"combination": name}
    if any(m.get("type") == "curve" for m in results.members):
        pictures.append(
            ("Mf1.png", f"Bending moment Mf1 under {name}", dict(which, field="Mf1"))
        )
    if name in results.cases and any(
        m.get("type") == "surface" and m.get("surface_fields") for m in results.members
    ):
        pictures.append(
            (
                "mx.png",
                f"Moment per unit width mx of the surface members under {name}",
                dict(which, field="mx"),
            )
        )
    return pictures


def draw(
    output_dir: Path, report_dir: Path, results: Results, progress=logger.info
) -> Tuple[List[Picture], Optional[str]]:
    """Draw the report's pictures into ``pictures/`` of *report_dir*.

    Returns:
        The pictures drawn, and why there are none or some are missing.
    """
    why = cannot_render()
    if why is not None:
        return [], why
    from ..visualization.output_files import AnalysisOutput
    from ..visualization.plot import render

    pictures_dir = report_dir / PICTURES
    pictures_dir.mkdir(parents=True, exist_ok=True)
    for old in pictures_dir.glob("*.png"):
        old.unlink()
    output = AnalysisOutput(str(output_dir))
    drawn: List[Picture] = []
    failed: List[str] = []
    for file_name, caption, options in planned(results):
        progress(f"Report picture: {caption}")
        try:
            plotter = render(output, off_screen=True, **options)
            plotter.screenshot(str(pictures_dir / file_name))
            plotter.close()
        except (FileNotFoundError, ValueError) as error:
            failed.append(f"{caption}: {error}")
            continue
        drawn.append(Picture(f"{PICTURES}/{file_name}", caption))
    return drawn, "; ".join(failed) or None


def missing(pictures: Sequence[Picture], why: Optional[str]) -> Optional[str]:
    """The text of ``W-REP-001``, or None when nothing is missing."""
    if why is None:
        return None
    if not pictures:
        return f"No pictures: {why}."
    return f"Some pictures were not drawn: {why}."
