# Known Limitations

Open bugs and proposed work are tracked in beads (`bd list --status=open`), not
here. This section only records the constraints that shape day-to-day work.

- **Stock CalculiX is the target** (decision 2026-10-09). The local `ccx` may be
  a patched Copr build; CI runs Ubuntu's package (2.21) on two Python
  versions (3.10, 3.11) and conda-forge's 2.23 in a job of its own
  (`test-calculix-2-23`). Do not rely on the gen3delem patch in `patches/`.
- **Every step names SPOOLES** (`g0h`, 2026-12-06): `*STATIC`, `*BUCKLE` and
  `*FREQUENCY` are written with `SOLVER=SPOOLES` unless `--solver` names
  another (`default` names none). A step that names no solver gets the
  build's default, which `ini_cal.c` sets by what was compiled in (SGI, then
  PaStiX, then PARDISO, then SPOOLES), so a build with PaStiX uses it. The
  PaStiX of the Windows build of 2025-10-24 took over 30 minutes on the
  second step of a 190,000-equation model it solved in 16 s by itself: it
  printed "Not reusing csc, merging patterns!" though only the loads change
  between steps (stock 2.23 gives every step of `building_01` the same 17,759
  equations and 614,817 nonzeros), the merged pattern nearly doubled, and
  PaStiX's 32-bit symbolic factorisation overflowed. The same file with
  SPOOLES ran its three steps in 37 s. PARDISO and PaStiX are untested here.
- **Reactions are the solver's nodal forces less the loads applied at the
  support nodes** (`94g.1`). CalculiX's `RF` is the force inside the
  structure at a node: a load applied there in a restrained direction is
  missing from it and one in a free direction appears in it (measured).
  `write_analysis_steps()` records what each step puts on support nodes
  (`_StepLoadRecorder` reads the `*CLOAD` lines as they are written;
  `_weight_on_nodes()` gives the share of `*DLOAD GRAV`), and
  `ResultsExporter` takes it off. Reactions then equal the applied loads to
  six figures at any mesh size; `global_reactions` carries `applied_load_N`
  and `imbalance_N`.
- **The solver's force at a node is what the elements there put on it; an
  equation's share is not in it** (`uda`). So a member tied to a support node
  gives its force at its own node, and a support that does not hold that member
  never saw it: a wall hinged to two floors, whose foot ends at corners other
  walls' supports hold, was 15.7 of 539 kN short (and the horizontal reactions
  not zero), 2.8 kN of it sideways, with every displacement right. Every
  translation tie between nodes at one point is noted
  (`_translation_ties`), and `_add_nodes_tied_to_supports()` counts the nodes
  tied to a support node as that support's: in `ALL_BC_NODES` and its record
  and not in `BC_<id>`, as arm tips are. Nothing about the solve changes. A
  node a support holds itself stays that support's. Measured: the imbalance goes
  from 3% to 3e-8 at any mesh, on 2.21 and 2.23.
- **The moments in `global_reactions` are added up from `supports`**
  (`94g.10`): each support's moments and its force at its position, about
  the origin of the global axes. The solver has no total moment, and the
  keys were zero in every model until schema 1.7. They are absent when a
  support has no moments. `write_analysis_steps()` records the moment of
  each step's loads about the origin (`StructuralModel.applied_load_moments`:
  every nodal force where it acts, and every moment applied), which is
  beside them as `applied_moment_Nm` with `moment_imbalance_Nm`. Measured:
  the two cancel to six figures or better in all eight example models
  (`building_01` `Dead`: 7 974 703 N·m, 0.42 N·m off at 1 m), and on
  CalculiX 2.21 to 5 in 100 000 in `beam_01` and `portal_01`, where the
  forces come from the member ends.
- **CalculiX gives a node no reaction moment; its forces on the expanded
  nodes have it** (`94g.8`). `*NODE FILE` asks for `RF`, which puts the
  force on every node of the expanded solids in the FRD. The writer records
  every element at each support node, links and arms included
  (`_record_support_node_elements()`: the forces between the elements at a
  node only cancel when all are added); `parse_support_node_moments()` takes
  an expanded node for the node of its element it is nearest to and gives
  the moment of those forces about each support node; `_support_entry()`
  adds the lever arms of the nodal forces and takes off every moment
  applied at the node, shares of a moment per length too
  (`support_node_loads` has values 7 to 9 per node for that). Measured: a
  cantilever root, a slab clamped along one edge and a bar clamped along
  its span give statics to five figures at any mesh size, where member ends
  gave 0.1%. In a statically indeterminate model they are the mesh's own
  answer: `beam_01`'s fixing moment is 0.4% above beam theory at 0.5 m and
  0.1% at 0.1 m, and the moment at that end of the member's diagram agrees
  with it to 1 in 100 000 (`aiz.89`, below). CalculiX 2.21 has these forces wrong at a clamped member end
  only (the same as 2.23 on the slab edges, the wall foot and the grid),
  with the printed force wrong by as much, so the check on the forces
  covers the moments.
  `supports[].moments` is `"solver"` then. The section forces at the ends
  of the members (`_member_ends_at()`) remain the check on the solver's
  forces and the source (`"member_end_forces"`) where it got them wrong, or
  a node has a user element; `"not_computed"`, with the keys absent, only
  where neither can be had. A node whose expanded forces do not add up to
  the force printed for it gets no moment (the tolerance allows for six
  figures of a couple through a slab's thickness, which at a coarse mesh
  is far larger than the node's force).
- **CalculiX 2.21, Ubuntu 24.04's, misreports `RF` at a support that holds
  a rotation** (2.23 is right, stock as well as the Copr build;
  displacements are identical). The errors of two
  supports can cancel, so `ResultsExporter` checks each such support against
  its member ends (3%) and the whole against the applied load, replaces what
  it can (`forces: "member_end_forces"`), and
  `plausibility.balance_warnings()` says so. 2.21 is wrong at clamped member
  ends only (measured: slab edges, a wall foot and supports a member runs on
  past are as 2.23 has them), so when the supports balance the loads to 1%
  with those replaced, the others keep the solver's forces and moments and
  the total in `global_reactions` is that of the supports where the solver's
  own does not balance (`forces: "supports"`; `_supports()` builds them
  twice for that). A solver's total that balances is kept: in `beam_01` the
  errors of the two supports cancel and it is exact. Only if
  they still do not balance are the others `"unreliable"` and the total the
  solver's (`94g.7`). Measured on 2.21: `portal_01`'s own total is 11%
  short and the supports' is off by 5 in 100 000; `structure_01`'s wall
  foot was unreliable and is not. `building_02`'s own total is 4% over, 26
  of its 51 supports are replaced, each within 4e-5 of what 2.23 gives (the
  other 25 are identical), and the total balances to 2e-5 (`1y6`). **A point force on a support node is not
  in the member's end**: `support_node_loads` has it a second time (values
  10 to 12, from the `** Point loads` line the load writer puts before
  them) and `_support_entry()` takes it off the member end's force before
  comparing. Without that a load on a clamped node made the solver look
  wrong on any version and the reaction came out short by the load. **The
  force integrated at a member's end is not the support's under a load that
  varies along the end element** (`94g.55`): it is out by the load on the end
  node less a quarter of that on the middle one, nothing under a uniform load.
  A triangular load on two elements was 6% out at its heavy end, and in a model
  with load-transfer surfaces a roof beam 4.4%, past the 3%: on 2.23 the right
  force was replaced, the solver's total was kept, and only the moments did
  not balance (6.6 kN·m of 305 kN). `_node_force()` takes the element's force
  on the node, two thirds of its end's and a third of its middle's, exact for
  any load, and every load at the node is taken off it. Only where the element
  is on the support's own node: a link between them (an eccentric member, a
  support short of its member) leaves the end's loads on another node, and
  the reaction was short by them on 2.21 (0.28% at 60 elements); there the
  integrated force is used, put right at the end (`94g.56`, below). **A
  member tied to a surface along its length is no check on its support**
  (`_member_ends_at()` returns None for it): its end has its share of the
  force only. Two cantilevers under a slab had 58.5 N each for 49.7, as
  `member_end_forces` with a warning, on 2.23; on 2.21 such a root is now
  `"unreliable"`, which it is. Tests of the solver's own
  reactions at clamped supports call `_needs_solver_reactions()` and are
  skipped on 2.21; the 2.23 job in CI fails if any of them is skipped. To run the suite against 2.21 locally: a container from
  `ubuntu:24.04` with `calculix-ccx`, and a `ccx` script first in `PATH`
  that runs `podman run --rm -v "$PWD":/w:Z -w /w <image> ccx "$@"`.
