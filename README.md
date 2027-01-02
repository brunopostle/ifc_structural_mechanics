# IFC Structural Mechanics

A Python library for structural analysis of IFC (Industry Foundation Classes) building models using the CalculiX finite element solver.

> **Development Status**: This is early-stage, experimental software. It has been tested against a small set of example models and produces plausible results, but has known limitations described below. It is not suitable for production use without independent verification of results.

See [VISION.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/VISION.md) for the project roadmap and intended architecture.
See [docs/validation_report.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/validation_report.md) for numerical accuracy benchmarks, and [docs/wind_validation.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/wind_validation.md) for the wind loads from CFD.

## In pictures

Every picture here is drawn by `ifc-analysis plot` from an analysis of one of
the example models, at the settings in
[`docs/images/make_images.py`](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/images/make_images.py), which makes them all
again.

| | |
|---|---|
| ![building_02 under 1.4 Dead + 1.6 Live](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/building_02_combination.png) | ![building_02, first mode](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/building_02_mode_1.png) |
| **`building_02`**: a 60 m tower on a podium, 1,304 members (beams, columns, slabs and walls) on one conforming mesh of 36,691 nodes. Its three load cases are solved in one run (9 minutes and 2.6 GB at a 2 m mesh) and its 17 load combinations are added up from them. Shown: 1.4 Dead + 1.6 Live, 55 mm at most. | **Modal analysis** of the same model: the first of six modes, the tower swaying at 0.41 Hz (5 minutes), with the mass of its materials. |
| ![portal_01 bending moments](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/portal_01_moments.png) | ![beam_01 shear force](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/beam_01_shear.png) |
| **Section force diagrams** along every member, here the bending moment of `portal_01` on the tension side, with the load on half of its beam and the reactions at its clamped feet, which balance the load to six figures. | **Shear force** of `beam_01`: the jump of 20 kN under the point load at midspan, and the slope of its own weight on either side. |
| ![structure_01 under self-weight](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/structure_01_displacement.png) | ![building_01 under live load](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/building_01_live.png) |
| **Beams and shells together**: `structure_01`, a slab hinged on a wall and carried by two columns, under self-weight, within 2% of Code_Aster. | **`building_01`**: masonry walls, floor slabs and a landing on I-section columns, which stop short of the walls and are joined to them by rigid links. Live load on the floor; mesh edges shown. |
| ![grid_of_beams bending moments](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/grid_of_beams_moments.png) | ![building_01, first mode](https://raw.githubusercontent.com/brunopostle/ifc_structural_mechanics/main/docs/images/building_01_mode_1.png) |
| **A grid of beams** in three dimensions: secondary beams hinged onto two clamped main beams, with the hogging moment over the supports. | **`building_01`'s first mode**: the masonry box sways on its columns at 4.25 Hz. Its first three modes are at 4.25, 4.48 and 5.48 Hz, as in RFEM (4.25, 4.48, 5.39). |

## Overview

IFC Structural Mechanics provides a workflow for performing structural analysis on IFC building models. The library extracts structural information from IFC files, generates finite element meshes using Gmsh, performs structural analysis with CalculiX, and provides tools for visualizing results.

### Capabilities

- **IFC Model Extraction**: Extract structural members (beams, columns, slabs, walls), connections, loads, and material/section properties from IFC files using `IfcStructuralAnalysisModel`
- **Automated Meshing**: Generate finite element meshes using Gmsh with conforming topology (shared nodes at member intersections). Elements are quadratic by default: three-node beams (B32R) and six-node triangular shells (S6)
- **Structural Analysis**: Linear static, linear buckling (each load combination by itself) and modal analysis (natural frequencies and mode shapes, with the mass of the materials) using CalculiX (CCX)
- **Multiple Load Cases**: Each load case (an `IfcStructuralLoadCase`, or an `IfcStructuralLoadGroup` of type `LOAD_CASE`) maps to a separate CalculiX `*STEP`; results are tagged with the load case name
- **Beam Sections**: Solid rectangles use CalculiX's own rectangular section. Every other supported profile (circular, hollow circular, hollow rectangular, I, asymmetric I, T, L, and U channel) is analysed as a rectangle with the same axial, bending and shear stiffness and the same weight, computed from the profile's `A`, `Iy`, `Iz` and shear areas (an angle's about its principal axes), so any mix of sections runs on stock CalculiX. Sections are oriented by `IfcStructuralCurveMember.Axis`, with the profile depth along the member's local z
- **Temperature Loads and Support Displacements**: An `IfcStructuralLoadTemperature` on a curve or surface action heats its whole member: `DeltaTConstant` expands it, `DeltaTY` and `DeltaTZ` bend it across the section or thickness. An `IfcStructuralLoadSingleDisplacement` on a point action moves the support it is assigned to (settlement, rotation)
- **Supports and Releases**: Support conditions are read in the connection's own axes (a line support's `drx` is rotation about its edge), whether or not those are parallel to the global ones: a roller on an incline reacts along its normal, and a line support along a diagonal wall can hold rotation about its edge alone. Rotational releases from `IfcRelConnectsStructuralMember.AppliedCondition` become pinned member ends, hinged edges between a slab and a wall, a support that leaves the released rotations free, or a hinge about one or two axes; an eccentric member end is hinged where it ends, on a rigid lever arm
- **Wind loads from CFD**: `ifc-analysis wind` runs OpenFOAM on the analysis model's walls, roofs and cladding for each wind direction and writes the pressures back into a copy of the IFC file as one `WIND_W` load case per direction, as design loads by EN 1991-1-4 (recommended values or the UK National Annex) or ASCE 7-22, with internal pressure load cases and a report. Validated against a wind tunnel ([docs/wind_validation.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/wind_validation.md))
- **Members against the building**: `ifc-analysis check` compares each structural member with the building element it idealises (`IfcRelAssignsToProduct`, either way round): where it lies, its length or area, section, material, thickness and mass, and finds elements that may carry load with no member
- **Report**: every analysis writes `report/report.md` beside its results, with pictures and CSV tables: loads, equilibrium, displacements, support reactions, member forces, buckling factors or natural frequencies, warnings and limits, for pandoc to turn into PDF or Word
- **Export to Advance Design**: `ifc2gtcx` writes an analysis model of plates as a GTCX file, with its supports, load cases, loads and combinations
- **Pictures of the results**: `ifc-analysis plot` draws deformed shapes coloured by displacement or von Mises stress, section force diagrams along the members, forces and moments per unit width over slabs and walls, supports, reactions, loads and mode shapes, for any load case, combination or mode (PyVista, optional)

### Known Limitations

Open bugs and planned work are tracked in the project's `bd` (beads) issue
database; `bd list --status=open` shows the current list. The points below are
the ones a user needs to know before trusting a result.

- **Large models are only partly verified.** `structure_01` (slab, wall and two
  columns) is within 2% of an independent Code_Aster result. `building_02`
  solves and its reactions match the applied loads and a sum of the loads
  made independently from the file; under Live its largest deflection,
  converged, is 26.9 mm against RFEM's 25.4 mm at a 0.5 m mesh, once RFEM's
  import of the file's eccentric joints was put right. `building_01` solves and its reactions
  match the applied loads to the newton, with no reference for its
  deflections; its first three modes are RFEM's.
- **Reactions need CalculiX 2.23 or later to be exact.** CalculiX 2.21 (the
  version in Ubuntu 24.04) misreports the force at a support that holds a
  rotation, by anything up to the size of the load; displacements and member
  forces are the same in both. The analysis detects this and warns. At such
  a support the forces are then taken from the ends of the members it holds,
  good to about 1%, and where the solver's total does not balance the loads
  the total given is that of the supports (`"forces": "supports"` in
  `global_reactions`). The other supports (a
  clamped slab edge, a beam running on past its support) keep the solver's
  figures, which are right there, as long as the whole then balances the
  loads; if it does not they are marked `"unreliable"` in `results.json`
  and the total is the solver's, and wrong.
- **Reaction moments** come from the forces the solver gives on the nodes of
  the solids it expands beams and shells into, taken about the support: a
  member end, a clamped slab edge and a support a member runs on past alike
  (`"moments": "solver"` in `results.json`). They balance the loads as the
  forces do. Where CalculiX 2.21 got those forces wrong they are the section
  forces at the ends of the members the support holds, good to about 1%, and
  where that is not possible either they are left out, not given as zero.
- **A beam lying in a slab or wall is tied to it along its length**, whether or
  not the IFC file connects them there, and the analysis warns that it did so.
  Models that connect a slab only at its corners would otherwise leave the
  beams under its edges carrying nothing. The tie passes forces, not moments.
  `--strict-connections` analyses only the connections in the file.
- **Large models are slow.** `building_02` takes about 9 minutes (559 s, measured
  2026-11-27) and 2.6 GB at a
  2 m mesh, with three load cases and 17 combinations, and needs more than 5 GB at 1 m. Its deflections move about 7%
  between a 4 m and a 2 m mesh. `--element-order 1`
  switches to linear elements, which are faster but several times too stiff in
  slab bending at these mesh sizes.
- **Sections other than solid rectangles are analysed as equivalent
  rectangles**, with a warning that says how many of each kind. Axial and
  bending stiffness and weight are those of the real section. Shear and
  torsion cannot both be:
  - *Open sections* (I, T, angle, channel) have the right shear stiffness and
    far too much torsional stiffness: 30 times too much for a 200 × 400 I
    section. Do not rely on results where open sections carry torsion.
  - *Tubes, boxes and round bars* have the right torsional stiffness and too
    much shear stiffness: 1.1 times for a round bar, 1.4 for a
    200 × 400 × 10 box, 1.9 for a 300 × 10 tube. On a cantilever ten
    diameters long this takes about 1% off the deflection; on short, stocky
    members it takes more.
- **Solid rectangles are soft in shear across their width**, with a warning
  that says how many and by how much. CalculiX's own beam element is too
  stiff in torsion (18.5% for a square, 16% for a 1:2 rectangle), so the shear
  stiffness across the width is lowered until the torsional stiffness is
  right: by 27% for a square, 45% for a section twice as deep as wide, 17%
  for one twice as wide as deep. Bending, and shear along the depth, are not
  affected. Sideways shear is a small part of a member's deflection: 0.3% for
  a cantilever ten times as long as it is wide, 1% at five times.
- For equivalent rectangles the stresses CalculiX computes are the
  rectangle's, so these members have no `max_von_mises_Pa` (their entry in
  `results.json` carries `"section_model": "equivalent_rectangle"`); their
  stress is the normal stress from the section forces, below.
