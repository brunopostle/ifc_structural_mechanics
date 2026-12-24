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
- No load cases: analyse it under its self-weight with `--gravity`.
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

```bash
ifc-analysis analyze examples/blender/sliver_shell.ifc --output ./out --gravity --mesh-size 0.5
ifc-analysis plot ./out --edges
```

Wind loads, a load case for each of the twelve directions, into a copy with a
report beside it (OpenFOAM v2606 installed, or `--backend podman`; about half a
minute a direction):

```bash
ifc-analysis wind examples/blender/sliver_shell.ifc --output ./sliver_shell_wind.ifc --work ./cfd
pandoc sliver_shell_wind_report/report.md -o report.pdf --pdf-engine=xelatex
```

## Results of this library

At commit `cc49511` (the file's sha256 `1bec7274…`; the same at `51a716f1…`, with the site, 2026-12-24), with ifc_structural_mechanics
0.3.0 and CalculiX 2.23, on a 0.5 m mesh of quadratic S6 shells: 15,562 nodes,
7,772 elements. The analysis is linear: with displacements this large, a
large-deflection analysis will differ.

| | |
|---|---|
| Self-weight | 196.98 kN |
| Sum of vertical reactions | 196.97 kN (imbalance 5.2 N) |
| Moment of the self-weight about the origin | Mx 594.6 kN·m, My −508.7 kN·m (imbalance 20 N·m) |
| Largest displacement | 267 mm |
| Largest ux, uy, uz | 64 mm, 227 mm, 175 mm |

No warnings. The weight is well off the baseplate's middle, so some of the edge
supports hold the baseplate down.
