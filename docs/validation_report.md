---
papersize: a4
geometry: margin=20mm
mainfont: Libertinus Serif
monofont: DejaVu Sans Mono
header-includes:
  - |
    ```{=latex}
    \usepackage{float}
    \floatplacement{figure}{H}
    \setkeys{Gin}{width=\linewidth}
    ```
---

# Validation

`ifc_structural_mechanics` analyses IFC structural models with open source tools:
IfcOpenShell to read the file, Gmsh to mesh it and CalculiX to solve it. This document
gives what each part of the analysis has been checked against, by how much it agrees,
and which test keeps it so.

It is arranged by topic. Each entry gives:

- **Reference**: a closed form (beam, plate or frame theory, statics), an independent
  program (Code_Aster through IfcOpenShell's ifc2ca, RFEM 6 run by Robert
  (`balrobs`), who has agreed to be named), or the results an IFC file holds from the
  program that wrote it;
- **Measured**: the release of `ifc_structural_mechanics` (ISM) the figures are from,
  and the date. "main after 0.3.0" is a figure measured on the development branch
  since that release; it becomes the next release's figure when it is measured again
  then;
- the figures, and the tolerance the test holds them to;
- **Guarded by**: the test that fails if the result moves outside that tolerance. Most
  are in `tests/validation/test_pipeline_benchmarks.py`, which runs the whole pipeline
  (IFC file → Gmsh → CalculiX → `results.json`) on every push, on CalculiX 2.21 and
  2.23. The models are in `tests/test_data/`, in
  `examples/analysis-models/models/` (a submodule shared with IfcOpenShell), or built
  by the test with IfcOpenShell.

Robert drew many of the models in Bonsai. He analysed them in RFEM 6 or by hand, and
posted the files, his figures and his pictures in the OSArch forum thread "Structural
analysis in Bonsai" (community.osarch.org/thread/3699, October to December 2026). The
files are in `tests/test_data/` as he sent them. `tests/validation/test_user_models.py`
analyses them on every push. The pictures in this document that show RFEM, or a hand
calculation, are his and are used with his agreement. The pictures that show ISM
alone are from `ifc-analysis plot`.

The tolerance is what is guaranteed; the figure is what was measured. Every figure is
measured again before a release, and the entry then names that release.

