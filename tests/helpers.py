"""Helpers shared by tests that build a domain model by hand."""

import functools
import inspect
import math
import os
import re
import subprocess
import tempfile

from ifc_structural_mechanics.domain.structural_connection import RigidConnection
from ifc_structural_mechanics.utils.temp_dir import get_temp_dir

RIGID = 1e20


def json_cli_runner():
    """A ``CliRunner`` whose ``stdout`` is standard output alone.

    With ``--json-output`` the commands write the JSON document to standard
    output and what they say to standard error. Click 8.1, the lowest
    version supported, mixes the two in ``stdout`` unless asked not to;
    Click 8.2 keeps them apart and no longer takes ``mix_stderr``.
    """
    from click.testing import CliRunner

    if "mix_stderr" in inspect.signature(CliRunner.__init__).parameters:
        return CliRunner(mix_stderr=False)
    return CliRunner()


def fixed_support(position, member_id, connection_id="support"):
    """A fully fixed support holding one member.

    A model without a support cannot be analysed, and the writer no longer
    invents one (it used to fix every node at y = 0).
    """
    support = RigidConnection(connection_id, [float(c) for c in position])
    support.set_stiffness_properties(
        {key: RIGID for key in ("dx", "dy", "dz", "drx", "dry", "drz")}
    )
    support.connect_member(member_id)
    return support


CONNECTION_TYPES = (
    "IfcStructuralPointConnection",
    "IfcStructuralCurveConnection",
    "IfcStructuralSurfaceConnection",
)


def all_members(extractor):
    """Every structural member in an extractor's file, curve members first.

    The tool reads the members of the analysis model (``Extractor``); a test
    of one extractor reads the whole file.
    """
    return [
        extractor._create_curve_member(entity)
        for entity in extractor.ifc.by_type("IfcStructuralCurveMember")
    ] + [
        extractor._create_surface_member(entity)
        for entity in extractor.ifc.by_type("IfcStructuralSurfaceMember")
    ]


def all_connections(extractor):
    """Every structural connection in an extractor's file that does something."""
    connections = []
    for entity_type in CONNECTION_TYPES:
        for entity in extractor.ifc.by_type(entity_type):
            connection = extractor.extract_connection(entity)
            if connection is not None:
                connections.append(connection)
    return connections


def all_loads(extractor):
    """Every structural action in an extractor's file, each once.

    A linear action is a curve action as well.
    """
    loads, listed = [], set()
    for entity_type in (
        extractor.POINT_LOAD_TYPE,
        extractor.LINE_LOAD_TYPE,
        extractor.CURVE_LOAD_TYPE,
        extractor.AREA_LOAD_TYPE,
    ):
        for entity in extractor._entities_of_type(entity_type):
            if entity.GlobalId in listed:
                continue
            listed.add(entity.GlobalId)
            loads.extend(extractor._create_domain_loads(entity))
    return loads


def i_section(id, name, width, height, web_thickness, flange_thickness):
    """A plain I section (no fillets) from its dimensions in m.

    The tool reads I sections from their outlines (``MembersExtractor``); a
    test may want the textbook one.
    """
    from ifc_structural_mechanics.domain.property import Section

    area = 2 * width * flange_thickness + web_thickness * (
        height - 2 * flange_thickness
    )
    return Section(
        id, name, "i", area, _flanged(width, height, web_thickness, flange_thickness)
    )


def t_section(id, name, width, height, web_thickness, flange_thickness):
    """A plain T section (no fillets) from its dimensions in m."""
    from ifc_structural_mechanics.domain.property import Section

    area = width * flange_thickness + web_thickness * (height - flange_thickness)
    return Section(
        id, name, "t", area, _flanged(width, height, web_thickness, flange_thickness)
    )


def _flanged(width, height, web_thickness, flange_thickness):
    return {
        "width": width,
        "height": height,
        "web_thickness": web_thickness,
        "flange_thickness": flange_thickness,
    }


def temp_file(suffix="", prefix="tmp", content=None):
    """A new file in the shared temporary directory, with ``content`` if given."""
    fd, path = tempfile.mkstemp(suffix=suffix, prefix=prefix, dir=get_temp_dir())
    with os.fdopen(fd, "w") as fh:
        if content is not None:
            fh.write(content)
    return path


def check_results_schema(data):
    """Raise if a results dict does not match the JSON Schema of results.json."""
    import jsonschema

    from ifc_structural_mechanics.export import results_schema

    validator = jsonschema.Draft202012Validator(
        results_schema(), format_checker=jsonschema.FormatChecker()
    )
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        raise AssertionError(
            "results.json does not match its schema:\n"
            + "\n".join(
                f"  {'/'.join(map(str, error.path)) or '(top)'}: {error.message}"
                for error in errors[:10]
            )
        )


def _ifcopenshell():
    import ifcopenshell
    import ifcopenshell.guid

    return ifcopenshell


# Support conditions (dx, dy, dz, drx, dry, drz) for structures in the X-Z plane
PLANE_PIN = (True, True, True, False, False, False)
PLANE_ROLLER = (False, True, True, False, False, False)
# As a two-dimensional textbook gives them: nothing across the plane
PLANE_PIN_2D = (True, False, True, False, False, False)
PLANE_ROLLER_2D = (False, False, True, False, False, False)
PLANE_FIXED = (True, True, True, True, True, True)
PLANE_FIXED_2D = (True, False, True, False, True, False)


