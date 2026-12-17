"""Which analysis model of a file is analysed, and which loads are its (cw6).

A file may hold several ``IfcStructuralAnalysisModel``: Bonsai makes one per
analysis, and a user cannot split the file or reorder them. One is chosen by
its GlobalId or Name; with several and none chosen an analysis of one stops
and lists them, rather than analysing one of them by its place in the file.
As with load cases, the command line analyses each when none is chosen
(``api.structural_analysis.analyze_each_model()``), each into a directory of
its own.

The load groups of a model are those its ``LoadedBy`` lists, with what they
group. A load group no model lists (Bonsai often leaves ``LoadedBy`` empty) is
the model's when its loads act on the model's items, or on items of no
model, or, when it has no loads (a load case of self-weight alone), when the
model lists none. A load combination no model lists is the model's when all
its load cases are. A load of the model on an item outside it is an error:
it is never applied to something else, nor dropped.
"""

from typing import Any, Dict, List, Optional, Set

from ..utils.error_handling import ModelExtractionError

LOAD_GROUP = "IfcStructuralLoadGroup"


def choose_analysis_model(models: List[Any], wanted: Optional[str]) -> Any:
    """The analysis model to analyse.

    Args:
        models: The file's ``IfcStructuralAnalysisModel``, at least one.
        wanted: Its GlobalId or Name, or None.

    Raises:
        ModelExtractionError: ``E-IFC-008`` when ``wanted`` names none or
            several of them, or is None and the file has several.
    """
    listed = "; ".join(f"{m.Name or '(no name)'} ({m.GlobalId})" for m in models)
    if wanted is None:
        if len(models) == 1:
            return models[0]
        raise ModelExtractionError(
            f"The file has {len(models)} structural analysis models; choose "
            f"the one to analyse by its GlobalId or Name (--model), or analyse "
            f"each (analyze_each_model()): {listed}.",
            code="E-IFC-008",
            ifc_guids=[m.GlobalId for m in models],
        )
    found = [m for m in models if m.GlobalId == wanted]
    if not found:
        found = [m for m in models if m.Name == wanted]
    if len(found) == 1:
        return found[0]
    how = "several of" if found else "none of"
    raise ModelExtractionError(
        f"The analysis model {wanted!r} is {how} the file's structural "
        f"analysis models; give the GlobalId or the Name of one: {listed}.",
        code="E-IFC-008",
        ifc_guids=[m.GlobalId for m in found or models],
    )


def model_items(model: Any) -> Set[str]:
    """The GlobalIds of what an analysis model groups."""
    return {
        item.GlobalId
        for rel in getattr(model, "IsGroupedBy", None) or []
        for item in getattr(rel, "RelatedObjects", None) or []
    }


def items_in_no_model(ifc: Any, models: List[Any]) -> List[Any]:
    """The structural members and connections that no analysis model groups.

    An item of another model is that model's; one of no model is in none of
    the analyses, which may be a mistake (a member taken out while testing).
    """
    grouped = set().union(*(model_items(m) for m in models))
    return [
        entity
        for entity_type in ("IfcStructuralMember", "IfcStructuralConnection")
        for entity in ifc.by_type(entity_type)
        if entity.GlobalId not in grouped
    ]


def _children(group: Any) -> List[Any]:
    return [
        obj
        for rel in getattr(group, "IsGroupedBy", None) or []
        for obj in rel.RelatedObjects
    ]


def _closure(groups: List[Any]) -> Dict[str, Any]:
    """The load groups and every load group they group, by GlobalId."""
    found: Dict[str, Any] = {}
    pending = list(groups)
    while pending:
        group = pending.pop()
        if group.GlobalId in found:
            continue
        found[group.GlobalId] = group
        pending.extend(obj for obj in _children(group) if obj.is_a(LOAD_GROUP))
    return found


def _actions(group: Any) -> List[Any]:
    """The actions a load group holds, itself or through the groups it groups."""
    return [
        obj
        for inner in _closure([group]).values()
        for obj in _children(inner)
        if obj.is_a("IfcStructuralActivity")
    ]


def acted_on(action: Any) -> Optional[Any]:
    """The structural item an action acts on, or None."""
    for rel in getattr(action, "AssignedToStructuralItem", None) or []:
        return rel.RelatingElement
    return None


def model_load_groups(ifc: Any, chosen: Any, models: List[Any]) -> Optional[Set[str]]:
    """The GlobalIds of the load groups of the chosen model.

    None when the file has one model: every load group of the file is its.
    """
    if len(models) < 2:
        return None
    items = model_items(chosen)
    other_items = set().union(*(model_items(m) for m in models if m != chosen))
    listed = list(getattr(chosen, "LoadedBy", None) or [])
    claimed = set()
    for model in models:
        claimed.update(_closure(list(getattr(model, "LoadedBy", None) or [])))
    scope = set(_closure(listed))

    unclaimed = [g for g in ifc.by_type(LOAD_GROUP) if g.GlobalId not in claimed]
    combinations = []
    for group in unclaimed:
        if group.PredefinedType == "LOAD_COMBINATION":
            combinations.append(group)
            continue
        targets = [acted_on(action) for action in _actions(group)]
        ids = {t.GlobalId for t in targets if t is not None}
        if ids & items or (ids and not ids & other_items) or (not ids and not listed):
            scope.update(_closure([group]))
    for combination in combinations:
        inner = [
            g
            for g in _closure([combination]).values()
            if g is not combination and g.PredefinedType != "LOAD_GROUP"
        ]
        if inner and all(g.GlobalId in scope for g in inner):
            scope.update(_closure([combination]))
    return scope


def check_loads_on_model(ifc: Any, chosen: Any, scope: Optional[Set[str]]) -> None:
    """Refuse a load of the model on an item that is not in it.

    Raises:
        ModelExtractionError: ``E-LOD-011``, naming the load and the item.
    """
    items = model_items(chosen)
    groups = [
        g for g in ifc.by_type(LOAD_GROUP) if scope is None or g.GlobalId in scope
    ]
    outside = {}
    for group in groups:
        for action in _children(group):
            if not action.is_a("IfcStructuralActivity"):
                continue
            target = acted_on(action)
            if target is not None and target.GlobalId not in items:
                outside[action.GlobalId] = target
    if outside:
        first, target = next(iter(outside.items()))
        raise ModelExtractionError(
            f"{len(outside)} load(s) of analysis model {chosen.Name or ''} "
            f"({chosen.GlobalId}) act on structural items that are not in it, "
            f"and cannot be applied: the first is {first}, on "
            f"{target.is_a()} {target.GlobalId}. Put the item in the analysis "
            "model, or the load in a load case of the model it is in.",
            code="E-LOD-011",
            ifc_guids=sorted(set(outside) | {t.GlobalId for t in outside.values()}),
        )