- **Every member is a beam or a shell that bends** (`72q`). A member whose
  `PredefinedType` says otherwise (`CABLE`, `USERDEFINED`) stops the analysis
  (`E-IFC-007`); it used to be analysed as a beam or shell without a word.
  None of the example models has one. A `PIN_JOINED_MEMBER` is a beam whose
  connections release both its bending rotations (`tests/helpers.plane_model`
  builds trusses so), and `E-IFC-007` when one holds it
  (`_check_pin_jointed_members()` in `ifc/extractor.py`). Cables
  and prestressed membranes are `dk3`.
- **CalculiX's membrane elements are of no use for a `MEMBRANE_ELEMENT`**
  (`94g.48`, measured 2026-12-29 on stock 2.21 and 2.23, which agree). Both
  have `M3D3`, `M3D4(R)`, `M3D6` and `M3D8(R)` with `*MEMBRANE SECTION`,
  expanded to solids as shells are, but with a hinge at every node of every
  element (`gen3dmembrane.f`: the mean of the outer two of its three expanded
  nodes is the node, `u1 + u3 = 2 u`), not only along the member's edges.
  M3D3, M3D6 and S6 were tried, on a wall 4 x 3 x 0.1 m (E 10 GPa, 100 kN
  along its top, foot held) against plane stress (`CPS6`) on the same mesh:
  - `M3D6` is 5.2 times too soft in its own plane (2.217 mm for 0.427), and
    a finer mesh does not mend it (5.5 and 5.7 times at 16 and 32 elements
    along the wall).
  - `M3D3` is right on a coarse mesh (0.396 mm, `CPS3` 0.395), but a flat mesh
    of either is a mechanism at every node not held out of plane, with all the
    wall's edges held too: a 1 kN push gives 1e11 mm, every natural frequency
    is 0. With every node held out of plane, `M3D3` still loses its load on a
    finer mesh: 65 kN of the 100 at the foot with 16 elements along the wall,
    4 kN with 32. **CalculiX exits 0 and prints no warning or error in any of
    these.**
  - So it is written as an `S6` shell (or `S3`) k times thinner of a material k times
    stiffer and denser: in-plane stiffness and mass as they are, bending
    stiffness 1/k^2. In plane it is within 0.02% of `CPS6` for k 10, 30, 100.
    Three such walls under a 0.2 m slab, sharing its nodes, with k = 10: the
    slab's middle goes 0.2116 mm down (0.2117 for k = 30 and 100, a pinned
    edge; 0.2000 on walls that bend), racking 0.1605 mm (0.1603). `*NODAL
    THICKNESS`, which takes the thicker member at a shared node, changes
    nothing, as the section cards do not ask for it.
  - Load across the wall (wind) would be carried by the bending that is
    left, without a word: 45 mm for the shell's 0.6 with k = 10. Natural
    frequencies out of plane drop by about k (3.9 Hz for 37), and buckling of
    the wall itself would mean nothing.
- **A `MEMBRANE_ELEMENT` is a shell 10 times thinner, stiffer and denser**
  (`MEMBRANE_THINNING`, `SurfaceMember.membrane`, `analysis/membranes.py`,
  Bruno, 2026-12-29), in a linear static analysis only: `E-IFC-007` in modal,
  buckling and second order. A load across it (area load, line load off its
  edges, its own weight, a temperature difference across it) is `E-LOD-019`;
  what reaches it through its joints is `W-RES-009`, by the shear force
  across it: over 5% of the force in its plane in that load case, and 1% of
  the largest in any (`94g.54`). In `structure_01` it was 0.2 to 1%; in a
  timber house (19 membranes, 1 m mesh, properties assumed) at most 3.4% but
  for two upper walls at 6 and 11%, and walls that wind left nearly unloaded
  had 6 and 95 N/m, which the 1% leaves out. Solid stresses come out 10 times too large in the FRD:
  `max_von_mises_Pa` and the plots divide them, and `nx`, `ny`, `nxy` are
  integrated over the thin shell's own thickness, so they need nothing.
