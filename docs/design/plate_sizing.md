# Sizing the plates of a monocoque shell

How to choose plate thicknesses for a steel monocoque (a sculpture of
welded, rolled plates, no internal stiffeners) so that its first natural
frequency is above a target, systematically rather than by trial and
error. Worked out on `examples/blender/sliver_shell.ifc` on 2026-12-25
(bead `jdf`) with `scripts/plate_sizing.py`. These structures are to be
designed for real (Bruno, 2026-12-25).

## Design brief (Bruno)

- Target n1 above 1 Hz, as EN 1991-1-4 and ASCE 7-22 treat a structure
  under 1 Hz as dynamic. Fixing the frequency usually fixes the stresses
  and the deflections too (his experience; it held here).
- Plates come in 6, 8, 10, 12, 15, 20, 25, 30, 35, 40, 45, 50 and 60 mm;
  6 mm is the least. A flat baseplate of 60 mm is fine; 50 mm in the
  superstructure is hard to make. No internal stiffeners.
- The structure is a few developable surfaces, flat caps and a
  baseplate, each laser cut and rolled. Plates of different thickness can
  be welded together before rolling, and plate size is no limit. A zone of
  one thickness need not have similar normals, only no crease in it.
- Sculptural: large deflections are acceptable. Fatigue matters for a
  permanent work.

## The method

For a mode of circular frequency w, its shape normalised to unit modal
mass (as CalculiX gives it), w^2 = phi' K phi. A plate's membrane
stiffness goes with its thickness t, its bending stiffness with t^3 and
its mass with t, so

    d(w^2)/dt = (2 / t) (U_m + 3 U_b - T)

with U_m, U_b the plate's membrane and bending strain energy in the mode
and T its kinetic energy, `1/2 w^2 phi' M_plate phi`. Divided by the
plate's mass per unit thickness, rho A, it is the frequency gained per kg
of steel added there. Each round moves the plates (or zones) that gain
most per kg up one size, within a steel budget, predicts the new
frequencies to first order, writes a copy of the IFC file and analyses
it again. Once above the target, a trim step steps down the zones that
lose least per kg while the prediction stays above the target; the
lightest round above the target is the answer.

- The energies come from the library's modal analysis, run again by
  CalculiX with `*EL FILE S` in the frequency step (the library asks for
  displacements only), and `SurfaceMesh.forces()` per plate:
  `U_m = (nx^2 + ny^2 - 2 nu nx ny + 2 (1 + nu) nxy^2) / (2 E t)` and
  `U_b = 6 (mx^2 + my^2 - 2 nu mx my + 2 (1 + nu) mxy^2) / (E t^3)`.
- Check: over the model the kinetic energies add up to w^2/2 (1.000 on
  sliver_shell) and the strain energies to 1.01-1.05 of it (shared edges
  take the thicker plate's thickness).
- The first-order prediction was within 0.5% of the next analysis in
  every round of every run, always slightly high. Several rounds could be
  planned from one modal analysis.

## What was measured on sliver_shell

13 m tall, 420 plates (three developable surfaces of 128 plates each,
75.7, 78.9 and 134.9 m^2; two flat caps; a baseplate of 34 plates), on a
baseplate 4.89 m by 0.93 m with fixed edges. Mode 1 is a sway along y,
across the 0.93 m depth.

- As drawn (8 mm, 50 mm baseplate, 20.1 t): n1 0.36 Hz, ULS 1,522 mm and
  1,493 MPa, 47 plates over S355 yield.
- **Mode 1 is 85% membrane energy.** 92% of its strain energy is in the
  bottom 3 m and 74% of its kinetic energy above 9 m. Thickening every
  plate barely helps (doubling all of them: 0.45 Hz); the sensitivity is
  negative above about 8 m (thicker plates there lower n1).
- **Displacement in the mode is the wrong guide.** The plates that matter
  bend or stretch and move little (the root); the plates that move most
  only add mass. The plates the first modal analysis ranked first were
  the 13 most overstressed under the wind: for a cantilever the first
  sway mode looks like the wind's deflected shape.
- No cap, from 8 mm: 1.00 Hz at 30.2 t (0.5 m mesh), a 50 mm ring at the
  root; ULS stress fell from 1,493 to 147 MPa.
- Caps on the superstructure, from 6 mm, 1 m height bands (0.5 m mesh):
  20 mm stalls at 0.705 Hz, 30 mm at 0.890, 35 mm at 0.970; 40 mm reaches
  1.004 Hz. Zoning cost only about 0.01 Hz against free per-plate sizing.
- Mesh: the same design gave 1.004 Hz at 0.5 m, 0.998 at 0.35 m and
  0.991 at 0.25 m (32,396 nodes, 53 s, 1.4 GB), not converged; about
  2-3% above the converged value at 0.5 m. Size on the 0.25 m mesh.
- On the 0.25 m mesh with a 1.05 Hz target (margin for the mesh and the
  foundation): 40 mm stalls at 1.030 Hz; 45 mm reaches 1.050 Hz at
  32.9 t, but the ULS stress is then 341 MPa (0.96 fy) from local wind
  bending of the 6 mm plates at 9-10 m.
- An 8 mm least plate instead: +2.9 t high up, n1 down 0.08 Hz, and
  1.05 Hz no longer reachable under 45 mm (stalls at 1.018 Hz, 47.4 t).
- **Best so far: 6 mm with the 17 plates over 0.67 fy held at 8 mm or
  more,** each a zone of its own. Thickening them raised n1 from 1.050 to
  1.077 Hz: they are in the load path, and in 1 m height bands their
  positive sensitivity had been averaged away by neighbours that only
  carry mass. After trimming: **1.051 Hz, 29.6 t, ULS 188 MPa (0.53 fy),
  SLS 140 MPa, ULS displacement 259 mm, no plate over 0.67 fy, 51 zones.**

## Lessons for real designs

- The root's geometry is the strongest lever: the root's bending
  stiffness goes with its depth squared, plate thickness only linearly
  (membrane). A deeper base in the direction of the first sway (here
  0.93 m to about 1.4 m, by estimate) would do what 45 mm plates do. Raise
  it with the designer before sizing plates.
- Top plates are mass: keep them at the least size the stresses allow.
- Zones must follow the sensitivity, not fixed bands, or load paths are
  missed. Next to try: size each plate on its own, then merge plates into
  contiguous zones of one thickness.
- Size for strength and frequency together: after a modal round, a
  static check, and plates over a fraction of fy (0.67 used, headroom for
  fatigue) are held at the next size (`--hold`).
- Not yet checked: fatigue (stress ranges at the welds; vortex shedding
  by EN 1991-1-4 Annex E, where v_crit = n b / St is about 5-15 m/s at
  1 Hz for these widths, frequent wind; the steady CFD cannot see it),
  foundation flexibility (lowers n1), non-structural mass (the modal
  mass is the steel alone).
- `check`'s stresses (n/t +- 6m/t^2 per plate) were 13% above the
  solver's von Mises on one design and 4% below on another: indicative
  only; use the solver's (`AnalysisOutput.von_mises`) for decisions.
