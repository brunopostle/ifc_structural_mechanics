"""``ifc-analysis wind`` end to end, with OpenFOAM itself (4co.15).

The other wind tests stand a fake in for OpenFOAM. This one runs OpenFOAM
v2606, installed or by podman (``find_backend()``), on one direction of a
closed concrete box 10 m along x, 20 m along y and 10 m high
(``tests/test_data/wind_box.ifc``, ``tools/make_models.py box`` of the
``openfoam-wind`` research repository), about 180,000 cells. It is skipped
where there is no OpenFOAM; CI's job ``test-openfoam`` installs it and fails
on a skip. Run it with ``pytest -m openfoam``.
"""

import os
from pathlib import Path

import ifcopenshell
import ifcopenshell.util.element
import numpy as np
import pytest

from ifc_structural_mechanics.utils.error_handling import WindLoadError
from ifc_structural_mechanics.wind.backends import find_backend
from ifc_structural_mechanics.wind.case import WindSettings
from ifc_structural_mechanics.wind.internal import envelope
from ifc_structural_mechanics.wind.mapping import read_case, wind_loads
from ifc_structural_mechanics.wind.run import wind_load_cases

pytest.importorskip("pyvista")

pytestmark = [pytest.mark.slow, pytest.mark.openfoam]

BOX = Path(__file__).resolve().parents[1] / "test_data" / "wind_box.ifc"
SPEED = 25.0
# Iterations enough for the force to settle within 1% over the last quarter
ITERATIONS = 400


def _backend():
    try:
        return find_backend("auto")
    except WindLoadError as error:
        pytest.skip(str(error))


def test_wind_on_a_box_from_openfoam(tmp_path):
    backend = _backend()
    processes = min(len(os.sched_getaffinity(0)), 4)
    out = tmp_path / "box_wind.ifc"
    (result,) = wind_load_cases(
        str(BOX),
        str(out),
        backend,
        bearings=[270],
        settings=WindSettings(speed=SPEED, iterations=ITERATIONS, processes=processes),
    )
    assert not result.reused
    # check_convergence() passed: the force settled
    assert result.converged <= 0.01
    # The box has no TrueNorth, so north is +y and a west wind blows along +x
    assert result.model_direction == 0.0
    # The written file adds up to the CFD's force and moment (E-WND-014
    # would have stopped the run); the force pushes the box downwind
    assert result.ifc_force == pytest.approx(result.total_force, rel=1e-3)
    fx, fy, fz = result.total_force
    # Against the windward face's 200 m2 at the inlet's velocity pressure at
    # 10 m: EN 1991-1-4 Table 7.1 gives zones D and E (h/d = 1) 0.8 + 0.5,
    # times 0.85 for the lack of correlation, 1.1. A mean CFD force within a
    # wide band of it shows the flow is a flow round a box
    q = 0.5 * 1.225 * SPEED**2
    assert 0.7 * q * 200.0 < fx < 1.5 * q * 200.0
    assert abs(fy) < 0.05 * fx
    # The roof is sucked up
    assert fz > 0
    ifc = ifcopenshell.open(str(out))
    (case,) = [
        c
        for c in ifc.by_type("IfcStructuralLoadCase")
        if ifcopenshell.util.element.get_pset(c, "BBIM_Wind")
    ]
    assert case.Name == "Wind 270" and case.ActionSource == "WIND_W"
    report = tmp_path / "box_wind_report"
    assert (report / "report.md").exists() and (report / "wind.json").exists()
    # The modal analysis before the CFD: the box's first sway along x is
    # mode 2 at 6.7 Hz (mode 1 is the roof bouncing), so it is not flexible
    assert result.along_wind.frequency > 1.0 and not result.along_wind.flexible
    assert (report / "modal" / "results.json").exists()
    # The pictures drew (W-WND-004 when they cannot)
    assert not [w for w in result.warnings if w["code"] == "W-WND-004"]
    assert list((report / "pictures").glob("*.png"))
    # OpenFOAM has the air outside only: every member is loaded from one side,
    # so it is envelope for internal pressure, facing out of the box (whose
    # middle is at 5, 10, 5)
    members, faces = read_case(result.case)
    loads = wind_loads(members, faces, result.record["surface_cell"])
    inside, both = envelope(members, loads.sides, result.model_direction)
    assert len(inside) == 5 and both == []
    for member in inside:
        assert member.outward @ (member.centroid - np.array([5.0, 10.0, 5.0])) > 0
