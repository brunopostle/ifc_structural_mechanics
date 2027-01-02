"""The warnings and errors the analysis gives, each with a code to look up.

Every warning in ``result["warnings"]`` and every error (the ``code`` of a
``StructuralAnalysisError``, and of each entry of ``result["errors"]``) has a
code such as ``W-SUP-001`` or ``E-SUP-002``: W for a warning, E for an error
that stops the analysis, the stage of the analysis it comes from, and a
number. Within a stage the ones most likely to be met come first. A code is
never renumbered or given to something else; one that is no longer used stays
in the list with ``retired=True``.

``docs/messages.md`` is written from this module
(``python -m ifc_structural_mechanics.utils.messages > docs/messages.md``),
and a test fails when it is out of date.
"""

import logging
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MessageKind:
    """One kind of warning or error: what it says, and what to do about it."""

    code: str
    title: str
    explanation: str
    retired: bool = False


# The stages of the analysis, in the order they run
STAGES = {
    "IFC": "Reading the IFC file",
    "MAT": "Materials",
    "SEC": "Sections",
    "MSH": "Meshing",
    "JNT": "Joints between members",
    "SUP": "Supports",
    "LOD": "Loads, load cases and load combinations",
    "EQK": "Earthquakes given as a response spectrum",
    "SLV": "The solver",
    "RES": "Reading the results",
    "CHK": "Plausibility of the results",
    "BLD": "Members against the building elements they idealise",
    "WND": "Wind loads from CFD",
    "REP": "The report",
    "GTC": "Export to GTCX (Advance Design)",
    "GEN": "Anything else",
}

