"""Which load combinations are analysed to second order (cmk6).

IFC states the structure and its loads, not how they are analysed, so this is
in property sets of Bonsai's, as the mesh is (``mesh_settings.py``):

- ``BBIM_SecondOrder`` on a load combination (``IfcStructuralLoadGroup`` of
  type ``LOAD_COMBINATION``) with ``Enabled``
  (``IfcBoolean``) true has it analysed to second order, by itself, as one
  nonlinear run of its loads; false, to first order, its imperfections kept
  in the file but not used (a property set has at least one property, so
  ``Enabled`` says what an empty one would have). Not on a load case: a
  nonlinear result cannot be added to others, and a load case by itself is a
  combination of it alone (2026-12-26). ``SwayX`` and
  ``SwayY`` (``IfcRatioMeasure``, optional) incline the structure along global
  x and y: each node moves by the inclination times its height above the
  lowest support node. ``BucklingAmplitude`` (``IfcLengthMeasure``, not
  zero) moves the nodes by the shape of mode ``BucklingMode`` (``IfcInteger``
  1 to 10, 1 when not given) of a buckling analysis of the combination's
  loads, scaled so the node it moves most moves by the amplitude: the one
  imperfection of EN 1993-1-1 5.3.2(11) that stands for sway and bows. Its
  sign turns the mode, whose own sign is CalculiX's.
- An ``IfcGroup`` that such a load group groups (``IfcRelAssignsToGroup``,
  as a combination groups its load cases), with ``BBIM_Imperfection``, bows
  the structural curve members it groups: ``BowRatio`` (``IfcRatioMeasure``,
  not zero), the bow at mid-length over the length, signed, and ``BowAxis``
  (``IfcInteger`` 1 or 2), the section axis it is along.

A property cannot refer to a member (``IfcPropertyReferenceValue`` takes no
product), and a list of GlobalIds would not follow the members it names, so
the bowed members are grouped. Several imperfection cases are several load
groups, each grouping its own imperfection groups (Bruno, 2026-12-26).
"""

from typing import Any, Dict, List, Optional

from ..domain.second_order import MemberBow, SecondOrder
from ..utils.error_handling import ModelExtractionError

PSET = "BBIM_SecondOrder"
IMPERFECTION_PSET = "BBIM_Imperfection"
_RATIO = ("IfcRatioMeasure", "IfcNormalisedRatioMeasure", "IfcPositiveRatioMeasure")
_LENGTH = ("IfcLengthMeasure", "IfcPositiveLengthMeasure")
#: The modes a ``*BUCKLE`` step asks for (``_write_buckling_step``)
BUCKLING_MODES = 10
_SETTINGS = ("Enabled", "SwayX", "SwayY", "BucklingMode", "BucklingAmplitude")


def _properties(entity: Any, name: str) -> Optional[Dict[str, Any]]:
    """The properties of the property set ``name`` of an entity, by name, or
    None when it has no such property set."""
    found: Optional[Dict[str, Any]] = None
    for rel in getattr(entity, "IsDefinedBy", None) or []:
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        pset = rel.RelatingPropertyDefinition
        if not pset.is_a("IfcPropertySet") or pset.Name != name:
            continue
        found = found if found is not None else {}
        for prop in pset.HasProperties or []:
            found[prop.Name] = prop
    return found


def _named(entity: Any) -> str:
    name = getattr(entity, "Name", None)
    return f"{entity.is_a()} {entity.GlobalId}" + (f" ({name})" if name else "")


def _refuse(message: str, *entities: Any) -> ModelExtractionError:
    return ModelExtractionError(
        message,
        code="E-IFC-011",
        ifc_guids=[e.GlobalId for e in entities],
    )


def _ratio(entity: Any, pset: str, prop: Any, zero: bool = True) -> float:
    value = getattr(prop, "NominalValue", None)
    if (
        value is None
        or value.is_a() not in _RATIO
        or (not zero and value.wrappedValue == 0)
    ):
        given = "no value" if value is None else f"{value.is_a()}({value.wrappedValue})"
        raise _refuse(
            f"{pset}.{prop.Name} of {_named(entity)} is {given}; it must be "
            f"a ratio (IfcRatioMeasure){'' if zero else ' other than 0'}.",
            entity,
        )
    return float(value.wrappedValue)