What each benchmark found wrong when it was first run, and what was changed, is at the
end ([What the benchmarks found](#what-the-benchmarks-found)). The entries themselves
give only what the analysis does now. What is not covered is listed in
[What is not yet validated](#what-is-not-yet-validated).

## Index

| Topic | Entries | Guarded by |
|---|---|---|
| [The solver alone](#the-solver-alone) | cantilever, simply supported beam, Euler column, hand-written CalculiX input | `test_cantilever_benchmark.py`, `test_simply_supported_benchmark.py`, `test_buckling_benchmark.py` |
| [Beams and sections](#beams-and-sections) | orientation, equivalent rectangles, T, angle and channel, eccentric members, simply supported beams, beams drawn in Bonsai against RFEM, torsion, section forces and stress | `TestRectangularCantileverSelfWeight`, `TestISectionCantileverSelfWeight`, `TestISectionAsEquivalentRectangle`, `TestRoundAndHollowSections`, `TestFixedFixedBeamPointLoad`, `TestFixedFixedBeamLineLoad`, `TestFixedFixedISectionBeam`, `TestSimplySupportedBeam`, `TestTeeAngleAndChannel`, `TestAnglesBendAboutTheirPrincipalAxes`, `TestEccentricMembers`, `TestTorsion`, `TestDeflectedShape`, `TestSimplySupportedBeamAgainstRfem`, `TestCantileverPointLoad`, `TestTwoSpanBeamAgainstRfem` |
| [Supports](#supports) | reactions, reaction moments, CalculiX 2.21, shared support nodes, skew supports, elastic and surface supports, line springs against RFEM, support displacements, releases at supports | `TestSupportReactions`, `TestSolverReactionsAreChecked`, `TestDownstandBeamUnderTwoSlabs`, `TestSkewSupports`, `TestElasticSupports`, `TestSurfaceSupports`, `TestRolledLineSupportSprings`, `TestSupportDisplacements`, `TestEdgeHingedAndHeldInTheOtherRotations`, `TestEquationsOnShellsInTheirPlane`, `TestNodesTiedToSupports`, `TestMemberSlidingAtASupport`, `TestSupportShortOfItsMember`, `TestRotatedSupportComponents`, `TestCantileverOnRotatedColumn`, `TestInclinedSlabHingedEdges`, `TestTwoSpanBeamSettlement` |
| [Joints](#joints) | members free to spin, beams on the span of another, continuous beams, plane trusses and frames, releases and semi-rigid joints, eccentric joints | `TestStraightRunFreeToSpin`, `TestInclinedBeamFreeToSpin`, `TestBeamTurningWithAnArmAcross`, `TestBeamEndingOnTheSpanOfAnother`, `TestPlaneFrameJoinedByTheMesh`, `TestBeamContinuousOverASupport`, `TestBeamOnTwoDimensionalSupports`, `TestPlaneTruss`, `TestPlaneFrame`, `TestSkewPlaneStructure`, `TestGerberBeam`, `TestSemiRigidJoint`, `TestJointOfReleasedMembers`, `TestGapsWithNoOffsetStated`, `TestEccentricityStatedOnly` |
| [Shells](#shells) | plate bending, slabs on beams, columns under a slab, shear walls, openings, forces per unit width | `TestSimplySupportedPlateSelfWeight`, `TestSlabBearingOnBeams`, `TestSlabJoinedToBeamsAlongALine`, `TestColumnsMeetingASlabWithNoConnection`, `TestShearWall`, `TestShearWallOfPlywood`, `TestSlabWithAnOpening`, `TestSurfaceFields` |
| [Loads](#loads) | loads along a member, applied moments, area loads, self-weight, temperature, load-transfer surfaces | `TestPortalAgainstTheResultsInItsFile`, `TestLoadThatVariesAlongABeam`, `TestAppliedMoments`, `TestVaryingAreaLoads`, `TestSelfWeightOfALoadCase`, `TestTemperatureLoads`, `TestLoadTransferSurface`, `TestLoadTransferSurfaceWeight`, `TestPointLoadAtAFreeEnd`, `TestFixedBeamTemperatureGradient` |
| [Load combinations](#load-combinations) | superposition, factors, `building_02`'s 17 | `TestLoadCombinations`, `TestLoadCaseCoefficient` |
| [Buckling](#buckling) | Euler columns, sets of loads, lateral-torsional buckling by formula, a portal frame as beams and as shells | `TestBucklingResults`, `TestLateralTorsionalBuckling`, `TestPortalFrameBuckling` |
| [Second-order analysis](#second-order-analysis) | columns and cantilevers by formula, a cantilever and a sway frame against RFEM, a mixed frame with a deck plate against RFEM | `TestSecondOrder`, `TestMixedFrameAgainstRfem` |
| [Natural frequencies](#natural-frequencies) | beams, a plate, `building_01` against RFEM, loads as mass | `TestModalAnalysis`, `TestLoadsAsMass`, `TestBuilding01AgainstRfem` |
| [Earthquakes](#earthquakes) | one mass on a column, a uniform cantilever, directions and signs, a building against RFEM | `tests/validation/test_response_spectrum.py` |
| [Whole models](#whole-models) | Code_Aster, RFEM 6 (the Bonsai frame, `structure_01`, RFEM's exports, `building_02`), baselines of the example models | `TestCodeAsterReferences`, `TestBonsaiFrameAgainstRfem`, `TestRfemExport`, `TestRfemFrameExport`, slow tests of `building_02` |
| [Reading the file](#reading-the-file) | placements, units, refused input | `TestPlacedModel`, `TestDeclaredUnits`, `TestAreaInAUnitOfItsOwn`, `TestDensityWithNoUnit`, `TestStatedProfileValues`, `TestRolledSectionFromItsDimensions`, `TestMaterialWithoutDensity`, `TestMemberWithoutAxis`, `TestModelBuiltWithTheApi`, `TestImplausibleResults`, `TestSolverWarnings` |

---

## The solver alone

These run hand-written CalculiX input directly, apart from IFC reading, meshing and the
input writer, so that a fault in the solver or in reading its results is not taken for
one of the pipeline. **Measured**: 2026-10-10, before 0.1.0, CalculiX 2.23.

### Cantilever with a tip load

**Guarded by**: `tests/validation/test_cantilever_benchmark.py`

```
Fixed ▓▓▓══════════════════════════════▶ P = 1000 N (−y)
      0                                 x = L = 1.0 m
```

L = 1.0 m, 0.1 × 0.1 m square, E = 210 GPa, ν = 0.3, 10 B31 elements, all six degrees
of freedom fixed at x = 0. **Reference**: Euler–Bernoulli, δ = PL³ / 3EI with
I = bh³/12 = 8.333 × 10⁻⁶ m⁴.

| Quantity | Reference | CalculiX | Error |
|----------|-----------|-----|-------|
| Tip deflection δ | 1.9048 × 10⁻⁴ m | 1.9116 × 10⁻⁴ m | 0.36% |
| Reaction Fy | 1000.0 N | 1000.0 N | 0.00% |
| Fixed-end displacement | 0 | < 10⁻⁶ m | — |

**Tolerance**: 5%.

CalculiX expands B31 beam elements into C3D8I hexahedra; the beam nodes do not appear in
the result file, each becoming four corner nodes of the section, and the tip and root
are found by position. The 0.36% is the discretisation error of ten elements, and shear
deformation, which Euler–Bernoulli leaves out.

### Simply supported beam with a load at midspan

**Guarded by**: `tests/validation/test_simply_supported_benchmark.py`

```
Pin ▲══════════════════════╦══════════════════════▲ Roller
    0         x = L/2      ↓ P = 10000 N          x = L = 2.0 m
```

L = 2.0 m, 0.1 × 0.1 m square (so that the test does not depend on orientation),
E = 210 GPa, ν = 0.3, 20 B31 elements; translations held at x = 0, y and z at x = 2.
**Reference**: δ = PL³ / 48EI.

| Quantity | Reference | CalculiX | Error |
|----------|-----------|-----|-------|
| Midspan deflection δ | 9.5238 × 10⁻⁴ m | 9.5578 × 10⁻⁴ m | 0.36% |
| Total reaction ΣFy | 10000.0 N | 10000.0 N | 0.00% |

**Tolerance**: 5%.

At a pin the section turns, so its corner nodes move up and down; the test checks that
their mean is near zero.

### Euler column

**Guarded by**: `tests/validation/test_buckling_benchmark.py`

Pinned-pinned column, L = 1.0 m, 0.1 × 0.1 m square, E = 210 GPa, 10 B31 elements, a unit
axial load inside the `*BUCKLE` step, twist about the column axis held at one end.

| Quantity | Reference | CalculiX | Error |
|----------|-----------|-----|-------|
| Critical load P_cr | 1.727 × 10⁷ N (Euler) | 1.693 × 10⁷ N | 2.0% |

**Tolerance**: 5%. B31 is shear-flexible, and for this stocky column (L/h = 10) the
shear-corrected value is 1.684 × 10⁷ N: the result lies between the two. CalculiX scales
only the loads inside the `*BUCKLE` step; loads of a preceding `*STATIC` step are a
fixed preload.

### Ways of writing a skew support

Measured on hand-written input on CalculiX 2.23 and 2.21 before the writer was changed
(4 m beam, 0.1 m square, eight B32R elements, 10 kN at midspan):

| What | How | Result |
|---|---|---|
| Roller on a 30 degree incline | `*EQUATION` between the node's own translations | reaction (-2886.75, 0, 5000.00) N: exact |
| | `*TRANSFORM` and `*BOUNDARY` | the same |
| The same, with a load of (1000, 0, -2000) N on the roller node | `*EQUATION` | solver's force less the load = (-1154.7, 0, 2000.0) N: exact |
| Rotation held about an axis at 45 degrees between Y and Z | `*TRANSFORM` and `*BOUNDARY` on DOF 4-5 | midspan (-2.173, -5.458) mm |
| | stiff arm, tip tied | midspan (-2.176, -5.455) mm |
| | `*EQUATION` on DOF 5 and 6 | nothing: the beam stays pinned |

The writer uses equations and arms. `*TRANSFORM` gives the same answers but changes the
meaning of every load and equation on its node. Clamped about a global axis, the same
beam gives 6901.7 N at the clamp for 11/16 P = 6875 N, 0.4% off.

---

## Beams and sections

Each case starts from an IFC file, runs `analyze_ifc()` and reads the answer from
`results.json`. Variants of `cantilever_01.ifc` are made in memory by rotating the
member's `Axis` or replacing its profile. Native sections are meshed with three-node
B32R beams; U1 (`--open-sections user-element`) is a two-node element, so each B32R is
replaced by two. **Reference**: Timoshenko beam theory (bending plus shear deflection)
unless a row says otherwise.

`cantilever_01`: L = 3 m, fully fixed at one end, E = 210 MPa, ν = 0.2, ρ = 7.8 kg/m³,
loaded by self-weight. `beam_01`: L = 4 m, both ends fully fixed, 0.3 m square,
E = 30 GPa, 2500 kg/m³; as shipped its one load case has 20 kN at midspan and the beam's
own weight (2207 N/m), and the rows that name a single load are variants with the weight
taken out of the case.

### Orientation and sections, cantilevers and fixed-fixed beams

**Measured**: 2026-11-27, 0.3.0, 0.05 m mesh. **Guarded by**:
`TestRectangularCantileverSelfWeight`, `TestISectionCantileverSelfWeight`,
`TestISectionAsEquivalentRectangle`, `TestRoundAndHollowSections`,
`TestFixedFixedBeamPointLoad`, `TestFixedFixedBeamLineLoad`, `TestFixedFixedISectionBeam`,
`TestSlabBearingOnBeams`.

| Case | Section and element | Reference | ISM | Error |
|------|---------------------|-----------|----------|-------|
| Cantilever, strong axis (as authored) | 0.2 × 0.4 rectangle, B32R | 0.2814 mm | 0.2814 mm | < 0.1% |
| Cantilever, weak axis (`Axis` rotated 90°) | 0.2 × 0.4 rectangle, B32R | 1.1115 mm | 1.1108 mm | < 0.1% |
| Cantilever reaction | 0.2 × 0.4 rectangle, B32R | 18.36 N | 18.36 N | 0.0% |
| Cantilever, strong axis | 200 × 400 I, equivalent rectangle | 0.1419 mm | 0.1419 mm | < 0.1% |
| Cantilever, weak axis | 200 × 400 I, equivalent rectangle | 1.6087 mm | 1.6087 mm | < 0.1% |
| Cantilever reaction | 200 × 400 I, equivalent rectangle | 2.663 N | 2.663 N | 0.0% |
| Cantilever, strong axis | 200 × 400 I, U1 | 0.1419 mm | 0.1419 mm | < 0.1% |
| Cantilever, weak axis | 200 × 400 I, U1 | 1.6144 mm | 1.6143 mm | < 0.1% |
| Cantilever | 150 mm round bar, equivalent rectangle | 0.6602 mm | 0.6598 mm | < 0.1% |
| Cantilever | 300 × 10 mm tube, equivalent rectangle | 0.3579 mm | 0.3545 mm | 0.9% |
| Cantilever | 200 × 400 × 10 mm box, equivalent rectangle | 0.1814 mm | 0.1798 mm | 0.9% |
| Fixed-fixed beam as shipped (20 kN and its weight), midspan | 0.3 m square, B32R | 0.4280 mm | 0.4279 mm | < 0.1% |
| Fixed-fixed beam as shipped, reaction | 0.3 m square, B32R | 28.829 kN | 28.829 kN | 0.0% |
| Fixed-fixed beam, its weight alone, midspan | 0.3 m square, B32R | 0.0774 mm | 0.0774 mm | < 0.1% |
| Fixed-fixed beam, 5 kN/m along global −Z | 0.3 m square, B32R | 0.1753 mm | 0.1753 mm | < 0.1% |
| Fixed-fixed beam, 5 kN/m along global +Y | 0.3 m square, B32R | 0.1753 mm | 0.1750 mm | 0.2% |
| Fixed-fixed beam, line-load reaction | 0.3 m square, B32R | 20.00 kN | 20.00 kN | 0.0% |
| Fixed-fixed beam, midspan, 20 kN | 200 × 400 I, equivalent rectangle | 1.0776 mm | 1.0776 mm | < 0.1% |
| Fixed-fixed beam, 5 kN/m along global −Z | 200 × 400 I, equivalent rectangle | 0.5388 mm | 0.5393 mm | 0.1% |
| Slab on two cantilever beams under its edges | 0.2 × 0.4 beams, 0.1 m slab, B32R + S6 | 3.360 mm | 3.397 mm | 1.1% |
| Slab on two cantilever beams inside it | 0.2 × 0.4 beams, 0.1 m slab, B32R + S6 | 3.360 mm | 3.378 mm | 0.5% |
| Slab on two cantilever beams, reaction | 0.2 × 0.4 beams, 0.1 m slab, B32R + S6 | 99.47 N | 99.47 N | 0.0% |
| Same, each beam's own entry in `results.json` | 0.2 × 0.4 beams, 0.1 m slab, B32R + S6 | 3.360 mm | 3.382 mm | 0.7% |
| Slab on two cantilever beams inside it, slab held at the roots too (main after 0.3.0, 2026-11-30) | 200 × 400 I beams (equivalent rectangle), 0.1 m slab | 4.913 mm | 4.944 mm | 0.6% |
| Same, slab hanging from the beams (as the file holds it) | 200 × 400 I beams (equivalent rectangle), 0.1 m slab | 4.913 to 5.515 mm | 5.041 mm | within |

**Tolerance**: 3% on deflection, 0.01% on the self-weight reaction.

The cantilevers are Timoshenko's to 1e-5. The slab-on-beams model is written by the
test, with a 0.25 m mesh: a 5 m × 1 m slab, 0.1 m thick, and two beams fully fixed at one
end, either under its edges or 0.25 m in from them, so that their nodes fall inside
shell elements. The IFC connects the slab to the beams at the beam tips only; the
pipeline ties each beam to the slab along its length (see [Shells](#shells)), and the
three deflect as one cantilever whose stiffness is the sum of the parts. The
reference gives the slab the whole of its own bending stiffness. Supports hold only the
members they connect, so as the file has it the slab hangs from the beams, free to turn
across them at its root, and is a little less stiff than that (12.7% of the total
stiffness with I beams, 3.9% with rectangles); held at the roots as well it is 0.6% over,
and as the file holds it it lies between the reference and the beams with none of the
slab's stiffness (5.515 mm).

The cantilever's strong-axis orientation agrees with IfcOpenShell's Code_Aster
reference for the same file
(`examples/analysis-models/models/cantilever_01/cantilever_01.comm`), which places the
0.4 m dimension along the member's local z.

### Sections other than solid rectangles

Every I, T, L, C, round and hollow profile is analysed as a rectangle `a × b` with a
material of its own, where `a = √(12 Iy / A)`, `b = √(12 Iz / A)` and the modulus and
density are scaled by `A / (a b)`. That gives EA, both EI and the weight exactly. The
material is orthotropic, with the two shear moduli along the member set so that the
rectangle has the profile's shear stiffness in each direction (open profiles) or its
torsional stiffness (tubes, boxes and round bars; see [Torsion](#torsion)). See
`docs/design/sections.md`.

The shear moduli are set against the rectangle's whole area, not the 5/6 of it that
beam theory gives a rectangle. That is a calibration: with 5/6 the shear deflection of
the I benchmarks came out 12 to 18% short, and with the whole area the simply supported I
beam below is within 5% of it. An ordinary isotropic rectangle does follow 5/6 (the
simply supported 0.3 m square below matches to 0.01%), so the difference belongs to these
strongly orthotropic materials. The I-section fixed-fixed beam is a hard case, with 37%
of its deflection from shear in the web.

The equivalent rectangle does not have the profile's stresses, so `results.json` takes
them from the section forces (below), and it cannot have the profile's shear and
torsional stiffness at once. U1 elements with a general section remain available with
`--open-sections user-element` for models made of such members only. On `portal_01` the
two agree: 2.186 mm with equivalent rectangles and 2.172 mm with U1 at a 0.25 m mesh.

A profile the library cannot read (a Z section, for instance) stops the analysis with an
error naming the member and the profile.

### T, angle and channel

**Measured**: 2026-11-27, 0.3.0, 0.05 m mesh. **Guarded by**: `TestTeeAngleAndChannel`,
`TestAnglesBendAboutTheirPrincipalAxes`. **Reference**: beam theory, with the second
moments and the product of inertia worked out in the test from the section's
rectangles. All 200 × 400 mm (the angle 400 × 200), cantilevers under self-weight about
both axes, each member at its centroid. **Tolerance**: 3%.

| Section | Strong axis: theory / ISM | Weak axis: theory / ISM |
|---------|-------------------------------|------------------------------|
| T | 0.2405 / 0.2405 mm (< 0.1%) | 2.1608 / 2.1608 mm (< 0.1%) |
| Angle, down | 0.3316 / 0.3326 mm (0.3%) | 1.8394 / 1.8383 mm (< 0.1%) |
| Angle, across | 0.4376 / 0.4395 mm (0.4%) | 0.4376 / 0.4395 mm (0.4%) |
| Channel | 0.1419 / 0.1419 mm (< 0.1%) | 0.8772 / 0.8772 mm (< 0.1%) |

The unequal angle's principal axes are turned about 15 degrees from its legs, so under
its weight it moves across as well as down. A channel is an `IfcUShapeProfileDef`.

### Eccentric members

**Measured**: 2026-11-07, between 0.2.0 and 0.3.0, 0.25 m mesh. **Guarded by**:
`TestEccentricMembers`. **Reference**: a 3 m cantilever pulled by 10 kN along its curve
at its free end bends under a constant moment P e, and its end moves P e L² / 2 E I.
**Tolerance**: 0.01%.

IFC puts a profile's origin on the member's reference curve; a T has the middle of its
depth there, and any profile can be moved off it by its `Position`.

| Member | Offset e | Theory | ISM | Error |
|--------|----------|--------|----------|-------|
| 0.1 m square bar, moved by its Position | 50.00 mm | 1.28571 mm | 1.28573 mm | 1.2e-5 |
| The T above, depth across the plane | 92.56 mm | 0.16021 mm | 0.16021 mm | 1.2e-5 |

Its axial force is P and its moment P e along its length, and the support holds no
moment, as the force's line passes through it. The T placed on its centroid by its
`Position` only stretches. The member is meshed at its centroid and joined to its curve
by a stiff link at every node, stiff enough to keep within 1e-5 (CalculiX's own
`OFFSET1` and `OFFSET2` move the expanded section and nothing else).

### Simply supported beams

**Measured**: 2026-11-27, 0.3.0, 0.25 m mesh. **Guarded by**: `TestSimplySupportedBeam`.
`beam_01` on a pin and a roller.

| Case | Quantity | Theory | ISM | Error |
|------|----------|--------|----------|-------|
| 20 kN at midspan, 0.3 m square | Deflection | 1.3382 mm | 1.3390 mm | < 0.1% |
| 20 kN at midspan, 0.3 m square | Moment / shear | 20.000 kN·m / 10.000 kN | 20.000 / 9.9996 | < 0.1% |
| 5 kN/m, 0.3 m square | Deflection | 0.8337 mm | 0.8345 mm | 0.1% |
| 5 kN/m, 0.3 m square | Moment at midspan | 10.000 kN·m | 10.026 kN·m | 0.3% |
| 5 kN/m, 200 × 400 I | Deflection | 1.8940 mm | 1.9006 mm | 0.3% |

A pin here holds the three translations and rotation about the beam's axis. A member
on supports that hold the translations alone is free to turn about its own axis; it is
held in torsion at one support and the analysis says so (see [Joints](#joints)).

### Beams drawn in Bonsai, against RFEM and by hand

**Measured**: 2026-12-26, main after 0.3.0, 0.25 m mesh. **Guarded by**:
`TestSimplySupportedBeamAgainstRfem`, `TestCantileverPointLoad`,
`TestTwoSpanBeamAgainstRfem` (`tests/validation/test_user_models.py`). **Reference**:
RFEM 6.15 and 6.16, run by Robert, and Timoshenko's beam.

Robert drew three steel beams in Bonsai. All are HEB 160 in S235, with E = 210 GPa and
I = 2490 cm⁴ as the files state. The files have no density, so the beams are weightless
(`W-MAT-001`). The Timoshenko reference adds the shear deflection of the web, with the
shear area h t_w = 160 × 8 mm and G = 81 GPa as the files state.

*Simply supported beam* (`simply_supported_beam_line_load.ifc`, 2026-11-09): 4 m span,
25 kN/m.

| Quantity | Euler-Bernoulli | Timoshenko | RFEM 6 | ISM | Tolerance |
|---|---|---|---|---|---|
| Deflection at midspan | 15.94 mm | 16.42 mm | 16.5 mm | 16.42 mm | 0.1% of Timoshenko, 1% of RFEM |
| Moment at midspan | 50 kN·m | 50 kN·m | 50.00 kN·m | 50.00 kN·m | 0.1% |
| Each reaction | 50 kN | 50 kN | 50 kN | 50.000 kN | 10⁻⁶ |

The file gives the line load with no unit declared. ISM reads it in N/mm, the unit of
the file's lengths and forces, and says so (`W-IFC-005`).

![Simply supported HEB 160 under 25 kN/m: RFEM 6 (left) and ISM (right), displacement above and bending moment below. Picture: Robert.](images/rfem_simply_supported_beam.jpg)

*Cantilever* (`cantilever_point_load.ifc`, 2026-10-28): 2 m long, clamped, 25 kN down
at the tip. This was the first model that Robert drew in Bonsai and calculated in
RFEM. The file states the moments of inertia in m⁴ under a declared unit of mm⁴.
`W-SEC-005` says so, and ISM uses the 2492 cm⁴ that the dimensions give.

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| Tip deflection, P L³ / 3EI + P L / G A_s | 12.74 + 0.48 = 13.22 mm | 13.22 mm | 0.2% |
| Reaction | 25 kN | 25.000 kN | 10⁻⁴ |
| Moment at the clamp | 50 kN·m | 50.000 kN·m | 10⁻⁴ |

RFEM gave the same reaction and moment. Robert did not post its deflection.

*Two spans, one loaded* (`two_span_beam_one_span_loaded.ifc`, 2026-11-10): spans of
4 m and 4 m on three supports, 25 kN/m on the second span only. The first span is two
members that meet rigidly at 3.2 m. No support holds the beam along its axis, and the
analysis says so (`W-SUP-008`).

| Quantity | Euler-Bernoulli | RFEM 6 | ISM | Tolerance |
|---|---|---|---|---|
| Reaction at A (x = 0) | −6.25 kN | −6.18 kN | −6.19 kN | 0.5% of RFEM |
| Reaction at B (x = 4 m) | 62.50 kN | 62.36 kN | 62.38 kN | 0.5% of RFEM |
| Reaction at C (x = 8 m) | 43.75 kN | 43.82 kN | 43.81 kN | 0.5% of RFEM |
| Moment over B | −25.00 kN·m | −24.72 kN·m | −24.77 kN·m | 0.5% of RFEM |
| Largest moment in B-C, R_C² / 2w | 38.28 kN·m | 38.11 kN·m | 38.38 kN·m | 0.1% of R_C² / 2w with ISM's R_C |
| Largest deflection | | 11.8 mm | 11.72 mm | 1% |

Shear deformation makes the middle support less stiff in effect. Both programs move
about 1% of the reaction from A and B to C. RFEM gives the span moment at a point of its
own division, so it is a little lower than the peak. ISM gives no `W-RES-001`. This
model once found a fault in how ISM read the reactions (see
[What the benchmarks found](#supports-and-reactions)).

### Torsion

**Measured**: 2026-10-11, before 0.1.0, 0.125 m mesh. **Guarded by**: `TestTorsion`.

A 3 m cantilever with a 1 m arm at right angles on its tip and 1 kN on the end of the
arm. Statics fixes the forces whatever the stiffness: ISM gives a torque of 999.99 N·m in
the cantilever and moments of 2999.98 and 999.99 N·m at the two roots.

The torsional stiffness each section is analysed with is read from the solver's own
nodes: the rotation of two cross-sections of the cantilever, a metre apart, under the
known torque. **Reference**: Saint-Venant's torsion constant.

| Section | Model | J used / J true |
|---------|-------|-----------------|
| 0.3 m square | rectangle, width modulus lowered | 1.002 |
| 0.2 × 0.4 m rectangle, deep or flat | rectangle, width modulus lowered | 1.000 |
| 0.1 × 0.4 m rectangle | rectangle, width modulus lowered | 1.000 |
| 300 × 10 tube | equivalent rectangle, torsion matched | 1.000 |
| 300 × 40 tube | equivalent rectangle, torsion matched | 1.000 |
| 200 × 400 × 10 box | equivalent rectangle, torsion matched | 1.000 |
| 300 × 300 × 20 box | equivalent rectangle, torsion matched | 1.000 |
| 200 mm round bar | equivalent rectangle, torsion matched | 1.000 |
| 200 × 400 I | equivalent rectangle, shear matched | 29.9 |

*Solid rectangles.* CalculiX puts one solid element across the section, and the only
warping it can take is x₂x₃, which gives J = a³b³ / 3(a² + b²): a⁴/6 against Saint-Venant's
0.1406 a⁴ for a square (1.185 times too stiff; 1.164 for a 0.2 × 0.4 m rectangle). The
formula has two shear moduli in it. The one for the plane of the member's axis and the
section's depth is kept; the one across the width is lowered until the formula gives
Saint-Venant's value, the same with linear and quadratic elements (the square's 1.002 is
the rounding of 0.1406). What that costs, on hand-written cantilevers 3 m and 1.5 m long,
against the same beam left isotropic:

| Section (depth × width) | Width modulus | Deflection along the depth | Deflection along the width, 3 m | 1.5 m |
|---|---|---|---|---|
| 0.3 × 0.3 m | 0.73 G | 1.0000 | 1.0028 | 1.0107 |
| 0.4 × 0.2 m | 0.55 G | 1.0000 | 1.0032 | 1.0116 |
| 0.2 × 0.4 m | 0.83 G | 1.0000 | 1.0027 | 1.0102 |

Loaded along the width, each follows Timoshenko's beam with 5/6 of the lowered modulus as
closely as the isotropic one follows it with the real one (0.5% at 3 m, 1.2% at 1.5 m,
both from the clamped end). So the shear stiffness across the width is down by 27%, 45%
and 17%, nothing else moves, and the analysis says so in a warning with the number of
members and the largest reduction.

*Tubes, boxes and round bars* are given their own torsion constant: the equivalent
rectangle's two shear moduli are scaled by one number until the formula gives G J for
the section. The cost is shear stiffness, too high by the same number: 1.11 for the round
bar, 1.40 for the 200 × 400 × 10 box, 1.88 for the 300 × 10 tube. That is why the tube and
box cantilevers above are 0.9% stiff where the round bar is exact.

*Open sections cannot be treated the same way.* The I section would need its shear moduli
cut thirtyfold. It keeps its shear stiffness and is 30 times too stiff in torsion. U1
elements are no better: 267 times for the same I section and 1.6 for the box, measured
from the tip deflection. Where open sections carry torsion, neither model can be
trusted. Lateral-torsional buckling of I members is given by formula instead
([Buckling](#buckling)).

### Section forces and member stress

**Measured**: 2026-11-27, 0.3.0, 0.05 m mesh. **Guarded by**: the classes of the first
table above. **Reference**: statics. **Tolerance**: 1%.

| Case | Quantity | Statics | ISM | Error |
|------|----------|---------|----------|-------|
| Cantilever, 0.2 × 0.4 rectangle | Shear at the root | 18.364 N | 18.364 N | < 0.1% |
| Cantilever, 0.2 × 0.4 rectangle | Moment at the root | 27.546 N·m | 27.546 N·m | < 0.1% |
| Cantilever, 0.2 × 0.4 rectangle | Largest normal stress | 5165.0 Pa | 5164.9 Pa | < 0.1% |
| Cantilever, weak axis | Moment (reported as `Mf2`) | 27.546 N·m | 27.546 N·m | < 0.1% |
| Cantilever, 200 × 400 I, equivalent rectangle | Moment at the root | 3.9942 N·m | 3.994 N·m | < 0.1% |
| Cantilever, 200 × 400 I, equivalent rectangle | Normal stress, strong axis | 2435.9 Pa | 2435.9 Pa | < 0.1% |
| Cantilever, 200 × 400 I, equivalent rectangle | Normal stress, weak axis | 14961.6 Pa | 14961.5 Pa | < 0.1% |
| Fixed-fixed beam as shipped (20 kN and its weight) | Shear at the ends, (P + w L) / 2 | 14.4145 kN | 14.4140 kN | < 0.1% |
| Fixed-fixed beam as shipped | Moment at the ends, P L / 8 + w L² / 12 | 12.943 kN·m | 12.943 kN·m | < 0.1% |

CalculiX writes beam section forces only in its two-dimensional output mode, where shell
stresses are averaged through the thickness and their bending part is lost. So they are
integrated from the three-dimensional results: at each cross-section of an expanded beam
element that has nodes (both ends, and the middle of a quadratic element) the nodal
stresses are interpolated over the rectangle and integrated into an axial force, two
shear forces, two bending moments and a torque. A coarse mesh is as good: the moment along
an element under a load along it is put right from its shear (`aiz.89`; see
[Reaction moments](#reaction-moments-and-the-moment-along-an-element) and
`docs/design/known_limitations.md`).

For a member analysed as an equivalent rectangle the solver's stresses are those of the
stand-in, but their resultants are the member's real forces, and the stress reported is
`|N|/A + |Mf1| y/Iy + |Mf2| z/Iz` with the properties of the real section. That is why the
I-section rows agree with hand values although no I-shaped stress field was computed.

The forces are also exported along each member with their signs
(`section_force_diagrams`). Two cases are tested point by point at 1% of the largest
value: the cantilever, where V = −w (L − x) and M = w (L − x)² / 2 at all 121
cross-sections, and the fixed-fixed beam as shipped, where the shear steps by P at
midspan, from −P/2 to +P/2 with both values listed there, and grows by the beam's
weight towards each end, and the moment runs from P L/8 + w L²/12 at the supports to
−(P L/8 + w L²/24) under the load. The solver's own stress at the loaded cross-section is
the mean of the two sides, which would give no shear there; the step is rebuilt from the
cross-sections at the middle of each element, which belong to one element only.

Two checks without a hand value: in `portal_01`, loaded on the right half of its beam,
the columns carry 10.14 and 32.56 kN, which add up to the 42.70 kN reaction, and the
beam's largest end shear is the same 32.56 kN, while the column shear and the beam's
axial force are both 6.21 kN. In `structure_01` the pin-ended column has an axial force
and no moment.

![Shear force of beam_01 under its load case Dead](images/beam_01_shear.png)

*`beam_01`, `Dead` at a 0.25 m mesh: the shear jumps by the 20 kN point load at midspan,
rebuilt from the middle cross-sections, and slopes with the beam's own weight on either
side. The reactions are 14.4 kN each.*

### Deflected shape along a member

**Measured**: 2026-12-22, main after 0.3.0, 0.25 m mesh. **Guarded by**:
`TestDeflectedShape`. **Reference**: Timoshenko's beam.

A 4 m cantilever of the 0.1 m bar (E = 210 GPa, ν = 0.3) as two members meeting halfway,
1 kN at the tip (`94g.13.2`). `deflected_shapes` gives the displacements and rotations of
the member's axis at each of its 33 cross-sections:

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| Deflection, every section | P x² (3L − x) / 6EI + P x / κGA | within 0.03% | 0.5% |
| Tip | 12.196 mm | 12.196 mm | 0.5% |
| Rotation, every section, P x (2L − x) / 2EI | up to 4.571 mrad | within 0.001% | 0.5% |
| With 200 N·m of torque at the tip, twist T x / GJ | up to 0.7045 mrad | 0.16 to 0.19% low | 0.5% |

Each point connection, the clamp, the joint and the tip, has the translation and
rotation of the members' axis there to 10⁻³ (`94g.13.3`), as an IFC export of the results
needs.

---

## Supports

`results.json` gives the reaction at every support (`supports`) and, in
`global_reactions`, the load applied in each case and what is left when the two are
added: under 3 parts in ten million on every example, `building_02` included (30.017,
60.286 and 66.968 MN). See `docs/design/supports.md` for how supports are written.

### Reactions under self-weight and loads at support nodes

**Measured**: 2026-10-11, before 0.1.0. **Guarded by**: `TestSupportReactions`.
**Reference**: the weight of the model, and the loads.

CalculiX's `RF` is the force inside the structure at a node, so a load applied at a
support node is not in the reaction it reports. The loads written at support nodes are
recorded and taken off. On a 2 m beam fixed at one end and held vertically at the other,
100 N down on the held node is then a 100 N reaction there, and 70 N along its free
direction none.

| Model, self-weight | Weight | Reaction at a 1.0, 0.5 or 0.25 m mesh |
|---|---|---|
| `cantilever_01` | 18.36 N | 18.36 N |
| `structure_01` | 660.2 N | 660.2 N |
| `slab_01` | 229.6 N | 229.6 N |
| `grid_of_beams` | 273.2 N | 273.2 N |

The 2.5 kPa plate of [Shells](#shells) gives 37.50 kN, its whole load, and a pin-ended
beam under 5 kN/m 20.00 kN at a 0.25 m mesh.

### Reaction moments, and the moment along an element

**Measured**: 2026-10-13 and 14, before 0.1.0. **Guarded by**: `TestSupportReactions`.
**Reference**: statics, and where statics does not decide the
moment a plane frame or the fixed-end moments.

CalculiX gives a node no reaction moment. With `RF` under `*NODE FILE` it writes the
force on every node of the solids it expands beams and shells into; the forces on the
nodes a support's own node was expanded into, taken about the support, are its moment
(`94g.8`): at the end of a member, along a clamped slab edge and where a member runs on
past its support. Like the forces they balance the loads, so where statics decides the
moment it is met at any mesh size:

| Case | Statics | ISM | Error |
|---|---|---|---|
| `cantilever_01`, root moment | 27.546 N·m | 27.546 N·m | none in five figures |
| Cantilever with an arm, root: bending and torque | 3000 and 1000 N·m | 3000.0 and 1000.0 N·m | none in six figures |
| `slab_01` clamped along one edge only, 2 kN/m², moment about the edge, 2 / 1 / 0.5 m mesh | 75 000 N·m | 75 000.0 / 75 000.0 / 75 000.0 N·m | under 1 in a million |
| Bar clamped 1 m from one end and 2 m from the other, loads at both ends | −5000 N·m | −5000.0 N·m | none in six figures |
| `beam_01`, fixed-end moments, P L / 8 + w L² / 12, 0.5 / 0.25 / 0.1 / 0.05 m mesh | ∓12 943 N·m | ∓12 997 / 12 971 / 12 958 / 12 954 N·m | 0.4 / 0.2 / 0.1 / 0.1% |
| `portal_01`, feet, against a plane frame with the same shear area, 0.25 m mesh | 7175.0 and −4549.6 N·m | 7236.2 and −4611.4 N·m | 0.9 and 1.4% |

Where statics does not decide it (`beam_01`, the portal) the moment is the mesh's own: it
converges as the displacements do.

The moment along an element is put right from its shear (`aiz.89`). An expanded
element's stress is the straight line through its two integration points; where the
moment is a parabola the line is above it by w h² / 12 at the ends and below it by
w h² / 24 at the middle, under a load of w along an element of length h. The shear under
such a load is a straight line, which the element has right, and w h is its change along
the element, so the diagram is put right with that and nothing assumed of the load:

| Case | ISM |
|---|---|
| `beam_01`, diagram's end moment less the support's, 0.5 / 0.25 / 0.1 m mesh | 0.12 / 0.06 / 0.11 N·m |
| `cantilever_01`, 0.5 m mesh, largest difference from w (L − x)² / 2 | 0.0002 N·m |
| `cantilever_01`, root moment from the member end, 0.5 m mesh (statics 27.546) | 27.55 N·m |
| `beam_01`, midspan plus end moment, 0.5 m mesh (P L / 4 + w L² / 8 = 24 414.5) | 24 414.3 N·m |

Under their weight the clamped edges of `slab_01` have ∓96.1 N·m (w L² / 12 being 95.6),
and the four supports of `grid_of_beams`, whose main beams overhang by 0.1 m, 58.1 N·m
each; the wall foot of `structure_01` and all 49 supports of `building_02` that hold a
rotation have a moment. The moment is left out, not given as zero, where the solver's
forces are wrong (below) and no member ends there, or where a node has a user element.

### CalculiX 2.21

**Measured**: 2026-10-11 to 14 (`94g.7`), before 0.1.0, CalculiX 2.21 and 2.23. **Guarded by**: `TestSolverReactionsAreChecked`, `TestSupportReactions` (run on
both versions in CI). **Reference**: statics.

CalculiX 2.21, which CI installs from Ubuntu 24.04, misreports the force at a support that
holds a rotation; 2.23 does not. The same input gives the same displacements in both:

| Case | True | 2.23 | 2.21 |
|---|---|---|---|
| Bar pulled with 1000 N and bent, clamped end, force along it | 1000 N | 1000.0 N | 1076.6 N |
| `portal_01`, vertical force at the two feet | 10 135 and 32 568 N | 10 137 and 32 565 N | 6246 and 31 784 N |
| `beam_01` with its point load only, resultant force at one end | 10 000 N | 10 000 N | 11 390 N |
| Cantilever with an arm, vertical force at the root | 1000 N | 1000 N | 444 N |
| `structure_01`, total | 660.2 N | 660.2 N | 667.9 N |

In `beam_01` the errors of the two ends cancel in the total, so checking the total
against the load is not enough. Each support that holds a rotation is compared with the
forces at the ends of its members: more than 3% apart, or a total that does not balance,
and the member ends' forces are used (good to about 1%; `"forces": "member_end_forces"`),
with their moments: on 2.21 the forces on the expanded nodes are wrong where the printed
force is (`cantilever_01`: 25.28 N·m for 27.55 at the root, with 11.3 N along the member
that is not there) and the same as 2.23's elsewhere. Point loads on the support node are taken off the member end first,
and a member tied to a slab along its length is not used as a check, since its end has
only its share of the force. The supports are then added up: if they balance the loads to
1%, the supports with no member end keep the solver's forces and moments and, where the
solver's total does not balance, `global_reactions` gives the supports' total
(`"forces": "supports"`); if not, those supports are marked `"unreliable"`. The analysis
warns in either case. On 2.21:

| Model | Solver's total | Supports' total | Applied |
|---|---|---|---|
| `portal_01` | 38 029 N | 42 701.0 N | 42 702.9 N |
| `beam_01` | 28 829.0 N (the errors of its two supports cancel; kept) | 28 827.9 N | 28 829.0 N |
| `structure_01`, gravity | 667.9 N, and 6.9 N sideways | 660.19 N | 660.20 N |

`structure_01`'s wall foot has the solver's forces and moments, and the moments of its
three supports about the origin balance those of the weight to 2 in 100 000. A
cantilever with 1000 N at its tip and 700 N on its clamped root gives 1700.0 N and no
warning. The two cantilevers under the slab of `TestSlabBearingOnBeams` give 49.73 and
49.74 N and −124.34 N·m each, for −124.34 by statics, on 2.23; on 2.21, where the solver
is wrong at these roots (50.6 N along the beams that is not there), they are marked
`"unreliable"`. The whole fast suite passes on
2.21 with the nine tests of the solver's own reactions at clamped supports skipped, and on
conda-forge's unpatched 2.23 with none skipped.

### A node two supports hold

**Measured**: 2026-12-07, main after 0.3.0, 0.25 m mesh. **Guarded by**:
`TestDownstandBeamUnderTwoSlabs`, `tests/test_data/eccentric_downstand_beam.ifc`.
**Reference**: RFEM 6.16, run by Robert.

Two 7 × 5 m slabs of 240 mm C30/37 on a 300 × 400 mm downstand beam between them, 0.32 m
below, every outer edge held in translation, self-weight:

| | ISM | RFEM 6.16 |
|---|---|---|
| Reactions | 432.62 kN | 432.62 kN |
| Largest deflection | 1.425 mm | 1.4 mm |
| Beam at midspan, N / Mf1 | 312.7 kN / 14.27 kN·m | 311.74 kN / 14.48 kN·m |
| Each 5 m edge, fz / fx | 74.63 / ±106.45 kN | 74.6 / ±106 kN |

The beam's ends bear on the corners where two edge supports meet, and a node two supports
hold is shared equally between them (`3rm`). The beam's `Mf1` is given one value at each
node of the eccentric tie (`swo`; see `known_limitations.md`).

At the beam's ends ISM gives N / V / M of 17.1 kN / 50.6 kN / 5.0 kN·m, and RFEM gives
16.7 kN / 45.8 kN / 4.6 kN·m. These are measured again on 2026-12-26, and no test holds
them. The end shear differs by 10%. The slab brings its load into the beam through a
link at every node, so the beam's shear near its ends depends on how each program shares
that load. Without the beam, the two slabs alone also agree: 412.02 kN of reactions in
both, 76.1 against 76.2 kN on each 7 m edge, and 2.66 against 2.7 mm. Robert measured the
slabs alone on 2026-12-07, before the fix of `3rm`.

The beam acts as the tie of an arch. Its axial force, 312 kN of tension, is much larger
than its bending, and a calculation by beam theory alone does not find it.

![Largest deflection of the two slabs and the beam: ISM (left), RFEM 6.16 (right). Picture: Robert.](images/downstand_beam_rfem_deflection.jpg)

![Axial force in the downstand beam: ISM (left), RFEM 6.16 (right). Picture: Robert.](images/downstand_beam_rfem_axial.jpg)

![Bending moment in the downstand beam: ISM (left), RFEM 6.16 (right). ISM's diagram is from before the fix that gives each node of the tie one value. Picture: Robert.](images/downstand_beam_rfem_moment.jpg)

### Skew supports

**Measured**: 2026-10-12, before 0.1.0, 0.25 m mesh. **Guarded by**:
`TestSkewSupports`, `TestPlacedModel.test_turned_off_the_global_axes`. **Reference**:
statics.

A support whose axes are not parallel to the global ones, and whose condition treats its
three translations or its three rotations differently, is analysed in its own axes
(`aiz.35`), with equations and stiff arms (see
[Ways of writing a skew support](#ways-of-writing-a-skew-support)). A 4 m beam, 0.1 m
square, as two members, 10 kN at midspan:

| Case | Quantity | Statics | ISM |
|---|---|---|---|
| Roller on a 30 degree incline | reaction along its normal | P / (2 cos 30) = 5773.5 N | 5773.5 N |
| | reaction along the incline | 0 | 0.0 N |
| | horizontal reaction at the pin | 2886.8 N | 2886.8 N |
| | axial force in the beam | 2886.8 N, compression | 2887.0 N |
| | largest moment | P L / 4 = 10 000 N·m | 9999.9 N·m |
| Clamped about an axis at 45 degrees | reaction at the clamp, along that axis | P sin 45 / 2 = 3535.5 N | 3535.5 N |
| | across it | 11/16 P cos 45 = 4861.4 N | 4872.1 N |
| | moment about that axis | 3/16 P cos 45 L = 5303.3 N·m | 5346.2 N·m |
| | moment about the free axis | 0 | 0.0 N·m |
| | reaction at the pinned end, Y and Z | 937.5 and 4062.5 N | 945.1 and 4054.9 N |

The roller gives the same figures with supports that hold nothing across the plane, as a
textbook draws them. The clamp is 0.2% off in its force and 0.8% in its moment, from the
stresses at the member end; clamped about a global axis the same beam is 0.4% off.

Two examples turned 30 degrees about Z by their placement, under self-weight, beside the
files as shipped:

| Model | What becomes skew | Largest displacement, shipped | turned | Reactions along the supports' axes |
|---|---|---|---|---|
| `slab_01`, 0.25 m | two line supports clamped about their edge | 0.18238 mm | 0.18239 mm | 114.8 N each, both |
| `structure_01`, 0.5 m | a line support clamped about its edge, a point support holding one rotation, a slab hinged on a wall | 0.4333 mm | 0.4332 mm | (2.3, 406.7, -4.2) N at the line support, both |

The rotation about the shell normal is held at shell nodes
(`TestEquationsOnShellsInTheirPlane`), without which an arm fixed to a node of shells
alone swings freely about their normal.

*Reactions in the support's own axes* (**Measured**: 2026-12-26, main after 0.3.0,
0.25 m mesh. **Guarded by**: `TestRotatedSupportComponents`,
`TestCantileverOnRotatedColumn`. **Reference**: Robert's hand calculations,
2026-12-05). `results.json` gives each reaction in global axes (`by_load_case`) and in
the support's axes (`by_load_case_in_axes`). `ifc-analysis plot --reactions
--reaction-components support` draws the second. Robert drew two models in Bonsai to
check the second.

The first (`cantilever_rotated_support.ifc`) is a 2 m cantilever with 10 kN down at the
tip. The clamp's axes are turned 20 degrees about the global Y axis.

| Component in the support's axes | Hand | ISM | Tolerance |
|---|---|---|---|
| Along its x, 10 sin 20° | 3.42 kN | −3.420 kN | 10⁻⁴ |
| Along its z, 10 cos 20° | 9.40 kN | 9.397 kN | 10⁻⁴ |
| Vertical, in global axes | 10 kN | 10.000 kN | 10⁻⁶ |

The support's `RefDirection` is (cos 20°, 0, −sin 20°). It points down, so the x
component is negative in the file's own axes.

![The first model: a cantilever whose clamp is turned 20 degrees, with the hand calculation. Picture: Robert.](images/rotated_support_sketch.jpg)

The second (`cantilever_on_rotated_column.ifc`) is a 1.26 m arm on a column that is
turned 20 degrees about its own axis. The clamp at the column's foot is in the column's
axes. The tip has 3 kN sideways and 10 kN down.

| Component in the support's axes | Hand | ISM | Tolerance |
|---|---|---|---|
| Fx, 3 cos 20° | 2.82 kN | 2.819 kN | 10⁻³ |
| Fy, 3 sin 20° | 1.03 kN | 1.026 kN | 10⁻³ |
| Fz | 10 kN | 10.000 kN | 10⁻³ |
| Mx, 10 × 1.26 cos 20° | 11.84 kN·m | 11.840 kN·m | 10⁻³ |
| My, 10 × 1.26 sin 20° | 4.31 kN·m | 4.309 kN·m | 10⁻³ |
| Mz, 3 × 1.26 | 3.78 kN·m | 3.780 kN·m | 10⁻³ |

The plot labels values to three significant figures. In Robert's picture, Mx shows as
11.8 kN·m for that reason. `results.json` has 11 839.8 N·m.

![The second model: an arm on a column turned 20 degrees, loaded at B. Picture: Robert.](images/rotated_column_sketch.jpg)

![ISM's reactions in the column's axes, with Robert's hand calculation beside each. Picture: Robert.](images/rotated_column_reactions.jpg)

### Elastic supports

**Measured**: 2026-12-22, main after 0.3.0, 0.25 m mesh. **Guarded by**:
`TestElasticSupports`. **Reference**: beam theory.

`beam_01` (4 m, 0.3 m square, E = 30 GPa, 20 kN at midspan) with its supports given a
stiffness that is neither zero nor rigid (`aiz.94`). The file is in millimetres, so the
springs are given in N/mm and N·mm/rad and their units are checked as well.

| Case | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|
| A pin and a vertical spring of 10⁶ N/m | settlement, P / 2k | 10.000 mm | 10.002 mm | 0.1% |
| | each reaction | 10 000 N | 10 000 N | 10⁻⁶ |
| A rotational spring of 2 × 10⁷ N·m/rad, a roller | end moment, θ₀ / (L / 3EI + 1/k) | 8525.8 N·m | 8508.7 N·m | 1% |
| | reaction at the spring, P / 2 + M / L | 12 127.2 N | 12 127.2 N | 0.1% |
| | the member's own end moment, against the support's | 8508.7 N·m | 8508.7 N·m | 0.1% |

θ₀ = P L² / 16 EI is the end rotation of the simply supported beam. CalculiX does nothing
with a spring on a rotation of a beam node, so a rotational spring acts through an arm
(see `docs/design/supports.md`).

### Surface supports

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**: `TestSurfaceSupports`.
**Reference**: plate theory, statics.

`slab_01` (5 m × 3 m, 0.2 m thick, E = 210 MPa, ν = 0.2) under 5 kPa, 75 kN in all, held
by an `IfcStructuralSurfaceConnection` over an area, or along its two short edges by line
supports on springs (`aiz.96`):

| Case | Mesh | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|---|
| On elastic ground, 10⁷ N/m³, held in plan | 0.5 m | settlement, q / k | 0.500 mm | 0.505 mm | 2% |
| | | reaction | 75 000 N | 75 000 N | 10⁻⁶ |
| Held rigidly over half its area | 0.4 m | tip of the free half | 194.2 mm | 193.2 mm | 3% |
| | | moment at the support, 75 kN × 1.25 m | 93 750 N·m | 93 750 N·m | 10⁻⁶ |
| Both edges on 10⁶ N/m/m and 2 × 10⁵ N·m/rad/m | 0.25 m | each edge's reaction | 37 500 N | 37 500 N | 10⁻⁴ |
| | | each edge's moment, θ₀ / (L / 2D + 1/k) × 3 m | 24 414 N·m | 24 424 N·m | 1% |

The free half is a 2.5 m cantilever, and its reference is q L⁴ / 8 D, 167.4 mm, plus
M l / D at its root: a face condition holds the translations of the slab's middle surface
only, and inside the held half its normals turn against transverse shear alone, over
l = √(D / κGt). The edge springs are those of a strip free to curl, D = E t³ / 12, with
θ₀ = q L³ / 24 D. The same ground support on a plain `IfcFace` with no surface, as Bonsai
writes it, takes the plane through its corners and gives the same settlement to 10⁻⁹.

### Line supports on springs, against RFEM

**Measured**: 2026-12-22, main after 0.3.0, 1.0 m mesh. **Guarded by**:
`TestRolledLineSupportSprings`, `tests/test_data/inclined_slab_edge_springs.ifc`.
**Reference**: RFEM 6.15, run by Robert on his model from Bonsai (2026-12-04).

A 3 × 5 m slab rising 1.2 m across its 5 m, 250 mm of C25/30, 2 kPa down per true area.
One 3 m edge is held and hinged; the other is rolled about the edge so that its z is the
slab's normal, held along the edge, free across it, and on springs of 5000 kN/m² along z
and 100 000 kN·m/rad/m about the edge, the same support axes in both programs.

| Quantity | RFEM 6.15 | ISM | Tolerance |
|---|---|---|---|
| Spring along the normal | 5.246 kN/m | 5.247 kN/m | 0.5% |
| Spring about the edge | 1.264 kN·m/m | 1.271 kN·m/m | 1.5% |
| Vertical reaction at the held edge | 5.183 kN/m | 5.182 kN/m | 0.5% |
| Largest von Mises stress | 572 kPa | 575 kPa | 1.5% |
| Largest displacement | 1.0 to 1.1 mm | between 1.0 and 1.1 mm | that range |

The edge moment is far below that of a strip clamped at its end: the spring settles, the
slab tilts with it, and the rotational spring sees only what is left of the edge's
rotation. The run gives no warning.

The spring's settlement along the normal is 1.049 mm. That is R / k, 5247 N/m divided
by 5 × 10⁶ N/m², to the third decimal. Robert's hand estimate of the edge moment, for a
strip clamped by the spring, was about 5 kN·m/m. Both programs give about 1.27 kN·m/m,
because the edge turns only 1.3 × 10⁻⁵ rad once the slab tilts with the settlement.

![The slab, its supports and its load. Picture: Robert.](images/inclined_slab_springs_sketch.jpg)

![ISM's reactions along the supports' own axes (left) and RFEM's result (right). Picture: Robert.](images/inclined_slab_springs_reactions.jpg)

### An edge hinged about itself on a sloping slab

**Measured**: 2026-12-22, main after 0.3.0, 0.5 m mesh. **Guarded by**:
`TestEdgeHingedAndHeldInTheOtherRotations`. **Reference**: the same slab pinned.

`slab_01` rising 0.24 in 1 along X, on its two edges along Y, free to turn about the edge
and held about the slab's other two axes, under its weight. In global axes that holds
`rx` and `rz`, neither of them the slab's normal (`438`). It deflects 0.9665 mm against
0.9671 mm pinned (tolerance 0.1%), less than half that clamped, with no moment about the
edges (under 10⁻³ of their vertical reaction).

*Robert's slab against RFEM* (**Measured**: 2026-12-26, main after 0.3.0, 0.25 m mesh.
**Guarded by**: `TestInclinedSlabHingedEdges`, `inclined_slab_hinged_edges.ifc` and
`inclined_slab_rolled_edge.ifc`. **Reference**: RFEM 6.15, run by Robert, 2026-12-03,
and beam theory). This is the slab of
[Line supports on springs](#line-supports-on-springs-against-rfem) without the springs:
3 × 5 m, rising 1.2 m across its 5 m, 250 mm of C25/30, under its weight. Each 3 m edge
is a line support that holds the three translations, is free about the edge, and holds
the other two rotations, in global axes. In the second file, one edge is rolled about
itself so that its z axis is the slab's normal, and it is free to slide in the slab's
plane.

| Case | Beam theory, 5 q L⁴ / 384 EI | RFEM 6.15 | ISM | Tolerance |
|---|---|---|---|---|
| Both edges hinged, held | 1.83 mm | 1.84 mm | 1.837 mm | 1% of RFEM |
| One edge also free to slide in the slab's plane | 1.83 mm | 1.84 mm | 1.837 mm | 1% of RFEM |

With both edges held, each takes 62.72 kN vertically (tolerance 10⁻³) and no moment about
the edge (under 1 N·m). The rolled edge takes only the force along the slab's normal,
60.98 kN. Its reaction along the freed direction is under 1 N (tolerance), and the
other edge takes the 14.23 kN along the slab. Before fix `d2d61f8` (2026-12-02), these
edges were clamped, not hinged (see [What the benchmarks found](#supports-and-reactions)).

### Support displacements

**Measured**: 2026-12-22, main after 0.3.0, 0.25 m mesh. **Guarded by**:
`TestSupportDisplacements`. **Reference**: Timoshenko's beam, whose shear deformation
takes 0.05 to 0.3% off what bending alone gives.

The 0.1 m square bar (E = 210 GPa, ν = 0.3), a support moved by an
`IfcStructuralLoadSingleDisplacement` (`aiz.58`):

| Case | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|
| Two 4 m spans, the middle support settled 10 mm | reaction at the middle | −1639.83 N | −1639.84 N | 0.1% |
| | reaction at each end | 819.91 N | 819.92 N | 0.1% |
| | largest displacement | 10 mm | 10 mm | 10⁻⁶ |
| The same, 10 kN at the middle of a span, in a second case | reaction at the middle, 11 P / 16 | 6875 N | 6874.1 N | 0.3% |
| A 4 m fixed beam, one end turned 0.001 rad | moment at the turned end, ≈ 4 EI θ / L | 1747.45 N·m | 1747.50 N·m | 0.1% |
| | moment at the other end, ≈ 2 EI θ / L | 872.45 N·m | 872.51 N·m | 0.1% |
| | shear, ≈ 6 EI θ / L² | 654.97 N | 654.98 N | 0.1% |

The settlement is not in the second case, though a `*BOUNDARY` value stays in force in
later steps until it is written again, and a combination of 1.5 times the first case and
the second is their sum to 10⁻⁶. The support moments of the turned beam agree with its
section moments to 1%, the reactions balance one another, and `applied_load_N` is zero.
Moving a support along a direction it leaves free is refused, as is a support displacement
in a buckling analysis.

*A HEB 160 settled at its middle support* (**Measured**: 2026-12-26, main after 0.3.0,
0.25 m mesh. **Guarded by**: `TestTwoSpanBeamSettlement`,
`two_span_beam_settlement.ifc`. **Reference**: Robert's hand calculation and his
Timoshenko finite elements, 2026-11-13). Two spans of 4 m, HEB 160, E = 210 GPa,
I = 2490 cm⁴. The middle support settles 10 mm. Bonsai wrote the
`IfcStructuralLoadSingleDisplacement`, and Robert added its action and relations by
hand.

| Quantity | Euler-Bernoulli (hand) | Timoshenko | ISM | Tolerance |
|---|---|---|---|---|
| Moment over the middle support, 3 EI δ / L² | −9.80 kN·m | −9.71 kN·m | −9.712 kN·m | 0.1% |
| Reaction at the middle | −4.90 kN | −4.856 kN | −4.856 kN | 0.1% |
| Reaction at each end | 2.45 kN | 2.428 kN | 2.428 kN | 0.1% |
| Displacement of the middle support | 10 mm | 10 mm | 10.000 mm | 10⁻⁶ |

The Timoshenko moment is 3 EI δ / L² divided by (1 + 3 EI / G A_s L²), with the web as
the shear area. That gives 9712.0 N·m, and ISM gives 9712.2 N·m. Robert's own
Timoshenko finite elements gave the same three figures. The hand calculation is about
1% higher because it leaves out shear deformation. For a stocky HEB 160 on 4 m spans
(h / L = 1/25), that is the expected size.

![ISM's bending moment under the settlement. Picture: Robert.](images/settlement_two_span_moment.jpg)

![Robert's Euler-Bernoulli hand calculation. Picture: Robert.](images/settlement_two_span_hand.jpg)

### Member releases at supports, supports out of reach, tied nodes

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**:
`TestMemberSlidingAtASupport`, `TestSupportShortOfItsMember`,
`TestNodesTiedToSupports`. **Reference**: statics.

- *A member sliding at a support* (`xo3`): a 4 m bar clamped at both ends, released along
  itself at one, 1 kN along it and 2 kN across at midspan. The other end takes the whole
  1000 N of thrust (0.1%) and the released end under 1 N; each takes 1000 N across (0.1%),
  and forces and moments balance to 1 N and 1 N·m.
- *A support its member stops short of* (`my7`), joined to it by a stated offset: the
  cantilever deflects 0.1367 mm, as the same member clamped at its end does, to 10⁻⁶, and
  the clamp's moment is 1.75 m times the weight (26.78 N·m) to 10⁻⁶ on CalculiX 2.23. A
  gap in a plain relation is refused.
- *Nodes tied to support nodes* (`uda`): a wall hinged along an edge that no support
  holds, its foot ending at corners other walls' supports hold
  (`hinged_wall_without_footing.ifc`), balances in force and moment to 10⁻⁶ at a 0.5 and
  0.25 m mesh of S6 and 0.5 m of S3, with no `W-RES-001`. A ball joint leaning on a node that a support of another beam holds takes
  500 and 1000 N to the right supports (0.1%).

---

## Joints

How members are joined, and what happens where the file leaves a member free to move.
The models are 0.1 m square bars built with `tests.helpers.plane_model`, at a 0.25 m
mesh, unless an entry says otherwise. See `docs/design/connections.md`.

### Members free to spin

**Measured**: 2026-10-12 to 18, before 0.1.0. **Guarded by**:
`TestStraightRunFreeToSpin`, `TestInclinedBeamFreeToSpin`,
`TestBeamTurningWithAnArmAcross`, `TestBeamOnTwoDimensionalSupports`. **Reference**:
beam theory, and statics.

A member on supports that hold translations only can turn about its own axis; the solver
does not object, and returns an arbitrary rotation. Members in line are taken as one run,
held when any of them is, and otherwise held in torsion at one support. A count of what
is left free with every member and joint a rigid body (`analysis/spinning.py`) finds the
rest, and the analysis says what it held.

*A straight run* (`aiz.72`): a 4 m beam of two members, 10 kN down and 5 kN across at the
joint, so that it is not a plane structure.

| Case | Quantity | Beam theory | ISM |
|---|---|---|---|
| Supports at the ends | deflection down | 7.634 mm | 7.638 mm |
| | deflection across | 3.817 mm | 3.820 mm |
| Supports at joints inside the run, 1 m overhanging each | deflection down | 7.634 mm | 7.638 mm |
| | deflection across | 3.817 mm | 3.820 mm |

In the second case the hold is on a node where two members meet. It restrains their
torsion only, and the result does not move.

*A member along a skew axis* (`aiz.74`): a 5 m rafter rising 3 in 4, two members, 10 kN
down and 5 kN across its plane at the joint. No rotation of a node is about its axis, so
the support at its foot is given that rotation to hold, with a stiff arm as for a skew
support:

| Quantity | Beam theory | ISM |
|---|---|---|
| Deflection down | 9.536 mm | 9.542 mm |
| Deflection along X | 7.152 mm | 7.167 mm |
| Deflection across the plane | 7.450 mm | 7.453 mm |
| Moments about the two section axes | 10 000 and 6250 N·m | 9999.9 and 6250.0 N·m |
| Torsion | 0 | 0.0 N·m |

The reactions add up to the loads to six figures, with 5030 and 4970 N of the 10 kN on
the two supports. It passes on CalculiX 2.21 as well: no rotation is restrained by
`*BOUNDARY`.

*A member across that swings with the run* (`aiz.79`): a 4 m beam along X on supports
that hold translations only, and a 3 m arm out along Y from one end, rigidly joined, with
1 kN down at its tip. The arm has no support and swings with the beam about the line of
the two supports, so the far support is given the rotation to hold, and the beam carries
the arm's moment in torsion:

| Quantity | By hand | ISM |
|---|---|---|
| Deflection at the tip | 36.85 mm | 36.80 mm |
| Torsion of the beam | 3000 N·m | 2999.98 N·m |
| Vertical reactions | 0 and 1000 N | 0.0 and 1000.0 N |
| Moment at the far support | 3000 N·m | 3000.0 N·m |

By hand: the twist of the beam times 3 m, with the torsion constant 0.1406 a⁴ of a square,
and the arm's bending and shear as a cantilever. A member tied to a surface, which the
count does not model, is taken as held, so the count can miss a mechanism through a slab
but never invents one.

### A beam ending on the span of another

**Measured**: 2026-10-12 and 18, before 0.1.0. **Guarded by**:
`TestBeamEndingOnTheSpanOfAnother`, `TestPlaneFrameJoinedByTheMesh`. **Reference**: the
same structure with the joints stated in the file, and statics.

A 3 m beam between the middles of two 4 m girders fixed at their ends, 10 kN at its
middle. The file gives each end of the beam a connection of its own that joins nothing
else, which is how `building_02` describes its secondary beams. Curves that touch are
meshed with one node, so the beam is joined to the girders rigidly (`aiz.80`):

| Quantity | Joined by the mesh | Girders in two members, joints in the file |
|---|---|---|
| Deflection | 2.9607 mm | 2.9607 mm |
| Torsion in each half of a girder | 929.3 N·m | 929.3 N·m |
| Moment in the middle of the beam | 5641.4 N·m | 5641.4 N·m |

P L / 4 is 7500 N·m, and 7500 less twice 929.3 is 5641.4: the moment at each end of the
beam is the torsion of the two halves of the girder. One warning gives the number of such
places: `building_02` has 334 (263 of a beam on a beam, 71 of a column ending on a beam;
every one a member ending on the span of another at right angles), `building_01` two.

Two columns 4 m high on fixed feet, a beam framing into their spans at 3 m with
connections that join nothing else, 10 kN in its middle (`aiz.81`): the frame stands up
out of its plane and is not held, and its deflection is 3.4883 mm either way, the same as
with the columns split at the beam and joined to it in the file.

### A beam continuous over a pinned support

**Measured**: 2026-10-12, before 0.1.0. **Guarded by**:
`TestBeamContinuousOverASupport`. **Reference**: statics of a two-span beam.

Two 4 m spans, four members, three supports that hold no rotation, 10 kN in the middle of
each span (`aiz.78`). A support with a free rotation is not a hinge between the members
that meet at it:

| Quantity | Statics | ISM |
|---|---|---|
| Moment over the middle support | 3 P L / 16 = 7500 N·m | 7496 N·m |
| Moment under the loads | 5 P L / 32 = 6250 N·m | 6252 N·m |
| Reaction at an end | 5 P / 16 = 3125 N | 3126 N |
| Largest deflection | | 3.42 mm |

### Plane trusses and frames

**Measured**: 2026-10-12, before 0.1.0. **Guarded by**: `TestPlaneTruss`,
`TestPlaneFrame`, `TestSkewPlaneStructure`, `TestBeamOnTwoDimensionalSupports`. **Reference**: method of joints and virtual
work; stiffness method by hand.

A structure drawn in one plane and loaded in it is usually supported as its textbook
picture is: in the plane, with pinned joints. In three dimensions nothing holds it across
the plane, and every pinned bar can spin about its own axis. `analysis/plane_structure.py`
recognises a plane structure (curve members only, every load and gravity acting in its
plane, sections with their axes in and across it) and counts the movements out of the
plane that nothing restrains. If there are any, every node is held across the plane, and
each member or straight run that can still spin is held at one end, where it is pinned
if it can be. One warning says so. A plane structure that stands up on its own is left as
it is, and so is any model in a buckling analysis. A plane parallel to no two global axes
is held by equations (`94g.9`, `TestSkewPlaneStructure`): the truss and the portal below
turned 30 degrees about Z give their answers turned.

*Truss*: two 4 m panels 3 m high, 10 kN at the middle of the bottom chord, 0.05 m square
bars, pinned at both ends, 0.5 m mesh. Identical results with supports in X and Z only and
with supports that also hold Y.

| Quantity | Method of joints / virtual work | ISM | Difference |
|---|---|---|---|
| Bottom chord | +3 333.3 N | +3 333.2 N | 0.004% |
| Diagonals at the supports | −6 009.3 N | −6 009.3 and −6 009.1 N | 0.003% |
| Diagonals at the load | +6 009.3 N | +6 009.1 N | 0.003% |
| Top chord | −6 666.7 N | −6 666.4 N | 0.004% |
| Bending moment in any bar | 0 | under 1 N·m | |
| Deflection under the load | 0.149 99 mm | 0.150 80 mm | 0.5% |
| Displacement across the plane | 0 | 0.000 15 mm | |
| Reaction at each support | 5 000 N | 5 000.0 N | under 0.0001% |

The 0.5% is the bars turning: displacements are read on their faces (1.7% with 0.1 m
bars).

*Portal*: 3 m high, 4 m wide, 0.1 m square, 10 kN sideways at the top of one column,
0.25 m mesh.

| Case | Quantity | By hand | ISM | Difference |
|---|---|---|---|---|
| Feet pinned | Moment at each corner (P h/2) | 15 000 N·m | 15 000.8 and 14 999.0 N·m | 0.005% |
| Feet pinned | Sway | 42.86 mm | 42.63 mm | −0.5% |
| Feet fixed in the plane only | Moment at the feet | 8 863.6 N·m | 8 855.6 and 8 848.4 N·m | −0.1%, −0.2% |
| Feet fixed in the plane only | Moment at the corners | 6 136.4 N·m | 6 149.4 and 6 146.4 N·m | +0.2% |
| Feet fixed in the plane only | Sway | 9.935 mm | 9.904 mm | −0.3% |
| Feet fixed in the plane only | Reaction moment at each foot | 8 863.6 N·m | 8 855.6 and 8 848.4 N·m | −0.1%, −0.2% |

The portal held in its plane gives the figures of the same portal with feet fixed in all
six directions, which needs no holding and gets none, to five figures in sway and four in
every section force: the restraints added do nothing in the plane.

*Turned off the global axes* (**Measured**: 2026-12-22, main after 0.3.0): the truss and
the portal with fixed feet, turned 30 degrees about Z, give their answers turned. The
truss's bar forces are those of the method of joints to 0.02% (tolerance 0.1%), its
deflection 0.1507 mm against 0.1500 mm (tolerance 1%), its movements in its plane those of
the truss drawn in X-Z, turned, to 0.09% (tolerance 0.1%), and each support takes
5000 N. The portal's moments are 8870.3 and 8863.1 N·m at the feet and 6134.7 N·m at the
corner against 8863.6 and 6136.4 N·m (tolerance 1%), with no bending out of its plane;
its sway is 1.5% over the hand figure along both global axes (tolerance 3%), and the
reactions add up to the 10 kN load to 10⁻⁵.

*A beam on two supports that hold X and Z only* (`TestBeamOnTwoDimensionalSupports`,
**Measured**: 2026-12-22, main after 0.3.0): 4 m of the 0.1 m bar as two members, 10 kN at
midspan, free to slide and swing across its plane and to turn about its axis. It deflects
7.634 mm against Timoshenko's 7.634 mm, and its largest moment is 9999.9 N·m against
P L / 4 (tolerance 1% each), with under 0.1% of the deflection across the plane.

### Releases, semi-rigid and eccentric joints

**Measured**: 2026-12-22, main after 0.3.0, default mesh. **Guarded by**:
`TestGerberBeam`, `TestSemiRigidJoint`, `TestJointOfReleasedMembers`,
`TestEccentricityStatedOnly`, `TestGapsWithNoOffsetStated`. **Reference**: statics,
Timoshenko's beam, the same model drawn another way.

*A Gerber beam* (`tests/test_data/gerber_two_span_beam.ifc`, drawn in Bonsai and given by
Robert on 2026-11-11): HEB 160, pinned at A (0), a moment release at H (3.2 m), rollers
at B (4 m) and C (8 m), 25 kN/m on B-C only.

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| Reactions at A, B, C | 0, 50 000, 50 000 N | 0.000, 50 000, 50 000 N | 1 N |
| Rotation at B, w L³ / 24 EI | 0.012 749 rad | 0.012 749 rad | 0.1% |
| Rise of H, θ_B × 0.8 m (Robert's check) | 10.20 mm | 10.20 mm | 0.1% |
| Shear and moment in the overhang H-B | 0 | under 1 N, 1 N·m | |

The overhang turns with B-C by 1/78 without distorting (under 0.1 mm), and the run gives
neither `W-RES-001` nor `W-CHK-001`.

![The Gerber beam in ISM: bending moment, loads and reactions. The overhang H-B carries no moment.](images/gerber_two_span_beam_moments.jpg)

*A semi-rigid joint* (`3ic`): a cantilever a-b-c of the 0.1 m bar (E = 210 GPa,
ν = 0.3), clamped at a, b at 1 m, 1 kN at c (3 m); b-c is held at b by a rotational spring
of 10⁶ N·m/rad in the `AppliedCondition` of its relation, a-b rigidly. The spring adds
P (c − b)² / k to Timoshenko's tip deflection:

| Case | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|
| Spring about the axis the load bends | tip | 9.1473 mm | 9.1472 mm | 0.1% |
| (the other rotations rigid, torsion free, or only the spring held) | turn of b-c against a-b, P (c − b) / k | 2.000 mrad | 2.000 mrad | 0.1% |
| | the joint's rotation, a-b's end | 1.4286 mrad | 1.4286 mrad | 10⁻⁶ |
| Spring about the other axis | tip, as a rigid joint | 5.1473 mm | 5.1472 mm | 0.1% |
| Spring out of the plane, load out of the plane | tip | 9.1473 mm | 9.1473 mm | 0.1% |

Forces and moments balance to 10⁻³ N and N·m. A joint at which no member is held rigidly
is refused (`E-JNT-008`).

*Every member at a joint released* (`sck`): a-b-c clamped at a and pinned at c, a-b
released at b about one bending axis and b-c about the other, 1 kN at b. That is a hinge:
a-b is a 1 m cantilever under the whole load, 0.19192 mm against 0.19196 mm (tolerance
0.1%), the pin at c takes under 10⁻³ of it, and no `W-JNT-007` says a-b is a pin. Three
members released with none to anchor the joint are refused (`E-JNT-009`).

*Eccentric joints* (`IfcRelConnectsWithEccentricity`): `structure_01`'s columns stop
0.15 m short of the slab, as its relations state. Drawn up to the slab, with the offset
only in the relation (as RFEM exports it, measured from the joint, 2.85 m along the column
as IFC measures it), every member's largest displacement is that of the file as shipped
to 10⁻⁶ (0.0796, 0.0822, 0.0922 and 0.4332 mm). The same 0.15 m gap with a plain
`IfcRelConnectsStructuralMember` is refused (`E-JNT-010`, naming the member ends), as
ifc2ca refuses it (IfcOpenShell#10546). `grid_of_beams` (secondary beams released in
bending 0.15 m off the main beams' axes) and `building_02` (117 eccentric joints) are
under [Whole models](#whole-models).

---

## Shells

Slabs and walls are meshed with six-node S6 triangles by default, which CalculiX expands
into fifteen-node wedges. Linear S3 shells (`--element-order 1`) become six-node wedges,
far too stiff in bending, as the first table shows.

### Plate bending

**Measured**: 2026-11-27, 0.3.0. **Guarded by**: `TestSimplySupportedPlateSelfWeight`.
**Reference**: Navier's double sine series for the centre deflection plus the Mindlin
shear term (moment sum over κGt).

`slab_01.ifc` (5 m × 3 m, 0.2 m thick, E = 210 MPa, ν = 0.2) with line supports added in
memory along all four edges, each restraining translation only, under self-weight:
0.0747 mm by the reference.

| Mesh | S6 (default) | Error | S3 (`--element-order 1`) | Error |
|------|--------------|-------|--------------------------|-------|
| 1.0 m | 0.0749 mm | +0.4% | 0.0337 mm | −55% |
| 0.5 m | 0.0766 mm | +2.6% | 0.0434 mm | −42% |
| 0.25 m | 0.0771 mm | +3.3% | 0.0604 mm | −19% |

**Tolerance**: 5% at 0.5 m; the 0.25 m result must be within 2% of the 0.5 m one, and
each refinement must change the answer less than the one before. The S6 result settles
about 3% above thin-plate theory, as expected of a solid model whose supported edges are
held at mid-surface only.

The same plate under an `IfcStructuralPlanarAction` of 2.5 kPa along global −Z, in a load
case of its own, gives 0.01250 mm at a 0.5 m mesh against 0.01220 mm (+2.4%, tolerance
5%), and a reaction of 37.50 kN, the whole load. Given along global X instead, the same
load does not bend the plate.

### Slabs on beams, and columns under a slab

**Measured**: 2026-10-11, before 0.1.0 (columns); 2026-11-27, 0.3.0 (slab on beams).
**Guarded by**: `TestSlabBearingOnBeams`, `TestColumnsMeetingASlabWithNoConnection`,
`TestSlabJoinedToBeamsAlongALine`. **Reference**: statics, beam theory.

A curve member lying in a surface member is tied to it in translation along its length,
and the analysis says so in a warning; `--strict-connections` leaves the ties out. The
tie is a hinge line: it carries no moment about the beam, and beam and slab axes are at
the level the IFC gives them, so there is no composite action. The slab on two
cantilever beams is under [Beams and sections](#orientation-and-sections-cantilevers-and-fixed-fixed-beams);
`building_02`, where it decides the answer, under [Whole models](#whole-models).

*Columns meeting a slab with no connection*: the plate above with its supports removed
and four 0.3 m square columns, fixed at their bases, standing under its quarter points.
The file has no connection between slab and columns, and with `--strict-connections` the
run reports a displacement of 5 × 10⁵ km and a probable mechanism. By default each column
is pinned to the slab where it meets it, and carries a quarter of the slab plus its own
weight: 78.05 N at the base against 78.05 N by statics. With the columns continued 1 m
above the slab, 84.93 N against 84.93 N.

*A slab joined to beams by line connections of the file* (`aiz.51`, **Measured**:
2026-12-22, main after 0.3.0, 0.25 m mesh): a 4 m × 3 m slab, 0.2 m thick, E = 30 GPa,
ν = 0, under 5 kPa, between two 0.3 × 0.5 m beams along its long sides. The beams are far
stiffer, so the slab spans 3 m between them as a strip whose edges do not move: clamped
if the joints are rigid, hinged if they release rotation about the line, plus the Mindlin
shear q B² / 8κGt.

| Case | Reference | ISM | Tolerance |
|---|---|---|---|
| Rigid joints | 0.05498 mm | 0.05471 mm | 1% |
| Released about the line | 0.2659 mm | 0.2655 mm | 1% |
| Released, the beams' supports at the slab's corners | 0.2659 mm | 0.2655 mm | 1% |
| Rigid, beams 0.4 m below the slab (links) | 0.05498 mm | 0.05471 mm | 1% |
| Released, beams 0.4 m below | 0.2659 mm | 0.2655 mm | 1% |

The supports carry the whole 60 kN (10⁻⁵), and each beam is reported tied to the slab. A
line connection joining two beams is refused.

### Shear walls

**Measured**: 2026-12-22, main after 0.3.0, 0.25 m mesh. **Guarded by**: `TestShearWall`,
`TestShearWallOfPlywood`. **Reference**: Timoshenko's deep cantilever,
w H⁴ / 8EI + w H² / 2κGA, and statics.

A wall 5 m high, 3 m wide and 0.2 m thick (E = 210 MPa, ν = 0.2) on a line support at its
foot, held there in translation only, pushed in its plane by 15 kN spread over its
height. It is recognised as a plane structure and held across its plane (`94g.9`).

| Case | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|
| Isotropic | top | 3.337 mm | 3.312 mm | 3% |
| | shear and moment at the foot | 15 000 N, 37 500 N·m | 15 000 N, 37 500 N·m | 10⁻⁵ |
| Turned 30 degrees about Z | displacements, against the wall in X-Z turned | 3.459, 2.868, 1.656 mm | 3.459, 2.868, 1.656 mm | 0.1% |
| Shear modulus E / 16, as plywood (`v0u`) | top | 8.194 mm | 7.945 mm | 5% |
| | its grain turned 90 degrees in the plane | 7.945 mm | 7.945 mm | 10⁻⁶ |

The foot, held across its whole width as no beam is, stops the wall shearing near it over
a length that grows with E / G, which is why the plywood wall is 3% stiffer than
Timoshenko's: 0.8% at E / 2.4 and 5.3% at E / 40, at a 0.5, 0.25 and 0.125 m mesh alike.
With the isotropic shear modulus it would be 59% stiffer. A material whose shear modulus
is not that of its Young's modulus and Poisson's ratio gives one warning (`W-MAT-004`).

### Openings

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**: `TestSlabWithAnOpening`.
**Reference**: statics, the same plate drawn another way.

`slab_01` clamped along both short edges with a 1 m square hole (`2uq`), under 5 kPa:

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| Reaction to the area load, 14 m² | 70 000 N | 70 000 N | 10⁻⁶ |
| Weight against the slab with no hole | 14 / 15 = 0.93333 | 0.93333 | 10⁻⁶ |
| The same, with a landing lying on the slab and a panel filling the hole | 70 000 N | 70 000 N | 10⁻⁶ |
| Largest deflection, against the slab drawn as four pieces round the hole, 0.25 m mesh | 0.12903 mm | 0.12894 mm | 0.1% |

There is no closed form for a plate with a hole; the four pieces are the same plate drawn
another way.

### Forces and moments per unit width

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**: `TestSurfaceFields`.
**Reference**: a strip with fixed ends, statics.

`slab_01` clamped along its two edges 5 m apart and free along the others, under its
weight, at a 0.25 m mesh (`94g.13.5`). Its middle is close to a strip with fixed ends, and the moments do
not depend on the plate's stiffness:

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| Moment at the clamps, at each node within 0.4 m of mid-width, q L² / 12 | 31.88 kN·m/m | 31.38 to 31.93 kN·m/m | 2% |
| Moment at midspan, the same nodes, q L² / 24 | −15.94 kN·m/m | −15.43 to −15.61 kN·m/m | 4% |
| Shear along each clamped edge, added up | 114.78 kN | 114.47 and 114.30 kN | 3% |
| Moment along a clamped edge, added up | 95.65 kN·m | 95.82 kN·m | 1% |
| Mean mid-width moment at each clamp over q L² / 12, a 1 m mesh made 0.25 m along the clamps (`3if`) | 1 | 0.993 | 1% |
| `structure_01`'s wall: membrane force along its foot, added up, against the support's reaction | 406.75 kN | 405.38 kN | 1% |
| the same, across | 2.227 kN | 2.244 kN | 2% |

The free edges of a plate take some of the midspan moment. Locally refined, the 1 m mesh
gives the clamp moment the 0.25 m mesh does (0.994) with 567 points instead of 1357; at a
uniform 1 m it is 0.910, at 0.5 m 0.985. Walls in bending are checked through
`structure_01` under [Whole models](#whole-models).

---

## Loads

Distributed loads are written as work-equivalent nodal forces in their own direction.
`results.json` compares each load case's whole load, worked out from the file apart from
the load writer, with what the solver was given (`load_conversion`, `W-LOD-014`).

### Loads along a member

**Measured**: 2026-10-13 and 14, before 0.1.0, 0.25 m mesh. **Guarded by**:
`TestPortalAgainstTheResultsInItsFile`, `TestLoadThatVariesAlongABeam`. **Reference**:
beam theory; for `portal_01`, the results the file holds and a plane frame by the
stiffness method.

An `IfcStructuralCurveAction` gives its load as values with their locations along the
member, linear between them; the first and last locations are where it starts and ends
(`aiz.58`). Each element takes the work-equivalent nodal forces of the part of the load on
it, integrated exactly, and the mesh has a node wherever a load starts, ends or changes
slope.

`portal_01.ifc` has 100 lbf/in from 96 to 192 in along its 192 in beam, and holds the
results of the program that wrote it:

| `portal_01` | In the file | Plane frame, shear area of the web | ISM |
|---|---|---|---|
| Vertical reaction, left and right | 10 135.4 and 32 567.5 N | 10 137.4 and 32 565.5 N | 10 137.5 and 32 565.4 N |
| Thrust | 6328.4 N | 6166.9 N | 6205.5 N |
| Moment at the left and right foot | 7535.5 and 4900.8 N·m | 7175.0 and 4549.6 N·m | 7236.2 and 4611.4 N·m |

The vertical reactions are the file's to 0.02%. The thrust is 1.9% below the file's and
the moments 4 and 6%: that is the shear area. A plane frame by the stiffness method with
shear deformation, worked out for this comparison, gives the file's thrust for a shear
area of 0.79 of the section (6330 N at 7.0 in² of 8.84) and 6472 N with no shear
deformation at all; with the area of the web, which is what this library takes for an I
section, it gives 6166.9 N, and the result is 0.6% above that, falling as the mesh is
refined (6240, 6206 and 6188 N at 0.5, 0.25 and 0.125 m).

| 4 m beam, 0.1 m square, simply supported, 0.25 m mesh | Beam theory | ISM |
|---|---|---|
| Load rising from 0 to 3 kN/m: reactions, w L / 6 and w L / 3 | 2000 and 4000 N | to 0.01% |
| The same: largest moment, w L² / (9 √3) | 3079.2 N·m | within 1% |
| The same: deflection, 0.006522 w L⁴ / E I and shear | 2.867 mm | within 1% |
| 3 kN/m from 1.9 to 3.9 m: reactions | 1650 and 4350 N | to 0.01% |
| The same: largest moment and shear | 3588.75 N·m and 4350 N | within 1% |
| 3 kN/m of plan on a rafter rising 3 in 4 (`PROJECTED_LENGTH`): total | 12 000 N | to 0.001% |
| Sine half wave (`SINUS`), 3 kN/m at midspan: reactions, w L / π | 3819.7 N each | to 0.00001% |
| The same: moment at midspan, w L² / π² | 4863.4 N·m | 4878.9 N·m |
| The same: deflection, w L⁴ / π⁴ E I and shear | 4.513 mm | 4.515 mm |
| Parabolic half wave (`PARABOLA`), 3 kN/m at midspan: reactions, w L / 3 | 4000 N each | to 0.00002% |
| The same: moment at midspan, 5 w L² / 48 | 5000 N·m | 5015.5 N·m |
| The same: deflection, 61 w L⁴ / 5760 E I and shear | 4.655 mm | 4.657 mm |
| Point forces (`DISCRETE`), 3 kN at 1.3 m and 6 kN at 2.9 m: reactions | 3675 and 5325 N | 3675.0 and 5325.0 N |
| The same: largest moment, under the second force | 5857.5 N·m | 5857.5 N·m |
| 3 kN along a rafter rising 3 in 4, in the rafter's axes (`LOCAL_COORDS`): reactions | 2400 and 1800 N | to 0.001% |

A half wave is integrated over each element with a five-point Gauss rule (exact for the
parabola; a sine wave over a single element is right to seven figures). The forces of a
`DISCRETE` action become point loads at their locations, each with a mesh node of its
own. A warping moment (`IfcStructuralLoadSingleForceWarping`) is an error.

The shear diagram has a step only where a point load is: each element's jumps are found
from the element by itself (`aiz.84`). Largest difference from the closed form anywhere
along the diagram, as a share of the largest shear:

| Load | 0.25 m mesh | 0.5 m | 1 m |
|---|---|---|---|
| Uniform | 0.00% | 0.00% | 0.00% |
| On part of the beam, 1.9 to 3.9 m | 0.00% | 0.00% | 0.00% |
| Triangular | 0.05% | 0.20% | 0.78% |
| Sine half wave | 0.16% | 0.63% | 2.36% |
| Parabolic half wave | 0.19% | 0.69% | 2.35% |

None has a step in its shear on any of the meshes. The solver's shear is a straight line along
each element, and where the load varies within one it is out at the ends, which are put
right by the loads on the element's nodes (`94g.56`, measured 2026-12-30): at the supports
the shear is the reaction to 0.004% on every mesh, and the largest shear under the sine
wave is 3819.6 N for 3819.7 with four elements, where it was 4004.0. What is left is at the
middles of the elements. The test checks the four diagrams at 0.5%, and that no distance is
listed twice. A cross-section with a
jump is told from the others by being off the line that most of the seven around it are
on; where no line has more than half of them the solver's values are left as they are.

### Applied moments

**Measured**: 2026-10-12, before 0.1.0, 0.25 m mesh. **Guarded by**:
`TestAppliedMoments`. **Reference**: beam theory and statics.

A moment is written on the rotations of the node it acts at, which CalculiX turns into a
knot (`aiz.58`). A 4 m beam, 0.1 m square:

| Case | Beam theory | ISM |
|---|---|---|
| 1000 N·m at the tip of a cantilever: moment along it, and at the support | 1000 N·m | 1000.0 and 999.99 N·m |
| The same: tip deflection, M L² / 2 E I | 4.571 mm | 4.549 mm |
| 1000 N·m of torque at the tip: torque along it, and at the support | 1000 N·m | 1000.0 and 999.99 N·m |
| 1000 N·m in the middle of a simply supported beam: reactions, M / L | ∓250 N | to 0.01% |
| The same: moment either side, M / 2 | ±500 N·m | ±500.0 N·m |
| The same: deflection, M L² / (72 √3 E I) | 0.07331 mm | 0.07322 mm |
| 1000 N·m 1.5 m along one member: moment before and after it | 375 and −625 N·m | to 0.1% |
| With 1 kN/m on the first half and 4 kN at midspan: reactions | 3250 and 2750 N | to 0.01% |
| The same: moment just before and just after midspan | 4500 and 5500 N·m | 4497.4 and 5500.0 N·m |
| 500 N·m/m of torque along a cantilever: at the root, and at the support | 2000 N·m | 2000.0 and 1999.99 N·m |
| 500 N·m/m about Y along a simply supported beam: reactions and shear | 500 N | to 0.01% and within 1% |
| 1 kN at the tip, 500 and 300 N·m at the clamped root: support moments | 4500 and 300 N·m | within 1%, and 300.0 N·m |

The solver's stress at a cross-section two elements share is the mean of the two. A
bending moment changes by its shear per metre, so a change the shear does not account
for is put back as a jump, half on each side; the same at the joint of two members in
line; and the envelope is taken from the diagrams. A couple per length along a beam is
applied as moments at the nodes. A load case of moments alone applies no force, and the
check of the reactions against the load needs a millinewton of imbalance to warn.

### Self-weight of a load case

**Measured**: 2026-10-12, before 0.1.0, 0.05 m mesh. **Guarded by**:
`TestSelfWeightOfALoadCase`. **Reference**: beam theory.

`IfcStructuralLoadCase.SelfWeightCoefficients` gives the shares of the members' weight a
load case includes along global x, y and z; the step of a case has the members' weight,
scaled and turned by its coefficients, with the case's other loads. Standard gravity is
taken as 9.81 m/s²; IFC does not give it. `beam_01` with its point load removed, so that
`Dead` is its weight alone, w = 2500 × 0.09 × 9.81 = 2207.25 N/m over 4 m:

| Coefficients | Quantity | By hand | ISM | Error |
|---|---|---|---|---|
| (0, 0, −1) | Vertical reaction, w L | 8 829.0 N | 8 829.0 N | 0.0% |
| (0, 0, −1) | End shear, w L / 2 | 4 414.5 N | 4 414.3 N | < 0.1% |
| (0, 0, −1) | End moment, w L² / 12 | 2 943.0 N·m | 2 943.0 N·m | < 0.1% |
| (0, 0, −1) | Midspan deflection, bending and shear | 0.0774 mm | 0.0774 mm | < 0.1% |
| (0, 0, −0.4) | Vertical reaction | 3 531.6 N | 3 531.6 N | 0.0% |
| (0, 0, −0.4) | Midspan deflection, 0.4 of ISM's 0.07738 mm | 0.03095 mm | 0.03095 mm | 0.0% |
| (0, −1, 0) | Reaction along Y, none along Z | 8 829.0 N | 8 829.0 N | 0.0% |
| (0, −1, 0) | End moment, sideways bending | 2 943.0 N·m | 2 944.8 N·m | 0.1% |

Run with `--gravity` as well, the same file gives `Dead` and `Gravity` with the same
reaction and deflection to nine figures, and a warning that the weight is there twice.
`beam_01` as shipped (20 kN and its weight) gives 28 829.0 N and, for its combination
`DCon1` = 1.5 `Dead`, 43 243.5 N = 1.5 × 28 829.0. A material with no density in a case
that includes self-weight is refused.

### Temperature loads

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**: `TestTemperatureLoads`.
**Reference**: beam and plate theory.

`IfcStructuralLoadTemperature` (`aiz.98`) on a 4 m bar 0.1 m wide and 0.2 m deep,
E = 210 GPa, α = 1.2 × 10⁻⁵ /K, at a 0.25 m mesh, and on `slab_01` at 0.5 m:

| Case | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|
| Free bar, +30 K | elongation, α ΔT L | 1.440 mm | 1.440 mm | 10⁻⁶ |
| Bar clamped at both ends, +30 K | axial force, −E A α ΔT | −1512.0 kN | −1511.9 kN | 10⁻⁴ |
| | reaction at each end | 1512.0 kN | 1512.0 kN | 10⁻⁴ |
| Cantilever, 20 K across its 0.1 m width | tip, α ΔT L² / 2h | 19.2 mm | 19.2 mm | 0.1% |
| Cantilever, 20 K across its 0.2 m depth | tip | 9.6 mm | 9.6 mm | 0.1% |
| Fixed beam, 20 K across 0.1 m | moment all along, E I α ΔT / h | 4200 N·m | 4200.0 N·m | 0.1% |
| Simply supported, 20 K across the plane it is held in | out of that plane, α ΔT L² / 8h | 2.400 mm | 2.400 mm | 0.2% |
| Half heated 30 K, half cold, between clamps | axial force, E A α ΔT / 2 | 756 kN | 756 kN | 10⁻⁴ |
| `slab_01` on three corners, 20 K across its thickness | every node on the sphere of curvature α ΔT / t | up to 5.08 mm | within 1.3 µm | 10 µm |
| `slab_01`, free, +30 K | in-plane displacement, α ΔT x | | | 10⁻³ of α ΔT L |

The free bar and the slab are unstressed. Turning the slab's face over changes nothing:
`DeltaTZ` is along the normal of the face's plane. A temperature stays in force until it
is written again, and a second case does not see the first's. A member with no expansion
coefficient, and a temperature load in a buckling analysis, are refused.

*A HEB 160 between clamps, warmer on top* (**Measured**: 2026-12-26, main after 0.3.0,
0.25 m mesh. **Guarded by**: `TestFixedBeamTemperatureGradient`,
`fixed_beam_temperature_gradient.ifc`. **Reference**: Robert's hand calculation,
2026-11-12). A 5 m HEB 160, clamped at both ends, E = 210 GPa, α = 1.2 × 10⁻⁵ /K. The top
fibre is 25 K warmer and the bottom fibre 5 K warmer: a constant part of 15 K and a
gradient of 20 K over the 160 mm depth. Bonsai wrote the load in IFC4X3, and Robert
connected it to the member by hand.

| Quantity | Hand | ISM | Tolerance |
|---|---|---|---|
| Axial force, −E A α 15 K | −205.25 kN | −205.25 kN | 0.1% |
| Moment all along, E I α 20 K / h | 7.84 kN·m | 7.8435 kN·m | 0.1% |
| Displacement | 0 | under 10⁻¹⁸ m | 10⁻⁹ m |

![Robert's hand calculation of the clamped beam. Picture: Robert.](images/temperature_fixed_beam_hand.jpg)

![ISM: the bending moment, constant along the beam. Picture: Robert.](images/temperature_fixed_beam_moment.jpg)

![ISM: the axial force, constant along the beam. Picture: Robert.](images/temperature_fixed_beam_axial.jpg)

### Area loads that vary over a surface

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**: `TestVaryingAreaLoads`.
**Reference**: Navier's series with the Mindlin term, statics.

Surface actions whose value varies (`pro.1`) on the plate of
[Plate bending](#plate-bending), simply supported along its four edges. BILINEAR is the
plane through three values; DISCRETE is point forces, each shared among the nodes of the
shell element it is in, as a wind analysis gives its pressures (see
`docs/design/connections.md`).

| Case | Mesh | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|---|
| BILINEAR, three equal values of 2.5 kPa | 0.5 m | centre deflection | 0.01220 mm | 0.01250 mm | 5% |
| | | reaction | 37.5 kN | 37.5 kN | 10⁻⁴ |
| BILINEAR rising across the plate, q₀ x / A, q₀ = 3 kPa, given at three points that are not corners | 1.0 and 0.5 m | resultant, q₀ A B / 2 | 22.5 kN | 22.5 kN | 10⁻⁶ |
| | | its moments, at x = 2A/3, y = B/2 | 33.75 and 75.0 kN·m | 33.75 and 75.0 kN·m | 10⁻⁶ |
| | | reaction | 22.5 kN | 22.5 kN | 10⁻⁴ |
| The same, located from the plane's own origin, the plate pitched 30 degrees | 1.0 m | moment about Y, × cos 30 | 64.95 kN·m | 64.95 kN·m | 10⁻⁶ |
| `LOCAL_COORDS`, 2 kPa along the face's −z | 1.0 m | reaction | 30 kN | 30 kN | 10⁻⁴ |
| DISCRETE, a force at the middle of each 0.5 m square | 0.5 m | centre deflection | 0.01220 mm | 0.01267 mm | 5% |
| | | reaction | 37.5 kN | 37.5 kN | 10⁻⁴ |
| DISCRETE, forces between nodes, on an edge, in several directions | | resultant and moment | (3, −2, −20) kN, (−25.97, 47.14, −13.41) kN·m | the same | 10⁻⁶ |

The resultant and its moment are exact at any mesh, as the load is integrated exactly over
each element. A point force off the plate fails the analysis; a surface action with a face
of its own, which loads only that part of its item (IFC's Special Case 1), and values that
cannot be read are refused.

### Load-transfer surfaces

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**: `TestLoadTransferSurface`,
`TestLoadTransferSurfaceWeight`. **Reference**: beam and plate theory, statics.

A load-transfer surface (`IfcStructuralSurfaceMember` USERDEFINED `LOAD_TRANSFER`,
analysis-models#9) has no stiffness and passes its load to the members along its edges
(see `docs/design/connections.md`). In every case the load the solver is given is the
file's (`load_conversion` within tolerance, no `W-LOD-014`), and the supports take it
(10⁻⁴).

| Case | Mesh | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|---|
| 1 kPa on 4 × 2 m, beams along the long sides held in translation and torsion | 0.25 m | each beam's moment, q L² / 8 | 2000 N·m | 1999.99 and 1999.93 N·m | 1% |
| | | shear at the ends, torsion | 2000 N, 0 | 2000 N, under 10⁻³ N·m | 1% |
| 0 at one long side of 4 × 2 m to 2 kPa at the other, beams along both (`94g.49`) | 0.25 m | each beam's moment, by the lever rule: (8/3 and 16/3 kN) L / 8 | 1333.3 and 2666.7 N·m | 1333.4 and 2666.6 N·m | 1% |
| 4 kN at 1 m of a 4 m span between beams on the short sides (Robert's, RFEM's x strips) | 0.25 m | each beam's reactions | 3000 and 1000 N | 3000.0 and 1000.0 N | 10⁻³ |
| 0 at one short side of 4 × 2 m to 2 kPa at the other, a beam along each side, held at the corners (`94g.57`, 2026-12-30) | 0.25 m | each corner, by moments: 8 kN at 8/3 m | 1333.3 and 2666.7 N | within tolerance | 10⁻³ |
| 3 kPa on 5 × 7.5 m, a beam along each side, held at the corners (Robert's) | 0.5 m | each corner, by symmetry | 28 125 N | 28 125 N | 10⁻⁴ |
| | | short beams, triangles, q l² / 12 | 15 625 N·m | 15 612 N·m | 1% |
| | | long beams, trapezoids | 44 922 N·m | 44 899 N·m | 1% |
| A 4 × 1.5 m balcony on one beam fixed at both ends | 0.25 m | torque at each end, 1125 N·m/m × 2 m | 2250 N·m | 2249.99 N·m | 1% |
| | | moment, q L² / 12; end shear | 2000 N·m; 3000 N | 1999.98 N·m; 2999.89 N | 1% |
| 1 kPa on 4 × 2 m on two concrete walls, on their tops or across them | 0.25 m | each wall's foot | 4000 N | 4000 N | 10⁻⁴ |
| The balcony on a 3 m wall 0.2 m thick, fixed at its foot | 0.25 m | moment at the foot | 4500 N·m | 4500 N·m | 10⁻⁴ |
| | | top, m H² / (2 E t³ / 12) | 0.2531 mm | 0.2509 mm | 2% |
| The 4 × 2 m surface, 0.05 m of 2000 kg/m³, under its own weight (`pro.2`) | 0.25 m | total, 981 N/m² and the beams' 78.48 N/m | 8475.84 N | 8475.84 N | 10⁻⁴ |
| | | each beam's moment | 2118.96 N·m | 2118.95 and 2118.88 N·m | 1% |
| The balcony, its own weight | 0.25 m | torque at each end, 981 × 1.5² / 2 N·m/m × 2 m | 2207.25 N·m | 2207.23 N·m | 1% |
| The 4 × 2 m surface's mass, in a modal analysis | 0.25 m | mass | 864 kg | 864 kg | 10⁻⁶ |
| | | first sway, π / 2L² √(E I / m) | 70.69 Hz | 70.49 Hz | 2% |

The weight of a surface with a material and a thickness is that of the load case's
`SelfWeightCoefficients`, and with `--gravity` on a file with no load case it is the
same. The four-beam panel is Robert's (analysis-models#9).

### A point load at a free end

**Measured**: 2026-12-22, main after 0.3.0. **Guarded by**: `TestPointLoadAtAFreeEnd`.
**Reference**: P L / E A.

10 kN down on the top of a 3 m column of the 0.1 m bar (`aiz.76`): it shortens 0.014286
mm at a 0.5 and a 0.1 m mesh alike (tolerance 0.1%): the top is a knot, so the force does
not dent the expanded face.

---

## Load combinations

**Measured**: 2026-10-12, before 0.1.0, 0.25 m mesh. **Guarded by**:
`TestLoadCombinations`, `TestLoadCaseCoefficient`, `tests/unit/ifc/test_load_combinations.py`.
**Reference**: statics, and the same loads factored in one load case.

A combination is not solved: its results are the sum of its load cases' results, each
times its factor (`analysis/superposition.py`). Only what is linear in the load is added
(displacement vectors, stress components, section forces at each cross-section, forces at
support nodes); magnitudes, von Mises stress, maxima, diagrams and reactions are worked
out from the sum as for a load case.

`beam_01`, 4 m, fixed at both ends, 0.3 m square, with the self-weight taken out of
`Dead`. `Dead` is 20 kN down at midspan; `Live` is a line load of 5 kN/m down and 3 kN/m
sideways. Combination `1.35 Dead + 1.5 Live`:

| Quantity | By hand | Combination | One case with the factored loads |
|---|---|---|---|
| Vertical reaction | 57 000 N | 56 999.995 N | |
| Sideways reaction | 18 000 N | 18 000.000 N | |
| End moment, vertical bending (P L/8 + w L²/12) | 23 500 N·m | 23 512.22 N·m | 23 512.23 N·m |
| End shear, vertical | 28 500 N | 28 498.95 N | 28 498.85 N |
| End moment, sideways bending | 6 000 N·m | 5 989.38 N·m | 5 989.37 N·m |
| End shear, sideways | 9 000 N | 8 999.65 N | 8 999.65 N |
| Moment at each support (from member ends) | 23 500 N·m | 23 512.22 N·m | 23 512.23 N·m |
| Largest displacement | | 0.744 365 8 mm | 0.744 366 6 mm |
| Largest von Mises stress | | 5.720 798 MPa | 5.720 792 MPa |
| Largest normal stress in the section | | 6.555 910 MPa | 6.555 910 MPa |

The combination and the single case differ by one part in a million, the precision of the
solver's result file. Adding the largest values of the two cases instead would give
0.772 mm and 6.09 MPa, 3.7% and 6.5% too much, because the two cases deflect in different
directions. With a negative factor the error is larger: `Dead - Live` has its largest
moment at midspan, 6 633 N·m (by hand P L/8 − w L²/24 = 6 667), where the difference of the
two cases' largest moments, both at the supports, is 3 367.

`building_02` (2 m mesh; measured 2026-10-31 and again 2026-11-27, 0.3.0) has 17
combinations of `Dead`, `Live`, `Extra_dead`, `WIND`, `EQX` and `EQY`. `Dead` is the
self-weight alone, and the last three have no loads. Reactions: `Dead` 66.9681 MN, `Live`
30.0166 MN, `Extra_dead` 60.2858 MN, `1.4D+1.6L` 226.1821 MN = 1.4 × (66.9681 + 60.2858) +
1.6 × 30.0166; largest displacement 16.8, 26.0, 15.3 and 54.9 mm. On 2026-11-27 the run
took 559 s, a peak of 2.6 GB of memory, and wrote a `results.json` of 60 MB.

The extraction: a relation without a factor counts once; the combination's `Coefficient`
multiplies its factors; a case assigned twice has its factors added. A combination that
names no load case, or includes something that is not a load case, is left out with a
warning.

---

## Buckling

**Measured**: 2026-11-27, 0.3.0. **Guarded by**: `TestBucklingResults`,
`TestLateralTorsionalBuckling`, and the solver alone under
[Euler column](#euler-column). **Reference**: Euler.

A buckling analysis finds the factors of each load combination by itself, its load cases
times their factors (`bqj`): three combinations of an axial and a sideways case each give
the Euler factor of their own axial load within 0.4%, and a column whose load is doubled
in a second set of loads has half the factor.

The FE model cannot find lateral-torsional buckling of open sections (see
[Torsion](#torsion)). For doubly symmetric I members held at both ends, the elastic
critical moment is given by formula in a static analysis (`lateral_torsional_buckling`
in `results.json`, `1b2`). **Measured**: 2026-12-22, main after 0.3.0, 0.25 m mesh:
`beam_01` with the 200 × 400 I on a pin and a roller, both holding twist, under 5 kN/m,
the textbook case:

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| C1, by Cb | 12.5 / 11 = 1.13636 | 1.13636 | 0.1% |
| Critical moment | 144 319 N·m | 144 319 N·m | 0.1% |
| Factor, M_cr over the largest moment, q L² / 8 | 14.432 | 14.432 | 1% |

The combinations have the check too, the envelope does not, and `W-SEC-007` says it was
made. A cantilever is not checked: the formula assumes both ends held against twisting.
See `docs/design/known_limitations.md`.

*A steel portal frame, as beams and as shells* (**Measured**: 2026-12-26, main after
0.3.0. **Guarded by**: `TestPortalFrameBuckling`, `portal_frame.ifc` and
`portal_frame_shells.ifc`. **Reference**: none independent. These are regression figures,
and they show what the beam model leaves out.) Robert drew a pitched portal of IPE 300 in
Bonsai, with two combinations of self-weight, snow and wind:

- ULS-1: 1.35 G + 1.5 S + 0.9 W;
- ULS-2: 1.35 G + 0.75 S + 1.5 W.

He then drew the same frame again with each flange and web as a surface member.

| Model | Mesh | First factor, ULS-1 | First factor, ULS-2 | Tolerance |
|---|---|---|---|---|
| Beams | default | 10.15 | 11.73 | 2% |
| Beams | 0.25 m | 10.14 | 11.71 | |
| Shells | 0.1 m | 2.36 | | 2% |
| Shells | 0.05 m | 2.32 | | |

Robert found the shell factor converged at 0.05 m (2.32 in his run, 2.316 here). With the
beam model he found 10.2. The two models find different modes:

- the beams buckle the columns out of the plane of the portal, about their weak axis;
- the shells find the column bending sideways and twisting, which is lateral-torsional
  buckling.

The beam model meshes an I section as its equivalent rectangle. That rectangle is far too
stiff in torsion and has no warping, so any mode in which the members twist comes out
too high. The beam model therefore gives a factor more than four times the shells'. It
says so: `W-SEC-006` warns that the buckling factor of members of open section is too
high. The shell model gives no such warning.

![The beam model: the first four modes of ULS-1 (left) and ULS-2 (right). Picture: Robert.](images/portal_buckling_beams.jpg)

![The first mode of ULS-1 as beams (left) and as shells (right). Picture: Robert.](images/portal_buckling_beams_and_shells.jpg)

![The shell model: the first mode of ULS-1 at a 0.05 m mesh, factor 2.32. The column bends sideways and twists. Picture: Robert.](images/portal_buckling_shells.jpg)

---

## Second-order analysis

A load combination with the property set `BBIM_SecondOrder` is analysed by itself,
geometrically nonlinear (CalculiX `NLGEOM`), with the geometry moved by its
imperfections: a sway (`SwayX`, `SwayY`), member bows (an `IfcGroup` with
`BBIM_Imperfection`) or a buckling mode of its loads (`BucklingMode`,
`BucklingAmplitude`). Robert asked for it on ISM #4 and gave the RFEM models below.
How it works and what was measured: `docs/design/known_limitations.md`.

### Columns and cantilevers by formula

**Measured**: 2026-12-26, main after 0.3.0, 0.25 m mesh. **Guarded by**:
`TestSecondOrder`. **Reference**: Timoshenko.

A pin-ended column of the EI of a CHS 168.3 × 5, 5 m, bowed by e0 sin(πz/L) with
e0 = 10 mm, moves at mid-height by e0 (N/Ncr)/(1 − N/Ncr) more, and its moment there
is N times the whole. A cantilever leaning by φ goes to φ tan(kL)/k, k = √(P/EI).

| Case | Quantity | Formula | Tolerance |
|---|---|---|---|
| Bowed column, 0.3, 0.5, 0.8 Ncr | movement at mid-height, moment | 4.29, 10.0, 40.0 mm | 1% |
| Column, first buckling mode as the imperfection, ±10 mm | the same as the bow, mode factor Ncr/N | 10.0 mm, 2.0 | 1% |
| Cantilever, first mode, 25 mm at the top, 0.3 Pcr | top, foot moment, mode factor | a(P/Pcr)/(1 − P/Pcr) | 1% |
| Leaning cantilever, φ = 1/200, 0.3 Pcr | top, foot moment, moment balance | φ tan(kL)/k | 1% |
| Column held at both ends, compressed by a support displacement or by heat | axial force, bow | from the shortening | 0.1%, 1% |

B32R's shear deformation lowers Ncr by 0.1%, which makes the bowed column move 0.5% more
than the formula at 0.8 Ncr. The moments are those across the deformed member axis, as
a design check needs them.

### A cantilever and a sway frame, against RFEM

**Measured**: 2026-12-26 and 27, main after 0.3.0. **Guarded by**:
`TestSecondOrder.test_balrobs_cantilever`, `test_balrobs_sway_frame`,
`tests/test_data/cantilever_II_order_analysis.ifc`,
`two_storey_sway_frame_II_order.ifc`. **Reference**: RFEM 6.16, run by Robert on his
models from Bonsai; the formula for the cantilever.

The cantilever is a CHS 168.3 × 5, 3 m, fixed at its foot, under P = 246 kN (0.5 Ncr) and
Q = 2 kN at its top, 1 m mesh. The frame has two storeys of 3 m, HEB 200 columns and
5 m IPE 300 beams, fixed feet, 800 kN down and 5 kN across at each of its four joints,
SwayX 1/200, 0.5 m mesh.

| Quantity | Formula | RFEM 6.16 | ISM | Tolerance |
|---|---|---|---|---|
| Cantilever: top | 19.89 mm | 20.06 mm | 19.99 mm | 1% of the formula |
| Cantilever: foot moment | 10.90 kN·m | 10.93 kN·m | 10.91 kN·m | 0.5% |
| Frame: foot moments, first order | | 18.50 kN·m | 18.49 kN·m | 0.5% |
| Frame: foot moments, second order | | 40.19, 40.15 kN·m | 39.86, 39.83 kN·m | 1% |
| Frame: axial force at the feet | | 1576.56, 1623.44 kN | the same | 0.1% |
| Frame: shear across the leaning foot | | 17.93 kN | 17.94 kN | 0.5% |
| Frame: roof across | | 14.48 mm | 14.04 mm | 3.5% |

The roof is 3% stiffer in sway than in RFEM, at every mesh; to first order it is 1%
(6.448 mm against 6.51 mm under the horizontal load alone). RFEM includes shear
deformation as ISM does.

### A mixed frame with a deck plate, against RFEM

**Measured**: 2026-12-27, main after 0.3.0, 0.25 m mesh. **Guarded by**:
`TestMixedFrameAgainstRfem`, `tests/test_data/steel_frame_deck_plate.ifc`,
`steel_frame_deck_plate_II_order.ifc`, `steel_frame_deck_plate_II_sway.ifc`.
**Reference**: RFEM 6, run by Robert on his model from Bonsai (ISM #4, TC 5), with
g = 9.81 in both (RFEM's default is 10); Euler for the buckling factors.

Two HEB 120 columns of S355, 3 m, fixed at their feet, strong axis in the frame's plane;
a 4 m concrete beam 300 × 400 (C25/30) on them; a 4 × 2 m deck plate of 20 mm S355 along
the beam, 1 m out on either side; the column tops held out of the frame's plane. Four
load cases: self-weight, 5 kN/m along each free edge of the plate (curve actions on its
curve connections), 25 kN across at a column top, 300 kN down at each; the combination is
their sum.

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| Largest movement, self-weight | 1.69 mm | 1.65 mm | 3% |
| Largest movement, edge loads | 11.59 mm | 11.31 mm | 3% |
| Largest movement, sideways load | 16.62 mm | 16.56 mm | 0.5% |
| Largest movement, vertical loads | 1.26 mm | 1.26 mm | 0.5% |
| Largest movement, the combination | 22.10 mm | 21.79 mm | 2% |
| Reaction, self-weight (2616 kg × 9.81 by hand: 25.65 kN) | 25.66 kN | 25.66 kN | 0.1% |
| Reaction, edge loads | 40.00 kN | 40.00 kN | 10⁻⁶ |
| Buckling factors 1 to 3 | 4.441, 5.690, 8.367 | the same | 0.5% |
| Buckling factor with no roof bracing (each column a cantilever, π²EIz/(2h)² over its load) | 0.55 | 0.549 | 1% |
| Second order, SwayX 0.001: across | 20.66 mm | 20.71 mm | 1% |
| Second order, SwayX 0.001: largest movement | 25.28 mm | 24.99 mm | 2% |
| Second order, SwayX 0.001: axial force at the feet | 344.1, 321.6 kN | 344.1, 321.6 kN | 0.2% |
| Second order, SwayX 0.001: shear at the feet | 13.34, 11.66 kN | 13.35, 11.65 kN | 0.5% |
| Second order, SwayX 0.001: moment at the feet | 23.82, 21.90 kN·m | 23.79, 21.85 kN·m | 0.5% |
| Second order, mode 2 at 3 mm: axial and shear at the feet | as above | 343.5, 322.2 kN; 13.38, 11.62 kN | 0.5% |

The plate's cantilevers converge from the stiff side: the edge loads move them 9.48,
10.45, 11.31 and 11.56 mm at 1, 0.5, 0.25 and 0.125 m, so the 1 m default is 18% short.
The beam and columns are the same at every mesh.

With the buckling mode as the imperfection, the sway is 19.58 mm and the foot moments
22.60 and 20.65 kN·m, about 5% less than RFEM's. RFEM's imperfection is a straight tilt of
3 mm over each column; `BucklingAmplitude` scales the mode's own shape, which moves the
column tops by 3 mm but their lower parts by much less (0.74 mm at 1 m), and so bends
them less against their fixed feet. `SwayX` 0.001 is RFEM's tilt, and with it the two
agree. Use the mode for the e0/(λ − 1) amplification and the sway to compare with a
code's imperfections.

Robert's first model had no roof bracing. Its first buckling factor, 0.549, is the deck
moving out of the frame's plane on the columns, and it means the model cannot carry the
combination. The static runs gave no sign of it.

![The frame, its supports and its loads. Picture: Robert.](images/steel_frame_deck_plate_system.png)

---

## Natural frequencies

**Measured**: 2026-11-27, 0.3.0 (`building_01`: 2026-12-13, main after 0.3.0).
**Guarded by**: `TestModalAnalysis`, `TestLoadsAsMass`. **Reference**: Timoshenko beam
theory, Mindlin plate theory, RFEM 6.

`--analysis-type modal`, with the mass of the materials only:

- `cantilever_01`: its first four vertical bending modes are Timoshenko's with 5/6 to
  1e-6; sideways they follow the shear modulus written across the width, 17% above
  5/6 G, to 1e-3. Axial modes are exact; torsion of the solid rectangle is 0.8% low.
- A 200 × 400 I section as its equivalent rectangle has the real section's mass and
  rotary inertia, and its bending modes are Timoshenko's with κ = 1 on the real shear
  areas to 1e-3. Its torsional modes are 5.4 times too high (30 times too stiff; see
  [Torsion](#torsion)).
- `slab_01` held in translation on its four edges is 1.4 to 1.7% below Mindlin's simply
  supported plate, as its static deflection is 2.6 to 3.3% above Navier's.
- `building_01`: 4.249, 4.484 and 5.481 Hz for the first three modes at 0.5 m, against
  4.25, 4.48 and 5.39 Hz in RFEM (Robert). See the table below.
- The Bonsai example frame: 4.912, 5.316, 7.343 and 15.653 Hz, against 4.902, 5.303,
  7.327 and 15.660 Hz in RFEM. See
  [Against RFEM 6](#the-bonsai-example-frame-built-again-in-rfem).

*`building_01` against RFEM* (**Measured**: 2026-12-26, main after 0.3.0, 0.5 m mesh,
the file with its Masonry corrected. **Guarded by**: `TestBuilding01AgainstRfem`, modes 1
to 3 to 2% of RFEM and mode 4 to 2% of its own figure. **Reference**: RFEM 6, run by Robert on 2026-11-15 on the file
imported and completed by hand). Robert analysed the building by three routes: the
corrected ETABS file in ISM, the model in RFEM, and RFEM's own IFC export of it in ISM.

| Mode | ISM, the file today | ISM, ETABS file (Robert) | ISM, RFEM's export (Robert) | RFEM | Shape |
|---|---|---|---|---|---|
| 1 | 4.249 Hz | 4.25 Hz | 4.24 Hz | 4.25 Hz | sway in y |
| 2 | 4.484 Hz | 4.50 Hz | 4.49 Hz | 4.48 Hz | sway in x |
| 3 | 5.481 Hz | 5.49 Hz | 5.48 Hz | 5.39 Hz | twist |
| 4 | 22.72 Hz | 24.20 Hz | 22.40 Hz | 25.65 Hz | slabs, vertical |

Modes 1 to 3 agree within 2%. Mode 4 is a vertical mode of the slabs. ISM is 11% below
RFEM there, and the three ISM routes differ by 8% among themselves, so it depends on
small differences between the models. RFEM first gave 47.72 Hz for mode 4, because
vertical oscillations were switched off in its settings. With them on, it finds the
vertical mode.

![Mode 1: ISM (left) and RFEM (right). Picture: Robert.](images/building_01_mode_1_rfem.jpg)

![Mode 2: ISM (left) and RFEM (right). Picture: Robert.](images/building_01_mode_2_rfem.jpg)

![Mode 3: ISM (left) and RFEM (right). Picture: Robert.](images/building_01_mode_3_rfem.jpg)

![Mode 4: ISM (left) and RFEM with vertical oscillations on (right). Picture: Robert.](images/building_01_mode_4_rfem.jpg)

A mechanism gives modes at or near zero frequency, which are reported (`W-CHK-003`).

*Load cases taken as mass* (`--mass-from`, `d4f`; **Measured**: 2026-12-22, main after
0.3.0): a 2 m cantilever of 100 × 200 mm steel (314 kg), its lowest mode sideways,
compared with the bare beam's from the same mesh so that the shear deformation both have
drops out.

| Case | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|
| `Point`, 1 kN down at the tip | tip mass | 101.94 kg | 101.94 kg | 10⁻⁶ |
| | first frequency over the bare beam's, from the tip-mass equation | 0.65638 | 0.65674 | 0.2% |
| `UDL`, 2 kN/m, times 0.5 | mass along the member | 203.87 kg | 203.87 kg | 10⁻⁶ |
| | frequency ratio, √(m / (m + w / g)) | 0.77867 | 0.77882 | 0.2% |
| `slab_01` on its four edges, an area load as heavy as the plate, 0.5 m mesh | mass, against the plate's | equal | equal | 10⁻⁶ |
| | first three frequencies over the bare plate's, 1 / √2 | 0.70711 | 0.70836, 0.70928, 0.71061 | 0.6% |

The plate's rotary inertia is not doubled, which is most of the plate's difference, more
for the shorter waves; the point masses are on the middle nodes of the S6 elements only,
which is where a uniform load's work-equivalent forces are. A load across gravity is not
mass: a 400 N sideways component is reported left out (`W-LOD-018`). Naming a load case
the file does not have, and `--mass-from` outside a modal analysis, are refused.

---

## Earthquakes

**Measured**: 2026-12-30, main after 0.3.0, CalculiX 2.21 and 2.23. **Guarded by**:
`tests/validation/test_response_spectrum.py`. **Reference**: beam theory, statics.

Modal response spectrum analysis of a load case with `BBIM_ResponseSpectrum`. The
tolerances are those of the tests:

- A 4 m column fixed at its foot with 10 t at its top (a load named as mass) and next to
  none of its own: its period is 2π √(m H³ / 3 E I) to 1%, its base shear the mass times
  the spectrum's acceleration at that period to 0.2%, its top moves that over 3 E I / H³
  to 1%, and its foot has the shear times H to 0.5%.
- The same column of 7850 kg/m³ with nothing on it: its first three modes along the
  earthquake move 61.3, 18.8 and 6.5% of the mass in beam theory, and within 1.5% of the
  mass here (this column has shear strain and rotary inertia). By SRSS its base shear is the root of the
  sum of the squares of its modes' to 0.5%, and so with the mass the modes miss as one
  more (`ResidualMass`).
- An earthquake along x and 0.3 of one along y in a combination: reactions of both signs,
  the vertical load as without them.

### A building with shear walls, against RFEM

**Measured**: 2027-01-01, by Robert with ISM, 0.25 m mesh and 35 modes. **Guarded by**:
`TestBuildingAgainstRfem` at 1 m with 8 modes, `tests/test_data/earthquake_01.ifc`.
**Reference**: RFEM 6.16, run by Robert on his own model (ISM #6), at 0.25 m.

Three levels of 25 cm slabs on 40 × 40 cm columns and 20 cm shear walls, C25/30,
unsymmetrical in plan so that it twists; 554 t with the finishes and 0.3 of the live load
as mass. The spectrum is the elastic one of NTC 2018 (SLV, soil B, 5% damping), along X
and along Y, the modes combined by CQC.

| Quantity | RFEM | ISM | Difference |
|---|---|---|---|
| Frequencies 1 to 3 | 4.118, 5.022, 6.303 Hz | 4.078, 4.985, 6.271 Hz | −1.0, −0.7, −0.5% |
| Frequencies 4 to 6 (the slabs) | 13.56, 13.81, 14.08 Hz | 13.32, 13.56, 13.85 Hz | −1.8, −1.8, −1.6% |
| Effective mass along X, modes 1 to 3 | 130.0, 252.0, 15.8 t | 127.7, 254.1, 15.2 t | −1.8, +0.8, −3.8% |
| Effective mass along Y, modes 1 to 3 | 83.3, 106.6, 222.2 t | 82.8, 103.3, 225.6 t | −0.6, −3.1, +1.5% |
| Mass the modes move, X and Y | 93.12, 93.86% | 93.12, 93.91% | |
| Base shear, earthquake along X | 1833 kN | 1834.0 kN | +0.1% |
| Base shear, earthquake along Y | 1687 kN | 1696.9 kN | +0.6% |
| Largest movement along X, earthquake along X | 9.9 mm | 10.13 mm | +2.3% |
| Largest movement along Y, earthquake along Y | 8.3 mm | 8.51 mm | +2.5% |

The base shears say little about the stiffness: the first three modes are on the
spectrum's plateau, where a shear is the mass times one acceleration whatever the period.
The frequencies and the movements do.

The first comparison was up to 6% apart, from two causes, neither in the elements. RFEM
had run at 0.5 m, where it is stiffer. And 8 column heads in the file had no
`IfcRelConnectsStructuralMember` to their slab, so they were tied to it in translation
only (`W-JNT-003`): 3.991 Hz for the first mode instead of 4.078.

**Member forces** (Robert, 2027-01-02; ISM at 0.5 m from the run of 2027-01-01, 35 modes).
At the same 0.25 m the columns' forces were lower in ISM: the shears at the feet of the
six ground floor columns by 3 to 13%, and the moments and shears of a roof column by
13 to 20%. At 0.5 m they agree:

| Foot of the 6 ground floor columns, both earthquakes | ISM 0.25 m | ISM 0.5 m |
|---|---|---|
| Axial force | −10.4 to +1.2% | −0.7 to +1.5% |
| Shear | −13.3 to −3.0% | −3.2 to +2.0% |
| Bending moment | −5.7 to −1.5% | −1.1 to +1.0% |

| Roof column C3_L3, earthquake along X, foot / head | RFEM 0.25 m (read off a chart) | ISM 0.25 m (chart) | ISM 0.5 m | ISM 1 m, 8 modes |
|---|---|---|---|---|
| Moment about axis 1 | 27.6 / 35.4 kNm | 22.6 / 28.9 kNm | 27.3 / 35.2 kNm | 32.7 / 41.7 kNm |
| Shear along axis 1 | 20.9 / 14.5 kN | 17.8 / 11.1 kN | 20.9 / 14.2 kN | 24.3 / 17.6 kN |

The frequencies do the same: 4.116, 5.021 and 6.301 Hz at 0.5 m, against RFEM's 4.118,
5.022 and 6.303. ISM's shells have a node at the middle of each side, so a 0.5 m mesh has
nodes 0.25 m apart, as a 0.25 m mesh of elements with corner nodes only has. What depends
on the node spacing is the joint: a column meets its slab at one node, and a slab turned
at one point gives way more the finer the mesh, without a limit
(`docs/design/known_limitations.md`). These columns' forces are therefore not converged in
either program. The walls carry 97% of the base shear, which hardly moves.

## Whole models

Compare displacement fields and reactions, never a single maximum: `structure_01` once
agreed in its largest displacement while its slab was too stiff and its wall leaned over
(see [What the benchmarks found](#what-the-benchmarks-found)).

### Against Code_Aster

**Measured**: 2026-12-07, main after 0.3.0 (references regenerated then, `wfk`).
**Guarded by**: `TestCodeAsterReferences`. **Reference**: IfcOpenShell's ifc2ca v0.9.0
and Code_Aster 17.4.22, Euler beams and DKT shells, the members' weight as loads on them
(g = 9.81 m/s²), shipped in the example-models submodule. The reference value is the
largest nodal translation in
`examples/analysis-models/models/<name>/<name>_Displacements.csv`, under each file's
`Dead` case as shipped.

| Model | Code_Aster | ISM | Mesh | Error | Tested |
|-------|-----------|--------------|------|-------|--------|
| `cantilever_01` | 0.2767 mm | 0.2814 mm | 0.05 m | +1.7% (shear deflection) | yes, 3% |
| `structure_01` | 0.4253 mm | 0.4284 / 0.4332 / 0.4342 mm | 1.0 / 0.5 / 0.25 m | +0.7% / +1.9% / +2.1% | yes, 5% at 0.5 m, and convergence |
| `slab_01` | 0.3763 mm | 0.3686 / 0.3773 / 0.3796 mm | 1.0 / 0.5 / 0.25 m | −2.0% / +0.3% / +0.9% | yes, 3% at 0.5 m |
| `grid_of_beams` | 0.3658 mm | 0.3753 / 0.3754 / 0.3754 mm | 1.0 / 0.5 / 0.25 m | +2.6% | yes, 3% at 0.5 m, and 1% between meshes |

The total reactions agree to 0.01 N: 18.36, 660.20, 229.554 and 273.17 N against
`<name>_Reactions.csv`.

`structure_01` agrees over the whole field, not only at the maximum. At the point of
largest deflection the reference has (0.066, −0.017, −0.422) mm and ISM
(0.066, −0.020, −0.429) mm at a 0.25 m mesh; the remaining 2% is shear deflection, which
DKT shells and Euler beams do not have. Member by member, on the largest displacement of
each member in `results.json` at a 0.5 m mesh (tested to 10%, Column_01 to 12%):

| Member | Code_Aster | ISM, on the element faces | At the member axis |
|--------|-----------|--------------|------|
| Slab_01 | 0.4253 mm | 0.4332 mm | — |
| Wall_01 | 0.0765 mm | 0.0796 mm | — |
| Column_01 (pin-ended) | 0.0747 mm | 0.0822 mm | 0.0804 mm |
| Column_02 | 0.0892 mm | 0.0922 mm | 0.0916 mm |

`results.json` takes its values from the nodes of the solid elements CalculiX expands
beams and shells into, which lie on the faces of the member; where a member rotates they
move a little more than its axis does.

Column_01 leans with the corner of the slab it carries. Its top moves (0.042, −0.055,
−0.041) mm here and (0.040, −0.048, −0.041) mm in the reference: the sway along Y differs
by 15%. That is the wall's shear deformation (`f6j`, 2026-12-07). The top of the pin-ended
column follows the slab, which moves in its own plane as a rigid body, and the wall
resists the slab's turn about Z by twisting. Here the slab turns 19% more (7.1 against
6.0 µrad); the wall top's sway agrees to 2% on average but its twist is 18% larger. Both
figures are the same at 0.5, 0.25 and 0.1 m, and the slab's rotation at the column head
matches the reference. The wall is 0.3 m thick and 3 m high. DKT is a Kirchhoff element
with no transverse shear deformation; the solid wedges CalculiX expands S6 into have it.
With the wall's transverse shear moduli (G13, G23 in its local axes) made 1000 times
larger in `analysis.inp`, the column top comes out (0.041, −0.049, −0.041) mm, Column_02's
top (0.021, −0.014, −0.042) against (0.021, −0.013, −0.042) mm, and the slab at Column_02
moves 0.0535 mm along X in both models. Doing the same to the slab changes the column tops
by 3% or less.

`slab_01` as authored clamps both ends; it gives 0.1810 mm at a 0.5 m mesh against
0.1812 mm by hand (w L⁴ / 384 E I plus shear), which is tested too.

`grid_of_beams` has five secondary beams, each ending 0.15 m to the side of and above a
main beam's axis and released there in bending only. A release about one or two axes is
built from translation ties on a pair of stiff arms, and joints are attached where they
are along a member. The secondary beams agree with the reference: midspan relative to the
ends is 0.3084 mm there and 0.3102 mm here. The reference is 0.029 mm too high: its rigid eccentricity arms have
a 1 m square section and the model's density, so each of the ten weighs 16 N, more than
the 11 N a secondary beam delivers; the main beams deflect 0.084 mm at midspan in the
reference and 0.055 mm by hand without that load, and the test takes the spurious load
off by hand.

`portal_01` also has a Code_Aster run, of its `Dead` case only, in inches and pounds. Its
weight agrees with ours (1084.98 lbf against 1084.85), but its largest displacement,
3.72 in, is some 900 times ours, so it is not used. Its IFC file holds the results of the
program that wrote it, which are compared under
[Loads along a member](#loads-along-a-member).

### Against RFEM 6

**Reference**: RFEM 6.15 and 6.16, run by Robert and posted publicly. This section has
the whole models: the Bonsai example frame, `structure_01`, RFEM's own exports and
`building_02`. His other comparisons with RFEM are under their topics:

- the simply supported beam and the two spans with one loaded
  ([Beams drawn in Bonsai](#beams-drawn-in-bonsai-against-rfem-and-by-hand));
- the downstand beam under two slabs ([A node two supports hold](#a-node-two-supports-hold));
- the sloping slab on springs
  ([Line supports on springs](#line-supports-on-springs-against-rfem)) and with hinged
  edges ([An edge hinged about itself](#an-edge-hinged-about-itself-on-a-sloping-slab));
- `building_01`'s natural frequencies ([Natural frequencies](#natural-frequencies)).

#### The Bonsai example frame, built again in RFEM

**Measured**: 2026-12-26, main after 0.3.0, 0.25 m mesh, quadratic elements (B32R beams,
S6 shells). **Guarded by**: `TestBonsaiFrameAgainstRfem`. **Reference**: RFEM 6.15, run by
Robert on 2026-11-17. He built `examples/bonsai/bonsai_frame_3d.ifc` again by hand in
RFEM, from the guide in `examples/bonsai/README.md`. He used a first-order analysis, the
direct solver, Mindlin plates, a 0.25 m mesh and g = 9.81 m/s². The materials and sections
had the values of the IFC file. For the modal analysis, the mass came from the materials
only: 53.025 t in RFEM, 53.025 t in ISM.

The frame has two bays in x and one in y, one storey of 3.5 m. Its slabs S1 and S2 rest on
edge beams. The bases on y = 0 are clamped and those on y = 5 m pinned. Its load cases
are G (self-weight), Q (3 kN/m² on S1 only), Wx (2 kN/m on two columns) and Wy (3 × 10 kN).

Sums of the reactions, in kN. RFEM and ISM agree to all the figures given:

| Case | RFEM 6.15 | ISM | Hand | Tolerance |
|---|---|---|---|---|
| G | Fz 520.18 | Fz 520.18 | 520.2 | 10⁻⁴ |
| Q | Fz 90.00 | Fz 90.00 | 90.0 | 10⁻⁴ |
| Wx | Fx 14.00 | Fx −14.00 | 14.0 | 10⁻⁴ |
| Wy | Fy −30.00 | Fy −30.00 | 30.0 | 10⁻⁴ |
| ULS1 | Fx 12.60, Fz 837.24 | Fx −12.60, Fz 837.24 | 1.35 G + 1.5 Q + 0.9 Wx | |
| ULS2 | Fy −45.00, Fz 796.74 | Fy −45.00, Fz 796.74 | 1.35 G + 1.05 Q + 1.5 Wy | |
| SLS | Fz 610.18 | Fz 610.18 | G + Q | |

RFEM gives Fx the other sign under Wx and ULS1. The two programs use opposite sign
conventions for that reaction.

Reactions at the six bases agree to about 1% in force and in moment. Two examples:

| Base, case | RFEM 6.15 | ISM | Tolerance |
|---|---|---|---|
| F1 (0, 0), G, forces | 8.29, 4.60, 63.43 kN | 8.38, 4.69, 63.42 kN | 2.5% |
| F1 (0, 0), G, moments Mx, My | 2.50, 9.45 kN·m | −2.49, 9.55 kN·m | |
| F3 (12, 0), Q, lift | 1.66 kN | 1.67 kN | |
| F6 (12, 5), Q, lift | 1.65 kN | 1.60 kN | |

Under Q the far corners F3 and F6 lift in both programs. Under G the frame leans in y in
both, by 0.25 mm at the top, because the clamped bases on y = 0 are stiffer than the
pinned ones.

Displacements at the middle of S1 (3, 2.5, 3.5), in mm. ISM's are at the input node
nearest that point, 3 cm away, as the mean over the cross-section:

| Quantity | RFEM 6.15 | ISM |
|---|---|---|
| uz under G | −1.33 | −1.33 |
| uz under Q | −0.73 | −0.73 |
| ux under Wx | 0.17 | 0.15 |
| uy under Wy | 0.56 | 0.56 |

The largest displacements agree as well: 2.94 mm under ULS1 in both, and 2.06 mm under
SLS in RFEM against 2.09 mm in ISM. The test holds ISM's largest displacement under G, 1.36 mm, to 3% of RFEM's 1.33 mm.
Under Wx ISM moves 0.02 mm less. That is 13% of a small value, and no other figure
differs by as much.

Bending moment in the edge beam B6, in kN·m, sagging positive:

| Case | RFEM at C2 | ISM at C2 | RFEM at the middle | ISM at the middle | RFEM at C5 | ISM at C5 |
|---|---|---|---|---|---|---|
| G | −18.21 | −17.46 | +34.24 | +33.92 | −20.63 | −19.62 |
| Q | −4.3 | −4.29 | +8.9 | +8.87 | −4.8 | −4.78 |
| SLS | −22.8 | −21.74 | +43.2 | +42.79 | −25.7 | −24.40 |

The middle agrees to 1% (tolerance 2%). The ends are 4 to 5% lower in ISM. The beam shares
its nodes with the slabs, and how much of the slab works with the beam differs between
the programs. The guide said that these are the results to compare with most care.

Natural frequencies:

| Mode | RFEM 6.15 | ISM | Tolerance | Shape |
|---|---|---|---|---|
| 1 | 4.902 Hz | 4.912 Hz | 0.5% | sway in x, the pinned side moving more |
| 2 | 5.303 Hz | 5.316 Hz | 0.5% | sway in y |
| 3 | 7.327 Hz | 7.343 Hz | 0.5% | twist about z |
| 4 | 15.660 Hz | 15.653 Hz | 0.5% | |

Mode 1 moves 81.5% of the mass in x in RFEM and 81.6% in ISM (tolerance 0.5 points).

Robert also noted what RFEM 6.15's import of the IFC file does. It is why he built the
model by hand:

- with its coordinate transformation (y and z flipped, so that RFEM's z points down) the
  geometry is right;
- sections come in by name, with no values, and the concrete does not come in;
- supports and the wind loads on members come in;
- the slabs come in as underlays, not as surfaces, and their loads do not come in;
- combinations come in without their load cases, and the cases lose their categories;
- four columns come in with their sections turned 90 degrees.

![RFEM 6.15: bending moments and reactions under G. Picture: Robert.](images/bonsai_frame_3d_rfem_moments.jpg)

![ISM: bending moments and reactions under G.](images/bonsai_frame_3d_moments.png)

![RFEM 6.15: displacement under Q. Picture: Robert.](images/bonsai_frame_3d_rfem_q.jpg)

![ISM: displacement under Q.](images/bonsai_frame_3d_q.png)

![RFEM 6.15: displacement under ULS1. Picture: Robert.](images/bonsai_frame_3d_rfem_uls1.jpg)

![ISM: displacement under ULS1.](images/bonsai_frame_3d_uls1.png)

![RFEM 6.15: the first mode, 4.902 Hz. Picture: Robert.](images/bonsai_frame_3d_rfem_mode_1.jpg)

![ISM: the first mode, 4.91 Hz.](images/bonsai_frame_3d_mode_1.png)

![RFEM 6.15: the second mode, 5.303 Hz. Picture: Robert.](images/bonsai_frame_3d_rfem_mode_2.jpg)

![ISM: the second mode, 5.32 Hz.](images/bonsai_frame_3d_mode_2.png)

#### `structure_01`, built again in RFEM

**Reference**: RFEM 6.16, run by Robert on 2026-11-14. Robert built the ifc2ca file of
`structure_01` again in RFEM. He completed what RFEM's import left out by hand: the
materials, the sections, the surfaces, the clamped line support at the wall's foot and
the slab hinged to the wall. He used a 0.25 m mesh. Under self-weight the slab's largest
displacement is 0.441 mm in RFEM, 0.433 mm in ISM and within 2% of that in Code_Aster
(see [Against Code_Aster](#against-code_aster)). The three programs agree to within 2%.
Robert then exported his model from RFEM, and the results of that file are below.

![ISM: structure_01 under self-weight, largest displacement 0.433 mm. Picture: Robert.](images/structure_01_ism.jpg)

![RFEM 6.16: the same model built again, 0.441 mm. Picture: Robert.](images/structure_01_rfem.jpg)

![ISM on the ifc2ca file (left, 0.433 mm) and on RFEM's export repaired by hand (right, 0.434 mm), at the same mesh and scale. ISM now reads the export as it is. Picture: Robert.](images/structure_01_rfem_export.jpg)

#### Files RFEM wrote

**Measured**: 2026-12-22, main after 0.3.0, 0.5 m mesh. **Guarded
by**: `TestRfemExport`, `TestRfemFrameExport` (`examples/rfem`), as exported.

`structure_01` exported by RFEM 6.16: RFEM draws the columns up to the slab, states their
0.15 m eccentricity only in `IfcRelConnectsWithEccentricity`, measured from the joint
(`W-JNT-011`), and relates the joints to the columns and not the slab (`W-JNT-012`). Read
so, the export gives what the ifc2ca file of the same structure does:

| Quantity | Reference | ISM | Tolerance |
|---|---|---|---|
| Slab, largest displacement | RFEM's own, 0.441 mm at 0.25 m | 0.433 mm | 3% |
| Largest vertical deflection | RFEM's own, 0.441 mm | 0.428 mm | 3% |
| | the ifc2ca file analysed by ISM, 0.4275 mm (Code_Aster: 0.427 mm) | 0.4278 mm | 1% |
| Columns' largest displacements | the ifc2ca file, ISM: 0.0822 and 0.0922 mm | 0.0822 and 0.0921 mm | 1% |

Neither `W-CHK-001` nor `W-CHK-002` is given.

The Bonsai example frame built again in RFEM 6.15 and exported
(`bonsai_frame_3d_rfem.ifc`): its load cases are load groups of type LOAD_CASE, and each
term of its combinations a load group with a `Coefficient`. The three cases' reactions are
their loads: Q 90 000 N (3 kN/m² on 6 × 5 m, tolerance 9 N), Wx 14 000 N (2 kN/m on two
3.5 m columns, 1.4 N), Wy 30 000 N (3 × 10 kN, 3 N), with moments balancing to 10⁻⁴, and
the combinations' factors are RFEM's (1.5 Q + 0.9 Wx, 1.05 Q + 1.5 Wy, Q). The columns are
clamped, so on CalculiX 2.21 the totals are those of supports rebuilt from the member ends,
which balance to 2 × 10⁻⁵, against six figures on 2.23.

**`building_02`**. **Measured**: 2026-12-06 to 09, main after 0.3.0, 2 m mesh, quadratic
S6 shells, SPOOLES, the three load cases in one run; RFEM 6.15, 2 m mesh, direct solver,
Mindlin plates. **Guarded by**: the slow tests of `building_02` (reactions and loads),
not the comparison with RFEM. The first column is the loads summed from the file without
a solver: each `IfcStructuralPlanarAction` and `IfcStructuralLinearAction` times the area or
length of its member, and for Dead the members' thicknesses and profiles times the file's
densities, g = 9.80665 m/s².

| Load case | Sum from the file | ISM reactions | RFEM reactions | ISM largest deflection | RFEM |
|-----------|-------------------|---------------|----------------|------------------------|------|
| Dead | 66,945 kN | 66,932 kN (-0.02%) | 67,333 kN (+0.58%) | 16.8 mm | 16.0 mm (+5.0%) |
| Live | 30,016.6 kN | 30,016.6 kN | 30,016.6 kN | 26.0 mm | 28.6 mm (-9.1%) |
| Extra_dead | 60,285.8 kN | 60,283 kN | 26,438 kN | 15.3 mm | 8.6 mm, other loads |

- **Converged, they agree once RFEM's import of the eccentric joints is corrected**
  (`760`). Under Live, refining the slab fields of the largest deflection to 0.5 and then
  0.25 m (ISM with `--mesh-size-at`, RFEM locally), ISM settles at 26.9 mm from below
  (26.0 mm at 2 m, 17.4 at 4 m); those fields stand on columns. The file has 117
  `IfcRelConnectsWithEccentricity`, each a gap drawn along the member's own axis: 28 column
  tops stop 600 or 800 mm below their joint (the beam depth) and 89 beam ends 150 to
  400 mm short of the column centre. ISM bridges each with a rigid link. RFEM's import
  applied the `IfcConnectionPointEccentricity` with the wrong sign, so its members ran on
  past their joints, and gave 34 mm (32.0 mm with its beams centric); ISM on a copy of the
  file with every member run to its joint and no links gave 31.5 mm. RFEM with the signs
  corrected gives 25.4 mm at 0.5 m and 25.6 mm at 0.25 m (Robert, 2026-12-09), against
  ISM's 26.9 mm at 0.25 m (26.6 in the second field). The converged figures differ by 5%.
  RFEM's other figures in the table, and 1.4 Dead + 1.6 Live (ISM 54.9 mm, RFEM about
  60 mm), are from before the correction.
- **Extra_dead** has 711 actions in the file: 231 on surfaces (26,438 kN) and 480 of -11
  and -12.8 kN/m along members (33,848 kN), probably cladding. RFEM's import drops every
  `IfcStructuralLinearAction` without a warning; ISM applies them all, and its own check of
  the loads against the file (`load_conversion`, `W-LOD-014`) has the same total. The
  file's WIND and earthquake load cases are empty.
- **Dead**: ISM applies 66.968 MN (`global_reactions`) with g = 9.81, which is the sum from
  the file times 9.81 / 9.80665. RFEM weighs its own re-imported geometry.
- **RFEM's import** needed fixing by hand: the `Cxx` materials were read as timber, the
  beam sections were rebuilt, and walls of 200 mm in different concrete grades came in as
  one grade. Supports were as in the file: walls held at their corner nodes.

The way to the converged figure, under Live at 0.25 m in the fields of the largest
deflection (Robert, 2026-12-07 to 09):

| Model | Largest deflection |
|---|---|
| RFEM, the slab alone, its beams switched off | about 60 mm |
| RFEM, beams as imported, eccentricities with the wrong sign | 34 mm |
| RFEM, beams centric, run on to the joints | 32.0 mm |
| ISM, every member run on to its joint, no links | 31.5 mm |
| ISM, the gaps bridged by rigid links, as the file states | 26.9 mm |
| RFEM, the eccentricities' signs corrected | 25.6 mm (25.4 mm at 0.5 m) |

The beams carry much of the floor: without them the slab deflects more than twice as
much. Robert also tried the 600 mm eccentricities as rib offsets below the slab, which
gave 20.5 mm in RFEM. They are not rib offsets: each is along its member's own axis, a
drawn gap between a column top and the beam above it, or between a beam end and the
column centre.

![Dead at 2 m: ISM (left, 16.8 mm) and RFEM 6.15 (right, 16.0 mm). Picture: Robert.](images/building_02_rfem_dead.jpg)

![Live at 2 m: ISM (left, 26.0 mm) and RFEM 6.15 (right, 28.6 mm), before RFEM's eccentricities were corrected. Picture: Robert.](images/building_02_rfem_live.jpg)

![Extra_dead at 2 m: ISM (left, 15.3 mm, all 711 loads) and RFEM 6.15 (right, 8.6 mm, the line loads dropped by its import). Picture: Robert.](images/building_02_rfem_extra_dead.jpg)

![Live, refined locally to 0.25 m: ISM (left, 27 mm) and RFEM (right, 34 mm), before RFEM's eccentricities were corrected. Picture: Robert.](images/building_02_rfem_live_refined_before_fix.jpg)

![RFEM with the eccentricities' signs corrected, Live at 0.5 m: 25.4 mm (right). Left, the eccentricities at the column tops, drawn as arrows. Picture: Robert.](images/building_02_rfem_corrected_0_5m.jpg)

![RFEM with the eccentricities' signs corrected, Live at 0.25 m: 25.6 mm, against ISM's 26.9 mm. Picture: Robert.](images/building_02_rfem_corrected_0_25m.jpg)

The IFC file connects every slab at its four corners and nowhere else: 576 beams and
columns lie along slab edges or in walls with no connection between the corners. The
ties of a curve member to the surface member it lies in decide the answer here: with
`--strict-connections` the analysis is of the connections in the file alone, 462, 42 and
120 mm for the three cases, and ends with a warning that a member distorts by 462 mm over
its 23.1 m (1/50) and is probably not connected or supported as intended. By default the
8.5 m × 21.4 m ground-floor slab carrying 16 kPa moves 25.3 mm at the middle of its 8.5 m
bay, between a simply supported plate of that size (29 mm) and a clamped one (9 mm), and
no member distorts by more than 1/100. All 1304 members have a displacement and a stress
for each of the three load cases; the largest member value equals the global maximum in
each case, and for all 664 slabs and walls it equals the largest displacement found in the
result file within the member's outline.

`building_02` is analysed at 2 m because a 1 m mesh of quadratic shells needs more than
5 GB of memory.

### Example models

**Measured**: 2026-11-27, 0.3.0, CalculiX 2.23 (`building_01`: 2026-12-13, main after
0.3.0). Full pipeline, default 1.0 m mesh (2 m for `building_02`), quadratic elements.
These are **regression baselines, not validated results**, except where a test above
covers the model.

| Model | Load flag | Max displacement | Vertical reaction | Standing |
|-------|-----------|------------------|-------------------|----------|
| `beam_01` | — | 0.43 mm | 28.8 kN | 20 kN and its own weight. Covered above; the same at a 1.0 and a 0.05 m mesh |
| `cantilever_01` | `--gravity` | 0.28 mm | 18.4 N | Covered above |
| `structure_01` | `--gravity` | 0.428 mm | 660 N | Covered (Code_Aster) |
| `slab_01` | `--gravity` | 0.173 mm | 230 N | Covered (beam theory) at 0.5 m; 5% stiff at 1.0 m |
| `grid_of_beams` | `--gravity` | 0.375 mm | 273 N | Covered (Code_Aster, corrected) |
| `portal_01` | — | 2.19 mm | 42.7 kN | Reactions against the results in the file. 2.19 mm at 0.25 m; 2.05 and 2.17 mm with U1 elements |
| `building_02` | — | 16.8 mm (Dead), 26.0 mm (Live), 15.3 mm (Extra_dead) | 67.0 MN (Dead), 30.0 MN (Live), 60.3 MN (Extra_dead) | At a 2 m mesh. `Dead` is the self-weight. Reactions match the applied loads; deflections against RFEM above |
| `building_01` | — | 0.724 mm (Dead), 0.313 mm (Live), 0.120 mm (floor finishing) | 1.383 MN (Dead), 282.0 kN (Live), 13.5 kN (floor finishing) | `Dead` is the self-weight, 1.4% short of the file's 1.403 MN: three members lying inside others have no elements of their own (W-MSH-002, W-LOD-015). At 0.5 m: 0.827 mm (Dead), 0.362 mm (Live). The largest displacements leave out the links and arms the writer adds. Reactions match the applied loads and its first three modes RFEM's; deflections unchecked |

---

## Reading the file

### Placements

**Measured**: 2026-10-12, before 0.1.0. **Guarded by**: `TestPlacedModel`,
`tests/unit/ifc/test_object_placement.py`. **Reference**: the same model as shipped.

An item's points and directions are in the axes of its `ObjectPlacement`, and the whole
chain of placements is applied, in metres, to member geometry and `Axis`, connection
positions, edges and condition axes, release axes, load positions and the forces of loads
given in "global" coordinates (which IFC defines as the axes of the action's placement).
`TestPlacedModel` gives every item of an example one nested placement, 13.5 m away and a
quarter turn about Z, and runs it beside the file as shipped, at the mesh sizes of the test:

| Model | Unit | Largest displacement, shipped | placed | Vertical reaction, shipped | placed |
|---|---|---|---|---|---|
| `beam_01` | mm | 0.4228 mm | 0.4228 mm | 28 829 N | 28 829 N |
| `portal_01`, gravity | inch | 105.12 mm | 105.12 mm | 4 826 215 N | 4 826 215 N |
| `structure_01`, gravity | m | 0.4333 mm | 0.4335 mm | 660.20 N | 660.20 N |
| `building_01`, Live (1 m, not in the suite) | mm | 0.2857 mm | 0.2857 mm | 282 000 N | 282 000 N |

The X and Y displacement components change places, as they should. `structure_01` differs
in the fourth figure because its slab is meshed afresh in the new position.
`test_object_placement.py` checks the extraction alone, with a placement that also tilts:
every member, connection, axis and load of five examples must be the original moved and
turned. A model turned so that its supports are skew to the global axes is under
[Skew supports](#skew-supports).

### Units and stated values

**Measured**: 2026-12-22, main after 0.3.0, default mesh. **Guarded by**:
`TestDeclaredUnits`, `TestAreaInAUnitOfItsOwn`, `TestDensityWithNoUnit`,
`TestStatedProfileValues`, `TestRolledSectionFromItsDimensions`. **Reference**: the same
file in other units, Timoshenko's cantilever. See `docs/design/ifc_units_and_placement.md`
and `docs/design/sections.md`.

| Case | Quantity | Reference | ISM | Tolerance |
|---|---|---|---|---|
| `portal_01` (pounds and inches) with its line load in kN/m and its moduli in GPa, declared for the project or on the property (`94g.25`) | reaction | 42 702.9 N | 42 702.9 N | 10⁻⁵ |
| | largest displacement | 2.1827 mm | 2.1827 mm | 10⁻⁵ |
| `portal_01`'s `CrossSectionArea` in m² in a file in inches (`94g.22`) | area, against inches² | 0.0057036 m² | 0.0057032 m² | 0.1% |
| | largest displacements | 0.5508, 0.5296, 2.1827 mm | 0.5508, 0.5296, 2.1827 mm | 0.1% |
| A HEB 160 cantilever with the area and inertias of `Pset_ProfileMechanical` (`94g.24`) | deflection under its weight | 0.13217 mm | 0.13217 mm | 3% |
| A HEB 160 from its dimensions alone, fillets included (`94g.26`) | deflection under its weight, published A and I | 0.81982 mm | 0.81984 mm | 0.1% |
| | its weight (`cantilever_01`'s density, 7.8 kg/m³) | 1.24533 N | 1.24536 N | 0.1% |
| `beam_01` (millimetres) with a density and no `MASSDENSITYUNIT`, read as kg/m³ (`94g.23`) | reaction | 28 829 N | 28 829 N | 10⁻⁶ |

### Input that is refused or reported

**Guarded by**: `TestMaterialWithoutDensity`, `TestMemberWithoutAxis`,
`TestModelBuiltWithTheApi`, `TestImplausibleResults`, `TestSolverWarnings`,
`tests/unit/ifc/test_extraction_fails_loudly.py`,
`tests/unit/analysis/test_loads_are_never_made_up.py`,
`tests/unit/analysis/test_supports_are_never_made_up.py`,
`tests/unit/analysis/test_correct_inp.py`.

Nothing the file should give is assumed: a material, section, thickness, position, load
value or load target that is missing or cannot be read stops the analysis with an error
that names the entity, and an approximation the user did not ask for is a warning in the
results (`docs/messages.md`). `test_extraction_fails_loudly.py` takes things out of the
example files one at a time (a material, a thickness, a position, a load group) and checks
that each is an error or a warning that names what is missing; the other three do the same
for loads, supports and the solver's input. A file written with
`ifcopenshell.api.structural` analyses as written (`TestModelBuiltWithTheApi`: tip
deflections against Timoshenko's cantilever, and a combination against its cases).

---

## What is not yet validated

- **Plane structures with surface members** (a shear wall) are not recognised as plane
  and get no help.
- **Members that can spin in a space structure** are found one member or one straight
  run at a time. A member is taken to be held by any member across it that it joins
  without a torsional release; whether that one can itself give way is not checked.
- **Members free to spin that are reported and left**: those with no support of their
  own (no example has one now), and those along a skew axis whose supports are line
  supports.
- **Self-weight of a load case** is checked on one beam, with native elements. Not
  checked: U1 elements (their weight is written as nodal forces), surface members other
  than through the totals of `building_01` and `building_02`, and self-weight in a
  buckling step (the input file is checked, the buckling factor is not).
- **Load combinations** are checked on one beam, and in buckling on Euler columns. A case
  without loads adds nothing and is named in `cases_without_loads`.
- **Reactions on CalculiX 2.21 and earlier** at a clamped member end with no section
  forces to replace them (a U1 member, a member and a slab at one support): marked
  unreliable, with every other support that has no member end, and the total is the
  solver's.
- **Distributed loads on shells in their own axes** (`GlobalOrLocal` local): global ones
  are covered by the plate benchmark; local ones only by a unit test.
- **Supports released in bending only at one end** have no benchmark.
- **Curve members that touch with no connection between them are joined rigidly**, by
  the node the mesh gives them, under `--strict-connections` as well, and a warning counts
  them (decision 2026-10-12: it is what analysis programs do with members that meet). The
  IFC specification joins members through connection objects alone
  (`IfcRelConnectsStructuralMember`), expects "point connections at each end of the
  member" and topology that shares vertices, and says nothing of members that only touch.
- **Member stress** is the normal stress from axial force and bending only. Shear,
  torsion, buckling and anything specific to concrete are not checked.
- **Shell members in membrane action**: walls are checked through `structure_01` and the
  shear-wall tests.
- **Angles about their principal axes**: checked on one unequal angle cantilever under
  its weight. Z, lipped C and arbitrary profiles are not supported at all.
- **Frames and buildings**: `structure_01` against Code_Aster over its whole field,
  `portal_01` against the results in its file, and `building_02` against RFEM under Live
  once converged, and the Bonsai example frame against RFEM in reactions, displacements,
  moments and frequencies. `building_02`'s Dead and Extra_dead and its combinations have
  not been compared since RFEM's import was corrected, and `building_01` only in its
  reactions and first four modes. Its deflection under `Dead` (self-weight) is still moving 5% between a
  0.5 m and a 0.25 m mesh (0.827 to 0.866 mm).
- **Beams tied to the slab or wall they lie in**: covered for a slab on two beams and for
  columns under and through a slab. Beams in walls and columns in walls use the same code
  but have no benchmark. A rigid (moment-carrying) line connection between a beam and a
  slab is analysed as a hinge line.
- **Per-member stress in `results.json`**: attributed to the right member, but no value is
  compared with a reference.
- **Elastic and surface supports**: not covered: a surface support under a wall or a
  sloping slab.
- **Unsupported input**: moments applied to surface members or varying along a member,
  and load kinds other than forces and moments, stop the analysis with an error naming the
  entity. So do the varying actions of IFC2X3 and curve actions of type `EQUIDISTANT` or
  `USERDEFINED`.
- **Skew supports**: not covered: a support whose translations are partly free *and*
  whose rotations are skew (the arm's tip is then tied to the node, not to the ground:
  measured on a hand-written input, not through the pipeline), and a support tilted out of
  a horizontal plane on a shell. Releases in skew axes between members have only a unit
  test.
- **Items of one model under different placements**: the code treats each item by its
  own placement, but the tests give them all the same one.
- **Mixed U1 and native beams**: known to be wrong (joints act as pins). U1 is used only
  when asked for.
- **Torsion**: right for tubes, boxes and round bars, at the cost of their shear stiffness
  (1.1 to 1.9 times too high), and for solid rectangles at the cost of their shear
  stiffness across the width (17 to 45% too low). 30 times too stiff for the I section.
- **Buckling** beyond Euler columns and the critical moment of I members by formula. The
  portal frame of shells has no independent reference, only its own figure.
- **Modal analysis** beyond single members, a plate, the Bonsai example frame's first
  four modes and `building_01`'s first four. `building_01`'s fourth mode is 11% below
  RFEM's.
- **Wind**: `ifc-analysis wind` (wind loads from CFD with OpenFOAM) is validated in
  a separate repository (github.com/brunopostle/openfoam-wind, `docs/validation.md`),
  with the research scripts the module came from. That validation moves here when it
  is run again with `ifc-analysis wind`.

---

## What the benchmarks found

What each benchmark found wrong when it was first run, and what was changed. None of
these gave a warning at the time: the answer looked right. They are kept here because
they say what a benchmark is for, and what to look for in another program.

### Beams and sections

- The first Tier 2 tests found beam sections rotated 90° (strong and weak axes swapped),
  point supports restraining neighbouring mesh nodes, and wrong inertia formulas for I, L
  and C sections.
- CalculiX's PIPE section gave a cantilever 83% too flexible with the weight of a solid
  bar, and B31 elements reject PIPE and BOX outright. Separately, hollow IFC profiles were
  read as solid ones (they are subtypes, so the test for the solid type matched first) and
  a solid circle as a default 0.1 × 0.2 m rectangle. The round and hollow cantilevers were
  68%, 83% and 54% out before 2026-10-10, when the equivalent rectangle came in. Without
  its shear moduli matched, the stocky I cantilever was 5.5% too stiff.
- Until 2026-10-11 the extractor looked for an entity name for a channel that does not
  exist in IFC, so every real channel became a default 0.1 × 0.2 m rectangle without a
  word (682% out on the channel cantilever).
- Until 2026-11-11 the unequal angle was analysed about its legs, as if it did not move
  across: 0.2265 and 1.2464 mm down and nothing across.
- Until 2026-11-07 every member was analysed with its centroid on its curve, and the
  eccentric cantilevers only stretched.
- On 2026-10-10 the cantilevers still had the stiffness their clamped root and the shear
  modulus of a solid rectangle gave them (`aiz.91`, `aiz.101`). On 2026-10-18, when
  supports came to hold only the members they connect (`aiz.97`), the slab on I beams went
  from 0.8% to 2.6% (as the file holds it; 0.6% held at the roots, `849`).
- Until 2026-10-11 CalculiX's rectangle was used as it comes, 1.185 and 1.164 times too
  stiff in torsion for the square and the 0.2 × 0.4 m rectangle. Lowering the width
  modulus moved `grid_of_beams` from 0.3727 to 0.3732 mm, `building_01` from 0.2857 to
  0.2864 mm under Live and from 6.66 to 6.78 mm under self-weight, and `building_02` from
  25.6 to 25.7 mm under Live. Before tubes, boxes and round bars were given their own
  torsion constant they had 0.53, 0.71 and 0.90 of their torsional stiffness. The same
  check found the torsion constant the domain model computed for a rectangle sixteen times
  too large (a formula in half sides given whole ones), which nothing used before.
- An earlier version of the torsion table said that a solid square matched theory to 0.9%
  and gave 0.47, 0.67, 0.83 and 31 for the other sections. Those came from the tip
  deflection with the bending taken out. Deflections are read on the faces of the expanded
  elements, where the arm's rotation adds to them, and for the square that addition
  happened to cancel an 18% error in the twist.
- A beam on supports that hold translations alone, at both ends, was free to turn about
  its own axis; the deflection read on the faces of the 0.3 m section came out as 2.92 mm
  instead of 1.34.
- Units were read wrongly by a factor: a `CrossSectionArea` scaled by the length unit
  squared gave a HEB 160 5.4 × 10⁻⁹ m² and a 231 m deep equivalent rectangle (`94g.22`); a
  density with no unit divided by the length unit cubed made a member a billion times too
  heavy (`94g.23`); stated inertias were dropped, 2.414 × 10⁻⁵ m⁴ for the 2.494 × 10⁻⁵ of
  the tables (`94g.24`); a rolled section's fillets were left out, 3.6% of its area and
  3.2% of its strong inertia (`94g.26`).

### Supports and reactions

- Until 2026-10-11 the reaction under self-weight was short by the load on the restrained
  nodes, which CalculiX does not report (a sixth of an element's weight for a quadratic
  element): 17.34 / 17.85 / 18.11 N for `cantilever_01`'s 18.36 at 1.0 / 0.5 / 0.25 m,
  651.2 / 655.9 / 657.9 N for `structure_01`'s 660.2, 219.7 / 224.4 / 226.6 N for
  `slab_01`'s 229.6, and 265.6 / 267.8 / 270.0 N for `grid_of_beams`' 273.2. The 2.5 kPa
  plate gave 34.8 kN for 37.50, and a pin-ended beam under 5 kN/m 19.58 kN for 20.00.
- Support moments were once taken from the section forces at the member end, which differ
  from the support's moment by w h² / 12 under a load along the element (46.1, 11.5 and
  1.9 N·m on `beam_01` at 0.5, 0.25 and 0.1 m, and the cantilever's root 0.1% low at
  0.25 m; the largest difference from w (L − x)² / 2 along it was 0.128 N·m, and the root
  moment 27.42 N·m for 27.546, at 0.5 m). The clamped edges of `slab_01`, the wall foot of
  `structure_01`, the supports of `grid_of_beams` and 23 of `building_02`'s 49 supports
  that hold a rotation had no moment at all.
- On CalculiX 2.21, before the forces of supports were checked against their member ends,
  `structure_01`'s wall foot was marked unreliable. A point load on a clamped support node
  made the solver look wrong on any version: the cantilever with 1000 N at its tip and
  700 N on its root was given 1000 N for 1700, with a warning. The two cantilevers under a
  slab were given 58.45 N each for 49.74 on 2.23, with the warning that the solver was
  wrong.
- Until `3rm` (2026-12-07) each corner where two edge supports meet went to the support
  first in the file, which made the downstand model's reactions point-symmetric: 100.0
  and 49.2 kN, ±128 and ±85 kN on the 5 m edges for 74.6 and ±106. The beam's `Mf1`
  stepped by 8 kN·m at every element end (`swo`).
- Robert's two spans with one loaded (2026-11-10) had the right displacements and the
  wrong reactions and moments. CalculiX solved the model correctly. At a support between
  two members in line, the member-end forces that check the solver's reaction held the
  mean shear of both sides. The two ends had opposite signs, so they cancelled, and the
  middle support was given 0 kN. `W-RES-001` said the reactions were not to be trusted,
  and asked for the input file. That warning is how the fault was found.

  ![The two spans before the fix: RFEM 6 (left) and ISM (right). ISM gave the middle support 0 kN and a step in the moment there. Picture: Robert.](images/rfem_two_span_beam_before_fix.jpg)

- Until `d2d61f8` (2026-12-02), an edge of a sloping slab held in `ry` and `rz` in global
  axes was clamped, not hinged. Neither axis is the slab's normal. Robert's slab deflected
  0.359 mm for 1.83, and 0.752 mm with one edge free to slide. RFEM gives 1.84 mm for
  both.
- A skew support was analysed as if its axes were global, with a warning, until `aiz.35`.
  Before the rotation about the shell normal was held at shell nodes, the turned `slab_01`
  gave the right deflection and in-plane displacements of 800 km.
- A support of a beam at a corner of a slab hinged to it once clamped the slab's own node
  there too, and the slab came out 15% stiff (`aiz.97`). A wall hinged to a floor on each
  side where nothing held it was 15.7 of 539 kN short at a 0.5 m mesh: the force of a node
  tied to a support node was not counted (`uda`).
- The error-handling audit and the removal of unused code (2026-10-11) found code that
  invented supports and results:

  | What it did | Now |
  |---|---|
  | A model with no supports had every node at y = 0 fully fixed | Error: the model has no supports |
  | A support with no mesh node within 0.1 m was left out | Error naming the support |
  | A line support with no node on its edge became a point support at its midpoint | Error |
  | A connection of type "rigid" holding one member was a fixed support, condition or not | Restrains nothing without a support condition |
  | The solver ran `model.inp` instead of the input it was given, if one five times larger lay beside it | Runs the input it is given |
  | An input file left by an earlier run in the output directory was solved instead of the new one | The new one always replaces it |
  | The solver's input was edited (a `*HEADING` inserted) and, after some errors, edited again and rerun | Run as written, once |
  | Result files of any name in the directory were collected if the run's own were missing | Only the run's own |
  | Results that could not be read or exported gave `"success"` with a warning | `"failed"`, with the error |
  | A result file with no displacements read as a structure that does not move | Error |
  | An unknown meshing algorithm became Delaunay | Error |
  | The mesh writer created an empty file in place of a mesh when it ran under pytest | Removed |

  About 215 handlers caught every exception, most of which logged a line and carried on
  with a default or without the entity: a member that could not be read was left out; a
  material with no stiffness was analysed as steel; a slab with no thickness was 0.1 m
  thick; a support or a load with no position went to the origin, or the load to node 2; a
  distributed load that named no member went on the first member of the model; a force
  that could not be read became 1 kN. About 4,000 lines went with the handlers, and 3,300 of source and 1,400 of tests in a second pass over code no run reached, including a second
  section-and-material extractor whose only effect was to hang a default 0.1 × 0.2 m
  section on every slab. None of this fired on the example models, but about 25 tests built
  models with no supports and passed because the writer invented them, and two tests of the
  Python API passed with `"success"` although the results had failed to parse.
  `ifc-analysis --json-output` had not worked for some time (it exited with code 99).
  `portal_01`'s steel has no Poisson's ratio in the file and 0.3 was assumed; it is now
  taken from the shear modulus the file gives (E / 2G − 1 = 0.2946, `aiz.83`), and the
  reactions moved by under 0.01%.

### Joints

- Before plane structures were recognised, member forces were right to four figures and
  displacements were not (0.1 m square bars, 0.5 m mesh): a truss on supports holding X and
  Z only gave 0.706 mm for 0.0375 (0.66 mm out of plane), with a pin and roller that also
  hold Y 0.0546 mm (0.030 mm out of plane); a portal with its feet fixed in the plane only
  13.3 mm for 9.93 (9.0 mm out of plane); a beam on supports holding X and Z only 8.84 mm
  for 7.63 (5.66 mm out of plane). The only warning was that members were free to spin, and
  the last two had none.
- The first version held every member against rotation about the two in-plane axes at a
  node in its span: the portal's foot moments became 9 087 and 8 577 N·m (+2.5% and
  −3.2%, and no longer equal) and its sway 3.6% too small. Rotations are now held only
  where a member can spin.
- Members in line each counted as held in torsion by the other (`aiz.72`): the straight
  run deflected 12.97 mm down and 9.15 mm across, for 7.634 and 3.817. The rafter along a
  skew axis (`aiz.74`) was reported and left: 9.789, 7.352 and 7.761 mm for 9.536, 7.152 and
  7.450. The beam with an arm across (`aiz.79`) was a mechanism under load, solved with
  only a plausibility warning: 7480 km at the tip, 5 N·m of torsion for 3000, reactions of
  29 and 295 N for 0 and 1000.
- A beam on a pin and a roller that hold X and Z only, as two members, deflected 8.5 mm for
  7.6, and 5.7 mm across its plane, without a word: each member counted as held in
  torsion by the other. A wall in its own plane, held at its foot in translation only, was
  a mechanism: surface members were not taken for a plane structure (`94g.9`).
- RFEM's export of `structure_01`, with the eccentricity stated only in the relation left
  out, moved its columns 0.046 mm instead of 0.082 (`d36`).
- Robert's first downstand beam (2026-12-07) stated its 320 mm offset in an
  `IfcConnectionCurveEccentricity`, an entity that IFC4 does not have. IfcOpenShell
  left the entity out when it read the file, and said so only in its log. ISM analysed
  the joint as centric without a word. Since `2fce7df`, a file that the reader could not
  read whole stops with `E-IFC-010`.
- A beam ending on the span of another (`aiz.80`) was reported as free to spin and "not
  held", since the check went by the file's connections alone, and the rigid joint, which
  the file does not have, was not reported; `building_02`'s 37 "free to spin" members were
  among its 334 such places. The plane-structure check made the same mistake (`aiz.81`) and
  held a frame that stands up on its own.
- A support with a free rotation was classified as a hinge and every member meeting at it
  was released (`aiz.78`), so the continuous beam was analysed as two simply supported
  ones: 0 over the middle support for 7500 N·m, 10 000 N·m under the loads for 6250, and
  8.00 mm for 3.42. The first case with supports at inner joints could not be run before:
  its overhangs came out detached.
- In `grid_of_beams` the release was a ball joint, so every secondary beam was free to spin
  about its own axis, and a joint along a main beam's span was attached to that beam's
  nearest end, by the support: 0.49, 0.33 and 1.38 mm at the three mesh sizes until
  2026-10-10.

### Shells

- Linear S3 shells were once the default; the plate benchmark shows them 19 to 55% too
  stiff at practical meshes. `building_02` at 1 m with linear shells gave 99 mm (Live) and 252 mm
  (Extra_dead).
- `building_02` connects every slab at its four corners only. Beam and shell meshes have
  separate nodes, so until curve members were tied to the surfaces they lie in, the Live
  case gave 462 mm: the 8.5 m × 21.4 m ground-floor slab spanned 21 m from corner to
  corner and the beams under its edges carried nothing (0.1 mm in the edge beam, 408 mm in
  the slab edge beside it). With the ties the difference between a 4 m and a 2 m mesh fell
  from 17% to 7%.

### Loads

- Until 2026-10-10 a distributed load was written by its magnitude alone, as a CalculiX
  pressure along the element's own axes: `P2` on a beam, `P` normal to a shell. Its
  direction and sign were lost. The 480 vertical line loads of `building_02`'s Extra_dead
  pushed the floor beams sideways (333 mm of horizontal movement), and the total reaction
  came out with the wrong sign.
- The locations of an `IfcStructuralCurveAction` were not read (`aiz.58`). A load that
  varied was applied at its mean value over the whole member, with a warning; one with
  equal values over the whole member with none, which is what `portal_01` has: until
  2026-10-12 it was analysed with 19 200 lbf, shared equally by the feet, for the 9600 lbf
  the file states (4.04 mm and 85.4 kN). `ProjectedOrTrue` was not read either, 25% too much
  on the rafter, and a curve action's `PredefinedType` was not: a half wave was applied as
  a constant load of its peak value, and point forces along a member as that many newtons
  per metre, each at the nearest node.
- The shear diagram ended short of the support's reaction under a load that varies along
  the end element (`94g.56`): 3750 N for 4000 at the heavy end of a triangular load on two
  elements, 4.4% in a roof beam of a real model, so the largest shear was understated. A
  uniform load had no such error, and the reactions and moments were right.
- The shear diagram under a varying load had steps at the element ends that were not
  there (`aiz.84`): 5% of the shear either way under the sine wave at a 0.25 m mesh, 14%
  near midspan, 8% under the triangular load. The steps a point load leaves were found by
  comparing each change with the median along the member, which is the usual one only
  under a uniform load. With the fix, `portal_01` lost eight steps in the shear along its
  beam and one in the moment where the load starts, `grid_of_beams` four in an axial force
  of nothing; in `building_01` a force of 12 of the 32 curve members changed by more than 2%
  of the member's largest, all of them tied to a wall or slab or overlapping another
  member, with no reference to say which reading is right (`aiz.86`).
- Applied moments stopped the analysis. When first applied, the moment diagram passed
  through nothing where 1000 N·m is applied and the largest moment reported was 468.75 N·m;
  5002.6 N·m was reported for the member that has 4500 before the moment and 5500 after
  it; and a couple per length left a saw tooth of 62.5 N·m.
- Until 2026-10-12 `SelfWeightCoefficients` was read and not applied: self-weight was
  only analysed when asked for on the command line, as a case no combination included.
  `building_02`'s `1.4D+1.6L` came to 132.4 MN and 44.5 mm without its `Dead`.
- A point load on the top of a column went to the four corners of the expanded face and
  dented them: 2.7% more shortening than P L / E A at 0.25 m and 6.6% at 0.1 m (`aiz.76`).
- Robert's load-transfer panel on four beams (analysis-models#9) once put 28.25 and
  28.00 kN on the corners of its long sides, for 28.125 by symmetry.
- Robert's portal frame (2026-11-28) found that a load case's `Coefficient` was applied
  only when the case was part of a combination. A case on its own was read with its loads
  unfactored, silently. His two files with the factors on the load cases gave the
  buckling factors of the frame with every factor 1: 1.68, 2.80, 4.78 and so on, for
  1.15, 2.26, 3.52 with the factors. The same was true of static analysis.
  `TestLoadCaseCoefficient` guards it now. The same report found that `ifc-analysis plot
  --combination ULS-2 --mode 1` drew the governing combination's mode whatever was named,
  with that combination's factor in the title.
- The combinations extraction read a combination with no load case, or with something
  that is not a load case, silently as empty or partial, and kept only the last factor of a
  case assigned twice. A buckling analysis applied every load of the file at once, which
  means nothing when the cases are alternatives (`bqj`).

### Whole models

- `structure_01` has been wrong in three different ways. Before 2026-10-10 it gave between
  1.7 and 17 mm (rigid joints that were really pins, joints written as fixed supports, a
  line support reduced to one node, slabs given a default steel material, load cases that
  accumulated from step to step). After those fixes it gave 0.38 to 0.56 mm depending on
  the mesh, and the 0.47 mm at 0.5 m looked like agreement. It was not: the slab was too
  stiff and the wall was leaning over by 0.3 mm, and the two errors offset each other in
  the largest displacement. Five more causes had to be removed: linear S3 shells; three-node
  beam elements written with their nodes in Gmsh's order rather than CalculiX's; the wall's
  line support held about global X instead of about its own edge (IFC gives a support
  condition in the connection's axes); the slab rigidly joined to the wall, where the file
  releases it along that edge; and a column that stops at the slab soffit tied to the slab
  in translation as well as by its rigid link, which stopped the joint rotating.
- The Code_Aster references were regenerated in analysis-models 3bc8656 (`wfk`). Before,
  `slab_01`'s was for one edge hinged where the file clamped both (analysis-models #1), and
  they took the weight with `PESANTEUR`, which weighed the rigid eccentricity arms too:
  `grid_of_beams` was 0.3963 mm with them, 0.367 mm without. `structure_01`'s Column_01 was
  0.0770 mm.
- Per-member values in `results.json` were wrong on `building_02` until 2026-10-10: the
  nodes of the solids CalculiX expands each element into were guessed from the mesh node
  numbers. They are taken from the element connectivity in the result file.
- An item's `ObjectPlacement` had only ever been the identity in the example models, and
  the code that reads it was wrong in three ways until 2026-10-11: a member's offset was
  added to coordinates already in metres without being converted, so in a file in
  millimetres a member placed 2 m away landed 2 km away; point connections and loads did
  not apply their placement at all; and a placement relative to another was read without
  its parent.
- `building_01`'s first published natural frequency, 0.718 Hz, came from a mis-scaled
  Masonry material; corrected, it is RFEM's 4.25 Hz (`8gi`, `a7w`). Its largest displacement
  under `Dead` was once set by the links and arms the writer adds (`aiz.92`).
- Robert's portal of shells (2026-11-30) buckled at 2.02 in one file and 2.32 in
  another of the same frame. In the first, one flange of a column was in no analysis
  model, so the column was a T. ISM left the flange out without a word, as IFC asks it
  to analyse only the items of the model. Since 2026-12-01, `W-IFC-009` names a
  structural item that is in no analysis model.
- The earlier comparison with RFEM under Live, 27 against 34 mm, was RFEM's import
  reversing the eccentricities of `building_02`'s joints (`760`), traced by Robert. With
  the signs corrected RFEM gives 25.6 mm at 0.25 m, against ISM's 26.9 mm.
