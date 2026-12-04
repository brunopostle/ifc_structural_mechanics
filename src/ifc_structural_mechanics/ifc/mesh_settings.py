"""The mesh an analysis model asks for, in its property sets (45d).

IFC has no attribute or standard property set for the size of a finite element
mesh, so it is in a property set of Bonsai's, ``BBIM_Meshing``:

- On the ``IfcStructuralAnalysisModel``: ``MeshSize``, the size of the elements
  (a length measure, in the file's length unit), and ``ElementOrder``, 1 or 2.
- On an ``IfcGroup`` that the analysis model groups: ``MeshSize`` alone, a finer
  size at each structural member and connection the group groups, as
  ``--mesh-size-at`` gives one. An item in two such groups takes the smaller.

So the mesh is the analysis model's: a member in two models may be meshed finer
in one, and a load case that needs another mesh is another analysis model. A
property set on a member itself would hold in every model, and a list of
GlobalIds in a property would not follow the items it names, so neither is read.
A file with no analysis model has every item and load group of the file
analysed together (``W-IFC-010``), and so every group with ``BBIM_Meshing``.

What is given on the command line is used instead of what the file says, each
setting by itself (``analyze_ifc``).
"""

from typing import Any, Dict, List, Optional, Tuple

from ..utils.error_handling import ModelExtractionError
from ..utils.messages import warning

PSET = "BBIM_Meshing"
_LENGTH = ("IfcPositiveLengthMeasure", "IfcLengthMeasure")


def _properties(entity: Any) -> Dict[str, Any]:
    """The ``BBIM_Meshing`` properties of an entity, by name: the
    ``IfcPropertySingleValue`` themselves, for their measure type."""
    found: Dict[str, Any] = {}
    for rel in getattr(entity, "IsDefinedBy", None) or []:
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        pset = rel.RelatingPropertyDefinition
        if not pset.is_a("IfcPropertySet") or pset.Name != PSET:
            continue
        for prop in pset.HasProperties or []:
            found[prop.Name] = prop
    return found


def _named(entity: Any) -> str:
    name = getattr(entity, "Name", None)
    return f"{entity.is_a()} {entity.GlobalId}" + (f" ({name})" if name else "")


def _size(entity: Any, prop: Any, length_scale: float) -> float:
    """A ``MeshSize`` in metres.

    Raises:
        ModelExtractionError: ``E-IFC-009`` for one that is not a positive
            length.
    """
    value = getattr(prop, "NominalValue", None)
    if value is None or value.is_a() not in _LENGTH or not value.wrappedValue > 0:
        given = "no value" if value is None else f"{value.is_a()}({value.wrappedValue})"
        raise ModelExtractionError(
            f"{PSET}.MeshSize of {_named(entity)} is {given}; it must be a "
            "positive length (IfcPositiveLengthMeasure, in the file's length "
            "unit).",
            code="E-IFC-009",
            ifc_guids=[entity.GlobalId],
        )
    return float(value.wrappedValue) * length_scale


def _order(entity: Any, prop: Any) -> int:
    value = getattr(prop, "NominalValue", None)
    wrapped = getattr(value, "wrappedValue", None)
    if value is None or value.is_a() != "IfcInteger" or wrapped not in (1, 2):
        given = "no value" if value is None else f"{value.is_a()}({wrapped})"
        raise ModelExtractionError(
            f"{PSET}.ElementOrder of {_named(entity)} is {given}; it must be "
            "IfcInteger 1 (linear elements) or 2 (quadratic).",
            code="E-IFC-009",
            ifc_guids=[entity.GlobalId],
        )
    return int(wrapped)


def _meshing_groups(ifc: Any) -> List[Any]:
    """The file's groups with ``BBIM_Meshing``, other than analysis models."""
    return [
        group
        for group in ifc.by_type("IfcGroup")
        if not group.is_a("IfcStructuralAnalysisModel") and _properties(group)
    ]


def _grouped(group: Any) -> List[Any]:
    return [
        item
        for rel in getattr(group, "IsGroupedBy", None) or []
        for item in rel.RelatedObjects or []
    ]