- **`--open-sections user-element`** analyses them with CalculiX U1 elements
  instead. Their torsion is no better: 267 times too stiff for the same I
  section and 1.6 times for the box. It only works
  when every member of the model is such a section: stock CalculiX crashes
  when a U1 element shares a model with any other beam or shell element.
  With U1, a release about one or two axes becomes a full pin (with a
  warning) and the reactions are reported with the wrong sign. A member
  whose centroid is off its curve (any angle, T, channel or asymmetric I as
  IFC places them) cannot be a U1 element (`E-SEC-008`); to analyse one
  about its centroid, give its profile a `Position` whose `Location` is
  minus the centroid, measured from the middle of the profile's bounding
  box:

  ```python
  from ifc_structural_mechanics.converters.profile_geometry import (
      l_shape, outline_properties)
  cx, cy = outline_properties(l_shape(depth, width, thickness)).centroid
  profile.Position = model.createIfcAxis2Placement2D(
      model.createIfcCartesianPoint((-cx, -cy)))
  ```
- **Unsupported profiles stop the analysis.** A Z section, a lipped C or an
  arbitrary profile raises an error that names the member and the profile.
- **Nothing the file leaves out is made up.** The analysis stops, with an
  error that names the entity, when
  - a member has no geometry, no material, no profile or (a slab or wall) no
    thickness, or its material has no Young's modulus, or a shear modulus
    that is not positive or (with no Poisson's ratio) that no isotropic
    material could have;
  - a connection has no position, a surface connection's face has an
    opening or no plane to give the axes of a condition that differs by
    direction, or a support condition holds nothing (a value it leaves
    unset is free);
  - a load has no position or no member, applies a moment to a surface
    member or one that varies along its member, or is of a kind
    other than a point, line or area force, a uniform temperature change
    of a member or a prescribed displacement of a support;
  - an item's placement is not an `IfcLocalPlacement` (a grid placement);
  - self-weight is asked for and a material has no mass density;
  - the model has no support, or a support lies more than 0.1 m from every
    mesh node (a support that holds no member and lies on none is only
    reported);
  - the results cannot be read back from the solver or written to
    `results.json`.

  It carries on, with a warning in the results, when
  - a material has no mass density (its members weigh nothing), or neither a
    Poisson's ratio nor a shear modulus (0.3 is assumed; from a shear modulus
    it is E / 2G − 1), or a shear modulus that disagrees with its Poisson's
    ratio (the shear modulus is used, as wood and plywood need: along beams,
    and in shells in their plane and across it);
  - loads of the file belong to no load group or load case (they are not
    applied);
  - a point load lands more than 0.1 m from the nearest mesh node;
  - members overlap (one layer of elements, with the properties of the member
    that comes first in the file), or a member is left with no elements;
  - the file has more than one structural analysis model (the first is
    analysed).

  Before this, each of these was a line in a log file and a default: steel, a
  0.1 × 0.2 m section, a 0.1 m slab, a support at the origin, a load on the
  first member of the model.