_KINDS = [
    # Reading the IFC file
    MessageKind(
        "W-IFC-001",
        "More than one structural analysis model",
        "No longer given: a file with several IfcStructuralAnalysisModel "
        "needs the one to analyse to be chosen (--model), else E-IFC-008.",
        retired=True,
    ),
    MessageKind(
        "W-IFC-002",
        "Members without a material",
        "No longer given: such members stop the analysis (E-MAT-001).",
        retired=True,
    ),
    MessageKind(
        "W-IFC-003",
        "Curve members without a section",
        "No longer given: such members stop the analysis (E-SEC-001).",
        retired=True,
    ),
    MessageKind(
        "W-IFC-004",
        "Face with no surface",
        "A surface member or surface connection is an IfcFace, where IFC wants "
        "an IfcFaceSurface whose plane gives its axes. It is read on the plane through its corners: local "
        "z by the right-hand winding of its outer bound, local x the default of "
        "IfcAxis2Placement3D (global x made square to z, or global y if z is "
        "along x). Only the sense of a member's normal (a temperature "
        "difference across it, the side its surface results are given from) "
        "and the axes of a surface support's condition, when it differs by "
        "direction, depend on them. A face that is not plane stops the "
        "analysis. Write an IfcFaceSurface on an IfcPlane to give the axes "
        "yourself.",
    ),
    MessageKind(
        "W-IFC-005",
        "Load or stiffness in a unit the file does not declare",
        "The file's lengths are not in metres, and it gives line or area "
        "loads, point moments or support stiffnesses without declaring a unit "
        "for them in its IfcUnitAssignment. IFC does not say what such a value "
        "means; it is read in units made of the file's length and force units, "
        "as ifcopenshell.util.unit composes them (a rotational stiffness per "
        "radian, whatever the plane angle unit), so in a file in millimetres "
        "an area load is in N/mm², and 5000 meant as 5 kN/m² is a million times "
        "too large. The message says how each kind was read. "
        "Check the loads and reactions in the results, and declare the unit "
        "(an IfcDerivedUnit or IfcSIUnit of the type named, such as "
        "PLANARFORCEUNIT) to make the file say what it means.",
    ),
    MessageKind(
        "W-IFC-006",
        "Derived unit of a single unit",
        "The file declares an IfcDerivedUnit made of one unit to the power one, "
        "such as a modulus of elasticity in psi alone. IFC does not allow it "
        "(IfcDerivedUnit WR1: more than one element, or an exponent other than "
        "one), so other tools may refuse the file or ignore the unit. It is "
        "read as the unit it is made of, which is what it plainly means. To "
        "make the file valid, write the unit from two or more units (kN and "
        "mm to the power -2 for GPa), or leave it out where the file's other "
        "units give it: a modulus not declared is in the pressure unit.",
    ),
    MessageKind(
        "W-IFC-007",
        "Structural items without a placement",
        "These structural items have no ObjectPlacement, and their analysis "
        "model's SharedPlacement is not the project's axes. IFC says the "
        'SharedPlacement "shall be common to all items" of the model, so '
        "their coordinates are read in its axes, as those of the items it "
        "places. RFEM writes its coordinates with Z down and turns them up "
        "with the SharedPlacement, which it gives to curve members and "
        "connections but not to surface members; read in the project's axes "
        "these would lie upside down, apart from the rest. Check the model "
        "in the results is the right way up, and give the items the "
        "SharedPlacement as their ObjectPlacement to make the file say so.",
    ),
    MessageKind(
        "W-IFC-008",
        "Face outlines with their edges out of order",
        "The IfcEdgeLoop of these faces does not give its edges end to end, "
        "each starting where the one before it ends, as IFC requires "
        "(IsContinuous); RFEM writes them so. Taken in the order given, the "
        "corners would cross the face. The outline is read by following the "
        "edges from the first, in its sense, each to the edge that meets its "
        "end, which is the one closed outline they make; a loop whose edges "
        "do not make one stops the analysis. The sense of the outline matters "
        "only for a plain IfcFace (W-IFC-004). Check the outline in the "
        "results, and give the edges in order, each IfcOrientedEdge with the "
        "Orientation that makes it start at the end of the one before, to "
        "make the file valid.",
    ),
    MessageKind(
        "W-IFC-009",
        "Structural items in no analysis model",
        "These structural members or connections are grouped by none of the "
        "file's IfcStructuralAnalysisModel, so they are in no analysis and "
        "are left out of this one. A member taken out of the model while "
        "testing, or added after it was made, is easily forgotten, and the "
        "structure analysed is then another one: a column with a flange "
        "missing buckles sooner. Items of another analysis model are that "
        "model's and are not reported. Put the items in the analysis model "
        "(an IfcRelAssignsToGroup whose RelatingGroup is the model), or "
        "delete them if they are not meant to be analysed.",
    ),
    MessageKind(
        "W-IFC-010",
        "No structural analysis model",
        "The file has no IfcStructuralAnalysisModel, so nothing says which "
        "structural items make up the structure or which load groups belong "
        "to it. Every structural member, connection and load group in the "
        "file is analysed together. If the file holds more than one "
        "structure, or items left over from editing, the analysis is of "
        "all of them. Group the items and load groups in an "
        "IfcStructuralAnalysisModel to say what is analysed.",
    ),
    # Materials
    MessageKind(
        "W-MAT-001",
        "Material without a mass density",
        "The material has no Pset_MaterialCommon.MassDensity, so its members "
        "weigh nothing. That is only right if no load case includes "
        "self-weight; when one does, or --gravity is given, the analysis "
        "stops instead. Give the material its density.",
    ),
    MessageKind(
        "W-MAT-002",
        "Material without a Poisson's ratio",
        "The material has neither Pset_MaterialMechanical.PoissonRatio nor a "
        "shear modulus, and 0.3 is used. That suits steel and is near enough "
        "for most concrete (0.2) in bending; shear and torsion stiffness "
        "depend on it. Give the material its ratio.",
    ),
    MessageKind(
        "W-MAT-003",
        "Shear modulus does not agree with the other constants",
        "No longer given: a shear modulus given with Young's modulus and "
        "Poisson's ratio is used as it is (W-MAT-004).",
        retired=True,
    ),
    MessageKind(
        "W-MAT-004",
        "Shear modulus of its own",
        "The material gives Young's modulus, Poisson's ratio and a shear "
        "modulus that an isotropic material cannot have together, as wood "
        "and wood-based panels do: plywood is about six times softer in "
        "shear than E / 2 (1 + nu). The shear modulus given is used: in "
        "beams for shear and torsion along the member, in shells for shear "
        "in their plane and across their thickness. Shells are taken to "
        "have the grain along or across their local x (the RefDirection of "
        "the plane of their face); the material is equally stiff along both, "
        "so only a panel at an angle to its local x is analysed wrongly. "
        "Members with U1 elements (--open-sections user-element) use "
        "E / 2 (1 + nu). If the material is isotropic, one of the three "
        "constants is wrong.",
    ),
    MessageKind(
        "W-MAT-005",
        "Material constants no real material has",
        "The material's Young's modulus is above 1.2 TPa (diamond is about "
        "1.1 TPa) or below 1 MPa, or its mass density is above 23 000 "
        "kg/m3 (osmium is 22 590) or below 1 kg/m3, in the units the file "
        "declares. The values are used as they are, and the deflections, "
        "frequencies and self-weight follow from them. Most likely the value "
        "is written in another unit than the one declared, as when ETABS "
        "writes kPa under a declared MPa (Young's modulus 1000 times and "
        "density 100 times too large). Correct the value or the unit.",
    ),
    # Sections
    MessageKind(
        "W-SEC-001",
        "Torsion of solid rectangles corrected",
        "CalculiX makes a solid rectangular beam too stiff in torsion (18.5 % "
        "for a square) and in shear (it shears with its whole area, not 5/6 "
        "of it). The shear stiffness along the member's depth is set to "
        "Timoshenko's and the one across its width is changed until its "
        "torsion is right; it is then off by the percentage given, a few "
        "percent for a section up to twice as deep as wide. A deeper section "
        "would need a modulus across its width above the material's, so that "
        "one is held at the material's and the one along the depth raised "
        "instead: its shear stiffness along the depth is then too high by "
        "the second percentage given (4 % at 3:1, 14 % at 10:1). Bending is "
        "not affected. Nothing needs doing unless a result depends on that "
        "shear.",
    ),
    MessageKind(
        "W-SEC-002",
        "Sections analysed as equivalent rectangles",
        "CalculiX has no I, T, L or channel shape, so these members are "
        "rectangles with the same area, bending stiffness and weight. Their "
        "deflections and section forces are right; their stress is worked "
        "out from the section forces and the real section "
        "(max_normal_stress_Pa), and the solver's own stresses are not given. "
        "An open section is far too stiff in torsion: do not rely on results "
        "where such members carry torsion, nor on modes in which they "
        "twist. Closed and round sections have "
        "their torsion right and are up to twice too stiff in shear.",
    ),
    MessageKind(
        "W-SEC-003",
        "Section orientation guessed",
        "The members have no usable Axis (IFC2X3 has none; an axis along the "
        "member says nothing), so which way the section faces is a guess: "
        "its depth as near vertical as the member allows, along global X for "
        "a vertical member. Strong and weak axes may be the wrong way round. "
        "Give each curve member an Axis.",
    ),
    MessageKind(
        "W-SEC-004",
        "Section approximated",
        "Something of the member's section could not be represented exactly; "
        "the message says what.",
    ),
    # Meshing
    MessageKind(
        "W-SEC-005",
        "A profile's stated property far from its dimensions",
        "A value of Pset_ProfileMechanical differs by more than half from what "
        "the profile's dimensions give, so it is in another unit than the file "
        "declares or about another axis. The dimensions are used: area and "
        "inertias of the profile's outline as IfcOpenShell draws it, fillets "
        "included, and a torsion constant of plates. Where the value as "
        "written agrees with the dimensions, the message says so: it is in "
        "m2 or m4 under a declared unit such as mm4. It "
        "is not read so, since that would be reading the file other than as "
        "it declares. Correct the value or the unit.",
    ),
    MessageKind(
        "W-SEC-006",
        "Buckling factors too high where open sections twist",
        "A beam of open section (I, H, T, L, channel) is analysed as a "
        "rectangle of the same axial and bending stiffness, which is tens of "
        "times too stiff in torsion and has no warping. A buckling mode in "
        "which such members twist, as in lateral-torsional buckling of a beam "
        "or a column bending about its strong axis, then comes out with a "
        "buckling factor that is too high: roughly by the square root of how "
        "much too stiff the twisting is, several times for slender members. "
        "This is on the unsafe side. A portal frame of I sections gave 10.2 "
        "with beams and 2.0 with its members modelled as shells, where the "
        "governing mode was a column swaying sideways and twisting. Modes in "
        "which the members only bend are not affected. A static analysis "
        "gives each doubly symmetric I member a critical moment by formula "
        "(lateral_torsional_buckling, W-SEC-007); check the others against "
        "lateral-torsional buckling by hand or by a design code, or model "
        "them as surface members (web and flanges) to find such modes.",
    ),
    MessageKind(
        "W-SEC-007",
        "Lateral-torsional buckling by formula",
        "Each I member symmetric about both axes and held at both ends is "
        "given the elastic critical moment Mcr of the textbook formula, from "
        "its real section (warping and torsion constants) and the moment "
        "diagram of each load case and combination: "
        "lateral_torsional_buckling in its results, with factor = Mcr over "
        "its largest strong-axis moment. It assumes the member's whole length "
        "between supports that hold it against moving sideways and twisting, "
        "which is on the safe side where something braces it between them; "
        "the load at the shear centre, which is on the unsafe side for loads "
        "on the top flange, by tens of percent for slender members; and no "
        "axial force, so a column in compression buckles at a lower moment. "
        "C1 is the AISC Cb of the moment diagram, at most 2.3, on the safe "
        "side of EN 1993's C1. The FE buckling factors of such members are too high "
        "(W-SEC-006). The critical moment is not a resistance: a design code "
        "turns it into one.",
    ),
    MessageKind(
        "W-SEC-008",
        "Open-section members without a lateral-torsional check",
        "A T, angle, channel or asymmetric I section, or an I member with an "
        "end that nothing holds (a cantilever, for which the formula of "
        "W-SEC-007 is unsafe), is given no critical moment. Check these "
        "members against lateral-torsional buckling by hand or by a design "
        "code.",
    ),
    MessageKind(
        "W-MSH-001",
        "Members overlap",
        "Two members occupy the same place (a short beam inside a longer one, "
        "a landing in a floor slab). The mesh has one set of elements there, "
        "analysed with the material and section or thickness of the member "
        "that comes first in the file, not both. Remove the overlap if both "
        "were meant to carry load.",
    ),
    MessageKind(
        "W-MSH-002",
        "Members with no elements",
        "These members lie wholly inside others (see W-MSH-001) and have no "
        "elements of their own. They take no part in the analysis and have no "
        "results; the member they overlap carries their share.",
    ),
    MessageKind(
        "W-MSH-003",
        "Finer mesh at a point on a shell",
        "A local mesh size was asked for at a point support or joint on a "
        "surface member. A force at a point of a shell gives stresses there "
        "that have no finite value: the finer the mesh, the larger the peak, "
        "and it does not converge. A finer mesh there gives a larger number, "
        "not a better one. Read the stresses a little way from the point, or "
        "spread the support or joint over the area it really acts on.",
    ),
    MessageKind(
        "W-MSH-004",
        "Mesh sizes in a group of no analysis model",
        "A group with BBIM_Meshing.MeshSize is grouped by no "
        "IfcStructuralAnalysisModel. A mesh size in a group holds in the "
        "analysis model that groups the group (an IfcRelAssignsToGroup whose "
        "RelatingGroup is the model), so that other models of the same "
        "members are not changed; this one holds in none and is not used. "
        "Put the group in the analysis model it is meant for.",
    ),
    MessageKind(
        "W-MSH-005",
        "Mesh size from the file that changes nothing",
        "A mesh size the file gives at members or connections "
        "(BBIM_Meshing.MeshSize on a group of the analysis model) is no "
        "smaller than the mesh of the members it lies on, which a smaller "
        "--mesh-size or MeshSize of the model makes it, so it is not used. "
        "The mesh there is the size around it. Give the group a smaller "
        "size if a finer mesh is wanted there.",
    ),
    MessageKind(
        "W-MSH-006",
        "Surface members only a few elements across",
        "A face of a slab, wall or plate has fewer than 4 elements across "
        "its narrowest width. A face is the plate between the lines that "
        "hold it: plates joined edge to edge count as one, but a beam, a "
        "line support or a line joint along an edge, or a corner, ends it, "
        "so a deck on a beam is two faces. A plate only one or two elements "
        "across bends too little: a 1 m cantilever deck one element across "
        "deflected 18% less than it should, two across 10% less, four "
        "across 2.4% less. Give these members a smaller mesh size "
        "(--mesh-size, BBIM_Meshing.MeshSize on the analysis model or on a "
        "group of them) and compare the results.",
    ),
    MessageKind(
        "W-MSH-007",
        "Curve members of few elements in a buckling, modal or second-order "
        "analysis",
        "A beam or column has fewer than 4 elements along it in an analysis "
        "whose modes bend it: a buckling or modal analysis, or a load "
        "combination analysed to second order. A quadratic beam element is "
        "exact under end loads, so a static analysis needs no more, but a "
        "mode that bends a member in waves needs several elements a wave: a "
        "column of one element gave the second buckling mode of a frame 19% "
        "high, of three elements the third mode 1.5% high. Give these "
        "members a smaller mesh size (--mesh-size, BBIM_Meshing.MeshSize on "
        "the analysis model or on a group of them).",
    ),
    # Joints between members
    MessageKind(
        "W-JNT-001",
        "Curve members tied to the surface members they lie in",
        "A beam along the edge of a slab, or a column in a wall, with no "
        "connection in the file along their length, is tied to the surface "
        "in translation along it, as a slab bears on its beams. Without this "
        "a slab connected at its corners spans corner to corner. The member's "
        "section forces are its share only; where force passes between the "
        "two at a point they change abruptly and depend on the mesh size. "
        "Use --strict-connections to analyse only the connections in the "
        "file.",
    ),
    MessageKind(
        "W-JNT-002",
        "Curve members touching without a connection",
        "A beam ending on the span of another, or two members crossing, share "
        "one mesh node there, which joins them rigidly, whether or not the "
        "file connects them and with --strict-connections too. Most analysis "
        "programs do the same. Add a connection with a release if the joint "
        "is meant to be a pin.",
    ),
    MessageKind(
        "W-JNT-003",
        "Curve members tied to a surface member at a point",
        "A column ending on a slab or passing through it, with no connection "
        "in the file, is tied to it in translation there. Use "
        "--strict-connections to analyse only the connections in the file.",
    ),
    MessageKind(
        "W-JNT-004",
        "Curve members left unconnected to the surface they lie in",
        "--strict-connections was given, so beams along a slab with no "
        "connection in the file are not tied to it, and a slab connected only "
        "at its corners spans between them. Expect large deflections if that "
        "is not what the file means.",
    ),
    MessageKind(
        "W-JNT-005",
        "Curve members left unconnected to a surface at a point",
        "--strict-connections was given, so columns meeting a slab where the "
        "file has no connection are not joined to it.",
    ),
    MessageKind(
        "W-JNT-006",
        "Member end too far from its connection",
        "The member ends further from the connection than a rigid link can "
        "bridge, so it is tied to the joint in translation only and carries "
        "no moment there. Check the geometry of the member and the position "
        "of the connection.",
    ),
    MessageKind(
        "W-JNT-007",
        "Partial rotational release analysed as a pin",
        "The member is released about some rotations at the connection, "
        "which cannot be represented where it is, and it is released about "
        "all three. The joint is more flexible than the file says.",
    ),
    MessageKind(
        "W-JNT-008",
        "Connection with no nodes",
        "No longer given: a connection whose members have no node at it stops "
        "the analysis (E-JNT-001).",
        retired=True,
    ),
    MessageKind(
        "W-JNT-009",
        "Spring connection between members not implemented",
        "No longer given: there is no such connection type any more.",
        retired=True,
    ),
    MessageKind(
        "W-JNT-010",
        "Connection of an unknown type",
        "No longer given: there is no such connection type any more.",
        retired=True,
    ),
    MessageKind(
        "W-JNT-011",
        "Eccentricity measured from the connection",
        "The member reaches its connection, and the eccentricity of its end "
        "is given only in the PointOnRelatingElement of its "
        "IfcRelConnectsWithEccentricity. IFC measures that point in the "
        "member's axes from the start of its reference curve, where it lies "
        "off the member; measured from the connection, as some programs "
        "write it, it lies on the member, and it is read so: the member is "
        "cut back to it and joined to the connection by a rigid link. Check "
        "the member's length in the results.",
    ),
    MessageKind(
        "W-JNT-012",
        "Joint in a surface member joined to it",
        "A point connection is joined to one member only, which stops short "
        "of it (an eccentric end), and it lies on a surface member the file "
        "does not join to it: a column top framed into a slab, with only the "
        "column related to the joint. With nothing else there the rigid link "
        "from the member's end would bridge to nothing and the end would hang "
        "free, so the surface member is joined to the connection, rigidly. "
        "Relate the surface member to the connection in the file "
        "(IfcRelConnectsStructuralMember) to say so, or release it.",
    ),
    MessageKind(
        "W-JNT-013",
        "Gap at a joint bridged with no offset stated",
        "No longer given: such a gap stops the analysis (E-JNT-010).",
        retired=True,
    ),
    # Supports
    MessageKind(
        "W-SUP-001",
        "Members held against spinning about their own axis",
        "Nothing restrains these members' rotation about their own axis: "
        "ball supports at both ends of a beam are the usual cause, and so is "
        "a member across that has no support of its own and would swing "
        "with them. Each, or the straight run of members it is part of, is "
        "held in torsion at one of its supports so that the results are "
        "defined; that support is reported as holding the rotation. Where "
        "nothing loads the movement the hold carries nothing; where a load "
        "does (on the member that would swing) the support's moment is the "
        "torsion it carries, which the model as given cannot resist. Restrain "
        "that rotation at a support to be explicit.",
    ),
    MessageKind(
        "W-SUP-002",
        "Plane structure held in its plane",
        "Every member and load lies in one plane and nothing holds the "
        "structure there, so it is analysed as a plane frame: every node is "
        "held across the plane (by an equation where the plane is parallel "
        "to no two global axes). Forces and displacements in the plane are "
        "not affected. Add supports across the plane to analyse it in three "
        "dimensions.",
    ),
    MessageKind(
        "W-SUP-003",
        "Possible mechanism",
        "No support restrains a rotation and no joint between members carries "
        "moment, so under sideways load the structure may be a mechanism. "
        "CalculiX may report a zero pivot or very large displacements. Check "
        "the rotations of the supports' IfcBoundaryNodeCondition and the "
        "releases at the joints.",
    ),
    MessageKind(
        "W-SUP-004",
        "Members free to spin that could not be held",
        "As W-SUP-001, but there was no support to hold them at, so their "
        "displacements include an arbitrary rotation about their axis. "
        "Restrain that rotation at a support or joint.",
    ),
    MessageKind(
        "W-SUP-005",
        "Supports that support nothing",
        "These supports are connected to no member and lie on none, so they "
        "are left out. Connect them to the members they hold.",
    ),
    MessageKind(
        "W-SUP-006",
        "Rotational spring about a shell's normal left out",
        "Shell nodes have no rotation about the shell's normal, so a spring "
        "about it holds nothing and is left out.",
    ),
    MessageKind(
        "W-SUP-007",
        "No connections",
        "The model has no structural connections, so nothing supports it and "
        "the analysis will fail. Add supports (connections with an "
        "AppliedCondition).",
    ),
    MessageKind(
        "W-SUP-008",
        "Structure free to move as a whole",
        "Taken as one rigid body, the whole structure can still move this "
        "way: no support resists it, nor anything the analysis holds of its "
        "own (W-SUP-001, W-SUP-002), so however the members are joined "
        "nothing inside can stop it. The message names each movement: a "
        "translation (every support of a building released in the same "
        "horizontal direction, sliding bearings all along a bridge or a "
        "beam) or a rotation about an axis (horizontal restraint at a single "
        "point lets a plan turn about a vertical axis through it). CalculiX "
        "solves such a model where "
        "nothing loads that movement, and its displacements then include an "
        "arbitrary amount of it; forces and moments are not affected. Where "
        "a load does, it may stop at a zero pivot or give results without "
        "meaning. Restrain the movement at a support: the translation in "
        "that direction at one of them, or for a rotation a horizontal "
        "restraint at a second support away from the axis.",
    ),
    MessageKind(
        "W-SUP-009",
        "Surface connections that do nothing",
        "These surface connections have no AppliedCondition, so they support "
        "nothing, and are joined to one member or none, so they join nothing. "
        "They are left out, which does not change the structure. RFEM writes "
        "one on every surface member. A surface connection with no condition "
        "between two members still stops the analysis (E-SUP-004).",
    ),
    MessageKind(
        "W-SUP-010",
        "Curve connections with no Axis, read in their placement's axes",
        "IFC4 requires the Axis of an IfcStructuralCurveConnection: its "
        "condition is in axes with x along its edge and z on the side Axis "
        "gives. These have none, and their condition is not the same in every "
        "direction, so they are read as IFC2X3 reads every curve connection, "
        "in the axes of their ObjectPlacement (the global axes when it is not "
        "turned). RFEM writes no Axis. Check the reactions and rotations along "
        "these edges, and set Axis to a direction across the edge to be sure.",
    ),
    # Loads
    MessageKind(
        "W-LOD-001",
        "No loads",
        "No load case has loads or self-weight and --gravity was not given, "
        "so the analysis has nothing to analyse. Give --gravity if "
        "self-weight is the load meant.",
    ),
    MessageKind(
        "W-LOD-002",
        "Loads in no load case",
        "These loads belong to no load group or load case, so no step "
        "applies them. Assign them to a load case.",
    ),
    MessageKind(
        "W-LOD-003",
        "Self-weight asked for twice",
        "--gravity was given and load cases of the file already include "
        "self-weight. The weight is analysed again as a load case of its own, "
        "Gravity, which no combination includes. Leave out --gravity to use "
        "the file's load cases alone.",
    ),
    MessageKind(
        "W-LOD-004",
        "Load combinations with no load case",
        "These load combinations include no load case and have no results.",
    ),
    MessageKind(
        "W-LOD-005",
        "Load combinations including something other than a load case",
        "A combination may only include load cases. These include another "
        "group (a load group or another combination) and have no results.",
    ),
    MessageKind(
        "W-LOD-006",
        "Load combinations outside a linear static analysis",
        "Combinations are only formed in a linear static analysis, by adding "
        "up the results of their load cases, and a buckling analysis finds "
        "the buckling factors of each. A modal analysis has none.",
    ),
    MessageKind(
        "W-LOD-007",
        "Point load moved to the nearest node",
        "The point load is further than 0.1 m from any mesh node and is "
        "applied at the nearest one. Check that it lies on a member.",
    ),
    MessageKind(
        "W-LOD-008",
        "Load in the local axes of an item that has none",
        "No longer given: such a load stops the analysis (E-LOD-004), since "
        "its direction is not known.",
        retired=True,
    ),
    MessageKind(
        "W-LOD-009",
        "Load on a member with no elements",
        "No longer given: the loads of a member that another one overlaps are "
        "applied to the elements lying in its own geometry, whoever they "
        "belong to.",
        retired=True,
    ),
    MessageKind(
        "W-LOD-010",
        "Temperature shared at nodes between members",
        "CalculiX gives each node one temperature, and members meeting at a "
        "node share it. Where a heated member meets one with another "
        "temperature change (or none) and a thermal expansion coefficient, "
        "the node takes the mean of their values, so the elements next to it "
        "on both sides see part of the other's change. The effect is local "
        "and shrinks as the mesh is refined; a gradient at a joint between "
        "members at an angle is the least accurate. The message counts the "
        "nodes and names the members.",
    ),
    MessageKind(
        "W-LOD-011",
        "Loads are not mass in a modal analysis",
        "A modal analysis takes its mass from the density of the members' "
        "materials and applies no load. A load that stands for mass "
        "(finishes, partitions, a share of the imposed load) is not counted, "
        "since nothing in IFC says which loads are mass, nor where the mass "
        "is or how it is held, and the frequencies are those of the bare "
        "structure. Where that mass matters, the "
        "frequencies are too high by about the square root of the ratio of "
        "the masses. Name the load cases that are mass with --mass-from "
        "(mass_from=); the warning then names only those left out.",
    ),
    MessageKind(
        "W-LOD-012",
        "Load combinations with nothing to buckle under",
        "A buckling analysis finds the buckling factors of each load "
        "combination, under its load cases times their factors. These "
        "include no load case that has loads, so they have none.",
    ),
    MessageKind(
        "W-LOD-013",
        "A load case's Coefficient times a combination's factor",
        "A load case's Coefficient is the factor of all its loads, and its "
        "results are those of the factored loads; a load combination's factor "
        "multiplies them again. Check that the file does not give the same "
        "partial factor twice, once on the load case and once in the "
        "combination: set one of them to 1 if it does.",
    ),
    MessageKind(
        "W-LOD-014",
        "The loads analysed are not those of the file",
        "The whole force of a load case's loads, or their moment about the "
        "origin, as given to the solver differs from what the file's actions "
        "add up to, worked out from the file by another route (self-weight "
        "left out of both). A load has been lost, counted twice, moved or "
        "scaled on the way, and the results are of other loads. Report it "
        "with the file; results.json gives both totals of each load case "
        "under global_reactions, load_conversion.",
    ),
    MessageKind(
        "W-LOD-015",
        "The self-weight analysed is not that of the file's members",
        "The weight of the elements given to the solver, read back from its "
        "input file (their density, section or thickness, length or area), "
        "differs from that of the file's members (length times section area, "
        "or face less openings times thickness, times density, times the "
        "load case's SelfWeightCoefficients and Coefficient). The members "
        "that weigh other than the file says are named. Where members "
        "overlap (W-MSH-001) the mesh has one layer of elements and weighs "
        "only the first: the difference is real, and the overlapping members "
        "may need to be modelled apart. Otherwise report it with the file; "
        "results.json gives both weights of each load case under "
        "global_reactions, self_weight_conversion.",
    ),
    MessageKind(
        "W-LOD-016",
        "The mass of the modal analysis is not that of the file's members",
        "The mass of the elements given to the solver, read back from its "
        "input file (their density, section or thickness, length or area), "
        "differs from that of the file's members (length times section area, "
        "or face less openings times thickness, times density), and the "
        "frequencies are of another structure. The members whose mass is "
        "not the file's are named. Where members overlap (W-MSH-001) the "
        "mesh has one layer of elements and only the first has its mass: "
        "the difference is real, and the overlapping members may need to be "
        "modelled apart. Otherwise report it with the file; results.json "
        "gives both masses under modal, mass_conversion.",
    ),
    MessageKind(
        "W-LOD-017",
        "A load combination's factors are not the file's",
        "A load combination's results are those of its load cases times "
        "their factors, added up. Read again from the file another way (up "
        "from each load case through the groups it is assigned to: "
        "IfcRelAssignsToGroupByFactor's Factor, the Coefficient of a load "
        "group passed through and of the combination), the factor of a load "
        "case is not the one the results were added up with, and the "
        "combination's results are not those of the file. The first "
        "combination and load case are named. Report it with the file; "
        "results.json gives both sets of factors and the load each makes "
        "under global_reactions, by_load_combination, load_conversion.",
    ),
    MessageKind(
        "W-LOD-018",
        "Part of a load case taken as mass is not weight",
        "A load case named as mass (--mass-from) gives each node the mass of "
        "its force along gravity, divided by g. What else the case has is "
        "left out of the mass: forces upward or across gravity, moments, and "
        "its self-weight (SelfWeightCoefficients), which is the members' "
        "mass already. The message gives how much, each case by itself. If "
        "the case is not one of weight, such as wind, leave it out of "
        "--mass-from; if part of it is, put that part in a load case of its "
        "own.",
    ),
    MessageKind(
        "W-LOD-019",
        "A load-transfer surface loses part of its load's moment",
        "Each part of the load on a load-transfer surface is shared by the "
        "lever rule between its nearest bearing edge and the bearing edge "
        "opposite, which keeps its moment. Where no bearing edge is opposite "
        "(a panel held on three sides, or an edge shorter than the panel "
        "beside it), the nearest edge takes the whole of it as a force, with "
        "no moment, so the load acts nearer that edge than the file puts it. "
        "The total force is kept. The message gives the moment lost in each "
        "load case. An edge bears when its IfcStructuralCurveConnection also "
        "joins a member or has an AppliedCondition: check that none is "
        "missing. If the panel really is held so and the moment matters, "
        "model it as a surface member with its own stiffness.",
    ),
    # The solver
    MessageKind(
        "W-SLV-001",
        "Warning from CalculiX",
        "CalculiX printed this warning, given once for each kind with a "
        "count. The analysis removes the causes it knows of, so one that "
        "appears is worth reporting with the input file.",
    ),
    MessageKind(
        "W-SLV-002",
        "More warnings from CalculiX",
        "CalculiX printed more kinds of warning than are listed; the rest are "
        "in its output.",
    ),
    MessageKind(
        "W-SLV-003",
        "A CalculiX version that is not tested",
        "The analysis is tested with stock CalculiX 2.21 and 2.23, whose "
        "behaviour it works around where it has to (2.21 misreports the "
        "reactions at supports that hold a rotation). Another version may "
        "behave otherwise: compare a model whose results you know, and "
        "report what differs.",
    ),
    MessageKind(
        "W-SLV-004",
        "A second-order analysis did not converge",
        "CalculiX found no equilibrium for a load combination analysed to "
        "second order (BBIM_SecondOrder), and it has no results. A "
        "structure that snaps through, or a part that is a mechanism once it "
        "moves, has none. A load above the critical load is not reported "
        "here: the analysis finds the large deflection the structure takes "
        "then, which the plausibility checks report. Find the critical load "
        "with a buckling analysis of the same loads.",
    ),
    # Reading the results
    MessageKind(
        "W-RES-001",
        "Reactions corrected",
        "The reactions do not balance the loads, or some had to be replaced. "
        "CalculiX 2.21 and earlier misreport the force at a support that "
        "holds a rotation. Such supports have their forces taken from the "
        "ends of their members (good to about 1 %), and the message says "
        "which totals still do not balance the loads. Displacements and "
        "member forces are not affected then, and CalculiX 2.23 does not "
        "need this. Where that does not explain it (no such support, or "
        "CalculiX 2.23 or later) the message says so: the cause is not known, "
        "the other results may be wrong too, and it should be reported with "
        "the input file.",
    ),
    MessageKind(
        "W-RES-002",
        "Results left out",
        "The solver wrote values that are not numbers or are out of range, "
        "and they are left out. Report it with the input file.",
    ),
    MessageKind(
        "W-RES-003",
        "Forces at supports of U1 elements do not balance",
        "CalculiX gets the forces of its U1 elements wrong, and the analysis "
        "works them out from the elements' stiffness instead. Here neither "
        "set balances the loads: this version of CalculiX may have a "
        "different U1 element. Do not rely on the reactions.",
    ),
    MessageKind(
        "W-RES-004",
        "CalculiX has changed its U1 element",
        "The solver's own forces at the supports of U1 elements balance the "
        "loads and those worked out from the U1 stiffness do not, so the "
        "solver's are given, with no moments. Report it: the U1 matrix in "
        "analysis/user_element_forces.py needs bringing up to date.",
    ),
    MessageKind(
        "W-RES-005",
        "CalculiX's U1 forces are right",
        "The solver's own forces at the supports of U1 elements balance the "
        "loads, which CalculiX 2.23 does not. The reactions given are worked "
        "out from the U1 stiffness and agree with them.",
    ),
    MessageKind(
        "W-RES-006",
        "Buckling only with the loads reversed",
        "Every buckling factor CalculiX found for these loads is negative: "
        "the structure would buckle in those modes only if the loads pulled "
        "the other way. They do not buckle as they are, in the modes found "
        "(ten for each). The governing set of loads is the one with the "
        "least positive factor.",
    ),
    MessageKind(
        "W-RES-007",
        "One-way members in a modal analysis",
        "A TENSION_MEMBER or COMPRESSION_MEMBER carries one sign of axial force "
        "only, and a vibration pulls and pushes it in turn. The modes are "
        "linear, so each such member has its stiffness both ways, as one kept "
        "in tension (or compression) by the permanent loads has. A brace that "
        "goes slack for half of each cycle leaves the structure softer than "
        "this and its frequencies lower.",
    ),
    MessageKind(
        "W-RES-008",
        "Axial force a member cannot carry, in a load case alone",
        "A TENSION_MEMBER came out in compression, or a COMPRESSION_MEMBER in "
        "tension, in a load case by itself, and in no load combination: a post "
        "that the permanent loads hold down is in tension under the wind "
        "alone. The combinations are right. The load case's own results are "
        "not those of the structure, whose member would go slack or lift off "
        "in it: use the combinations', which are with any slack members "
        "slack. A load case that acts by itself should "
        "be a combination of its own, and is then checked as one.",
    ),
    MessageKind(
        "W-RES-009",
        "Membranes that carry force across their plane",
        "A MEMBRANE_ELEMENT carries force in its plane only. It is analysed as "
        "a thin shell with 1% of the bending stiffness of one of its own "
        "thickness, and in a load case that small stiffness carries a shear "
        "force across the member of more than 5% of the forces in its plane "
        "(and more than 1% of the largest in any load case). "
        "Something pushes at it that the structure does not hold: a beam that "
        "ends on its face, or an edge joined to nothing that bears a load. Its "
        "displacements across its plane mean nothing there, and what leans on "
        "it is not held as it seems. Join the member to a floor or a frame "
        "where it is pushed, or give it SHELL if it does bend.",
    ),
    # Plausibility of the results
    MessageKind(
        "W-CHK-001",
        "Member distorts too much",
        "The member bends or stretches by more than 1/100 of its size, "
        "leaving out how it moves and turns as a whole (max_distortion_m). It "
        "is probably not connected or "
        "supported as intended: look at its connections and supports first.",
    ),
    MessageKind(
        "W-CHK-002",
        "Displacement too large",
        "A displacement is more than 5 % of the size of the model, so the "
        "model is probably a mechanism. Check the supports and the "
        "connections between members.",
    ),
    MessageKind(
        "W-CHK-003",
        "Modes that are mechanisms",
        "A modal analysis found modes with no frequency (below 0.01 Hz, or a "
        "negative eigenvalue): some part of the model can move without "
        "straining, which a static analysis would stop at. Their "
        "frequencies, participation factors and shapes mean nothing. Check "
        "the supports and the connections between members.",
    ),
    # Members against the building elements they idealise (ifc-analysis check)
    MessageKind(
        "W-BLD-001",
        "Structural model not linked to the building",
        "No structural member is linked to a building element by an "
        "IfcRelAssignsToProduct (either may be the RelatingProduct), so the "
        "check has nothing to compare. Link each member to the element it "
        "idealises.",
    ),
    MessageKind(
        "W-BLD-002",
        "Material differs from the element's",
        "The member's material is not the element's, nor that of its "
        "load-bearing layers (see W-BLD-009 for how they are told), by entity "
        "or by name. The analysis uses the member's: check it is the one meant.",
    ),
    MessageKind(
        "W-BLD-003",
        "Thickness differs from the element's",
        "A surface member's Thickness is not that of its element's load-bearing "
        "layers (layers with Category 'LoadBearing', else those of the member's "
        "material) or, with no layer set, of its body across the member, to "
        "1 mm. The analysis uses the member's Thickness.",
    ),
    MessageKind(
        "W-BLD-004",
        "Section differs from the element's",
        "A curve member's profile is neither the element's (through its "
        "IfcMaterialProfileSet) nor of the same type and dimensions to 0.1 mm. "
        "Profile names are not compared. The analysis uses the member's.",
    ),
    MessageKind(
        "W-BLD-005",
        "Load-bearing element with no member",
        "A beam, column, member, slab, wall, plate, footing, pile, roof, stair "
        "or ramp whose Pset_<class>Common.LoadBearing is true or not given has "
        "no structural member linked to it, nor has any of its parts or the "
        "element it is part of. If it carries load the analysis leaves it out; "
        "if it does not, set LoadBearing to false.",
    ),
    MessageKind(
        "W-BLD-006",
        "Member with no element",
        "A structural member is linked to no building element, in a file where "
        "others are. It may be meant (a bracing idealised on its own), or the "
        "link was not made.",
    ),
    MessageKind(
        "W-BLD-007",
        "Member outside its element",
        "Points well inside the member lie outside the element's body by more "
        "than the tolerance (--tolerance, 0.05 m by default): the quarter "
        "points of a curve member, and for a surface member points inside its "
        "face, against the body's extent across the face and the outline of "
        "the body in its plane (so a window the member does not have is not "
        "outside: that is W-BLD-008). Ends and edges are not compared, as a "
        "member usually runs on to the axis of what its element stops at. "
        "The member may be on the wrong level or grid line, or linked to the "
        "wrong element.",
    ),
    MessageKind(
        "W-BLD-008",
        "Length or area differs from the element's",
        "A curve member's length differs by more than 20% from the extent of "
        "its element's body along it, or a surface member's area (less its "
        "openings) from the element body's volume over its thickness across "
        "the member, which leaves out the element's openings. A member "
        "reaching from axis to axis is longer than its element by the elements "
        "it frames into, which this allows for. A member with no openings in "
        "an element with windows has their weight and stiffness: give its "
        "face the openings, or leave it so knowingly.",
    ),
    MessageKind(
        "W-BLD-009",
        "Load-bearing layers cannot be told",
        "The element has a layer set, no layer of it has Category "
        "'LoadBearing' and none is of the member's material, so the member's "
        "Thickness was not compared: adding up all layers would count plaster "
        "and insulation. Set the Category of the layers that carry load.",
    ),
    MessageKind(
        "W-BLD-010",
        "Member of no length or area",
        "A curve member whose edge starts where it ends, or a surface member "
        "whose face has no area. The analysis stops on it (E-IFC-002 or a "
        "meshing error); give it its geometry.",
    ),
    MessageKind(
        "W-BLD-011",
        "Pair that cannot be compared",
        "The member has no edge or face that can be read, or the element has "
        "no body IfcOpenShell can make and no parts with one, so where they "
        "lie was not compared. Material, section and thickness still are. An "
        "element with no body of its own made of parts (a stud wall frame of "
        "studs and plates) is compared through its parts: position against "
        "each part, area against the outline of all of them, mass as the sum "
        "of the parts' own.",
    ),
    MessageKind(
        "W-BLD-012",
        "Members of another mass than their elements",
        "The members linked to some elements (and those elements' other "
        "members) weigh more or less than the elements by more than the "
        "overlaps of members drawn to axes explain. A member weighs as the "
        "analysis reads it: length times section area, or face less openings "
        "times Thickness, times its material's density. An element weighs its "
        "body's volume times the density of its material or of its "
        "load-bearing layers (W-BLD-009), or else its NetWeight or "
        "GrossWeight quantity. The self-weight analysed is the members'. "
        "Look at the sections, thicknesses and densities: a difference W-BLD-002 "
        "to W-BLD-004 does not explain is a density, or members missing "
        "or doubled. Groups with a mass that cannot be worked out are not "
        "compared.",
    ),
    MessageKind(
        "W-BLD-013",
        "Member of a type the analysis refuses",
        "The member's PredefinedType is one the analysis stops on (E-IFC-007): "
        "CABLE (tension only, and it sags), or "
        "USERDEFINED other than a load-transfer surface, whose behaviour is "
        "not known. The analysis models beams and shells, which bend and "
        "carry tension and compression alike, and membranes. If "
        "the member does act as a beam or shell, give it RIGID_JOINED_MEMBER, "
        "SHELL or BENDING_ELEMENT; a surface that only passes load on is a "
        "load-transfer surface (USERDEFINED, ObjectType LOAD_TRANSFER).",
    ),
    # Wind loads from CFD
    MessageKind(
        "W-WND-001",
        "Members with no CFD face",
        "No CFD face lies on these members: no air reaches them, so they get no "
        "wind load. "
        "This is right for a member inside a closed building. If the member is "
        "on the outside, look for a gap in the surfaces around it, or for a "
        "member that lies inside another.",
    ),
    MessageKind(
        "W-WND-002",
        "Wind load moved onto its member",
        "CFD faces lay further than a cell from every member, or the part of "
        "a face over a member had its centre off the member's face by more "
        "than 0.01 m (a member whose outline is not convex). A bin whose "
        "centre is off the face is written as its parts instead. The force "
        "went to the nearest point "
        "of the nearest member. The total force is unchanged; the moment "
        "changes by the force times the distance moved. A large distance "
        "means the CFD surface and the members do not match.",
    ),
    MessageKind(
        "W-WND-003",
        "Surfaces on the ground",
        "These surfaces lie on the ground, which is the floor of the CFD "
        "domain: no air is under them, and the pressure on their top goes "
        "straight into the ground. They are left out of the CFD and get no wind "
        "load. A baseplate or a slab on the ground is like this. A surface "
        "raised more than a millimetre above the ground is in the CFD.",
    ),
    MessageKind(
        "W-WND-004",
        "Wind report without pictures",
        "The wind report has no pictures of the CFD, or none for some "
        "directions, for the reason the message gives: most often PyVista "
        "cannot draw off screen here (no display; run under xvfb-run, or "
        "install a VTK built with OSMesa or EGL), or the case has no "
        "foamToVTK output of the air (internal.vtu). The load cases are "
        "written all the same; check the CFD by eye before using them.",
    ),
    MessageKind(
        "W-WND-005",
        "Building outside the peak factor's calibration",
        "The design loads are k times the CFD's mean pressures referred to the "
        "code's velocity pressure. k (1.25 for EN 1991-1-4, 1.6 for ASCE 7-22) "
        "comes from the measured zone peaks of seven closed low buildings in "
        "a wind tunnel (UWO/NIST): up to 14.2 m to the ridge and 1.04 times as "
        "high as their narrowest width, with roofs of 1:12 or flatter, in open "
        "country. Even there, k is enough in 94 of 98 zone cases (EN) and 86 "
        "of 94 (ASCE), and some zones get loads up to 7% (EN; 16% in one) or "
        "14% (ASCE) less than the "
        "measured peak. This building is higher or more slender, or is not a "
        "closed building, and no data show what k it needs. Treat the loads "
        "with caution: compare them with the code's own pressure "
        "coefficients, or have the building tested.",
    ),
    MessageKind(
        "W-WND-006",
        "Wind loads depend on the CFD mesh",
        "With --mesh-check, the direction of the largest wind force is run "
        "again with the CFD cells at the surfaces halved, and its mean "
        "pressure force moved by more than 5%. The loads of every direction "
        "are those of the coarser cells, and the finer ones would give "
        "different loads. Run again with --refine 1 (and --mesh-check, to see "
        "whether that is fine enough), or allow for the difference in the "
        "design. The report's Checks give both forces.",
    ),
    MessageKind(
        "W-WND-007",
        "Flexible building",
        "Before the CFD, a modal analysis of the analysis model (the mass of "
        "its materials) found the building's natural frequency n1 (the lowest "
        "mode that moves at least 10% of its mass sideways) under 1 Hz. The wind loads are static: EN 1991-1-4 takes "
        "the structural factor cs cd as 1 and ASCE 7-22 the gust effect factor "
        "G of a rigid building (0.85, or BBIM_Wind.GustEffectFactor). For a "
        "flexible building EN 1991-1-4 6.3 asks for cs cd by Annex B or C (in "
        "the UK, by the National Annex), with n1 along each wind, which the "
        "report's Checks give, and ASCE 7-22 26.11.5 for Gf. Work "
        "it out and apply it, or have the building's dynamic response "
        "assessed. Mass the materials do not have (finishes, imposed load) "
        "lowers n1 further. The modal analysis is in the report's modal/.",
    ),
    MessageKind(
        "W-WND-008",
        "Whether the building is flexible is not known",
        "ifc-analysis wind runs a modal analysis of the analysis model before "
        "the CFD to find its natural frequency n1, and here it could not: the "
        "analysis failed (a model in development often cannot be analysed "
        "yet; the message gives its errors, and its output is in the report's "
        "modal/), found no mode or no mass, or none of the modes it found "
        "moves 10% of the mass sideways while all lie under 1 Hz (the sway "
        "lies among higher modes, or the modes are local: plates, floors). "
        "The wind loads are written all the same; they do not depend on it. "
        "Run ifc-analysis analyze --analysis-type modal once the model can be "
        "analysed, and look at the mode shapes (ifc-analysis plot <output> "
        "--mode n).",
    ),
    MessageKind(
        "W-WND-009",
        "Internal pressure coefficients assumed",
        "ifc-analysis wind writes internal pressure load cases on the "
        "envelope, and the file does not say what their coefficients are, so "
        "they are the code's for an enclosed building with no dominant "
        "opening: cpi +0.2 and -0.3 by EN 1991-1-4 7.2.9 (6) Note 2 (and BS "
        "EN 1991-1-4), GCpi +0.18 and -0.18 by ASCE 7-22 Table 26.13-1. A "
        "building with a dominant opening (a large door open in a storm), "
        "partially enclosed or open needs others: give "
        "BBIM_Wind.InternalPressureCoefficients on the analysis model or the "
        "site, one positive and one negative value (e.g. 0.55, -0.55), one "
        "of them, or 0 for no internal pressure.",
    ),
    MessageKind(
        "W-WND-010",
        "No internal pressure load cases",
        "ifc-analysis wind writes no internal pressure load cases: the file "
        "names no design code (BBIM_Wind.Code), so the loads are mean CFD "
        "pressures and there is no velocity pressure qp(h) or qh for the "
        "coefficients to multiply; or no member the wind loads is part of a "
        "closed envelope (every one has air on both sides, as a canopy). "
        "Add internal pressure by hand if the structure has an inside.",
    ),
    MessageKind(
        "W-WND-011",
        "Wind loads uniform on each member",
        "ifc-analysis wind --uniform wrote each member's wind force as one "
        "constant planar force over its face less its openings, in place of "
        "point loads where the CFD put them, so that a tool that reads only "
        "uniform area loads reads them too. Each member's force and the total "
        "are the CFD's; the moment moves, as each member's force now acts at "
        "its centroid. The warning gives how far the load case's moment about "
        "the origin moved and the members whose own moment about their "
        "centroid (a wall's pressure larger at the top or at a windward edge) "
        "is left out most. On members large against the change of pressure "
        "over them (a wall the height of the building, a roof a windward edge "
        "suctions), run without --uniform for the analysis that sizes them.",
    ),
    MessageKind(
        "W-WND-012",
        "Wind load cases from an earlier run kept",
        "ifc-analysis wind replaces the load case of each direction it runs, "
        "keeping its GlobalId so that load combinations stay correct, and "
        "leaves the CFD load cases of directions it did not run as they were: "
        "removing them would change the combinations that use them. They "
        "come from an earlier run, on the model and site data as they were "
        "then, which may have changed since. The warning names them, the "
        "version that wrote them and the combinations they are in. Run "
        "their directions again, or remove them and their place in the "
        "combinations. A change of the file's true north gives a direction "
        "another angle in model axes, so it too leaves the old load case "
        "beside the new one.",
    ),
    # Earthquakes given as a response spectrum
    MessageKind(
        "W-EQK-001",
        "Modes that move too little of the mass",
        "The modes found move less than 90% of the mass that is free to move "
        "along the earthquake's direction, which is what EN 1998-1 "
        "(4.3.3.3.1) and ASCE 7-22 (12.9.1.1) ask of a response spectrum "
        "analysis. What the rest of the mass does is not in the results, so "
        "they are too small. Ask for more modes (--modes), or have the rest "
        "added as a static load at the spectrum's first acceleration "
        "(ResidualMass true in BBIM_ResponseSpectrum).",
    ),
    MessageKind(
        "W-EQK-002",
        "Load cases an earthquake does not shake",
        "The mass of a response spectrum analysis is that of the members' "
        "materials, and of the load cases named as mass. Nothing in IFC says "
        "that a load is something with mass, so the finishes, partitions and "
        "imposed loads of the load cases listed are not shaken and the "
        "earthquake's effects are smaller for it. Name those that are, with "
        "the share a design code asks for: --mass-from 'Finishes' "
        "--mass-from 'Live:0.3'. A load case that is no mass (wind) stays "
        "out.",
    ),
    MessageKind(
        "W-EQK-003",
        "Earthquake left out of this analysis",
        "A load case with a response spectrum (BBIM_ResponseSpectrum) has "
        "results in a linear static analysis only. A buckling analysis takes "
        "the other load cases of a combination that includes it, and a modal "
        "analysis finds the modes alone.",
    ),
    MessageKind(
        "W-EQK-004",
        "Spectrum with an unlikely acceleration",
        "The largest acceleration of the spectrum is under 0.05 or over 100 "
        "m/s². It may be in a unit the file does not declare: an "
        "IfcAccelerationMeasure is in the table's DefinedUnit, else the "
        "project's ACCELERATIONUNIT, else the project's length unit per "
        "second squared, so in a file in millimetres it is read as mm/s². "
        "Give the table a DefinedUnit.",
    ),
    # The report
    MessageKind(
        "W-REP-001",
        "Report without pictures",
        "The report of the analysis has no pictures, or not all of them, for "
        "the reason the message gives: most often PyVista is not installed "
        "(pip install 'ifc-structural-mechanics[viz]') or cannot draw off "
        "screen here (no display; run under xvfb-run, or install a VTK built "
        "with OSMesa or EGL). The report says where the pictures would be; "
        "the results are complete. Draw them later with ifc-analysis report "
        "<output> where PyVista can render.",
    ),
    # The export to GTCX
    MessageKind(
        "W-GTC-001",
        "Load cases written in the live load family",
        "The code GTCX uses for a wind, snow or other variable load case was "
        "not in the files the export was made from, so these are written as "
        "live loads. Their loads and the combinations of the IFC file are "
        "right. Set their family in Advance Design before it generates "
        "combinations of its own, whose partial and psi factors depend on it.",
    ),
    MessageKind(
        "W-GTC-002",
        "Material properties not in the IFC file",
        "The file gives no value for these properties of a material, so they "
        "are written as 0. The stiffness is right, and so is the weight unless "
        "the density is one of them. Choose the material in Advance Design "
        "before it checks strength or thermal movement, or give the IFC "
        "material Pset_MaterialSteel (YieldStress, UltimateStress), "
        "Pset_MaterialMechanical.ThermalExpansionCoefficient and "
        "Pset_MaterialCommon.MassDensity.",
    ),
    MessageKind(
        "W-GTC-003",
        "Point forces on surfaces written as uniform loads",
        "With --uniform, the point forces on each surface (wind from CFD) are "
        "written as one uniform load over it. The force on each surface is "
        "the same, but acts at its centroid, which moves the moment by what "
        "the message says. Without --uniform each force is written where it "
        "is, which gives a large file.",
    ),
    MessageKind(
        "W-GTC-004",
        "Second-order settings not written",
        "The IFC file asks for these combinations to be analysed to second "
        "order (BBIM_SecondOrder). They are written with the right load cases "
        "and factors, without that setting: choose a non-linear analysis for "
        "them in Advance Design.",
    ),
]

