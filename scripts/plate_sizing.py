"""Which plates to thicken to raise a shell's natural frequencies.

An experiment (2026-12-25): the sizing of plates by trial and error, guided by
each plate's share of the energy of the modes to be raised.

For a mode of circular frequency w with its shape normalised to unit modal
mass (as CalculiX gives it), w^2 = phi' K phi. A plate's stiffness has a
membrane part that goes with its thickness t and a bending part that goes with
t^3, and its mass goes with t, so

    d(w^2)/dt = (2 / t) (U_m + 3 U_b - T)

where U_m and U_b are the plate's membrane and bending strain energy in the
mode and T its kinetic energy, ``1/2 w^2 phi' M_plate phi``. Over the whole
model the strain energies and the kinetic energies each add up to w^2 / 2, a
check of the numbers. Dividing by the plate's mass per unit thickness, rho A,
gives the frequency gained per kilogram of steel added there: the ranking.

The energies come from a modal analysis by this library, run again by
CalculiX with stresses asked for in the frequency step (the library asks for
displacements only). Each plate's membrane forces and moments per length at
its nodes come from ``SurfaceMesh.forces()``, as for ``surface_fields``, and
give the energy densities

    U_m = (nx^2 + ny^2 - 2 nu nx ny + 2 (1 + nu) nxy^2) / (2 E t)
    U_b = 6 (mx^2 + my^2 - 2 nu mx my + 2 (1 + nu) mxy^2) / (E t^3)

integrated over the plate's triangles. Transverse shear energy is left out.

    PYTHONPATH=src python3 scripts/plate_sizing.py energies model.ifc --work DIR

``iterate`` repeats it: each round moves the plates that gain most per kg up
to the next plate size, until about ``--budget`` kg has been added, predicts
the frequencies from the sensitivities, writes a copy of the IFC file with the
new thicknesses and analyses that. The modes to raise are those under
``--target``, each weighted by how far short it is, so the lowest leads. It
stops when every mode found is above the target.

    PYTHONPATH=src python3 scripts/plate_sizing.py iterate model.ifc --work DIR

Options of ``iterate``: ``--max`` and ``--min`` limit the superstructure's
plates (``--base-max``, ``--base-min`` the base, plates thicker than
``--base-above``), ``--start`` starts it at one size (else plates under
``--min`` are raised to it); ``--band`` makes the zones the design
variables, each developable surface (split at creases over ``--crease``
degrees) cut into height bands, one thickness each; ``--trim`` takes steel
off once every mode is above the target, the zones losing least per kg
first, and reports the lightest round that met it. ``--hold`` names plates (a
JSON file of GlobalId to least thickness, m) to keep at that size or more,
each a zone of its own: plates a static check found highly stressed. ``zones`` counts a
design's surfaces and zones of one thickness.

``check`` reads a static analysis's ``results.json``: each plate's largest
face stress over each Purpose's combinations (n/t +- 6m/t^2 by its own
thickness, about 13% above the solver's von Mises on sliver_shell), the
largest displacements, and for each plate over S355's yield strength at ULS
the plate size its forces and moments would need (``--output`` writes a copy
with those).

    PYTHONPATH=src python3 scripts/plate_sizing.py check DIR [--ifc model.ifc --output resized.ifc]

On sliver_shell (2026-12-25, bead jdf), ten rounds of 1 t raised n1 from
0.36 to 1.00 Hz with 10 t of steel at the root, and took the ULS stress from
1,493 to 147 MPa: the plates the first mode ranked first were the most
overstressed.

Generated with the assistance of an AI coding tool.
"""

import argparse
import csv
import json
import math
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np

from ifc_structural_mechanics.analysis.calculix_runner import find_calculix
from ifc_structural_mechanics.export.surface_fields import SurfaceMesh
from ifc_structural_mechanics.visualization.output_files import ResultFile

_MEMBER = re.compile(r"^\*\* Member (\S+)")


@dataclass
class Shells:
    """The shell elements, sections and materials of a CalculiX input file."""

    positions: Dict[int, np.ndarray] = field(default_factory=dict)
    # {member GlobalId: {element: shell nodes}}
    elements: Dict[str, Dict[int, List[int]]] = field(default_factory=dict)
    thickness: Dict[str, float] = field(default_factory=dict)
    # {member GlobalId: (E, nu, rho)}
    material: Dict[str, tuple] = field(default_factory=dict)


