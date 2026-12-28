"""
Loads extractor for IFC4 structural analysis models - CLEANED VERSION.

This module contains the LoadsExtractor class which is responsible for
extracting structural loads, load groups, and load combinations from IFC files
and converting them into domain model objects with proper unit conversion.
"""

import logging
import uuid
from typing import Any, Dict, List, Optional, Tuple, Union

import ifcopenshell
import numpy as np

from ..domain.load import (
    HALF_WAVE_MEANS,
    HALF_WAVES,
    AreaLoad,
    LineLoad,
    Load,
    LoadCombination,
    LoadGroup,
    PointLoad,
    SupportDisplacement,
    TemperatureLoad,
)
from ..utils.error_handling import ModelExtractionError
from ..utils.messages import warning
from .entity_identifier import (
    find_member_endpoints,
    get_item_transformation,
    get_representation,
    get_transformation,
    transform_vectors,
)
from .reading import open_ifc
from .second_order import is_imperfection_group


def _analysis_models(item) -> list:
    """The analysis models a structural item or load group is part of.

    As ``ifcopenshell.util.structural.get_analysis_models`` (0io), and a
    load case that no model is loaded by directly is in the models of the
    combinations it is in: ``beam_01``'s models list only the combinations.
    """
    if item.is_a("IfcStructuralLoadGroup"):
        models = list(getattr(item, "LoadGroupFor", None) or [])
        if not models:
            for group in _load_groups_of(item):
                if group.PredefinedType == "LOAD_COMBINATION":
                    models += list(getattr(group, "LoadGroupFor", None) or [])
        return list(dict.fromkeys(models))
    return [
        rel.RelatingGroup
        for rel in getattr(item, "HasAssignments", None) or []
        if rel.is_a("IfcRelAssignsToGroup")
        and rel.RelatingGroup.is_a("IfcStructuralAnalysisModel")
    ]


def _load_groups_of(entity) -> list:
    """The load groups an activity or load group is grouped into."""
    return [
        rel.RelatingGroup
        for rel in getattr(entity, "HasAssignments", None) or []
        if rel.is_a("IfcRelAssignsToGroup")
        and rel.RelatingGroup.is_a("IfcStructuralLoadGroup")
    ]


#: The types of a load group that stands, in a combination, for the load
#: cases it groups, its Coefficient their factor: IFC2X3's
#: LOAD_COMBINATION_GROUP, and LOAD_GROUP, which RFEM writes for it in IFC4
#: (where it groups actions, IfcRelAssignsToGroupByFactor giving factors)
FACTOR_GROUP_TYPES = ("LOAD_COMBINATION_GROUP", "LOAD_GROUP")


def is_load_case(group) -> bool:
    """Whether a load group is a load case.

    An ``IfcStructuralLoadCase``, or an ``IfcStructuralLoadGroup`` whose
    PredefinedType is LOAD_CASE: IFC4 allows both, and RFEM and IFC2X3 files
    have only the second. ``ifcopenshell.util.structural`` goes by the
    PredefinedType alone.
    """
    if group.is_a("IfcStructuralLoadCombination"):
        return False
    return group.is_a("IfcStructuralLoadCase") or group.PredefinedType == "LOAD_CASE"


def is_load_case_entity(entity) -> bool:
    """Whether an entity is a load case (``is_load_case()``) at all."""
    return entity.is_a("IfcStructuralLoadGroup") and is_load_case(entity)


def _activity_load_cases(activity) -> list:
    """The load cases an activity is in, directly or through load groups.

    As ``ifcopenshell.util.structural.get_activity_load_cases`` (0io).
    """
    cases: Dict[Any, None] = {}
    groups, seen = _load_groups_of(activity), set()
    while groups:
        group = groups.pop(0)
        if group in seen:
            continue
        seen.add(group)
        if is_load_case(group):
            cases[group] = None
        elif group.PredefinedType == "LOAD_GROUP":
            groups.extend(_load_groups_of(group))
    return list(cases)


def global_axes_placement(activity):
    """The placement whose axes an activity's GLOBAL_COORDS values are in.

    IFC calls the coordinate system of an analysis model "global": values in
    GLOBAL_COORDS are in the axes of the model's ``SharedPlacement``, which
    need not be the project's (RFEM writes Z down). This is the
    SharedPlacement of the analysis model of the activity's item, or of its
    load cases, else the activity's own ObjectPlacement, else None for the
    project's axes. The rule of ``ifcopenshell.util.structural.get_global_axes``
    (0io).
    """
    models = []
    for rel in getattr(activity, "AssignedToStructuralItem", None) or []:
        models += _analysis_models(rel.RelatingElement)
        break
    for case in _activity_load_cases(activity):
        models += _analysis_models(case)
    return _shared_placement(models) or getattr(activity, "ObjectPlacement", None)


def _shared_placement(models):
    """The first SharedPlacement of the analysis models, or None."""
    for model in models:
        # IFC2X3's analysis models have no SharedPlacement
        if getattr(model, "SharedPlacement", None):
            return model.SharedPlacement
    return None


