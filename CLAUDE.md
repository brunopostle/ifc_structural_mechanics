# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

IFC Structural Mechanics is a Python library for structural analysis of IFC (Industry Foundation Classes) building models using the CalculiX finite element solver. The library extracts structural information from IFC files, generates finite element meshes using Gmsh, and performs structural analysis.

## Common Commands

### Development Setup
```bash
# Install in development mode with all dependencies
pip install -e ".[dev]"

# Install visualization dependencies (optional)
pip install -e ".[viz]"
```

### Testing
```bash
# Run all tests
pytest

# Skip slow end-to-end tests (building_02)
pytest -m "not slow"

# The wind test that runs OpenFOAM v2606 (installed or by podman; slow, and
# left out of CI's slow run: its own job test-openfoam runs it)
pytest -m openfoam

# Run with coverage
pytest --cov=ifc_structural_mechanics --cov-report=html

# Run specific test categories
pytest tests/unit/
pytest tests/integration/
pytest tests/validation/

# Run a single test file
pytest tests/unit/ifc/test_entity_identifier.py

# Run a single test
pytest tests/unit/ifc/test_entity_identifier.py::TestClassName::test_method_name

# /tmp is a 2.9 GB tmpfs that Claude sessions and pytest fill; when a run fails
# with EDQUOT ("Disk quota exceeded"), keep the run's temporary files on disk
T=$HOME/.cache/ism-test-tmp; mkdir -p $T
TMPDIR=$T pytest -m "not slow" --basetemp=$T/pt; rm -rf $T
```
pytest-xdist is not installed: no `-n`. The non-slow suite takes about 10 minutes on the development machine (7 on CI).

### Code Quality
```bash
# Format code
black src/ tests/
isort src/ tests/

# Linting (flake8 config in .flake8: max-line-length=88, extend-ignore=E203,E501)
flake8 src/ tests/

# Fast linting + unused import detection
ruff check src/ tests/

# Type checking
mypy src/
```

### Running Analysis
```bash
# Basic analysis using CLI (installed command)
ifc-analysis analyze model.ifc --output ./results

# Or run as a module (useful for development)
python -m ifc_structural_mechanics.cli analyze model.ifc --output ./results

# Specify analysis type and mesh size
ifc-analysis analyze model.ifc --output ./results --analysis-type linear_static --mesh-size 0.2

# A finer mesh at a member or connection by its GlobalId (repeatable), graded
# to --mesh-size around it; recorded as run.settings.local_mesh_sizes_m
ifc-analysis analyze model.ifc --output ./results --mesh-size 1.0 --mesh-size-at 'GLOBALID:0.25'

# A file with several IfcStructuralAnalysisModel: the one to analyse, by Name
# or GlobalId, with its own load cases (ifc/analysis_models.py); recorded as
# run.settings.analysis_model. Without --model each is analysed into
# ./results/<its Name, else GlobalId> (api analyze_each_model())
ifc-analysis analyze model.ifc --output ./results --model 'Frame A'

# The analysis model's own mesh: BBIM_Meshing.MeshSize and ElementOrder on the
# IfcStructuralAnalysisModel, MeshSize on IfcGroups it groups (finer at their
# items); each option above or below replaces its setting (ifc/mesh_settings.py,
# run.settings.mesh_from_file)

# Second order is the file's, as the mesh is: BBIM_SecondOrder (Enabled, SwayX,
# SwayY) on a load combination has it run by itself with NLGEOM, and an
# IfcGroup it groups with BBIM_Imperfection (BowRatio, BowAxis) bows the curve
# members in it (ifc/second_order.py, analysis/second_order.py; results.json
# second_order; into ./results/second_order/<n>/); BucklingAmplitude (and
# BucklingMode, default 1) moves the nodes by a mode of a buckling run of its
# loads first, in ./results/second_order/<n>/buckling/

# Linear elements (B31, S3) instead of the default quadratic ones (B32R, S6)
ifc-analysis analyze model.ifc --output ./results --element-order 1

# Only the connections in the IFC file (no implied beam-to-slab ties)
ifc-analysis analyze model.ifc --output ./results --strict-connections

# CalculiX U1 elements for I/T/L/C/round/hollow sections (models of those only)
ifc-analysis analyze model.ifc --output ./results --open-sections user-element

# Buckling factors of each load combination by itself (or each load case when
# there is none); --combination/--case (repeatable) choose some
ifc-analysis analyze model.ifc --output ./results --analysis-type linear_buckling --combination 'ULS 1'

# Natural frequencies and mode shapes (mass from the materials only)
ifc-analysis analyze model.ifc --output ./results --analysis-type modal --modes 12

# With load cases as mass as well, each times a factor (default 1; d4f,
# analysis/load_mass.py): point masses on the nodes, recorded as
# run.settings.mass_from and modal.load_masses
ifc-analysis analyze model.ifc --output ./results --analysis-type modal --mass-from 'Extra_dead' --mass-from 'Live:0.3'

# An earthquake is the file's: BBIM_ResponseSpectrum on a load case with no loads
# (ifc/response_spectrum.py), in a linear static analysis; --modes and --mass-from
# are for its modal run too
ifc-analysis analyze model.ifc --output ./results --modes 20 --mass-from 'Live:0.3'

# The equation solver each step names: SPOOLES unless asked (pardiso, pastix,
# or default for the build's own; a build with PaStiX defaults to it, g0h)
ifc-analysis analyze model.ifc --output ./results --solver pardiso

# Enable verbose output and JSON results
ifc-analysis analyze model.ifc --output ./results --verbose --json-output

# Every successful analysis writes ./results/report/report.md (Markdown for
# pandoc, pictures/ with the viz extra, tables/*.csv; W-REP-001 without
# pictures; docs/design/report.md); --no-report leaves it out
ifc-analysis report ./results [--ifc model.ifc] [--no-pictures] [--report-dir DIR]
pandoc ./results/report/report.md -o report.pdf --pdf-engine=xelatex
```