def plane_model(
    path,
    nodes,
    members,
    supports,
    loads,
    hinged=True,
    e=2.1e11,
    nu=0.3,
    side=0.1,
    density=None,
    release=PLANE_PIN,
    load_y=0.0,
    support_axes=None,
    line_loads=None,
    moments=None,
    local_loads=None,
    support_displacements=None,
    temperatures=None,
    expansion=None,
    depth=None,
    cases=None,
    turn=0.0,
    combinations=None,
):
    """Write a truss or frame of square bars in the global X-Z plane, in metres.

    Args:
        path: Where to write the IFC4 file.
        nodes: ``{name: (x, z)}``, or ``(x, y, z)`` for a structure that leaves
            the plane; each becomes a point connection.
        members: ``[(name, name)]``, the two joints of each curve member.
        supports: ``{name: (dx, dy, dz, drx, dry, drz)}``, True where held.
        loads: ``{name: (fx, fz)}`` in newtons, in one load case, ``Load``.
        hinged: Whether the members are released at both ends (``release``).
        e, nu: Elastic constants of the material.
        side: Side of the square section.
        density: Mass density; none when left out.
        release: The rotations a hinged member end keeps (True) or is
            released in (False), after three translations, in the member's
            own axes: x along it, z across the plane.
        load_y: A force across the plane added to every load.
        support_axes: ``{name: (z axis, x axis)}``, the axes the condition of
            a support is given in (its ``ConditionCoordinateSystem``); the
            global ones when left out.
        line_loads: ``{(name, name): {...}}``, a load along that member, in
            the same load case. ``values`` are ``[(fx, fz)]`` in N/m: one for a
            constant load (an ``IfcStructuralLinearAction``), more for one
            that varies (an ``IfcStructuralCurveAction`` with a load
            configuration), at ``locations`` along the member from its first
            joint, which may be left out for two values. Further keys:
            ``distribution`` (LINEAR unless given; SINUS or PARABOLA with one
            value, its peak; DISCRETE with ``values`` that are point forces in
            newtons), ``projected`` and ``local`` (per projected length; in
            the member's own axes, the values then being ``(fx, fz)`` there),
            and ``moment``, the ``(mx, my, mz)`` per length of a constant
            load or the moment of every force of a DISCRETE one.
        moments: ``{name: (mx, my, mz)}`` in N·m, applied at that joint with
            its load, or by themselves.
        local_loads: ``{name: None or (name, name)}``, the loads that are in
            LOCAL_COORDS: in the axes of their joint (``support_axes``), or
            in those of that member, to which the action is then assigned.
        support_displacements: ``{name: (dx, dy, dz, rx, ry, rz)}`` in metres
            and radians, a prescribed displacement of that joint (an
            ``IfcStructuralLoadSingleDisplacement``) in the load case.
        temperatures: ``{(name, name): (dT, dTY, dTZ)}`` in K, a temperature
            change of that member (an ``IfcStructuralLoadTemperature`` on a
            curve action) in the load case.
        expansion: The material's thermal expansion coefficient
            (``Pset_MaterialMechanical.ThermalExpansionCoefficient``), 1/K.
        depth: Depth of the section along the member's local z (across the
            plane), when it is not ``side``: a ``side`` by ``depth``
            rectangle.
        cases: ``{name: [actions]}``, further load cases, each with the
            actions named ``P<joint>``, ``Q<joint><joint>``,
            ``D<joint>`` or ``T<joint><joint>`` that it holds; the
            ``Load`` case holds them all unless they are listed here.
        turn: An angle in degrees about global Z by which the placement of
            every item turns the whole structure, its supports' axes and
            its loads with it: a plane off the global axes.
        combinations: ``{name: {case: factor}}``, load combinations of the
            load cases by their names (``Load`` and those of ``cases``).

    Returns:
        *path*.
    """
    ifcopenshell = _ifcopenshell()
    model = ifcopenshell.file(schema="IFC4")
    create = model.create_entity
    guid = ifcopenshell.guid.new
    up = create("IfcDirection", (0.0, 0.0, 1.0))
    axes = create(
        "IfcAxis2Placement3D",
        create("IfcCartesianPoint", (0.0, 0.0, 0.0)),
        up,
        create("IfcDirection", (1.0, 0.0, 0.0)),
    )
    placement = create("IfcLocalPlacement", None, axes)
    if turn:
        angle = math.radians(turn)
        placement = create(
            "IfcLocalPlacement",
            None,
            create(
                "IfcAxis2Placement3D",
                create("IfcCartesianPoint", (0.0, 0.0, 0.0)),
                up,
                create("IfcDirection", (math.cos(angle), math.sin(angle), 0.0)),
            ),
        )
    units = create(
        "IfcUnitAssignment", [create("IfcSIUnit", None, "LENGTHUNIT", None, "METRE")]
    )
    context = create(
        "IfcGeometricRepresentationContext", None, "Model", 3, 1e-5, axes, None
    )
    project = create(
        "IfcProject", guid(), None, "Plane", None, None, None, None, [context], units
    )
    analysis = create(
        "IfcStructuralAnalysisModel",
        guid(),
        None,
        "Plane",
        None,
        None,
        "LOADING_3D",
        axes,
        None,
        None,
        placement,
    )
    create("IfcRelDeclares", guid(), None, None, None, project, [analysis])
    material = create("IfcMaterial", "Steel", None, None)
    create(
        "IfcMaterialProperties",
        "Pset_MaterialMechanical",
        None,
        [
            create(
                "IfcPropertySingleValue",
                "YoungModulus",
                None,
                create("IfcModulusOfElasticityMeasure", e),
                None,
            ),
            create(
                "IfcPropertySingleValue",
                "PoissonRatio",
                None,
                create("IfcPositiveRatioMeasure", nu),
                None,
            ),
        ]
        + (
            [
                create(
                    "IfcPropertySingleValue",
                    "ThermalExpansionCoefficient",
                    None,
                    create("IfcThermalExpansionCoefficientMeasure", expansion),
                    None,
                )
            ]
            if expansion is not None
            else []
        ),
        material,
    )
    if density is not None:
        create(
            "IfcMaterialProperties",
            "Pset_MaterialCommon",
            None,
            [
                create(
                    "IfcPropertySingleValue",
                    "MassDensity",
                    None,
                    create("IfcMassDensityMeasure", density),
                    None,
                )
            ],
            material,
        )
    profile = create("IfcRectangleProfileDef", "AREA", "Bar", None, side, depth or side)
    profile_set = create(
        "IfcMaterialProfileSet",
        None,
        None,
        [create("IfcMaterialProfile", "Bar", None, material, profile, None, None)],
        None,
    )

    def vertex(name):
        point = nodes[name]
        x, y, z = point if len(point) == 3 else (point[0], 0.0, point[1])
        return create(
            "IfcVertexPoint",
            create("IfcCartesianPoint", (float(x), float(y), float(z))),
        )

    def shape(kind, item):
        topology = create(
            "IfcTopologyRepresentation", context, "Reference", kind, [item]
        )
        return create("IfcProductDefinitionShape", None, None, [topology])

    def condition(flags):
        return create(
            "IfcBoundaryNodeCondition",
            None,
            *[create("IfcBoolean", bool(f)) for f in flags],
        )

    def condition_axes(name):
        if name not in (support_axes or {}):
            return None
        z_axis, x_axis = support_axes[name]
        return create(
            "IfcAxis2Placement3D",
            create("IfcCartesianPoint", (0.0, 0.0, 0.0)),
            create("IfcDirection", tuple(float(v) for v in z_axis)),
            create("IfcDirection", tuple(float(v) for v in x_axis)),
        )

    products = []
    joints = {}
    for name in nodes:
        flags = supports.get(name)
        joints[name] = create(
            "IfcStructuralPointConnection",
            guid(),
            None,
            name,
            None,
            None,
            placement,
            shape("Vertex", vertex(name)),
            condition(flags) if flags else None,
            condition_axes(name),
        )
        products.append(joints[name])
    bars = []
    bar_of = {}
    for a, b in members:
        bar = create(
            "IfcStructuralCurveMember",
            guid(),
            None,
            f"{a}{b}",
            None,
            None,
            placement,
            shape("Edge", create("IfcEdge", vertex(a), vertex(b))),
            "PIN_JOINED_MEMBER" if hinged else "RIGID_JOINED_MEMBER",
            create("IfcDirection", (0.0, 1.0, 0.0)),
        )
        for end in (a, b):
            create(
                "IfcRelConnectsStructuralMember",
                guid(),
                None,
                None,
                None,
                bar,
                joints[end],
                condition(release) if hinged else None,
                None,
                None,
                None,
            )
        bars.append(bar)
        bar_of[(a, b)] = bar
        products.append(bar)
    create("IfcRelAssociatesMaterial", guid(), None, None, None, bars, profile_set)
    create("IfcRelAssignsToGroup", guid(), None, None, None, products, None, analysis)
    case = create(
        "IfcStructuralLoadCase",
        guid(),
        None,
        "Load",
        None,
        None,
        "LOAD_CASE",
        "NOTDEFINED",
        "NOTDEFINED",
        None,
        None,
        None,
    )
    actions = []
    moments = dict(moments or {})
    local_loads = dict(local_loads or {})
    point_loads = {name: (0.0, 0.0) for name in moments}
    point_loads.update(loads)
    for name, (fx, fz) in point_loads.items():
        applied = name in loads
        action = create(
            "IfcStructuralPointAction",
            guid(),
            None,
            f"P{name}",
            None,
            None,
            placement,
            shape("Vertex", vertex(name)),
            create(
                "IfcStructuralLoadSingleForce",
                None,
                float(fx),
                float(load_y) if applied else 0.0,
                float(fz),
                *[float(m) for m in moments.get(name, (0.0, 0.0, 0.0))],
            ),
            "LOCAL_COORDS" if name in local_loads else "GLOBAL_COORDS",
            None,
        )
        create(
            "IfcRelConnectsStructuralActivity",
            guid(),
            None,
            None,
            None,
            bar_of[local_loads[name]] if local_loads.get(name) else joints[name],
            action,
        )
        actions.append(action)
    for ends, load in (line_loads or {}).items():
        distribution = load.get("distribution")
        forces = [
            create(
                (
                    "IfcStructuralLoadSingleForce"
                    if distribution == "DISCRETE"
                    else "IfcStructuralLoadLinearForce"
                ),
                None,
                float(fx),
                0.0,
                float(fz),
                *[float(m) for m in load.get("moment", (0.0, 0.0, 0.0))],
            )
            for fx, fz in load["values"]
        ]
        varies = len(forces) > 1 or distribution == "DISCRETE"
        locations = load.get("locations")
        action = create(
            (
                "IfcStructuralCurveAction"
                if varies or distribution
                else "IfcStructuralLinearAction"
            ),
            guid(),
            None,
            f"Q{ends[0]}{ends[1]}",
            None,
            None,
            placement if turn else None,
            None,
            (
                create(
                    "IfcStructuralLoadConfiguration",
                    None,
                    forces,
                    [[float(at)] for at in locations] if locations else None,
                )
                if varies
                else forces[0]
            ),
            "LOCAL_COORDS" if load.get("local") else "GLOBAL_COORDS",
            None,
            "PROJECTED_LENGTH" if load.get("projected") else "TRUE_LENGTH",
            distribution or ("LINEAR" if varies else "CONST"),
        )
        create(
            "IfcRelConnectsStructuralActivity",
            guid(),
            None,
            None,
            None,
            bar_of[ends],
            action,
        )
        actions.append(action)
    for name, values in (support_displacements or {}).items():
        action = create(
            "IfcStructuralPointAction",
            guid(),
            None,
            f"D{name}",
            None,
            None,
            None,
            None,
            create(
                "IfcStructuralLoadSingleDisplacement",
                None,
                *[float(v) for v in values],
            ),
            "GLOBAL_COORDS",
            None,
        )
        create(
            "IfcRelConnectsStructuralActivity",
            guid(),
            None,
            None,
            None,
            joints[name],
            action,
        )
        actions.append(action)
    for ends, (constant, across_y, across_z) in (temperatures or {}).items():
        action = create(
            "IfcStructuralCurveAction",
            guid(),
            None,
            f"T{ends[0]}{ends[1]}",
            None,
            None,
            None,
            None,
            create(
                "IfcStructuralLoadTemperature",
                None,
                float(constant),
                float(across_y),
                float(across_z),
            ),
            "LOCAL_COORDS",
            None,
            None,
            "CONST",
        )
        create(
            "IfcRelConnectsStructuralActivity",
            guid(),
            None,
            None,
            None,
            bar_of[ends],
            action,
        )
        actions.append(action)
    listed = {name for names in (cases or {}).values() for name in names}
    create(
        "IfcRelAssignsToGroup",
        guid(),
        None,
        None,
        None,
        [action for action in actions if action.Name not in listed],
        None,
        case,
    )
    loaded_by = [case]
    for name, names in (cases or {}).items():
        other = create(
            "IfcStructuralLoadCase",
            guid(),
            None,
            name,
            None,
            None,
            "LOAD_CASE",
            "NOTDEFINED",
            "NOTDEFINED",
            None,
            None,
            None,
        )
        create(
            "IfcRelAssignsToGroup",
            guid(),
            None,
            None,
            None,
            [action for action in actions if action.Name in names],
            None,
            other,
        )
        loaded_by.append(other)
    by_name = {group.Name: group for group in loaded_by}
    for name, factors in (combinations or {}).items():
        combination = create(
            "IfcStructuralLoadGroup",
            guid(),
            None,
            name,
            None,
            None,
            "LOAD_COMBINATION",
            "NOTDEFINED",
            "NOTDEFINED",
            None,
            None,
        )
        for case_name, factor in factors.items():
            create(
                "IfcRelAssignsToGroupByFactor",
                guid(),
                None,
                None,
                None,
                [by_name[case_name]],
                None,
                combination,
                factor,
            )
    analysis.LoadedBy = loaded_by
    model.write(path)
    return path