- **A `TENSION_MEMBER` or `COMPRESSION_MEMBER` is a linear bar whose sign is
  checked** (`94g.47`, `CurveMember.carries`, `analysis/one_way_members.py`).
  It needs the releases a `PIN_JOINED_MEMBER` does. A force of the wrong sign
  anywhere along it, in any combination, set of buckling loads or, in a file
  with no combinations, load case, fails the analysis with `E-RES-009` and no
  `results.json`, unless a static analysis finds the results with it slack
  (next entry). A load
  case wrong only by itself, with every combination in order, is a warning
  (`W-RES-008`, Bruno, 2026-12-29): the combinations are what is designed for.
  A bar with no force had
  1e-12 of the largest force in a plane truss (B32R and B31, 0.3 and 1 m), so
  the allowance for rounding is 1e-3 of the bar's own largest axial or shear
  force and 1e-6 of the model's. A buckling step writes no stresses, so there
  the force is E A times the stretch between cross-sections of
  `deflected_shapes` (rounding 1e-5 of the bar's displacement; 0.2% out on average and 2% in the
  last element at a hinged end, always of the bar's own sign). A bar with no
  axial force bending under its own weight is refused as neither kind, in both
  analyses. A modal analysis has no sign to check and
  warns (`W-RES-007`).
- **Slack members are found without taking any out** (`94g.52`,
  `analysis/slack_members.py`). A slack strap is the same bar with a shorter
  unstressed length, so the structure with slack members is the linear one
  with a change of length in each. One run more (`slack/`, only when a force
  has the wrong sign) has a step per one-way member that changes its length by
  1 mm, as a uniform temperature on a material of its own; then, for each
  combination, which are slack and by how much is a linear complementarity
  problem (forces of the right sign, slack only where the force is zero),
  solved by Lemke's method. The results are the cases times their factors plus
  the unit steps times the slack. Do not go back to taking members out and
  running again, as analysis software does: it is a run per combination and
  round, it can go round in circles, and taking out all with the wrong sign at
  once leaves a mechanism where one is enough (a symmetric frame under its own
  load alone puts both of a pair of braces in compression). Here no member
  leaves the model, so its own loads and weight stay.
  - Without a solution (the forces cannot be had whatever is slack: a single
    brace pushed) it is still `E-RES-009`. A force under 1e-5 of what the
    change of length would give the bar between fixed ends is no resistance.
  - The condition is on the least force along the member, so a slack strap
    hangs from its upper end and a lifted post stands on its lower one: its
    own weight, with the sign it carries.
  - Measured on a two-storey braced frame against the same frame with the
    slack braces deleted from the file: forces to 1e-5, displacements to
    3.5e-4 at a 1 m mesh and 3e-6 at 0.25 m (the crossing puts a node in the
    brace, so the meshes differ).
  - Load cases stay linear when there are combinations, so the combinations
    with no slack member are still their sums; without combinations each case
    has its own slack members.
  - **A one-way member that crosses another with no connection in the file is
    not joined to it** (`_part_crossing_one_way_members()`), where other curve
    members are (`W-JNT-002`): it carries axial force only, and the taut
    strap of a pair would carry the slack one. A connection part of the way
    along one makes its force differ along it, and it is refused if slack.
  - Not in a second-order run, a buckling analysis (a change of length takes
    no stiffness out) or with U1 members: the sign is checked, as above.
- **Only the solid rectangle is written as a CalculiX section**, with one
  shear modulus lowered to correct its torsion. Every other
  profile is an equivalent rectangle (see `sections.md`). Do not
  go back to CalculiX's CIRC, PIPE or BOX: a PIPE cantilever measured 83% too
  flexible with the weight of a solid bar, and B31 rejects PIPE and BOX.
- **U1 beams are opt-in** (`--open-sections user-element`) and only correct in
  all-U1 models. On stock CalculiX a U1 element next to any other 1D/2D
  element crashes in gen3delem
  (`CalculixRunner._raise_if_known_gen3delem_user_element_bug()` reports it);
  on a patched build a U1 beam and a native beam sharing a node transfer no
  moment (`aiz.14`), and a U1 member at a connection is tied in translation
  only. So the writer refuses a U1 member joined to native beams or shells,
  by a shared node or a connection, unless the file releases every rotation
  of one of the two (`_check_user_elements_join_their_own_kind()`, an
  `AnalysisError`). CalculiX gets the nodal forces of U1 wrong
  (`resultsmech_u1.f` adds both end forces with one sign and recovers them
  with `1/(1 - phi)`: a root printed -1500 N, or 728 N, for +1500), and its
  printed section forces with them. At support nodes where only U1 elements
  meet, `ResultsParser._correct_user_element_forces()` replaces force and
  moment with the elements' stiffness times the displacements
  (`analysis/user_element_forces.py`, the matrix of `e_c3d_u1.f` as it is,
  which is not the textbook Timoshenko beam) and corrects the printed total
  (`aiz.19`). Good to about 1e-4: the FRD has six figures, and the shear of a
  short element is a small difference of its displacements. Measured the
  same on 2.21 and 2.23. Statics decides at run time: if ours do not balance
  the loads and the solver's do, CalculiX has changed U1 and its forces are
  kept, with a warning to update the matrix; if both balance, a warning says
  the solver has put it right; if neither, a U1 warning says so.
  **Section forces of U1 members** (`bgz`) come from the same matrix:
  `ResultsParser.compute_user_element_section_forces()` takes each
  element's stiffness times its displacements, less its share of the loads
  along it (`StructuralModel.user_element_loads`, recorded per step by the
  load writer: `_note_user_element_loads()` works out each element's share
  on a set of that element alone, and the self-weight is half of each
  element's at either end), and gives records at both ends and no middle,
  which `_restore_jumps()` leaves as they are. A U1 element carries no load
  of its own, so these are the forces of statics at every node of a
  determinate member, at any mesh. The six figures of the FRD limit them
  towards a free end, where the forces are small differences of large
  displacements: measured on the I cantilever about its weak axis, shear
  out by 0.7% of the root's at a 0.25 m mesh and 5% at 0.05 m, moments by
  3e-4 to 1e-3; about the strong axis 0.1% and 0.5%.
- **Equivalent-rectangle members have no `max_von_mises_Pa`** (the solver's
  stresses are the rectangle's); `results.json` marks them with
  `section_model`. Their stress is `max_normal_stress_Pa`, from the section
  forces and the real section.
- **Beam section forces are integrated by us** (`analysis/section_forces.py`),
  never requested from CalculiX: it only writes them in 2D output mode
  (`OUTPUT=2D` + `SECTION FORCES`), which averages shell stress through the
  thickness. At each cross-section of an expanded element that has nodes, the
  nodal stresses are interpolated and integrated in the axes the writer
  recorded for the element (`StructuralModel.beam_section_frames`), turned
  to point the way the member does (first point of its geometry to the last)
  so signs are the same along a member. `results.json` has the envelope and
  the signed diagram.
- **`analysis/plausibility.py` warns about results too large to believe**:
  a member distorting by more than 1/100 of its size
  (`max_distortion_m`, without the rigid motion that fits it best, so an
  unloaded overhang turning with the span beside it is not flagged:
  `TestGerberBeam`'s H-B was at 1/78 when the check went by
  `max_relative_displacement_m`, bxl; a cantilever's distortion is about a
  fifth of its tip deflection, a simply supported span's all of it), or any
  displacement over 5% of the model's size. `building_02` with
  `--strict-connections` is the case it was written for. A warning here
  means look at connections and supports before anything else.
  It goes no further (Bruno, 2026-12-23): no warnings for a sway, a
  deflection or a stress that is too large. Whether a deflection is
  acceptable depends on what the structure is for, and plastic strain in
  small areas can be acceptable. On `sliver_shell` under CFD wind the top
  swayed 1/17 of the height with 644 MPa at the base, and only
  `W-CHK-001` was given: that is for the engineer to judge.
- **Nodal stresses are averaged between elements that share nodes**, so a
  force that jumps at a cross-section (shear under a point load, bending
  moment under an applied moment) comes out as the mean of the two sides.
  `ResultsExporter._restore_jumps()` puts the step back from the elements'
  own middle cross-sections. A force at the middle of a quadratic element is
  the mean of the element's own two ends, less what the load does by varying
  along it, so a middle that is not the mean of the solver's two end values
  says the jumps at the ends differ, by four times as much. `_jumps_between()`
  adds those up along the member; a cross-section with a jump is off the line
  that most of the seven around it are on (`_lines_most_are_on()`), and where
  no line has more than half of them no jump is given (a member tied to a
  slab at every node). Two elements are enough. **Nothing is assumed of the
  load**: the slopes between middles were once compared with their median,
  which put a step of 5 to 14% at every element end under a load that varied
  or covered part of the member (`aiz.84`). Do not go back to slopes between
  middles. Tried and dropped on the way: solving for the jumps from pairs of
  neighbours (one element with senseless values, and `building_01` has them,
  grew into steps of ten times the force along the whole member) and a
  repeated-median fit (it missed the steps where cross beams frame into
  `grid_of_beams`, three jumps in seven cross-sections). A bending moment
  changes by its shear per metre, so what the shear on each side does not
  account for is its jump. At a knot (members at an angle) the nodes are
  separate and the values are already one-sided. Members in line that are
  joined rigidly share nodes as two elements of one member do
  (`_ends_shared()`), and their end cross-section is one more with a jump to
  find, of which the member has its half (`_shared_sides()` says which end
  of an element shares the nodes; a one-element member once counted as
  shared at both ends, kept the solver's mean at the one that was, and a
  correct reaction was replaced by half of it: a donated Gerber beam's
  0.8 m overhang, `TestGerberBeam`). With fewer than four elements a jump
  is found only at an end whose other end is the member's own, the load
  taken as uniform; one element is enough for that. Its moment always gets the value
  the member's own last middle leads to (a 2% threshold once left 24 700 and
  24 830 N·m over a support for 24 765, `lo7`). **Change a section force with
  `_shift()`**, which moves the record's `force` and `moment` vectors with it:
  the supports are checked against those vectors, and a shear restored in
  `Vf1` alone left both members' ends at a support between them with the
  mean, which cancelled, and the support came out as zero (`lo7`,
  `Two_Span_Beam.ifc`). The envelope in `results.json` is
  taken from these diagrams, never from the raw cross-sections: beside a
  jump the mean can be larger than either side's own value.
- **A moment curved along an element is put right** (`aiz.89`,
  `_correct_curvature()`). An expanded B32R has two integration points
  along it and its nodal stress is the straight line through them, so
  where a load along the element makes the moment a parabola the ends read
  `M'' h²/12` too large and the middle `M'' h²/24` too small (46 N·m at
  `beam_01`'s fixed ends at a 0.5 m mesh). The shear is a straight line and
  right, and `M''` is its change along the element: nothing is assumed of
  the load. It is done after the shear jumps are restored (a point load
  would otherwise count as half a load along the element), with one value
  at a shared cross-section so that a jump in the moment is still found.
  The diagrams, the envelope, `max_normal_stress_Pa` and the member ends a
  support is checked against all read the corrected records
  (`_member_records()`). Measured: `cantilever_01`'s diagram is
  w (L - x)²/2 to 1 in 100 000 at a 0.5 m mesh, where it was 0.5% out.
- **A force curved along an element is put right at its ends** (`94g.56`,
  `_end_corrections()`). Under a load that varies along it the shear is a curve
  and the solver's is a straight line: 3750 N for 4000 at the heavy end of a
  triangular load on two elements, 4.4% under a roof beam's support, 2500 for
  3000 at the root of a cantilever of one element with 500 N at its free end,
  and it understated the peak. The error at an end is the load on the end node
  less a quarter of that on the middle one, by the equilibrium of the nodes,
  so it holds for any load, at a support, a joint or a free end. The writer
  notes it for each element as it shares a load out
  (`_note_end_corrections()`, `StructuralModel.element_end_corrections`), the
  parser puts it on the end's record (`end_correction`) and a combination adds
  it up. It goes for axial force, shear and torque; the bending moments are
  exact at the nodes already. Where the solver averaged two elements its
  value is out by the mean of their errors. `_restore_jumps()` looks for
  jumps with the ends put right, goes back to each element's own line for the
  moments, and puts the ends right last. Putting them right only at the end
  was tried: the errors of the lines were taken for a jump, 188 N under a sine
  wave on four elements. Middles are left
  as they are (the line is up to half as much out there, the other way).
  The inertia forces of an earthquake's modes are written node by node, with
  no element's share known, and are not corrected.
- **Section forces of a member tied to a surface along its length are its share
  only** (`aiz.86`), and `results.json` marks it with
  `tied_to_surface_members`. A tie brings force in at every node, middle nodes
  included. Under a load spread along the member the diagram is smooth
  (`TestSlabBearingOnBeams`, measured). Where force passes at a point it is
  not: with `building_01`'s `Masonry` as exported (100 times too heavy, a
  `Dead` case of 48.5 MN), a column standing in a masonry wall had -3457,
  -871, +1717 kN in its first element at a 0.5 m mesh and -4145, -834,
  +2574 kN at 0.25 m. The size was real for that load, the values at the
  ends of that element grow as the mesh is refined, and `_restore_jumps()`
  has nothing to go by there. The tie warning says so; nothing within an
  element is smoothed. **The ends of its elements are given one value**
  (`swo`, Bruno's decision 2026-12-07, `_join_tie_knots()`): the tie makes
  every node a knot, the values on either side are one-sided, and through an
  eccentric link each tie is a point moment as well, its force times the
  link. A 300 x 400 downstand beam 0.32 m below two 240 mm slabs
  (`TestDownstandBeamUnderTwoSlabs`) had `Mf1` step by 8 kN·m at every
  element end at 0.25 m and by 24 kN·m at 1 m; RFEM's diagram is smooth.
  The mean of the two sides and the middles make a smooth curve, 14.27 kN·m
  at midspan for RFEM's 14.48. At 1 m the middles, which have a tie of their
  own, still zig-zag by about 0.9 kN·m. A cross-section keeps its two sides
  where another curve member comes within 1 m of the axis, or a point
  connection or a point load does: a column under the beam or a beam framing
  in is a jump of the structure's.
- **`building_01` solves**; its reactions match the applied loads (282.0 and
  13.5 kN), and its self-weight is 1.4% short of the file's members', those of
  the three that lie inside others and have no elements of their own
  (W-MSH-002, W-LOD-015). ETABS 17.0.1 exported its `Masonry` in kPa under a
  declared MPa (found by a user comparing with RFEM, 2026-11-15; W-MAT-005
  came of it), corrected in `examples/analysis-models` since (its PR 5). Its
  first four modes at 0.5 m are at 4.249, 4.484, 5.481 and 22.72 Hz, against
  4.25, 4.48, 5.39 and 25.65 in RFEM (the fourth a vertical mode of the slabs).
- **`building_02` solves** and its reactions match the applied loads. Against
  RFEM 6.15 at 2 m (a user, 2026-12-06; `docs/validation_report.md`) its
  largest deflections are 16.8 against 16.0 mm under Dead and 26.0 against
  28.6 mm under Live, and its Extra_dead is all the file's loads where
  RFEM's import drops the 480 line loads. Refined locally to 0.25 m
  (2026-12-07) ISM converges from below under Live to 26.9 mm, in slab
  fields on columns. RFEM gave 34 mm until its import was found to apply
  the file's 117 `IfcConnectionPointEccentricity` with the wrong sign,
  running members on past their joints (`760`, 2026-12-09); corrected, it
  gives 25.4 mm at 0.5 m and 25.6 mm at 0.25 m. ISM's quadratic shells were within 4% at 2 m. A 1 m mesh needs more than
  5 GB of memory (`aiz.37`).
  Never run it finer than 2 m on the development machine. The knots of `aiz.104`
  took a whole run at 2 m from 13 min and 2.34 GB to 15 min and 3.10 GB, and moved its
  largest displacements by 0.34% and its supports by 0.35% at most; the figures for
  `ccx` that follow are from before them. Measured 2026-11-27 (0.3.0): 559 s and
  2.63 GB at most for the static run at 2 m, 286 s for six modes. Measured
  2026-10-17: at 2 m `ccx` alone needs 60 s and 2.08 GB (SPOOLES, the only
  direct solver of stock builds); `SOLVER=ITERATIVE CHOLESKY` does not
  converge on expanded shells, and S8R quads instead of S6 save 17% of
  memory on a plate. Measured 2026-10-18 on a machine with 6.7 GB and as
  much zram: at 1 m the whole run takes 24 min, `ccx` about 5 to 5.5 GB,
  reactions balance to 1e-7, and the largest displacements are 2 to 6%
  above those at 2 m (Dead 17.81 against 16.81 mm, Live 26.64 against
  26.06). A 2 m mesh is good enough for development.
- **Member results are read on the faces of expanded elements.** A member's
  largest displacement in `results.json` includes what its rotation adds at
  the faces: a few percent on a slender member, more on a deep one. Its
  `deflected_shapes` (`94g.13.2`, `ResultsExporter._member_deflections()`)
  are the axis: at each cross-section the nodes' movement is fitted with a
  rigid body's (translation of the centre, rotation of the section), which
  matches Timoshenko's cantilever to 1.5e-4 (`TestDeflectedShape`). The
  movement of each point connection (`connections`, `94g.13.3`, for an IFC
  result export) is taken from them, carried out to the connection as a
  rigid body; no rotation where every member there is released.
  Surface members have `surface_mesh` and `surface_fields`
  (`export/surface_fields.py`, `94g.13.5`): membrane forces and plate
  moments from a straight-line fit through the thickness of the expanded
  solid's stresses, shears from the moments by equilibrium (the solver's
  own transverse shear was 12% high at a clamped edge), for load cases only
  (linear: a combination is its cases times their factors), as are the
  deflected shapes: in `building_02` the two for its 16 combinations were
  26 MB of 62. The exporter of a combination (`_for_a_combination`) builds
  only what is copied back from it. The writer
  records the shell mesh for it (`StructuralModel.shell_elements`).
  `ResultsExporter.write()` puts lists of numbers on one line.
  `global_displacements` leaves out the nodes of links and arms, elements of
  no member (`ResultsExporter._link_nodes()`, `aiz.92`): their faces are up
  to 0.25 m from their axis, and one set `structure_01`'s largest Y
  displacement 57% above the structure's own and `building_01`'s `Dead`
  0.6% above it.
- **The Code_Aster references are of the files as shipped** since
  analysis-models 3bc8656 (`wfk`): ifc2ca of IfcOpenShell v0.9.0 under each
  file's `Dead` case. Before it, `slab_01.rmed` had one edge hinged where the
  file clamped both (`aiz.36`, analysis-models #1), and the runs took the
  weight with `PESANTEUR`, which weighed the rigid eccentricity arms too
  (16 N each in `grid_of_beams`, 0.029 mm on its maximum). ifc2ca now puts
  the weight on the members as loads; its `.comm` still gives the arms the
  model's density, which no longer counts.
- **Self-weight is what the file says it is** (`aiz.71`, decision
  2026-10-12). `IfcStructuralLoadCase.SelfWeightCoefficients` are the shares
  of the members' weight a case includes along global x, y and z
  (`LoadGroup.self_weight_coefficients`, `includes_self_weight`); the case's
  step gets `*DLOAD GRAV` scaled and turned by them
  (`_write_self_weight()`, with `STANDARD_GRAVITY` = 9.81 m/s², which IFC
  does not give). A case with nothing else is still a case: select load
  cases with `LoadGroup.has_actions`, never with `.loads`. `Dead` has
  `(0, 0, -1)` in `beam_01`, `building_01` and `building_02`. A buckling
  step has the weight of each case of its combination, times its factor.
- **`--gravity` is for files with no load case**. The analysis-models files
  had none until 3bc8656, which gave each a `Dead` case of self-weight
  (`(0, 0, -1)`); the benchmarks run the files as shipped on it, and copies
  they change without it (`_open_example()`), as before. It adds a case of
  its own, `Gravity`, that no combination includes, and warns when a case of
  the file already has self-weight. Do not make it change the file's cases.
- **Benchmarks on `beam_01` variants take the weight out** (`_beam_01()` in
  `test_pipeline_benchmarks.py`) so that one load is checked against its
  closed form; those that run the file as shipped include it.
- **Buckling factors** come from a `*BUCKLE` step per set of loads
  (`bqj`, 2026-11-27, asked for by balrobs): each load combination, its load
  cases times their factors and the self-weight they include times the same
  factors; each load case when the file has no combination; every load at
  once (`Reference loads`) when it has no load case. `--gravity` is a set of
  its own, `Gravity`, as it is a load case of its own in a static analysis.
  `--combination`/`--case` choose some (`E-LOD-009` for a name the file
  does not have). Every load at once, the only set before, means nothing
  when the cases are alternatives (wind or snow), which is why. Measured on
  2.23: two `*BUCKLE` steps in one input are solved each by itself (an Euler
  column with its load doubled in the second has half the factor), and two
  `*CLOAD` lines on one node in one step add up, so a combination writes its
  cases' loads one after another, each through `_ScaledLoads`. CalculiX
  scales only loads defined inside the step; a preceding `*STATIC` step is a
  fixed preload. Validated against Euler columns (`TestBucklingResults`,
  three combinations of an axial and a sideways case within 0.4%).
  The result file has, for each step, the displacements under its loads
  first (the same as a static run, measured) and then a shape per mode, on a
  scale of the solver's own (the largest translation 5.6e-4 for a column's
  first mode, 2.3e-5 for its tenth; it was once documented as one, which it
  is not); the .dat has a block of factors per step.
  `ResultsParser._set_mode_shapes_apart()` names the displacements after
  their set and moves the shapes of the governing set (whose least positive
  factor is least: a negative one is the loads reversed, `W-RES-006`) to
  `parsed_results["mode_shapes"]`; they are not displacements and must never
  be listed as load cases (`aiz.73`). The other sets' shapes are in the
  .frd only: 17 combinations of `building_02` would make `results.json`
  seventeen times the size. `results.json` has a case per set,
  `buckling.load_sets` with the factors of each, `buckling.modes` those of
  the governing one, and each curve member's `mode_shapes` (`94g.13.4`),
  each mode scaled by `ResultsExporter._scale_buckling_shapes()` to a
  largest translation of one along any member. A modal analysis's
  `mode_shapes` keep the solver's scale, a generalised mass of one. Each
  set is an eigenvalue solve of its own: a file with many combinations
  takes that many times as long; choose with `--combination`. Measured
  2026-11-28 (a user's portal, a step per load case): stock 2.21 and the
  local 2.23 build crash with a double free on a `*BUCKLE` step with
  `*CLOAD` after one whose only load is gravity; stock 2.23 from
  conda-forge does not, and gravity steps last, or one after another, run
  on all of them. `_weight_alone_last()` in `buckling_loads.py` writes them
  last; `*CLOAD, OP=NEW` or a zero `*CLOAD` in the gravity step does not
  help. A step's gravity does not carry into the next. The crash was
  reported as a mechanism (`E-SLV-001`); the C library's message now makes
  it `E-SLV-007`.
- **The loads of a buckling step are written times 0.01** (`slbo`,
  2027-01-01, `BUCKLING_LOAD_SCALE`), and the factors and displacements put
  back. CalculiX looks for the factors f of largest |f / (f - 1)|
  (`arpackbu.c`: ARPACK's buckling mode with a shift of 1 that no input
  changes), which are the lowest ones only if all are over 1. One under 0.5,
  loads over twice the critical ones, ranks behind every higher mode: it is
  not found, and nothing says so, however many modes are asked for. Measured
  on 2.23: an Euler column under 2.5 times its critical load got 1.48, its
  second mode's factor, for 0.39; `steel_frame_deck_plate.ifc` under 10
  times its loads 0.84 for 0.44, `portal_frame_shells.ifc` 0.76 for 0.25,
  the square plate of `square_plate_edge_line_load.ifc` under 30 times its
  load 0.80 for 0.20. A factor under 1 is no sign to go by: the column had
  none. With the scale a factor down to 0.005 is found. A smaller scale costs
  accuracy, as f / (f - 1) nears 1 for every mode. On those models the ten
  factors are the same to four figures or more with the loads times 1, 0.01
  and 0.001, up to 0.7% (most under 0.2%) out times 1e-5 and up to 11% times
  1e-7; a tighter tolerance on the `*BUCKLE` line changes nothing on the
  column and the plate. So a factor of several thousand, which decides
  nothing, is less exact than it was. The
  scale is stated in a comment of the input file, which
  `written_load_scale()` (the factors and displacements) and
  `InputMesh.load_scale` (the plots) go by; a file without it is as before.
  `_StepLoadRecorder` is above the scaling (`_ReducedLoads`), so the record
  of the loads that the checks go by is of those given.
- **Buckling in which open sections twist is missed, unsafely** (`W-SEC-006`,
  2026-11-30). An I, T, L or channel beam is an equivalent rectangle tens of
  times too stiff in torsion and without warping (`docs/design/sections.md`),
  so a lateral-torsional or flexural-torsional mode comes out with a factor
  too high by roughly the square root of that (`Mcr ∝ √(EIz·GJ)` without
  warping). Measured by balrobs on his steel portal (ULS 1): 10.2 as beams,
  2.00 with the members as shells (3.3 at the default mesh, 2.02 at 0.05 m,
  2.00 at 0.025 m: shells need a fine mesh for this), the governing mode a
  column swaying sideways and twisting. U1 elements, which have the real
  torsion constant, cannot help: they have no geometric stiffness, and
  `e_c3d_u1.f` stops a buckling step that has them ("no buckling
  calculation for this type of element"; US3 and US45 the same), so they
  are refused before the solver (`E-SEC-009`, `zft`; measured on balrobs'
  beam portal, which as equivalent rectangles gives 10.15). The warning
  is given in buckling analyses only; `W-SEC-002` covers torsion in the
  others. Members as shells were turned down (2026-11-30: the joints and
  the load height are not in the file, and a portal needed a 0.05 m mesh).
  Instead a static analysis gives each doubly symmetric I member held at
  both ends its elastic critical moment by formula
  (`analysis/lateral_torsional.py`, `1b2`, `lateral_torsional_buckling` in
  the results, `W-SEC-007`): its whole length, fork ends, the load at the
  shear centre, no axial force, C1 the AISC `Cb` of its `Mf1` diagram held
  to 2.3. It is in static analyses only because a buckling run has no
  section forces, and not in modal ones, which have no load. Other open
  sections and cantilevers are named, not checked (`W-SEC-008`). An end
  is held by a support, another member or a connection joining one; a
  connection that holds nothing and joins the member alone does not hold
  it (`cantilever_01`'s tip since analysis-models 3bc8656, `wfk`). On the
  beam portal its lowest factor is 2.33, a column under ULS-1, where the
  shells gave about 2.0 to 3.3 (`510`).
- **Second-order analysis** (`cmk6`, balrobs's ISM #4) is configured in
  the IFC, never on the command line (Bruno, 2026-12-25): a load
  combination with `BBIM_SecondOrder.Enabled` true (`ifc/second_order.py`;
  a property set has at least one property, so `Enabled` is there to be
  one) is solved after the first-order analysis by a run of its own
  (`analysis/second_order.py`, `_second_order_runs()` in the API): the
  model meshed again, its nodes moved by its imperfections, and one
  `*STEP, NLGEOM, INC=1000` of its load cases times their factors (as a
  buckling step has them) in increments of 0.1, output
  of the last only (`FREQUENCY=1000`: CalculiX 2.23 then writes the last
  increment alone, measured), in `second_order/<n>/` of the output
  directory. Its results replace the sum of its load cases' under its name,
  and the joints' movements in `connections` are taken from its own run.
  Combinations only (2026-12-26): a nonlinear result cannot be added to
  others, so load cases are always first order, and a load case analysed to
  second order is a combination of it alone (`BBIM_SecondOrder` on a load
  case is `E-IFC-011`); allowing it on load cases too took about 100 lines
  of replacing results and ordering rules for no case a combination of one
  does not cover. NLGEOM steps build on one another, so every second-order
  combination needs a run, and the mesh is made again for each (the cost of a run is
  meshing plus a nonlinear solve). Imperfections move the mesh, never the
  structure the file states, and are recorded in `results.json`
  (`second_order`): `SwayX`, `SwayY` lean every node by the ratio times its
  height above the lowest support node (global z up); an `IfcGroup` that
  the load group groups, with `BBIM_Imperfection` (`BowRatio`, signed, and
  `BowAxis` 1 or 2, a direction of `section_axes`), bows each curve member
  it groups by `BowRatio L sin(pi t)` from the straight line between its
  ends (Bruno, 2026-12-26: a property cannot point at a member, and a list
  of GlobalIds would not follow them; not `IfcStructuralResultGroup`,
  which ISM does not use). The writer moves the nodes by rewriting the
  `*NODE` block once the file is written, as the bow needs the section axes
  the elements were written with; loads, supports and links are placed by
  the nodes' positions in the structure. An imperfection group on a load
  group that is not second order is refused (`E-IFC-011`), as are U1
  members (`E-SEC-010`, no geometric stiffness). Support displacements and
  temperature loads go into the run times their load cases' factors, in
  step with the loads (cmk6.3), except with a buckling-mode imperfection,
  whose buckling run cannot take them (`E-LOD-017`). The bowed column held
  at both ends and shortened to half its Euler load, by a support
  displacement or by heating, the case times 1.5, takes the force the
  closed form gives (the force's shortening plus the bow's growing, a half
  sine) to 0.06% (1.4% before its supports were knots, mc1m, as the bar
  was too soft along its length in first order too), and moves out as under a load for the force it
  has (0.15%); a pin-ended column whose top is moved 0.05 m sideways under
  0.3 Ncr is held with P d / L across to 1%, with no moment and no shear
  across its axis. A second-order run's section forces are integrated over
  the deformed cross-sections, each the plane its nodes moved to (cmk6.4,
  cmk6.5; not square to the tangent of the deformed centre line, which
  leans from the cross-section by the shear strain, 2.2e-4 rad at the foot
  of balrobs's frame, and N times that, 0.36 kN, went into the shear at
  every mesh size): CalculiX's
  stresses of an NLGEOM run are on the deformed solid, and taken across the
  undeformed axis the shear carried N times the turn, while the moment did
  not change with it, so the exporter, which looks for jumps between
  element middles by dM/dx = V, split each element boundary by N theta h /
  2: 266 N·m all along the leaning column, a zigzag of 563 to 1662 N·m by
  the ends of the bowed column at 0.5 Ncr. Now the bowed column's moment is
  a half sine to 1% of its peak (0 at the pins, 7101 N·m for 7095). A run that does not converge leaves its load
  group without results and warns (`W-SLV-004`). Above the critical load
  the run does not fail: the bowed column at 1.1 Ncr comes to rest 1.32 m
  out (L/3.8), the elastica, which the plausibility checks report.
  Validated in `TestSecondOrder` (`test_pipeline_benchmarks.py`): the column
  below at 0.3, 0.5 and 0.8 Ncr within 1% of the sine closed form, its
  moment N w; a combination of it run by itself while its load case stays
  first order; and a leaning cantilever against phi tan(kL) / k.
  balrobs's two-storey sway frame against RFEM 6.16 (ISM #4,
  `test_balrobs_sway_frame`, SwayX 1/200): feet 18.49 kN·m to first order
  (18.50), 39.86 and 39.83 kN·m to second (40.19, 40.15), axial forces to
  0.01%, roof 14.04 mm across (14.48, 3.0% less; the same at 1, 0.5 and
  0.25 m; 6.448 mm under the horizontal load alone, first order). The shear
  across the leaning foot is its horizontal reaction plus N / 200, 17.94
  kN, RFEM's 17.93, and so is the shear diagram there at 1, 0.5 and 0.25
  m (cmk6.5); at mid-height of the lower storey 22.96 kN, RFEM's 23.13.
  A buckling mode as the imperfection (`cmk6.2`, EN 1993-1-1 5.3.2(11), the
  one imperfection that stands for sway and bows): `BucklingAmplitude` (a
  length in the file's unit, signed) and `BucklingMode` (1 to 10, the modes a
  `*BUCKLE` step asks for; 1 when not given) on `BBIM_SecondOrder`. A
  buckling run of the combination's loads alone comes first, in
  `second_order/<n>/buckling/` (`_buckling_mode_run()`); its mode is put on
  the mesh nodes by the rule of `ifc-analysis plot`
  (`visualization/output_files.attribute_result_nodes()`: each expanded node
  belongs to the nearest node of its own element, a node moves by the mean
  of its own), scaled so the node it moves most moves by the amplitude, and
  added to any sway and bows. The second-order run meshes the model again;
  its nodes must be the buckling run's, by number and by position to seven
  figures as `*NODE` writes them, or it stops (`E-MSH-010`; Gmsh meshes the
  same model the same way). A mode that is not there or has a factor that is
  not positive (a pulled column: -5.97e6) is `E-SLV-009`, not a shape to
  take: it is the structure buckling under the loads reversed. The mode's
  sign is CalculiX's; the amplitude's sign turns it, and `results.json`
  records the mode, its factor and the amplitude
  (`imperfections.buckling_mode`, schema 1.32), not the `eta_init` of
  5.3.2(11), which is the engineer's to work out. Measured 2026-12-26: the
  pin-ended column at 0.5 Ncr with mode 1 at 10 mm, a half sine, gives the
  bowed column's answer (w +0.29%, factor 1.997 for 2, either sign); a
  cantilever at 0.3 Pcr with its first mode, 1 - cos(pi z / 2L), at 25 mm
  at the top moves a (P/Pcr) / (1 - P/Pcr) more to +0.07%, the moment at its
  foot P times the whole to +0.06%, factor to -0.03% (an imperfection in the
  shape of the mode is amplified exactly so). **The amplitude scales the mode's
  own shape, not a tilt** (balrobs, ISM #4 TC 5, 2026-12-27): a sway mode of
  a frame with fixed feet moves a column's top by the amplitude but its lower
  part by much less (0.05, 0.74, 2.23, 3.00 mm at 0.25, 1, 2, 3 m), so it
  bends the column less against its foot than `SwayX` of the same top
  movement, the straight tilt a code's sway imperfection (EN 1993-1-1
  5.3.2(3)) and RFEM's "Vorverdrehung" are. His mixed frame (two HEB 120
  columns fixed at the feet, a concrete beam, a 20 mm deck plate, four load
  cases, 0.25 m mesh) to second order against RFEM 6: mode 2 (sway, factor
  5.690) at 3 mm gives sway 19.58 mm (RFEM's tilt 20.66, -5.2%) and foot
  moments 22.60, 20.65 kN·m (23.82, 21.90); `SwayX` 0.001, the same tilt as
  RFEM's, gives 20.71 mm (+0.2%) and 23.79, 21.85 kN·m (-0.1%, -0.2%), with
  the foot axial and shear forces to 0.2% in both. Use the mode for the
  e0 / (lambda - 1) amplification it is exact for, `SwayX`/`SwayY` and bows
  to compare with a code's imperfections. A second-order run's `global_reactions` balance the
  loads about their deformed positions (cmk6.1): the loaded mesh nodes are
  not in the result file, so each moves by the mean of the expanded nodes
  that belong to it (`load_movement_moment()`), and the moment of the loads'
  movement is added to `applied_moment_Nm`, and that of the reactions
  moving with the supports the file moves (each reaction times its
  support's translation; none for a turned support of several nodes) or
  that its imperfections move (`support_node_offsets`; none for a support
  whose nodes they move apart) to the reactions' moment. Each support's own
  moment is taken about its node where the imperfections put it
  (`_move_nodes_by_imperfections()` moves `support_node_elements`): balrobs's
  sway frame (ISM #4, 2026-12-26; two storeys, SwayX 0.005, joints held
  out of plane in ty, rx, rz) gave each joint a moment of its 800 kN times
  its sway about the ry it leaves free, 12 and 24 kN·m, and a moment
  imbalance of 72.0 kN·m; now 2.5 N·m of 8.2 MN·m, the joints under 0.4 N·m
  (the leaning cantilever held at its top out of plane in
  `test_leaning_cantilever`). The leaning cantilever's
  moment imbalance went from 1797.6 N·m (P times the top's offset, 1797.4 by
  formula) to 0.0001 N·m; the bowed column's at 0.8 Ncr is 0.76 N·m for an
  axial load of 567 kN. Measured 2026-12-26 on balrobs's column
  (pin-ended, 5 m, EI of a CHS 168.3 x 5, E 210 GPa, Ncr 709.5 kN, as an
  equivalent square), ISM's `analysis.inp` with each node moved by
  e0 sin(pi z / L), e0 = 10 mm, and `*STEP, NLGEOM` in increments of 0.1:
  midspan w = 14.289, 20.017 and 50.242 mm at 0.3, 0.5 and 0.8 Ncr at a
  0.25 m mesh against e0 / (1 - N/Ncr) = 14.286, 20.000 and 50.000 mm
  (+0.02%, +0.09%, +0.48%; a 1 m mesh, five B32R, is within 0.2% of it).
  What is left is about B32R's shear deformation, which lowers Ncr by
  0.1% here (50.21 mm at 0.8 Ncr). Expanded beams need nothing special
  under NLGEOM. The same bowed geometry without NLGEOM gives
  e0 N/Ncr = 3.000 mm exactly, a first-order answer. RFEM 6.16 gave 14.56,
  20.58 and 52.87 mm with its parabolic bow as equivalent loads. Section
  forces need nothing special either: `analysis/section_forces.py` on the
  NLGEOM run's FRD (Cauchy stresses, positions as written, so the bow and
  not the deflection) gives a midspan Mf1 of 3.048, 7.116 and 28.577 kNm
  against N w = 3.041, 7.101 and 28.518 kNm from its own w (+0.21% each),
  and N the load to 0.01%. The same +0.21% is there without NLGEOM
  (2.1330 kNm for N e0 = 2.1285): CalculiX extrapolates B32R's stresses
  to the nodes from its two integration points along the element, and a
  straight line through them overshoots the peak of a sine-shaped moment by
  1.002 at 0.25 m (worked out, h squared).
- **Earthquakes by response spectrum** (`40dt.1`, ISM #6, 2026-12-30;
  `analysis/response_spectrum.py`). IFC has a load case for an earthquake and
  nothing for a spectrum, so it is a property set, `BBIM_ResponseSpectrum`, on
  an `IfcStructuralLoadCase` with no loads, one for each direction
  (`ifc/response_spectrum.py`). The spectrum is data: no design code is in here,
  and the behaviour factor, ground type and importance are in its accelerations.
  CalculiX has no such analysis. A modal run finds the modes and writes what a
  static step does, the stresses and the forces on the supports, for each
  (`model.mode_results`). A mode's shape is what its own inertia forces do to
  the structure (`K phi = omega² M phi`), so these times `Gamma Sa(T) / omega²`
  are the results under `Gamma Sa(T) M phi`. Section forces and reactions are
  then worked out for a mode by the code that does so for a load case, which is
  given the inertia forces as that step's loads (`record_mode_forces()`).
  Until `40dt.5` (2027-01-01) a static run had a step for each mode; **do not go
  back to it**: CalculiX factorises the matrix again in every `*STATIC` step,
  even a linear one where only the loads change (`linstatic.c`). On
  `earthquake_01` at 1 m, 8 such steps took 16.4 s, and the stresses of 8 modes
  add 1.4 s to the modal run. Every result of the two is within 3e-4 of the
  largest of its kind on that model, and on `building_01` (2 m, 12 modes) within
  2e-3, its torsion within 9e-3; probably because the static steps had the
  inertia of a line or a surface (`InputMass`), and the modal run has that of
  the solid. The reactions are checked against `omega² Gamma`, CalculiX's own,
  as the total of `InputMass`'s forces is 0.1% off for the modes of a slab. The
  results at the nodes are read into arrays (`frd_fields.py`), with no object
  for each. The modal run needs the knots at loaded nodes that the main run has
  (`_knot_loaded_and_supported_beam_nodes()`), or its result nodes are others
  (`E-MSH-010`). Then, value by value:
  - Modes by CQC or SRSS, as the file says; there is no default, nor for the
    damping CQC needs.
  - **Results have no sign.** Giving them the largest mode's, as some programs
    do, is unsafe: two directions with factors then subtract where the signs
    differ. The directions of a combination add as sizes and the combination has
    two results, +E and -E.
  - Von Mises is combined as its square, which is quadratic in the stresses, not
    from the components' sizes.
  - `M` is the consistent mass of the input file's elements
    (`InputMass.inertia_forces()`), as CalculiX's modal mass is. The
    participation factor is CalculiX's: worked out from the nodes'
    translations alone, a mode that twists a column has next to no mass and
    seemed to move 65 kg of 1256. The mass each mode's forces move is compared
    with CalculiX's effective mass (`E-EQK-004` over 2%).
  - A mode that moves any of the mass and has a period the table does not go to
    stops the analysis (`E-EQK-003`): nothing is made up beyond it.
  - `ResidualMass` adds what the modes found do not move, in a static run of its
    own (`response_spectrum/residual_mass/`), as a static load at the
    first acceleration, combined as a mode of its own; without it, under 90% is
    `W-EQK-001`.
  - The mass is a modal analysis's, `--mass-from` included: nothing in the file
    says yet which load cases are mass, so those left out are named
    (`W-EQK-002`).
  - Not here: accidental eccentricity (`40dt.2`), the lateral force method
    (`40dt.3`), cracked stiffness, second order (`E-EQK-002`), and one-way members going slack
    (refused when an earthquake puts the wrong force in one, `E-RES-009`).
- **Modal analysis** (`lon`, `--analysis-type modal`, `--modes`, default 10)
  is one `*FREQUENCY` step and no load. Its mass is the materials' density
  alone (a material without one stops it, `E-MAT-003`): IFC cannot say
  which loads are mass, so none is, and `W-LOD-011` says so when the file
  has load cases. `--mass-from NAME[:FACTOR]` (`d4f`, `analysis/load_mass.py`)
  makes a load case mass as well: its loads are put on the nodes as its static
  step would put them, and each node's force along gravity over g, times the
  factor, is a CalculiX `MASS` element on it, written by the writer before
  the step. Measured on 2.23: point masses on the nodes of B32R beams and S6
  shells are taken over by the expanded solids (a tip mass on a cantilever to
  6e-4 of the exact frequency, `TestLoadsAsMass`; a line load as mass to the
  square root of the ratio of the masses; an area load as heavy as slab_01
  lowers its first three modes by 1/sqrt 2 to within 0.3 to 0.5 % at 0.5 m,
  since S6 work-equivalent forces put the point masses on the middle nodes
  only and the plate's rotary inertia is not added to). The mass is where the
  load acts, which is not always where the mass is (a load on a member's
  reference line), and it moves with its node in every direction, as a mass
  fixed to the structure does: cladding or partitions on fixings that slide
  give it no sideways inertia, and are then left out with the case. This is
  the mass source of other programs (ETABS and SAP2000 load patterns times a
  factor; EN 1998-1 4.2.4, permanent loads plus psi_E,i psi_2,i of imposed
  loads), and the user names the cases. A point mass has no rotary
  inertia, and forces across gravity or upward, moments and a case's
  self-weight are left out (`W-LOD-018`, `load_masses` in results.json).
  Every `*MASS` card makes CalculiX warn that its own material `MASS` has no
  elastic constants, which naming a material `MASS` does not stop (it then
  warns of its density as well): that warning alone is left out of
  `W-SLV-001` when there are point masses. building_02's Extra_dead (60.3 MN,
  about 6150 t against 6827 t of members) would lower its frequencies by
  about a quarter. Links, arms and springs have no mass; knots for point
  loads are not made and the plane hold is not applied (modes out of the
  plane are real). U1 members are refused (`E-SEC-006`): CalculiX gives
  them no mass. The mass written is read back from the input file and
  compared with the file's members' (`gkd`, `W-LOD-016`, `modal.mass_conversion`),
  as self-weight is (`h0j`). `ResultsParser.parse_frequencies()` reads the frequencies,
  participation factors and effective masses (rotations about the global
  origin) from the .dat, the same on 2.21 and 2.23; every displacement set
  in the .frd is a shape, mass-normalised, and goes to `mode_shapes` as
  `Mode <n>` (buckling shapes are named so too). A mode below 0.01 Hz or
  with a negative eigenvalue is `mechanism` (`W-CHK-003`): CalculiX solves
  a mechanism and gives such modes rather than stopping. Measured
  (`TestModalAnalysis`): an equivalent rectangle has the real section's mass
  and rotary inertia, rho (Iy + Iz), and its bending modes are Timoshenko's
  with kappa 1 on the real shear areas to 1e-3; axial modes are exact;
  torsion of a solid rectangle is 0.8% low, of an open section 5.4 times too
  high (30 times too stiff). `cantilever_01`'s first four vertical modes
  are Timoshenko's with 5/6 to 1e-6 (they were 0.16 to 2.8% above before
  its shear modulus was put right, `aiz.101`); sideways they follow the
  width modulus written, 17% above 5/6 G, to 1e-3. `slab_01` held in translation on four
  edges is 1.4 to 1.7% below Mindlin's hard simply supported plate, as its
  static deflection is 2.6 to 3.3% above Navier's.
- **Local mesh sizes** (`3if`, GitHub issue #1, `--mesh-size-at GLOBALID:SIZE`,
  `MeshingConfig.set_local_element_size()`) are Gmsh fields, not point sizes:
  a `Threshold` on the distance from the member or connection, `SizeMin` the
  local size, `SizeMax` the coarsest member size, growing by
  `_LOCAL_SIZE_GRADING` (0.25 m per m), all under one `Min` field as the
  background mesh. The distances from points and straight edges are `MathEval`
  expressions (Gmsh's names are lowercase: `sqrt`, `min`, `max`; `Sqrt` does not
  parse), exact and with no entity needed; a surface member or the pieces under
  a surface connection get a `Restrict`ed constant inside and the distance from
  their outline outside. Every point is first given the size of the members it
  lies on (`kbq`), so a local size only ever refines: one no smaller than the
  members' is refused (`E-MSH-007`), as is a GlobalId that is no member or
  connection of the analysis model (`E-MSH-006`). An opening has no GlobalId;
  refine its slab. At a point support or joint on a shell the stresses are
  singular and do not converge (`W-MSH-003`). Along a line in a shell's plane
  held by equations (hinged edges, line bearings, springs) refinement once made
  the result more flexible; the knots of `aiz.104` put that right, so it is not
  warned about. Measured (`TestSurfaceFields.test_finer_at_the_clamps_only`):
  `slab_01`'s clamp moment is 0.910 of q L^2 / 12 at a 1 m mesh and 0.994 at
  0.25 m (1357 points), and 0.994 at 1 m with 0.25 m along the two clamped
  edges (567 points).
- **A column's moment at a slab depends on the mesh** (`1dhs`, 2027-01-02,
  ISM #6). Its end is joined to the slab at one node, and a shell turned at
  one node gives way more the closer its nodes are, about as log(1/h), without
  a limit. `earthquake_01`'s roof column C3_L3 (0.4 m square, 0.25 m slabs,
  earthquake along X) has 41.7 kNm at its head at a 1 m mesh (8 modes), 35.2
  at 0.5 m and 28.9 at 0.25 m (35 modes). RFEM has 35.4 at 0.25 m: its nodes
  are then as far apart as those of S6 at 0.5 m. Compare programs at the same
  node spacing, not the same mesh size. Refining lowers the column's moments,
  which is unsafe for the column. CalculiX is not the cause: on a 5 x 3 x 0.2 m
  slab clamped round, a moment at one node finds these stiffnesses (MNm/rad):

  | Node spacing (m) | 0.5 | 0.25 | 0.125 | 0.0625 | 0.031 |
  |---|---|---|---|---|---|
  | CalculiX S6 | 577 | 356 | 245 | 190 | 146 |
  | MITC4, thick plate | 500 | 340 | 242 | 184 | 148 |
  | ACM, thin plate | 499 | 421 | 363 | 319 | 285 |

  (the last two written apart in numpy; the thin plate's loss at each halving
  is ln 2 / (4 pi D), as theory has it). A thin-plate program so softens more
  slowly. A solid model with a 0.4 m column has 1160. Kept as it is (Bruno,
  2027-01-02): ISM is to behave as other programs do, not have its own way of
  joining a column to a slab. Linking the nodes within the column's section
  was tried (1370 to 1450, nearly whatever the mesh) and not taken up.
- **Meshing settings in the file** (`45d`, `ifc/mesh_settings.py`): the
  property set `BBIM_Meshing` (Bonsai's prefix, chosen 2026-12-04: other
  analysis programs may read it too), on the analysis model (`MeshSize`,
  `ElementOrder`) and on `IfcGroup`s it groups (`MeshSize` at their items). IFC
  has no attribute or standard property set for it. Not on a member, which
  would hold in every analysis model, nor a property listing GlobalIds, which
  would not follow the items. Not per load case: combinations add load cases
  on one mesh, so a case that needs another mesh is another analysis model.
  Each command-line option replaces its own setting; a group's size that is
  then no finer than the mesh around it is left out with `W-MSH-005`, not
  refused as `E-MSH-007` is, as the user did not ask for it this run. A
  setting of the wrong type or a property not read is `E-IFC-009`, never
  read as something else (an `IfcReal` size could be in any unit). Groups use
  `is_a("IfcStructuralMember")`, not `entity_identifier.is_structural_member()`,
  which takes `IfcWall`, `IfcBeam`, `IfcColumn` and `IfcSlab` too. Bonsai
  (2026-12) lists only plain `IfcGroup` in its Group panel, so it can edit the
  groups' property sets but not the analysis model's.
- **Coarse meshes are warned of where they change the answer** (`nauo`,
  `meshing/mesh_density.py`, 2026-12-27), on the mesh Gmsh made, whatever set
  its size (default, file or command line). Measured on balrobs's mixed frame
  (`steel_frame_deck_plate.ifc`, ISM #4 TC 5): its 1 m deck plate, carried by a
  beam along its middle, deflected 9.48, 10.45, 11.31 and 11.56 mm at 1, 0.5,
  0.25 and 0.125 m against RFEM's 11.59, while the columns' and beams' results
  (load cases W and P) did not change with the mesh. A count of elements per
  member fails both ways there: at 1 m the columns have 3 elements each and
  are exact (a quadratic beam is exact under end loads), and the plate has 24
  triangles yet is 18% stiff, as the beam line splits it into two faces each
  one element across. So:
  - `W-MSH-006`, in every analysis: a *face* fewer than 4 elements across
    (width over the mean side of its triangles, under 3.8, as diagonals make
    a true 4 measure 3.98). A face is the surface members' Gmsh pieces joined
    across shared edges, unless a curve member lies along the edge, or a curve
    connection that is a support or joins a curve member, or the pieces turn
    more than 30 degrees there (a corner). A curve connection joining plates
    alone continues the plate: `sliver_shell`'s 420 plates are joined so
    along every edge, and are not 420 faces. The width is that of the face's
    convex hull in its best plane, so the arm of an L is not warned of.
    Measured at 1 m: TC 5 1.1 across (0.5 m: 2.0, 0.25 m: 4.1), `slab_01` 3.5
    (clamp moment 0.910 of q L^2 / 12, above), `structure_01` 3.3,
    `building_01` 8 faces, `portal_frame_shells` 11 (flanges 0.15 m wide),
    `sliver_shell` 2.
  - `W-MSH-007`, in buckling and modal analyses and models with a combination
    analysed to second order: a curve member fewer than 4 elements long.
    TC 5 without its roof bracing (each column a cantilever) at 1, 2, 3, 6 and
    12 elements a column: mode 1 0.5574, 0.5497, 0.5492, 0.5491, 0.5491;
    mode 2 2.5595, 2.1829, 2.1598, 2.1539, 2.1535; mode 3 6.8133, 5.2551,
    4.9823, 4.9126, 4.9078 (3 elements: +0.02, +0.3 and +1.5%).
- **FRD/DAT parsing is duplicated on purpose** between `results_parser.py` and
  `ccxquery/parsers/`; `ccxquery` is a standalone debugging tool.
