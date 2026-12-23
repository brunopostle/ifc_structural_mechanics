# Beam Section Orientation

CalculiX's `*BEAM SECTION` second data line is the direction of the section's
local 1 axis. The first dimension (`RECT a`, `BOX a`) is measured along it, and
for `SECTION=GENERAL` the first inertia `I11` resists loads acting along it.

IFC maps the profile's Y dimension (depth) onto the member's local z, which
`IfcStructuralCurveMember.Axis` defines. So the writer always gives CalculiX the
**IFC local z** (`member.local_axis[2]`, via `_get_beam_normal()`), with
**depth-first dimensions** and **`I11 = Iy`**. In the domain model
`moment_of_inertia_y` is the strong-axis value for a section deeper than wide.
A member has no `local_axis` when the file gives no usable `Axis` (IFC2X3 has
no such attribute; one along the member is no use). Its section is then placed
by `_default_section_direction()`, depth as near vertical as the member
allows and along global X for a vertical member, and one warning lists the
members for which that matters (`_section_has_a_direction()`: not a circle,
a round tube or a square) (`pfk`).
`tests/validation/test_pipeline_benchmarks.py` checks both axes.

**Equivalent rectangles.** A section that is not a solid rectangle is written
as `RECT a, b` with a material of its own (`MAT_EQ_<member>`):
`converters/section_profiles.equivalent_rectangle()` gives
`a = sqrt(12 Iy / A)`, `b = sqrt(12 Iz / A)` and a factor `A / (a b)` that
scales the elastic modulus and the density, so EA, both EI and the weight per
length are exact. The material is orthotropic (`*ELASTIC, TYPE=ENGINEERING
CONSTANTS` with an `*ORIENTATION` along the member): `G12` and `G13` are set
so that `G12 a b = G A_shear,y` and `G13 a b = G A_shear,z`. Note the absence
of 5/6. That is calibrated, not derived: with these strongly orthotropic
materials the I-section benchmarks come out right with 1.0 and 12 to 18% short
in shear with 5/6. An isotropic rectangle with a Poisson's ratio behaves as
5/6 (a simply supported 0.3 m square matched to 0.01% with nu = 0.3); with
the nu = 0 that beams have it shears with its whole area as well (`aiz.101`).

**Torsion.** CalculiX puts one solid element across a beam's section, which
can only warp as `x2 x3`, so an `a` x `b` beam twists with
`4PQ/(P+Q)`, `P = G12 a b³/12`, `Q = G13 b a³/12`
(`expanded_rectangle_torsion_stiffness()`; measured to three figures). Two
shear moduli cannot match two shear areas and a torsion constant, so
`equivalent_shear_moduli()` picks by section type:

- Open sections keep their shear stiffness; torsion is far too stiff (I
  section 30 times). Nothing can be done about this with a rectangle.
- `TORSION_MATCHED_SECTIONS` (circular, hollow circular, hollow rectangular)
  get both moduli scaled by one number so that torsion is exact; their shear
  stiffness is then too high by that number (bar 1.1, box 1.4, thin tube
  1.9). They need `torsional_constant` on the section, else shear is matched.