_CLAMPED_REACTION_INPUT = """*NODE
1,0,0,0
2,0,0,1
3,0,0,2
*ELEMENT, TYPE=B32R, ELSET=B
1,1,2,3
*NSET,NSET=S
1
*MATERIAL,NAME=M
*ELASTIC
2e11,0.3
*BEAM SECTION,ELSET=B,MATERIAL=M,SECTION=RECT
0.2,0.1
1,0,0
*BOUNDARY
1,1,6
*STEP
*STATIC
*CLOAD
3,1,100.
3,3,-1000.
*NODE PRINT,NSET=S,TOTALS=ONLY
RF
*END STEP
"""


def response_spectrum(
    path,
    name,
    points,
    direction="X",
    rule="CQC",
    damping=0.05,
    combinations=(),
    **properties,
):
    """Add an earthquake to an IFC file, in place: a load case with
    ``BBIM_ResponseSpectrum`` (``ifc/response_spectrum.py``).

    Args:
        path: The IFC file, rewritten.
        name: The Name of the new load case.
        points: ``[(period s, acceleration m/s²)]``.
        direction, rule, damping: Its settings; None leaves one out.
        combinations: ``{name of a load combination: factor}``, those of the
            file it is put in.
        **properties: Further properties, or others in place of these:
            ``{name: (IFC type, value)}``.

    Returns:
        The GlobalId of the load case.
    """
    ifcopenshell = _ifcopenshell()
    model = ifcopenshell.open(path)
    create = model.create_entity
    guid = ifcopenshell.guid.new
    case = create(
        "IfcStructuralLoadCase",
        GlobalId=guid(),
        Name=name,
        PredefinedType="LOAD_CASE",
        ActionType="EXTRAORDINARY_A",
        ActionSource="EARTHQUAKE_E",
    )
    table = create(
        "IfcPropertyTableValue",
        Name="Spectrum",
        DefiningValues=[create("IfcTimeMeasure", float(t)) for t, _ in points],
        DefinedValues=[create("IfcAccelerationMeasure", float(a)) for _, a in points],
        # In metres, whatever the length unit of the file is
        DefinedUnit=create(
            "IfcDerivedUnit",
            [
                create(
                    "IfcDerivedUnitElement",
                    create("IfcSIUnit", None, "LENGTHUNIT", None, "METRE"),
                    1,
                ),
                create(
                    "IfcDerivedUnitElement",
                    create("IfcSIUnit", None, "TIMEUNIT", None, "SECOND"),
                    -2,
                ),
            ],
            "ACCELERATIONUNIT",
        ),
    )
    values = {
        "Direction": direction and ("IfcLabel", direction),
        "CombinationRule": rule and ("IfcLabel", rule),
        "DampingRatio": damping and ("IfcRatioMeasure", damping),
        **properties,
    }
    singles = [
        create("IfcPropertySingleValue", key, None, create(*value), None)
        for key, value in values.items()
        if value
    ]
    create(
        "IfcRelDefinesByProperties",
        guid(),
        None,
        None,
        None,
        [case],
        create(
            "IfcPropertySet",
            guid(),
            None,
            "BBIM_ResponseSpectrum",
            None,
            [table, *singles],
        ),
    )
    for combination, factor in dict(combinations).items():
        (group,) = [
            g for g in model.by_type("IfcStructuralLoadGroup") if g.Name == combination
        ]
        create(
            "IfcRelAssignsToGroupByFactor",
            guid(),
            None,
            None,
            None,
            [case],
            None,
            group,
            float(factor),
        )
    model.write(path)
    return case.GlobalId


