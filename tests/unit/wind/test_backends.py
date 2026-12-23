"""Running OpenFOAM, and the convergence check, without OpenFOAM."""

from pathlib import Path
from typing import List

import pytest

from ifc_structural_mechanics.utils.error_handling import WindLoadError
from ifc_structural_mechanics.wind import backends
from ifc_structural_mechanics.wind.backends import (
    Backend,
    LocalBackend,
    PodmanBackend,
    check_convergence,
    completed,
    find_backend,
    force_history,
)

HEADER = (
    "# Forces\n# CofR : (0 0 0)\n"
    "# Time total_x total_y total_z pressure_x pressure_y pressure_z "
    "viscous_x viscous_y viscous_z\n"
)


def _forces(case: Path, rows):
    path = case / "postProcessing" / "buildingForces" / "0" / "force.dat"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"{t} {fx + 1:.6e} {fy:.6e} {fz:.6e} {fx:.6e} {fy:.6e} {fz:.6e} 1 0 0"
        for t, fx, fy, fz in rows
    ]
    path.write_text(HEADER + "\n".join(lines) + "\n")


def _log(case: Path, application: str, last: str = "End"):
    (case / f"log.{application}").write_text(f"Starting\nTime = 1\n\n{last}\n\n")


def test_the_pressure_force_is_read(tmp_path):
    _forces(tmp_path, [(10, 5.0, 1.0, 2.0), (20, 6.0, 1.0, 2.0)])
    history = force_history(tmp_path)
    assert history.tolist() == [[10, 5, 1, 2], [20, 6, 1, 2]]


def test_a_steady_force_has_converged(tmp_path):
    rows = [(t, 1000.0 + 500.0 / t, 0.0, 300.0) for t in range(10, 410, 10)]
    _forces(tmp_path, rows)
    moved = check_convergence(tmp_path)
    assert 0 < moved < 0.01


def test_a_force_still_moving_has_not(tmp_path):
    rows = [(t, 1000.0 + t, 0.0, 300.0) for t in range(10, 410, 10)]
    _forces(tmp_path, rows)
    with pytest.raises(WindLoadError) as error:
        check_convergence(tmp_path)
    assert error.value.code == "E-WND-009"
    assert "--iterations" in str(error.value)


def test_a_run_that_met_its_residual_targets_has_converged(tmp_path):
    (tmp_path / "log.simpleFoam").write_text(
        "Time = 212\n\nSIMPLE solution converged in 212 iterations\n\nEnd\n"
    )
    assert check_convergence(tmp_path) == 0.0


def test_no_force_history_is_an_error(tmp_path):
    with pytest.raises(WindLoadError) as error:
        check_convergence(tmp_path)
    assert error.value.code == "E-WND-009"


class _Script(Backend):
    """Runs a shell script in the case, as a backend runs Allrun."""

    name = "script"

    def __init__(self, script: str):
        self.script = script

    def command(self, case: Path) -> List[str]:
        return ["sh", "-c", self.script]


def test_a_run_whose_applications_all_end_is_complete(tmp_path):
    _Script(
        "mkdir VTK; printf 'x\\nEnd\\n' > log.simpleFoam; "
        "printf 'Wrote\\nEnd: 0.68 s, 338132 kB (peak)\\n' > log.foamToVTK"
    ).run(tmp_path)
    assert completed(tmp_path)
    assert (tmp_path / "log.Allrun").exists()


def test_an_application_that_stops_is_an_error(tmp_path):
    with pytest.raises(WindLoadError) as error:
        _Script(
            "printf 'x\\nEnd\\n' > log.blockMesh; "
            "printf '--> FOAM FATAL ERROR: no\\n' > log.snappyHexMesh"
        ).run(tmp_path)
    assert error.value.code == "E-WND-008"
    assert "snappyHexMesh failed" in str(error.value)
    assert not completed(tmp_path)


def test_a_failing_exit_status_is_an_error(tmp_path):
    with pytest.raises(WindLoadError) as error:
        _Script("echo broken; exit 3").run(tmp_path)
    assert error.value.code == "E-WND-008"
    assert "exit status 3" in str(error.value)
    assert "broken" in (tmp_path / "log.Allrun").read_text()


def test_backend_commands(tmp_path):
    assert LocalBackend().command(tmp_path) == ["./Allrun"]
    assert LocalBackend(wrapper="openfoam2606").command(tmp_path) == [
        "openfoam2606",
        "./Allrun",
    ]
    podman = PodmanBackend().command(tmp_path)
    assert podman[:3] == ["podman", "run", "--rm"]
    assert f"{tmp_path}:/home/openfoam:Z" in podman
    assert podman[-2:] == [backends.IMAGE, "./Allrun"]


def test_auto_prefers_local_openfoam(monkeypatch):
    monkeypatch.setenv("WM_PROJECT_DIR", "/opt/openfoam")
    monkeypatch.setattr(backends.shutil, "which", lambda name: "/usr/bin/" + name)
    assert isinstance(find_backend("auto"), LocalBackend)
    assert isinstance(find_backend("podman"), PodmanBackend)


def test_the_wrapper_is_local_openfoam(monkeypatch):
    monkeypatch.delenv("WM_PROJECT_DIR", raising=False)
    monkeypatch.setattr(
        backends.shutil,
        "which",
        lambda name: "/usr/bin/openfoam2606" if name == "openfoam2606" else None,
    )
    assert find_backend("auto") == LocalBackend(wrapper="openfoam2606")


def test_no_openfoam_is_an_error(monkeypatch):
    monkeypatch.delenv("WM_PROJECT_DIR", raising=False)
    monkeypatch.setattr(backends.shutil, "which", lambda name: None)
    for name in ("auto", "local", "podman"):
        with pytest.raises(WindLoadError) as error:
            find_backend(name)
        assert error.value.code == "E-WND-007"