def read_shells(inp: Path) -> Shells:
    """Members, their shell elements, thicknesses and materials."""
    shells = Shells()
    all_elements: Dict[int, List[int]] = {}
    sets: Dict[str, List[int]] = {}
    set_member: Dict[str, str] = {}
    materials: Dict[str, list] = {}
    sections: Dict[str, tuple] = {}
    keyword, options, member, current, pending = None, {}, None, None, []
    material = None
    for raw in inp.read_text().splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("**"):
            found = _MEMBER.match(line)
            if found:
                member = found.group(1)
            continue
        if line.startswith("*"):
            parts = [p.strip() for p in line.split(",")]
            keyword = parts[0].upper()
            options = {
                k.strip().upper(): v.strip()
                for k, _, v in (p.partition("=") for p in parts[1:])
            }
            current = None
            if keyword == "*ELSET":
                name = options["ELSET"]
                current = sets.setdefault(name, [])
                if member is not None:
                    set_member[name] = member
                member = None
            elif keyword == "*MATERIAL":
                material = options["NAME"]
                materials[material] = [None, None, None]
            continue
        values = [v.strip() for v in line.split(",") if v.strip()]
        if keyword == "*NODE":
            shells.positions[int(values[0])] = np.array([float(v) for v in values[1:4]])
        elif keyword == "*ELEMENT":
            pending.extend(values)
            if line.endswith(","):
                continue
            if options.get("TYPE", "").upper() in ("S6", "S3"):
                numbers = [int(v) for v in pending]
                all_elements[numbers[0]] = numbers[1:]
            pending = []
        elif current is not None:
            current.extend(int(v) for v in values if v.isdigit())
        elif keyword == "*ELASTIC":
            materials[material][0:2] = [float(values[0]), float(values[1])]
        elif keyword == "*DENSITY":
            materials[material][2] = float(values[0])
        elif keyword == "*SHELL SECTION":
            sections[options["ELSET"]] = (options["MATERIAL"], float(values[0]))
    for name, (mat, t) in sections.items():
        guid = set_member.get(name)
        if guid is None:
            continue
        shells.elements[guid] = {
            e: all_elements[e] for e in sets[name] if e in all_elements
        }
        shells.thickness[guid] = t
        shells.material[guid] = tuple(materials[mat])
    return shells


def with_stresses(directory: Path) -> Path:
    """Run the modal analysis's input again with stresses in the frequency step.

    Returns the result file of the run, in ``directory/stresses``.
    """
    text = (directory / "analysis.inp").read_text()
    at = text.index("*FREQUENCY")
    end = text.index("*END STEP", at)
    patched = text[:end] + "*EL FILE\nS\n" + text[end:]
    run = directory / "stresses"
    run.mkdir(exist_ok=True)
    (run / "analysis.inp").write_text(patched)
    subprocess.run(
        [find_calculix(), "analysis"],
        cwd=run,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    return run / "analysis.frd"


def _triangle_areas(points: np.ndarray, triangles: Sequence[tuple]) -> np.ndarray:
    tri = np.asarray(triangles, dtype=int)
    a, b, c = points[tri[:, 0]], points[tri[:, 1]], points[tri[:, 2]]
    return 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)


def _integrate(values: np.ndarray, triangles, areas: np.ndarray) -> float:
    """The integral over the triangles of a field given at their corners."""
    tri = np.asarray(triangles, dtype=int)
    return float((values[tri].mean(axis=1) * areas).sum())


@dataclass
class PlateEnergy:
    """One plate's energies in each mode (J, for unit modal mass)."""

    guid: str
    thickness: float
    area: float
    mass: float
    membrane: List[float]
    bending: List[float]
    kinetic: List[float]