def second_order(path, load_group, sway=(0.0, 0.0), bows=(), buckling=None):
    """Have a load combination of an IFC file analysed to second order, with
    its imperfections (``ifc/second_order.py``), in place.

    Args:
        path: The IFC file, rewritten.
        load_group: The Name of the combination (a load case's is refused).
        sway: ``(SwayX, SwayY)``, written when not zero.
        bows: ``[(ratio, axis, member GlobalIds or None for every curve
            member)]``, each an ``IfcGroup`` with ``BBIM_Imperfection`` that
            the load group groups.
        buckling: ``(BucklingMode, BucklingAmplitude)``, the mode None to
            leave it out; written when given.

    Returns:
        *path*.
    """
    ifcopenshell = _ifcopenshell()
    model = ifcopenshell.open(path)
    create = model.create_entity
    guid = ifcopenshell.guid.new
    (target,) = [
        g for g in model.by_type("IfcStructuralLoadGroup") if g.Name == load_group
    ]

    def pset(entity, name, values):
        properties = [
            create("IfcPropertySingleValue", key, None, value, None)
            for key, value in values.items()
        ]
        create(
            "IfcRelDefinesByProperties",
            guid(),
            None,
            None,
            None,
            [entity],
            create("IfcPropertySet", guid(), None, name, None, properties),
        )

    pset(
        target,
        "BBIM_SecondOrder",
        {
            "Enabled": create("IfcBoolean", True),
            **{
                key: create("IfcRatioMeasure", float(value))
                for key, value in zip(("SwayX", "SwayY"), sway)
                if value
            },
            **(
                {}
                if buckling is None
                else {
                    "BucklingAmplitude": create("IfcLengthMeasure", float(buckling[1])),
                    **(
                        {}
                        if buckling[0] is None
                        else {"BucklingMode": create("IfcInteger", int(buckling[0]))}
                    ),
                }
            ),
        },
    )
    for ratio, axis, members in bows:
        items = [
            m
            for m in model.by_type("IfcStructuralCurveMember")
            if members is None or m.GlobalId in members
        ]
        group = create("IfcGroup", guid(), None, f"Bow {ratio:g}", None, None)
        create("IfcRelAssignsToGroup", guid(), None, None, None, items, None, group)
        pset(
            group,
            "BBIM_Imperfection",
            {
                "BowRatio": create("IfcRatioMeasure", float(ratio)),
                "BowAxis": create("IfcInteger", int(axis)),
            },
        )
        create("IfcRelAssignsToGroup", guid(), None, None, None, [group], None, target)
    model.write(path)
    return path