### Wind loads from CFD
```bash
# A WIND_W load case per direction (bearings the wind comes from, clockwise
# from true north; else BBIM_Wind.Directions) into a copy, with OpenFOAM v2606
# installed or by podman; by BBIM_Wind.Code (EN 1991-1-4 recommended values,
# BS EN 1991-1-4 the UK National Annex, ASCE 7-22), else the mean CFD pressures times --factor
# (docs/design/wind.md). A building takes minutes a direction
ifc-analysis wind model.ifc --output model_wind.ifc -d 0 -d 90 -d 180 -d 270 [--factor 2.6] [--work DIR] [--backend podman]
# --refine N halves the surface cells N times more (E-WND-003); the copy is read
# back and each load case checked against the CFD force and moment (E-WND-014)
# --mesh-check runs the direction of the largest force again one level finer
# (W-WND-006 when its force moves over 5%, 4co.18)
# A modal analysis first gives n1 (W-WND-007 under 1 Hz, wind/dynamics.py, into
# the report's modal/)
# --uniform writes each member's force as one constant planar force over it
# (for tools that read no point loads on surfaces; the moment moves, W-WND-011)
# A report beside the copy: model_wind_report/report.md, pictures/, wind.json
```

### Checking members against the building
```bash
# What analyze would stop on as it reads the file (E- codes, each analysis model
# as analyze reads it, 94g.51), then members against the building elements they
# idealise (IfcRelAssignsToProduct, W-BLD codes); does not mesh or analyse,
# exits 1 when there are errors or findings
ifc-analysis check model.ifc [--tolerance 0.05] [--json-output]
```

### Visualization
```bash
# Deformed shape of the first load case (needs the viz extra)
ifc-analysis plot ./results

# Stress, a combination, mesh edges
ifc-analysis plot ./results --field von-mises --combination ULS --edges

# Section force diagram with loads and reactions, to a PNG
ifc-analysis plot ./results --field Mf1 --loads --reactions --screenshot moments.png

# The combination of a Purpose (IfcStructuralLoadGroup.Purpose, ULS, SLS-QP,
# ...) that governs a field; results.json has an envelope per Purpose
ifc-analysis plot ./results --field Mf1 --purpose ULS

# The envelope at each point over the combinations (of a Purpose), each extreme
# labelled with its combination (location_envelopes in results.json); a
# translation along the curve members (ux uy uz); max or min of a surface field
ifc-analysis plot ./results --field Mf1 --envelope both --purpose ULS
ifc-analysis plot ./results --field uz --envelope min --purpose SLS
ifc-analysis plot ./results --field mx --envelope max
# Each reaction component's largest and smallest (alone without --field)
ifc-analysis plot ./results --reactions --envelope both --purpose SLS

# A range of colours of one's own, for a peak (at a support) that leaves the
# rest one colour: magenta above, green below, the whole range in the caption (o34)
ifc-analysis plot ./results --field von-mises --clim 70
ifc-analysis plot ./results --field Mf1 --clim -50,50

# A mode shape of a modal or buckling analysis
ifc-analysis plot ./results --mode 2

# Each member's local axes (section_axes, surface_axes) at its middle
ifc-analysis plot ./results --axes

# Slab and wall forces per unit width (nx ny nxy mx my mxy vx vy), in surface_axes
ifc-analysis plot ./results --field mx --axes

# The pictures of README.md and docs/ (building_02 takes about 12 minutes)
python docs/images/make_images.py [model ...] [--work DIR]
```

## Architecture Overview

### Core Data Flow
The analysis follows a unified pipeline with embedded traceability:
1. **IFC Extraction** → 2. **Domain Model** → 3. **Gmsh Meshing** → 4. **Unified CalculiX Writer** → 5. **CalculiX Analysis** → 6. **Results Parsing**

This is implemented as: `IFC File → Extractor → StructuralModel → Gmsh → UnifiedCalculixWriter → CalculiX Input File`

**Traceability Chain**: Each entity maintains its lineage:
- IFC GlobalId → Domain Entity (`ifc_guid`) → Mesh Entity IDs (`mesh_entity_ids`) → Analysis Element IDs (`analysis_element_ids`)
- Results are attributed to members through `analysis_element_to_member`. Errors and warnings carry the GlobalIds of the entities concerned from where they are raised (`ifc_guids=`); a CalculiX message that names an element number is passed on without one

### Key Architectural Components

#### 1. Domain Model (`src/ifc_structural_mechanics/domain/`)
The core structural representation independent of IFC or FEA formats:
- `StructuralModel`: Container for all structural elements, connections, loads, and results. **Maintains reverse lookup indices** (`analysis_element_to_member`, `mesh_entity_to_member`, etc.)
- `StructuralMember`: Base class with `CurveMember` (beams, columns) and `SurfaceMember` (slabs, walls) subclasses. **Each member carries traceability fields**: `ifc_guid`, `mesh_entity_ids`, `analysis_element_ids`
- `StructuralConnection`: `PointConnection`, or `RigidConnection` for a curve or surface connection; how members are joined comes from their own relation's `AppliedCondition` (releases), not the type. **Each connection carries traceability fields**: `ifc_guid`, `mesh_entity_ids`, `analysis_element_ids`
- `Load`: Load definitions and load groups/combinations
- `Property`: Material and section properties

#### 2. IFC Extraction (`src/ifc_structural_mechanics/ifc/`)
Extracts structural information from IFC files:
- `Extractor`: Main coordinator that orchestrates extraction using specialized extractors
- `MembersExtractor`: Extracts curve and surface structural members
- `ConnectionsExtractor`: Extracts structural connections with stiffness properties
- `LoadsExtractor`: Extracts loads, load groups, and load combinations
- `entity_identifier.py`: Utilities for identifying and classifying IFC structural entities
- `reading.py`: `open_ifc()`, used wherever a file is opened by path: IfcOpenShell leaves out an entity its declared schema lacks (and empties references to it), saying so only in its log, so an error there is `E-IFC-010`
- `analysis_models.py`: which `IfcStructuralAnalysisModel` is analysed (`--model`;
  several and none chosen is `E-IFC-008` in `analyze_ifc()`, while the CLI and
  `analyze_each_model()` analyse each, as with load cases; none in the file reads every structural
  item and load group, `W-IFC-010`) and which load groups are its: its
  `LoadedBy`, and groups no model lists whose loads are on its items
  (`LoadsExtractor.load_group_scope`). A load of the model on an item outside it is
  `E-LOD-011` (`cw6`)