- **A beam with nothing restraining rotation about its own axis is held at
  one support**, with a warning. Two supports that each fix the three
  translations and no rotation, the usual description of a simply supported
  beam, leave it free to spin; the solver then returns an arbitrary rotation
  that used to more than double the reported deflection. A straight run of
  members joined end to end is held as one, and an inclined member is held
  about its own axis.
- **Curve members that touch with no connection between them are joined
  rigidly**, with a warning that counts the places: a beam ending on the
  span of another, or two that cross, are meshed with one node there.
  `--strict-connections` does not change this.
- **A column meeting a slab at a point with no connection is pinned to it
  there**, with a warning, like a beam lying in a slab. `--strict-connections`
  turns both off. A line connection in the file between a beam and a slab is
  always honoured, as a hinge along the line.
- **Section approximations.** The torsion constant and shear areas of an
  `IfcAsymmetricIShapeProfileDef` are those of its flanges averaged. An L
  (angle) section is analysed about its principal axes, so that it moves
  sideways under a load along a leg; its section forces are about those
  axes too (`section_axes` in `results.json`).
- **Eccentric members.** IFC puts a profile's origin on the member's
  reference curve. A T, an asymmetric I, an angle or a channel has its
  centroid elsewhere, and so has any profile whose `Position` moves it: the
  member is analysed at its centroid, joined to its curve by a stiff link at
  every node, so that a force on the curve bends it by its offset. A profile
  that its `Position` turns through other than 180 degrees is refused
  (`E-SEC-007`).
- **Beam results.** For every beam and column and every load case
  `results.json` gives the largest axial force (tension and compression
  separately), shear forces, bending moments and torque, and the largest
  normal stress they produce in the member's real section (`|N|/A + |M|/W`
  about both axes; no shear, torsion or buckling). A `utilisation_ratio` is
  that stress over the yield stress, for materials whose IFC definition has a
  `YieldStress`.
- **Plane trusses and frames.** A structure drawn and loaded in one plane
  (parallel to two global axes) and supported as its textbook picture is, in
  that plane only and with pinned joints, is a mechanism in three dimensions.
  It is recognised, held in its plane and against bars spinning, and a
  warning says so; nothing in the plane is affected. A pin-jointed truss
  gives the bar forces of the method of joints to four figures and the
  virtual-work deflection to 0.5%; a portal gives its hand moments to 0.2%
  and its sway to 0.5%. Before, the same truss came out with 19 times its
  deflection.
- **Self-weight where the file asks for it.** A load case includes the
  weight of the members when its `SelfWeightCoefficients` say so: `(0, 0, -1)`
  is the whole weight downwards, and other values scale and turn it. It is
  part of that case and of every combination that includes it. `beam_01`
  under its own weight gives w L in reaction to six figures and
  w L² / 12 at its fixed ends to 0.1%.
- **Load combinations.** Every `LOAD_COMBINATION` group of the file is
  reported with the factor of each load case in it
  (`IfcRelAssignsToGroupByFactor`), and has the results a load case has:
  displacements, stresses, section forces and their diagrams, reactions at
  each support (`by_load_combination` in `results.json`, schema 1.2). The
  solver runs the load cases only; a combination is their factored sum, with
  everything that is not linear in the load (magnitudes, von Mises stress,
  the largest values along a member) worked out again from the sum. Linear
  static analysis only. A beam under `1.35 Dead + 1.5 Live` matches one load
  case holding the factored loads to one part in a million. `building_02`'s 17
  combinations take its `results.json` to 60 MB.
- **Support reactions.** `supports` in `results.json` (schema 1.1) gives, for
  every support and load case, the force and moment it exerts on the
  structure, at its position, in global axes and in the support's own axes
  if it has any, keyed by the connection's GlobalId, with the directions it
  holds along each (`restrained`, and `restrained_in_axes` since schema 1.3). `global_reactions` gives
  their total, the applied load of each case and the difference between the
  two, which should be nothing. A load applied at a support node is counted
  (CalculiX leaves it out of what it reports there). Its moments (schema 1.7)
  are those of all the supports about the origin of the global axes, with
  the moment of the applied loads about the same point beside them
  (`applied_moment_Nm`, `moment_imbalance_Nm`).