@functools.lru_cache(maxsize=None)
def solver_reports_clamped_reactions() -> bool:
    """Whether the installed CalculiX gets the reaction at a clamped end right.

    2.21 does not (1077 N for this 1000 N pull on a clamped bar that is also
    bent); 2.23 does. Tests of the solver's own reactions at such supports
    cannot pass on 2.21, and ``TestSolverReactionsAreChecked`` covers what
    the results say then.
    """
    with tempfile.TemporaryDirectory() as folder:
        with open(os.path.join(folder, "clamped.inp"), "w") as fh:
            fh.write(_CLAMPED_REACTION_INPUT)
        subprocess.run(
            ["ccx", "-i", "clamped"], cwd=folder, capture_output=True, check=False
        )
        with open(os.path.join(folder, "clamped.dat")) as fh:
            lines = [line.split() for line in fh if line.strip()]
    return abs(float(lines[-1][2]) - 1000.0) < 1.0


_LINUX_FRD_NUMBER = re.compile(r"[ -]\d\.\d{5}E[+-]\d\d(?!\d)")


def as_written_on_windows(frd_path: str) -> None:
    """Rewrite an FRD file as a Windows build of CalculiX writes it.

    Its C library prints ``%12.5E`` with three exponent digits, so a positive
    number fills its 12 columns with no space before it and a negative one
    takes 13: ``3.20000E+0000.00000E+000-1.17290E-001`` (a CalculiX 2.23
    from calculix/CalculiX-Windows, reported 2026-11-11).
    """

    def three_digits(match):
        text = match.group()
        sign = "-" if text[0] == "-" else ""
        return f"{sign}{text[1:-2]}0{text[-2:]}"

    with open(frd_path) as fh:
        text = fh.read()
    with open(frd_path, "w") as fh:
        fh.write(_LINUX_FRD_NUMBER.sub(three_digits, text))


