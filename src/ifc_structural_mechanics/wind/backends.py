"""Running OpenFOAM on a wind case, and checking that it converged.

OpenFOAM is not a Python package. A backend runs a case's ``Allrun``
(``wind/templates/Allrun``) with OpenFOAM v2606 set up:

- ``LocalBackend``: OpenFOAM installed on this machine, either set up in the
  environment (``WM_PROJECT_DIR``) or by OpenCFD's ``openfoam2606`` wrapper.
- ``PodmanBackend``: OpenCFD's container image, with the case directory
  mounted as the container's home.

``check_convergence()`` decides whether a run's loads can be used. simpleFoam
seldom meets the residual targets of ``fvSolution`` on a building (none of
the research runs did in 400 iterations), so the test is the force on the
building: over the last quarter of the iterations it must not move by more
than 1% of its final size. A run that ends early on the residual targets has
converged. See ``docs/design/wind.md``.
"""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import numpy as np

from ..utils.error_handling import WindLoadError

IMAGE = "docker.io/opencfd/openfoam-run:2606"
WRAPPER = "openfoam2606"
# The force may move by this fraction of its final size over the last part
STEADY = 0.01
# The last part of the iterations the force is tested over
STEADY_PART = 0.25


class Backend:
    """A way of running OpenFOAM."""

    name = "backend"

    def command(self, case: Path) -> List[str]:
        """The command that runs the case's Allrun."""
        raise NotImplementedError

    def run(self, case: Path) -> None:
        """Run the case's Allrun; its output goes to ``log.Allrun``.

        Raises:
            WindLoadError: ``E-WND-008`` when it fails.
        """
        case = Path(case).resolve()
        log = case / "log.Allrun"
        with open(log, "w") as out:
            try:
                status = subprocess.run(
                    self.command(case),
                    cwd=case,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    check=False,
                ).returncode
            except OSError as error:
                raise WindLoadError(
                    f"OpenFOAM could not be started ({self.name}): {error}",
                    code="E-WND-008",
                ) from error
        failed = _failed_application(case)
        if status != 0 or failed:
            where = (
                f": {failed} failed, see {case / ('log.' + failed)}" if failed else ""
            )
            raise WindLoadError(
                f"OpenFOAM did not finish the case {case} ({self.name}, exit "
                f"status {status}){where}. Its output is in {log}.",
                code="E-WND-008",
            )


@dataclass
class LocalBackend(Backend):
    """OpenFOAM installed on this machine.

    Attributes:
        wrapper: A command that runs its arguments with OpenFOAM set up, such
            as ``openfoam2606``; None when the environment is set up already.
    """

    wrapper: Optional[str] = None
    name = "local"

    def command(self, case: Path) -> List[str]:
        """``./Allrun``, through the wrapper if there is one."""
        return ([self.wrapper] if self.wrapper else []) + ["./Allrun"]


@dataclass
class PodmanBackend(Backend):
    """OpenCFD's container image, run by podman.

    Attributes:
        image: The image; its entry point sets OpenFOAM up and starts in
            ``/home/openfoam``.
    """

    image: str = IMAGE
    name = "podman"

    def command(self, case: Path) -> List[str]:
        """``podman run`` with the case as the container's home."""
        return [
            "podman",
            "run",
            "--rm",
            "--userns=keep-id",
            "-v",
            f"{case}:/home/openfoam:Z",
            self.image,
            "./Allrun",
        ]


def find_backend(name: str = "auto", image: str = IMAGE) -> Backend:
    """The backend asked for, or the first that is there.

    Args:
        name: ``local``, ``podman``, or ``auto`` for local OpenFOAM when there
            is one, else podman.
        image: The podman image.

    Raises:
        WindLoadError: ``E-WND-007`` when the backend is not there.
    """
    local = None
    if os.environ.get("WM_PROJECT_DIR"):
        local = LocalBackend()
    elif shutil.which(WRAPPER):
        local = LocalBackend(wrapper=WRAPPER)
    podman = PodmanBackend(image=image) if shutil.which("podman") else None
    chosen = {"local": local, "podman": podman, "auto": local or podman}.get(name)
    if chosen is None:
        wanted = {
            "local": f"OpenFOAM set up in the environment or the {WRAPPER} command",
            "podman": "podman",
        }.get(name, f"OpenFOAM v2606 ({WRAPPER}) or podman")
        raise WindLoadError(
            f"The wind loads need OpenFOAM, and {wanted} was not found. "
            "Install OpenCFD's OpenFOAM v2606, or podman to run its image "
            f"{image}.",
            code="E-WND-007",
        )
    return chosen


def _failed_application(case: Path) -> Optional[str]:
    """The first application whose log does not end, None when every one did."""
    for log in sorted(case.glob("log.*"), key=lambda p: p.stat().st_mtime):
        if log.name == "log.Allrun":
            continue
        tail = log.read_text(errors="replace").rstrip().splitlines()[-30:]
        # "End" ends every application's log; foamToVTK adds its time
        if any("FOAM FATAL" in line for line in tail) or not any(
            re.match(r"End\b", line.strip()) for line in tail
        ):
            return log.name[len("log.") :]
    return None


def force_history(case: Path) -> np.ndarray:
    """The iteration and pressure force of each line of the forces output.

    Returns:
        (n, 4): iteration, then the pressure force's x, y and z, newtons.
    """
    rows = []
    for path in sorted(
        (Path(case) / "postProcessing" / "buildingForces").glob("*/force.dat")
    ):
        for line in path.read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                values = line.replace("(", " ").replace(")", " ").split()
                rows.append([float(v) for v in values[:1] + values[4:7]])
    return np.array(rows).reshape(-1, 4)


def _met_residual_targets(case: Path) -> bool:
    log = Path(case) / "log.simpleFoam"
    return log.exists() and "SIMPLE solution converged" in log.read_text(
        errors="replace"
    )


def check_convergence(
    case: Path, steady: float = STEADY, part: float = STEADY_PART
) -> float:
    """Whether the force on the building settled; how far it moved at the end.

    Returns:
        The largest change of the force over the last ``part`` of the
        iterations, as a fraction of the final force (0 when simpleFoam met
        its residual targets).

    Raises:
        WindLoadError: ``E-WND-009`` when it moved by more than ``steady``,
            or there is no force history.
    """
    if _met_residual_targets(case):
        return 0.0
    history = force_history(case)
    if len(history) < 2:
        raise WindLoadError(
            f"The case {case} has no force history "
            "(postProcessing/buildingForces), so its convergence is not known.",
            code="E-WND-009",
        )
    last = history[-1, 0]
    window = history[history[:, 0] >= last * (1.0 - part), 1:]
    final = window[-1]
    size = float(np.linalg.norm(final))
    moved = float(np.max(np.linalg.norm(window - final, axis=1))) / (size or 1.0)
    if moved > steady:
        raise WindLoadError(
            f"The CFD of {case} did not converge: over the last "
            f"{part:.0%} of its {last:g} iterations the force on the building "
            f"moved by {moved:.1%} of its final value ({size:.4g} N), more "
            f"than {steady:.0%}. Run more iterations (--iterations).",
            code="E-WND-009",
        )
    return moved


def run_case(case: Path, backend: Backend) -> float:
    """Run a case and check it converged; see ``check_convergence()``."""
    backend.run(case)
    return check_convergence(case)


def completed(case: Path) -> bool:
    """Whether a case has run to its VTK output."""
    case = Path(case)
    return (
        (case / "VTK").is_dir()
        and _failed_application(case) is None
        and (case / "log.foamToVTK").exists()
    )