class LoadsExtractor:
    """
    Extracts loads, load groups, and load combinations from IFC4 models.

    This class provides methods to extract structural loads from
    IFC files and convert them to domain model objects.
    """

    # IFC4 entity types for structural loads
    POINT_LOAD_TYPE = "IfcStructuralPointAction"
    LINE_LOAD_TYPE = "IfcStructuralLinearAction"
    CURVE_LOAD_TYPE = "IfcStructuralCurveAction"
    AREA_LOAD_TYPE = "IfcStructuralPlanarAction"
    LOAD_GROUP_TYPE = "IfcStructuralLoadGroup"

    def __init__(
        self,
        ifc_file: Union[str, ifcopenshell.file],
        unit_scales: Optional[Dict[str, float]] = None,
    ):
        """
        Initialize a LoadsExtractor.

        Args:
            ifc_file: Path to an IFC file or an ifcopenshell.file object
            unit_scales: Dictionary of unit scale factors for different unit types

        Raises:
            ValueError: If ifc_file is invalid
            FileNotFoundError: If the IFC file does not exist
        """
        self.logger = logging.getLogger(__name__)

        # Handle different input types
        if isinstance(ifc_file, str):
            try:
                self.ifc = open_ifc(ifc_file)
                self.logger.info(f"Opened IFC file: {ifc_file}")
            except ModelExtractionError:
                raise
            except Exception as e:
                self.logger.error(f"Failed to open IFC file: {e}")
                raise FileNotFoundError(f"Could not open IFC file: {ifc_file}")
        elif hasattr(ifc_file, "by_type") and callable(ifc_file.by_type):
            # This is likely an ifcopenshell.file object or a valid mock
            self.ifc = ifc_file
            self.logger.info("Using provided ifcopenshell.file object")
        else:
            self.logger.error("Invalid IFC file parameter provided")
            raise ModelExtractionError(
                "ifc_file must be a file path or an ifcopenshell.file object",
                code="E-GEN-001",
            )

        # Store unit scales - only keep the ones actually used
        self.unit_scales = unit_scales or {}
        # The GlobalIds of the load groups of the analysis model analysed;
        # None for every load group of the file (``analysis_models.py``)
        self.load_group_scope: Optional[set] = None
        # When a list, extract_load_groups() adds to it the error of each
        # load that cannot be analysed and goes on (Extractor, 94g.45)
        self.errors: Optional[List[ModelExtractionError]] = None
        self.length_scale = self.unit_scales.get("LENGTHUNIT", 1.0)
        self.force_scale = self.unit_scales.get("FORCEUNIT", 1.0)
        self.angle_scale = self.unit_scales.get("PLANEANGLEUNIT", 1.0)
        # As the file declares them, else made of its force and length units
        self.linear_force_scale = self.unit_scales.get(
            "LINEARFORCEUNIT", self.force_scale / self.length_scale
        )
        self.planar_force_scale = self.unit_scales.get(
            "PLANARFORCEUNIT", self.force_scale / self.length_scale**2
        )
        self.torque_scale = self.unit_scales.get(
            "TORQUEUNIT", self.force_scale * self.length_scale
        )
        self.linear_moment_scale = self.unit_scales.get(
            "LINEARMOMENTUNIT", self.force_scale
        )
        # Kelvin per unit of the file: a difference of temperature
        self.temperature_scale = self.unit_scales.get(
            "THERMODYNAMICTEMPERATUREUNIT", 1.0
        )

        # Cache for already extracted loads to avoid duplications

        # What the analysis will not do exactly as the file says; the
        # Extractor passes these on to the results
        # Warnings for the results (``utils.messages.warning``)
        self.warnings: List[Dict[str, Any]] = []
        # Derived units that depend on the length unit and that the file does
        # not declare, with the GlobalIds of the actions read in them (94g.32)
        self.undeclared_units: Dict[str, List[str]] = {}

    def _note_undeclared_unit(self, unit_type: str, ifc_load, values) -> None:
        """Note an action whose values are in a unit the file does not declare.

        Such a unit is made of the length and force units (94g.25), which is an
        interpretation; ``Extractor`` warns about it when lengths are not in
        metres (``W-IFC-005``).
        """
        if unit_type in self.unit_scales or not any(values):
            return
        found = self.undeclared_units.setdefault(unit_type, [])
        if ifc_load.GlobalId not in found:
            found.append(ifc_load.GlobalId)

    def _entities_of_type(self, entity_type: str) -> list:
        """Entities of a type, or none where the file's schema has no such type.

        IFC2X3 has no ``IfcStructuralLoadCase`` or ``IfcStructuralCurveAction``;
        asking for them raises ``RuntimeError``, and there is nothing to read.
        Load groups are those of ``load_group_scope``, when it is set.
        """
        try:
            entities = list(self.ifc.by_type(entity_type))
        except RuntimeError:
            self.logger.debug(f"The schema of this file has no {entity_type}")
            return []
        if self.load_group_scope is not None and entity_type == self.LOAD_GROUP_TYPE:
            entities = [e for e in entities if e.GlobalId in self.load_group_scope]
        return entities

    def _load_case_entities(self) -> list:
        """The load cases of the file, of either kind (``is_load_case()``)."""
        return [
            group
            for group in self._entities_of_type(self.LOAD_GROUP_TYPE)
            if is_load_case(group)
        ]

    def extract_load_groups(self) -> List[LoadGroup]:
        """
        Extract all load groups from the IFC file.

        Returns:
            List of extracted load groups as domain objects
        """
        self.logger.info("Extracting load groups")

        # Collect all load group entities (both regular load groups and load cases)
        load_group_entities = []
        load_case_entities = []

        # Find all load groups (excluding combinations and load cases).
        # PredefinedType can be LOAD_GROUP, GRAVITY, VARIABLE_Q,
        # PRESTRESS_LOAD, etc.: all are valid load-bearing groups.
        for group_entity in self._entities_of_type(self.LOAD_GROUP_TYPE):
            if not group_entity.is_a(
                "IfcStructuralLoadCombination"
            ) and not is_load_case(group_entity):
                load_group_entities.append(group_entity)
        self.logger.info(f"Found {len(load_group_entities)} load groups")

        load_case_entities = self._load_case_entities()
        self.logger.info(f"Found {len(load_case_entities)} load cases")

        # Create domain objects for each load group and load case
        all_groups = {}  # Map from GlobalId to LoadGroup

        # First create all simple load groups
        for group_entity in load_group_entities:
            group_id = group_entity.GlobalId
            group_name = getattr(group_entity, "Name", f"Group-{group_id[:8]}")
            group_description = getattr(group_entity, "Description", None)

            # Create the domain load group
            load_group = LoadGroup(
                id=group_id, name=group_name, description=group_description
            )
            all_groups[group_id] = load_group

        # Then create all load cases
        for case_entity in load_case_entities:
            case_id = case_entity.GlobalId
            case_name = getattr(case_entity, "Name", f"Case-{case_id[:8]}")
            case_description = getattr(case_entity, "Description", None)

            # Create the domain load case (which is also a LoadGroup)
            load_case = LoadGroup(
                id=case_id,
                name=case_name,
                description=case_description,
                is_load_case=True,
            )
            # The factor of all its loads and load results (r37)
            if case_entity.Coefficient is not None:
                load_case.coefficient = float(case_entity.Coefficient)
            # Only an IfcStructuralLoadCase has them
            coefficients = getattr(case_entity, "SelfWeightCoefficients", None)
            if coefficients is not None:
                # In the "global" axes, the analysis model's SharedPlacement
                load_case.self_weight_coefficients = [
                    float(c)
                    for c in transform_vectors(
                        [[float(c) for c in coefficients]],
                        get_transformation(
                            _shared_placement(_analysis_models(case_entity))
                        ),
                        include_translation=False,
                    )[0]
                ]
            all_groups[case_id] = load_case

        # Process direct assignments of loads to regular load groups
        for group_entity in load_group_entities:
            group_id = group_entity.GlobalId
            load_group = all_groups[group_id]
            self._refuse_factored_group_of_actions(group_entity)

            # Look for directly assigned loads via IfcRelAssignsToGroup
            for rel in self.ifc.by_type("IfcRelAssignsToGroup"):
                if (
                    hasattr(rel, "RelatingGroup")
                    and hasattr(rel.RelatingGroup, "GlobalId")
                    and rel.RelatingGroup.GlobalId == group_id
                ):
                    # Add each related load if it's a structural action
                    for obj in rel.RelatedObjects:
                        if (
                            hasattr(obj, "GlobalId")
                            and hasattr(obj, "is_a")
                            and callable(obj.is_a)
                            # Any action: point, curve/linear, surface/planar
                            and obj.is_a("IfcStructuralAction")
                        ):
                            for load in self._loads_or_error(obj):
                                load_group.add_load(load)

        # Process load cases - they can have both direct loads and references to load groups
        for case_entity in load_case_entities:
            case_id = case_entity.GlobalId
            load_case = all_groups[case_id]

            # Process direct assignments via IfcRelAssignsToGroup
            for rel in self.ifc.by_type("IfcRelAssignsToGroup"):
                if (
                    hasattr(rel, "RelatingGroup")
                    and hasattr(rel.RelatingGroup, "GlobalId")
                    and rel.RelatingGroup.GlobalId == case_id
                ):
                    for obj in rel.RelatedObjects:
                        if hasattr(obj, "GlobalId"):
                            # Check for directly assigned loads
                            if (
                                hasattr(obj, "is_a")
                                and callable(obj.is_a)
                                # Any action: point, curve/linear,
                                # surface/planar. Listing subtypes here once
                                # dropped IfcStructuralCurveAction, so loads
                                # assigned straight to a load case lost its name.
                                and obj.is_a("IfcStructuralAction")
                            ):
                                for load in self._loads_or_error(obj):
                                    load_case.add_load(load)

                            # Check for referenced load groups (any PredefinedType)
                            elif (
                                hasattr(obj, "is_a")
                                and callable(obj.is_a)
                                and obj.is_a("IfcStructuralLoadGroup")
                                and not obj.is_a("IfcStructuralLoadCombination")
                                and obj.GlobalId in all_groups
                            ):
                                # Get all loads from the referenced group
                                referenced_group = all_groups[obj.GlobalId]
                                for load in referenced_group.actions:
                                    load_case.add_load(load)

        # Return all populated groups
        return list(all_groups.values())

    def _refuse_factored_group_of_actions(self, group) -> None:
        """Refuse a load group of loads with a Coefficient other than 1.

        Its Coefficient is the factor of the loads in it, and a load case
        that includes the group has them among its own, where they cannot be
        given a factor apart. A load group of load cases in a combination
        (RFEM's terms) is read by ``extract_load_combinations()``; one that
        groups load cases and loads is reported there (``W-LOD-005``).

        Raises:
            ModelExtractionError: ``E-LOD-010``.
        """
        coefficient = group.Coefficient
        if coefficient is None or float(coefficient) == 1.0:
            return
        grouped = [
            obj
            for rel in getattr(group, "IsGroupedBy", None) or []
            for obj in rel.RelatedObjects
        ]
        actions = [obj for obj in grouped if obj.is_a("IfcStructuralAction")]
        # One that groups load cases as well is a term of a combination that
        # cannot be formed, and W-LOD-005 says so
        if actions and not any(is_load_case_entity(obj) for obj in grouped):
            raise ModelExtractionError(
                f"Load group {group.Name or ''} ({group.GlobalId}) cannot be "
                f"analysed. It has the Coefficient {float(coefficient):g} and "
                f"groups {len(actions)} load(s) (the first is "
                f"{actions[0].GlobalId}); a factor is taken from the load case "
                "they are in (its Coefficient) or from a load combination, not "
                "from a load group inside a load case.",
                code="E-LOD-010",
                ifc_guids=[group.GlobalId] + [a.GlobalId for a in actions],
            )

    def extract_load_combinations(self) -> List[LoadCombination]:
        """
        Extract all load combinations from the IFC file.

        A combination is an ``IfcStructuralLoadGroup`` with the predefined
        type ``LOAD_COMBINATION``. Each ``IfcRelAssignsToGroup`` that fills it
        gives its load cases a factor: ``Factor`` of an
        ``IfcRelAssignsToGroupByFactor``, otherwise 1. The combination's own
        ``Coefficient`` multiplies all of them, and a case assigned twice has
        its factors added.

        A load group of load cases in a combination stands for them, each
        with the group's ``Coefficient`` as a further factor: IFC2X3's
        LOAD_COMBINATION_GROUP, which IFC4 replaced by
        ``IfcRelAssignsToGroupByFactor``. RFEM still writes each term of a
        combination so in IFC4, typed LOAD_GROUP (combination -> group,
        Coefficient 1.5 -> load case), and is read the same way.

        A combination that names no load case, or something that is neither
        a load case nor a load group of them, cannot be formed: it is left
        out, and a warning says so.

        A load case's own ``Coefficient`` is in its results already (r37):
        a combination's factor multiplies them. Where both differ from 1 a
        warning says so, since a file may give one partial factor twice.

        Returns:
            List of extracted load combinations as domain objects
        """
        self.logger.info("Extracting load combinations")

        load_case_ids = {case.GlobalId for case in self._load_case_entities()}
        assignments: Dict[str, List[Any]] = {}
        for rel in self.ifc.by_type("IfcRelAssignsToGroup"):
            group = rel.RelatingGroup
            if group is not None and group.is_a(self.LOAD_GROUP_TYPE):
                assignments.setdefault(group.GlobalId, []).append(rel)

        load_combinations = []
        empty = []
        not_cases = []
        case_coefficients = {
            case.GlobalId: float(case.Coefficient)
            for case in self._load_case_entities()
            if case.Coefficient is not None and float(case.Coefficient) != 1.0
        }
        twice: List[Tuple[str, str, float, float]] = []
        for entity in self._entities_of_type(self.LOAD_GROUP_TYPE):
            if entity.PredefinedType != "LOAD_COMBINATION":
                continue
            combination = LoadCombination(
                id=entity.GlobalId,
                name=entity.Name or f"Combo-{entity.GlobalId[:8]}",
                description=entity.Description,
                purpose=(entity.Purpose or "").strip() or None,
            )
            coefficient = entity.Coefficient
            scale = 1.0 if coefficient is None else float(coefficient)
            strangers: List[Any] = []
            # (group, factor of what it groups, groups it is nested in)
            pending = [(entity, scale, (entity.GlobalId,))]
            while pending:
                group, group_factor, path = pending.pop(0)
                for rel in assignments.get(group.GlobalId, []):
                    factor = group_factor
                    if rel.is_a("IfcRelAssignsToGroupByFactor"):
                        factor *= float(rel.Factor)
                    for obj in rel.RelatedObjects:
                        if obj.GlobalId in load_case_ids:
                            combination.add_load_group(
                                obj.GlobalId,
                                factor + combination.load_groups.get(obj.GlobalId, 0.0),
                            )
                        elif (
                            obj.is_a(self.LOAD_GROUP_TYPE)
                            and obj.PredefinedType in FACTOR_GROUP_TYPES
                            and obj.GlobalId not in path
                            and self._groups_only_load_cases(
                                obj, assignments, load_case_ids
                            )
                        ):
                            coefficient = obj.Coefficient
                            pending.append(
                                (
                                    obj,
                                    factor
                                    * (1.0 if coefficient is None else coefficient),
                                    path + (obj.GlobalId,),
                                )
                            )
                        elif not is_imperfection_group(obj):
                            # Imperfections of a second-order combination
                            # are read by second_order.py
                            strangers.append(obj)
            label = f"{combination.name} ({entity.GlobalId})"
            if strangers:
                not_cases.append(
                    (
                        f"{label}: {strangers[0].is_a()} {strangers[0].GlobalId}",
                        [entity.GlobalId] + [s.GlobalId for s in strangers],
                    )
                )
            elif not combination.load_groups:
                empty.append((label, entity.GlobalId))
            else:
                load_combinations.append(combination)
                for case_id, factor in combination.load_groups.items():
                    if case_id in case_coefficients and float(factor) != 1.0:
                        twice.append(
                            (
                                entity.GlobalId,
                                case_id,
                                factor,
                                case_coefficients[case_id],
                            )
                        )

        if empty:
            self.warnings.append(
                warning(
                    "W-LOD-004",
                    f"{len(empty)} load combination(s) name no load case and "
                    f"have no results: {', '.join(e[0] for e in empty[:3])}"
                    + (" ..." if len(empty) > 3 else "")
                    + ".",
                    ifc_guids=[e[1] for e in empty],
                )
            )
        if not_cases:
            self.warnings.append(
                warning(
                    "W-LOD-005",
                    f"{len(not_cases)} load combination(s) include something "
                    "that is not a load case and have no results (the "
                    "combination and what it includes): "
                    + "; ".join(n[0] for n in not_cases[:3])
                    + (" ..." if len(not_cases) > 3 else "")
                    + ".",
                    ifc_guids=[g for n in not_cases for g in n[1]],
                )
            )

        if twice:
            combination_id, case_id, factor, coefficient = twice[0]
            self.warnings.append(
                warning(
                    "W-LOD-013",
                    f"{len(twice)} time(s) a load combination gives a factor to "
                    "a load case that has a Coefficient of its own, and the "
                    "two are multiplied: the first is load case "
                    f"{case_id}, Coefficient {coefficient:g}, times {factor:g} "
                    f"in combination {combination_id}.",
                    ifc_guids=sorted({g for t in twice for g in t[:2]}),
                )
            )

        self.logger.info(f"Extracted {len(load_combinations)} load combinations")
        return load_combinations

    def _groups_only_load_cases(
        self, group, assignments, load_case_ids, seen: Tuple[str, ...] = ()
    ) -> bool:
        """Whether a load group in a combination groups load cases and nothing else.

        A load group of actions is part of a load case, not a term of a
        combination: the combination cannot be formed from load case results.
        Load groups nested in it are looked into; one that groups nothing is
        not a group of load cases.
        """
        objects = [
            obj
            for rel in assignments.get(group.GlobalId, [])
            for obj in rel.RelatedObjects
        ]
        seen = seen + (group.GlobalId,)
        if not objects:
            return False
        return all(
            obj.GlobalId in load_case_ids
            or (
                obj.is_a(self.LOAD_GROUP_TYPE)
                and obj.PredefinedType in FACTOR_GROUP_TYPES
                and obj.GlobalId not in seen
                and self._groups_only_load_cases(obj, assignments, load_case_ids, seen)
            )
            for obj in objects
        )

    def _loads_or_error(self, ifc_load) -> List[Load]:
        """The domain loads of an IFC load, or none with its error in
        ``errors`` when that is a list (else the error is raised)."""
        if self.errors is None:
            return self._create_domain_loads(ifc_load)
        try:
            return self._create_domain_loads(ifc_load)
        except ModelExtractionError as error:
            self.errors.append(error)
            return []

    def _create_domain_loads(self, ifc_load) -> List[Load]:
        """
        Create the domain loads of an IFC load entity.

        Args:
            ifc_load: IFC load entity

        Returns:
            Its domain loads: one, or one for each force of a curve action
            that is a series of point forces (DISCRETE).

        Raises:
            ModelExtractionError: If the load cannot be read or is of a kind
                the analysis does not support. A load is never left out: the
                results would be those of a different loading.
        """
        load_id = getattr(ifc_load, "GlobalId", None) or "?"
        try:
            loads = self._build_domain_load(ifc_load)
            loads = loads if isinstance(loads, list) else [loads]
            acts_on = self._acted_on(ifc_load)
            for load in loads:
                # The item, so a load on a load-transfer surface is found
                # (ifc/load_transfer.py)
                load.acts_on = acts_on
            return loads
        except ModelExtractionError as error:
            raise ModelExtractionError(
                f"Load {load_id} cannot be analysed. {error.message}",
                code=error.code,
                ifc_guids=[load_id, *error.ifc_guids],
            ) from error
        except Exception as error:
            raise ModelExtractionError(
                f"Load {load_id} cannot be read from the IFC file: "
                f"{type(error).__name__}: {error}",
                code="E-IFC-005",
                ifc_guids=[load_id],
            ) from error

    @staticmethod
    def _acted_on(ifc_load) -> Optional[str]:
        """The GlobalId of the item an action acts on, None if it names none."""
        for rel in getattr(ifc_load, "AssignedToStructuralItem", None) or []:
            element = getattr(rel, "RelatingElement", None)
            if element is not None and getattr(element, "GlobalId", None):
                return element.GlobalId
        return None

    @staticmethod
    def _components(applied_load, attributes) -> List[float]:
        """Three values of an applied load; one that is not given is zero."""
        return [float(getattr(applied_load, name, None) or 0.0) for name in attributes]

    def _refuse_moments(self, applied_load, attributes, why: str) -> None:
        """Raise if an applied load carries a moment where none can be applied."""
        present = [
            name
            for name, value in zip(
                attributes, self._components(applied_load, attributes)
            )
            if value != 0
        ]
        if present:
            raise ModelExtractionError(
                f"It applies a moment ({', '.join(present)}) {why}, which is not "
                "supported.",
                code="E-LOD-005",
            )

    def _build_domain_load(self, ifc_load):
        """Create the domain load(s) of an IFC action; see ``_create_domain_loads``."""
        load_id = getattr(ifc_load, "GlobalId", None) or str(uuid.uuid4())
        applied_load = getattr(ifc_load, "AppliedLoad", None)
        if applied_load is None:
            raise ModelExtractionError("It has no AppliedLoad.", code="E-LOD-006")
        applied_load = self._single_constant_load(ifc_load, applied_load)
        for varying in (
            "IfcStructuralLinearActionVarying",
            "IfcStructuralPlanarActionVarying",
        ):
            # IFC2X3; the further values are not in AppliedLoad
            if ifc_load.is_a(varying):
                raise ModelExtractionError(
                    f"It is an {varying}; the varying actions of IFC2X3 are not "
                    "supported.",
                    code="E-LOD-001",
                )

        if applied_load.is_a("IfcStructuralLoadTemperature"):
            return self._temperature_load(ifc_load, applied_load, load_id)

        # For structural point actions
        if ifc_load.is_a("IfcStructuralPointAction"):
            if applied_load.is_a("IfcStructuralLoadSingleDisplacement"):
                return self._support_displacement(ifc_load, applied_load, load_id)
            if not applied_load.is_a("IfcStructuralLoadSingleForce"):
                raise ModelExtractionError(
                    f"Its applied load is an {applied_load.is_a()}; on a point "
                    "action only IfcStructuralLoadSingleForce is supported.",
                    code="E-LOD-001",
                )
            return self._point_load(
                ifc_load, applied_load, load_id, self._extract_load_position(ifc_load)
            )

        # For line loads (IfcStructuralLinearAction or IfcStructuralCurveAction)
        elif ifc_load.is_a("IfcStructuralLinearAction") or ifc_load.is_a(
            "IfcStructuralCurveAction"
        ):
            # Extract start and end positions
            start_pos, end_pos = self._extract_load_line(ifc_load)
            axis = np.array(end_pos, dtype=float) - np.array(start_pos, dtype=float)
            length = float(np.linalg.norm(axis))
            distribution = getattr(ifc_load, "PredefinedType", None) or "CONST"
            if distribution == "DISCRETE":
                return self._point_loads_along(
                    ifc_load, applied_load, load_id, start_pos, axis, length
                )

            scale = self.linear_force_scale
            read = list(
                self._extract_line_samples(
                    ifc_load, applied_load, length / self.length_scale
                )
            )
            self._note_undeclared_unit(
                "LINEARFORCEUNIT",
                ifc_load,
                [f for _, vector in read for f in vector],
            )
            samples = [
                (
                    location * self.length_scale,
                    self._per_true_length(
                        ifc_load,
                        self._in_global_axes(ifc_load, [f * scale for f in vector]),
                        axis / length if length > 0 else axis,
                    ),
                )
                for location, vector in read
            ]
            force_vector = [
                float(np.mean([vector[i] for _, vector in samples])) for i in range(3)
            ]

            half_wave = distribution.lower() if len(samples) == 1 else None
            if half_wave in HALF_WAVES:
                # The value is the largest, at the middle of the member
                peak = np.array(force_vector, dtype=float)
                force_vector = [HALF_WAVE_MEANS[half_wave] * f for f in force_vector]
            else:
                half_wave = None

            # Calculate direction
            magnitude = np.array(force_vector, dtype=float)
            norm = np.linalg.norm(magnitude)

            if norm > 1e-10:
                direction = magnitude / norm
            else:
                # Default direction
                direction = np.array([0.0, 0.0, -1.0], dtype=float)

            # Create the line load
            line_load = LineLoad(
                id=load_id,
                magnitude=magnitude,
                direction=direction,
                start_position=start_pos,
                end_position=end_pos,
            )
            if len(samples) > 1:
                line_load.samples = [
                    (location, np.array(vector, dtype=float))
                    for location, vector in samples
                ]
            elif half_wave:
                line_load.half_wave, line_load.peak = half_wave, peak
                self._refuse_moments(
                    applied_load, self._LINEAR_MOMENTS, "that varies along its member"
                )
            else:
                moment = self._in_global_axes(
                    ifc_load,
                    [
                        m * self.linear_moment_scale
                        for m in self._components(applied_load, self._LINEAR_MOMENTS)
                    ],
                )
                if any(moment):
                    if getattr(ifc_load, "ProjectedOrTrue", None) == "PROJECTED_LENGTH":
                        raise ModelExtractionError(
                            "It applies a moment per projected length, which is "
                            "not supported.",
                            code="E-LOD-005",
                        )
                    line_load.moment = np.array(moment, dtype=float)

            # Extract member reference from AssignedToStructuralItem
            member_ref = self._get_member_reference(ifc_load)
            if member_ref:
                line_load.member_reference = member_ref
            line_load.coordinate_system = self._coordinate_system(ifc_load)

            return line_load

        # For area loads
        elif ifc_load.is_a("IfcStructuralSurfaceAction"):
            if getattr(ifc_load, "Representation", None) is not None:
                # IFC's Special Case 1: its own face is the loaded part
                raise ModelExtractionError(
                    "It has a Representation of its own, so it acts on part of "
                    "its surface only; a surface action on the whole of its "
                    "item (no Representation) is supported.",
                    code="E-LOD-002",
                )
            distribution = getattr(ifc_load, "PredefinedType", None) or "CONST"
            if distribution in ("BILINEAR", "DISCRETE"):
                return self._varying_area_load(
                    ifc_load, applied_load, load_id, distribution
                )
            if distribution != "CONST":
                raise ModelExtractionError(
                    f"Its distribution is {distribution}; only CONST, BILINEAR "
                    "and DISCRETE are supported over a surface.",
                    code="E-LOD-002",
                )
            if hasattr(applied_load, "PlanarForceX"):
                # IFC standard: IfcStructuralLoadPlanarForce uses PlanarForceX/Y/Z
                force_x = getattr(applied_load, "PlanarForceX", 0.0) or 0.0
                force_y = getattr(applied_load, "PlanarForceY", 0.0) or 0.0
                force_z = getattr(applied_load, "PlanarForceZ", 0.0) or 0.0
                force_vector = [force_x, force_y, force_z]
                self._note_undeclared_unit("PLANARFORCEUNIT", ifc_load, force_vector)

                force_vector = [f * self.planar_force_scale for f in force_vector]
            else:
                raise ModelExtractionError(
                    f"Its applied load is an {applied_load.is_a()}; on a planar "
                    "action only IfcStructuralLoadPlanarForce is supported.",
                    code="E-LOD-001",
                )

            force_vector = self._in_global_axes(ifc_load, force_vector)
            projected = getattr(ifc_load, "ProjectedOrTrue", None) == "PROJECTED_LENGTH"
            if projected and self._coordinate_system(ifc_load) == "local":
                raise ModelExtractionError(
                    "It is given per projected area and in local coordinates; "
                    "only a load in global directions can be.",
                    code="E-LOD-004",
                )

            # Find related surface
            surface_ref = self._get_surface_reference(ifc_load)

            # Calculate direction
            magnitude = np.array(force_vector, dtype=float)
            norm = np.linalg.norm(magnitude)

            if norm > 1e-10:
                direction = magnitude / norm
            else:
                # Default direction
                direction = np.array([0.0, 0.0, -1.0], dtype=float)

            # Create the area load
            area_load = AreaLoad(
                id=load_id,
                magnitude=magnitude,
                direction=direction,
                surface_reference=surface_ref,
            )
            area_load.coordinate_system = self._coordinate_system(ifc_load)
            # Per plan area, as snow on a pitched roof: made per true area
            # once its member's normal is known (Extractor)
            area_load.per_projected_area = projected
            return area_load

        raise ModelExtractionError(
            f"It is an {ifc_load.is_a()}; only point, linear, curve and planar "
            "actions are supported.",
            code="E-LOD-001",
        )

    def _varying_area_load(
        self, ifc_load, applied_load, load_id: str, distribution: str
    ) -> AreaLoad:
        """The area load of a surface action whose value varies over it.

        IFC4 (IfcStructuralSurfaceAction): a BILINEAR action has three values
        "with two-dimensional Locations ... in local coordinates" of the
        surface, and the load over the surface is the plane through them; a
        DISCRETE one has values at two or more such locations, and its
        values are point forces ("point loads must be of type DISCRETE").
        Force per area at points says nothing of the load between them, so a
        DISCRETE action of those is refused rather than spread by a rule
        the file does not state.

        Args:
            ifc_load: The surface action.
            applied_load: Its ``AppliedLoad``.
            load_id: Its GlobalId.
            distribution: BILINEAR or DISCRETE.

        Raises:
            ModelExtractionError: For values or locations that do not make
                such a load.
        """
        if not applied_load.is_a("IfcStructuralLoadConfiguration"):
            raise ModelExtractionError(
                f"Its distribution is {distribution}, which needs an "
                f"IfcStructuralLoadConfiguration and has an {applied_load.is_a()}.",
                code="E-LOD-002",
            )
        values = list(getattr(applied_load, "Values", None) or [])
        locations = getattr(applied_load, "Locations", None)
        if (
            not values
            or locations is None
            or len(locations) != len(values)
            or any(len(at) != 2 for at in locations)
        ):
            raise ModelExtractionError(
                f"Its distribution is {distribution}, and its load configuration "
                "does not have a location in the surface's local x and y for "
                "each of its values.",
                code="E-LOD-002",
            )
        places = [
            (float(x) * self.length_scale, float(y) * self.length_scale)
            for x, y in locations
        ]
        surface_ref = self._get_surface_reference(ifc_load)
        coordinate_system = self._coordinate_system(ifc_load)
        projected = getattr(ifc_load, "ProjectedOrTrue", None) == "PROJECTED_LENGTH"

        if distribution == "DISCRETE":
            if not all(v.is_a("IfcStructuralLoadSingleForce") for v in values):
                kinds = sorted({v.is_a() for v in values})
                raise ModelExtractionError(
                    f"Its distribution is DISCRETE with values that are "
                    f"{', '.join(kinds)}. Values at points of a surface are "
                    "point forces (IfcStructuralLoadSingleForce): IFC gives no "
                    "rule for the load between points where a force per area "
                    "is known. Give each point its force, or use a BILINEAR or "
                    "CONST action.",
                    code="E-LOD-002",
                )
            forces = []
            for value in values:
                self._refuse_moments(
                    value,
                    ("MomentX", "MomentY", "MomentZ"),
                    "at a point of a surface member",
                )
                if getattr(value, "WarpingMoment", None):
                    raise ModelExtractionError(
                        "It applies a warping moment, which is not supported.",
                        code="E-LOD-005",
                    )
                components = self._components(value, ("ForceX", "ForceY", "ForceZ"))
                forces.append(
                    np.array(
                        self._in_global_axes(
                            ifc_load, [f * self.force_scale for f in components]
                        ),
                        dtype=float,
                    )
                )
            total = np.sum(forces, axis=0)
            area_load = AreaLoad(
                id=load_id,
                magnitude=total,
                direction=self._direction(total),
                surface_reference=surface_ref,
            )
            area_load.point_forces = list(zip(places, forces))
            area_load.coordinate_system = coordinate_system
            return area_load

        if len(values) != 3:
            raise ModelExtractionError(
                f"Its distribution is BILINEAR, which has three values, and it "
                f"has {len(values)}.",
                code="E-LOD-002",
            )
        if not all(v.is_a("IfcStructuralLoadPlanarForce") for v in values):
            kinds = sorted({v.is_a() for v in values})
            raise ModelExtractionError(
                f"Its values are {', '.join(kinds)}; a BILINEAR load over a "
                "surface is of IfcStructuralLoadPlanarForce.",
                code="E-LOD-001",
            )
        (x0, y0), (x1, y1), (x2, y2) = places
        spread = max(
            float(np.hypot(b[0] - a[0], b[1] - a[1]))
            for a, b in (
                (places[0], places[1]),
                (places[1], places[2]),
                (places[2], places[0]),
            )
        )
        if abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)) <= 1e-9 * max(
            spread * spread, 1e-12
        ):
            raise ModelExtractionError(
                f"Its three locations, {places}, are on one line, so they do "
                "not give a load over the surface.",
                code="E-LOD-002",
            )
        if projected and coordinate_system == "local":
            raise ModelExtractionError(
                "It is given per projected area and in local coordinates; "
                "only a load in global directions can be.",
                code="E-LOD-004",
            )
        vectors = []
        for value in values:
            components = self._components(value, self._PLANAR_FORCES)
            self._note_undeclared_unit("PLANARFORCEUNIT", ifc_load, components)
            vectors.append(
                np.array(
                    self._in_global_axes(
                        ifc_load, [f * self.planar_force_scale for f in components]
                    ),
                    dtype=float,
                )
            )
        mean = np.mean(vectors, axis=0)
        area_load = AreaLoad(
            id=load_id,
            magnitude=mean,
            direction=self._direction(mean),
            surface_reference=surface_ref,
        )
        area_load.bilinear = list(zip(places, vectors))
        area_load.coordinate_system = coordinate_system
        area_load.per_projected_area = projected
        return area_load

    _PLANAR_FORCES = ("PlanarForceX", "PlanarForceY", "PlanarForceZ")

    @staticmethod
    def _direction(vector) -> np.ndarray:
        """The unit vector of a load, or straight down when it has no size."""
        vector = np.array(vector, dtype=float)
        norm = float(np.linalg.norm(vector))
        if norm > 1e-10:
            return vector / norm
        return np.array([0.0, 0.0, -1.0], dtype=float)

    @staticmethod
    def _single_constant_load(ifc_load, applied_load):
        """The load of a constant action's configuration of one load, else as given.

        RFEM (by IfcOpenShell 0.7) writes the load of a constant planar
        action as ``IfcStructuralLoadConfiguration($, (load), $)``: one load,
        at no location, on an action whose value does not vary means that
        load.
        """
        if not applied_load.is_a("IfcStructuralLoadConfiguration"):
            return applied_load
        distribution = getattr(ifc_load, "PredefinedType", None) or "CONST"
        values = getattr(applied_load, "Values", None) or ()
        if (
            distribution == "CONST"
            and len(values) == 1
            and not getattr(applied_load, "Locations", None)
        ):
            return values[0]
        return applied_load

    def _support_displacement(
        self, ifc_load, applied_load, load_id: str
    ) -> SupportDisplacement:
        """The support displacement of a point action with a single displacement.

        Raises:
            ModelExtractionError: If it has a distortion, or is not assigned
                to a point connection that is a support.
        """
        if applied_load.is_a("IfcStructuralLoadSingleDisplacementDistortion"):
            raise ModelExtractionError(
                "Its applied load is an "
                "IfcStructuralLoadSingleDisplacementDistortion; a distortion "
                "(warping) of the section is not supported.",
                code="E-LOD-001",
            )
        supports = [
            relation.RelatingElement
            for relation in getattr(ifc_load, "AssignedToStructuralItem", None) or []
            if getattr(relation, "RelatingElement", None) is not None
        ]
        if len(supports) != 1 or not supports[0].is_a("IfcStructuralPointConnection"):
            raise ModelExtractionError(
                "It is a prescribed displacement and is assigned to "
                + (
                    "no item"
                    if not supports
                    else ", ".join(f"an {item.is_a()}" for item in supports)
                )
                + "; it has to be assigned to one point connection, the "
                "support it moves.",
                code="E-LOD-007",
            )
        support = supports[0]
        if getattr(support, "AppliedCondition", None) is None:
            raise ModelExtractionError(
                f"It is a prescribed displacement of connection "
                f"{support.GlobalId}, which has no AppliedCondition: it is no "
                "support and holds nothing to move.",
                code="E-LOD-007",
                ifc_guids=[support.GlobalId],
            )
        translation = self._in_global_axes(
            ifc_load,
            [
                d * self.length_scale
                for d in self._components(
                    applied_load, ("DisplacementX", "DisplacementY", "DisplacementZ")
                )
            ],
        )
        rotation = self._in_global_axes(
            ifc_load,
            [
                r * self.angle_scale
                for r in self._components(
                    applied_load,
                    (
                        "RotationalDisplacementRX",
                        "RotationalDisplacementRY",
                        "RotationalDisplacementRZ",
                    ),
                )
            ],
        )
        displacement = SupportDisplacement(
            id=load_id,
            connection_id=support.GlobalId,
            translation=translation,
            rotation=rotation,
            coordinate_system=self._coordinate_system(ifc_load),
        )
        return displacement

    def _temperature_load(
        self, ifc_load, applied_load, load_id: str
    ) -> TemperatureLoad:
        """The temperature load of a curve or surface action, on its whole member.

        Raises:
            ModelExtractionError: If it is on another kind of action, does
                not have a constant distribution, is not assigned to one
                member of the action's kind, or has a difference across a
                surface member's width (DeltaTY).
        """
        if ifc_load.is_a("IfcStructuralCurveAction") or ifc_load.is_a(
            "IfcStructuralLinearAction"
        ):
            kind = "IfcStructuralCurveMember"
        elif ifc_load.is_a("IfcStructuralSurfaceAction"):
            # A planar action is a constant surface action; a surface action
            # of a constant temperature is the same (balrobs, ISM #4)
            kind = "IfcStructuralSurfaceMember"
            if getattr(ifc_load, "Representation", None) is not None:
                raise ModelExtractionError(
                    "It is a temperature change with a Representation of its "
                    "own, so on part of its surface only; a temperature change "
                    "of the whole surface member (no Representation) is "
                    "supported.",
                    code="E-LOD-008",
                )
        else:
            raise ModelExtractionError(
                "Its applied load is an IfcStructuralLoadTemperature, which "
                "only curve and surface actions can carry.",
                code="E-LOD-008",
            )
        distribution = getattr(ifc_load, "PredefinedType", None) or "CONST"
        if distribution != "CONST":
            raise ModelExtractionError(
                f"Its temperature change has a {distribution} distribution; "
                "only a constant one over the whole member is supported.",
                code="E-LOD-008",
            )
        members = [
            relation.RelatingElement
            for relation in getattr(ifc_load, "AssignedToStructuralItem", None) or []
            if getattr(relation, "RelatingElement", None) is not None
        ]
        if len(members) != 1 or not members[0].is_a(kind):
            raise ModelExtractionError(
                "It is a temperature change and is assigned to "
                + (
                    "no item"
                    if not members
                    else ", ".join(f"an {item.is_a()}" for item in members)
                )
                + f"; it has to be assigned to one {kind}.",
                code="E-LOD-008",
            )
        constant, delta_y, delta_z = (
            value * self.temperature_scale
            for value in self._components(
                applied_load, ("DeltaTConstant", "DeltaTY", "DeltaTZ")
            )
        )
        if kind == "IfcStructuralSurfaceMember" and delta_y != 0:
            raise ModelExtractionError(
                f"It gives surface member {members[0].GlobalId} a temperature "
                f"difference across its width (DeltaTY = {delta_y:.6g} K); a "
                "surface member takes one across its thickness (DeltaTZ) only.",
                code="E-LOD-008",
                ifc_guids=[members[0].GlobalId],
            )
        return TemperatureLoad(
            id=load_id,
            member_id=members[0].GlobalId,
            delta_t_constant=constant,
            delta_t_y=delta_y,
            delta_t_z=delta_z,
        )

    def _point_load(self, ifc_load, applied_load, load_id: str, position) -> PointLoad:
        """The point load of a single force of an action, at a position in metres.

        Raises:
            ModelExtractionError: If the applied load is not a single force,
                or has a warping moment.
        """
        if not applied_load.is_a("IfcStructuralLoadSingleForce"):
            raise ModelExtractionError(
                f"Its applied load is an {applied_load.is_a()}; "
                + (
                    "on a point action"
                    if ifc_load.is_a("IfcStructuralPointAction")
                    else "as a point force on a curve action"
                )
                + " only IfcStructuralLoadSingleForce is supported.",
                code="E-LOD-001",
            )
        if getattr(applied_load, "WarpingMoment", None):
            raise ModelExtractionError(
                "It applies a warping moment, which is not supported.", code="E-LOD-005"
            )
        force_vector = self._in_global_axes(
            ifc_load,
            [
                f * self.force_scale
                for f in self._components(applied_load, ("ForceX", "ForceY", "ForceZ"))
            ],
        )
        moments = self._components(applied_load, ("MomentX", "MomentY", "MomentZ"))
        self._note_undeclared_unit("TORQUEUNIT", ifc_load, moments)
        moment = self._in_global_axes(
            ifc_load, [m * self.torque_scale for m in moments]
        )

        magnitude = np.array(force_vector, dtype=float)
        norm = np.linalg.norm(magnitude)
        if norm > 1e-10:
            direction = magnitude / norm
        else:
            # Default direction if magnitude is near zero
            direction = np.array([0.0, 0.0, -1.0], dtype=float)

        point_load = PointLoad(
            id=load_id,
            magnitude=magnitude,
            direction=direction,
            position=position,
        )
        if any(moment):
            point_load.moment = np.array(moment, dtype=float)
        point_load.coordinate_system = self._coordinate_system(ifc_load)
        if point_load.coordinate_system == "local":
            point_load.member_reference = self._item_with_local_axes(ifc_load)
        return point_load

    @staticmethod
    def _item_with_local_axes(ifc_load) -> str:
        """GlobalId of the item whose axes a point load in LOCAL_COORDS is in.

        They are those of the item the action is assigned to: a member's, or
        a connection's (the ``ConditionCoordinateSystem`` of a point
        connection). The load is turned with them when it is written.

        Raises:
            ModelExtractionError: If the action is assigned to no item, or to
                a surface connection.
        """
        for relation in getattr(ifc_load, "AssignedToStructuralItem", None) or []:
            item = getattr(relation, "RelatingElement", None)
            if item is None:
                continue
            if item.is_a("IfcStructuralSurfaceConnection"):
                raise ModelExtractionError(
                    "It is given in the local axes of a surface connection, "
                    "which is not supported.",
                    code="E-LOD-004",
                )
            return item.GlobalId
        raise ModelExtractionError(
            "It is given in LOCAL_COORDS and is assigned to no item, whose "
            "axes those would be.",
            code="E-LOD-004",
        )

    def _point_loads_along(
        self, ifc_load, applied_load, load_id: str, start, axis, length: float
    ) -> List[PointLoad]:
        """The point loads of a curve action that is a series of forces.

        A DISCRETE action has an ``IfcStructuralLoadConfiguration`` of single
        forces, each with its location along the member from its start.

        Args:
            ifc_load: The curve action.
            applied_load: Its ``AppliedLoad``.
            load_id: Its GlobalId; the loads are numbered after it.
            start: Start of the member, in metres.
            axis: From there to its end, in metres.
            length: Length of the member, in metres.

        Raises:
            ModelExtractionError: For forces that are not single forces with
                a location on the member each.
        """
        if not applied_load.is_a("IfcStructuralLoadConfiguration"):
            raise ModelExtractionError(
                "Its distribution is DISCRETE, which needs an "
                f"IfcStructuralLoadConfiguration and has an {applied_load.is_a()}.",
                code="E-LOD-002",
            )
        values = list(getattr(applied_load, "Values", None) or [])
        if not values:
            raise ModelExtractionError(
                "Its load configuration has no values.", code="E-LOD-002"
            )
        if getattr(applied_load, "Locations", None) is None:
            raise ModelExtractionError(
                f"Its load configuration has {len(values)} point force(s) and no "
                "Locations to say where along the member they are.",
                code="E-LOD-002",
            )
        places = [
            at * self.length_scale
            for at in self._locations(applied_load, len(values), length)
        ]
        loads = []
        for number, (value, place) in enumerate(zip(values, places), start=1):
            position = np.array(start, dtype=float) + axis * (place / length)
            load = self._point_load(
                ifc_load,
                value,
                f"{load_id}#{number}",
                [float(c) for c in position],
            )
            load.action_id = load_id
            load.member_reference = self._get_member_reference(ifc_load)
            loads.append(load)
        return loads

    def _locations(self, configuration, count: int, length: float) -> List[float]:
        """Where along the member the values of a load configuration are.

        Args:
            configuration: The ``IfcStructuralLoadConfiguration``.
            count: Number of its values.
            length: Length of the member, in metres.

        Returns:
            The locations in the file's unit, in ascending order.

        Raises:
            ModelExtractionError: If there is not one location on the member
                for each value, or they are out of order.
        """
        locations = getattr(configuration, "Locations", None)
        length /= self.length_scale
        if locations is None:
            if count != 2:
                raise ModelExtractionError(
                    f"Its load configuration has {count} values and no "
                    "Locations to say where along the member they are.",
                    code="E-LOD-002",
                )
            return [0.0, length]
        if len(locations) != count or any(len(at) != 1 for at in locations):
            raise ModelExtractionError(
                "Its load configuration does not have one location along the "
                "member for each value.",
                code="E-LOD-002",
            )
        places = [float(at[0]) for at in locations]
        tolerance = 1e-6 * max(length, 1.0)
        if any(b < a for a, b in zip(places, places[1:])):
            raise ModelExtractionError(
                f"The locations of its values are not in ascending order: {places}.",
                code="E-LOD-002",
            )
        if places[0] < -tolerance or places[-1] > length + tolerance:
            raise ModelExtractionError(
                f"The locations of its values, {places[0]:g} to {places[-1]:g}, are "
                f"not on its member, which is {length:g} long.",
                code="E-LOD-002",
            )
        return places

    def _in_global_axes(self, ifc_load, force_vector: List[float]) -> List[float]:
        """Turn a force given in "global" coordinates to the global axes.

        IFC's GLOBAL_COORDS are the axes of the analysis model's
        SharedPlacement (``global_axes_placement()``), which need not be the
        project's. A load in LOCAL_COORDS is in the axes of the item it is
        assigned to and is turned when it is written.
        """
        if self._coordinate_system(ifc_load) == "local":
            return force_vector
        transformation = get_transformation(global_axes_placement(ifc_load))
        if not transformation:
            return force_vector
        return transform_vectors(
            [force_vector], transformation, include_translation=False
        )[0]

    @staticmethod
    def _coordinate_system(ifc_load) -> str:
        """Return "local" for an action given in its member's axes, else "global"."""
        value = getattr(ifc_load, "GlobalOrLocal", None)
        return "local" if value == "LOCAL_COORDS" else "global"

    def _get_member_reference(self, ifc_load) -> Optional[str]:
        """
        Get the GlobalId of the structural member this load is applied to.

        Uses the IFC AssignedToStructuralItem inverse relationship.

        Args:
            ifc_load: IFC structural action entity

        Returns:
            GlobalId of the related structural member, or None
        """
        if hasattr(ifc_load, "AssignedToStructuralItem"):
            for rel in ifc_load.AssignedToStructuralItem:
                if rel.is_a("IfcRelConnectsStructuralActivity"):
                    element = getattr(rel, "RelatingElement", None)
                    if element and hasattr(element, "GlobalId"):
                        return element.GlobalId
        return None

    # Distributions of a curve action that are a list of samples
    _SAMPLED_DISTRIBUTIONS = ("LINEAR", "POLYGONAL")
    # and those that are one value: all along, or the peak of a half wave
    _SINGLE_VALUE_DISTRIBUTIONS = ("CONST", "SINUS", "PARABOLA")
    _LINEAR_MOMENTS = ("LinearMomentX", "LinearMomentY", "LinearMomentZ")

    def _extract_line_samples(
        self, ifc_load, applied_load, length: float
    ) -> List[Tuple[float, List[float]]]:
        """The force per length of a curve action, where along its member.

        A constant load is one value, and so is a half wave (SINUS, PARABOLA):
        its largest, at the middle of the member. A load that varies
        (``PredefinedType`` LINEAR or POLYGONAL) is an ``IfcStructuralLoadConfiguration``: values
        with their locations, measured along the member from its start. The
        load is linear between them and "the first and the last load item
        define the extent of the load distribution", so it may cover part of
        the member only.

        Args:
            ifc_load: The curve action.
            applied_load: Its ``AppliedLoad``.
            length: Length of the member, in the file's unit.

        Returns:
            ``[(location, [fx, fy, fz])]`` in the file's units: one item with
            location 0 for a load that is the same all along the member or
            is a half wave, else
            two or more in ascending order of location.

        Raises:
            ModelExtractionError: For a distribution or a load type that is
                not supported, and for samples that cannot be placed.
        """
        distribution = getattr(ifc_load, "PredefinedType", None) or "CONST"
        if not applied_load.is_a("IfcStructuralLoadConfiguration"):
            if distribution in self._SAMPLED_DISTRIBUTIONS:
                raise ModelExtractionError(
                    f"Its distribution is {distribution}, which needs an "
                    "IfcStructuralLoadConfiguration and has an "
                    f"{applied_load.is_a()}.",
                    code="E-LOD-002",
                )
            if distribution not in self._SINGLE_VALUE_DISTRIBUTIONS:
                raise ModelExtractionError(
                    f"Its distribution is {distribution}; only CONST, LINEAR, "
                    "POLYGONAL, DISCRETE, SINUS and PARABOLA are supported.",
                    code="E-LOD-002",
                )
            return [(0.0, self._linear_force(applied_load))]

        if distribution not in self._SAMPLED_DISTRIBUTIONS:
            raise ModelExtractionError(
                f"Its distribution is {distribution} with a list of values; only "
                "LINEAR, POLYGONAL and DISCRETE ones have one.",
                code="E-LOD-002",
            )
        values = list(getattr(applied_load, "Values", None) or [])
        if len(values) < 2:
            raise ModelExtractionError(
                f"Its load configuration has {len(values)} value(s); a load that "
                "varies needs two or more.",
                code="E-LOD-002",
            )
        vectors = [self._linear_force(value) for value in values]
        for value in values:
            self._refuse_moments(
                value, self._LINEAR_MOMENTS, "that varies along its member"
            )

        places = self._locations(applied_load, len(values), length * self.length_scale)
        length = float(length)
        tolerance = 1e-6 * max(length, 1.0)
        if places[-1] - places[0] <= tolerance:
            raise ModelExtractionError(
                f"Its values are all at one location, {places[0]:g}: it has no "
                "length to act on.",
                code="E-LOD-002",
            )

        whole_member = places[0] <= tolerance and places[-1] >= length - tolerance
        if whole_member and all(np.allclose(v, vectors[0]) for v in vectors):
            return [(0.0, vectors[0])]
        return list(zip(places, vectors))

    def _linear_force(self, applied_load) -> List[float]:
        """The three components of an ``IfcStructuralLoadLinearForce``."""
        if not applied_load.is_a("IfcStructuralLoadLinearForce"):
            raise ModelExtractionError(
                f"Its applied load is an {applied_load.is_a()}; on a linear or "
                "curve action only linear forces, and configurations of them, "
                "are supported.",
                code="E-LOD-001",
            )
        return self._components(
            applied_load, ("LinearForceX", "LinearForceY", "LinearForceZ")
        )

    def _per_true_length(self, ifc_load, vector: List[float], axis) -> List[float]:
        """Turn a load given per projected length into one per true length.

        With ``ProjectedOrTrue`` PROJECTED_LENGTH (snow on a rafter) the value
        is per length of the member as seen along the load. Only a load in
        global directions can be given that way.
        """
        if getattr(ifc_load, "ProjectedOrTrue", None) != "PROJECTED_LENGTH":
            return vector
        if self._coordinate_system(ifc_load) == "local":
            raise ModelExtractionError(
                "It is given per projected length and in local coordinates; only "
                "a load in global directions can be.",
                code="E-LOD-004",
            )
        force = np.array(vector, dtype=float)
        size = float(np.linalg.norm(force))
        if size < 1e-30:
            return vector
        along = float(np.dot(force / size, axis))
        return [float(v) for v in force * np.sqrt(max(0.0, 1.0 - along**2))]

    def _get_surface_reference(self, ifc_load) -> str:
        """
        Get the surface reference for an area load.

        Args:
            ifc_load: IFC area load entity

        Returns:
            ID of the referenced surface
        """
        # Method 1: Check AssignedToStructuralItem (IFC4 pattern)
        if hasattr(ifc_load, "AssignedToStructuralItem"):
            for rel in ifc_load.AssignedToStructuralItem:
                if rel.is_a("IfcRelConnectsStructuralActivity"):
                    if hasattr(rel, "RelatingElement") and rel.RelatingElement:
                        element = rel.RelatingElement
                        if hasattr(element, "GlobalId"):
                            self.logger.debug(
                                f"Found surface reference via AssignedToStructuralItem: {element.GlobalId}"
                            )
                            return element.GlobalId

        # Method 2: Use inverse relationships to find IfcRelConnectsStructuralActivity
        if hasattr(self.ifc, "get_inverse"):
            inverse_rels = self.ifc.get_inverse(ifc_load)
            for rel in inverse_rels:
                if rel.is_a("IfcRelConnectsStructuralActivity"):
                    if hasattr(rel, "RelatingElement") and rel.RelatingElement:
                        element = rel.RelatingElement
                        if hasattr(element, "GlobalId"):
                            self.logger.debug(
                                f"Found surface reference via inverse relationship: {element.GlobalId}"
                            )
                            return element.GlobalId

        raise ModelExtractionError(
            "It is not assigned to a structural member "
            "(no IfcRelConnectsStructuralActivity).",
            code="E-LOD-003",
        )

    def _extract_load_position(self, ifc_load) -> List[float]:
        """
        Extract the position for a point load.

        The position is the load's own vertex, or the vertex of the item the
        load is assigned to (a point connection). The placement of a member
        is not a position for a load and is not used as one.

        Args:
            ifc_load: IFC point load entity

        Returns:
            [x, y, z] position coordinates in SI units

        Raises:
            ModelExtractionError: If neither gives a position.
        """
        candidates = [(ifc_load, getattr(ifc_load, "PointLocation", None))]
        items = [ifc_load] + [
            rel.RelatingElement
            for rel in getattr(ifc_load, "AssignedToStructuralItem", None) or []
            if getattr(rel, "RelatingElement", None) is not None
        ]
        for item in items:
            # Also one with no type, read from its items (RFEM)
            rep = get_representation(item, "Vertex")
            if rep is not None:
                candidates.extend(
                    (item, getattr(vertex, "VertexGeometry", None))
                    for vertex in rep.Items
                )
        for item, location in candidates:
            coords = getattr(location, "Coordinates", None)
            if coords:
                padded = [float(c) for c in coords] + [0.0, 0.0]
                # A vertex is in the axes of the placement of its own item
                return transform_vectors(
                    [[c * self.length_scale for c in padded[:3]]],
                    get_item_transformation(item, self.length_scale),
                )[0]
        raise ModelExtractionError(
            "Its position cannot be found: it has no vertex of its own and "
            "is not assigned to an item that has one.",
            code="E-LOD-003",
        )

    def _extract_load_line(self, ifc_load) -> Tuple[List[float], List[float]]:
        """
        Extract the start and end positions for a line load.

        They are the ends of the curve member or curve connection the load
        is assigned to. IFC4: a curve action "may be connected with a curve
        member or curve connection"; one on a connection is put on the
        members along it once the model is read (``connection_loads.py``).

        Args:
            ifc_load: IFC line load entity

        Returns:
            Tuple of (start_position, end_position) in SI units

        Raises:
            ModelExtractionError: If the load is not assigned to a curve
                member or curve connection whose ends can be read.
        """
        for rel in getattr(ifc_load, "AssignedToStructuralItem", None) or []:
            item = getattr(rel, "RelatingElement", None)
            endpoints = find_member_endpoints(item, self.length_scale)
            if not endpoints and item is not None:
                endpoints = self._connection_endpoints(item)
            if len(endpoints) >= 2:
                return list(endpoints[0]), list(endpoints[1])
        raise ModelExtractionError(
            "It is not assigned to a curve member or curve connection whose "
            "ends can be read.",
            code="E-LOD-003",
        )

    def _connection_endpoints(self, item) -> List[List[float]]:
        """The ends of a curve connection's edge, in SI units and global axes."""
        if not item.is_a("IfcStructuralCurveConnection"):
            return []
        representation = get_representation(item, "Edge")
        edge = (getattr(representation, "Items", None) or [None])[0]
        if edge is None or not edge.is_a("IfcEdge"):
            return []
        ends = []
        for vertex in (edge.EdgeStart, edge.EdgeEnd):
            coords = getattr(
                getattr(vertex, "VertexGeometry", None), "Coordinates", None
            )
            if not coords:
                return []
            padded = [float(c) * self.length_scale for c in coords] + [0.0, 0.0]
            ends.append(padded[:3])
        return transform_vectors(ends, get_item_transformation(item, self.length_scale))
