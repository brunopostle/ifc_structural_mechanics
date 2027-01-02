# A shell of sliver plates made in Blender

`sliver_shell.ifc` is a steel shell about 13 m tall, standing on a baseplate 4.89 m by
0.93 m. It was made from a Blender mesh by `scripts/mesh_to_structural.py`
(2026-12-23). It is a model to compare large deflections with another analysis
pipeline; it is not a design meant to be built. It is also the test model for wind
loads on a shell of sliver plates (bead `4co.9`).

What it has:

- 420 `IfcStructuralSurfaceMember` (SHELL): 386 plates 8 mm thick (293 m²), most of
  them long, narrow slivers, and the 34 plates of the baseplate at z = 0, 50 mm
  thick (4.6 m²). Steel: E = 200 GPa, ν = 0.3, density 7800 kg/m³.
- 822 `IfcStructuralCurveConnection` with no condition, one along each edge that
  plates share: rigid joints.
- 28 `IfcStructuralCurveConnection` with a Fixed `IfcBoundaryEdgeCondition`, one
  along each segment of the edge of the baseplate, each joined to the plate it
  edges. The first 8 were drawn in Bonsai and the other 20 added by script. Two
  ends drawn up to 2 mm off a corner were moved onto it.
- Load cases (2026-12-24): `Dead`, PERMANENT_G with SelfWeightCoefficients
  (0, 0, −1), the self-weight of the plates from their materials; and twelve
  wind load cases, `Wind 000` to `Wind 330` (VARIABLE_Q, WIND_W, characteristic
  BS EN 1991-1-4 pressures, `BBIM_Wind` on each), written by
  `ifc-analysis wind` from the CFD of every 30 degrees. They were mapped from the
  same CFD again on 2027-01-02, after a fix (`681be1a`): before it, pressure near
  the shell's sharp edges also loaded the plate round the corner.
- 37 load combinations by EN 1990 with the UK National Annex, eq. 6.10b, each
  with its Purpose and the equation in its Description: for each wind
  direction `ULS Wind nnn` (1.25 Dead + 1.5 Wind, G unfavourable) and
  `ULS Wind nnn G favourable` (1.0 Dead + 1.5 Wind), Purpose ULS;
  `SLS Wind nnn` (Dead + Wind, characteristic), Purpose SLS; and `SLS-QP`
  (Dead alone: ψ2 of wind is 0), Purpose SLS-QP. Eq. 6.10a (1.35 Dead +
  0.75 Wind) is left out: with wind effects several times those of the
  self-weight, 6.10b governs.