def plate_energies(directory: Path, frd: Path) -> tuple:
    """Each plate's energies in each mode, and the modes' frequencies."""
    modes = json.loads((directory / "results.json").read_text())["modal"]["modes"]
    shells = read_shells(directory / "analysis.inp")
    result = ResultFile(str(frd))
    disp = [result.read(o) for o in result.offsets("DISP")]
    stress = [result.read(o) for o in result.offsets("STRESS")]
    if len(disp) != len(modes) or len(stress) != len(modes):
        raise RuntimeError(
            f"{len(modes)} modes but {len(disp)} shapes and {len(stress)} "
            "stress blocks in the result file"
        )
    omega2 = [(2 * math.pi * m["frequency_Hz"]) ** 2 for m in modes]
    plates = []
    for guid, elements in shells.elements.items():
        e_mod, nu, rho = shells.material[guid]
        t_own = shells.thickness[guid]
        mesh = SurfaceMesh(
            elements, shells.positions, result.element_nodes, result.coordinates
        )
        if mesh.axes is None or not len(mesh.solid):
            raise RuntimeError(f"Plate {guid} has no expanded nodes")
        areas = _triangle_areas(mesh.points, mesh.triangles)
        area = float(areas.sum())
        # The solver's thickness at each node (the largest of the plates there)
        t_node = mesh.top - mesh.bottom
        um, ub, kin = [], [], []
        for k in range(len(modes)):
            forces = mesh.forces(stress[k])
            moved = mesh.displacements(disp[k])
            if forces is None or moved is None:
                raise RuntimeError(f"Plate {guid}: mode {k + 1} is missing values")
            nx, ny, nxy, mx, my, mxy = forces[:, :6].T
            dm = (nx**2 + ny**2 - 2 * nu * nx * ny + 2 * (1 + nu) * nxy**2) / (
                2 * e_mod * t_node
            )
            db = (
                6
                * (mx**2 + my**2 - 2 * nu * mx * my + 2 * (1 + nu) * mxy**2)
                / (e_mod * t_node**3)
            )
            dk = 0.5 * omega2[k] * rho * t_own * (moved**2).sum(axis=1)
            um.append(_integrate(dm, mesh.triangles, areas))
            ub.append(_integrate(db, mesh.triangles, areas))
            kin.append(_integrate(dk, mesh.triangles, areas))
        plates.append(PlateEnergy(guid, t_own, area, rho * t_own * area, um, ub, kin))
    return modes, plates


def sensitivities(modes, plates, targets: Sequence[int]) -> List[dict]:
    """Each plate's frequency gain per kg added, for the target modes.

    ``df/dm`` (Hz/kg) of mode k is ``d(w^2)/dt / (8 pi^2 f rho A)``.
    """
    rows = []
    for p in plates:
        row = {
            "guid": p.guid,
            "thickness_mm": round(p.thickness * 1000, 1),
            "area_m2": p.area,
            "mass_kg": p.mass,
        }
        rho_area = p.mass / p.thickness
        total = 0.0
        for k in targets:
            f = modes[k]["frequency_Hz"]
            dl_dt = 2 / p.thickness * (p.membrane[k] + 3 * p.bending[k] - p.kinetic[k])
            df_dm = dl_dt / (8 * math.pi**2 * f * rho_area)
            omega2 = (2 * math.pi * f) ** 2
            row[f"m{k + 1}_membrane"] = 2 * p.membrane[k] / omega2
            row[f"m{k + 1}_bending"] = 2 * p.bending[k] / omega2
            row[f"m{k + 1}_kinetic"] = 2 * p.kinetic[k] / omega2
            row[f"m{k + 1}_df_dm_Hz_per_t"] = df_dm * 1000
            total += df_dm
        row["df_dm_Hz_per_t"] = total * 1000
        rows.append(row)
    rows.sort(key=lambda r: -r["df_dm_Hz_per_t"])
    return rows


def run_modal(ifc: Path, directory: Path, mesh_size: float, modes: int) -> None:
    """A modal analysis by this library into ``directory``."""
    from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

    if directory.exists():
        shutil.rmtree(directory)
    result = analyze_ifc(
        str(ifc),
        str(directory),
        analysis_type="modal",
        num_modes=modes,
        mesh_size=mesh_size,
    )
    if result.get("status") == "failed":
        raise RuntimeError(f"The modal analysis failed: {result.get('errors')}")


def report_energies(modes, plates, targets) -> None:
    """Print the check of the energies and the plates that gain most."""
    for k, m in enumerate(modes):
        half = 0.5 * (2 * math.pi * m["frequency_Hz"]) ** 2
        um = sum(p.membrane[k] for p in plates) / half
        ub = sum(p.bending[k] for p in plates) / half
        kin = sum(p.kinetic[k] for p in plates) / half
        print(
            f"mode {k + 1:2d} {m['frequency_Hz']:7.3f} Hz: strain energy "
            f"{um + ub:5.3f} of w^2/2 (membrane {um:5.3f}, bending {ub:5.3f}), "
            f"kinetic {kin:5.3f}"
        )


def energies(args) -> None:
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    directory = work / "modal"
    if not args.reuse:
        run_modal(Path(args.ifc), directory, args.mesh_size, args.modes)
    frd = directory / "stresses" / "analysis.frd"
    if not args.reuse or not frd.exists():
        frd = with_stresses(directory)
    modes, plates = plate_energies(directory, frd)
    targets = [k for k, m in enumerate(modes) if m["frequency_Hz"] < args.target]
    report_energies(modes, plates, targets)
    rows = sensitivities(modes, plates, targets)
    with open(work / "plates.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nModes under {args.target} Hz: {[k + 1 for k in targets]}")
    print(f"{'plate':24s} {'t mm':>5s} {'kg':>7s} {'Hz/t':>8s}")
    for r in rows[: args.top]:
        print(
            f"{r['guid']:24s} {r['thickness_mm']:5.0f} {r['mass_kg']:7.1f} "
            f"{r['df_dm_Hz_per_t']:8.3f}"
        )
    print(f"...\n{len(rows)} plates in {work / 'plates.csv'}")