# The edges of the panel of ``load_transfer_panel()``, by side
PANEL_EDGES = {
    "S": ((0, 0), (1, 0)),
    "E": ((1, 0), (1, 1)),
    "N": ((1, 1), (0, 1)),
    "W": ((0, 1), (0, 0)),
}


def load_transfer_panel(
    path,
    length=4.0,
    width=2.0,
    beams=("S", "N"),
    supports=None,
    bearing=None,
    idle=(),
    load=None,
    object_type="LOAD_TRANSFER",
    material=False,
    thickness=None,
    walls=(),
    wall_below=3.0,
    wall_above=0.0,
    panel_density=None,
    self_weight=False,
    steel_density=None,
):
    """Write a load-transfer surface on beams or walls along some of its edges.

    The surface is ``length`` along x by ``width`` along y at z = 0, an
    ``IfcStructuralSurfaceMember`` USERDEFINED with ``object_type``. Each side
    of ``PANEL_EDGES`` in ``beams`` has a steel beam along it (0.2 x 0.4,
    depth vertical) between point connections at its ends, shared at the
    corners, and a curve connection joined to the surface and to the beam.

    Args:
        path: Where to write the IFC4 file.
        beams: The sides with a beam.
        supports: ``{(x, y): (dx, dy, dz, drx, dry, drz)}``, the conditions of
            the point connections at those corners (in units of ``length`` and
            ``width``: (1, 0) is (length, 0)), True where held. When left out,
            each beam's ends are held in translation and in turning about the
            beam.
        bearing: ``{side: flags}``, an AppliedCondition (six booleans) on that
            side's curve connection; a side here with no beam has a curve
            connection joined to the surface alone with that condition.
        idle: Sides with a curve connection joined to the surface alone and
            no condition, which takes no load.
        load: ``{"force": (fx, fy, fz)}`` in N/m² over the surface, or
            ``{"bilinear": [((x, y), (fx, fy, fz))] * 3}`` at locations in the
            surface's axes (those of the global axes), or ``{"point": ((x, y),
            (fx, fy, fz))}`` in N, in one load case, ``Load``.
        material, thickness: Give the surface a material, a thickness.
        panel_density: Give the surface a material of its own, ``Cladding``,
            with this mass density in kg/m³ and nothing else.
        self_weight: The load case ``Load`` includes the self-weight
            (``SelfWeightCoefficients`` of (0, 0, -1)), with or without
            ``load``.
        steel_density: The mass density of the beams' steel, kg/m³; it has
            none when left out.
        walls: The sides with a concrete wall (0.2 m thick) under them, in
            the vertical plane through the side, from ``wall_below`` under it
            to ``wall_above`` over it, its foot held along a curve connection
            (all six), and the side's curve connection joined to the surface
            and the wall.
    """
    import ifcopenshell
    import ifcopenshell.guid

    model = ifcopenshell.file(schema="IFC4")
    create = model.create_entity
    guid = ifcopenshell.guid.new
    up = create("IfcDirection", (0.0, 0.0, 1.0))
    axes = create(
        "IfcAxis2Placement3D",
        create("IfcCartesianPoint", (0.0, 0.0, 0.0)),
        up,
        create("IfcDirection", (1.0, 0.0, 0.0)),
    )
    placement = create("IfcLocalPlacement", None, axes)
    units = create(
        "IfcUnitAssignment", [create("IfcSIUnit", None, "LENGTHUNIT", None, "METRE")]
    )
    context = create(
        "IfcGeometricRepresentationContext", None, "Model", 3, 1e-5, axes, None
    )
    project = create(
        "IfcProject", guid(), None, "Panel", None, None, None, None, [context], units
    )
    analysis = create(
        "IfcStructuralAnalysisModel",
        guid(),
        None,
        "Panel on beams",
        None,
        None,
        "NOTDEFINED",
        axes,
        None,
        None,
        placement,
    )
    create("IfcRelDeclares", guid(), None, None, None, project, [analysis])

    steel = create("IfcMaterial", "Steel", None, None)
    create(
        "IfcMaterialProperties",
        "Pset_MaterialMechanical",
        None,
        [
            create(
                "IfcPropertySingleValue",
                "YoungModulus",
                None,
                create("IfcModulusOfElasticityMeasure", 2.1e11),
                None,
            ),
            create(
                "IfcPropertySingleValue",
                "PoissonRatio",
                None,
                create("IfcPositiveRatioMeasure", 0.3),
                None,
            ),
        ],
        steel,
    )
    if steel_density is not None:
        create(
            "IfcMaterialProperties",
            "Pset_MaterialCommon",
            None,
            [
                create(
                    "IfcPropertySingleValue",
                    "MassDensity",
                    None,
                    create("IfcMassDensityMeasure", float(steel_density)),
                    None,
                )
            ],
            steel,
        )
    profile = create("IfcRectangleProfileDef", "AREA", "Beam", None, 0.2, 0.4)
    profile_set = create(
        "IfcMaterialProfileSet",
        None,
        None,
        [create("IfcMaterialProfile", "Beam", None, steel, profile, None, None)],
        None,
    )

    def at(corner):
        return (corner[0] * length, corner[1] * width)

    def vertex(x, y):
        return create("IfcVertexPoint", create("IfcCartesianPoint", (x, y, 0.0)))

    def shape(kind, item):
        topology = create(
            "IfcTopologyRepresentation", context, "Reference", kind, [item]
        )
        return create("IfcProductDefinitionShape", None, None, [topology])

    def connect(member, connection):
        create(
            "IfcRelConnectsStructuralMember",
            guid(),
            None,
            None,
            None,
            member,
            connection,
            None,
            None,
            None,
            None,
        )

    def boolean(flag):
        return create("IfcBoolean", bool(flag))

    corners = [vertex(*at(c)) for c in ((0, 0), (1, 0), (1, 1), (0, 1))]
    loop = create(
        "IfcEdgeLoop",
        [
            create(
                "IfcOrientedEdge",
                None,
                None,
                create("IfcEdge", corners[i], corners[(i + 1) % 4]),
                True,
            )
            for i in range(4)
        ],
    )
    face = create(
        "IfcFaceSurface",
        [create("IfcFaceBound", loop, True)],
        create("IfcPlane", axes),
        True,
    )
    panel = create(
        "IfcStructuralSurfaceMember",
        guid(),
        None,
        "Panel",
        None,
        object_type,
        placement,
        shape("Face", face),
        "USERDEFINED",
        thickness,
    )
    if material:
        create("IfcRelAssociatesMaterial", guid(), None, None, None, [panel], steel)
    if panel_density is not None:
        cladding = create("IfcMaterial", "Cladding", None, None)
        create(
            "IfcMaterialProperties",
            "Pset_MaterialCommon",
            None,
            [
                create(
                    "IfcPropertySingleValue",
                    "MassDensity",
                    None,
                    create("IfcMassDensityMeasure", float(panel_density)),
                    None,
                )
            ],
            cladding,
        )
        create("IfcRelAssociatesMaterial", guid(), None, None, None, [panel], cladding)

    products = [panel]
    points = {}

    def point(corner):
        if corner not in points:
            flags = (supports or {}).get(corner)
            condition = None
            if flags is not None:
                condition = create(
                    "IfcBoundaryNodeCondition", None, *[boolean(f) for f in flags]
                )
            points[corner] = create(
                "IfcStructuralPointConnection",
                guid(),
                None,
                f"Corner {corner}",
                None,
                None,
                placement,
                shape("Vertex", vertex(*at(corner))),
                condition,
                None,
            )
            products.append(points[corner])
        return points[corner]

    members = {}
    for side in beams:
        a, b = PANEL_EDGES[side]
        beam = create(
            "IfcStructuralCurveMember",
            guid(),
            None,
            f"Beam {side}",
            None,
            None,
            placement,
            shape("Edge", create("IfcEdge", vertex(*at(a)), vertex(*at(b)))),
            "RIGID_JOINED_MEMBER",
            up,
        )
        members[side] = beam
        products.append(beam)
        for corner in (a, b):
            connect(beam, point(corner))
    create(
        "IfcRelAssociatesMaterial",
        guid(),
        None,
        None,
        None,
        list(members.values()),
        profile_set,
    )
    if supports is None:
        # Each beam end held in translation and in turning about the beam
        for side, beam in members.items():
            a, b = PANEL_EDGES[side]
            along_x = a[1] == b[1]
            flags = (True, True, True, along_x, not along_x, False)
            for corner in (a, b):
                connection = points[corner]
                if connection.AppliedCondition is None:
                    connection.AppliedCondition = create(
                        "IfcBoundaryNodeCondition", None, *[boolean(f) for f in flags]
                    )
                else:
                    held = [
                        old.wrappedValue or new
                        for old, new in zip(
                            (
                                connection.AppliedCondition.TranslationalStiffnessX,
                                connection.AppliedCondition.TranslationalStiffnessY,
                                connection.AppliedCondition.TranslationalStiffnessZ,
                                connection.AppliedCondition.RotationalStiffnessX,
                                connection.AppliedCondition.RotationalStiffnessY,
                                connection.AppliedCondition.RotationalStiffnessZ,
                            ),
                            flags,
                        )
                    ]
                    connection.AppliedCondition = create(
                        "IfcBoundaryNodeCondition", None, *[boolean(f) for f in held]
                    )

    if walls:
        concrete = create("IfcMaterial", "Concrete", None, None)
        create(
            "IfcMaterialProperties",
            "Pset_MaterialMechanical",
            None,
            [
                create(
                    "IfcPropertySingleValue",
                    "YoungModulus",
                    None,
                    create("IfcModulusOfElasticityMeasure", 3.0e10),
                    None,
                ),
                create(
                    "IfcPropertySingleValue",
                    "PoissonRatio",
                    None,
                    create("IfcPositiveRatioMeasure", 0.2),
                    None,
                ),
            ],
            concrete,
        )

    def vertex3(x, y, z):
        return create("IfcVertexPoint", create("IfcCartesianPoint", (x, y, z)))

    for side in walls:
        a, b = (at(c) for c in PANEL_EDGES[side])
        top, foot = wall_above, -wall_below
        outline = [
            vertex3(*a, foot),
            vertex3(*b, foot),
            vertex3(*b, top),
            vertex3(*a, top),
        ]
        wall_loop = create(
            "IfcEdgeLoop",
            [
                create(
                    "IfcOrientedEdge",
                    None,
                    None,
                    create("IfcEdge", outline[i], outline[(i + 1) % 4]),
                    True,
                )
                for i in range(4)
            ],
        )
        span = math.dist(a, b)
        along = ((b[0] - a[0]) / span, (b[1] - a[1]) / span)
        wall_axes = create(
            "IfcAxis2Placement3D",
            create("IfcCartesianPoint", (*a, foot)),
            create("IfcDirection", (float(-along[1]), float(along[0]), 0.0)),
            create("IfcDirection", (float(along[0]), float(along[1]), 0.0)),
        )
        wall = create(
            "IfcStructuralSurfaceMember",
            guid(),
            None,
            f"Wall {side}",
            None,
            None,
            placement,
            shape(
                "Face",
                create(
                    "IfcFaceSurface",
                    [create("IfcFaceBound", wall_loop, True)],
                    create("IfcPlane", wall_axes),
                    True,
                ),
            ),
            "SHELL",
            0.2,
        )
        create("IfcRelAssociatesMaterial", guid(), None, None, None, [wall], concrete)
        members[side] = wall
        products.append(wall)
        base = create(
            "IfcStructuralCurveConnection",
            guid(),
            None,
            f"Base {side}",
            None,
            None,
            placement,
            shape("Edge", create("IfcEdge", vertex3(*a, foot), vertex3(*b, foot))),
            create("IfcBoundaryEdgeCondition", None, *[boolean(True)] * 6),
            up,
        )
        connect(wall, base)
        products.append(base)

    edges = {}
    for side in {*beams, *walls, *(bearing or {}), *idle}:
        a, b = PANEL_EDGES[side]
        condition = None
        if side in (bearing or {}):
            condition = create(
                "IfcBoundaryEdgeCondition",
                None,
                *[boolean(f) for f in bearing[side]],
            )
        edge = create(
            "IfcStructuralCurveConnection",
            guid(),
            None,
            f"Edge {side}",
            None,
            None,
            placement,
            shape("Edge", create("IfcEdge", vertex(*at(a)), vertex(*at(b)))),
            condition,
            up,
        )
        connect(panel, edge)
        if side in members:
            connect(members[side], edge)
        edges[side] = edge
        products.append(edge)

    create("IfcRelAssignsToGroup", guid(), None, None, None, products, None, analysis)

    if load or self_weight:
        case = create(
            "IfcStructuralLoadCase",
            guid(),
            None,
            "Load",
            None,
            None,
            "LOAD_CASE",
            "PERMANENT_G",
            "DEAD_LOAD_G",
            None,
            None,
            (0.0, 0.0, -1.0) if self_weight else None,
        )
        analysis.LoadedBy = [case]
    if load:
        if "point" in load:
            (x, y), force = load["point"]
            applied = create(
                "IfcStructuralLoadSingleForce", None, *force, None, None, None
            )
            action = create(
                "IfcStructuralPointAction",
                guid(),
                None,
                "Point",
                None,
                None,
                placement,
                shape("Vertex", vertex(x, y)),
                applied,
                "GLOBAL_COORDS",
                False,
            )
        elif "bilinear" in load:
            values = [
                create("IfcStructuralLoadPlanarForce", None, *force)
                for _, force in load["bilinear"]
            ]
            applied = create(
                "IfcStructuralLoadConfiguration",
                None,
                values,
                [list(map(float, place)) for place, _ in load["bilinear"]],
            )
            action = create(
                "IfcStructuralSurfaceAction",
                guid(),
                None,
                "Bilinear",
                None,
                None,
                placement,
                None,
                applied,
                "GLOBAL_COORDS",
                False,
                "TRUE_LENGTH",
                "BILINEAR",
            )
        else:
            applied = create("IfcStructuralLoadPlanarForce", None, *load["force"])
            action = create(
                "IfcStructuralPlanarAction",
                guid(),
                None,
                "Area",
                None,
                None,
                placement,
                None,
                applied,
                "GLOBAL_COORDS",
                False,
                "TRUE_LENGTH",
                "CONST",
            )
        create(
            "IfcRelConnectsStructuralActivity", guid(), None, None, None, panel, action
        )
        create("IfcRelAssignsToGroup", guid(), None, None, None, [action], None, case)

    model.write(str(path))
    return str(path)


def slab_off_the_ground(source, target, height=0.5):
    """Write slab_01 (or a file placed as it is) raised ``height`` metres.

    slab_01 lies at z = 0, which the wind CFD takes for the ground, and a
    surface on the ground is left out of the CFD (``W-WND-003``). Its items
    all share one placement, which is moved up.
    """
    import ifcopenshell

    model = ifcopenshell.open(str(source))
    placements = {item.ObjectPlacement for item in model.by_type("IfcStructuralItem")}
    (placement,) = placements
    old = placement.RelativePlacement
    location = [float(v) for v in old.Location.Coordinates]
    location[2] += height
    placement.RelativePlacement = model.create_entity(
        "IfcAxis2Placement3D",
        model.create_entity("IfcCartesianPoint", location),
        old.Axis,
        old.RefDirection,
    )
    model.write(str(target))
    return target
