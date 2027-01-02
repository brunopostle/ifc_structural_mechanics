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
- **Each plate its own variable** (no height bands), from that design
  with the same holds, cap and trim: the rounds alternate adding and
  trimming and settle at 26.0-26.1 t; the lightest above the target is
  **1.051 Hz at 26.0 t (3.6 t, 12%, lighter), ULS 173 MPa (0.49 fy),
  SLS 126 MPa, ULS displacement 248 mm, no plate over 0.67 fy, 63
  zones** (one 45 mm root zone per developable surface of 2.7-6.6 m^2,
  6 mm on 205 m^2 of the 298). Lighter and less stressed at once: the
  bands had been carrying steel that bought neither frequency nor
  strength.
- **Merged into zones of at least 5 m^2** (`merge`: the smallest zone
  under the area joins the touching zone of its surface that adds least
  steel, at the thicker size; then `iterate --zones` with trim): 63 zones
  become 20 (17 on the developable surfaces, five or six each: two 6 mm,
  three of 8-20 mm, one 45 mm root zone), 30.5 t at 1.098 Hz, trimmed to
  **28.1 t at 1.061 Hz, ULS 148 MPa (0.42 fy), SLS 99 MPa, ULS
  displacement 235 mm**. 5 m^2 zones cost 2.1 t (8%) over plate by
  plate, and are still 1.5 t under the banded design. The trim then
  cycles between 27.7 t at 1.048 Hz and 28.2 t at 1.063 Hz: a whole zone
  one size is a coarse step.
- At least 10 m^2: 14 zones (11 on the developable surfaces, three or
  four each), 35.6 t merged, trimmed to **31.8 t at 1.050 Hz, ULS
  143 MPa**, 2.2 t over the banded design. Rounding up is what costs:
  one surface's 45 mm root zone grew to 26.6 m^2 and could only be
  trimmed to 35 mm. Steel against least zone area: plate by plate 26.0 t
  (63 zones), 5 m^2 28.1 t (20), 10 m^2 31.8 t (14).
- **Merging by frequency** (`merge --by-frequency`): each merged zone
  may take any size from the thinner zone's to the thicker's, scored as
  the steel added plus the frequency lost at the price of the cheapest
  frequency left to buy (1 / the best df/dm of any plate under its cap,
  18 t/Hz here). The frequency after a large change is estimated with
  the stresses held (complementary energy: membrane strain energy goes
  with 1/t, bending with 1/t^3, kinetic energy with t), a lower bound:
  1.085 and 1.083 Hz for the two round-up merges above against 1.098 and
  1.105 measured, where the Rayleigh quotient with the mode shapes held
  gave 1.251 and 1.500 and the first-order prediction 1.167 and 1.259.
  At 5 m^2: 17 zones, then sized and trimmed to **27.3 t at 1.058 Hz,
  ULS 175 MPa (0.51 fy), SLS 127 MPa, ULS displacement 236 mm**, 0.8 t
  under rounding up, with only 6, 20 and 45 mm on the developable
  surfaces (and one 8 mm zone): each has a 45 mm root zone of 5.9-9.3
  m^2 and one or two 20 mm zones. At 10 m^2 it fails: the root plates go
  into large 25-35 mm zones and the sizing stalls at 0.982 Hz with every
  zone at its cap or gaining nothing. The price is the best rate, not
  the rate at scale, so it lets the merge give up too much at the root.

That design is `examples/blender/sliver_shell_sized.ifc`; its notes
(`examples/blender/README.md`) compare its results with the shell as drawn.

The stresses and displacements above are under the wind loads as first mapped.
Mapped again on 2027-01-02 without the pressure that went round sharp edges
(`mc4h`), 10-17% of each wind case moved between plates, but the results did
not: this design has 174 MPa and 235 mm at ULS, no plate over 0.67 fy, and the
shell as drawn the same 1,522 mm and 1,493 MPa. The frequencies do not depend
on the wind.

## Lessons for real designs

- The root's geometry is the strongest lever: the root's bending
  stiffness goes with its depth squared, plate thickness only linearly
  (membrane). A deeper base in the direction of the first sway (here
  0.93 m to about 1.4 m, by estimate) would do what 45 mm plates do. Raise
  it with the designer before sizing plates.
- Top plates are mass: keep them at the least size the stresses allow.
- Zones must follow the sensitivity, not fixed bands, or load paths are
  missed. Size each plate on its own (`iterate` without `--band`), then
  merge into contiguous zones of a least area (`merge --by-frequency`),
  and size and trim the zones (`iterate --zones`, a smaller `--budget`
  when the trim cycles). `picture` draws the result.
- The workflow that gave the best zoned design here, step by step:
  `iterate` per plate to the target with trim; a static check, plates
  over 0.67 fy into `--hold`; `merge --by-frequency --min-area 5`;
  `iterate --zones` (1 t a round), then again from its lightest round at
  300 kg a round; a static check.
- Keep the root's thick plates out of large zones. Zones of 5 m^2 cost
  1.3 t (5%) over plate by plate; at 10 m^2 a root zone either grows
  (rounding up, +5.8 t) or thins (by frequency, the target out of reach).
- First-order and fixed-shape (Rayleigh) predictions are good for one
  size step (within 0.7% every round) and far too high for big ones: a
  merge that moves plates several sizes is estimated with the stresses
  held (`HeldStressFrequencies`, a lower bound, about 1-2% low here).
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
  only; use the solver's (`AnalysisOutput.von_mises`, the `stress`
  command, which writes `--hold-out` for `--hold`) for decisions.
- The solver's von Mises stress at a node is averaged over the elements
  sharing it, so a plate's largest includes its neighbours' at its edges.
  As drawn, sliver_shell has 91 plates over yield at ULS by all their
  nodes, 47 by `check`'s own forces and moments, 30 by interior nodes
  alone (2026-12-25). `stress` and `report` take all the nodes: on the
  safe side, and the zone table's figure can be a neighbour's.
- `report` writes one Markdown for pandoc: the brief (`--brief`), the
  method, the design against the as drawn (`--as-drawn` and
  `--as-drawn-modal`, analyses of the original), the zones picture and
  table, the governing von Mises pictures, what is not checked, then the
  static and modal reports `ifc-analysis` wrote. The `xelatex` default
  font has no sigma.