# Plate thicknesses to choose from, metres
SIZES = [s / 1000 for s in (6, 8, 10, 12, 15, 20, 25, 30, 35, 40, 45, 50, 60)]


def next_size(t: float, limit: float = SIZES[-1]) -> Optional[float]:
    """The next plate size up from ``t``, or None above ``limit``."""
    for size in SIZES:
        if size > t + 1e-6:
            return size if size <= limit + 1e-9 else None
    return None


def write_thicknesses(source: Path, target: Path, thickness: Dict[str, float]):
    """A copy of ``source`` with each plate's thickness (m) by GlobalId."""
    import ifcopenshell
    import ifcopenshell.util.unit

    model = ifcopenshell.open(str(source))
    scale = ifcopenshell.util.unit.calculate_unit_scale(model)
    for guid, t in thickness.items():
        model.by_guid(guid).Thickness = t / scale
    model.write(str(target))


def choose(
    rows: List[dict], budget: float, limits: Optional[Dict[str, float]] = None
) -> Dict[str, float]:
    """Plates moved up a size, best gain per kg first, to about ``budget`` kg,
    none above its limit in ``limits`` (by GlobalId)."""
    limits = limits or {}
    chosen: Dict[str, float] = {}
    added = 0.0
    for r in rows:
        if r["score"] <= 0 or added >= budget:
            break
        t = r["thickness_mm"] / 1000
        bigger = next_size(t, limits.get(r["guid"], SIZES[-1]))
        if bigger is None:
            continue
        chosen[r["guid"]] = bigger
        added += r["mass_kg"] * (bigger / t - 1)
    return chosen


def plate_limits(source: Path, args) -> tuple:
    """Each plate's largest size, and its starting thickness if changed.

    Plates thicker than ``--base-above`` in ``source`` are the base: limited
    to ``--base-max`` and left as they are. The others are the
    superstructure: limited to ``--max``, and started at ``--start`` when
    it is given, else raised to ``--min`` where thinner.
    """
    import ifcopenshell
    import ifcopenshell.util.unit

    model = ifcopenshell.open(str(source))
    scale = ifcopenshell.util.unit.calculate_unit_scale(model)
    limits: Dict[str, float] = {}
    start: Dict[str, float] = {}
    lower: Dict[str, float] = {}
    for member in model.by_type("IfcStructuralSurfaceMember"):
        t = float(member.Thickness or 0.0) * scale
        if t > args.base_above:
            limits[member.GlobalId] = args.base_max
            lower[member.GlobalId] = args.base_min
        else:
            limits[member.GlobalId] = args.max
            lower[member.GlobalId] = args.min
            if not args.start and t < args.min - 1e-9:
                start[member.GlobalId] = args.min
        held = hold(args).get(member.GlobalId)
        if held is not None:
            lower[member.GlobalId] = max(lower[member.GlobalId], held)
            if start.get(member.GlobalId, t) < held - 1e-9:
                start[member.GlobalId] = held
            if args.start:
                start[member.GlobalId] = args.start
    return limits, start, lower


def hold(args) -> Dict[str, float]:
    """``{guid: least thickness (m)}`` from the ``--hold`` JSON file."""
    if not getattr(args, "hold", None):
        return {}
    return {g: float(t) for g, t in json.loads(Path(args.hold).read_text()).items()}