_ERRORS = [
    # Reading the IFC file
    MessageKind(
        "E-IFC-001",
        "No structural members",
        "The file has no IfcStructuralCurveMember or IfcStructuralSurfaceMember. "
        "The analysis reads the structural analysis model (the analytical "
        "view), not the building elements: create one first.",
    ),
    MessageKind(
        "E-IFC-002",
        "Member geometry cannot be read",
        "A curve member needs an IfcEdge representation ('Reference', of type "
        "'Edge') whose vertices are its ends, apart, and a surface member an "
        "IfcFaceSurface (or a plane IfcFace, W-IFC-004), with vertices that "
        "have coordinates, and one outer bound (IfcFaceOuterBound) if it has "
        "more than one. Other bounds are openings: they must lie clear inside "
        "the outline and of each other. The message names the member, what "
        "is missing and, for a missing edge, the representations it has.",
    ),
    MessageKind(
        "E-IFC-003",
        "Placement cannot be used",
        "IfcLocalPlacement is supported, with axes that are not parallel, and "
        "IfcGridPlacement on straight grid axes (lines, straight polylines, "
        "their trims and offsets) that are not parallel. Circular grid axes and "
        "IfcLinearPlacement are not. Place the item with a local placement.",
    ),
    MessageKind(
        "E-IFC-004",
        "Units cannot be worked out",
        "The project's units (IfcUnitAssignment) do not say what a value of "
        "this kind is measured in, so it cannot be converted. Give the project "
        "its units.",
    ),
    MessageKind(
        "E-IFC-005",
        "Entity cannot be read",
        "Reading an entity of the file failed unexpectedly; the message gives "
        "the entity and the error. The file may not be valid against its "
        "schema: check it with a validator. Report it with the file if it is "
        "valid.",
    ),
    MessageKind(
        "E-IFC-006",
        "Unplaced item in models placed differently",
        "A structural item with no ObjectPlacement is read in the axes of "
        "its analysis model's SharedPlacement (W-IFC-007), but it is in "
        "several models whose SharedPlacements differ, so its coordinates "
        "could be in either. Give it an ObjectPlacement.",
    ),
    MessageKind(
        "E-IFC-007",
        "Member type not supported",
        "The member's PredefinedType says it behaves in a way the analysis "
        "cannot represent: CABLE (tension only, and it sags), or USERDEFINED, "
        "whose behaviour is not known; or MEMBRANE_ELEMENT (in-plane forces "
        "only) in any analysis but a linear static one, without second-order "
        "combinations: it is analysed as a thin shell of the same stiffness in "
        "its plane, whose own modes of vibration and buckling are not the "
        "member's. Beams and "
        "shells bend and carry tension and compression alike, so analysing it "
        "as one would be of another structure. If the member does act as a "
        "beam or shell, give it RIGID_JOINED_MEMBER, SHELL or BENDING_ELEMENT. "
        "A PIN_JOINED_MEMBER, TENSION_MEMBER or COMPRESSION_MEMBER (axial "
        "force only) is analysed as a beam whose "
        "connections release both its bending rotations, and is this error "
        "when one of them holds it: release them in the AppliedCondition of "
        "its IfcRelConnectsStructuralMember there. A TENSION_MEMBER found in "
        "compression, or a COMPRESSION_MEMBER in tension, goes slack, or is "
        "E-RES-009 where the structure cannot carry the loads so.",
    ),
    MessageKind(
        "E-IFC-008",
        "Which structural analysis model to analyse",
        "The file has several IfcStructuralAnalysisModel and none was chosen "
        "for an analysis of one (analyze_ifc(); the command line and "
        "analyze_each_model() analyse each when none is chosen), or the one "
        "asked for (--model, by GlobalId or Name) is none of them or several. "
        "The message lists them: choose one with --model. A model is analysed "
        "with its own members, connections and load cases.",
    ),
    MessageKind(
        "E-IFC-009",
        "Meshing settings that cannot be read",
        "The property set BBIM_Meshing says how an analysis model is meshed: "
        "on the IfcStructuralAnalysisModel, MeshSize (IfcPositiveLengthMeasure, "
        "in the file's length unit) and ElementOrder (IfcInteger 1 or 2); on "
        "an IfcGroup the model groups, MeshSize alone, a finer size at the "
        "structural members and connections in the group. One of these is "
        "of another type or value, is a property that is not one of these, "
        "or is on a group with no structural item or with items that have no "
        "mesh. The message names it. Correct it, or give the setting on the "
        "command line, which is used instead.",
    ),
    # Materials
    MessageKind(
        "E-IFC-010",
        "File the IFC reader had to leave parts of",
        "IfcOpenShell reads past what it cannot parse: an entity the file's "
        "declared schema (FILE_SCHEMA) does not have, such as one written by "
        "hand or for another IFC version, or a line it cannot read. It leaves "
        "the entity out and every reference to it empty, so the file analysed "
        "would be another structure than the one written: an eccentricity "
        "left out is a centric joint. The message lists what the reader "
        "reported. Correct the file, or write it with the entities of its "
        "schema.",
    ),
    MessageKind(
        "E-IFC-011",
        "Second-order settings that cannot be read",
        "The property set BBIM_SecondOrder on a load combination, with Enabled "
        "(IfcBoolean) true, has it analysed to second order, by itself, with "
        "the geometry moved by its imperfections: SwayX and "
        "SwayY (IfcRatioMeasure, optional), the "
        "inclination of the structure along global x and y, each node moved "
        "by it times its height above the lowest support node; "
        "BucklingAmplitude (IfcLengthMeasure, not zero), how far the shape "
        "of mode BucklingMode (IfcInteger 1 to 10, 1 when not given) of a "
        "buckling analysis of its loads moves the node it moves most, the "
        "sign turning the mode over: the mode's own shape scaled, not a "
        "straight tilt, which is SwayX and SwayY (a code's sway "
        "imperfection). An IfcGroup "
        "the load group groups, with the property set BBIM_Imperfection, "
        "bows the structural curve members it groups: BowRatio "
        "(IfcRatioMeasure, not zero), the bow at mid-length over the length, "
        "and BowAxis (IfcInteger 1 or 2), the section axis it is along (the "
        "sign of BowRatio is the way). One of these is of another type or "
        "value, is a property that is not one of these, groups something "
        "that is not a curve member of the analysis, or is on a load group "
        "not analysed to second order. BBIM_SecondOrder is for a combination "
        "only: a load case analysed to second order is a combination of it "
        "alone, with a factor of 1. The message names it.",
    ),
    MessageKind(
        "E-IFC-012",
        "Several entities cannot be analysed",
        "More than one member, connection or load of the file cannot be "
        "analysed. Each is read, so that all of them are reported in one run "
        "rather than one per run: the message lists them by their own code, "
        "with how many entities each covers, the first one's reason and the "
        "GlobalIds of the first few others, and ifc_guids holds every one. "
        "In results.json and in --json-output each code is an entry of its "
        "own. Look up each code for what to do. A problem that makes the "
        "rest of the file meaningless (an analysis model not chosen, units "
        "that cannot be read) still stops the reading at once.",
    ),
    MessageKind(
        "E-MAT-001",
        "Member without a material",
        "A surface member needs an IfcMaterial (directly, or through a layer or "
        "constituent set), and a curve member gets its material with its "
        "profile (E-SEC-001). Assign one.",
    ),
    MessageKind(
        "E-MAT-002",
        "Material without a Young's modulus",
        "The material has no Pset_MaterialMechanical.YoungModulus, and nothing "
        "can be analysed without it. Add it.",
    ),
    MessageKind(
        "E-MAT-003",
        "Self-weight of a material without a density",
        "A load case includes self-weight, --gravity was given, or the "
        "analysis is modal, and a material has no "
        "Pset_MaterialCommon.MassDensity, so the weight or the mass cannot "
        "be worked out. Give the material its density.",
    ),
    MessageKind(
        "E-MAT-004",
        "Elastic constants that do not fit together",
        "The material's shear modulus is not positive, or it has a shear "
        "modulus and no Poisson's ratio and the two moduli give a ratio no "
        "isotropic material has. Check the constants.",
    ),
    # Sections
    MessageKind(
        "E-MAT-005",
        "A density that cannot be in kg/m3",
        "The file assigns no MASSDENSITYUNIT, so a density is read as kg/m3, "
        "or as pounds per cubic foot (pcf) when its lengths are in feet "
        "(international or US survey), inches, thou, yards or miles, as ifcopenshell.util.unit reads it, and this one is below 1 "
        "or above 1 000 000 kg/m3 so. It is in some other unit, probably "
        "tonnes per cubic millimetre or per cubic metre. Add the unit to the "
        "project's IfcUnitAssignment.",
    ),
    MessageKind(
        "E-MAT-006",
        "Shell of a non-isotropic material without axes",
        "The material has a shear modulus of its own (W-MAT-004), which needs "
        "the shell's axes to say which way it lies, and the member's face "
        "has no IfcPlane to give them. Put the face on a plane, or give the "
        "material a shear modulus of E / 2 (1 + nu).",
    ),
    MessageKind(
        "E-SEC-001",
        "Curve member without a profile",
        "A curve member needs an IfcMaterialProfileSet (usually through an "
        "IfcMaterialProfileSetUsage) with a material and a profile. Assign "
        "one.",
    ),
    MessageKind(
        "E-SEC-002",
        "Profile not supported",
        "Supported profiles are the rectangle, circle, hollow rectangle, hollow "
        "circle, I, asymmetric I, T, L and U (channel) parameterised profiles. "
        "An arbitrary or composite profile has no section properties the "
        "analysis can use. Use one of those, or ask for the profile.",
    ),
    MessageKind(
        "E-SEC-003",
        "Surface member without a thickness",
        "IfcStructuralSurfaceMember.Thickness is empty. Give it.",
    ),
    MessageKind(
        "E-SEC-004",
        "Section cannot be analysed",
        "The section's properties cannot be turned into a CalculiX section (a "
        "dimension or stiffness of zero, or one missing for user elements). "
        "The message says what.",
    ),
    MessageKind(
        "E-SEC-005",
        "Section direction cannot be found",
        "A curve member of no length, or with ends that cannot be read, has no "
        "direction to place its section by. Check its geometry.",
    ),
    MessageKind(
        "E-SEC-006",
        "User elements in a modal analysis",
        "CalculiX gives its U1 elements no mass, so a modal analysis cannot be "
        "made of members analysed with them (--open-sections user-element). "
        "Analyse the model with equivalent sections.",
    ),
    MessageKind(
        "E-SEC-007",
        "Profile turned by its Position",
        "The profile's Position turns it in the member's section through an "
        "angle other than 180 degrees, which would turn its inertias too; "
        "that is not done yet. Leave the profile unturned and give the "
        "member's Axis the direction of its depth.",
    ),
    MessageKind(
        "E-SEC-008",
        "Eccentric member with user elements",
        "The member's centroid is off its reference curve (an asymmetric "
        "profile, or one its Position moves), which is analysed with a stiff "
        "link from each node of the curve to the centroid. User elements "
        "(--open-sections user-element) cannot be joined to links. Analyse "
        "the model with equivalent sections, or, if the member is meant to "
        "lie on its centroid, give its profile a Position whose Location is "
        "minus the centroid from the middle of the profile's bounding box "
        "(README, Beam Sections).",
    ),
    MessageKind(
        "E-SEC-009",
        "User elements in a buckling analysis",
        "CalculiX's U1 elements have no geometric stiffness, and the solver "
        "stops a buckling step that has them, so a buckling analysis cannot "
        "be made of members analysed with them (--open-sections "
        "user-element). Analyse the model with equivalent sections; their "
        "factors are too high where open sections twist (W-SEC-006).",
    ),
    MessageKind(
        "E-SEC-010",
        "User elements in a second-order analysis",
        "CalculiX's U1 elements have no geometric stiffness, so a load "
        "combination analysed to second order (BBIM_SecondOrder) cannot be "
        "made of members analysed with them (--open-sections user-element). "
        "Analyse the model with equivalent sections.",
    ),
    MessageKind(
        "E-SEC-011",
        "Bowed member without section axes",
        "A member bowed by a group with BBIM_Imperfection is bowed along one "
        "of its section axes, which are those its beam elements were written "
        "with, and it has none. Report it with the IFC file.",
    ),
    # Meshing
    MessageKind(
        "E-MSH-001",
        "Gmsh failed",
        "Gmsh could not build or mesh the geometry; the message gives its "
        "error. Members that cross at very small angles, or tiny edges where "
        "members nearly meet, are the usual cause. Try another --mesh-size, "
        "and check the geometry where the message points.",
    ),
    MessageKind(
        "E-MSH-002",
        "Members with no elements",
        "These members have no elements in the mesh, so the model cannot be "
        "analysed as given. A member wholly inside another loses its elements "
        "to it; that is a warning (W-MSH-002) unless nothing is left.",
    ),
    MessageKind(
        "E-MSH-003",
        "Elements cannot be attributed to members",
        "The mesh has no physical groups, so with more than one member of a "
        "kind it cannot say which element belongs to which. This is an "
        "internal error: report it.",
    ),
    MessageKind(
        "E-MSH-004",
        "Support or joint cannot be laid onto a surface",
        "A surface support's outline, a line joining a beam to a slab, or a "
        "line along which a load acts on a slab or wall (the edge of a "
        "load-transfer surface resting on it) could not be put into the "
        "slab's geometry. Check that it lies in the surface.",
    ),
    MessageKind(
        "E-MSH-005",
        "Unknown meshing option",
        "A meshing option has a value Gmsh does not know; the message lists "
        "the ones it does.",
    ),
    MessageKind(
        "E-MSH-006",
        "Local mesh size for something not in the analysis model",
        "A local mesh size (--mesh-size-at) names a GlobalId that is not a "
        "structural member or connection of the analysis model, or a group "
        "of the model with BBIM_Meshing.MeshSize groups an item of another "
        "model. Check the GlobalId: loads, load groups and building elements "
        "cannot be given a mesh size.",
    ),
    MessageKind(
        "E-MSH-007",
        "Local mesh size not finer than the mesh around it",
        "A local mesh size can only make the mesh finer: where sizes meet the "
        "smallest is used. This one is no smaller than the size of the "
        "members it lies on, so it would change nothing. Give a smaller "
        "size, or a larger --mesh-size for the rest of the model. One the "
        "file gives (BBIM_Meshing) is W-MSH-005 instead.",
    ),
    MessageKind(
        "E-MSH-008",
        "Shell elements with almost no area",
        "Gmsh made shell elements too small for CalculiX to analyse, where "
        "the outlines of surface members nearly meet: a corner or edge of one "
        "a fraction of a millimetre from another's, as when plates that "
        "overlap were drawn to points that should be the same but are not "
        "quite. The message names the members and where. Snap the points "
        "together so they coincide; points the same to a micrometre are "
        "joined.",
    ),
    MessageKind(
        "E-MSH-009",
        "Surface member not planar",
        "A surface member is meshed as a plane, and the corners of this one "
        "do not lie in one: the message says how far one is from the plane "
        "nearest them all. Corners within a millimetre of a plane, as "
        "single-precision coordinates leave them, are meshed through as they "
        "are, but not with an opening in the member: that is this error too. "
        "Move the corners into one plane, or divide the member into parts "
        "that are planar (triangles always are).",
    ),
    MessageKind(
        "E-MSH-010",
        "A further run meshed apart from the one it goes with",
        "A load combination analysed to second order with BucklingAmplitude "
        "takes its imperfection from a buckling analysis of its loads, run "
        "first on the same model, and the nodes of the second-order run are "
        "meant to be those of the buckling run, meshed again the same way. "
        "They were not; or those of the run that finds the slack members "
        "(TENSION_MEMBER, COMPRESSION_MEMBER) were not those of the analysis "
        "itself. Report it with the IFC file.",
    ),
    # Joints between members
    MessageKind(
        "E-JNT-001",
        "Member does not reach its connection",
        "The mesh has no node for a member at a connection it is joined to, "
        "so it cannot be joined there. The connection probably lies off the "
        "member: check both.",
    ),
    MessageKind(
        "E-JNT-002",
        "Line connection cannot be made",
        "An IfcStructuralCurveConnection joins a beam and a slab all along "
        "it. Here it joins two curve members, or a member that does not run "
        "along the line or lies too far from it, or the slab's mesh has no "
        "node where the beam's does. The message says which.",
    ),
    MessageKind(
        "E-JNT-003",
        "User elements joined to other elements",
        "With --open-sections user-element, U1 beams pass no moment to native "
        "beams or shells, and stock CalculiX crashes on the mix. Release every "
        "rotation of one of the members at such joints, or analyse without "
        "user elements.",
    ),
    MessageKind(
        "E-JNT-004",
        "Joint of a kind that cannot be modelled",
        "No longer given: every connection is now a point or rigid one, and "
        "members are joined rigidly unless their own relation releases them; "
        "there is no spring or hinge type left for the writer to refuse.",
        retired=True,
    ),
    MessageKind(
        "E-JNT-005",
        "Joint cannot be tied",
        "Members are joined in translation by an equation between their "
        "nodes, and every node of it is decided already by another joint's "
        "equation, so this one cannot be written. Left out, the members "
        "would come apart there. No model is known to reach this: report it "
        "with the file.",
    ),
    MessageKind(
        "E-JNT-006",
        "Eccentric joint that cannot be read",
        "The member is drawn up to its connection and its "
        "IfcRelConnectsWithEccentricity gives an offset that cannot be "
        "analysed: a point off the member however it is read, an offset "
        "across the member, at a connection along its span, of a surface "
        "member, or at a line or surface connection. Left out, the member "
        "would be longer and stiffer than the file says. Draw the member "
        "where it is, apart from the connection: a gap at a member end is "
        "bridged by a rigid link.",
    ),
    MessageKind(
        "E-JNT-007",
        "Member-side joint condition that cannot be modelled",
        "The AppliedCondition of an IfcRelConnectsStructuralMember says how "
        "that member is joined to its connection. Each value must be rigid "
        "(True, or left out) or, for a rotation at a point or curve "
        "connection, free (False or 0). A finite rotational stiffness is a "
        "semi-rigid joint at a point connection joining two members or more. "
        "A translation may be free only at a support holding that one "
        "member, which then does not hold it that way; a partial release "
        "needs axes, from the relation's ConditionCoordinateSystem or the "
        "member's own. A finite stiffness at a support of one member, along "
        "a curve connection or of a translation, a member sliding at a joint "
        "with other members and a release at a surface connection are not "
        "modelled yet, and joining the member rigidly instead would analyse "
        "another structure. Make the joint rigid or a hinge in the file, or "
        "model the spring as a short member.",
    ),
    MessageKind(
        "E-JNT-008",
        "Semi-rigid joint that cannot be built",
        "A member held at a joint by a rotational spring (a finite "
        "RotationalStiffness in the AppliedCondition of its "
        "IfcRelConnectsStructuralMember) is joined to the others through a "
        "pair of stiff arms, and the spring acts between it and a member "
        "joined rigidly there. That cannot be done when every member at the "
        "joint is released or held by a spring, since the joint itself has "
        "no stiffness to act against, nor next to user elements (U1, "
        "--open-sections user-element), which link elements cannot be mixed "
        "with on stock CalculiX. Give the joint's whole stiffness to the "
        "members on one side and leave the others rigid, or analyse the "
        "model without --open-sections user-element.",
    ),
    MessageKind(
        "E-JNT-009",
        "Joint of released members that cannot be built",
        "Every member at a point connection is released there (in the "
        "AppliedCondition of its IfcRelConnectsStructuralMember), about axes "
        "that differ from member to member, and there are three members or "
        "more. The members are joined through one of them, which stands for "
        "the joint; that is exact only when that member's free rotations are "
        "free for every other member as well (two members are hinged to each "
        "other about every axis either is free about). Otherwise the joint "
        "would turn by itself, a node with no stiffness. Hold one member "
        "rigidly at the joint, or release the members about the same axes.",
    ),
    MessageKind(
        "E-JNT-010",
        "Gap at a joint with no offset stated",
        "A member is related to a connection by a plain "
        "IfcRelConnectsStructuralMember, and its end stops short of the "
        "connection's point, at a joint or a support. IFC states such an "
        "offset, a rigid end zone (a beam ending at a column face) or a "
        "column standing on a plinth, with "
        "IfcRelConnectsWithEccentricity; read as a rigid link, a gap drawn by "
        "mistake and an offset meant would look the same. Draw the member up "
        "to its connection, or relate it with IfcRelConnectsWithEccentricity "
        "if the offset is meant.",
    ),
    MessageKind(
        "E-JNT-011",
        "Connection does not lie on its member",
        "A connection is related to a member it lies further than 20 mm from: "
        "a point connection off the member, a curve connection's edge or a "
        "surface connection's face nowhere on it. Members drawn at the levels "
        "of different faces of the building (a floor at its top, the wall "
        "under it at the wall's own height) do this. Each pair is listed "
        "with its distance. Draw the member up to the connection, or the "
        "connection on the member; a gap meant as an offset is related with "
        "IfcRelConnectsWithEccentricity and is not measured.",
    ),
    # Supports
    MessageKind(
        "E-SUP-001",
        "No supports",
        "No connection has an AppliedCondition that restrains anything, so "
        "nothing holds the structure. Give the supports their "
        "IfcBoundaryNodeCondition (or edge or face condition).",
    ),
    MessageKind(
        "E-SUP-002",
        "Support with no node",
        "The mesh has no node within 0.1 m of the support (or none on its edge "
        "or face). It probably does not lie on its member: move it there. A "
        "point support that its members stop short of is joined to the "
        "nearest end by a rigid link when the relation is an "
        "IfcRelConnectsWithEccentricity, unless that member is held there by "
        "a rotational spring or released at a joint of several.",
    ),
    MessageKind(
        "E-SUP-003",
        "Connection position cannot be found",
        "A point connection needs an IfcVertexPoint representation or a "
        "placement away from the origin. Give it one.",
    ),
    MessageKind(
        "E-SUP-004",
        "Surface connection cannot be used",
        "A surface connection needs a plane face with one outer bound of "
        "points and a condition; a condition that differs by direction needs "
        "the face to be on an IfcPlane whose axes give the directions. The "
        "message says what is missing.",
    ),
    MessageKind(
        "E-SUP-005",
        "Curve connection without an edge",
        "A curve connection needs an IfcEdge representation ('Reference', of "
        "type 'Edge') whose ends can be read and are apart. The message says "
        "which representations it has instead.",
    ),
    MessageKind(
        "E-SUP-006",
        "Connection of an unsupported type",
        "Only point, curve and surface connections are supported.",
    ),
    MessageKind(
        "E-SUP-007",
        "Condition cannot be read",
        "The boundary condition is of another kind than its connection, or "
        "the connection does not pass validation. The message says which. "
        "(A value the condition leaves unset is free, as on a connection with "
        "no condition: it is no longer refused.)",
    ),
    MessageKind(
        "E-SUP-008",
        "Elastic support cannot be applied",
        "A spring stiffness is negative, or a spring lies in a direction "
        "the analysis cannot represent there (partly released, at an "
        "angle to the shells, in a model with user elements), or the elements "
        "found do not cover the support's edge or face. The message says "
        "which.",
    ),
    MessageKind(
        "E-SUP-009",
        "Skew rotation in a model with user elements",
        "Holding a rotation about an axis that is not a global one takes a "
        "stiff arm, and arms cannot be used beside U1 elements. Analyse "
        "without --open-sections user-element.",
    ),
    MessageKind(
        "E-SUP-010",
        "Curve connection with no axes for its condition",
        "The condition of an IfcStructuralCurveConnection is in its local "
        "axes: x along its edge, z on the side its Axis gives. Its Axis is "
        "missing or runs along the edge, so y and z are not known, and the "
        "condition is not the same in every direction, so they matter. Set "
        "Axis to a direction across the edge, such as the normal of the slab "
        "or wall it supports.",
    ),
    MessageKind(
        "E-SUP-011",
        "Support that holds nothing",
        "A connection's AppliedCondition leaves every direction free: each "
        "value is false, 0 or unset (an unset value is free on a support, as "
        "if no condition had been given). Such a condition is no support, and "
        "is most likely one an authoring tool made and nobody filled in. Set "
        "what the support holds (true for fixed, or a stiffness), or remove "
        "the AppliedCondition if the connection only joins members.",
    ),
    # Loads
    MessageKind(
        "E-LOD-001",
        "Load of an unsupported kind",
        "Supported are point, linear, curve, planar and surface actions with "
        "single forces, linear forces or planar forces (and their "
        "configurations: a BILINEAR surface action of planar forces, a "
        "DISCRETE one of single forces), "
        "point actions with single displacements on supports, and curve and "
        "planar actions with temperature changes of a constant distribution. "
        "A configuration of one load with no Locations on a constant action "
        "is that load. Displacements with a distortion and the varying "
        "actions of IFC2X3 are not supported. On a load-transfer surface "
        "only surface and planar actions and point forces are.",
    ),
    MessageKind(
        "E-LOD-002",
        "Load distribution cannot be used",
        "A load that varies along its member needs an "
        "IfcStructuralLoadConfiguration with a value at each of its Locations, "
        "in ascending order and on the member. A load that varies over a "
        "surface is a BILINEAR surface action, three planar forces at "
        "locations in the surface's local x and y not on one line, or a "
        "DISCRETE one, single forces at such locations: IFC gives no rule for "
        "the load between points where a force per area is known, so those "
        "are refused. A surface action with a Representation of its own acts "
        "on part of its surface, which is not supported. EQUIDISTANT, "
        "ISOCONTOUR and USERDEFINED distributions are not supported. Along a "
        "curve connection a force per length is supported, constant or "
        "varying (CONST, LINEAR, POLYGONAL), not a half wave or point forces "
        "(DISCRETE). The message says what is wrong.",
    ),
    MessageKind(
        "E-LOD-003",
        "Load with nothing to act on",
        "The load is not assigned to a member (IfcRelConnectsStructuralActivity), "
        "or has no position of its own or of the item it is assigned to. "
        "Assign it.",
    ),
    MessageKind(
        "E-LOD-004",
        "Load in axes that cannot be used",
        "The load is given in local coordinates of an item that has no axes "
        "(none assigned, a surface connection, a curve member with no usable "
        "Axis, a surface member whose face has no plane), or per projected "
        "length or area in local coordinates, or per "
        "projected area on a face with no normal. Give it in global "
        "coordinates.",
    ),
    MessageKind(
        "E-LOD-005",
        "Moment that cannot be applied",
        "Shells have no rotation about their normal and are not given moments, "
        "except the moment a load-transfer surface resting on a wall or slab "
        "along one line passes to it, when it is about an axis in the wall's "
        "or slab's plane; warping moments, moments per projected length and "
        "moments that vary along the member are not supported either.",
    ),
    MessageKind(
        "E-LOD-006",
        "Load without a value",
        "The action has no AppliedLoad, or its force cannot be read. Give it " "one.",
    ),
    MessageKind(
        "E-LOD-007",
        "Support displacement that cannot be applied",
        "A prescribed displacement (IfcStructuralLoadSingleDisplacement) moves "
        "a support along what it holds. It has to be a point action assigned "
        "to a point connection with an AppliedCondition, and every component "
        "that is not zero has to be along a direction the support holds "
        "rigidly in global axes: not one it leaves free, which would add a "
        "restraint the file does not have, not a spring, and not a skew "
        "direction, which is held by equations. A buckling analysis takes no "
        "support displacements: leave their load cases out of it "
        "(--combination, --case). The message says which applies.",
    ),
    MessageKind(
        "E-LOD-008",
        "Temperature load that cannot be applied",
        "A temperature change (IfcStructuralLoadTemperature) is applied to the "
        "whole of the member its action is assigned to: a curve action to one "
        "curve member, a surface or planar action to one surface member, with a "
        "constant distribution and no Representation of its own. The member's material needs a thermal expansion "
        "coefficient (Pset_MaterialMechanical.ThermalExpansionCoefficient), "
        "which is never assumed. A difference across a curve member needs its "
        "local axes (Axis) and a section whose depth is known; a surface "
        "member takes a difference across its thickness (DeltaTZ) only, and "
        "needs a plane for its normal. A buckling analysis takes no "
        "temperature loads (leave their load cases out of it with "
        "--combination or --case), nor does a member of CalculiX user elements "
        "(--open-sections user-element). The message says which applies.",
    ),
    MessageKind(
        "E-LOD-009",
        "Buckling loads the file does not have",
        "A buckling analysis was asked for a load combination or a load case "
        "(--combination, --case) that the file does not have by that name, "
        "has more than one of, or that includes no load case with loads. "
        "The message lists those it has.",
    ),
    MessageKind(
        "E-LOD-010",
        "A load group of loads with a Coefficient",
        "The Coefficient of a load group is the factor of the loads in it. "
        "A load group of loads is part of a load case, whose loads cannot be "
        "given factors apart, so the analysis does not apply it. Give the "
        "factor to the load case (its Coefficient), or make the group a load "
        "case and give it a factor in a load combination.",
    ),
    MessageKind(
        "E-LOD-011",
        "A load on an item outside the analysis model",
        "A load of a load case of the analysis model acts on a member or "
        "connection that the model does not group, so it has nothing to act "
        "on in the analysis, and is not applied to anything else. Put the item "
        "in the analysis model, or the load in a load case of the model the "
        "item is in (its LoadedBy).",
    ),
    MessageKind(
        "E-LOD-012",
        "Mass from load cases the file does not have",
        "Load cases were named as mass in an analysis with no use for it, "
        "neither modal nor of a file with an earthquake (BBIM_ResponseSpectrum); "
        "or a modal analysis was asked to take load cases as mass (--mass-from "
        "NAME:FACTOR) by a name that no load case with loads of the analysed "
        "model has, or that more than one has, or with a factor that is not "
        "positive. The message lists the load cases it has.",
    ),
    MessageKind(
        "E-LOD-013",
        "Load-transfer surface with nowhere to pass its load",
        "A load-transfer surface (an IfcStructuralSurfaceMember USERDEFINED "
        "with ObjectType LOAD_TRANSFER) has no stiffness: its load goes to "
        "those of its edges whose IfcStructuralCurveConnection also joins a "
        "member or has an AppliedCondition. When they lie on two parallel "
        "lines it spans one way between them and each point's load is shared "
        "by the lever rule; else it goes to the nearest. This one has a load "
        "and no such edge, so its load would be lost. Join each edge "
        "connection that bears on a member to that member as well.",
    ),
    MessageKind(
        "E-LOD-014",
        "Load-transfer surface edge that cannot take its load",
        "An edge of a load-transfer surface takes load, and over part of its "
        "loaded length no member joined to it takes it: no curve member runs "
        "along it and it is not in the face of a surface member (a wall or "
        "slab), it is supported (AppliedCondition) with no member there, or "
        "its connection joins members that neither run along it nor have it "
        "in their face. The load there would be lost. The message says "
        "which. A supported edge with no member is refused on purpose: its "
        "load would pass to the support through no element of the analysis. "
        "Model the member that bears it (a wall, a ground beam), or remove the "
        "edge's AppliedCondition so its load goes to the other edges.",
    ),
    MessageKind(
        "E-LOD-015",
        "Load-transfer surface with a weight",
        "No longer given: the weight and mass of a load-transfer surface with "
        "a material and a thickness go to its edges as its loads do.",
        retired=True,
    ),
    MessageKind(
        "E-LOD-016",
        "Second-order combination with support displacements or temperatures",
        "No longer given: a second-order run takes the support "
        "displacements and temperature loads of its load cases, times their "
        "factors; only with a buckling mode as the imperfection are they "
        "refused, E-LOD-017.",
        retired=True,
    ),
    MessageKind(
        "E-LOD-017",
        "Buckling-mode imperfection with support displacements or temperatures",
        "A load combination analysed to second order takes the shape of a "
        "buckling mode of its loads as its imperfection (BBIM_SecondOrder "
        "BucklingAmplitude), and its load cases have support displacements "
        "or temperature loads, which a buckling analysis cannot take: "
        "CalculiX scales the loads of a buckling step, not what the supports "
        "or the temperatures are given. Give the combination a sway or member "
        "bows instead (BBIM_SecondOrder SwayX, SwayY; BBIM_Imperfection), or "
        "leave the load case with them out of it.",
    ),
    MessageKind(
        "E-LOD-018",
        "Load along a curve connection that no member takes",
        "A curve action on a curve connection acts on the members the "
        "connection joins: each part of it goes to a curve member joined to "
        "it that runs along it there, else to a surface member joined to it "
        "whose face it lies in (the edge of a plate, a line across a slab). "
        "Over part of the loaded length no member does, so the load there "
        "would reach no element: the connection joins no member, or only a "
        "support, or its members neither run along it nor have it in their "
        "face. The message says which. Join the connection to the member "
        "that bears the load (IfcRelConnectsStructuralMember), or put the "
        "load on that member.",
    ),
    MessageKind(
        "E-LOD-019",
        "Load across a membrane",
        "A surface member of PredefinedType MEMBRANE_ELEMENT carries force in "
        "its plane only, and an area load, a line load inside its outline, its "
        "own weight or a temperature difference across its thickness acts "
        "across its plane, by more than 1% of the load. A membrane would carry "
        "it nowhere. Put the wind on a wall on a load-transfer surface "
        "(USERDEFINED, ObjectType LOAD_TRANSFER) over it, whose edges pass it "
        "to the floors or beams there, or give the member SHELL or "
        "BENDING_ELEMENT if it does bend.",
    ),
    # The solver
    MessageKind(
        "E-SLV-001",
        "The structure is a mechanism",
        "CalculiX found the stiffness matrix singular: some part of the model "
        "can move without resistance. Look for missing supports, members "
        "joined by pins on all sides, and members that meet nothing. The "
        "warnings W-SUP-003 and W-JNT-008 may point to it.",
    ),
    MessageKind(
        "E-SLV-002",
        "CalculiX failed",
        "CalculiX stopped with an error; the message gives its output. The "
        "input file is kept in the output directory: report it.",
    ),
    MessageKind(
        "E-SLV-003",
        "CalculiX not found",
        "The ccx executable is not on the PATH, or the one IFC_ANALYSIS_CCX "
        "names cannot be run. Install CalculiX (2.21 or later; 2.23 for exact "
        "support reactions): calculix-ccx on Debian, Ubuntu and Fedora, "
        "calculix from conda-forge. Or set the environment variable "
        "IFC_ANALYSIS_CCX to the path of a ccx elsewhere. The analysis checks "
        "this before it meshes the model.",
    ),
    MessageKind(
        "E-SLV-004",
        "CalculiX did not converge",
        "The solver did not reach a solution; the message gives its reason.",
    ),
    MessageKind(
        "E-SLV-005",
        "CalculiX crashed on user elements",
        "Stock CalculiX crashes in gen3delem when U1 beams sit beside other "
        "beam or shell elements. Analyse without --open-sections "
        "user-element.",
    ),
    MessageKind(
        "E-SLV-006",
        "Input file cannot be written or found",
        "The CalculiX input file could not be written to, copied to or found "
        "in the output directory. Check the directory and the space left.",
    ),
    MessageKind(
        "E-SLV-007",
        "CalculiX crashed",
        "CalculiX stopped on a memory fault of its own (the C library's "
        "'double free', 'corruption' or a segmentation fault), not on an "
        "error in the model. Some builds have such faults: stock 2.21 "
        "crashed on a buckling step with point loads after one with gravity "
        "alone, which the analysis now avoids by writing gravity-only steps "
        "last. Try another CalculiX version (2.23 recommended) and report "
        "the input file, which is kept in the output directory.",
    ),
    MessageKind(
        "E-SLV-008",
        "The solver is not in this CalculiX",
        "Each analysis step names its equation solver, SPOOLES unless "
        "--solver chooses another, and this CalculiX was built without the "
        "one named. Choose one it has with --solver (pardiso, pastix, or "
        "default for the build's own default solver), or install a CalculiX "
        "with SPOOLES, which the analysis is tested with; the packages of "
        "Debian, Ubuntu, Fedora and conda-forge have it.",
    ),
    MessageKind(
        "E-SLV-009",
        "No buckling mode for a second-order imperfection",
        "A load combination analysed to second order with BucklingAmplitude "
        "(BBIM_SecondOrder) takes the shape of mode BucklingMode of a "
        "buckling analysis of its loads as its imperfection, and that "
        "analysis did not give the mode, or gave it a factor that is not "
        "positive: the structure buckles under the loads reversed, which is "
        "not the shape these loads push it into. The buckling run is in "
        "second_order/<n>/buckling of the output directory. Choose another "
        "mode, or use SwayX, SwayY and bows instead.",
    ),
    # Reading the results
    MessageKind(
        "E-RES-001",
        "Results cannot be read",
        "CalculiX ran but its result files could not be read or turned into "
        "results.json; the message gives the error. Report it with the output "
        "directory.",
    ),
    MessageKind(
        "E-RES-002",
        "No results",
        "CalculiX wrote no result file, or one with no displacements. Its "
        "output in the output directory says why.",
    ),
    MessageKind(
        "E-RES-003",
        "Load combination cannot be formed",
        "The results of the load cases of a combination cannot be added up "
        "(one lacks results the others have). Report it.",
    ),
    MessageKind(
        "E-RES-004",
        "Results of user elements cannot be worked out",
        "The forces of U1 elements are worked out from their displacements and "
        "the loads along them, and one of those is missing from the results. "
        "Report it.",
    ),
    MessageKind(
        "E-RES-005",
        "No buckling factors",
        "The buckling analysis ran and CalculiX reported no buckling factor.",
    ),
    MessageKind(
        "E-RES-006",
        "No displacement of a spring",
        "The reaction of an elastic support is its stiffness times the "
        "displacement CalculiX prints for it, and it printed none. Report it.",
    ),
    MessageKind(
        "E-RES-007",
        "No modes",
        "The modal analysis ran and CalculiX reported no frequency. Its "
        "output in the output directory says why.",
    ),
    MessageKind(
        "E-RES-008",
        "Buckling results that do not match their loads",
        "A buckling analysis has a step per set of loads, and CalculiX's "
        "result file a set of displacements under each step's loads and one "
        "per mode. These did not add up, or the input file, which says what "
        "the loads were written times, is not beside the results. Report it "
        "with the IFC file and the command.",
    ),
    MessageKind(
        "E-RES-009",
        "Axial force a member cannot carry",
        "A TENSION_MEMBER came out in compression, or a COMPRESSION_MEMBER in "
        "tension, somewhere along it in a combination or load case, and no "
        "results with it slack could be found, so none are given. A linear "
        "static analysis finds which members go slack and the forces of the "
        "others then (slack_members in results.json). It cannot where the "
        "structure does not stand without the member: brace it for that "
        "direction of load as well, or hold the member down. Nor where the "
        "member is joined to something along its length: end it there and "
        "start another. A combination analysed to second order "
        "(BBIM_SecondOrder), a buckling analysis and one with user elements "
        "(--open-sections user-element) give such a member its stiffness both "
        "ways and only check the sign. If it does carry both, give it "
        "PIN_JOINED_MEMBER. When the file has load combinations they are what "
        "is checked, and a load case that is wrong only by itself is W-RES-008; without "
        "any, each load case is. "
        "An axial force under a thousandth of the member's own forces is "
        "taken as rounding.",
    ),
    # Anything else
    MessageKind(
        "E-GEN-001",
        "Internal error",
        "Something the analysis does not expect happened; the message gives "
        "the error. Report it with the IFC file and the command.",
    ),
    # Wind loads from CFD
    MessageKind(
        "E-WND-001",
        "No surfaces for the wind",
        "The analysis model has no surface members and no load-transfer "
        "surfaces. Wind acts on surfaces. Model the cladding of a frame as "
        "load-transfer surfaces (IfcStructuralSurfaceMember USERDEFINED, "
        "ObjectType LOAD_TRANSFER).",
    ),
    MessageKind(
        "E-WND-002",
        "Surface with no local axes",
        "The wind loads are written in each member's local axes, and these "
        "surfaces have none. Give the member an IfcFaceSurface with a plane.",
    ),
    MessageKind(
        "E-WND-003",
        "Member too small for the CFD mesh",
        "The member is narrower than two CFD surface cells, no CFD face "
        "lies on it, and air could reach it: a line from its middle in some "
        "direction meets no other surface and not the ground. It stands apart "
        "from the other surfaces, and the CFD does not see it, so it gives it "
        "no load. Make the CFD surface cells smaller (--refine), or join the "
        "member to its neighbour. A member that other surfaces close in on every side "
        "is inside the building and only W-WND-001.",
    ),
    MessageKind(
        "E-WND-004",
        "Patch forces do not add up to the CFD force",
        "The forces on the CFD faces differ from the CFD's own pressure "
        "force on the building by more than 0.1%. Part of the CFD output is "
        "missing or is from another run. Run the CFD again.",
    ),
    MessageKind(
        "E-WND-005",
        "CFD output missing",
        "The CFD case has no members.json, no foamToVTK output, or no static "
        "pressure on its patches, or PyVista (the wind extra) is not "
        "installed to read it.",
    ),
    MessageKind(
        "E-WND-006",
        "CFD member not in the IFC file",
        "The CFD case was made from a different IFC file: a member it has a "
        "patch for is not in this one. Make the CFD case from this file.",
    ),
    MessageKind(
        "E-WND-007",
        "OpenFOAM not found",
        "The wind loads come from OpenFOAM v2606, which is not a Python "
        "package. Install OpenCFD's OpenFOAM v2606 (the openfoam2606 command, "
        "or set it up in the environment), or podman to run OpenCFD's image "
        "docker.io/opencfd/openfoam-run:2606.",
    ),
    MessageKind(
        "E-WND-008",
        "OpenFOAM run failed",
        "An OpenFOAM application of the CFD case stopped with an error or did "
        "not finish. Its log (log.<application> in the case directory) says "
        "why. No loads are written for any direction.",
    ),
    MessageKind(
        "E-WND-009",
        "CFD did not converge",
        "Over the last quarter of the iterations the CFD force on the building "
        "moved by more than 1% of its final value, so the pressures are not "
        "those of the steady flow. Run more iterations (--iterations). No "
        "loads are written for any direction.",
    ),
    MessageKind(
        "E-WND-010",
        "No wind directions",
        "The wind directions are bearings the wind comes from, in degrees "
        "clockwise from true north. Give them as BBIM_Wind.Directions on the "
        "analysis model or the site, or on the command line (--direction).",
    ),
    MessageKind(
        "E-WND-011",
        "CFD case directory not empty",
        "Each CFD case is written into a new directory, and this one holds "
        "something other than a finished case of the same geometry, "
        "members and settings (the file's name may differ). Remove it, or choose another work directory (--work).",
    ),
    MessageKind(
        "E-WND-012",
        "Contexts disagree on true north",
        "The wind directions are measured from true north, and the model's "
        "geometric representation contexts give it in different directions. "
        "Give them one TrueNorth.",
    ),
    MessageKind(
        "E-WND-013",
        "Wind output is the input file",
        "The wind load cases are written into a copy of the IFC file, never "
        "into the file read. Give another output file.",
    ),
    MessageKind(
        "E-WND-014",
        "Written wind loads differ from the CFD",
        "The copy of the file is read back as an analysis reads it, and a "
        "wind load case's force differs from the CFD's pressure force on the "
        "building by more than 0.1% of its largest component, or its moment "
        "about the origin by more than the largest force times half a bin: "
        "a load was lost, doubled or put in the wrong place or axes between "
        "the CFD and the file. No file is written. Report it with the IFC "
        "file and the CFD case.",
    ),
    MessageKind(
        "E-WND-015",
        "Wind data missing or wrong",
        "BBIM_Wind names a design code (Code) on the analysis model or the "
        "site, and a value the code needs is missing, not of its kind, or not "
        "used by that code. EN 1991-1-4 needs BasicWindVelocity (vb,0, m/s) "
        "and TerrainCategory (0, I, II, III or IV). BS EN 1991-1-4 needs "
        "BasicWindVelocity (vmap, m/s), DistanceToShore and the site's "
        "altitude: SiteAltitude (m), else the building's ElevationOfTerrain "
        "(Pset_BuildingCommon, or the IFC4 attribute; buildings that give "
        "different values need SiteAltitude), else the site's RefElevation "
        "plus the ground's height; "
        "and takes DistanceInTown (km, 0 for country) and DisplacementHeight "
        "(m, only in town), with OrographyBaseAltitude (m) when "
        "OrographyFactor is over 1. OrographyFactor, SeasonFactor and "
        "ReturnPeriod (years) are numbers above 0. DirectionalFactors, "
        "DistanceToShore (km), DistanceInTown and DisplacementHeight are "
        "twelve values, for the sectors centred on 0, 30, ... 330 degrees "
        "from true north. ASCE 7-22 needs BasicWindVelocity (V, the 3 s gust "
        "speed of the risk category's map, m/s) and TerrainCategory (the "
        "exposure, B, C or D), and takes TopographicFactor (Kzt, else 1), "
        "DirectionalityFactor (Kd, else 0.85), GustEffectFactor (G or Gf, "
        "else 0.85 for a rigid building) and SiteAltitude (m, for Ke, else "
        "1). Every code takes InternalPressureCoefficients: one positive and "
        "one negative coefficient (cpi, or GCpi for ASCE 7-22), one of them, "
        "or 0 for no internal pressure.",
    ),
    MessageKind(
        "E-WND-016",
        "Wind code not known",
        "BBIM_Wind.Code names a design code or national annex the tool does "
        "not have. EN 1991-1-4 gives the recommended values of EN "
        "1991-1-4:2005+A1:2010, BS EN 1991-1-4 the UK National Annex, ASCE "
        "7-22 the directional procedure of ASCE/SEI 7-22. Leave "
        "Code out for the mean CFD pressures times --factor.",
    ),
    MessageKind(
        "E-WND-017",
        "Wind code procedure not in the tool",
        "The site's data calls for a procedure of the code that the tool "
        "does not have: in BS EN 1991-1-4, orography (OrographyFactor over "
        "1) on a building over 50 m high needs the National Annex's "
        "roughness factor treatment. Work out the design pressures by hand, "
        "or leave Code out for the mean CFD pressures times --factor.",
    ),
    # Earthquakes given as a response spectrum
    MessageKind(
        "E-EQK-001",
        "Response spectrum that cannot be read",
        "The property set BBIM_ResponseSpectrum on an IfcStructuralLoadCase "
        "with no loads makes it an earthquake along one global axis, worked "
        "out from the structure's modes. It has Spectrum "
        "(IfcPropertyTableValue: DefiningValues are periods, IfcTimeMeasure, "
        "rising; DefinedValues accelerations, IfcAccelerationMeasure, with "
        "straight lines between them), Direction (IfcLabel X, Y or Z), "
        "CombinationRule (IfcLabel CQC or SRSS), DampingRatio "
        "(IfcRatioMeasure, needed by CQC) and ResidualMass (IfcBoolean, "
        "optional: add the mass the modes found do not move). A design "
        "code's behaviour factor, ground type and importance are in the "
        "accelerations. One of these is missing, of another kind or not one "
        "of them, or the property set is on something else or on a load case "
        "with loads. The message says which.",
    ),
    MessageKind(
        "E-EQK-002",
        "Earthquake in a second-order combination",
        "A load combination with BBIM_SecondOrder includes a load case with a "
        "response spectrum. The results of a response spectrum are how large "
        "each value gets, not a state of the structure, so there is nothing "
        "to solve to second order. Take the earthquake out of the "
        "combination, or analyse the combination to first order.",
    ),
    MessageKind(
        "E-EQK-003",
        "Spectrum and modes do not meet",
        "The spectrum has no acceleration at the period of a mode that moves "
        "some of the mass (give it points from a period of 0 to beyond the "
        "structure's longest), no mode found moves mass along the "
        "earthquake's direction (ask for more, --modes), or a mode is not a "
        "vibration but a movement nothing resists, which is a missing "
        "support or joint. No acceleration is made up outside the table.",
    ),
    MessageKind(
        "E-EQK-004",
        "Inertia forces do not match the modes",
        "The forces of each mode are its shape times the mass of the "
        "elements, read back from the solver's input file. The mass they "
        "move is not what CalculiX says the mode moves, by more than 2% of "
        "the whole, so the forces would be wrong. This is a fault of the "
        "analysis, not of the model: please report it with the file.",
    ),
    # The report
    MessageKind(
        "E-REP-001",
        "No results to report",
        "The output directory has no results.json that the report can read: "
        "the analysis failed or was not run there, the file is damaged, or it "
        "is of a schema version the report does not read (a results.json "
        "from a much older or newer version of the tool). Analyse the model "
        "again into the directory.",
    ),
    MessageKind(
        "E-REP-002",
        "IFC file is not the one analysed",
        "The IFC file given to name the members and supports in the report is "
        "not the file the results are of: its SHA-256 differs from the input "
        "file's in results.json (run.input_file). Names from another file "
        "could label the wrong members. Give the file that was analysed, or "
        "none (the report then uses GlobalIds).",
    ),
    # The export to GTCX
    MessageKind(
        "E-GTC-001",
        "Members that cannot be written as GTCX",
        "GTCX has no published schema, and the export writes only what was seen "
        "in files from Advance Design: plane shells of steel or concrete, of one "
        "thickness, without openings. The model has other members, and a file without "
        "them would be another structure, so none is written. Analyse the "
        "model here, or model those members in Advance Design.",
    ),
    MessageKind(
        "E-GTC-002",
        "Supports or joints that cannot be written as GTCX",
        "The export writes point and line supports fixed in all six "
        "directions, and rigid joints, which are the ones seen in files from "
        "Advance Design. The model has pinned, sprung or surface supports, or "
        "joints with hinges, so no file is written.",
    ),
    MessageKind(
        "E-GTC-003",
        "Loads that cannot be written as GTCX",
        "The export writes point, line and area loads, the self-weight of a "
        "permanent load case, and combinations of load cases. The model has "
        "loads of another kind (temperatures, support movements, an "
        "earthquake, loads in a member's axes, half waves), or a combination "
        "of something else, so no file is written.",
    ),
]