- **Force diagrams** (`section_force_diagrams`) list the same six forces with
  their signs along each member, in the axes given by `section_axes`: `x` from
  the first point of the member's IFC edge to the last, `1` along the
  profile's depth, `2 = x × 1`. Each force is what the part of the member
  beyond a cross-section exerts on the part before it; a moment is positive
  when it puts the + side of its axis in tension. A distance listed twice is a
  step, before and after. The step under a point load is recovered only on
  members of four or more quadratic elements; on shorter ones, and with
  `--element-order 1`, the shear there is the average of the two sides.
- **Implausible results are flagged, not judged.** A model can solve with
  nothing wrong in the solver's eyes and displacements of metres. The
  analysis warns when a member distorts by more than 1/100 of its own size
  (it is probably not connected or supported as intended), naming the load
  case and the worst member, and when any displacement exceeds 5% of the size
  of the model (probably a mechanism). These limits are far above
  serviceability; passing them says nothing about a design.
- **Displacements are read on the faces of the solid elements** CalculiX
  expands beams and shells into, so a member that rotates reports a few
  percent more than its axis moves.
- **Distributed loads are uniform over the whole member.** A load given per
  projected length, or over part of a member, is applied as a uniform load per
  true length over all of it.
- **A file with no load case has no loads.** It returns zero displacement
  unless `--gravity` adds self-weight as a case of its own (`Gravity`). Standard
  gravity is taken as 9.81 m/s²; IFC gives self-weight as a share of the
  members' weight, not as an acceleration.
- **A beam or column tied to the slab or wall it lies in** has section forces
  that are its share only, and `results.json` marks it
  (`tied_to_surface_members`, schema 1.5). Where force passes between the two
  at a point (the end of a wall, a column in a wall) they change abruptly
  from one cross-section to the next and their largest values depend on the
  mesh size.
- **Linear buckling** is validated against Euler columns only. It finds the
  buckling factors of each load combination by itself, its load cases times
  their factors (or of each load case, when the file has no combination;
  `--combination` and `--case` choose some). Its `results.json` (schema
  1.17) has the factors of each in `buckling.load_sets`, the governing one,
  which buckles first, in `buckling.modes`, the displacements under each
  set of loads and the shape of each mode of the governing one along each
  curve member; there are no stresses or reactions. Each combination is a
  solve of its own: a file with many takes that many times as long.
- **Members without an IFC `Axis`** are given a default section orientation,
  which for a non-square section may not be the one intended. A warning says
  how many and names the first.

## Installation

```bash
# From PyPI, once it is published there
pip install ifc-structural-mechanics

# Until then, from GitHub
pip install git+https://github.com/brunopostle/ifc_structural_mechanics.git

# With the pictures of `ifc-analysis plot` (PyVista)
pip install "ifc-structural-mechanics[viz]"

# With the wind loads of `ifc-analysis wind`
pip install "ifc-structural-mechanics[wind]"
```