- `second_order.py`: which load combinations are analysed to second order
  (`BBIM_SecondOrder`; not load cases) and their imperfections
  (`BBIM_Imperfection` on an `IfcGroup` the combination groups), as
  `second_order` on the domain combination; refused when of another kind or
  unused (`E-IFC-011`)
- `response_spectrum.py`: which load cases are an earthquake (`BBIM_ResponseSpectrum`
  on an `IfcStructuralLoadCase` with no loads: `Spectrum`, `Direction`,
  `CombinationRule`, `DampingRatio`, `ResidualMass`), as `response_spectrum` on the
  domain load group (`E-EQK-001`, `002`)
- `load_totals.py`: each load case's whole load as the file states it, worked out
  apart from `LoadsExtractor`, compared with what the writer gave the solver
  (`W-LOD-014`, `load_conversion` in results.json; see `docs/design/connections.md`),
  and each combination's factors read again up from its load cases (`W-LOD-017`)
- `connection_loads.py`: a curve action on an `IfcStructuralCurveConnection` (IFC4
  allows it) put on the members the connection joins, as load-transfer edges are: a
  curve member along it, else a surface member whose face holds it (`along_surface`);
  a part no member takes is `E-LOD-018`
- `load_transfer.py`: load-transfer surfaces (`IfcStructuralSurfaceMember`
  USERDEFINED, ObjectType `LOAD_TRANSFER`, analysis-models#9): no stiffness, not
  meshed (`model.load_transfer_surfaces`), each point's load by the lever
  rule between its bearing edges (whose curve connection joins a member or has an
  AppliedCondition): two parallel lines (`94g.49`), else the nearest edge and the
  one opposite, the nearest alone when none is (`W-LOD-019`, `94g.57`), as stepped
  `LineLoad`s on the curve members along it, else along the line on a wall or
  slab whose face it lies in (`along_surface`, meshed into it), with the moment
  when every such edge is on one line (`E-LOD-013`, `014`); with a material and a
  thickness its weight and mass go there too, apart from the load groups
  (`transfer_weight()`, `model.load_transfer_weight`; see `docs/design/connections.md`)
- `connection_reach.py`: a connection further than 20 mm from a member it
  joins (`E-JNT-011`, every pair with its distance, `94g.46`), unless an
  `IfcRelConnectsWithEccentricity` states the gap or it is a beam along a line
  joint; see `docs/design/connections.md`
- `idealisation.py`: `ifc-analysis check` (`94g.33`; it first lists what
  extraction refuses, `extractor.extraction_findings()`, 94g.51, and leaves out
  a `W-BLD-013` whose members are among the `E-IFC-007`): each member against the
  building element an `IfcRelAssignsToProduct` links it to (an element with no body
  by its parts', 94g.43), either way round
  (`ifcopenshell.api.structural.assign_product` and homemaker-addon make the
  member the `RelatingProduct`). Position is tested at points well inside the
  member (quarter points; points inside a face, against the body's thickness band
  and outline hull, so a window is an area difference, not a misplacement), never
  at ends, which run on to axes. The load-bearing layers are those with `Category`
  'LoadBearing', else those of the member's material, else none (`W-BLD-009`):
  homemaker's walls are 0.20 of 0.33 m with plaster. Mass (`W-BLD-012`) is the
  members' as the analysis reads them (`MembersExtractor`, `member_masses()`)
  against the elements' body times load-bearing density, by linked group. Its
  query functions (`element_member_pairs()`, `reference_points()`) are candidates for an
  `ifcopenshell.util.structural` (`94g.34.16`)

#### 3. Converters (`src/ifc_structural_mechanics/converters/`)
Stateless functions that turn domain properties into what the solver needs:
- `section_profiles.py`: equivalent rectangles for sections that are not solid rectangles (see `docs/design/sections.md`)

**Note**: The old `mapping/` module has been removed. Traceability is now embedded directly in domain entities via their `ifc_guid`, `mesh_entity_ids`, and `analysis_element_ids` fields. The `StructuralModel` maintains reverse lookup indices for error propagation.

#### 4. Meshing (`src/ifc_structural_mechanics/meshing/`)
Generates finite element meshes:
- `unified_calculix_writer.py`: **THE UNIFIED SOLUTION** - Single tool for writing CalculiX input files. This replaces dual systems and eliminates element writing conflicts. **Registers analysis element IDs** in domain model via `StructuralModel.register_analysis_elements()`
- `gmsh_runner.py`: Executes Gmsh to generate meshes. Outputs `.msh` mesh files (not `.geo` script files).
- `gmsh_geometry.py`: Creates Gmsh geometry from domain model using **conforming meshes via shared topology**. Uses a shared point registry and `gmsh.model.occ.fragment()` so connected members share mesh nodes automatically. **Registers mesh entity IDs** in domain model via `StructuralModel.register_mesh_entities()`
- `mesh_mapper.py`: Assigns mesh elements to members from the physical groups
- `mesh_density.py`: warnings on the mesh Gmsh made (`nauo`): a face of surface members fewer than 4 elements across (`W-MSH-006`; a face ends where a curve member, a support or a joint to a curve member holds it, or at a corner), and in buckling, modal and second-order runs a curve member of fewer than 4 elements (`W-MSH-007`); see `docs/design/known_limitations.md`

**Conforming Mesh Pipeline** (`gmsh_geometry.py` `convert_model()`):
1. Create all geometry with shared points (no per-member synchronize)
2. Call `fragment()` separately for curves and surfaces, so beams share nodes with beams and shells with shells. Support points on beam interiors and connection points landing on a slab are passed as fragment tools so the mesh has a node there, and so are line connections joining a beam and a slab, which are meshed node for node with the beam. Beam and shell nodes are joined later, in the writer (see `docs/design/connections.md`)
3. Single `synchronize()` call
4. Remap entity tags after fragmentation
5. Apply mesh sizes: each point the smallest size of the members it lies on, a point on none the default size; local sizes (`--mesh-size-at`) as Gmsh `Threshold` fields under a `Min` background field (see `docs/design/known_limitations.md`)
6. Create Gmsh physical groups — each member's geometry entities get a numbered physical group named by member ID, so mesh elements inherit their parent member identity

**Element order**: the mesh is second order by default (`MeshingConfig.get_element_order()`,
`--element-order`), giving `B32R` beams and `S6` shells. Linear `S3` shells are several
times too stiff in bending at practical mesh sizes; do not go back to them to save time
without saying so in the results. Two things follow from the middle nodes:

- Gmsh lists a three-node line as (start, end, middle); CalculiX wants (start, middle,
  end). `_process_mesh()` reorders them. Six-node triangles need no change.
- U1 is a two-node element, so `_split_quadratic_u1_elements()` turns each three-node
  line of a U1 member into two elements.

**Element-to-Member Mapping** (`unified_calculix_writer.py`):
- Reads the `.msh` through the gmsh API (`msh_reader.read_msh()`, not meshio, which is unmaintained: am7w) and uses `cell_data['gmsh:physical']` to correctly assign mesh elements to their parent structural members via `_map_elements_via_physical_groups()`
- **Members that overlap** (a short beam lying inside a longer one, a landing in a floor slab; `building_01` has both) share geometry entities after `fragment()`, over the whole of both or a part. `_create_physical_groups()` groups entities by the set of members they belong to and names the group `A||B`; `MeshMapper` gives the elements to each, and `_resolve_overlapping_element_sets()` keeps them for the first in the file, with a warning. `_geometry_element_sets` remembers what lies in each member's geometry: `_find_connection_nodes_at_location()` goes by it, so a member with no elements of its own is still joined where it ends
- **A member is never given elements by how near they are** (`aiz.87`). A fallback once gave an overlapped member every element within a ball around its middle: in `building_01` that took the last element of four beams framing in beside it, and their ends were left out of their joints without a word. A member with no elements in the mesh raises `MeshingError`, and so does a curve member with no node at one of its connections (`_check_members_reach_their_connections()`)
- **Important**: a mesh with no physical groups can only be attributed when the model has one member of each kind; with more, `MeshMapper` raises `MeshingError`. The old round-robin assignment dealt elements out wherever they were; do not bring it back

**Note**: The workflow uses Gmsh's `.msh` mesh format exclusively. `.geo` geometry script files are not used in production as they may have XAO dependencies in newer Gmsh versions.

#### 5. Analysis (`src/ifc_structural_mechanics/analysis/`)
Runs CalculiX and processes results:
- `calculix_runner.py`: Executes CalculiX solver
- `results_parser.py`: Parses CalculiX result files (`.frd`, `.dat`). `parse_element_nodes()` reads the FRD element block: CalculiX reports on the nodes of the solids it expands beams and shells into, numbered by the solver, and each solid keeps the number of the input element it came from. `ResultsExporter` attributes results to a member through those (member → `analysis_element_ids` → FRD nodes), never through mesh node numbers, except for elements the FRD does not list (U1). Uses `_parse_frd_data_line()` for fixed-width FRD column parsing (node ID in chars 3-12, values in 12-char columns). Handles values that run together without spaces.
- `frd_fields.py`: The sets of results of an `.frd` read into arrays
  (`ResultsParser(node_fields=True)`, for an earthquake's modes), with the
  three-digit exponents of Windows builds
- `output_parser.py`: Reads what CalculiX printed (`CalculixRunner.solver_output`): `check_convergence()` for whether it finished, `solver_warnings()` for its `*WARNING` blocks, each kind once with a count, which go into `result["warnings"]`. A warning caused by something the writer does on purpose is to be removed at the source (the rigid links have `*DENSITY 0.` for that), not filtered here
- `boundary_condition_handling.py`: Handles boundary conditions and analysis steps
- `superposition.py`: Results of a load combination from those of its load cases (see `docs/design/connections.md`)
- `second_order.py`: The runs of the combinations analysed to second order, each
  the model meshed again, its nodes moved by its imperfections (rewritten into
  `*NODE` by the writer at the end) and one `*STEP, NLGEOM`; their results
  replace the first-order ones under their names in `ResultsExporter` (see
  `docs/design/known_limitations.md`)
- `response_spectrum.py`: Modal response spectrum analysis (`40dt.1`): a modal run
  that writes each mode's stresses and support forces as well, scaled by
  `Gamma Sa/omega²` (`response_spectrum/modal/`; no static step per mode: each
  would factorise the matrix again), combined value by
  value by CQC or SRSS into magnitudes with no sign. A combination with an
  earthquake has two results, `<name> +E` and `-E`; plots of a deformed shape
  refuse them. See `docs/design/known_limitations.md`
- `one_way_members.py`: A `TENSION_MEMBER` or `COMPRESSION_MEMBER` is a linear
  pin-ended bar (`CurveMember.carries`); an axial force of the other sign in any
  combination or buckling set, or load case when there are no combinations, fails
  the analysis (`E-RES-009`); in a load case alone it warns (`W-RES-008`), and so
  does a modal analysis (`W-RES-007`) (`94g.47`)
- `slack_members.py`: In a static analysis the results with such members slack
  (`94g.52`): one more run (`slack/`, only when a force has the wrong sign) with
  a step per one-way member that changes its length, and a linear
  complementarity problem per first-order combination (each load case without
  combinations) for how slack each is; `E-RES-009` where there is no solution,
  and still in second order and buckling. `slack_members` in results.json; such a
  combination is not the sum of its cases. See
  `docs/design/known_limitations.md`
- `membranes.py`: A `MEMBRANE_ELEMENT` surface member (`SurfaceMember.membrane`)
  is written as a shell 10 times thinner, stiffer and denser
  (`MEMBRANE_THINNING`; CalculiX's M3D elements do not work), linear static only
  (`E-IFC-007` otherwise); a load across it is `E-LOD-019`, force across it from
  its joints `W-RES-009` (`94g.48`). See `docs/design/known_limitations.md`
- `buckling_loads.py`: The sets of loads of a buckling analysis, a `*BUCKLE` step each: each combination (its cases times their factors), else each load case, else every load (see `docs/design/known_limitations.md`)
- `plane_structure.py`: Recognises plane trusses and frames and what holds them in their plane (see `docs/design/connections.md`)
- `lateral_torsional.py`: The elastic critical moment of doubly symmetric I members held at both ends, by formula, in a static analysis (`lateral_torsional_buckling` in results.json, `W-SEC-007`/`W-SEC-008`): the FE model cannot find lateral-torsional buckling of open sections (see `docs/design/known_limitations.md`)

#### 5a. Visualization (`src/ifc_structural_mechanics/visualization/`)
Pictures of an output directory (`ifc-analysis plot`, vi9):
- `output_files.py`: `AnalysisOutput` reads `analysis.inp` (the mesh as written; a `** Member <id>` comment the writer puts before each member's set gives its id; `BC_<id>` node sets; `*CLOAD` per step), `analysis.frd` and `results.json`. No PyVista. Each node of an expanded solid belongs to the node of its own input element it is nearest to (the rule of `parse_support_node_moments()`); a node's displacement is the mean over its cross-section, its stress the largest. **Never match nodes by distance alone**: a 0.15 m tolerance once left 4 of `beam_01`'s 10 nodes undeformed (`aiz.102`). Combinations are their cases times their factors; load case n is the n-th `DISP` block. A buckling analysis has a step per set of loads (`buckling.load_sets`), each a block under its loads and one per mode; `--combination`/`--case` name a set (`AnalysisOutput.buckling_set()`), and `--mode n` is of that set, the governing one when none is named. `results.json`'s top-level `buckling.modes` are the governing set's only: never label another set's mode with them. A case or combination of a buckling analysis draws its set's first mode unless `--loads` (ISM #5). A combination analysed to second order is drawn from its own run (`second_order[].input_file` and its `.frd`, `deflected_shapes_by_combination`, `surface_fields_by_combination`), never as the sum of its cases (ISM #4).
- `plot.py`: `render()` and `plot()` with PyVista: deformed shapes (viridis), section force diagrams from `results.json` along `section_axes` (moments on the tension side, diverging colours), forces and moments per unit width over surface members from their `surface_fields` (`--field mx`, `nc9`), supports, reactions, loads (on surface members each member's mean load per m² as colour and arrows of load per m² over cells: an arrow a node hid the sliver shell), mode shapes. Quadratic cells are split into linear ones through all their nodes. Draw many things as one mesh: a mesh per member took 39 s on `building_02`.
- `docs/images/make_images.py` makes the pictures of README.md and docs/ from the example models; run it again when a change shows in them.

#### 5b. Report (`src/ifc_structural_mechanics/report/`)
The report of an analysis (`94g.16`, `docs/design/report.md`), written by
`ifc-analysis analyze` and again by `ifc-analysis report`:
- `build.py`: `write_report()` reads `results.json` (`E-REP-001`), names
  members and supports from the IFC file when it is the one analysed (SHA-256,
  `E-REP-002`) and lists what it marks uncertain (`Pset_Uncertainty`,
  `ifc/uncertainty.py`, read from the file, not results.json; 94g.50), writes
  `report.md`, `pictures/` and `tables/*.csv`
- `structural.py`: the Markdown, every number from `results.json`, sections
  by what the results hold; `n/c` for what they lack, never 0
- `pictures.py`: through `visualization/` (`render()`); without PyVista the
  report says why (`W-REP-001`)
- `markdown.py`: front matter, numbers and tables, shared with the wind
  report (`wind/report.py`)

#### 5c. Export to GTCX (`src/ifc_structural_mechanics/export/gtcx.py`)
`ifc2gtcx` and `ifc-analysis gtcx` (`docs/design/gtcx.md`): the domain model as a file
for GRAITEC Advance Design. Its schema is not published, so only what was seen in files
from Advance Design is written, and the rest is refused (`E-GTC`).

#### 6. Configuration (`src/ifc_structural_mechanics/config/`)
Configuration system with three main classes:
- `AnalysisConfig`: Analysis type (linear_static, linear_buckling, modal), solver parameters (`num_modes` for modal)
- `MeshingConfig`: Element sizes, element types per member type
- `SystemConfig`: Paths to external tools (CalculiX, Gmsh)

#### 7. API (`src/ifc_structural_mechanics/api/`)
Public-facing API for users:
- `structural_analysis.py`: Main entry point, `analyze_ifc()`. `results.json` (schema, versioning and changelog in `docs/results_schema.md`, example in `docs/examples/beam_01_results.json`) is the contract with other tools: bump `SCHEMA_VERSION` and add to the changelog when it changes, change the JSON Schema `export/results_schema.json` with it (an autouse fixture in `tests/conftest.py` validates every results.json a test writes, and it rejects keys it does not describe), and regenerate the example. It returns `status: "failed"` with the error in `result["errors"]` for meshing, solver and result-reading failures, and raises `ModelExtractionError` for a file it cannot read

#### 8. CLI (`src/ifc_structural_mechanics/cli/`)
Command-line interface:
- `commands.py`: Click-based CLI implementation

#### 9. Wind (`src/ifc_structural_mechanics/wind/`)
Wind loads from CFD (OpenFOAM, installed apart; the `wind` extra installs PyVista to read its output), being moved in from the research repository `openfoam-wind` (epic `4co`; design, codes BS EN 1991-1-4 + UK NA and ASCE 7-22, `BBIM_Wind` and the decisions in `docs/design/wind.md`):
- `geometry.py`: the surface members and load-transfer surfaces as one STL solid, turned so the wind blows along +x; the CFD sees one surface, so its cells need not follow the members (shells of hundreds of 80 mm plates); `CfdSurface.to_json()` is `members.json`
- `mapping.py`: each CFD face's force shared among the members it overlaps in their planes by area (within a cell of the plane, normals within 60 degrees), else to the nearest member, so the total is exact; binned along each member's own long and short directions (a sliver gets one row of points) into a DISCRETE `IfcStructuralSurfaceAction` per member, in a WIND_W load case marked by `BBIM_Wind` (a second run reuses it, so combinations keep it). A member with no face narrower than two surface cells is `E-WND-003`, a wider one `W-WND-001` (no air reaches it)
- `case.py`: the OpenFOAM case of a direction from `wind/templates` (package data, `@@NAME@@` filled in), domain from the height H widened to at most 3% blockage, cells from L = min(H, twice the narrowest plan width) (surface cells L/48, the map's cell size; levels filled into snappyHexMeshDict), `wind_case.json` recording geometry and settings; directions are bearings the wind comes from, clockwise from true north (`true_north()`: the model context's `TrueNorth`, +y without one; `model_direction()`)
- `backends.py`: `LocalBackend` (`WM_PROJECT_DIR` or `openfoam2606`) and `PodmanBackend` (`opencfd/openfoam-run:2606`) run the case's `Allrun`; `check_convergence()` goes by the force on the building over the last quarter of the iterations (1%), as simpleFoam seldom meets its residual targets on a building
- `codes.py`: design pressures by EN 1991-1-4: `NationalAnnex` has the recommended values, a country's annex subclasses it (`ANNEXES`, by `BBIM_Wind.Code`; `UKAnnex` is BS EN 1991-1-4, its exposure charts traced into `wind/data/uk_na_exposure.json`); k qp(ze) / qm,CFD(ze) on each CFD face, ze by Figure 7.4; site data from `BBIM_Wind` on the analysis model, else the site, each annex naming the properties it needs and those it has no use for; `ASCE7` is ASCE 7-22's directional procedure with the same interface (k 1.6 Kd G qz(ze) / qm,CFD(ze))
- `dynamics.py`: a modal analysis of the analysis model before the CFD (`modal_analysis()`, into the report's `modal/`); the building's n1, the lowest mode moving 10% of the mass sideways (`fundamental()`), says whether it is flexible (`W-WND-007` under 1 Hz, whatever the direction, as ASCE 7-22 defines it), and n1 along each wind (`along_wind()`) is EN's for cs cd
- `internal.py`: internal pressure load cases (`Wind internal +0.2`, `-0.3`): the members the CFD loaded from one side are the envelope (`WindLoads.sides`), each a uniform `IfcStructuralLoadPlanarForce` in global axes, coefficient (`BBIM_Wind.InternalPressureCoefficients`, else the code's, `W-WND-009`) x qp(h) (ASCE qh Kd), the largest of the directions; none without a code (`W-WND-010`)
- `report.py`, `pictures.py`: the report every run writes beside the copy, `<output>_report/` with `report.md` (Markdown, for pandoc), `pictures/` (PyVista from each case's foamToVTK output, in model axes with wind and north arrows; none is `W-WND-004`) and `wind.json` (what `--json-output` prints)
- `run.py`: `wind_load_cases()`, what `ifc-analysis wind` does: a new case directory per direction (a finished one with the same `wind_case.json` is used again, anything else there is `E-WND-011`), loads into a copy written once every direction has them

### Critical Architectural Principles

1. **Unified CalculiX Writing**: The `UnifiedCalculixWriter` is the ONLY system that writes elements to CalculiX input files. Never create parallel element writing systems.

2. **Domain Model as Hub**: All conversions flow through the domain model. IFC → Domain → Gmsh → CalculiX. The domain model is the single source of truth.

3. **Embedded Traceability**:
   - Each domain entity (`StructuralMember`, `StructuralConnection`) carries its own traceability fields: `ifc_guid`, `mesh_entity_ids`, `analysis_element_ids`
   - `StructuralModel` maintains reverse lookup indices (`analysis_element_to_member` attributes results to members)
   - No separate mapping files or mapper objects - traceability is part of the domain model itself
   - Use `StructuralModel.register_mesh_entities()` and `StructuralModel.register_analysis_elements()` to record relationships

4. **Separation of Concerns**:
   - IFC module: Only knows about IFC and domain models
   - Meshing module: Only knows about domain models and FEA formats
   - Converters module: Stateless type conversion utilities

5. **Error Handling**: Custom exceptions in `utils/error_handling.py` (`StructuralAnalysisError`, `ModelExtractionError`, `MeshingError`, `AnalysisError`) maintain context through the pipeline.

6. **Nothing is made up, and nothing is dropped quietly** (`aiz.12`, 2026-10-11). The risk in this tool is a wrong answer that looks right, so:
   - **Never substitute a default for something the file should give** (material, section, thickness, position, load value, load target). Raise the stage's error, with a message that names the entity and says what is missing. `MembersExtractor._create_member()`, `ConnectionsExtractor._create_domain_connection()` and `LoadsExtractor._create_domain_loads()` wrap every failure as "Member/Connection/Load <GlobalId> cannot be analysed. <reason>". The `Extractor` reads every member, connection and load before raising, so one run lists them all: several are one `E-IFC-012` (`several_cannot_be_analysed()`, the parts in `.errors`, an entry per code in `result["errors"]` and `--json-output`); one is raised as it is (94g.45).
   - **Never leave an entity out and carry on.** A model with a member, support or load missing is another structure.
   - **`except Exception` may only re-raise as a typed error.** Put `except <TypedError>: raise` in front of it so an inner message is not wrapped twice. The only exceptions are cleanup (`gmsh.finalize()`, temp files, `__del__`). Results that cannot be read or exported fail the analysis (`ResultProcessingError`).
   - **An approximation the user did not ask for is a warning in the results**, not a log line: `_warn_user()` in the writer, `_warn_model()` in the load writer, `self.warnings` in the extractors (`Extractor._pass_on_warnings()` moves them to `model.analysis_warnings`). One warning for the whole model with a count and the first few ids, never one per member.
   - **Every warning and error has a code** (`94g.12`), `W-<stage>-<nnn>`, registered in `utils/messages.py` with a title and an explanation of what it means and what to do; `docs/messages.md` is generated from it and `tests/unit/utils/test_messages.py` fails if it is stale or a code is unregistered or unused. The call sites pass the code first (`_warn_user("W-SUP-001", ...)`, `_warn_model(model, "W-LOD-007", ...)`, `warning(code, ...)` in the extractors) and `ifc_guids=` with every entity concerned. Stages are grouped so related warnings sit together, numbered most likely first; a new kind takes the next number of its stage, and a code is never renumbered or reused: one no longer given stays registered with `retired=True` (its explanation says what replaced it), and the test fails if it is used. Errors have codes too, `E-<stage>-<nnn>`, in the same registry: every `raise` of a typed error passes `code=` (a wrapper passes on `code=error.code`), the code shows in `str(error)` and in `result["errors"]`, and the test fails on a raise without one. An error about particular entities passes `ifc_guids=` as well (the extractor wrappers add their entity's GlobalId to the inner error's), which goes into `result["errors"]`. A warning that says an entity was left out or something was assumed in its place is an error instead: a joint that joins nothing, a load in axes the item does not have. Regenerate the docs with `python -m ifc_structural_mechanics.utils.messages > docs/messages.md`.
   - **Mocks that say yes to everything hide this.** `mock.is_a.return_value = "IfcX"` makes `is_a("IfcEdge")` true, and a bare `MagicMock` has every attribute. Prefer real `ifcopenshell` entities (see `tests/unit/ifc/test_extraction_fails_loudly.py`), or give the mock a truthful `is_a` and a `spec`.
   - Do not add code paths that detect a test environment. `LoadsExtractor` once returned invented loads when its file was a mock.

## Common Development Patterns

### Adding a New Member Type
1. Extend `StructuralMember` in `domain/structural_member.py` - make sure to pass `ifc_guid` to parent `__init__`
2. Add extraction logic in `ifc/members_extractor.py` - extract and pass `ifc_guid` from IFC entity
3. Update `entity_identifier.py` to recognize the type
4. Add geometry conversion in `gmsh_geometry.py` - call `register_mesh_entities()` after creating Gmsh entities
5. Update `UnifiedCalculixWriter` element type mappings if needed - call `register_analysis_elements()` after distributing elements

### Adding a New Analysis Type
1. Add analysis type definition in `config/analysis_config.py` (`ANALYSIS_TYPES`)
2. Update `analysis/boundary_condition_handling.py` for analysis step writing
3. Update CLI choices in `cli/commands.py`
4. Add tests in `tests/unit/config/test_analysis_config.py`

### Adding a New Load Type
1. Extend `Load` class in `domain/load.py`
2. Add extraction in `ifc/loads_extractor.py`
3. Update boundary condition writing in `analysis/boundary_condition_handling.py`

## Testing Strategy

- **Unit tests** (`tests/unit/`): Test individual classes/functions in isolation with mocks
- **Integration tests** (`tests/integration/`): Test workflows across multiple modules with real IFC files
  - `test_ifc_to_geo.py`: Tests IFC → Gmsh mesh conversion, outputs `.msh` files for inspection
  - `test_building_analysis.py`, `test_physical_group_mapping.py`, etc.: Regression tests for mesh connectivity fixes
- **Validation tests** (`tests/validation/`): Numerical accuracy tests against analytical solutions
  - Tier 1: Direct CalculiX input/output tests (hand-written `.inp`)
  - Tier 2: `test_pipeline_benchmarks.py` — full pipeline (IFC → results) against closed-form beam and plate theory and the Code_Aster references. Add a case here whenever a change touches sections, orientation, supports, joints, shells or loads
- **Test data**: Located in `tests/test_data/`
- **Fixtures**: Common test fixtures in `tests/conftest.py`
- **Slow tests**: A failing one fails CI. End-to-end `building_02` tests are marked `@pytest.mark.slow` and share one analysis through the session fixture `building_02_run` in `tests/conftest.py` (about 15 minutes in total with its three load cases and 17 load combinations, and 3.1 GB of memory). Skip with `-m "not slow"`. **They are CI's to run** (decision 2026-10-31): most development machines do not have the memory, so run `pytest -m "not slow"` locally, commit to `main` and push without a branch or a local slow run, and look at CI's result on that commit. A release is tagged only on a commit whose CI run passed. Pushing a tag `vX.Y.Z` runs `.github/workflows/release.yml`, which refuses a tag other than the version in `pyproject.toml` and `__init__.py` or a commit without a passed CI run, then publishes to TestPyPI and PyPI by trusted publishing.

### Note on Gmsh File Formats
- **`.msh` format (preferred)**: Mesh files used in the production workflow. Fully supported, no external dependencies.
- **`.geo` format**: Gmsh geometry scripts. Modern Gmsh versions may create `.geo_unrolled` files with XAO references that require OpenCASCADE support for reading. Use `.msh` format for testing and inspection instead.

## Dependencies

### External Tools (must be installed separately)
- CalculiX (CCX executable) - finite element solver
- Gmsh (with Python API) - mesh generation
- IfcOpenShell - IFC file parsing

### Python Packages
Core: numpy, scipy, ifcopenshell (0.9.0 or later), gmsh, click (no meshio: the mesh is read through the gmsh API, and so is mshquery's). The lower bounds in pyproject.toml are tested by the CI job `test-lowest-versions` (Python 3.10, uv `--resolution lowest-direct`): raise one when code needs a newer version (gmsh 4.9 has no `gmsh.isInitialized`)
Visualization: pyvista (optional, `viz` extra; `ifc-analysis plot`), 0.45 or later: older ones fail with the VTK pip pairs them with; the same job tests it. CI runs `tests/unit/visualization` under Xvfb in the Python 3.10 job and fails if a picture test is skipped
Dev: pytest, pytest-cov, black, isort, flake8, ruff (pinned), mypy

## Key File Locations

- Entry point script: `src/ifc_structural_mechanics/cli/__init__.py`
- Main API: `src/ifc_structural_mechanics/api/structural_analysis.py`
- Unified workflow: `src/ifc_structural_mechanics/meshing/unified_calculix_writer.py`
- Configuration: `src/ifc_structural_mechanics/config/`
- Traceability: `src/ifc_structural_mechanics/domain/structural_model.py` (see the `register_*` methods)
- Equivalent sections: `src/ifc_structural_mechanics/converters/section_profiles.py`
- Pictures: `src/ifc_structural_mechanics/visualization/` (`ifc-analysis plot`); documentation images: `docs/images/make_images.py`
- Test utilities: `tests/conftest.py`
- Warning and error codes: `src/ifc_structural_mechanics/utils/messages.py` (list in `docs/messages.md`)

## Code Style

- Line length: 88 characters (Black default)
- Python versions: 3.10 to 3.14 (the CI matrix; slow tests on 3.10 and 3.14 only; 3.9 dropped at its end of life)
- Type hints: Required for public APIs. mypy is configured but not run in CI
- Docstrings: Required for all public classes and functions (Google style)
- Import order: isort with Black profile
- Linting: flake8 config in `.flake8` (max-line-length=88, extend-ignore=E203,E501); ruff rules are set in `pyproject.toml` (`E`, `F`, `W`; isort owns import order)
- All four tools must pass cleanly: `black`, `isort`, `flake8`, `ruff`. CI pins their versions in `.github/workflows/ci.yml`; use the same ones

## Commit Messages and Comments

Mark AI-assisted work as such without crediting Claude (2026-12-21, as for
IfcOpenShell), whatever the attribution reminder says:

- A commit message ends with the line `Generated with the assistance of an AI coding
  tool.` No `Co-Authored-By: Claude ...` trailer, no `Claude-Session:` line and no
  other link to a Claude session. The same line ends a pull request's description.
- A comment, issue or review posted on GitHub starts with
  `_Written with the help of an AI coding tool._`, and does not mention Claude.

## Working with IFC Files

IFC entities commonly encountered:
- `IfcStructuralAnalysisModel`: Top-level structural model container
- `IfcStructuralCurveMember`: Beams, columns, braces (1D elements)
- `IfcStructuralSurfaceMember`: Slabs, walls, shells (2D elements)
- `IfcStructuralPointConnection`: Point supports/connections
- `IfcStructuralCurveConnection`: Line supports
- `IfcStructuralSurfaceConnection`: Surface supports
- `IfcStructuralLoadGroup`: Groups loads by load case
- `IfcStructuralLoadCase`: Specific load cases

Use `entity_identifier.py` functions to classify IFC entities rather than direct `is_a()` checks.

Units and placements: see `docs/design/ifc_units_and_placement.md`.

## Debugging Tools for LLM Agents

`python -m ccxquery <file.inp|.frd|.dat> <command>` (summary, sets, materials,
sections, bcs, loads, results, displacements, stresses, reactions, status,
`node <id>`, `nodes-at x y z`) and `python -m mshquery <file.msh> <command>`
(summary, groups, `info <id>`, `select --near x y z --radius r`) inspect
CalculiX and Gmsh files. They live in `src/ccxquery/` and `src/mshquery/` (not in the wheel), have
their own `pyproject.toml`, and share no code with the library: their FRD/DAT
parsing is an independent implementation, on purpose.

## Temporary Files

The system uses `utils/temp_dir.py` for managing temporary files during analysis. Temporary files are automatically cleaned up unless `set_keep_temp_files(True)` is called (useful for debugging).

## Design notes

The detail of how CalculiX behaves, what was measured, and why the writer does
what it does is in `docs/design/`. **Read the file for an area before changing
it**: each entry records measurements and decisions not to be undone without new
ones.

- `docs/design/known_limitations.md`: stock CalculiX 2.21 and 2.23, reactions and
  support moments, U1 elements, section forces and jumps, plausibility,
  `building_01`/`building_02` sizes and memory, self-weight and `--gravity`,
  buckling and modal analysis.
- `docs/design/sections.md`: beam section orientation, equivalent rectangles,
  torsion, profile outlines, eccentric members, openings, plain `IfcFace`, area
  loads, materials with a shear modulus of their own.
- `docs/design/supports.md`: boundary conditions, skew supports and arms,
  equations on shell nodes and knots, elastic and surface supports, support
  displacements, temperature loads, member-side releases, support nodes.
- `docs/design/connections.md`: joints (shared nodes, links, knots, releases,
  hinged edges, line bearings, line joints, spinning members, plane structures,
  mechanisms), distributed and point loads, moments, load steps, combinations,
  reference results.
- `docs/design/ifc_units_and_placement.md`: units declared and undeclared, object
  placements.
- `docs/design/report.md`: the report of an analysis, its sections and rules.
- `docs/design/gtcx.md`: the GTCX format as seen in Advance Design's files, what
  the export writes and refuses.
- `docs/design/plate_sizing.md`: sizing the plates of a steel monocoque for a
  natural frequency by modal energy sensitivity (`scripts/plate_sizing.py`),
  the brief, what was measured on `sliver_shell` and the lessons.

Rules that cut across them:

- Expanded beam and shell nodes have no rotational DOFs: `*EQUATION` on DOF 4-6
  does nothing, `*RIGID BODY` and `*MPC BEAM` are rejected, and the only rigid
  joint is a shared node. Do not use `*TRANSFORM`, `*DLOAD` for distributed
  loads, `OFFSET1`/`OFFSET2`, or CalculiX's CIRC, PIPE and BOX sections.
- Stock CalculiX is the target (2.21 in CI on Ubuntu, 2.23 in its own job); do
  not rely on `patches/`.
- Never run `building_02` finer than 2 m on the development machine.
- After touching joints, supports, shells or loads, check against
  `tests/validation/test_pipeline_benchmarks.py` and the Code_Aster references,
  and compare `moment_imbalance_Nm` as well as `imbalance_N`.
- Supports are never invented or dropped; a hand-built test model needs
  `tests/helpers.fixed_support()`.
- In the writer, place things by position with `_structure_nodes()`, not
  `dict(self.nodes)`; write equations with `_write_equation()` (four terms a
  line); change a section force with `_shift()`.

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:46cd31e7 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   bd dolt push
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->