def _grouped(group: Any) -> List[Any]:
    return [
        item
        for rel in getattr(group, "IsGroupedBy", None) or []
        for item in rel.RelatedObjects or []
    ]


def is_imperfection_group(entity: Any) -> bool:
    """Whether an entity grouped by a load group is a group of imperfections,
    and not a load case or a load group of the load combination."""
    return (
        entity.is_a("IfcGroup")
        and not entity.is_a("IfcStructuralLoadGroup")
        and not entity.is_a("IfcStructuralAnalysisModel")
        and _properties(entity, IMPERFECTION_PSET) is not None
    )


def _bow(group: Any, members: Dict[str, Any]) -> MemberBow:
    props = _properties(group, IMPERFECTION_PSET) or {}
    unknown = sorted(set(props) - {"BowRatio", "BowAxis"})
    if unknown or "BowRatio" not in props or "BowAxis" not in props:
        raise _refuse(
            f"{IMPERFECTION_PSET} of {_named(group)} has "
            f"{', '.join(sorted(props)) or 'no property'}; it takes BowRatio "
            "and BowAxis, the bow of the curve members the group groups.",
            group,
        )
    ratio = _ratio(group, IMPERFECTION_PSET, props["BowRatio"], zero=False)
    value = getattr(props["BowAxis"], "NominalValue", None)
    axis = getattr(value, "wrappedValue", None)
    if value is None or value.is_a() != "IfcInteger" or axis not in (1, 2):
        given = "no value" if value is None else f"{value.is_a()}({axis})"
        raise _refuse(
            f"{IMPERFECTION_PSET}.BowAxis of {_named(group)} is {given}; it "
            "must be IfcInteger 1 or 2, the section axis the bow is along "
            "(section_axes in results.json).",
            group,
        )
    items = _grouped(group)
    others = [
        item
        for item in items
        if not item.is_a("IfcStructuralCurveMember") or item.GlobalId not in members
    ]
    if others or not items:
        raise _refuse(
            f"{_named(group)} has a {IMPERFECTION_PSET} and groups "
            + (
                f"{len(others)} item(s) that are not curve members of the "
                f"analysis: {_named(others[0])}{', ...' if len(others) > 1 else ''}."
                if others
                else "no curve member, so it would bow nothing."
            ),
            group,
            *others,
        )
    return MemberBow(
        group=group.GlobalId,
        ratio=ratio,
        axis=int(axis),
        members=[members[item.GlobalId].id for item in items],
    )


def _buckling(entity: Any, props: Dict[str, Any], length_scale: float) -> tuple:
    """``(BucklingMode, BucklingAmplitude in m)``; ``(1, 0.0)`` for none."""
    if "BucklingAmplitude" not in props:
        if "BucklingMode" in props:
            raise _refuse(
                f"{PSET} of {_named(entity)} has BucklingMode and no "
                "BucklingAmplitude, which says how far the mode moves the "
                "structure.",
                entity,
            )
        return 1, 0.0
    value = getattr(props["BucklingAmplitude"], "NominalValue", None)
    if value is None or value.is_a() not in _LENGTH or value.wrappedValue == 0:
        given = "no value" if value is None else f"{value.is_a()}({value.wrappedValue})"
        raise _refuse(
            f"{PSET}.BucklingAmplitude of {_named(entity)} is {given}; it must "
            "be a length other than 0 (IfcLengthMeasure, in the file's length "
            "unit).",
            entity,
        )
    amplitude = float(value.wrappedValue) * length_scale
    mode = 1
    if "BucklingMode" in props:
        value = getattr(props["BucklingMode"], "NominalValue", None)
        mode = getattr(value, "wrappedValue", None)
        if (
            value is None
            or value.is_a() != "IfcInteger"
            or not 1 <= mode <= BUCKLING_MODES
        ):
            given = "no value" if value is None else f"{value.is_a()}({mode})"
            raise _refuse(
                f"{PSET}.BucklingMode of {_named(entity)} is {given}; it must "
                f"be IfcInteger 1 to {BUCKLING_MODES}, the mode of a buckling "
                "analysis of its loads.",
                entity,
            )
    return int(mode), amplitude