`ifc-analysis wind` also needs OpenFOAM v2606 (OpenCFD's version): either
installed, or run in OpenCFD's container `opencfd/openfoam-run:2606` under
podman, which the tool pulls and runs by itself.

Python 3.10 or later (CI tests 3.10 to 3.14). pip installs what the library
needs from PyPI, IfcOpenShell 0.9.0 or later and the Gmsh Python API among them.

### CalculiX

The solver is not on PyPI and is installed apart. The unmodified distribution
package is the supported target; 2.23 or later gives exact support reactions
(see Known Limitations).

- Debian and Ubuntu: `sudo apt install calculix-ccx`
- Fedora: `sudo dnf install calculix-ccx`
- conda-forge: `conda install -c conda-forge calculix`
- Anywhere else: a `ccx` of 2.21 or later, on the `PATH` or named by the
  environment variable `IFC_ANALYSIS_CCX`

Without one the analysis stops before meshing (`E-SLV-003`); a version other
than 2.21 and 2.23, which CI tests, is a warning (`W-SLV-003`).

### Development

```bash
# Clone the repository with the example models (a submodule)
git clone --recurse-submodules https://github.com/brunopostle/ifc_structural_mechanics.git
cd ifc_structural_mechanics

# Or if you already cloned without submodules:
# git submodule update --init --recursive

# Install in development mode, with the test and lint tools
pip install -e ".[dev]"

# And the visualization dependencies (PyVista, optional)
pip install -e ".[viz]"
```

## Usage

### Command Line Interface

```bash
# Basic analysis
ifc-analysis analyze model.ifc --output ./results

# Specify mesh size (in metres; default: the analysis model's, else 1.0)
ifc-analysis analyze model.ifc --output ./results --mesh-size 0.5

# A finer mesh at a connection or member, by its GlobalId (repeatable)
ifc-analysis analyze model.ifc --output ./results --mesh-size 1.0 \
    --mesh-size-at '3n7$56nqP17902_7RCTidz:0.25'

# Buckling factors of each load combination; or of some, by name
ifc-analysis analyze model.ifc --output ./results --analysis-type linear_buckling
ifc-analysis analyze model.ifc --output ./results --analysis-type linear_buckling \
    --combination 'ULS 1' --combination 'ULS 2'

# A file with several structural analysis models: each is analysed into a
# subdirectory of ./results named after it; or choose one, by Name or GlobalId
ifc-analysis analyze model.ifc --output ./results --model 'Frame A'

# Add self-weight to a file that has no load case
ifc-analysis analyze model.ifc --output ./results --gravity

# Enable verbose output
ifc-analysis analyze model.ifc --output ./results --verbose

# Output results as JSON
ifc-analysis analyze model.ifc --output ./results --json-output
```

**Available Options:**

| Option | Description | Default |
|--------|-------------|---------|
| `--output DIR` | Output directory for analysis results (required) | — |
| `--model GLOBALID\|NAME` | The `IfcStructuralAnalysisModel` to analyse, with its own load cases and combinations (those its `LoadedBy` lists, or that load its items). With several and none chosen, each is analysed into `OUTPUT/<its Name>` (its GlobalId when it has no Name or two Names are the same) | each |
| `--analysis-type TYPE` | `linear_static`, `linear_buckling` or `modal` | `linear_static` |
| `--modes N` | How many modes a modal analysis finds, lowest frequency first | `10` |
| `--combination NAME` | A buckling analysis of this load combination, by itself. Repeatable | every combination |
| `--case NAME` | A buckling analysis of this load case, by itself (`Gravity` for `--gravity`). Repeatable; with `--combination` or alone, only those named are analysed | every load case, when the file has no combination |
| `--mesh-size FLOAT` | Element size for mesh generation (metres) | the analysis model's `BBIM_Meshing.MeshSize`, else `1.0` |
| `--mesh-size-at GLOBALID:SIZE` | A finer element size (metres) at the structural member or connection with this GlobalId, growing to `--mesh-size` around it by a quarter of a metre per metre. Repeatable. A clamped edge, a line support, a column head; at a point on a slab the stresses grow without limit as the mesh is refined, and there is a warning (`W-MSH-003`). Used instead of a size the file gives the same item | the analysis model's groups with `BBIM_Meshing.MeshSize` |
| `--element-order [1\|2]` | `2`: quadratic elements (B32R, S6). `1`: linear (B31, S3), faster but needs a much finer mesh for slabs | the analysis model's `BBIM_Meshing.ElementOrder`, else `2` |
| `--gravity` | Add self-weight as a load case of its own, `Gravity`. For files with no load case: a load case that includes self-weight in the file has it without this | off |
| `--strict-connections` | Analyse only the connections in the IFC file. Without it a beam or column lying in a slab or wall is also tied to it along its length | off |
| `--open-sections [equivalent\|user-element]` | How sections other than solid rectangles are analysed: as a rectangle of the same stiffness, or with CalculiX U1 elements (only for models made of nothing else) | `equivalent` |
| `--solver [spooles\|pardiso\|pastix\|default]` | The equation solver CalculiX uses. SPOOLES is the one the analysis is tested with and every distribution package has; PARDISO and PaStiX only some builds have (`E-SLV-008` when the build lacks the one asked for). `default` names none, so the build's own default is used: PaStiX on a build that has it | `spooles` |
| `--timeout SECONDS` | CalculiX solver timeout (0 = no limit) | `0` |
| `--verbose` | Enable verbose logging | off |
| `--json-output` | Print the outcome (status, warnings, errors, output files) as one JSON document on standard output | off |
| `--map-entities/--no-map-entities` | Map errors back to IFC entities | on |

**Meshing settings in the IFC file.** An analysis model can keep the mesh it
is analysed with in a property set `BBIM_Meshing`: on the
`IfcStructuralAnalysisModel`, `MeshSize` (an `IfcPositiveLengthMeasure` in the
file's length unit) and `ElementOrder` (`IfcInteger` 1 or 2); on an `IfcGroup`
that the analysis model groups, `MeshSize` alone, a finer size at the
structural members and connections in the group, as `--mesh-size-at` gives.
A member in two analysis models can then be meshed differently in each. An
option on the command line is used instead of the file's setting, and
`run.settings.mesh_from_file` in `results.json` says which settings came from
the file. Bonsai's Group panel edits property sets on a plain `IfcGroup`, not
on the analysis model.

### Python API

```python
from ifc_structural_mechanics.api.structural_analysis import analyze_ifc

result = analyze_ifc(
    ifc_path="path/to/model.ifc",
    output_dir="./results",
    analysis_type="linear_static",
    mesh_size=0.5,
    verbose=True,
    gravity=False,
)

if result["status"] == "success":
    print(f"Output files: {result['output_files']}")
else:
    print(f"Errors: {result['errors']}")
```

### Checking members against the building

`ifc-analysis check` reads the `IfcRelAssignsToProduct` links between
structural members and the building elements they stand for, and reports
where they disagree, with `W-BLD` codes (see `docs/messages.md`). It does not
analyse, and it exits with status 1 when there are findings.

```bash
ifc-analysis check model.ifc
ifc-analysis check model.ifc --tolerance 0.1 --json-output
```

- **Position**: the quarter points of a curve member, and points inside a
  surface member's face, are to lie in the element's body (within
  `--tolerance`, 0.05 m). Ends are not compared, as a member usually runs on
  to the axis of what its element stops at.
- **Length or area** within 20% of the element's: along a curve member, and
  the body's volume over its thickness for a surface member, so a window the
  member does not have shows here.
- **Section** (type and dimensions, not name) and **material**.
- **Thickness** of a surface member against the element's load-bearing
  layers: those with `Category` 'LoadBearing', else those of the member's
  material. Plaster and insulation are not counted; when neither rule finds a
  layer it says so rather than adding them all up.
- **Mass** within 25% of the element's: the members weighed as the analysis
  reads them (length times section area, face times thickness, times
  density), against the element's body times the density of its material or
  load-bearing layers, else its `NetWeight` or `GrossWeight` quantity.
  Members and elements linked to each other are weighed together; a group with
  a material of no density is not compared. Agreeing members of the homemaker
  examples are within 16%, from running to axes.
- **Elements with no member** (beams, columns, members, slabs, walls, plates,
  footings, piles, roofs, stairs and ramps whose `LoadBearing` is true or not
  given, unless a part or their whole has one) and **members with no element**.

### Earthquakes

A load case with no loads and the property set `BBIM_ResponseSpectrum` is an
earthquake, analysed by modal response spectrum analysis in a linear static run:

| Property | Type | Value |
|---|---|---|
| `Spectrum` | `IfcPropertyTableValue` | periods (`IfcTimeMeasure`) against accelerations (`IfcAccelerationMeasure`), straight lines between |
| `Direction` | `IfcLabel` | `X`, `Y` or `Z`, a global axis; a load case for each |
| `CombinationRule` | `IfcLabel` | `CQC` or `SRSS` |
| `DampingRatio` | `IfcRatioMeasure` | of every mode; needed by `CQC` |
| `ResidualMass` | `IfcBoolean` | optional: add the mass the modes found do not move |

```bash
# 20 modes, with the finishes and 30% of the live load as mass too
ifc-analysis analyze model.ifc --output ./results --modes 20 \
    --mass-from 'Finishes' --mass-from 'Live:0.3'
```

The spectrum is the design spectrum, with the behaviour factor, ground and
importance already in it. The results have no sign, so each load combination
with an earthquake has two, `<name> +E` and `<name> -E`. See
[docs/results_schema.md](docs/results_schema.md#load-cases-and-combinations).

### Wind loads from CFD

`ifc-analysis wind` calculates wind loads for shapes the design codes have no
pressure coefficients for. For each wind direction it runs a steady CFD
calculation (OpenFOAM) of the analysis model's surface members and
load-transfer surfaces (cladding with no stiffness of its own), shares the
pressures out among the members, and writes a load case `Wind <bearing>`
(VARIABLE_Q, WIND_W) into a copy of the IFC file. The input file is not
changed. `ifc-analysis analyze` then analyses the copy like any other file,
and the file's load combinations can use the wind load cases.

```bash
# The directions of BBIM_Wind.Directions
ifc-analysis wind model.ifc --output model_wind.ifc

# Or these: bearings the wind comes from, degrees clockwise from true north
ifc-analysis wind model.ifc --output model_wind.ifc -d 0 -d 90 -d 180 -d 270

# Run the direction of the largest force again on finer cells, as a mesh check
ifc-analysis wind model.ifc --output model_wind.ifc --mesh-check

# Then analyse the copy
ifc-analysis analyze model_wind.ifc --output ./results
```

A building takes some minutes a direction. Each direction's CFD case is kept
(in `model_wind_cfd/`, or `--work`), and a later run on the same geometry and
settings uses it again without running OpenFOAM.

**Site data from the file.** The design code and the site come from a
property set `BBIM_Wind`: on the `IfcSite` for what every structure on the
site shares, on the `IfcStructuralAnalysisModel` for the design situation of
one structure (a temporary structure has its own return period or season).
For example, the site and model of `examples/blender/sliver_shell.ifc`:

| Entity | Property | Value |
|---|---|---|
| `IfcSite` | `BasicWindVelocity` | 22.1 (vb,map, m/s) |
| `IfcSite` | `SiteAltitude` | 145.0 (m) |
| `IfcSite` | `DistanceToShore`, `DistanceInTown`, `DisplacementHeight` | twelve values each, one per 30° sector (km, km, m) |
| `IfcSite` | `OrographyFactor`, `OrographyBaseAltitude` | 1.08, 80.0 (m) |
| `IfcSite` | `DirectionalFactors` | twelve values of c_dir |
| `IfcStructuralAnalysisModel` | `Code` | `BS EN 1991-1-4` (or `EN 1991-1-4`, `ASCE 7-22`) |
| `IfcStructuralAnalysisModel` | `ReturnPeriod`, `SeasonFactor` | 10.0 (years), 0.85 |
| `IfcStructuralAnalysisModel` | `Directions` | `0,30,60,...,330` |

Each code names the properties it needs and refuses those it has no use for;
`docs/design/wind.md` lists them. Without `Code`, the loads are the mean CFD
pressures times `--factor`.

**What it writes.**

- **The wind load cases**: on each surface member, the forces of the CFD faces
  on it as point loads where the pressure acted (a DISCRETE
  `IfcStructuralSurfaceAction`), so the total force and moment are the CFD's.
  `--uniform` writes each member's force as one constant planar force
  instead, for programs that read no point loads on surfaces (the moment then
  moves, `W-WND-011`).
- **Design pressures**: k × mean Cp × qp(ze) by EN 1991-1-4 (k = 1.25) or by
  ASCE 7-22 (k = 1.6, with Kd and G). k is the factor from the mean pressure
  that steady CFD gives to the peak that design needs, calibrated on the
  UWO/NIST wind tunnel data of seven low buildings. A building outside their
  range gets `W-WND-005`.
- **Internal pressure load cases** (`Wind internal +0.2`, `Wind internal
  -0.3`) on the envelope: the code's coefficients for a building with no
  dominant opening, unless `BBIM_Wind.InternalPressureCoefficients` gives
  others.
- **A check**: the copy is read back as an analysis reads it, and each load
  case's force and moment must agree with the CFD's, or no file is written
  (`E-WND-014`).
- **A modal analysis** before the CFD: a building with its fundamental
  frequency under 1 Hz gets `W-WND-007`, as its dynamic response is not in the
  static loads.
- **A report** beside the copy, `model_wind_report/`: `report.md` (for
  pandoc), pictures of the pressures and the flow, and `wind.json`. It gives
  the site data and where each value came from, the checks, and the limits of
  the method.

**Running it again** on its own output replaces the load case of each
direction it runs, keeping its GlobalId, so load combinations that use it stay
right. A load case of a direction not run again is kept, and named by
`W-WND-012`.

**Limits.** The loads are static, of pressure only (no friction), for the
whole of each zone (not for cladding and fixings), and without the codes'
asymmetric and torsional load cases. What they rest on, and what an engineer
must still check, is in
[docs/wind_validation.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/wind_validation.md).

### Export to Advance Design

`ifc2gtcx` (or `ifc-analysis gtcx`) writes an analysis model as GTCX, which GRAITEC
Advance Design imports (File > Import > Graitec BIM):

```bash
ifc2gtcx examples/blender/sliver_shell.ifc --output sliver_shell.gtcx

# Wind from CFD as one uniform load a plate, and the mesh size to set
ifc2gtcx model.ifc --uniform --mesh-size 0.25
```

It writes plane shells of steel or concrete, fixed point and line supports, load
cases with self-weight and point, line and area loads, and load combinations. GTCX
has no published schema, so it stops with a list of what it found when the model has
anything else, such as beams, openings or pinned supports, rather than leave it out.
It prints the total of each load case: compare them with the reactions in Advance
Design, as the import has not been tested there yet
([docs/design/gtcx.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/design/gtcx.md)).

### Report

Every successful `ifc-analysis analyze` writes a report in
`<output>/report/`: `report.md` (Markdown, which pandoc turns into PDF or
Word), its pictures in `pictures/` (with PyVista; without it the report says
so, `W-REP-001`) and its long tables as CSV in `tables/`. Every number is from
`results.json`; the members and supports are named from the IFC file. What it
holds: `docs/design/report.md`.

```bash
# Write it again from an output directory, naming members from the file
ifc-analysis report ./results --ifc model.ifc

# To PDF or Word
pandoc ./results/report/report.md -o report.pdf --pdf-engine=xelatex
pandoc ./results/report/report.md -o report.docx
```

`--no-report` on `ifc-analysis analyze` leaves it out.

### Pictures

`ifc-analysis plot` draws the results in an output directory of `ifc-analysis
analyze`. It needs PyVista (`pip install -e ".[viz]"`).

```bash
# Deformed shape of the first load case, in a window
ifc-analysis plot ./results

# A load combination, coloured by von Mises stress, with the mesh edges
ifc-analysis plot ./results --combination ULS --field von-mises --edges

# Bending moment along the members, with loads and reactions, to a PNG
ifc-analysis plot ./results --field Mf1 --loads --reactions --screenshot moments.png

# Slab moments per unit width, with each member's local axes
ifc-analysis plot ./results --field mx --axes

# The second mode of a modal or buckling analysis
ifc-analysis plot ./results --mode 2
```

| Option | Description | Default |
|--------|-------------|---------|
| `--case NAME`, `--combination NAME`, `--mode N` | What to draw | the first load case, or mode 1 |
| `--field` | `displacement`, `von-mises`, a section force diagram: `N`, `Vf1`, `Vf2`, `T`, `Mf1`, `Mf2`, or a force or moment per unit width over the surface members: `nx`, `ny`, `nxy`, `mx`, `my`, `mxy`, `vx`, `vy` | `displacement` |
| `--scale X` | Deformation scale factor, or diagram length per unit force | automatic, stated on the picture |
| `--loads`, `--reactions` | Draw the nodal loads given to the solver and the support reactions: forces as arrows (loads on surface members as each member's mean load per m² in colour, with arrows of the load per m² over cells a twelfth of the loaded surface or at least two elements across), and moments as curved arrows (right-hand rule) where a support holds a rotation or has a rotational spring | off |
| `--reaction-components global\|support` | Draw each reaction force and moment as its components along the global axes, or along each support's own axes (its sliding and normal directions; `axes` in results.json), instead of as a resultant. Moment components are straight double-headed arrows (right-hand rule), shorter than the forces; one along the axis a plane model is flat in stays a curved arrow, as seen across the plane it would point at the viewer | off |
| `--edges` | Draw the edges of the shell elements | off |
| `--axes` | Draw each member's local axes at its middle: x, 1, 2 of a curve member and x, y, z of a surface member (z its normal), in red, green and blue | off |
| `--no-supports` | Leave the supports out | drawn |
| `--view` | `auto`, `iso`, `xy`, `xz`, `yz`; `auto` looks across a plane model | `auto` |
| `--screenshot FILE`, `--html FILE` | Save a PNG, or an interactive page (needs `trame`), instead of opening a window | — |
| `--size WxH` | Size of the picture in pixels | `1600x1000` |

A diagram is drawn from `results.json` on the side of each member given by its
section axes: a bending moment on the tension side, the other forces on the
side of the section's 1 or 2 axis where positive. Forces and moments per
unit width are the `surface_fields` of results.json, over the undeformed
surface members, each in its own `surface_axes` (`--axes` draws them): `mx`
bends about `y` with its stress along `x`, and a moment is positive when the
side `z` points to is in tension. Where two members meet, each is drawn with
its own values. Values on a picture have four significant figures; results.json
has them in full. A displacement is the movement of a member's axis, the mean
over the cross-section the solver expands it into; a stress is the largest
over that cross-section.
The global X, Y and Z axes are drawn in a corner of every picture.

## Example Models

The repository includes example IFC structural models (as a git submodule in `examples/analysis-models/`):

| Model | Description | Max displacement | Vertical reaction | Reference | Status |
|-------|-------------|------------------|-------------------|-----------|--------|
| `beam_01` | 4 m beam fixed at both ends, 20 kN at midspan and its own weight | 0.43 mm at any mesh | 28.8 kN | 0.43 mm by hand | Verified |
| `cantilever_01` | 3 m cantilever, 0.2 × 0.4 m section, self-weight | 0.28 mm | 18.4 N | 0.277 mm Code_Aster, 0.281 mm by hand | Verified |
| `structure_01` | Slab hinged on a wall, two columns, self-weight | 0.428 mm (0.433 mm at 0.5 m) | 660 N | 0.425 mm Code_Aster | Verified, within 2% |
| `slab_01` | Slab clamped along one edge and hinged along the other, self-weight | 0.369 mm (0.377 mm at 0.5 m) | 230 N | 0.376 mm Code_Aster | Verified, within 2% |
| `grid_of_beams` | Secondary beams hinged onto two main beams, self-weight | 0.375 mm (0.375 mm at 0.5 m) | 273 N | 0.366 mm Code_Aster | Verified, within 2.6% |
| `portal_01` | Portal frame of I-sections, load on half of its beam, and self-weight (Dead) | 2.19 mm (2.19 mm at 0.25 m) under the load | 42.7 kN (the load), 4.83 kN (Dead) | Reactions stored in the file: vertical to 0.02%, thrust 1.9% lower (shear area) | Verified against a plane frame with the same shear area, within 1.5% |
| `building_02` | Multi-storey building, three load cases and 17 combinations | 16.8 mm (Dead, its self-weight), 26.0 mm (Live), 15.3 mm (Extra_dead), 54.9 mm (1.4D+1.6L) at a 2 m mesh | 67.0 MN (Dead), 30.0 MN (Live), 60.3 MN (Extra_dead) | applied loads by hand and summed from the file apart; RFEM 6.15 at 2 m: 16.0 mm (Dead), 28.6 mm (Live), about 60 mm (1.4D+1.6L) | Loads and reactions verified; Live deflection within 6% of RFEM once RFEM's import of the eccentric joints was corrected (validation report) |
| `building_01` | Small building with I-section beams and masonry walls, three load cases | 0.72 mm (Dead, its self-weight), 0.31 mm (Live), 0.12 mm (floor finishing); 0.83, 0.36 and 0.13 mm at 0.5 m | 1.383 MN (Dead), 282.0 kN (Live), 13.5 kN (floor finishing) | applied loads by hand | Runs; loads and reactions verified, deflections not |

Values are from the default 1.0 m mesh (2 m for `building_02`, which does not
fit in 5 GB of memory at 1 m) with CalculiX 2.23 and quadratic elements,
measured on 2026-11-27. The Code_Aster references are the IfcOpenShell ifc2ca
results shipped in `examples/analysis-models/models/`, of each file's `Dead`
case, as regenerated in December 2026 with ifc2ca of IfcOpenShell v0.9.0. Reactions equal the
applied loads to six figures at any mesh size; `results.json` gives both, and
the reaction at each support (see below).

`examples/bonsai/bonsai_frame_3d.ifc` is a two-bay, one-storey frame with two
slabs, built by hand in Bonsai. [Its guide](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/examples/bonsai/README.md) says how
it was made, with hand checks of the reactions, and has this library's results
for each load case and combination, and its natural frequencies, to compare
with another analysis program.

`examples/blender/sliver_shell.ifc` is a 13 m steel shell of 420 plates, most of
them slivers, made from a Blender mesh by `scripts/mesh_to_structural.py`, to
compare large deflections with another pipeline. It is also the example of a
model with everything set: a UK site with `BBIM_Wind`, a self-weight load
case, twelve CFD wind load cases and 37 load combinations by EN 1990 (UK
National Annex). [Its notes](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/examples/blender/README.md)
give this library's results. `examples/blender/sliver_shell_sized.ifc` is the
same shell with its plates sized by `scripts/plate_sizing.py` for a natural
frequency above 1 Hz: 17 zones of 6 to 45 mm, 27.3 t, 1.058 Hz, 174 MPa at
ULS (the notes compare the two).

To run an example:

```bash
# Model with explicit load cases — no --gravity needed
ifc-analysis analyze examples/analysis-models/ifcFiles/portal_01.ifc \
    --output _analysis_output/portal_01
ifc-analysis plot _analysis_output/portal_01 --field Mf1 --reactions

# Model whose one load case is its self-weight (Dead)
ifc-analysis analyze examples/analysis-models/ifcFiles/slab_01.ifc \
    --output _analysis_output/slab_01 --mesh-size 0.5
ifc-analysis plot _analysis_output/slab_01
```

## Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=ifc_structural_mechanics --cov-report=html

# Skip slow end-to-end tests
pytest -m "not slow"

# Run specific test categories
pytest tests/unit/
pytest tests/integration/
pytest tests/validation/
```

## Development

```bash
# Install in development mode with all dependencies
pip install -e ".[dev]"

# Format code
black src/ tests/
isort src/ tests/

# Linting (all four must pass; CI pins the versions)
flake8 src/ tests/
ruff check src/ tests/

# Type checking (configured, not enforced in CI)
mypy src/
```

## Architecture

The analysis pipeline:

1. **IFC Extraction** — reads `IfcStructuralAnalysisModel` and related entities
2. **Domain Model** — language-neutral representation of members, connections, loads, sections
3. **Gmsh Meshing** — conforming finite element mesh (shared nodes at intersections)
4. **CalculiX Input** — writes `.inp` file with elements, boundary conditions, loads
5. **CalculiX Analysis** — runs `ccx` solver
6. **Results Parsing** — reads `.frd` and `.dat` output files

Each structural entity carries traceability fields (`ifc_guid`, `mesh_entity_ids`, `analysis_element_ids`) so that solver errors can be mapped back to the originating IFC entity.

## Versions and what is public

Releases are numbered MAJOR.MINOR.PATCH. What a number promises is about the
public surface, which is:

- the `ifc-analysis` commands (`analyze`, `check`, `plot`), their options and
  exit codes;
- `analyze_ifc()` in `ifc_structural_mechanics.api.structural_analysis`, its arguments and the
  dictionary it returns;
- `results.json`, which has a version of its own, `schema_version`: a minor
  schema version only adds, a major one removes or changes
  ([docs/results_schema.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/results_schema.md));
- the codes of warnings and errors
  ([docs/messages.md](https://github.com/brunopostle/ifc_structural_mechanics/blob/main/docs/messages.md)),
  of which none is ever given another meaning.

Every other module, class and function is internal and may change in any
release. Before 1.0 a minor release may change the public surface as well, and
its release notes say how. What each release changed is in its
[release notes](https://github.com/brunopostle/ifc_structural_mechanics/releases).
A release of the same model may give different figures when an analysis is
corrected: the notes say which, and `results.json` records the library
version that made it (`run.library`).

## License

GPLv3 or later — see the LICENSE file for details.

## Disclaimer

The code in this project was primarily written using a large language model (LLM) as a development tool. While the code has been reviewed and tested against example models, users should exercise appropriate caution and independently verify results before using for any engineering purpose.

## Acknowledgments

- [IfcOpenShell](https://ifcopenshell.org/) for IFC processing
- [Gmsh](https://gmsh.info/) for mesh generation
- [CalculiX](http://www.calculix.de/) for finite element analysis
- [PyVista](https://pyvista.org/) for visualization