def read_mesh_settings(
    ifc: Any, analysis_model: Optional[Any], length_scale: float
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """The mesh the analysis model asks for, and warnings.

    Args:
        ifc: The IFC file.
        analysis_model: The ``IfcStructuralAnalysisModel`` analysed, or None
            for a file with none.
        length_scale: Metres per unit of the file's length unit.

    Returns:
        ``{"mesh_size_m": float, "element_order": int, "local_mesh_sizes_m":
        {GlobalId: float}}`` with only what the file gives, and the warnings:
        ``W-MSH-004`` for groups with ``BBIM_Meshing`` that no analysis model
        groups.

    Raises:
        ModelExtractionError: ``E-IFC-009`` for a setting that is not of its
            kind, or that is not one of these.
    """
    settings: Dict[str, Any] = {}
    warnings: List[Dict[str, Any]] = []
    groups = _meshing_groups(ifc)

    if analysis_model is not None:
        props = _properties(analysis_model)
        unknown = sorted(set(props) - {"MeshSize", "ElementOrder"})
        if unknown:
            raise ModelExtractionError(
                f"{PSET} of {_named(analysis_model)} has "
                f"{', '.join(unknown)}, which is not a meshing setting: an "
                "analysis model takes MeshSize and ElementOrder.",
                code="E-IFC-009",
                ifc_guids=[analysis_model.GlobalId],
            )
        if "MeshSize" in props:
            settings["mesh_size_m"] = _size(
                analysis_model, props["MeshSize"], length_scale
            )
        if "ElementOrder" in props:
            settings["element_order"] = _order(analysis_model, props["ElementOrder"])
        mine = {item.GlobalId for item in _grouped(analysis_model)}
        in_models = {
            item.GlobalId
            for model in ifc.by_type("IfcStructuralAnalysisModel")
            for item in _grouped(model)
        }
        loose = [g for g in groups if g.GlobalId not in in_models]
        if loose:
            warnings.append(
                warning(
                    "W-MSH-004",
                    f"{len(loose)} group(s) with {PSET} are in no structural "
                    "analysis model, so their mesh sizes are not used: "
                    + ", ".join(_named(g) for g in loose[:3])
                    + (", ..." if len(loose) > 3 else "")
                    + ".",
                    ifc_guids=[g.GlobalId for g in loose],
                )
            )
        groups = [g for g in groups if g.GlobalId in mine]

    local: Dict[str, float] = {}
    for group in groups:
        props = _properties(group)
        if set(props) != {"MeshSize"}:
            raise ModelExtractionError(
                f"{PSET} of {_named(group)} has "
                f"{', '.join(sorted(props)) or 'no property'}; a group takes "
                "MeshSize alone, the size at the members and connections it "
                "groups. ElementOrder is the analysis model's: one mesh has one "
                "order.",
                code="E-IFC-009",
                ifc_guids=[group.GlobalId],
            )
        size = _size(group, props["MeshSize"], length_scale)
        items = _grouped(group)
        others = [
            item
            for item in items
            # Not entity_identifier.is_structural_member(), which takes
            # building elements too: they have no mesh
            if not item.is_a("IfcStructuralMember")
            and not item.is_a("IfcStructuralConnection")
        ]
        if others:
            raise ModelExtractionError(
                f"{_named(group)} has a {PSET}.MeshSize and groups "
                f"{len(others)} item(s) that are not structural members or "
                f"connections, which have no mesh: {_named(others[0])}"
                f"{', ...' if len(others) > 1 else ''}.",
                code="E-IFC-009",
                ifc_guids=[group.GlobalId] + [item.GlobalId for item in others],
            )
        if not items:
            raise ModelExtractionError(
                f"{_named(group)} has a {PSET}.MeshSize and groups no "
                "structural member or connection, so it would change nothing.",
                code="E-IFC-009",
                ifc_guids=[group.GlobalId],
            )
        for item in items:
            local[item.GlobalId] = min(size, local.get(item.GlobalId, size))
    if local:
        settings["local_mesh_sizes_m"] = local
    return settings, warnings