def band_groups(shells: Shells, args) -> Dict[str, str]:
    """Each plate's zone: its developable surface (split at creases of
    ``--crease`` degrees) and its height band of ``--band`` m, by the middle
    of its nodes' heights."""
    _, neighbours = plate_graph(shells)
    surfaces = regions(
        shells.elements, neighbours, lambda a, b, angle: angle < args.crease
    )
    held = hold(args)
    groups = {}
    for k, surface in enumerate(surfaces):
        for guid in surface:
            z = [
                shells.positions[n][2]
                for e in shells.elements[guid].values()
                for n in e
            ]
            band = int(((min(z) + max(z)) / 2) // args.band)
            groups[guid] = f"S{k + 1}-B{band:02d}" + ("-held" if guid in held else "")
    return groups


def grouped(rows: List[dict], groups: Dict[str, str]) -> List[dict]:
    """The plates' rows added up into one row per zone.

    A zone's plates share a thickness, so its gain per kg is the mean of
    theirs weighted by mass.
    """
    zones: Dict[str, dict] = {}
    for r in rows:
        key = groups[r["guid"]]
        z = zones.setdefault(
            key,
            {
                "guid": key,
                "thickness_mm": r["thickness_mm"],
                "mass_kg": 0.0,
                "score": 0.0,
            },
        )
        if abs(z["thickness_mm"] - r["thickness_mm"]) > 1e-6:
            raise RuntimeError(f"Zone {key} has plates of different thickness")
        z["mass_kg"] += r["mass_kg"]
        z["score"] += r["score"] * r["mass_kg"]
    for z in zones.values():
        z["score"] /= z["mass_kg"]
    return list(zones.values())


def iterate(args) -> None:
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    source = Path(args.ifc)
    log = []
    predicted = None
    groups = None
    best = None
    for n in range(args.rounds + 1):
        round_dir = work / f"round_{n:02d}"
        round_dir.mkdir(exist_ok=True)
        ifc = round_dir / "model.ifc"
        if n == 0:
            limits, start, lower = plate_limits(source, args)
            if start:
                write_thicknesses(source, ifc, start)
            else:
                shutil.copy(source, ifc)
        directory = round_dir / "modal"
        run_modal(ifc, directory, args.mesh_size, args.modes)
        modes, plates = plate_energies(directory, with_stresses(directory))
        freqs = [m["frequency_Hz"] for m in modes]
        mass = sum(p.mass for p in plates)
        targets = [k for k, f in enumerate(freqs) if f < args.target]
        entry = {
            "round": n,
            "steel_kg": round(mass, 1),
            "frequencies_Hz": [round(f, 4) for f in freqs],
            "predicted_Hz": predicted,
            "thicknesses_mm": {},
        }
        counts: Dict[float, int] = {}
        for p in plates:
            counts[round(p.thickness * 1000)] = (
                counts.get(round(p.thickness * 1000), 0) + 1
            )
        entry["thicknesses_mm"] = dict(sorted(counts.items()))
        print(
            f"round {n:2d}: steel {mass:8.0f} kg, modes "
            + " ".join(f"{f:.3f}" for f in freqs[:4])
            + (
                "  (predicted " + " ".join(f"{f:.3f}" for f in predicted[:4]) + ")"
                if predicted
                else ""
            )
            + f"  plates {entry['thicknesses_mm']}",
            flush=True,
        )
        if groups is None:
            if args.band:
                groups = band_groups(read_shells(directory / "analysis.inp"), args)
            else:
                groups = {p.guid: p.guid for p in plates}
            members = defaultdict(list)
            for guid, key in groups.items():
                members[key].append(guid)
            zone_max = {k: min(limits[g] for g in m) for k, m in members.items()}
            zone_min = {k: max(lower[g] for g in m) for k, m in members.items()}
        by_guid = {p.guid: p for p in plates}
        if not targets and (best is None or mass < best[1]):
            best = (n, mass, freqs[0])
        if n == args.rounds or (not targets and not args.trim):
            entry["chosen"] = {}
            log.append(entry)
            break
        if targets:
            rows = sensitivities(modes, plates, targets)
            # Weight each mode by its shortfall, so the lowest leads
            weights = {k: args.target - freqs[k] for k in targets}
            for r in rows:
                r["score"] = sum(
                    weights[k] * r[f"m{k + 1}_df_dm_Hz_per_t"] for k in targets
                )
            rows = grouped(rows, groups)
            rows.sort(key=lambda r: -r["score"])
            zones_chosen = choose(rows, args.budget, zone_max)
        else:
            zones_chosen = trim(
                modes, plates, groups, members, zone_min, args.target, args.budget
            )
        chosen = {g: t for key, t in zones_chosen.items() for g in members[key]}
        if not chosen:
            print(
                "No zone can be changed to any gain" if targets else "Nothing to trim"
            )
            entry["chosen"] = {}
            log.append(entry)
            break
        predicted = predict(freqs, by_guid, chosen)
        entry["chosen"] = {g: round(t * 1000) for g, t in chosen.items()}
        log.append(entry)
        (work / "log.json").write_text(json.dumps(log, indent=1))
        thickness = {p.guid: p.thickness for p in plates}
        thickness.update(chosen)
        nxt = work / f"round_{n + 1:02d}"
        nxt.mkdir(exist_ok=True)
        write_thicknesses(ifc, nxt / "model.ifc", thickness)
        if not args.keep:
            shutil.rmtree(directory / "stresses")
    (work / "log.json").write_text(json.dumps(log, indent=1))
    if best:
        print(
            f"Lightest above {args.target} Hz: round {best[0]}, {best[1]:.0f} kg, {best[2]:.3f} Hz"
        )


def predict(freqs, by_guid, chosen) -> List[float]:
    """First-order prediction of every mode's frequency after ``chosen``."""
    predicted = []
    for k, f in enumerate(freqs):
        gain = 0.0
        for guid, t_new in chosen.items():
            p = by_guid[guid]
            dt = t_new - p.thickness
            gain += (
                2 / p.thickness * (p.membrane[k] + 3 * p.bending[k] - p.kinetic[k]) * dt
            )
        predicted.append(
            round(math.sqrt(max(0.0, (2 * math.pi * f) ** 2 + gain)) / (2 * math.pi), 4)
        )
    return predicted


def previous_size(t: float, limit: float) -> Optional[float]:
    """The next plate size down from ``t``, or None below ``limit``."""
    for size in reversed(SIZES):
        if size < t - 1e-6:
            return size if size >= limit - 1e-9 else None
    return None


def trim(modes, plates, groups, members, zone_min, target, budget) -> Dict[str, float]:
    """Zones moved down a size, those losing least frequency per kg first, while
    every mode is predicted to stay above ``target``, to about ``budget`` kg."""
    freqs = [m["frequency_Hz"] for m in modes]
    by_guid = {p.guid: p for p in plates}
    # Frequency lost per kg removed, of the mode nearest the target
    lowest = int(np.argmin(freqs))
    rows = grouped(
        [
            dict(r, score=r[f"m{lowest + 1}_df_dm_Hz_per_t"])
            for r in sensitivities(modes, plates, [lowest])
        ],
        groups,
    )
    rows.sort(key=lambda r: r["score"])
    chosen: Dict[str, float] = {}
    removed = 0.0
    for r in rows:
        if removed >= budget:
            break
        t = r["thickness_mm"] / 1000
        smaller = previous_size(t, zone_min[r["guid"]])
        if smaller is None:
            continue
        trial = dict(chosen, **{r["guid"]: smaller})
        plates_trial = {g: tt for key, tt in trial.items() for g in members[key]}
        if min(predict(freqs, by_guid, plates_trial)) < target:
            continue
        chosen = trial
        removed += r["mass_kg"] * (1 - smaller / t)
    return chosen


def yield_strength(t: float) -> float:
    """S355's yield strength (Pa) for a plate ``t`` m thick, EN 10025-2."""
    for limit, fy in ((0.016, 355e6), (0.040, 345e6), (0.063, 335e6)):
        if t <= limit + 1e-9:
            return fy
    return 325e6


def surface_von_mises(n: np.ndarray, m: np.ndarray, t: float) -> np.ndarray:
    """The larger of the two faces' von Mises stress at each node (Pa).

    ``n`` and ``m`` are rows of (nx, ny, nxy) and (mx, my, mxy) per length.
    """
    worst = np.zeros(len(n))
    for side in (1.0, -1.0):
        sx, sy, txy = (n / t + side * 6 * m / t**2).T
        worst = np.maximum(worst, np.sqrt(sx**2 - sx * sy + sy**2 + 3 * txy**2))
    return worst


def plate_stresses(results: dict, thickness: Dict[str, float]) -> Dict[str, dict]:
    """Each plate's largest face stress over each Purpose's combinations.

    Returns ``{guid: {purpose: (stress Pa, combination, n, m)}}`` with the
    forces and moments of the node and combination that give it, by the
    member's own thickness.
    """
    combos = results["load_combinations"]
    out: Dict[str, dict] = {}
    for member in results["members"]:
        fields = member.get("surface_fields")
        guid = member["ifc_guid"]
        if not fields or guid not in thickness:
            continue
        t = thickness[guid]
        cases = {
            c: (
                np.column_stack(
                    [f[k] for k in ("nx_N_per_m", "ny_N_per_m", "nxy_N_per_m")]
                ),
                np.column_stack(
                    [f[k] for k in ("mx_Nm_per_m", "my_Nm_per_m", "mxy_Nm_per_m")]
                ),
            )
            for c, f in fields.items()
        }
        worst: Dict[str, tuple] = {}
        for combo in combos:
            n = sum(factor * cases[c][0] for c, factor in combo["factors"].items())
            m = sum(factor * cases[c][1] for c, factor in combo["factors"].items())
            vm = surface_von_mises(n, m, t)
            i = int(np.argmax(vm))
            purpose = combo.get("purpose") or "none"
            if purpose not in worst or vm[i] > worst[purpose][0]:
                worst[purpose] = (float(vm[i]), combo["name"], n, m)
        out[guid] = worst
    return out


def needed_thickness(n: np.ndarray, m: np.ndarray, t: float) -> float:
    """The least plate size at which the forces ``n`` and moments ``m`` (as
    analysed at thickness ``t``) are within the yield strength everywhere.

    The forces and moments are held: a thicker plate draws more of them,
    which the next analysis shows.
    """
    for size in [x for x in SIZES if x >= t - 1e-9] + [SIZES[-1] * 2]:
        if surface_von_mises(n, m, size).max() <= yield_strength(size):
            return size
    return float("inf")


def check(args) -> None:
    directory = Path(args.static)
    results = json.loads((directory / "results.json").read_text())
    shells = read_shells(directory / "analysis.inp")
    stresses = plate_stresses(results, shells.thickness)
    disp: Dict[str, tuple] = {}
    for member in results["members"]:
        fields = member.get("surface_fields") or {}
        if not fields:
            continue
        u = {
            c: np.column_stack([f["ux_m"], f["uy_m"], f["uz_m"]])
            for c, f in fields.items()
        }
        for combo in results["load_combinations"]:
            total = sum(factor * u[c] for c, factor in combo["factors"].items())
            largest = float(np.linalg.norm(total, axis=1).max())
            purpose = combo.get("purpose") or "none"
            if purpose not in disp or largest > disp[purpose][0]:
                disp[purpose] = (largest, combo["name"])
    print(f"{'Purpose':8s} {'largest displacement':>28s} {'largest face stress':>32s}")
    for purpose in sorted(disp):
        top = max(
            ((v[purpose][0], v[purpose][1]) for v in stresses.values() if purpose in v),
        )
        print(
            f"{purpose:8s} {disp[purpose][0] * 1000:8.0f} mm ({disp[purpose][1]:16s}) "
            f"{top[0] / 1e6:8.0f} MPa ({top[1]})"
        )
    over = []
    new_thickness = {}
    for guid, worst in stresses.items():
        if "ULS" not in worst:
            continue
        stress, combo, n, m = worst["ULS"]
        t = shells.thickness[guid]
        ratio = stress / yield_strength(t)
        if ratio > 1.0:
            need = needed_thickness(n, m, t)
            new_thickness[guid] = need
            over.append((ratio, guid, t, need, combo))
    print(f"\n{len(over)} of {len(stresses)} plates over the yield strength at ULS")
    for ratio, guid, t, need, combo in sorted(over, reverse=True)[: args.top]:
        print(
            f"  {guid:24s} {t * 1000:4.0f} mm -> {need * 1000:4.0f} mm  {ratio:5.2f} x fy ({combo})"
        )
    if args.output and new_thickness:
        thickness = dict(shells.thickness)
        thickness.update(new_thickness)
        write_thicknesses(Path(args.ifc), Path(args.output), thickness)
        print(f"Written {args.output}")


def plate_graph(shells: Shells) -> tuple:
    """Each plate's normal and its neighbours with the angle between them.

    Plates are neighbours when they share two or more nodes (an edge).
    Returns ``(normal, {guid: {neighbour: degrees}})``.
    """
    import itertools
    from collections import defaultdict

    normal: Dict[str, np.ndarray] = {}
    owners = defaultdict(set)
    for guid, elements in shells.elements.items():
        total = np.zeros(3)
        for nodes in elements.values():
            a, b, c = (shells.positions[n] for n in nodes[:3])
            x = np.cross(b - a, c - a)
            total += x if x @ total >= 0 else -x
            for node in nodes:
                owners[node].add(guid)
        normal[guid] = total / np.linalg.norm(total)
    shared = defaultdict(int)
    for plates in owners.values():
        for a, b in itertools.combinations(sorted(plates), 2):
            shared[(a, b)] += 1
    neighbours: Dict[str, Dict[str, float]] = defaultdict(dict)
    for (a, b), count in shared.items():
        if count >= 2:
            angle = math.degrees(math.acos(min(1.0, abs(normal[a] @ normal[b]))))
            neighbours[a][b] = neighbours[b][a] = angle
    return normal, neighbours


def regions(plates, neighbours, joined) -> List[List[str]]:
    """Connected sets of ``plates``, two neighbours joined when
    ``joined(a, b, angle)``, largest first."""
    plates = set(plates)
    seen = set()
    found = []
    for first in sorted(plates):
        if first in seen:
            continue
        seen.add(first)
        stack, region = [first], [first]
        while stack:
            a = stack.pop()
            for b, angle in neighbours.get(a, {}).items():
                if b in plates and b not in seen and joined(a, b, angle):
                    seen.add(b)
                    stack.append(b)
                    region.append(b)
        found.append(region)
    return sorted(found, key=len, reverse=True)


def zones(args) -> None:
    """The developable surfaces and the zones of one thickness in each."""
    directory = Path(args.modal)
    shells = read_shells(directory / "analysis.inp")
    _, neighbours = plate_graph(shells)
    surfaces = regions(
        shells.elements, neighbours, lambda a, b, angle: angle < args.crease
    )
    area = {}
    for guid, elements in shells.elements.items():
        area[guid] = sum(
            0.5
            * np.linalg.norm(
                np.cross(
                    shells.positions[e[1]] - shells.positions[e[0]],
                    shells.positions[e[2]] - shells.positions[e[0]],
                )
            )
            for e in elements.values()
        )
    thickness = shells.thickness
    total = 0
    for k, surface in enumerate(surfaces):
        parts = regions(
            surface,
            neighbours,
            lambda a, b, angle: abs(thickness[a] - thickness[b]) < 1e-6,
        )
        total += len(parts)
        mass = sum(area[g] * thickness[g] * shells.material[g][2] for g in surface)
        sizes = {}
        for part in parts:
            t = round(thickness[part[0]] * 1000)
            sizes.setdefault(t, [0, 0.0])
            sizes[t][0] += 1
            sizes[t][1] += sum(area[g] for g in part)
        print(
            f"surface {k + 1}: {len(surface)} plates, "
            f"{sum(area[g] for g in surface):6.1f} m2, {mass:7.0f} kg, "
            f"{len(parts)} zones: "
            + ", ".join(
                f"{t} mm x{c} ({a:.1f} m2)" for t, (c, a) in sorted(sizes.items())
            )
        )
    print(f"{len(surfaces)} surfaces, {total} zones")


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("energies", help="each plate's share of the modes")
    e.add_argument("ifc")
    e.add_argument("--work", required=True)
    e.add_argument("--mesh-size", type=float, default=0.5)
    e.add_argument("--modes", type=int, default=10)
    e.add_argument("--target", type=float, default=1.0, help="Hz to rise above")
    e.add_argument("--top", type=int, default=20)
    e.add_argument("--reuse", action="store_true", help="use the work's runs")
    e.set_defaults(func=energies)
    i = sub.add_parser("iterate", help="thicken plates round by round")
    i.add_argument("ifc")
    i.add_argument("--work", required=True)
    i.add_argument("--mesh-size", type=float, default=0.5)
    i.add_argument("--modes", type=int, default=10)
    i.add_argument("--target", type=float, default=1.0, help="Hz to rise above")
    i.add_argument("--budget", type=float, default=1000.0, help="kg a round")
    i.add_argument("--rounds", type=int, default=15)
    i.add_argument("--keep", action="store_true", help="keep each round's stresses")
    i.add_argument("--max", type=float, default=SIZES[-1], help="superstructure, m")
    i.add_argument("--start", type=float, help="superstructure's first size, m")
    i.add_argument("--base-above", type=float, default=0.03, help="base plates, m")
    i.add_argument("--base-max", type=float, default=SIZES[-1], help="m")
    i.add_argument("--band", type=float, help="zones: height bands of m")
    i.add_argument("--min", type=float, default=SIZES[0], help="superstructure, m")
    i.add_argument(
        "--hold", help="JSON {GlobalId: least thickness m}, each a zone of its own"
    )
    i.add_argument("--base-min", type=float, default=0.05, help="m")
    i.add_argument(
        "--trim", action="store_true", help="above the target, take steel off"
    )
    i.add_argument("--crease", type=float, default=10.0, help="degrees")
    i.set_defaults(func=iterate)
    z = sub.add_parser("zones", help="surfaces and zones of one thickness")
    z.add_argument("modal", help="a modal or static output directory")
    z.add_argument("--crease", type=float, default=10.0, help="degrees")
    z.set_defaults(func=zones)
    c = sub.add_parser("check", help="plate stresses of a static analysis")
    c.add_argument("static", help="the output directory of a static analysis")
    c.add_argument("--ifc", help="the file analysed, for --output")
    c.add_argument("--output", help="a copy with overstressed plates resized")
    c.add_argument("--top", type=int, default=20)
    c.set_defaults(func=check)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
