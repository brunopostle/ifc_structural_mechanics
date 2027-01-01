# Connections

CalculiX expands beam and shell elements into solids, so their nodes have **no
rotational degrees of freedom**. This drives everything about joints:

- `*EQUATION` on DOF 4-6 between two beam/shell nodes is accepted and does
  nothing. `*RIGID BODY` and `*MPC BEAM` on such nodes are rejected. Never use
  them to make a joint rigid.
- **The only rigid joint is a shared node**, where CalculiX builds a knot.
  `UnifiedCalculixWriter._merge_rigid_connection_nodes()` merges the coincident
  nodes of every unreleased member at a connection.
- **Members that stop short of the joint** (rigid end zones: a column ending at
  the beam soffit) are bridged with a stiff B31 link, written by
  `_write_rigid_links()`. Links are not in `self.elements` or `EALL`. Where no
  member reaches the connection (`building_02` has two, with 115 links for
  its 117 eccentric ends) the nearest member end is the joint and the others
  are linked to it: the connection itself has no node (`aiz.88`). A gap at a
  joint whose relation is a plain `IfcRelConnectsStructuralMember` is refused,
  `E-JNT-010` (it was bridged with the warning `W-JNT-013` until 7om): IFC
  states the offset with `IfcRelConnectsWithEccentricity`, and read as a rigid
  link a gap drawn by mistake and one meant look the same. Agreed with
  Jesusbill, ifc2ca refuses it too (IfcOpenShell#10546, 2026-12-15).
  `building_02`'s 117 ends are all stated. homemaker-addon drew its colonnade
  columns 0.2 m off the trace until 68b7baf;
  `tests/test_data/hinged_wall_without_footing.ifc` was edited to match, with
  the columns on the trace and the corner columns joined at the beams' corner
  connections.
- **A connection further than 20 mm from a member it joins is refused as the
  file is read** (`94g.46`, `ifc/connection_reach.py`, `E-JNT-011`), every
  pair with its distance in one error: a point connection off a curve
  member's polyline, or off a surface member's plane or outside its outline
  (the outline itself, not its convex hull); a curve connection's edge or a
  surface connection's face is measured at its nearest point. A private
  house model had 150 such pairs, floors and beams drawn 171 mm above the
  walls they bear on, found one at a time after Gmsh, for curve members only.
  Pairs related by `IfcRelConnectsWithEccentricity` are not measured, and
  neither is a curve member running along a curve connection within 2 m
  (`MAX_LINE_OFFSET`, the longest rigid link): a downstand beam's line joint
  takes its offset from the geometry
  (`tests/test_data/eccentric_downstand_beam.ifc`, 0.32 m). 20 mm is above
  coordinate rounding and below every gap drawn on purpose in the examples
  (0.1 m and more). The writer's checks (`E-JNT-001`, `E-JNT-010`) stay as the
  last line, and are tighter for curve members (1 mm).
- **A point support that its members stop short of has a node at its
  vertex** (`my7`, `_bridge_supports_short_of_their_members()`): the support
  acts at the end of the offset arm, and the nearest end of its rigidly held
  curve members is linked to that node. Before, a support one member reached
  through a stated eccentricity found no node within 0.1 m (`E-SUP-002`). An
  unstated gap is refused as at a joint (`E-JNT-010`). A lone member's
  releases are the support's own (`support_restraint`), held at the vertex,
  which is the same through a rigid arm. A cantilever clamped 0.5 m off the
  end of its member deflects as one clamped at the end, to every figure, and
  the support's moment has the arm in it.
- **An eccentricity stated only in `IfcRelConnectsWithEccentricity` is drawn
  before meshing** (`d36`, `ifc/eccentricity.py`). Where the member stops
  short of the connection, the geometry is the eccentricity and the
  `ConnectionConstraint` is not read: writers disagree about it. IFC measures
  `PointOnRelatingElement` in the member's axes from the start of its
  reference curve (u = 0); ifc2ca from the member's start *joint*
  (`building_01`'s beams give 8000 mm for 7550 mm members with 225 mm gaps at
  each end, and `EccentricityInX` with the opposite sign to IFC's); RFEM 6
  from the connection. Where the member is drawn up to the connection (RFEM's
  `structure_01`), the member's end is cut back to the point the constraint
  gives, and the link above joins it. The point is the first of these to fall
  on the member: IFC's reading, then `EccentricityInX/Y/Z` from the
  connection with IFC's sign, then measured from the connection
  (`W-JNT-011`, Bruno's decision 2026-11-14; not when `EccentricityIn*` state
  an offset). On no reading, across the member, along its span, of a surface
  member or at a line or surface connection, `E-JNT-006`: left out, the
  member would be longer and stiffer than the file says (RFEM's columns
  0.046 mm instead of 0.082). In all eight example models and the test files
  only RFEM's two columns are cut.
- **A joint in a surface that one eccentric member is joined to joins the
  surface** (`W-JNT-012`, Bruno's decision 2026-11-14). RFEM relates its
  column tops to the column alone; the slab runs through them. With one
  member that does not reach the connection the link has nothing to bridge to
  and the end hangs free (the slab flew off at 6e8 m). The surface members the
  connection lies on are joined to it, rigidly, as ifc2ca's file states: RFEM's
  `structure_01` then gives ifc2ca's results to four figures (columns 0.082
  and 0.092 mm, slab 0.433 at 0.5 m; RFEM's own is 0.441). Only one member:
  where several meet they are linked to each other already, and
  `building_02`'s two joints that lie in a slab off every member are left as
  they were.
- **A point force or a support on a beam node is put on a knot** (`aiz.76`,
  `aiz.91`, `mc1m`, `_knot_loaded_and_supported_beam_nodes()`). On a beam node that is not a knot CalculiX
  puts a force on the four corners of the expanded cross-section, a quarter
  each (`gen3dforc.f`), and dents them more the finer the mesh: a column
  under a load on its top shortened 6.6% more than PL/EA at a 0.1 m mesh,
  and an I section (its equivalent rectangle) under a load at midspan sagged
  1.2% more than Timoshenko's beam at 0.25 m and 3.1% at 0.05 m. A short
  thin link at right angles, its tip free, makes the node a knot: the column
  is right to 0.03% and the I section to 3e-6 at any mesh. A `*BOUNDARY` on
  such a node is soft in the same way, the extra all in the element at the
  support: a 5 m bar of a 0.109 m square section pushed 1 mm along its length
  between two pins took 0.994, 0.971 and 0.916 of EA delta / L at a 1, 0.25
  and 0.1 m mesh (hand-written input, CalculiX 2.23), and a roller under a
  force along the member left the force on the corners. So every support
  node of a beam gets a knot too, unless the support holds a rotation:
  CalculiX makes a knot of a node held in one (EA delta / L to 1e-7 with the
  top held in torsion), and at a clamp, which holds all three, a link holds
  the section against warping as well, which beam theory leaves free (a
  clamped 0.2 x 0.4 m cantilever 1.9% stiffer in torsion at any mesh). The
  Bonsai frame's pinned bases moved its base F1 (`test_user_models.py`) from
  a value that drifted with the mesh to one that does not. The knot links
  are in `_knot_links`, not `_rigid_links`, and their element sets are named
  `KNOT_LINK_<id>`. B31 beams (`--element-order 1`) were exact without knots
  in every case measured.
- **Beams have no Poisson's ratio** (`aiz.91`, `_BEAM_POISSON`): their
  materials (`MAT_RT_`, `MAT_EQ_`) are written with nu = 0, their shear
  moduli as before. Beam theory has no use for it, and in an expanded beam
  it makes the section contract as it bends, which a knot (clamped end,
  joint at an angle, link, arm, point load) stops: a cantilever was 1.2,
  0.75 and 0.5% stiff at a 0.5, 0.25 and 0.1 m mesh with nu = 0.2 and is
  exact at all three without (once its shear modulus was put right,
  `aiz.101`); a beam with a knot at every node was 24% stiff
  with nu = 0.3. Knots cost a beam nothing now. Shells keep theirs: a shell
  node that is a knot has its thickness held, which stiffens the slab there
  (a cantilevered slab clamped through knots along a line: 3% of its own
  deflection at a 0.25 m mesh, nu = 0.3).
- **Never tie the two ends of a rigid link in translation as well.** They are
  apart, so equal translations plus a rigid link means no rotation, which clamps
  the joint. `_write_point_connection()` skips nodes in the same
  `_rigid_link_groups()` group.
- **Released members** get their own node (split off if the mesh shared it)
  and DOF 1-3 equations: a ball joint. A rotation that is *not* released is
  taken away again by `_build_release_hinges()`: two stiff arms, one on the
  member end and one on the joint, side by side along a released axis, with
  their tips tied in the directions across the arm. U1 members (opt-in) are
  excluded: no link elements next to U1 on stock CalculiX, so they stay full
  pins, with a warning.
- **The anchor** is the member a joint is built on: its node stands for the
  joint and the others are hinged to it, so its own release is not built. A
  member held rigidly there if any; else one whose free rotations are free for
  every other member too (exact: the others follow the joint or not as their
  own releases say); else, of two members, the first, with the other hinged
  about every axis either is free about. Three or more with none is
  `E-JNT-009` (`sck`): the joint would turn by itself. Until 2026-12-04 the
  first member was the anchor whatever its release: released in the plane
  against one released across it made a rigid joint, and W-JNT-007 said the
  anchor was a pin.
- **A semi-rigid joint** (`3ic`, a finite member-side `RotationalStiffness`)
  is a release hinge whose arm tips, about the spring's axis, are joined by a
  spring instead of a tie: an arm along a measures the rotation about c by
  its tip's movement along c × a; that movement over the arm's length is the
  first translation of a node of its own carrying a `SPRING1` of the
  rotational stiffness, as for a support's rotational spring (`supports.md`:
  SPRING1 on DOF 4-6 does nothing). With no rotation released a second arm
  measures the rotation about the first. Its nodes are in `SPRING_NODES` but
  not `ALL_BC_NODES`: its force is no reaction. Checked in
  `TestSemiRigidJoint` (tip deflection and rotation jump P·L/k exact to
  1e-5, in and out of the plane). The spring acts against the anchor, a
  member held rigidly at the joint; with none (every member released or
  sprung) the joint would be a node with no stiffness, which is `E-JNT-008`,
  as is a spring next to U1 members.
- **An eccentric member end is hinged where it ends.** A rigid link carries
  the joint out to that point first, so the reaction keeps its lever arm.
- **A joint can sit along a member's span.** Every connection position inside
  a curve member is seeded with a mesh node (`_seed_support_points()`), and
  `_find_connection_nodes_at_location()` targets the point of the member
  nearest the connection, not its nearest end.
- **Hinged edges between surfaces**: surfaces sharing an edge share its nodes
  after `fragment()`, which is a rigid joint. A surface member released about
  that edge gets copies of the edge nodes (`_release_hinged_edges()`), tied to
  the originals in DOF 1-3 (`_write_edge_hinges()`); a row of ball joints along
  a line is a hinge about it. Both nodes of each pair are knots (see Skew supports in `supports.md`).
  Where a support holds the copy and not the original, the original is the
  dependent side of the tie (`aiz.106`); it was once left out, and the members
  came apart at that node with the reactions balancing.
- **Surfaces that nearly meet are stopped before the solver** (`510`,
  2026-12-03, balrobs' portal of shell plates). Points the same to a
  micrometre (`COORD_PRECISION`) are one; a corner a hundredth of a
  millimetre from another surface's is meshed with slivers, and CalculiX
  stops on a shell whose corner normal is under 1e-10 (`gen3dnor.f`: twice
  the area, in m²) with "size of estimated", naming nothing. Measured on his
  web plates overlapping at the knee: 0.01 mm off fails (2A = 9e-11), 0.3 mm
  runs (8.6e-8), exact runs. `_check_shell_elements_have_an_area()` raises
  `E-MSH-008` with the surfaces at the slivers. **Do not merge close points
  to make it run**: moving a corner can leave a plate no longer planar, and
  moves the edges that end there, pulling an edge away from another
  member's point that lay on it and would have been joined to it. Which of the points is meant is the user's to say.
- **A joint's tie leans on whichever node is free** (`aiz.107`,
  `_write_tie()`, used by release hinges, ball joints and hinged edges): a
  support holding a released member's end and not the joint once left the
  tie out, and the other beam came loose. Where every node of a tie is decided
  already and supports do not hold them all, `E-JNT-005` stops the analysis;
  no example model reaches it. A support that holds a rotation is checked
  against the ends of every member with an element at its nodes, tied ones
  too (`_member_ends_at()`): with the support's own members alone a correct
  solver force was taken for a mistake and halved.
- **A curve member lying in a surface member bears on it along its length**,
  connected in the IFC or not (`_build_line_bearings()`). Example models
  connect a slab at its corners only; without this the edge beams carry
  nothing and the slab spans corner to corner (`building_02` gave 462 mm).
  Each beam node the shell mesh does not share is tied in DOF 1-3 to the
  triangle it falls in, with that element's shape functions. It is a hinge
  line, and one warning reports how many members were tied. The shell nodes of
  a tie are knots, the beam's already (see Skew supports in `supports.md`). Not tied: nodes
  on a rigid link, nodes in any earlier equation, and ties that would lean
  on a restrained shell node (CalculiX reports that force at the tied node,
  so it goes missing from the reactions). A member needs two nodes in the
  surface, so a column passing through a slab is left alone.
  `--strict-connections` (`AnalysisConfig.get_strict_connections()`) leaves
  the ties out and the warning then says what was left unconnected.
- **`*EQUATION` data lines take at most four terms.** Use `_write_equation()`.
- **A curve member meeting a surface member at one point** (a column ending
  on a slab or passing through it) is pinned to it there by the same code,
  unless a connection of the file already joins them at that point.
  `_seed_crossings()` in the geometry stage puts a node there in both meshes.
- **A line connection of the file joining a beam and a slab joins them all
  along it** (`aiz.51`, `_line_joints()`), under strict connections too.
  It was once taken for a point at its midpoint: a knot there, or one rigid
  link from a downstand beam, and the slab hung from it. The geometry stage
  meshes the line into the slab and the beam with the same nodes along it
  (`_seed_line_joints()`, `_conform_line_joints()`: the beam is split at the
  line's ends, also where it runs past them as a lintel does (`94g.53`; it
  was not, and stopped with `E-JNT-002`), and at the image of every point on
  either, and each pair of
  pieces is transfinite with one count; the pieces are found after
  `fragment()` by distance, since it moves vertices it merges, across the
  rounding of `_coord_key()` too, `9ot`). Rigid (neither member released
  about the line): the nodes are merged, or joined by a rigid link where the
  beam is eccentric (a downstand beam; `IfcRelConnectsWithEccentricity` is
  taken from the geometry, and one stated only in the relation is
  `E-JNT-006`), in `_merge_rigid_connection_nodes()`.
  Released: each beam node is tied in DOF 1-3 to the slab node at its foot,
  through a link where eccentric (`_build_line_joints()`). **Not with arms
  or equations**: tying a slab's middle surface reaches neither its normals
  nor its rotation, and a slab clamped that way to a beam held against
  twisting came out 40% too flexible in its own share. A line connection
  joining two curve members raises `AnalysisError`. `TestSlabJoinedToBeamsAlongALine`
  has a strip between stiff beams against q B^4 / 384 D and 5 q B^4 / 384 D
  (0.5% and 0.14% at a 0.25 m mesh). A surface member hinged about such a
  line is a hinge with the beam only: `_release_hinged_edges()` takes the
  surface members of a connection alone.
- **A member nothing stops spinning about its own axis is held**
  (`_hold_spinning_members()`): rotation about its axis is restrained at one
  of its supports, with a warning. Ball supports at both ends of a beam are
  the usual cause. A member is held by a support that restrains that
  rotation or by a member across it that it joins without a torsional
  release. Members in line turn together and hold nothing for each other:
  they are one run, held once (`aiz.72`), at a support at an end of the run
  if it has one, else at a joint inside it (measured to 0.1%: only the
  torsion of members in line is restrained there). The support is given
  the rotation to hold (`connection.torsion_hold_axes`, `aiz.74`):
  `support_restraint()` returns it with what the file says, so it is
  written in the support's set, its moment is in the reactions, and along
  a skew axis (a rafter, a brace) the arm and equations are those of a
  skew support; `_build_support_arms()` runs after this step for that
  reason. Only on a line support along a global axis is it a `*BOUNDARY`
  at one node (`_torsion_holds`). Only reported: runs with no support of
  their own, and skew ones on line supports or in a model with U1 members.
  **A member across holds a run only if it cannot swing with it**
  (`aiz.79`, `analysis/spinning.py`): `free_runs()` counts what is free
  with every member and joint a rigid body, rigidly joined ones merged,
  and holds each run whose turning is still free (a beam on two balls with
  an arm hanging from one end; a mechanism under load, once 7480 km of
  deflection). It can only add holds, and it takes a member the mesh ties
  to a surface (`_curve_members_on_surfaces()`) or one joined to a member
  it does not count as held, so it misses mechanisms through slabs rather
  than invent ones there.
- **A movement of the whole structure that nothing resists is reported**
  (`zb7`, `W-SUP-008`, `analysis/rigid_body.py`, `_report_free_movements()`
  after the writer's own holds). The structure is one rigid body there, so it
  finds only real mechanisms and misses those inside it (spinning and the
  plane hold look for those). `Two_Span_Beam.ifc` had three supports free
  along the beam: CalculiX solved it without a word, the whole beam 5.8 mm
  along its length. Not held for the user: which support should hold it is
  theirs to say.
- **A plane truss or frame that can leave its plane is held in it**
  (`_hold_plane_structure()`, `94g.3`). `analysis/plane_structure.py`:
  `plane_normal()` recognises one (curve and surface members in one plane
  of any direction, loads, the self-weight of load cases and gravity in it,
  section axes (principal ones: an angle is no plane structure, `94g.37`)
  and supports in and across it; a straight run takes the
  plane of its loads) and returns its unit normal, exactly a global axis
  when it is one (`global_axis()`). `out_of_plane_freedoms()` counts what
  nothing restrains, with members and joints as rigid bodies tied by the
  file's connections and supports (a surface member in translation only,
  which can only overcount). If any, every node gets the translation
  across the plane restrained (a `*BOUNDARY` of its own, not in
  `ALL_BC_NODES`, so not in the reactions; in a skew plane an `*EQUATION`
  per node, `_plane_hold_equations()`, with what its support holds put in
  and arm and hinge tips left out), `spinning_members()` says where to hold
  what can still spin (in a skew plane with a stiff arm along the normal,
  `_build_spin_arms()`), and one warning reports it (`94g.9`).
  An `*EQUATION` on a shell node ties the mean of its top and bottom
  layers only (see Skew supports in `supports.md`); the plane hold's is across the shell,
  where that does not matter. Linear static
  only: buckling out of the plane must stay possible. A plane model that
  stands up (`beam_01`, `portal_01`) is untouched. **Never restrain a
  rotation at a node inside a member in bending**: CalculiX's rotational
  restraint of a beam node is approximate, and doing so moved a portal's
  moments by 3% and made them unequal. Hold rotations only at a pinned end
  or at a support, as `_hold_spinning_members()` does.
- **Curve members that touch share a node, connection or not** (`aiz.80`).
  `fragment()` gives a beam ending on the span of another, or two that
  cross, one node there, and a shared node is a rigid joint. Where no
  connection of the file joins the two
  (`_curve_members_joined_by_the_mesh()`), one warning counts the places
  (`building_02` has 334: its secondary beams and some columns end on girders
  and have connections of their own that join nothing else), and
  `_hold_spinning_members()` counts the joint as one: those beams were once
  reported as free to spin. Rigid is the decision (2026-10-12): analysis
  programs join members that meet, and the IFC specification, which joins
  members through connection objects alone, says nothing of members that
  only touch. Do not make these joints pins, and do not take them apart
  under `--strict-connections`. `plane_structure.py` counts them as rigid
  joints too (`mesh_joints`, `aiz.81`): a plane frame joined that way was
  once held in its plane when it stood up on its own.
- **A connection is a support only if it has an `AppliedCondition`**
  (`stiffness_properties` in the domain model). Without one it restrains
  nothing, however many members it joins and whatever its type.
- **What a connection holds says nothing about how members are joined to
  it** (`aiz.78`). Members meeting at a pinned support with no release of
  their own (`IfcRelConnectsStructuralMember.AppliedCondition`) are joined
  rigidly: a beam runs on over the support. `analyze_connection_type()` once
  called a support with a free rotation a "hinge", and the writer released
  every member there. There is no hinge type any more (`g2m`): a member is
  released only by its own relation's condition.
- **Supports are never invented or dropped** (`aiz.59`).
  `write_boundary_conditions()` raises `AnalysisError` for a model with no
  support and for a support with no mesh node within 0.1 m; a line support
  with no node on its edge is not moved to its midpoint. It once fixed every
  node at y = 0 when it found no support. A hand-built test model needs a
  real support: `tests/helpers.fixed_support()`.
- **The solver runs the input file as written, once.** `CalculixRunner` does
  not edit it, swap it for another file in the directory, or retry; it
  collects only the result files named after the input.
- **Gmsh is used through its Python API only.** The geometry lives there, so
  the executable cannot mesh it; `GmshRunner` has no executable mode.
- **Line supports** (`IfcStructuralCurveConnection`) keep their end points in
  `connection.edge` and restrain every node on the segment
  (`find_connection_support_nodes()`).
- Writer warnings go through `_warn_user()` to `domain_model.analysis_warnings`
  and from there into `result["warnings"]`.

**Distributed loads** are never written as `*DLOAD`. `P2` on a beam and `P` on a
shell act along the element's own axes, which cannot express a load given in
global directions (they once sent every vertical line load sideways).
`_distributed_load_to_nodal_forces()` turns a line or area load into
work-equivalent nodal forces and they are written as `*CLOAD`. A load with
`coordinate_system == "local"` (IFC `GlobalOrLocal`) is rotated to global axes
first: with a curve member's `local_axis`, or a surface member's face
(`_surface_axes()`, IFC's rule at IfcStructuralItem: x and y along the surface's
u and v, z along its normal; for an `IfcPlane` its `Position`, z its `Axis`
whatever the face's `SameSense`, x its `RefDirection` made square to z, y = z ×
x, all turned by the item's placement; the axes Bonsai draws the load in).
`member.normal` is this z (`7hq`: it was once turned over by `SameSense`). A plain `IfcFace` has the axes its winding
implies (W-IFC-004), a face with no plane none (E-LOD-004). Check any change to loads by summing the applied
load by hand and comparing it with `global_reactions.by_load_case`
(`applied_load_N` there is what was written to the solver, not a check on it).

**A line load may vary along its member or act on part of it** (`aiz.58`). An
`IfcStructuralCurveAction` of type LINEAR or POLYGONAL has an
`IfcStructuralLoadConfiguration`: values with their `Locations` along the member, the
first and last being where the load starts and ends. They become `LineLoad.samples`
(distance from the member's start in metres, force per length);
`_varying_line_load_to_nodal_forces()` integrates them over each element, and
`_seed_load_points()` puts a mesh node at every sample. `portal_01` is loaded on half
of its beam this way and was once analysed with twice its load, because the locations
were not read. `ProjectedOrTrue` is applied in the extractor: a line load per
projected length is made per true length as it is read (`_per_true_length()`, the sine
of the angle between load and member), and an area load per projected area once its
member's normal is known (`_per_true_area()` in `ifc/extractor.py`, the cosine of the
angle between load and normal). Area loads were left per true area until `ek5`
(2026-11-28): snow given per plan area on a 30° roof was 15% too much. A pitched-plate
benchmark checks both (`test_area_load_per_plan_area_on_a_pitched_plate`).
The other distributions (`aiz.58`):

- **SINUS and PARABOLA** have one value, the largest, at the middle of the member, and
  none at its ends. They are `LineLoad.half_wave` (a key of `HALF_WAVES` in
  `domain/load.py`) and `LineLoad.peak`; `magnitude` is the mean value, as it is for a
  load with samples. `_half_wave_load_to_nodal_forces()` integrates them with a
  five-point Gauss rule.
- **DISCRETE** is a configuration of `IfcStructuralLoadSingleForce` with a location
  each. `_create_domain_loads()` returns a list for that reason: one `PointLoad` per
  force, with id `<GlobalId>#<n>` and `action_id` the GlobalId (the check for loads in
  no load case goes by it). In LOCAL_COORDS they keep `coordinate_system = "local"`
  and `member_reference`, and `_point_load_lines()` turns them with the member's axes.
- **A point load on the span of a curve member gets a mesh node**
  (`_seed_load_points()`), whatever it came from. It once went to the nearest node,
  silently if that was within 0.1 m.
- EQUIDISTANT and USERDEFINED actions, the varying actions of IFC2X3 and a warping
  moment raise `ModelExtractionError`; never read one as a constant load.

**A line load along a curve connection goes to the members along it** (`k0pw`,
2026-12-27, balrobs's TC 4b on ISM #4). IFC4: a curve action "may be connected with a
curve member or curve connection, or surface member or surface connection". The
extractor reads such a load along the connection's edge, and `place_connection_loads()`
(`ifc/connection_loads.py`, right after the loads are read) puts each part of it on
the members the connection joins by the rule of load-transfer edges: a curve member
joined to it that runs along it there (`LineLoad.samples` from the member's start),
else a surface member joined to it whose face holds that part (`along_surface`: the
edge of a plate, meshed node for node, the load shared over the shells' edges). A part
no member takes is `E-LOD-018`; the line is cut where it crosses a face's outline or an
opening, so a load over a hole is refused rather than lost. A load in LOCAL_COORDS is in
the connection's `local_axes` and is turned to global axes there; half waves and
DISCRETE point forces along a connection are refused (`E-LOD-002`). `load_totals.py`
counts the action along the connection's edge, so `W-LOD-014` checks what was written.
balrobs's plate with 126 kN/m along an edge buckles within 1% of k = 4, 6.25, 11.11
(`TestLineLoadOnACurveConnection`); nine point loads on the same edge had given +1.5 to
+4.9%.

**An area load may vary over its surface** (`pro.1`, 2026-12-14). IFC4's informal
propositions of `IfcStructuralSurfaceAction` (in IfcOpenShell's `DocEntity.csv`;
the buildingSMART pages refuse automated reading) say what the two varying
distributions are:

- **BILINEAR** is three `IfcStructuralLoadPlanarForce` values at two-dimensional
  `Locations` in the surface's local axes, and the load over the whole surface is
  the plane through them. `AreaLoad.bilinear` keeps them (metres, N/m², in global
  axes unless LOCAL_COORDS); `_linear_area_load_to_nodal_forces()` integrates
  shape function times load over each shell element with a six-point rule exact
  for cubics, so the total and the moment are right at any mesh. Three locations
  on one line raise. Per projected area each value is made per true area by
  its cosine; values at different angles to the face would not stay linear and
  raise.
- **DISCRETE** is point forces (`IfcStructuralLoadSingleForce`) at such
  locations: "point loads must be of type DISCRETE". `AreaLoad.point_forces`
  keeps them; `_surface_point_forces_to_nodal_forces()` finds the element each
  is in (a k-d tree on element centres) and shares it among that element's nodes
  by their shape functions there: the work-equivalent forces, with the force's
  resultant and moment. No mesh node is made at each point, unlike a point load on
  a curve member: a load from a wind analysis may have thousands. A point off the
  face or in an opening raises `E-LOD-003`. Planar forces at points are refused
  (`E-LOD-002`): IFC gives no rule for the load between them, and a rule of ours
  would be a load the file does not state. A tool mapping pressures from a CFD run
  gives each point its pressure times its share of the area.
- Locations are measured from the face's plane: its `Position`'s `Location`, along
  its axes, turned with the item (`SurfaceMember.origin`, `point_at()`); for a
  plain `IfcFace`, from the item's placement, as `IfcAxis2Placement3D` implies.
- **A surface action with a `Representation` of its own raises** (`E-LOD-002`, any
  distribution): IFC's Special Case 1, a load on the part of its item that its own
  face bounds. It used to be read as acting on the whole member. No file we have
  has one.
- Quadrilateral shells (never meshed by default) raise for either: the shape
  functions written are those of three- and six-node triangles.
- `load_totals.py` counts BILINEAR by integrating the plane over the outline less
  the openings (fan triangles, side midpoints, exact for p × q(p)), and DISCRETE as
  its point forces, neither moved: `TestVaryingAreaLoads` in the pipeline
  benchmarks checks totals, moments, a moved plane origin on a pitched plate, and
  a grid of point forces against the Navier deflection of the uniform load.
- **A point action in LOCAL_COORDS is in the axes of the item it is assigned to**
  (`aiz.85`): a member's, or a connection's `local_axes` (the
  `ConditionCoordinateSystem` of a point connection, the global axes when it has
  none). `_point_load()` sets `coordinate_system` and puts the item's GlobalId in
  `member_reference`, a connection's as well; `_to_global_axes()` turns force and
  moment. Assigned to no item, or to a surface connection, it raises.

**A load-transfer surface passes its load to its edges** (`pro`, 2026-12-16;
convention agreed with Jesusbill and balrobs on IfcOpenShell/analysis-models#9,
2026-12-15). An `IfcStructuralSurfaceMember` USERDEFINED with ObjectType
`LOAD_TRANSFER` stands for cladding, a deck that is not modelled or a wind
envelope: it has no stiffness, as RFEM's load-transfer surfaces, SCIA's load
panels and Robot's claddings have none. `ifc/load_transfer.py`:

- It is a `LoadTransferSurface`, kept in `model.load_transfer_surfaces`, never in
  `members`, and never meshed. Its face is read as a surface member's
  (`MembersExtractor._read_face()`); it needs no material or thickness.
- **Bearing edges** are the `IfcStructuralCurveConnection`s joined to it that also
  join another member or have an `AppliedCondition`. How each point's load
  is shared among them follows. An edge connection joined to the surface alone
  takes nothing (RFEM writes those for every edge). A connection that, without the
  surface, joins fewer than two members and holds nothing is left out of the
  meshed model (`ConnectionsExtractor._only_bears_load_transfer()`); the surface
  is left out of every connection's members.
- **When every bearing edge lies on one line**, as at a balcony, the edges take
  the moment of each part of the load about its foot on the edge as well, or the
  surface would turn about them; the moment of the whole load is then kept
  exactly.
- **When they lie on two parallel lines, the surface spans one way between them**
  (`94g.49`, agreed with balrobs on analysis-models#9, 2026-12-30): each point's
  load is shared by the lever rule, the distance from the other line over the
  span (`_lever_shares()`). A uniform load on a rectangle comes out as by the
  nearest edge; 1 kN at 0.9 m of 2 m gave the near edge all of it for 0.55, and
  a load from zero at one edge to its largest at the other 6.0 of 8 kN for 5.33.
  RFEM's strips along x give the same 3.0 and 1.0 kN for 4 kN at 1 m of 4 m.
  - A line may be several edges (two walls in a row); of those the nearest takes
    the line's share. Lines within 1 degree are parallel (`_two_lines()`).
  - Where the surface hangs over a line (eaves), the near line takes more than
    the load there and the far one less than nothing: joists that run on over
    their support, and the balcony's rule in between two lines.
  - **Past the end of its nearest edge, where only part of a side bears, a load is
    shared along the line from that end through it** (Jesusbill there, 2026-12-31),
    as on other surfaces below, where that line meets the other edge: 1 kN at
    (1.2, 1.5) between an edge 4 m long at y = 0 and one 1 m long at y = 2 keeps its
    moment, and by the lever rule lost 0.15 kN m. Where the line misses, the lever
    rule stays, as it does where only the far edge ends short: the nearest edge
    taking all would lose 0.5 kN m at (1.2, 0.5) for the lever rule's 0.05.
  - **It holds only where the other edges bear nothing.** A stiff panel on four
    sides is two-way whatever its shape: RFEM's rigid plate sends most of a line
    load near the short edge to the long ones. The file says an edge bears
    nothing by joining it to no member.
  - **Never the surface's local axes**: the exporter chooses them, and RFEM's x
    and y strips give quite different, equally valid, reactions. A deck held on
    four sides that spans one way would need a property, which nobody has asked
    for.
- **On any other surface each point's load is shared by the lever rule between its
  nearest edge and the edge opposite** (`94g.57`, Jesusbill on analysis-models#9,
  2026-12-30; before, the nearest took all of it, and the resultant of a load
  that is not symmetric moved towards the edge it is largest at). A uniform load
  on a rectangle with four bearing edges gives the same trapezoids and triangles.
  `_share_with_opposite()`:
  - **Opposite is the next bearing edge the line from the nearest edge's nearest
    point through the load meets**, our reading for outlines that are not
    rectangles, which Jesusbill agreed there (2026-12-31); the nearest point may be
    the edge's end, and the line is then not at right angles to it. It takes its
    share where the line meets it, not at its own nearest point: both shares are
    then on one line with the load, and the moment is held whatever the outline.
    A uniform load on another outline is shared otherwise than by the nearest edge.
  - A gap in the outline or an opening between the two does not stop the line.
  - **With no edge opposite the nearest takes the whole**, as a force: the moment
    lost is `model.load_transfer_moment_Nm` by load case, warned of (`W-LOD-019`,
    over 0.1% of the load times the longest edge; the surfaces' own weight too)
    and added to what `load_conversion()` allows (W-LOD-014), so the check still
    finds a load lost.
- The load (CONST, BILINEAR, DISCRETE area actions and point forces, in global or
  the surface's local axes, per projected area made per true area first) is
  integrated on a grid of cells (sides of at most 1/200 of the longer side and
  half a step of the shortest edge, at most 250,000 cells), each side of the
  outline's bounding box a whole number of cells, the cells' area made the face's
  less its openings so a constant load's total is exact. A cell the line between
  its two nearest edges crosses is split between them, linearly in how far its
  middle is from the line (`_shares()`); one as near to three edges or more is
  shared equally; and each cell's force is spread over its width along the edge:
  without the sharing the steps of a 2 m triangle came out 16% high where the grid
  lined up with them. Square cells that did not fit the outline left a strip along
  one side bare: on balrobs's 5 m x 7.5 m panel on four beams
  (analysis-models#9) the long sides took 37.13 and 37.69 kN of 37.5 and the
  corners 28.00 and 28.25 kN of 28.125. Cells that fit but are not square, each
  given whole to the edge its middle is nearer, put 37.69 kN on both; split, the
  edges take 18.75 and 37.50 kN to 0.5 N.
- Each edge's load is summed into 40 equal steps, constant over each: a
  `LineLoad` with `samples` (zero, step, step, zero at each step's ends) on each
  curve member joined to the edge that runs along it, the first such member
  taking a step where two overlap; `moment_samples` likewise for the moment.
- **A step no curve member takes goes to a wall or slab** joined to the edge whose
  face it lies in (`_on_face()`: in its plane, inside its outline or on it, not in
  an opening): the top of a wall, a slab's edge, or a line across either. Its
  `LineLoad` runs along the edge itself, with `along_surface`.
  `GmshGeometryConverter._seed_surface_load_lines()` meshes the line into the
  surface, and the writer shares the load out over the shell edges on it
  (`_shell_edges_on_line()`, each edge once though two shells share it) as over
  a beam; `_check_line_in_mesh()` raises `E-MSH-004` where a loaded stretch has
  no shell edge. A balcony on a wall passes its moment about the wall's top as
  `*CLOAD` on rotations of the shell nodes, which CalculiX makes knots: 1125
  N·m/m on a 3 m wall 0.2 m thick, fixed at its foot, moved its top 2.509e-4 m
  for 2.53e-4 by hand (sides free), and its foot took the 4500 N·m. A moment
  about the shell's normal raises `E-LOD-005` (`_check_in_plane_moments()`). The
  plane-structure test (`plane_normal()`) counts `moment_samples`: without them
  the wall was taken for a plane frame and held out of its plane, and the
  moment went into that hold, not the foot.
  `_varying_line_load_to_nodal_forces()` integrates them exactly over each
  element, so no node is made at each step (`mesh_nodes_at_samples = False`): 80
  extra points per edge would refine the beams for nothing.
- **Raises** for a surface with a load and no bearing edge (`E-LOD-013`), and load
  on a stretch of an edge that no member takes, such as a supported edge with no
  member (`E-LOD-014`). Temperature or displacement on one raises `E-LOD-001`.
- **A supported edge with no member is refused, on purpose** (`pro.3`, Bruno,
  2026-12-19). It would stand for a panel on the ground or a foundation, a wall
  left out of the model, or a line support as RFEM allows. Its load would go
  straight into the support and come back as a reaction, through no element of
  the analysis: nothing in it would be checked, and a wall left out would be
  taken for ground. Model the member that bears it (a wall, a ground beam), or
  leave the edge's connection without an `AppliedCondition` so its load goes to
  the other edges.
- **A surface with a material and a thickness weighs** (`pro.2`, Bruno on #9; it
  was refused, `E-LOD-015`, now retired): density times thickness per area,
  `LoadTransferSurface.mass_per_area`; its stiffness is never used, so the
  material needs no modulus. `transfer_weight()` passes it to the edges as a
  CONST load is passed, once for 1 m/s² along each axis some load case's
  `SelfWeightCoefficients` use and along z (gravity), into
  `model.load_transfer_weight`, not the load groups: those hold what the file
  states as actions, which `W-LOD-014` checks. The writer
  (`_write_load_transfer_weight()`) scales each axis's line loads by the step's
  self-weight acceleration and writes them after `*DLOAD GRAV` in load case,
  `--gravity` and buckling steps, between markers that make the recorder count
  them as self-weight, so `self_weight_conversion` (`W-LOD-015`) weighs them
  against the members' and surfaces' mass (`model.load_transfer_masses`). In a
  modal analysis the same line loads along z, as nodal forces, are the point
  masses (`load_transfer_node_masses()`), written as `MASS` elements with the
  load cases taken as mass and added to both sides of `mass_conversion`. A
  material with no density weighs nothing (`W-MAT-001`), and is refused where
  self-weight or a modal analysis needs it (`E-MAT-003`); with no thickness the
  surface weighs nothing, without a word, as the file gives it no volume.
  Measured: 100 kg/m² on two beams 4 m long, the beams' moment and the reaction
  to 1e-4, the sway frequency to 2% of π/(2L²)√(EI/m), the balcony's torque.
- The edge loads are worked out when the file is analysed and never written to
  it: the file states each load once (balrobs found RFEM writing its derived
  nodal loads next to the surface's own, so a reader applies both).
- `TestLoadTransferSurface` (unit, `tests/unit/ifc/test_load_transfer.py`)
  checks one-way, two-way, balcony, point and BILINEAR splits and the errors,
  and `TestTwoParallelLines` which edges span one way; the pipeline benchmark of
  the first name checks qL²/8 on two beams, evenly loaded and not, and the
  2250 N·m torque of a balcony on one.

**Applied moments** (`aiz.58`) are `Load.moment`: N·m on a `PointLoad`, N·m per
metre on a `LineLoad` with one value (a moment that varies along its member raises).
They are written as `*CLOAD` on rotations 4 to 6. CalculiX makes a beam node loaded
that way a knot, and the moment arrives in the member (measured on hand-written input
at a member's end, between elements and at a middle node, on 2.21 and 2.23). This is
not the `*EQUATION` on DOF 4-6 that does nothing (see `connections.md`). Things to keep:

- A moment per length is shared out to the nodes as a force is. A couple along a beam
  then leaves a saw tooth in the moment diagram of half of what one element carries.
- A moment on a rotation that a support holds by `*BOUNDARY` goes straight into the
  support. `_StepLoadRecorder` notes it and does not pass it on to the file: the
  solver would warn for each one ("zero coefficient on the dependent side", "no MPC is
  generated for the mean rotation").
- `support_node_loads` has six values per node. A support's moment is its member
  ends' less the point moments applied at its own nodes
  (`_moments_on_support_nodes()`), not the nodal shares of a moment per length, which
  the section forces at the end of the member include already (measured: taking them
  off gave 2020.8 N·m for 2000).
- A moment at a node of no curve member raises `AnalysisError`: shells alone have no
  rotation about their normal.
- `plane_normal()` takes a moment about the normal as a load in the plane.
- A load case of moments alone has no force for the reactions to be compared with;
  `BALANCE_NOISE_N` (1 mN) stops rounding from being reported as an imbalance.

**Load steps**: CalculiX keeps loads active from step to step. Every static step
starts with `*CLOAD, OP=NEW` / `*DLOAD, OP=NEW` (`_write_load_reset()`), otherwise
each load case would include all the earlier ones.

**Load combinations are added up, not solved** (`94g.2`).
`LoadsExtractor.extract_load_combinations()` reads each `LOAD_COMBINATION`
group with the factor of every load case in it (`Factor` of an
`IfcRelAssignsToGroupByFactor`, 1 for a plain relation, times the group's
`Coefficient`). The solver runs the load cases only;
`analysis/superposition.combine_results()` multiplies and adds what is linear
in the load (displacement vectors, the six stress components, section force
records, nodal forces at supports, and what each step applied), and
`ResultsExporter._add_one_combination()` runs the exporter itself on that
sum, so magnitudes, von Mises stress, maxima, diagrams, envelopes and support
reactions are worked out by the code that does it for a load case. Never add
maxima or envelopes. One combination is held in memory at a time
(`building_02` has 16). Results go beside each `by_load_case` as
`by_load_combination`; `envelope` stays that of the load cases. Buckling has
no combinations (a warning says so). A load case with neither loads nor
self-weight has no step and adds nothing (`cases_without_loads`). `TestLoadCombinations` checks a
combination against hand values and against one case holding the factored
loads.

**A load case's own `Coefficient` is in its results** (`r37`, 2026-11-30).
IFC4 makes it the factor "common to all loads and load results in this load
group", and it was read only for groups inside a combination: balrobs put
his ULS factors on the load cases of a portal with no combination, and every
analysis, static and buckling, ran his loads unfactored. Now it is
`LoadGroup.coefficient`: a static step writes the case's `*CLOAD` lines
through `_ScaledLoads` (as a buckling step does for a combination's factor),
`_self_weight_acceleration()`, `support_displacement_values()` and the
writer's temperature fields multiply by it, and a buckling step's factor is
the combination's times it. The case's results are those of the factored
loads, so a combination's factor multiplies them again: the literal reading,
which keeps superposition and buckling the same; `W-LOD-013` says where both
differ from 1, since a file may give one partial factor twice. A
`LOAD_GROUP` of loads with a Coefficient is an error (`E-LOD-010`): its
loads are the load case's own, with no factor apart. RFEM's nested term
groups (groups of load cases) are unchanged. `results.json` lists the
factors other than 1 in `load_case_coefficients`; `TestLoadCaseCoefficient`
checks each kind of load.

**The loads written are checked against the file's** (`7fo`, 2026-12-03, after
ifc2ca's load conversion check). Reactions that balance the loads (`imbalance_N`)
say nothing of a load lost, doubled, moved or scaled between the IFC file and the
`.inp`: the solver balances what it was given. `ifc/load_totals.py` adds up each
load case's actions straight from the file, apart from `LoadsExtractor` (load cases
and what they group, values, units of loads, the case's Coefficient, projected
lengths and areas, half waves, LINEAR/POLYGONAL pieces, DISCRETE forces, the point
of a point load), into a force and a moment about the origin; it shares with the
writer only the items' geometry and axes, the declared unit scales and the
placement helpers. The step recorder adds up what was written, less self-weight
(`*DLOAD GRAV` is not a `*CLOAD`; the U1 weight block is marked
`** Self-weight for U1` and kept apart), into `applied_action_totals`;
`check_load_conversion()` compares them per load case and warns (`W-LOD-014`) past
1/1000 of the sum of the actions' sizes (the moment that times the model's size,
plus 0.1 m, `_POINT_LOAD_SNAP`, times the point forces). A model with no load case
is one step of every load group (an action in no group is not applied, `W-LOD-002`). A case with an
action the count does not know is not compared. `results.json` has both in
`load_conversion`, and `tests/conftest.py` fails any test whose results have a case
off: 670 of the benchmarks' cases are compared, the largest difference 0.013 N.
**Self-weight is checked too** (`h0j`, 2026-12-03): `member_masses()` weighs the
file's members (length times section area, or face less openings times thickness,
times density; area and density are the extracted ones), each load case has the
acceleration of its SelfWeightCoefficients and Coefficient read again, and
`analysis/input_mass.py` weighs the input file's elements as written (`RECT a b`,
`GENERAL` area, shell thickness, `*DENSITY`), so equivalent rectangles, openings,
overlaps and U1 weights are all on that side. `check_self_weight_conversion()`
warns (`W-LOD-015`) past 1/1000 of a case's weight, and names any member off by
that much of its own, except one that overlaps another (`W-MSH-001` says so):
`building_01`'s three that lie inside others lose 19.9 kN of 1403 kN, 1.4%, and
its `Dead` is warned of. **CalculiX takes
a shell's thickness from `*SHELL SECTION`** unless the card has the parameter
`NODAL THICKNESS`: the writer's `*NODAL THICKNESS` (the larger of two slabs' at a
node they share) does nothing. Read the other way, `building_01`'s edge elements
weighed 19 kN more than its reactions under `--gravity`, which agree with the
sections' thicknesses to 2.5 N of 48.5 MN (its `Masonry` as exported, 100 times
too heavy).

**Reference results**: `examples/analysis-models/models/<name>/` holds
Code_Aster results for the same IFC files under their `Dead` case (self-weight),
made with ifc2ca of IfcOpenShell v0.9.0: `<name>_Displacements.csv` and
`<name>_Reactions.csv` per node, and the load and equilibrium checks, besides
`<name>.rmed` (HDF5; `CHA/Bld_DISP` with h5py, six components per node stored
component by component). Use them to check any change to joints, supports or
shells.
Compare the displacement field at several points and the reactions, not only
the largest displacement: `structure_01` once matched its reference maximum to
11% with a slab that was too stiff and a wall that was leaning over.

`portal_01.ifc` holds results of its own (`IfcStructuralPointReaction` and
`IfcStructuralCurveReaction` in an `IfcStructuralResultGroup`, in lbf and inches):
reactions, and member end forces. `_portal_reactions_in_the_file()` reads them. They
were computed with a shear area of about 0.79 of the section, where this library
takes the web of an I section, so thrust and moments differ by 2 to 6%; the vertical
reactions agree to 0.02%. Its displacements are in some other unit and are not used.