KINDS: Dict[str, MessageKind] = {kind.code: kind for kind in _ERRORS + _KINDS}


def warning(
    code: str,
    message: str,
    *,
    domain_id: Optional[str] = None,
    entity_type: Optional[str] = None,
    ifc_guids: Iterable[str] = (),
) -> Dict[str, Any]:
    """A warning in the form of ``result["warnings"]``.

    Args:
        code: Its code, which must be in ``KINDS``.
        message: What was found in this model, with counts and the first few
            ids; ``KINDS[code].explanation`` says what it means in general.
        domain_id: The one entity it is about, if there is one.
        entity_type: The kind of that entity.
        ifc_guids: The IFC GlobalIds of every entity it is about.

    Raises:
        KeyError: For a code that is not registered or is retired.
    """
    kind = KINDS[code]
    if kind.retired:
        raise KeyError(f"{code} is retired")
    return {
        "code": code,
        "title": kind.title,
        "message": message,
        "severity": "warning",
        "entity_type": entity_type,
        "ccx_id": None,
        "domain_id": domain_id,
        "ifc_guids": list(ifc_guids),
    }


def guids_of(model: Any, ids: Iterable[str]) -> List[str]:
    """The IFC GlobalIds of the members, connections and loads with these ids.

    An id the model does not know is given as it is: most are GlobalIds
    already.
    """
    entities = {m.id: m for m in getattr(model, "members", [])}
    entities.update({c.id: c for c in getattr(model, "connections", [])})
    guids = []
    for i in ids:
        entity = entities.get(i)
        guid = getattr(entity, "ifc_guid", None) if entity is not None else None
        guids.append(guid or str(i).split("#")[0])
    return guids


