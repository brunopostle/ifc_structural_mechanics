# Wind loads from CFD

Status: implemented (`ifc-analysis wind`): geometry, case, solve, map,
the design codes, internal pressure, the modal check, the report and the
pictures. The validation the loads depend on is
[../wind_validation.md](../wind_validation.md); the research scripts behind
it, the wind tunnel analysis and its tables are in the
[`openfoam-wind`](https://github.com/brunopostle/openfoam-wind) repository.

## Decisions

- **The wind tool is part of ISM** (Bruno, 2026-12-22). It uses the ISM
  extractor to read the analysis model. A separate package would depend on ISM
  internals. It goes in `src/ifc_structural_mechanics/wind/`.
- **OpenFOAM is an optional dependency.** The extra `wind` installs the Python
  packages. OpenFOAM itself is not a Python package. The tool runs it in a
  container or from a local installation.
- **Two design codes from the start** (Bruno, 2026-12-22):
  - BS EN 1991-1-4:2005+A1:2010 with the UK National Annex.
  - ASCE/SEI 7-22.

  Each code module is for one edition. The second generation of EN 1991-1-4
  will replace the 2005 edition. It becomes a separate module. The `Code`
  property names the edition.

  The code is a module behind one interface. Other national annexes can be
  added later.

## What the tool does

1. It reads an IFC file that has an `IfcStructuralAnalysisModel`.
2. It reads the site wind data from the IFC file.
3. For each wind direction, it runs a steady CFD calculation in OpenFOAM.
4. It converts the surface pressures into design loads by the rules of the
   chosen code.
5. It writes one `IfcStructuralLoadCase` per direction into a copy of the IFC
   file.
6. It writes a report with the checks, the pressure fields and pictures.

The CLI command is `ifc-analysis wind model.ifc --output model_wind.ifc`. The
tool never changes the input file.

## Inputs come from the IFC file

This follows the standing ISM rule. The IFC file states what is analysed. CLI
options only override values for trial runs, and the report records them.

One file can hold a permanent structure and temporary structures, such as
falsework or a structure for an event. Each has its own analysis model. They
share the site, but the design wind speed is different. A temporary structure
uses a shorter return period or a season (EN 1991-1-6 and the UK NA, or
ASCE 37). Thus the data is in two levels:

- **The site.** The data that is the same for every structure on the site.
  This is on the `IfcSite`.
- **The design situation.** The data that changes with the structure. This is
  on the `IfcStructuralAnalysisModel`. A value here replaces the value on the
  site.

The property set is `BBIM_Wind` at both levels (Bruno, 2026-12-22).

| Level | Property | BS EN 1991-1-4 + UK NA | ASCE 7-22 |
|---|---|---|---|
| Site | Basic wind speed | vb,map (10 min mean, m/s) | V from the map of the risk category |
| Site | Terrain | country or town, distance to the sea, distance into town | exposure B, C or D |
| Site | Orography | site altitude, topography | Kzt, altitude for Ke |
| Site | Directional factors | c_dir per sector | Kd |
| Model | Code | `BS EN 1991-1-4` | `ASCE 7-22` |
| Model | Return period | c_prob from the return period | risk category, or the ASCE 37 factor |
| Model | Season | c_season, or the months of use | ASCE 37 duration |
| Model | Directions | degrees from true north | degrees from true north |

The report gives each value and the level it came from.

The tool turns the directions into model axes with `TrueNorth` of the
geometric representation context. The research code measures the direction
from model x. This is a trap for real sites.

A direction is a bearing: the direction the wind comes from, in degrees
clockwise from true north, as in both codes. Thus 0 is a north wind, which
blows towards the south. `wind/case.py` `model_direction()` gives the
direction it blows in, anticlockwise from model +x, which `cfd_surfaces()`
takes. A context with no `TrueNorth` has north along model +y, as the IFC
schema says. Model contexts that give different directions are an error
(`E-WND-012`). The load case is `Wind <bearing>`. `BBIM_Wind` on it records
`Direction` (the bearing) and `ModelDirection`.

`Directions` is read on the analysis model, else on an `IfcSite`: a list of
bearings or a text of them separated by commas. `--direction` replaces it.
No directions is an error (`E-WND-010`).

## Pipeline

Each stage is a module with a clear input and output.

1. **Geometry** (`wind/geometry.py`, from `tools/ifc_to_cfd.py`). The mid-
   surfaces of the surface members and of the load-transfer surfaces become
   one solid of an STL. The CFD thus sees one surface. Its cells do not
   follow the members. This is necessary for shells of many narrow plates,
   for example plates of 80 x 2000 mm. A patch for each such plate would need
   cells of about 20 mm over the whole shell.

   **Openings are closed in the STL** (4co.12, 2026-12-23). Homemaker cuts
   the windows and doors out of its structural walls (`programme-house`: 22
   openings in exterior walls, most 0.91 x 1.82 m). At surface cells of
   about 0.16 m, snappyHexMesh would mesh the inside of the building through
   them. The result would be the building with every window open: the
   interior walls and floors loaded, and the envelope loaded by the outside
   pressure less a real internal pressure. Both codes take the envelope as
   closed and add internal pressure as separate load cases. The members
   keep their openings in `members.json`, so the map gives the wind on an
   opening to the member round it. An opening that is open in the building
   (an archway into a porch) is closed too: the structural model does not
   say which openings are filled.

   **Surfaces on the ground are left out of the STL** (Bruno, 2026-12-23,
   `geometry.on_the_ground()`). The floor of the CFD domain is at z = 0, or at
   the lowest surface below it. A surface with every corner within 1 mm of the
   floor lies in it. No air is under it. The pressure on its top goes into the
   ground. `examples/blender/sliver_shell.ifc` stands on a baseplate at z = 0:
   4 of its 34 plates got no CFD face (`E-WND-003`, which `--refine` cannot
   change), and snappyHexMesh left faces on 1.67 of its 4.56 m², facing down on
   a gap of no height, with 97 N up on them. Such surfaces get no wind load and
   one `W-WND-003` lists them. A slab on its own at z = 0 (`slab_01`) is on the
   ground: the tests raise it 0.5 m (`tests.helpers.slab_off_the_ground()`).
2. **Case** (`wind/case.py`). The tool writes a complete OpenFOAM case into a
   new directory for each direction. The case templates are package data. The
   domain size, the refinement levels and the inlet profile come from the
   model size and the site data.
3. **Solve** (`wind/backends.py`). A backend runs OpenFOAM: podman, a local
   installation, or a remote machine. The tool checks the residuals and the
   force history. A run that does not converge is an error. The tool then
   writes no loads for that direction.

   Implemented (step 2):
   - The templates are `wind/templates` (package data), from the research
     case. `write_case()` fills in the `@@NAME@@` values: the speed at the
     reference height, z0, k and epsilon at the inlet (scaled from the
     template's 12 and 1.8 at 25 m/s as U² and U³), the iterations and the
     processes. It writes `system/buildingDomain`,
     `constant/triSurface/building.stl`, `constant/members.json` and
     `wind_case.json`, which records the geometry's SHA-256 and the settings.
   - **The domain** (`domain_for()`, `4co.11`) is at least 5 H upstream,
     15 H downstream, 5 H to each side and 6 H high, H measured from the
     ground. The sides and the top are then widened together until the
     building blocks at most 3% of the cross-section (COST 732, Franke et
     al. 2007). The blockage is the frontal area, the union of the
     triangles seen along the wind (counted on a 400-cell grid), over the
     domain's width times its height. The least domain gave 11% for a
     building 100 m across the wind and 5 m high, 3.9% for UWO at 90
     degrees and 2.8% for the box.
   - **The cells** are sized by a characteristic length L, the smaller of H
     and twice the narrowest width of the plan (the least extent in plan
     over directions a degree apart, so a turned building has the same
     cells). The surface cells, which the map takes as its cell size, are
     L / 48. That is H / 48 for a building no taller than half its width
     (the box, UWO and the shed, whose cases are unchanged) and 24 cells
     across the narrowest face of a tower, where H / 48 gave a 10 x 10 x
     100 m tower five. Franke et al. ask for at least 10. L / 48 for the
     tower too would be an estimated million cells, this about 300,000. A plan
     narrower than a tenth of its height and of its length across is a sheet
     (a free-standing wall), and L is then H.
   - The background cells are the surface cells doubled as many times
     (four at least) as brings them nearest H / 3; the edges are refined
     one level less than the surface and a box from L upstream to 3 L
     downstream, L to the sides and above, two levels less, so its cells
     are L / 12. The box once followed H: a tower's box would have been
     millions of cells. The levels are filled into `snappyHexMeshDict`.
     The domain is a whole number of background cells (longer downstream,
     wider on both sides alike, higher at the top).
   - The point in the air is 2 H upstream and H above the top, on the
     background grid and then 0.0371 of a cell off it, which no halving of
     the cells lands on. The probe is 2 H upstream at the top.
   - Measured on UWO at 90 degrees (wind from 180, 4 processes, 400
     iterations): blockage 3.9% to 2.9% took the force along the wind from
     1.4635e5 to 1.4501e5 N (-0.9%) and up from 2.1761e5 to 2.1408e5 N
     (-1.6%), with 303,000 cells instead of 292,000. Less blockage, less
     speed-up past the building: the change is the way it should be. The
     box at 0 degrees has the same domain as before (`box_000_fine`).
   - `wind_case.json` records H, L, the frontal area, the blockage, the
     background cell, the surface level and the surface cell.
   - `--refine N` (`WindSettings.refine`, 0 to 3, `4co.10`) halves the
     surface and edge cells N times more, for a member narrower than two
     surface cells that stands apart (`E-WND-003`). The background cells,
     the domain and the box stay, so each step adds cells near the surfaces
     only (about four times as many on them). A case recorded before the
     setting existed reads as refine 0, so it is used again.
   - A finished case is used again whatever `--processes` it ran on
     (`same_case()`, `4co.14`): the count decomposes the domain, it does
     not change the answer.
   - Not changed (`4co.11` review): the box's 3 L downstream is not
     longer for a long building, whose wake is longer, and prism layers
     stay off (wall functions on snapped cells), for want of a validation
     case that would show either matters.
   - With one STL solid, snappyHexMesh names the patch `buildings`, not
     `buildings_<solid>`: the patch regex is `buildings.*`.
   - `Allrun` meshes, solves (decomposed when there is more than one
     process, then reconstructed, and the processor directories removed) and
     writes the building patch as VTK. A backend runs it: `LocalBackend`
     (`WM_PROJECT_DIR` set, or OpenCFD's `openfoam2606` wrapper) or
     `PodmanBackend` (`opencfd/openfoam-run:2606`, the case as the
     container's home). An application whose log has a FOAM FATAL or no
     `End` line is `E-WND-008`. foamToVTK writes `End: <time>`.
   - **Convergence.** None of the research runs met the residual targets of
     `fvSolution` (1e-4) in 400 iterations, but in all of them the force on
     the building moved by less than 0.3% over the last 100. Thus the test
     is the force: over the last quarter of the iterations it must stay
     within 1% of its final value (`E-WND-009`). A run that meets the
     residual targets has converged.
     The default is 800 iterations (`--iterations`): homemaker's
     programme-house had not settled to 1% in 400; harbor-house settled to
     0.6% in every direction in 800.
   - Each direction's case is a new directory `<work>/<model>_<bearing>`.
     A directory with a finished case of the same `wind_case.json` is used
     again without running. The file's name it records (`source`) is for
     the report only (`4co.22`): `geometry_sha256` says what the CFD saw, so
     a copy or a renamed file uses the case again. The case's
     `constant/members.json` must be the members' as well, as the load
     mapping reads their GlobalIds and axes from it. Any other content is `E-WND-011`: the tool never
     writes over a case.
   - The copy of the IFC file is written when every direction has its
     loads. A failure in one direction writes no file.
   - The packaged case gives the research run `box_000_fine` to four
     figures (6.828e4 N along the wind, 4.967e4 N up), and ISM's reactions
     to the written load case agree with the CFD force.
4. **Pressure source.** The next stage needs only the pressure and the wall
   shear stress on the faces of the CFD surface. Thus wind tunnel tap data or a
   different CFD code can also supply loads.
5. **Code** (`wind/codes/`). This stage converts pressures into design
   pressures. Refer to [Design pressures](#design-pressures).
6. **Map** (`wind/mapping.py`, from `tools/cfd_to_ifc.py`).
   - A face's force is its pressure times its area vector, half the sum of
     the cross products of its corners, as OpenFOAM's `Sf`
     (`read_patch()`). snappyHexMesh leaves faces that are not quite planar.
     VTK's area and normal of such a polygon are a little off: on
     `sliver_shell` some hexagons came out 10% too large, which put the
     faces 0.6% off the CFD's own force (`E-WND-004`). With the area vector
     the faces add up to that force to its last figure.
   - Each CFD face's force goes to the members it overlaps in their planes.
     The share of each member is its area of overlap.
   - A face in an opening of a member goes to that member, at the nearest
     point of its face: the edge of the opening. A window carries its wind
     to its frame. This gives no warning.
   - A face that overlaps no member's outline goes to the nearest member.
     Such a face overhangs a free edge. The nearest is sought first among
     members whose normal is within 60 degrees of the face's; when none of
     those is within a cell, among all of them. On `sliver_shell` a few
     sliver faces on a shell edge lean 75-80 degrees from the plate they lie
     on, 1-4 mm away: going by normal alone sent them to a plate 4.4 m off
     (`W-WND-002`).
   - A face loads only a member whose plane is within one cell and whose
     normal is within 60 degrees of its own. At a fold sharper than that, a
     face near the edge is within both for the plate behind its own as well.
     That plate gets none of it when the face's own plate is under the same
     part of the face, no further from it (to a tenth of a cell) and over 10
     degrees better aligned (`_across_a_fold()`, `mc4h`). Comparing the sign of
     the normals would not do: a member's own z does not say where the air is.
     Plates side by side under one face lie under different parts of it, so
     they still share it. Before this, on a closed shell of triangular section
     22% of the surface also loaded the wall round the corner. The total stayed
     right, but 550 of 851 members seemed to have air on both sides and got no
     internal pressure. On `sliver_shell` (wind from two directions) 356 and 358
     of its 386 plates seemed so and now none does, the overlaps are 1.00 of
     the CFD surface's area instead of 1.28, and some plates' wind force
     changes by up to 74 N; the total is the same.
   - Every face's force goes to a member, so the total stays exact.
     Very small shares, under 0.05 N where a face just reaches over a seam
     onto the next member, are kept and not dropped (decision 2026-12-23):
     dropping them would make the total inexact, and they only crowd a
     plot of the loads.
   - The forces of each member are summed in bins along its own long and
     short directions. A member gets ceil(length / bin) bins along and
     ceil(width / bin) across. A narrow plate thus gets one row of points
     along its middle. A square grid would put points off a narrow plate.
   - Each bin becomes one `IfcStructuralLoadSingleForce` at the centroid of
     the area that carried it. A bin whose centroid is off the member's face
     (in an opening, or past a re-entrant corner) is written as its pieces,
     each where it is, so no bin is moved across an opening. The forces are in a DISCRETE
     `IfcStructuralSurfaceAction` of each member.
7. **Check** (from `tools/check_roundtrip.py`, `4co.10`). The copy is
   written as `<name>.partial.ifc`, read back as an analysis reads it, and
   each wind load case's force and moment about the origin are worked out
   from its actions by `load_case_totals()` (`ifc/load_totals.py`, a route
   apart from the writer). The force must be within 0.1% of the largest
   component of the CFD's pressure force, and the moment within the largest
   force times half a bin of the CFD's moment (the forces function object's
   CofR is the origin, and the CFD frame is the model's turned about z
   through it, so both turn back as vectors). Otherwise `E-WND-014` and no
   file; else the copy takes its name. On harbor-house the forces agreed to
   3 N in 106 kN and the moments to the force times 0.004 m (0.5 m bins).
   The other half, the file against what the solver is given, is
   `load_conversion` (`W-LOD-014`) of every `analyze`: the wind command
   does not run the analysis, which would take as long again.
8. **Write.** Each load case is VARIABLE_Q, WIND_W. The property set
   `BBIM_Wind` on the load case records the source, the direction, the
   factor, the bin size, the distribution (`DISCRETE` or `UNIFORM`) and the
   tool version. A second run replaces the load cases of the first run. Thus
   load combinations that refer to them stay correct.
   A load case is matched by its `ModelDirection`. One of a direction not run
   again is kept as it was (combinations may use it), and `W-WND-012` names
   it, the version that wrote it and the combinations it is in (`4co.26`,
   Bruno 2026-12-27: warn rather than remove). Measured on the box run at 270
   and 0, then again at both: the same 432 entities, no relationship or group
   left empty. A change of true north moves a bearing's model direction, so
   it too leaves the old case, under the same name, with the warning.
9. **Uniform, opt-in** (`--uniform`, `4co.24`, Bruno 2026-12-25). Each
   member's binned force becomes one CONST `IfcStructuralLoadPlanarForce`
   in GLOBAL_COORDS, TRUE_LENGTH: its force divided by its face less its
   openings (`mapping.uniform_loads()`), the form of the internal pressure
   cases, for tools that read no discrete loads on surfaces (ifc2ca,
   `4co.21`). Each member's force and the total stay exact; each force
   moves to its member's centroid. The check (step 7) then holds the file's
   moment to the uniform loads' own, to 0.1% of the force times the
   furthest centroid, and how far that is from the CFD's moment is
   `W-WND-011`, with the members whose own moment about their centroid (the
   binned loads') is largest: that is what the uniform pressure leaves out of
   each member's own design. The report's Checks has a table of it, and
   wind.json each member's pressure, area, centroid and own moment.

Pressure fields and pictures do not go into the IFC file. This follows the
ISM rule that results are not written into the IFC file. They go into the
report.

## Design pressures

The CFD gives a mean pressure coefficient Cp at each face. It refers Cp to the
mean velocity pressure at a reference height. Each code then gives the design
pressure in a different way.

**EN 1991-1-4 and its national annexes** (`wind/codes.py`, `4co.4`).

- The design pressure on a CFD face is k x qp(ze) / qm,CFD(ze) x p,CFD:
  the CFD's mean pressure referred to its own mean velocity pressure at
  ze, 1/2 rho U(ze)^2 of its inlet profile (U(z) = Uref ln((z + z0)/z0) /
  ln((Zref + z0)/z0), rho 1.225, OpenFOAM's `atmBoundaryLayerInletVelocity`),
  times the code's peak velocity pressure there. The CFD's speed thus does
  not matter, but its z0 must be the site's: with a code, the CFD's z0 is
  the terrain category's unless `--roughness` gives another.
- k is the peak factor, 1.25 since 2026-12-24 (first 1.2), from the UWO/NIST
  data (`openfoam-wind` validation, sections 5 and 6); 1.25 is the 95th
  percentile of the factor needed on seven buildings (see Warnings and
  errors). It is not the code's, so the report declares it and where it
  comes from (`peak_factor_basis`), and each load case carries
  `BBIM_Wind.PeakFactor`.
- **National annexes** (Bruno, 2026-12-23: structured for any country's).
  `NationalAnnex` is EN 1991-1-4:2005+A1:2010 with its recommended values
  and procedures, each a method or attribute citing its clause: c_dir,
  c_season, c_prob (4.2), cr and kr (4.3.2, Table 4.1), co (4.3.3), Iv and
  kI (4.4), qp and rho (4.5), ze (7.2.2). A country's annex is a subclass
  replacing what it changes, found by `BBIM_Wind.Code` in `ANNEXES`: `EN
  1991-1-4` is the recommended values, `BS EN 1991-1-4` the UK's
  (`UKAnnex`, below). Another code is `E-WND-016`. Each annex says which
  `BBIM_Wind` properties it needs and which it has no use for
  (`required`, `not_used`); one it has no use for is an error
  (`E-WND-015`), not left out quietly.
- **The UK National Annex** (`UKAnnex`, 4co.4, the NA's simpler treatment
  as SCI P394 (Hughes 2014), Section 5, gives it): qp = 0.613 (vmap c_alt
  c_dir c_season c_prob)^2 c_e c_e,T.
  - vmap is `BasicWindVelocity`, the map's speed at 10 m above sea level.
  - c_alt = 1 + 0.001 A (10 / zs)^0.2 with zs = 0.6 h, and 1 + 0.001 A
    when zs < 10 m (NA.2.5).
  - A, the altitude of the ground in front of the building, comes from the
    IFC's own attributes where it can (Bruno, 2026-12-23), none of which
    needs `IfcMapConversion`. In order:
    1. `BBIM_Wind.SiteAltitude`, which states it outright, as on a sloping
       site.
    2. `Pset_BuildingCommon.ElevationOfTerrain` (IFC4.3).
    3. The `IfcBuilding.ElevationOfTerrain` attribute (IFC4, deprecated in
       IFC4.3 for the property).
    4. `IfcSite.RefElevation`, the altitude of the site's datum, less the
       height of the site's origin in the model, plus the CFD's ground.

    ElevationOfTerrain is "the minimal terrain level around the foot print
    of the building", which can be lower than the ground in front of it: a
    little less c_alt. Buildings that give different values need
    `SiteAltitude` (`E-WND-015`). Lengths are in the project's unit. The
    run prints which one it used. No standard property set has the other
    site data (terrain, return period, distances to the sea and into town,
    displacement, orography): `Pset_OutsideDesignCriteria`'s wind is for
    HVAC design, so `BBIM_Wind` holds them.
  - c_dir is Table NA.1 by 30 degree sector unless `DirectionalFactors`
    gives others. c_prob and c_season are the EN's.
  - c_e is Figure NA.7 at z - h_dis and the sector's `DistanceToShore`
    (km). c_e,T is Figure NA.8 at the sector's `DistanceInTown` (km), and 1
    under 0.1 km into town or with none (P394 Stage 9). The two charts are
    in `wind/data/uk_na_exposure.json`, traced from P394's Figures 5.9 and
    5.11. They are log grids of 20 points a decade, read bilinearly in log
    d and log z. They are within 0.003 of the traced contours, and within
    0.5% of P394's worked example and the RWDI ENcalculator. The traces and
    the script that makes the grids are not in the repository (Bruno
    checked them, 2026-12-23).
  - h_dis is the sector's `DisplacementHeight`, at most 0.6 h. With
    displacement, z - h_dis is not taken below 0.4 h (EN A.5, P394 Figure
    5.4). In country terrain h_dis is 0 (NA.2.11), so a displacement there
    is an error.
  - Orography: qp(o) = qp [(c_alt(o) / c_alt) (co + 0.6) / 1.6]^2 (P394
    Stage 17), with `OrographyFactor` co and `OrographyBaseAltitude` for
    c_alt(o). It holds up to h = 50 m. Above that the NA's roughness factor
    treatment is needed, which the tool does not have (`E-WND-017`).
  - The CFD's z0 is chosen for each direction: 0.3 m (EN category III)
    when the wind comes over town, else 0.05 m (II). It sets only the shape
    of the inlet profile. The design pressure is the charts' at each ze.
  - The UK uses separate size and dynamic factors cs and cd. Here both are
    1: the CFD loads every face with its own pressure.
  - Test: P394 Figure 9.2 (Sheffield, vmap 22.1, A 105, h 27, twelve
    sectors with displacement, town and sea distances). Each sector's qp is
    within 0.9% of the sheet once its rounding of c_alt from 1.095 to 1.1 is
    allowed for. The sheet reads the charts to 0.01.
- **ze** (7.2.2, Figure 7.4). A windward wall is a CFD face within 30
  degrees of vertical that the air presses on (positive pressure): for a
  building of any shape that is the code's zone D. Its ze is h for h <= b; b
  below b and h above for b < h <= 2 b; for h > 2 b, b in the lowest b, h in
  the top b and between them the top of its strip, the strips as high as
  the load bins (0.5 m). Every other face has ze = h (7.2.2 Note's
  recommended value). h is from the ground to the top, b the width across
  the wind.
- Checked against a hand calculation (terrain II, vb,0 25 m/s, z 10 m: qp
  918.86 Pa) and Figure 4.2 for each terrain category (ce within the 0.05
  the chart can be read to; at 100 m 4.42, 4.30, 4.01, 3.45, 2.93 for 0 to
  IV).
- The inputs, `BBIM_Wind` on the analysis model, else the site: `Code`;
  for EN 1991-1-4, `BasicWindVelocity` (vb,0) and `TerrainCategory` are
  needed (`E-WND-015`); for BS EN 1991-1-4, `BasicWindVelocity` (vmap),
  `DistanceToShore` and the altitude (`SiteAltitude` or the IFC's own, as
  above), and `DistanceInTown`,
  `DisplacementHeight` and `OrographyBaseAltitude` as above; `OrographyFactor` (co), `DirectionalFactors` (twelve, for
  the sectors centred on 0, 30, ... 330 degrees from true north),
  `SeasonFactor` and `ReturnPeriod` (years) take the annex's value when not
  given (EN: 1.0, 1.0, 1.0, 50 years). The run prints each value and the
  entity it came from. Without `Code` the loads are the CFD's mean
  pressures times `--factor`, as before.
- The load case's `BBIM_Wind` records `Code` and `PeakFactor`; its
  Description vb and qp(h). The check of step 7 compares the file with the
  faces times their factors (the CFD's moment no longer applies).

**ASCE 7-22.**

- The design pressure is qz x Kd x G x Cp.
- qz comes from the 3 s gust speed V. It is already a gust value, as qp is in
  EN.
- The windward wall uses qz at its height z. The other surfaces use qh at the
  mean roof height.
- G is 0.85 for a rigid building. A flexible building (n1 < 1 Hz) uses Gf.
- The design pressure from the CFD is k x Cp x G x qh, with Kd as the code
  gives it.
- EN's k is not valid for ASCE. `openfoam-wind`
  `tools/uwo_peaks_asce.py` and `tools/uwo_peak_table_asce.py` calibrate k on
  the same UWO data (results in `docs/results/uwo_im_peaks_asce.txt`). The
  zones are those of Figure 27.3-1. The peak is the expected peak in one
  hour, because ASCE 49 refers peaks to one hour. qh / qm is 2.25 at eave
  height (exposure C, Durst ratio 1.52, z0 0.03 m). Thus G x qh / qm is 1.91.
  EN has 2.17.
- The factor k needed is 1.15 to 1.60 in all zones except one. Zone R2 (roof,
  h/2 to h from the windward edge) needs 1.87 with the wind along the ridge.
- The factor is larger than EN's for three reasons. G = 0.85 reduces the
  load. The one-hour peak is larger than the 10-minute peak. qh / qm is a
  little larger than qp / qm, which works the other way.
- The code's own Cp x G x qh is up to 40% less than the measured zone peaks
  on the roof (R1, R4). Thus k = 1.6 gives loads larger than the code in
  most zones.
- **Decision: k = 1.6** (Bruno, 2026-12-22). It covers all zones except R2
  with the wind along the ridge. There it is 15% less than the peak. k = 1.9
  covers all zones.
- The calibration took Kz of exposure C with 7-16's constants (2.01, alpha
  9.5, zg 900 ft). Only Kz(h) / Kz(10 m) enters it, which 7-22's constants
  change by 0.04% at the UWO eave height. k stands.

**ASCE 7-22 in the tool** (`wind/codes.py` `ASCE7`, `Code` `ASCE 7-22`,
4co.5, 2026-12-23):

- w = k Kd G qz(ze) / qm,CFD(ze) x p,CFD, k = 1.6. qz = 0.613 Kz Kzt Ke V^2
  (26.10-1 in SI, Pa with V in m/s). In 7-22, Kd is in the pressure (27.3-1),
  not in qz.
- Kz = 2.41 (z / zg)^(2 / alpha), z held to 15 ft..zg (Table 26.10-1
  footnote), with 7-22's Table 26.11-1: alpha 7.5, 9.8, 11.5 and zg 3280,
  2460, 1935 ft for B, C, D. The printed Table 26.10-1 keeps 7-16's values
  for D, for C up to 120 ft and for B up to 30 ft, up to 0.014 from the
  formula either way. Example 5.12 of *Structural Load Determination: 2024
  IBC and ASCE/SEI 7-22* uses the formula (Kz 0.68 at 28.5 ft, where the
  table gives 0.69), and it is the test: V 105 mph, exposure B, qz at eight
  heights to 142.5 ft within the 1% of its two-figure Kz. The values come
  from the ICC's slides "Demystifying Loads for Building Officials" (2024
  IBC and ASCE 7-22) and secondary copies of Table 26.11-1; the tool has no
  copy of the standard. Check against one before relying on it.
- Ke = exp(-0.0000362 zg), zg the ground's altitude in feet (Table 26.9-1),
  from `SiteAltitude`; 1 without it, as 26.9 permits in all cases (Ke <= 1
  above sea level). Denver, 5280 ft: 0.83, as published.
- Kzt is `TopographicFactor`, one value for the building (else 1). 7-22's
  Kzt varies with height; give the largest.
- Kd is `DirectionalityFactor` (else 0.85, Table 26.6-1 for a building's
  main wind force resisting system). G is `GustEffectFactor` (else 0.85, a
  rigid building, 26.11.1). A flexible building (n1 < 1 Hz) needs Gf from
  the file until step 6 reads n1 from a modal analysis.
- ze: the windward wall (as for EN, a face within 30 degrees of vertical
  under pressure) takes its own height, 15 ft or more; every other face h.
  h is the top of the building, not the mean roof height of a pitched roof:
  qh is then a little larger than the code's.
- The CFD's z0 is the commentary's typical value of the exposure (Table
  C26.7-1): 0.3 m for B, 0.02 m for C, 0.005 m for D. As for the UK, it sets
  only the shape of the inlet profile.
- `ReturnPeriod`, `SeasonFactor`, `DirectionalFactors`, `OrographyFactor`
  and the UK's properties are errors with `ASCE 7-22` (`E-WND-015`): V
  comes from the map of the risk category. The ASCE properties are errors
  with the EN codes.
- The report gives V, Kd G and qh; the load case records `Code` and
  `PeakFactor` 1.6.

**Internal pressure** (4co.6, Bruno 2026-12-25; `wind/internal.py`). The
CFD has the air outside a closed building only, so the codes' internal
pressure is load cases of its own, one per coefficient: `Wind internal +0.2`
pushing the envelope out, `Wind internal -0.3` pulling it in (WIND_W,
`BBIM_Wind.Source` `Internal`). The tool does not combine them with the wind
directions: that is for the file's load combinations.

- **Coefficients**: `BBIM_Wind.InternalPressureCoefficients` on the analysis
  model or the site, one positive and one negative, one of them, or 0 for
  none (`E-WND-015` otherwise). Without it, the code's for an enclosed
  building with no dominant opening, `W-WND-009`: EN 1991-1-4 7.2.9 (6) Note
  2 cpi +0.2 and -0.3 (BS EN the same), ASCE 7-22 Table 26.13-1 GCpi +-0.18.
  A dominant opening's cpi (EN 7.2.9 (3), 0.75 or 0.9 cpe at the opening)
  is direction by direction and is not worked out; give it in the property.
- **Pressure**: coefficient x qp(zi), zi = h (EN 7.2.9 (8): the largest ze
  of the faces with openings, h for a building no taller than wide), ASCE
  qi = qh times Kd (27.3-1). qp(h) differs by direction (c_dir, terrain), so
  the cases take the largest of the directions run, and the report says which.
  No peak factor k: cpi is the code's own coefficient. Times `--factor`.
  Without a code there is no qp to start from, so no cases (`W-WND-010`).
- **Envelope**: the members the CFD loaded from one side. Each face's normal
  points out of the air, so the side the air is on is the outside; the map
  adds each member's face area on its +z and -z sides (`WindLoads.sides`)
  over the directions. A member with air on both sides (canopy, parapet,
  free-standing wall) has the internal pressure on both or none and gets no
  load. A member whose other side has at most 10% of its face area
  (`ONE_SIDED`, an eave's overhang) is taken as envelope, the whole of it,
  which overstates the load on the overhang. Members on the ground are not in
  the CFD and get none. Checked on OpenFOAM's own faces of the closed box of
  the `test-openfoam` job: five members, all one-sided, facing out.
- **Loads**: one CONST `IfcStructuralLoadPlanarForce` per envelope member in
  GLOBAL_COORDS, TRUE_LENGTH, pressure times the outward normal: the form
  ifc2ca and any tool reading uniform area loads read the same way, with no
  local axes to agree on. The written file is read back and each case's
  force and moment compared with pressure times each member's whole face at
  its net centroid (`E-WND-014`); a closed envelope's force is nearly nothing,
  a box with no floor lifts by the roof's area.
- **Openings** (`4co.25`, 2026-12-27): the pressure acts on each member's
  whole face, openings included. The openings are closed in the CFD and the
  outside wind on a window goes to the member round it, so the inside
  pressure on the window must too, or a glazed wall would carry the wind
  pushing in and not the pressure pushing out. Until then it was the face
  less its openings, which left out the internal load on every window. A
  planar force acts on the face less its openings (`load_totals`), so the
  member's force is written as pressure times whole face over net face
  (`EnvelopeMember.scale`) over its net face: its force is exact and moves
  to its net centroid, as with `--uniform`. `wind.json` gives both areas.
- **Reruns**: a case of the same sign keeps its GlobalId (combinations keep
  it) with its actions replaced; one of a sign no longer given is removed.

**Friction.** OpenFOAM's `wallShearStress` gives the tangential force. The map
stage adds it to the pressure force.

## The report

Every `ifc-analysis wind` run writes a report beside the copy, in
`<output>_report/` (`--report` to put it elsewhere): `report.md`, its
pictures in `pictures/`, and `wind.json` with the same numbers, which
`--json-output` prints (`wind/report.py`). Markdown, so that pandoc or any
converter turns it into PDF or Word (Bruno, 2026-12-23). A rerun replaces the
report, `wind.json` and the pictures. `pandoc report.md -o report.pdf
--pdf-engine=xelatex` and `pandoc report.md -o report.docx` need nothing more:
the report opens with pandoc metadata (`_front_matter()`) giving the paper,
US Letter for ASCE 7-22 and A4 for every other code and for none (`papersize`;
pandoc's own default is Letter), margins of 20 mm or 0.75 in (`geometry`;
LaTeX's default ones left a third of the page empty), pictures as wide as
the text (`\setkeys{Gin}{width=\linewidth}`), and
`\usepackage{float}` with `\floatplacement{figure}{H}` (`header-includes`), as
LaTeX otherwise floats the pictures away from their headings (Bruno,
2026-12-24). Its sections:

- **Summary.** Each direction's load case, force and moment as the written
  file states them, how far the force moved at the end, and whether the CFD
  case was run or reused.
- **Design wind.** Where each `IfcSite` is (Name, RefLatitude,
  RefLongitude, RefElevation; `case.site_locations()`) and where the model's
  +y points from true north. The code and its formula, each `BBIM_Wind`
  value and the entity it came from, and per direction vb or V, qp(h) or qh,
  h, b and the CFD's z0. Then the code's factors at h of each direction
  (`terms()` of each code: c_alt, c_dir, c_season, c_prob, c_e, c_e,T and
  qp(o)/qp for the UK; c_dir, c_season, c_prob, co, cr, Iv for EN; Kz, Kzt,
  Ke, Kd, G for ASCE), so that a reader can check vb and qp(h) by hand; they
  multiply back to them (tests). `wind.json` has the same: `sites`,
  `true_north_deg` and each direction's `factors_at_height`. Without a code
  it says the loads are mean pressures times the factor, not design loads
  unless that factor makes them so.
- **CFD.** Solver and settings, and per direction H, L, frontal area,
  blockage, cell sizes and the case directory.
- **Internal pressure.** The coefficients and where they come from, qp(h)
  and its direction, each case's pressure, the envelope's members and area.
- **Checks.** The round trip of step 7, CFD against file, force and moment
  (and the internal cases, pressure against file); the warnings, each once
  with the directions it came from.
- **Pictures**, below.
- **Limits.** The validation the loads depend on, what they do not include
  (torsional cases, dominant openings, friction, dynamic response,
  surroundings, cladding, mesh study), the status of CFD in the codes, and
  what the engineer must still check.

## Pictures

The pictures let the engineer check by eye that the CFD model is the
building. They also show that the flow and the pressures look right. The
report has these pictures for each wind direction (`wind/pictures.py`):

- Cp on the surfaces, from upwind and from downwind (RdBu_r, symmetric at
  the 99th percentile of |Cp|, so a few corner faces do not wash it out).
- The wind speed in a vertical plane along the wind, through the middle of
  the building, and in a horizontal plane at half its height. The planes are
  cut to a box from one building size upstream to three downstream, and
  their cells keep their own values (`foamToVTK -no-point-data`).
- Streamlines from a rake upstream. Their colours stop at the fastest cell:
  interpolation in polyhedral cells gives speeds faster than any cell.
- The design pressure on each CFD face, the mean pressure times its design
  factor (and `--factor`): what the load case's forces were binned from. Not
  `ifc-analysis plot --loads`, whose arrows at every node are unreadable on
  a building (14,000 on harbor-house); the round trip in Checks ties this
  picture to the file.

They are worked out in the CFD frame (wind along +x) and drawn in the model's
axes, with an arrow for the wind and one for true north above the building,
on the side every view is seen from. The plan view is turned so that the
wind runs left to right; the N arrow shows where north is. About 7 s a
direction on sliver_shell (124k cells).

A picture that cannot be drawn is a warning of its direction (`W-WND-004`):
no display for PyVista (run under `xvfb-run`), or no `internal.vtu`. The load
cases are written all the same. CI runs `tests/unit/wind` in the Xvfb job,
the only one with PyVista, and fails if a test skips there.

For a simple shape, a picture could also show the zones of the code (EN A to
E and F to I, ASCE Figure 27.3-1) over the CFD Cp. This is an option for
later, because the code zones have no meaning for a complex shape.

## Asymmetric and torsional load cases

The wind pressure on a building is never fully even. A gust can hit one half
of a face and not the other half. This turns the building about its vertical
axis. A mean pressure field does not show this, because the gusts average out.
Both codes add load cases for it:

- **ASCE 7-22, Figure 27.3-8.** For buildings, the code gives four cases.
  - Case 1: the full pressures in each principal direction.
  - Case 2: 75% of Case 1, moved sideways by 15% of the building width. This
    gives a torsion moment.
  - Case 3: 75% of the pressures of both principal directions at the same
    time.
  - Case 4: 75% of Case 3, with a torsion moment as in Case 2.
- **EN 1991-1-4, clause 7.1.2.** Remove the pressure from the parts of the
  surfaces where it helps the structure. For buildings, this gives a torsion
  load case. The UK NA gives an eccentricity.

The CFD gives Case 1 for each direction. The tool can make the other cases
from it. For example, it can scale the forces up on one side of the centre of
the face and down on the other side, so that the total force is 75% and the
resultant moves by the eccentricity. These cases matter most for buildings
with a soft torsional system, for example a core at one end.

**Status: later** (Bruno, 2026-12-22). The first version writes Case 1 only.
The report must say that the asymmetric and torsional load cases are not
included.

## Status of CFD in the codes

- EN 1991-1-4 (clause 1.5) permits proven or properly validated numerical
  methods. The draft revision (FprEN 1991-1-4:2024) adds an annex about wind
  tunnel tests and numerical simulations. Check its final text.
- ASCE 7-22 does not list CFD as a procedure. Its commentary on Chapter 31
  requires peer review, and verification and validation, for CFD loads. ASCE
  49 applies to CFD as a numerical wind tunnel.

The report must state the validation that the loads depend on. It must also
state which checks the engineer must still do.

## Warnings and errors

The messages use a new stage `WND` in `utils/messages.py`. Examples:

- A member with no CFD face on it has one of two causes. No air reaches it,
  as for a floor inside a closed building. Or it stands alone and is smaller
  than the CFD cells, so the CFD does not see it. The CFD output cannot tell
  these apart. The geometry can, now that openings are closed (4co.13,
  2026-12-23): a member is inside when a ray from the middle of its face in
  each of 64 directions meets another surface of the STL, or the ground for a
  ray pointing down (`mapping.enclosed()`). `harbor-house` has interior wall
  stubs 0.15 m wide, under two surface cells of 0.23 m: all 146 interior
  walls and floors are found inside, and none of its 101 exterior walls and
  roofs.
  - A member inside the building is a warning (`W-WND-001`), whatever its
    size. It gets no wind load.
  - Any other member narrower than two surface cells is an error
    (`E-WND-003`). Make the cells smaller (`--refine`).
  - A larger member is a warning (`W-WND-001`).

  A narrow plate inside a shell is not affected. The faces of the shell
  cover it.
- A run that does not converge is an error.
- A building outside the calibration range of the peak factor is a warning
  (`W-WND-005`, 4co.16, 2026-12-24). The range comes from the data, not a
  guess: `openfoam-wind` validation section 6 runs the calibration of k on
  seven UWO/NIST buildings (open country, 1:100; eaves 12 to 40 ft, plans
  40 x 62.5 to 160 x 250 ft, roofs 1/4:12 and 1:12; data sets ou1 ii1 ox1 jn1
  ik1 im1 jp1, about 1.5 GB each from NIST).
  - k = 1.2 (EN) is enough in 88 of 98 building, sector and zone cases
    (all but side wall zones B and C); the others need up to 1.34, and jp1's
    leeward roof (I) 1.49. k = 1.25 is enough in 94 of 98: the four others
    are jn1 along the ridge E 1.34 and D 1.28, jp1 across G 1.27 and I 1.49,
    so the loads fall short by up to 7%, 16% in jp1 I (counted from
    `docs/results/uwo_buildings/<set>.txt`). k = 1.6 (ASCE) is enough in 86
    of 94; the most
    needed is 1.87 (R2 of im1 and jp1, already known for im1).
  - The factor needed does not follow h/b: jn1 (h/b at most 0.30) needs as
    much as jp1 (up to 1.0). The scatter between buildings is that of one
    estimate: mirror-image wind angles of a symmetric building give zone
    peaks a median 5% apart, 12-17% apart in one pair in ten.
  - Thus no limit inside the database can be justified, and the warning is
    for a building outside it: higher than 14.2 m (the top of the CFD
    surfaces above the ground, against ox1's ridge, 40 + 80/12 ft), more
    than 1.04 times as high as its narrowest plan width (jp1's ridge over its
    40 ft width), or a sheet with no plan width (`codes.outside_calibration()`).
    The tool measures to the top of the surfaces, not the eaves, so the
    limits are the buildings' ridges. Only with a code: the mean CFD
    pressures have no k.
  - Not checked: steep roofs, open or partly open buildings, and terrain
    other than open country (the database's suburban sets were not run).
    The report's Limits say so.
  - EN's k is 1.25 (Bruno, 2026-12-24: "1.25 is ok as long as it is
    declared"), the 95th percentile. The report's Design section declares it
    as the tool's choice with these counts, and the Limits give the
    shortfalls. ASCE's 1.6 is unchanged (its 95th percentile is 1.63).
- A flexible structure is a warning (`W-WND-007`, `4co.17`, 2026-12-24).
  `ifc-analysis wind` runs a modal analysis of the analysis model itself
  before the CFD (Bruno's choice over reading an earlier run), ten modes,
  the mass of its materials, the mesh of `BBIM_Meshing` or the defaults,
  into the report's `modal/` (`wind/dynamics.py`).
  - Never a failure (Bruno, 2026-12-24): a flexible building is a common
    state in design development, and the full wind loads and analysis are
    needed to iterate the design. A modal analysis that fails (a model that
    cannot be analysed yet), finds no mode or no mass is `W-WND-008` and
    the run goes on: the loads do not depend on it.
  - The lowest mode is often not a sway: the box's is its roof bouncing at
    5.0 Hz, its first sway along x mode 2 at 6.7 Hz (31% of the mass). So n1
    is the lowest mode that moves at least 10% of the mass sideways
    (`SWAY_MASS_FRACTION`; effective mass Gx^2 + Gy^2, Gx and Gy the
    participation factors). 10% is a choice: a building's first sway
    usually moves well over half its mass, the box's shell walls 31%.
    Mechanism modes are passed over, and their `W-CHK-003` passed on.
  - Flexible is n1 under 1 Hz for the building, whatever the wind's
    direction: ASCE 7-22 26.2 defines a flexible building by its
    fundamental frequency. A first rule per direction (n1 along each wind)
    called `sliver_shell` rigid for winds across its 0.39 Hz sway (along
    them the sway moves under 10% of the mass). One warning, the same on
    every direction, saying what the code asks: EN 1991-1-4 6.3 cs cd by
    Annex B or C (UK: the National Annex), ASCE 7-22 26.11.5 Gf.
  - EN's cs cd needs n1 along the wind (n1,x): the report's Checks give it
    for each direction, the lowest mode with 10% of the mass along it
    (participation G cos + G sin).
  - None of the ten modes sways and all are under 1 Hz: not known,
    `W-WND-008` as well. All above 1 Hz with no sway among them: the sway is
    higher, not flexible.
  - `sliver_shell` (20 t): n1 0.392 Hz, mode 1, flexible; along the winds
    from 120 and 300 degrees n1 is mode 3, 1.85 Hz. The box: rigid. These
    are on the default 1 m mesh (the file has no `BBIM_Meshing`), coarse
    for its sliver plates: `--analysis-type modal` gives n1 0.363 Hz at
    0.5 m and 0.355 Hz at 0.25 m (2026-12-25, `sx5h`). A model whose n1
    matters should state a finer `BBIM_Meshing.MeshSize`.
  - The mass is the materials'; finishes and imposed load lower n1, which
    the warning and the report say. Not done: the codes' cs cd or Gf
    themselves, and vortex shedding (EN Annex E).
- A change in total force above a limit between two mesh levels is a warning
  (`W-WND-006`, `4co.18`, 2026-12-24). The check is optional
  (`--mesh-check`) because it runs a direction again on four times the
  surface cells. The direction of the largest design force is run again with
  `refine` one more (the surface and edge cells halved, the background, the
  box and the domain as they were; `<case>_refine<N>` beside its case, used
  again as any case). The mean CFD pressure forces of the two, with no
  factor, are compared as vectors: the change is |F_fine - F| / |F|. Over
  5% (`run.MESH_CHANGE_LIMIT`) is the warning. 5% was proposed when the
  check was planned, not measured; openfoam-wind found +12% on UWO between
  0.42 and 0.21 m cells, which it would flag. The loads
  stay those of the coarser cells: the user chooses whether to run again
  with `--refine 1`. Only one direction: the others are taken to behave
  alike, as the report's Limits say. The report's Checks give both forces
  and the cells (`### Mesh`), `wind.json` its `mesh_check`.

## Surroundings

CFD can include the shielding and channelling from nearby buildings. The
codes do not let you rely on shielding unless it is permanent. Thus
surroundings are opt-in. They come from `IfcBuilding`s and
`IfcGeographicElement`s outside the analysis model. They take no load. The
report names each one.

## Tests

- The code modules are tested against published worked examples. These tests
  do not need OpenFOAM.
- The map stage is tested with synthetic CFD faces.
- One end-to-end test runs OpenFOAM (`4co.15`,
  `tests/integration/test_wind_openfoam.py`): one direction of the
  research's closed 10 x 20 x 10 m box (`tests/test_data/wind_box.ifc`),
  400 iterations, through to the written file, its read-back check and the
  report's pictures. It is marked `slow` and `openfoam`, skips where there
  is no OpenFOAM, and CI's job `test-openfoam` runs it with OpenCFD's image
  under podman and fails on a skip; the other jobs' slow runs leave it out.
  A raised `slab_01` was tried first: a flat sheet's cells follow its 1 m
  height, so it made 440k cells, more than the box.
- `examples/blender/sliver_shell.ifc` (420 plates, 386 of them 8 mm
  slivers) ran end to end in four directions (2026-12-23): about 5 minutes
  a direction with 4 processes, 124k cells. Then a minute to map the
  pressures and analyse all four, in 1 GB. The solver's loads matched the
  IFC and the CFD to 0.0002 N.

## Open questions

- How the ASCE 37 factors for temporary structures apply to CFD loads.