def read_second_order(ifc: Any, model: Any, length_scale: float = 1.0) -> None:
    """Give each load combination of ``model`` that is analysed to second
    order its ``second_order`` (``SecondOrder``).

    Args:
        ifc: The IFC file.
        model: The ``StructuralModel`` read from it.
        length_scale: Metres per unit of the file's length unit.

    Raises:
        ModelExtractionError: ``E-IFC-011`` for settings that are not of
            their kind, an imperfection on a load group not analysed to
            second order, or a property set on something it is not for.
    """
    groups = {group.id: group for group in model.load_combinations}
    members = {
        getattr(m, "ifc_guid", None) or m.id: m
        for m in model.members
        if getattr(m, "entity_type", None) == "curve"
    }
    for entity in ifc.by_type("IfcGroup"):
        props = _properties(entity, PSET)
        if props is None:
            continue
        combination = (
            entity.is_a("IfcStructuralLoadGroup")
            and not entity.is_a("IfcStructuralLoadCase")
            and entity.PredefinedType == "LOAD_COMBINATION"
        )
        if not combination:
            raise _refuse(
                f"{_named(entity)} has {PSET}, which is for a load combination"
                + (
                    ": a load case analysed to second order is a combination "
                    "of it alone, with a factor of 1."
                    if entity.is_a("IfcStructuralLoadCase")
                    else "."
                ),
                entity,
            )
        group = groups.get(entity.GlobalId)
        if group is None:
            # Another analysis model's, or one with no loads (reported as such)
            continue
        unknown = sorted(set(props) - set(_SETTINGS))
        if unknown:
            raise _refuse(
                f"{PSET} of {_named(entity)} has {', '.join(unknown)}, which "
                "is not a second-order setting: it takes "
                + ", ".join(_SETTINGS[:-1])
                + f" and {_SETTINGS[-1]}.",
                entity,
            )
        value = getattr(props.get("Enabled"), "NominalValue", None)
        if value is None or value.is_a() != "IfcBoolean":
            given = "missing" if value is None else f"{value.is_a()}"
            raise _refuse(
                f"{PSET}.Enabled of {_named(entity)} is {given}; it must be "
                "IfcBoolean, true to analyse it to second order.",
                entity,
            )
        if not value.wrappedValue:
            continue
        sway = tuple(
            _ratio(entity, PSET, props[name]) if name in props else 0.0
            for name in ("SwayX", "SwayY")
        )
        mode, amplitude = _buckling(entity, props, length_scale)
        bows = [_bow(g, members) for g in _grouped(entity) if is_imperfection_group(g)]
        group.second_order = SecondOrder(  # type: ignore
            sway=sway, bows=bows, buckling_mode=mode, buckling_amplitude=amplitude
        )

    for entity in ifc.by_type("IfcGroup"):
        if not is_imperfection_group(entity):
            continue
        holders = [
            rel.RelatingGroup
            for rel in getattr(entity, "HasAssignments", None) or []
            if rel.is_a("IfcRelAssignsToGroup")
        ]
        mine = [h for h in holders if h.GlobalId in groups]
        loose = [h for h in mine if _properties(h, PSET) is None]
        if loose or not holders:
            raise _refuse(
                f"{_named(entity)} has {IMPERFECTION_PSET}, and "
                + (
                    f"{_named(loose[0])}, which groups it, is not analysed to "
                    f"second order ({PSET}): imperfections are applied in a "
                    "second-order analysis only."
                    if loose
                    else "no load combination groups it, so it would " "change nothing."
                ),
                entity,
                *loose,
            )