- A solid rectangle gets 5/6 of the material's shear modulus along its
  depth, since it too shears with its whole area (`aiz.101`), and the one
  across its width is set so that torsion is exact
  (`rectangle_shear_moduli()`, `aiz.53`); left alone a square is 18.5% too
  stiff in torsion and 20% in shear. It is written with a material of its
  own (`MAT_RT_<member>`) and an `*ORIENTATION`, real modulus and density,
  so its stresses stay meaningful. The width modulus comes out near 5/6 of
  the material's: 3% above for a square, 4% for 1:2, 17% for 2:1 (deep).
  Deeper than about 2.1:1 it would need more than the material's own
  modulus and soon more than any, so it is held at G and the depth modulus
  raised until torsion is exact: shear along the depth is then 4% stiff at
  3:1, 9% at 5:1 and 14% at 10:1 (`W-SEC-001` gives the figures).
  Measured: `cantilever_01` under its weight is Timoshenko's to 1e-6 at a
  0.5, 0.25 and 0.1 m mesh (it was 0.29% stiff at all three with the
  material's modulus), and 0.06% stiff on its side.

`TestTorsion` checks all of these by reading the twist from the solver's nodes.
Do not measure torsion from a tip deflection: it is read on element faces,
where the rotation of the member adds to it.

A new section type only needs `A`, `Iy`, `Iz` and the two shear areas in
`domain/property.py`, plus an extraction handler (and `torsional_constant`
with an entry in `TORSION_MATCHED_SECTIONS` if it is closed). In the extractors, test hollow IFC profiles before solid
ones: `IfcCircleHollowProfileDef.is_a("IfcCircleProfileDef")` is true. A
channel is `IfcUShapeProfileDef`. A profile with no handler raises
`ModelExtractionError`; never fall back to a default section.

**The open profiles' A, Iy and Iz come from their outline** (`94g.26`,
`converters/profile_geometry.py`): IfcOpenShell's corners for I, asymmetric I,
T, L and U, fillets and edge radii as tangent arcs in 256 pieces, integrated
by Green's theorem. HEB 160 and IPE 300 are their tables' to 1e-4; the plates
alone were 3.6% short in area and 3.2% in Iy. IfcOpenShell's own
triangulation draws a fillet as one chord (0.6% too much area), so do not use
it for this. An asymmetric I is about its own centroid (its flanges were once
averaged); its `dimensions` stay averaged. A sloped flange or leg follows
IfcOpenShell (an I's thickness at the flange edge, the others' nearer the
web; IFC's text does not say), with `W-SEC-004` unless Pset_ProfileMechanical
gives A, Iy and Iz. The torsion constant and shear areas are still those of
the plates. A dimension IFC requires that is missing raises `E-SEC-004`; T,
L, U and asymmetric I once took 0.1 or 0.01 m in its place.

**An angle is analysed about its principal axes** (`94g.37`). Its product
of inertia (`Section.product_of_inertia`, from the outline or
Pset_ProfileMechanical's `MomentOfInertiaYZ`) turns them from its legs, 45
degrees for equal legs. `Section.turn_to_principal_axes()` sets
`principal_angle` (right-handed about the member's x, from local z) and makes
the second moments, shear areas (their flexibilities turned as a tensor) and
fibre distances those about the principal axes;
`profile_geometry.principal_axes()` does the arithmetic. The writer turns the section's first
direction by it (`_principal_direction()`), for equivalent rectangles and
U1 alike, so section forces and `section_axes` are about the principal axes.
The centroid offset stays in local y and z (`_centroid_shift()` goes by the
untouched `_get_beam_normal()`). A turned section bends out of a plane frame,
which is then no plane structure. Measured: a 400 x 200 x 20 angle
cantilever under its weight is within 0.4% of unsymmetric bending down and
across, towards its upright leg (`TestAnglesBendAboutTheirPrincipalAxes`);
about its legs it did not move across at all. A T, channel or I has no
product of inertia and is not turned.

**A member whose centroid is off its reference curve is eccentric** (`94g.35`).
IFC puts the origin of the profile, after its `Position`, on the curve, x along
local y and y along local z; a parameterised profile has the middle of its
bounding box there. `Section.centroid_offset` (local y, z, in m) is the
outline's centroid moved by `Position` (`MembersExtractor._place_section()`);
a `Position` turned other than 180 degrees raises `E-SEC-007`, as the
inertias would turn too. `Section.fibre_distances` are the outline's, from the
centroid, for `max_normal_stress_Pa`. Everything is built on the curve's nodes
as for any member; last, `_offset_eccentric_members()` gives the member's
elements copies of its nodes at the centroid, each joined to its node by a
stiff link (in `_rigid_links`), and `_offset_references` maps a copy back.
Lookups by member nodes at write time (`_support_member_nodes()`,
`_find_connection_nodes_at_location()`) map them, and loads along the member
are shared out on the curve (`_elements_on_reference_curves()`), its weight on
the elements as they are (`weighed_elements`). **CalculiX's `OFFSET1` and
`OFFSET2` are no use**: they move the expanded section and nothing else, and
a pull on an offset cantilever's node bent it not at all (measured on 2.23).
**The links are sized by stiffness** (`_offset_link_side()`): one adds about
`e E I / (E' I' L)` to a member's deflection, made 1e-5; a link much thicker
than its length is a badly shaped solid and put a cantilever's reactions out
by 2e-4, and one much thinner bent 8%. A centroid across the plane of a plane
frame makes it no plane structure. U1 members cannot be eccentric
(`E-SEC-008`). `TestEccentricMembers` pulls a bar moved by its Position and a
T along their curves against P e L² / 2 E I (1e-5).

**A surface member's openings are the other bounds of its face** (`2uq`,
`SurfaceMember.holes`, `entity_identifier.face_loops()`). Only `Bounds[0]` was once
read, so an opening was solid, and the hole's outline became the member if it came
first. They are meshed as holes, so weight and area loads leave them out of
themselves, and `_point_on_surface()` keeps a column passing through one from being
pinned to the slab. One that is not clear inside the outline and the others raises
`E-IFC-002` (`_check_holes()`); a surface connection's face with one raises
`E-SUP-004`. No example model has one.

**A plain `IfcFace` is read on the plane through its corners** (`94g.30`,
`entity_identifier.implied_face_axes()`). IFC wants an `IfcFaceSurface` for a
surface member or connection; Bonsai's face template (`ShapeBuilder.face()`)
writes an `IfcFace` of an `IfcPolyLoop`, and every surface member made in Bonsai
was refused. Its normal is the right-hand winding of its outer bound, its x the
default of `IfcAxis2Placement3D`; one `W-IFC-004` lists them. One that is not
plane raises `E-IFC-002` (`E-SUP-004` for a connection). A surface connection
only needs the axes when its condition differs by direction.

**A surface member a little out of plane is filled through its outline**
(`gmsh_geometry.add_plane_surface()`, which the wind module's CFD surface uses
too). OpenCASCADE makes a plane surface only through corners within about 5e-7 m
of one, whatever the member's size. Single-precision coordinates, as Blender keeps them, are out by up
to a unit in the last place, 5e-7 m at 6 m: 64 of the 420 plates of a shell made
in Blender were 0.5 to 1.0 um out of plane and could not be meshed (`E-MSH-001`),
and every plate up to 0.48 um could. No Gmsh tolerance option changes this. A member
within 1 mm of a plane (`FACE_PLANE_TOLERANCE`, as for a plain `IfcFace`) is
`addSurfaceFilling()` through its outline instead: it passes through the corners as
the file gives them (on those 64, at most 1.2 um from their plane), and still
shares nodes with its neighbours after `fragment()`. Projecting the corners onto a
plane would not do: each member has its own copy of a corner it shares, and moving
them apart would leave neighbours without shared nodes. Gmsh meshes a filled surface
a little differently: `test_corner_a_micrometre_out_of_plane` (slab_01 with a
corner raised 3 um) has 151 elements against 155 and deflects 0.2% less.
Filling takes one outline, so such a member with an opening, or one further out,
raises `E-MSH-009`. OpenCASCADE crashed (a segmentation fault) on an opening in an
outline it would not make a plane through, where it raises on the outline alone,
so a member with openings is tried without them first.

**Area loads follow the member's outline.** Where one surface member lies
inside another (a landing on a floor slab), fragmenting gives each element to
one of them. `_load_element_sets()` applies an area load to every shell
element within the loaded member's outline, whoever owns it, and a load on a
curve member to the elements in its geometry (`_geometry_element_sets`): a
beam lying inside another once had its loads left out with a warning.

**A shear modulus the file gives is used** (`v0u`). A material with Young's
modulus, Poisson's ratio and a shear modulus more than 1% from E / 2 (1 + nu)
keeps all three (`Material.shear_modulus`, `W-MAT-004`): wood is about 16 times
softer in shear than E along the grain, and plywood used as sheathing about 6
times softer than its isotropic G, so its racking stiffness came out 6 times too
high. Within 1% the material is isotropic and nothing changes; with no Poisson's
ratio, G gives it (E / 2G − 1) as before.

- Beams: `_shear_modulus()` gives the shear moduli of `MAT_RT_` and `MAT_EQ_` the
  given G, along the member. `G23` (in the section's plane) stays E-based. U1
  elements read only E and nu and keep E / 2 (1 + nu).
- Shells: `MAT_<id>_SH`, `*ELASTIC, TYPE=ENGINEERING CONSTANTS` with E and nu
  alike in every direction and G for all three planes (no rolling shear: the
  file has no value for it), and an `*ORIENTATION` per member with 1 along the
  member's local x (`SurfaceMember.local_x`: the `RefDirection` of the face's
  `IfcPlane`, or what `IfcAxis2Placement3D` implies) and 2 square to it in the
  plane. Such a material is equally stiff along 1 and 2, so the orientation
  matters only for a grain at an angle to local x: at 45° the panel is stiff in
  shear and soft in tension. A face with no plane raises `E-MAT-006`.
- Measured: CalculiX applies a shell's orientation exactly (an S8R strip
  stretched at 45° to its material axes: reaction 2019.2 N, by hand 2019.2 N).
  `TestShearWallOfPlywood`, the `TestShearWall` wall at G = E / 16, is 3% stiffer
  than Timoshenko's deep cantilever with that G (0.8% with the isotropic G, 5.3%
  at E / 40 at a 0.5, 0.25 and 0.125 m mesh alike): its foot, held across the
  whole width, stops the shearing near it. Turning local x by 90° changes
  nothing.