def record_warning(model: Any, code: str, message: str, **kwargs: Any) -> None:
    """Log a warning and put it on the model for ``result["warnings"]``."""
    logger.warning(f"[{code}] {message}")
    if not hasattr(model, "analysis_warnings"):
        model.analysis_warnings = []
    model.analysis_warnings.append(warning(code, message, **kwargs))


def render_markdown() -> str:
    """The list of warnings and errors as ``docs/messages.md`` has it."""
    lines: List[str] = [
        "# Warnings and errors",
        "",
        "<!-- Written by python -m ifc_structural_mechanics.utils.messages;"
        " do not edit. -->",
        "",
        "Every warning and error the analysis gives has a code, which the "
        "command line prints and `analyze_ifc()` gives as `code` in "
        '`result["warnings"]` and `result["errors"]`: W for a warning, E for '
        "an error that stops the analysis, the stage of the analysis it comes "
        "from, and a number. Within a stage the ones most likely to be met "
        "come first. The message itself says what was found in the model; "
        "what follows says what it means and what to do.",
        "",
    ]
    for stage, name in STAGES.items():
        lines += [f"## {name}", ""]
        for kind in _ERRORS + _KINDS:
            if kind.code.split("-")[1] != stage:
                continue
            retired = " (retired)" if kind.retired else ""
            lines += [
                f"### {kind.code}: {kind.title}{retired}",
                "",
                kind.explanation,
                "",
            ]
    return "\n".join(lines)


if __name__ == "__main__":
    print(render_markdown(), end="")