- A site to try wind loads on (2026-12-24): `IfcSite` "Meersbrook Park, Sheffield"
  (53.3545 N, 1.4795 W, RefElevation 150 m), true north 25 degrees west of +y, and
  `BBIM_Wind` for BS EN 1991-1-4 with the UK National Annex, every property it
  uses. On the site: BasicWindVelocity 22.1 m/s, SiteAltitude 145 m, the twelve
  sectors' DistanceToShore, DistanceInTown and DisplacementHeight,
  OrographyFactor 1.08 with OrographyBaseAltitude 80 m, and DirectionalFactors
  (Table NA.1's own). On the analysis model: Code, ReturnPeriod 10 years,
  SeasonFactor 0.85 and Directions every 30 degrees. The distances, heights,
  orography and season factor are plausible values for a summer pavilion on the
  hill, not read off maps or Table NA.3.

The script can mark the supports itself: give the baseplate's edges the boolean edge
attribute `support_fixed` in Blender (Mesh > Set Attribute) before converting.

64 of the plates are out of plane by 0.5 to 1.0 µm: Blender keeps coordinates in
single precision. OpenCASCADE would not make a plane surface through them, so this
library could not mesh the model (`E-MSH-001`) until they were filled through their
outlines (`ifc_structural_mechanics-gxp`, `docs/design/sections.md`).

## Analysis

Every load case and combination, about 3 minutes, and the report as PDF:

```bash
ifc-analysis analyze examples/blender/sliver_shell.ifc --output ./out --mesh-size 0.5
ifc-analysis plot ./out --edges --purpose ULS --field von-mises
pandoc out/report/report.md -o report.pdf --pdf-engine=xelatex
```

The wind loads again, into a copy with a report beside it (OpenFOAM v2606
installed, or `--backend podman`; a few minutes a direction). The copy keeps
`Dead` and the combinations: the wind command replaces the loads of its own
load cases, so the combinations that refer to them stay right. It also adds two
internal pressure load cases, `Wind internal +0.2` and `Wind internal -0.3`, which
the file here leaves out: this structure does not need them.

```bash
ifc-analysis wind examples/blender/sliver_shell.ifc --output ./sliver_shell_wind.ifc --work ./cfd
pandoc sliver_shell_wind_report/report.md -o report.pdf --pdf-engine=xelatex
```

The combinations were added to the copy that the wind command wrote; the
twelve CFD cases were those of the run of 2026-12-24 with the file before its
load cases, which the command used again (the geometry is the same).

## Results of this library

At commit `cc49511` (the file's sha256 `1bec7274…`; the same at `51a716f1…`, with the site, and at `fda43608…`, with the load cases, as `Dead`, 2026-12-24), with ifc_structural_mechanics
0.3.0 and CalculiX 2.23, on a 0.5 m mesh of quadratic S6 shells: 15,562 nodes,
7,772 elements. The analysis is linear: with displacements this large, a
large-deflection analysis will differ.

Under self-weight (`Dead`, or `--gravity` on the file without load cases):

| | |
|---|---|
| Self-weight | 196.98 kN |
| Sum of vertical reactions | 196.97 kN (imbalance 5.2 N) |
| Moment of the self-weight about the origin | Mx 594.6 kN·m, My −508.7 kN·m (imbalance 20 N·m) |
| Largest displacement | 267 mm |
| Largest ux, uy, uz | 64 mm, 227 mm, 175 mm |

No warnings. The weight is well off the baseplate's middle, so some of the edge
supports hold the baseplate down.

With the wind (the file's sha256 `d1e6a602…`, at commit `681be1a`, 2027-01-02): every
load case and combination balances its reactions to under 1 in 10,000 of its load, and
each wind case agrees with the file's own total. Wind 240 is the largest, 61 kN; the
most in each Purpose is under it:

| Purpose | Largest displacement | Largest von Mises stress |
|---|---|---|
| ULS (`ULS Wind 240`) | 1,522 mm | 1,493 MPa |
| SLS (`SLS Wind 240`) | 1,057 mm | 1,002 MPa |
| SLS-QP (`SLS-QP`) | 267 mm | 220 MPa |

`W-CHK-001` under five wind directions: up to 14 plates distort by more than 1/100 of
their length. `W-MSH-006` as well, a check newer than the results above: two plates have
fewer than 4 elements across. The model is not a design meant to be built: these
stresses say the 8 mm plates are far too thin for this site.

## The same shell sized: `sliver_shell_sized.ifc`

`sliver_shell_sized.ifc` is `sliver_shell.ifc` with its plate thicknesses
chosen by `scripts/plate_sizing.py` (2026-12-25), for a first natural
frequency above 1 Hz as a permanent steel sculpture. Everything else is as
in `sliver_shell.ifc`: geometry, joints, supports, site, load cases and
combinations. The method, the brief and every step are in
`docs/design/plate_sizing.md`. In short: plates sized one by one by their
modal energies to 1.05 Hz on a 0.25 m mesh, with the plates a static check
found above 0.67 fy held thicker; then merged into zones of at least 5 m²
within each developable surface (`merge --by-frequency`) and the zones
sized and trimmed again.

![The plate thicknesses of sliver_shell_sized.ifc](sliver_shell_sized_zones.png)

17 zones: on each of the three developable surfaces a 45 mm zone at the root
(9.3, 5.9 and 6.6 m²), one or two 20 mm zones up the load paths (one 8 mm
zone on the first surface), 6 mm elsewhere; the baseplate 60 mm, the two caps
6 mm. 27.3 t of S355, against 20.1 t as drawn.

```bash
ifc-analysis analyze examples/blender/sliver_shell_sized.ifc --output ./out --mesh-size 0.5
ifc-analysis analyze examples/blender/sliver_shell_sized.ifc --output ./modal \
    --analysis-type modal --mesh-size 0.25
python3 scripts/plate_sizing.py picture ./out --output zones.png
```

The wind load cases are those of `sliver_shell.ifc`, and still right: the
surfaces are the same, and the loads are characteristic pressures with no
dynamic factor, so the natural frequency changes only whether the shell is
flexible (`W-WND-007`, under 1 Hz).

### Results of this library

The static results are at commit `681be1a` (the file's sha256 `98b192ff…`,
2027-01-02), the natural frequencies at `4903002` (`9ef51d8e…`, the same but for
its wind loads, which they do not depend on), with ifc_structural_mechanics 0.3.0
and CalculiX 2.23, quadratic S6 shells. One warning in the static analysis,
`W-MSH-006`: two plates have fewer than 4 elements across. Every load case and
combination balances its reactions to under 1 in 10,000 of its load.

| | As drawn | Sized |
|---|--:|--:|
| Steel | 20.1 t | 27.3 t |
| n1, 0.25 m mesh (32,396 nodes) | 0.355 Hz | 1.058 Hz (43.6% of the mass, along y) |
| n1, 0.5 m mesh | 0.363 Hz | 1.072 Hz |
| ULS largest displacement | 1,522 mm | 235 mm (`ULS Wind 150`) |
| ULS largest von Mises stress | 1,493 MPa | 174 MPa, 0.49 fy (`ULS Wind 150`) |
| SLS largest displacement | 1,057 mm | 169 mm |
| SLS largest von Mises stress | 1,002 MPa | 127 MPa |
| SLS-QP (self-weight) displacement | 267 mm | 75 mm |
| Plates above S355 yield at ULS | 47 | 0 |

The static analysis is on a 0.5 m mesh (15,562 nodes, about 3 minutes); the
natural frequency on 0.5 m is about 1-2% above the 0.25 m value, which is
the one sized for. Not checked: fatigue (weld stress ranges, vortex shedding by
EN 1991-1-4 Annex E, which steady CFD cannot see), the foundation's
flexibility, mass other than the steel, and second-order effects and local
buckling. Internal pressure is left out because this structure does not need it. It
would change little: with 1.5 times either of the wind command's two cases added to
each ULS combination, the largest displacement is 237 mm and no plate is over 0.67 fy
by its own forces and moments.
