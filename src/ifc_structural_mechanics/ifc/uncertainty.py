"""What the file says it is unsure of: ``Pset_Uncertainty`` (94g.50).

IFC 4.3's ``Pset_Uncertainty`` (applicable to any ``IfcProduct``) says how
an element's shape and position were arrived at, ``UncertaintyBasis``
(MEASUREMENT, ASSESSMENT, ESTIMATE, ...), with a description and range
diameters. On the members, connections and loads of an analysis model it is
the author's way of saying that part of the scheme is reconstructed or
assumed, not surveyed. The analysis has no use for it; the report lists it,
so that the results resting on those items are read as such.

It is what the file states, so it is read from the file when it is wanted,
never copied into ``results.json`` (results carry what the analysis derived).
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

import ifcopenshell.util.element
import ifcopenshell.util.unit

from .analysis_models import _actions, acted_on, model_items

PSET = "Pset_Uncertainty"

# The range diameters of the pset, lengths, in the order the report lists them
LENGTHS = (
    "LinearUncertainty",
    "HorizontalUncertainty",
    "OrthogonalUncertainty",
    "VerticalUncertainty",
)


@dataclass
class StatedUncertainty:
    """``Pset_Uncertainty`` of one structural item or action.

    Attributes:
        ifc_guid: The entity's GlobalId.
        ifc_class: Its IFC class.
        kind: ``member``, ``connection`` or ``load``.
        name: Its Name, or None.
        basis: ``UncertaintyBasis``, or None when the pset has none.
        description: ``UncertaintyDescription``, or None.
        lengths_m: The range diameters the pset gives (``LinearUncertainty``
            and so on), in metres.
    """

    ifc_guid: str
    ifc_class: str
    kind: str
    name: Optional[str] = None
    basis: Optional[str] = None
    description: Optional[str] = None
    lengths_m: Dict[str, float] = field(default_factory=dict)


def _kind(entity: Any) -> str:
    if entity.is_a("IfcStructuralMember"):
        return "member"
    if entity.is_a("IfcStructuralConnection"):
        return "connection"
    return "load"


def _stated(entity: Any, length_scale: float) -> Optional[StatedUncertainty]:
    pset = ifcopenshell.util.element.get_pset(entity, PSET)
    if not pset:
        return None
    lengths = {
        key: float(pset[key]) * length_scale
        for key in LENGTHS
        if isinstance(pset.get(key), (int, float))
    }
    basis = pset.get("UncertaintyBasis")
    description = pset.get("UncertaintyDescription")
    return StatedUncertainty(
        ifc_guid=entity.GlobalId,
        ifc_class=entity.is_a(),
        kind=_kind(entity),
        name=entity.Name or None,
        basis=str(basis) if basis not in (None, "") else None,
        description=str(description) if description not in (None, "") else None,
        lengths_m=lengths,
    )


def _analysed_items(ifc: Any, model_guid: Optional[str]) -> List[Any]:
    """The structural items of the analysis model analysed, every one in the
    file when it names none of the file's analysis models."""
    items = [
        entity
        for entity_type in ("IfcStructuralMember", "IfcStructuralConnection")
        for entity in ifc.by_type(entity_type)
    ]
    for model in ifc.by_type("IfcStructuralAnalysisModel"):
        if model.GlobalId == model_guid:
            grouped = model_items(model)
            return [entity for entity in items if entity.GlobalId in grouped]
    return items


def _analysed_actions(
    ifc: Any, items: Set[str], load_group_guids: Optional[Iterable[str]]
) -> List[Any]:
    """The actions on the analysed items, of the load groups analysed when the
    results name them."""
    if load_group_guids is not None:
        wanted = set(load_group_guids)
        actions: Dict[int, Any] = {}
        for group in ifc.by_type("IfcStructuralLoadGroup"):
            if group.GlobalId in wanted:
                for action in _actions(group):
                    actions[action.id()] = action
        candidates: List[Any] = list(actions.values())
    else:
        candidates = list(ifc.by_type("IfcStructuralActivity"))
    found = []
    for action in candidates:
        target = acted_on(action)
        if target is not None and target.GlobalId in items:
            found.append(action)
    return found


def stated_uncertainty(
    ifc: Any,
    model_guid: Optional[str] = None,
    load_group_guids: Optional[Iterable[str]] = None,
) -> List[StatedUncertainty]:
    """``Pset_Uncertainty`` of what an analysis read, in file order:
    members, then connections, then loads.

    Args:
        ifc: The IFC file.
        model_guid: The GlobalId of the analysis model analysed
            (``results.json`` ``model.id``); every structural item in the
            file when it is None or names none of the file's models.
        load_group_guids: The GlobalIds of the load groups analysed
            (``load_case_ifc_guids``); the loads on the analysed items in any
            load group when None.

    Returns:
        One entry per member, connection or action that has the pset.
    """
    length_scale = ifcopenshell.util.unit.calculate_unit_scale(ifc)
    items = _analysed_items(ifc, model_guid)
    guids = {entity.GlobalId for entity in items}
    found = []
    for entity in items + _analysed_actions(ifc, guids, load_group_guids):
        stated = _stated(entity, length_scale)
        if stated is not None:
            found.append(stated)
    order = {"member": 0, "connection": 1, "load": 2}
    return sorted(found, key=lambda s: order[s.kind])
