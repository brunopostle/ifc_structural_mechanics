"""
Main extractor coordinator for IFC structural analysis models.

This module contains the Extractor class which coordinates the extraction of
structural analysis models from IFC files, using specialized extractors for
different parts of the model.
"""

import logging
import os
import uuid
from typing import Any, Dict, List, Optional, Union

import ifcopenshell
import ifcopenshell.util.unit
import numpy as np

from ..analysis.membranes import loads_across_membranes
from ..domain.structural_model import StructuralModel
from ..utils.error_handling import ModelExtractionError, several_cannot_be_analysed
from ..utils.messages import warning
from ..utils.units import unit_to_si
from .analysis_models import (
    check_loads_on_model,
    choose_analysis_model,
    items_in_no_model,
    model_load_groups,
)
from .connection_loads import place_connection_loads
from .connection_reach import connections_off_members
from .connections_extractor import ConnectionsExtractor
from .eccentricity import apply_eccentricities
from .entity_identifier import (
    is_load_transfer_surface,
    is_structural_connection,
    is_structural_curve_member,
    is_structural_member,
    is_structural_surface_member,
    unplaced_items,
)
from .load_totals import (
    differing_factors,
    load_case_totals,
    load_combination_factors,
    member_masses,
)
from .load_transfer import read_bearing_edges, transfer_loads, transfer_weight
from .loads_extractor import LoadsExtractor
from .members_extractor import MembersExtractor
from .mesh_settings import read_mesh_settings
from .reading import open_ifc
from .response_spectrum import has_response_spectrum, read_response_spectra
from .second_order import read_second_order


def _surface_normal(member) -> Optional[np.ndarray]:
    """The unit normal of a surface member: that of its face, or of its
    outline (Newell's method) when the face gives none."""
    normal = getattr(member, "normal", None)
    if normal is None:
        corners = np.array(member.geometry, dtype=float)
        normal = np.cross(corners, np.roll(corners, -1, axis=0)).sum(axis=0)
    normal = np.array(normal, dtype=float)
    length = float(np.linalg.norm(normal))
    return normal / length if length > 0 else None


def _projected_to_true(force, normal: np.ndarray) -> np.ndarray:
    """A force per projected area as a force per true area: times the cosine
    of the angle between it and the face's normal."""
    force = np.asarray(force, dtype=float)
    size = float(np.linalg.norm(force))
    if size > 0:
        return force * abs(float(np.dot(force / size, normal)))
    return force


def _per_true_area(model: StructuralModel) -> None:
    """Turn area loads given per projected area into loads per true area.

    A load per projected area (``ProjectedOrTrue`` PROJECTED_LENGTH), as
    snow on a pitched roof is given per plan area, is per area of the face
    as seen along the load: per true area it is that times the cosine of the
    angle between the load and the face's normal. Line loads are made per
    true length as they are read (``LoadsExtractor._per_true_length()``).
    """
    members = {m.id: m for m in model.members if m.entity_type == "surface"}
    members.update({s.id: s for s in model.load_transfer_surfaces})
    for group in model.load_groups:
        for load in group.loads:
            if not getattr(load, "per_projected_area", False):
                continue
            member = members.get(load.surface_reference)
            normal = _surface_normal(member) if member is not None else None
            if normal is None:
                raise ModelExtractionError(
                    f"Load {getattr(load, 'action_id', None) or load.id} cannot be "
                    "analysed. It is given per projected area, and the face of "
                    f"its member {load.surface_reference} has no normal to "
                    "project it with.",
                    code="E-LOD-004",
                    ifc_guids=[load.surface_reference],
                )
            load.magnitude = _projected_to_true(load.get_force_vector(), normal)
            if getattr(load, "bilinear", None):
                # The plane through the values is still the load per true
                # area when every value is turned by the same cosine
                cosines = {
                    round(abs(float(np.dot(vector, normal))) / size, 9)
                    for _, vector in load.bilinear
                    if (size := float(np.linalg.norm(vector))) > 0
                }
                if len(cosines) > 1:
                    raise ModelExtractionError(
                        f"Load {load.id} cannot be analysed. It is given per "
                        "projected area, with values at different angles to "
                        f"the face of its member {load.surface_reference}: per "
                        "true area it would not vary linearly over the face.",
                        code="E-LOD-004",
                        ifc_guids=[load.id, load.surface_reference],
                    )
                load.bilinear = [
                    (place, _projected_to_true(vector, normal))
                    for place, vector in load.bilinear
                ]
            # Each load once, though it may be in several groups
            load.per_projected_area = False


def _check_pin_jointed_members(model: StructuralModel) -> List[ModelExtractionError]:
    """The errors of each bar a connection holds in bending.

    A PIN_JOINED_MEMBER, TENSION_MEMBER or COMPRESSION_MEMBER carries axial
    force only. It is analysed as a beam, which is
    right when every connection along it releases both its bending rotations,
    and another structure when one does not (``E-IFC-007``). Rotation about
    the bar's own axis may be held.
    """
    errors = []
    for member in model.members:
        if not getattr(member, "pin_jointed", False):
            continue
        guid = member.ifc_guid or member.id
        kind = f"{member.carries or 'pin_joined'}_member".upper()
        along = np.array(member.geometry[-1], dtype=float) - np.array(
            member.geometry[0], dtype=float
        )
        along /= np.linalg.norm(along)
        holding = []
        for connection in model.connections:
            if member.id not in connection.connected_members:
                continue
            released = connection.released_dofs_by_member.get(guid, [])
            axes = connection.release_axes_by_member.get(guid) or np.eye(3)
            held = [axes[dof - 4] for dof in (4, 5, 6) if dof not in released]
            if any(np.linalg.norm(np.cross(along, axis)) > 1e-6 for axis in held):
                holding.append(connection.ifc_guid or connection.id)
        if holding:
            errors.append(
                ModelExtractionError(
                    f"Member {guid} cannot be analysed. Its PredefinedType is "
                    f"{kind}, which carries axial force only, but "
                    f"connection(s) {', '.join(holding)} hold it in bending: release "
                    "its rotations in the AppliedCondition of its "
                    "IfcRelConnectsStructuralMember there.",
                    code="E-IFC-007",
                    ifc_guids=[guid, *holding],
                )
            )
    return errors


class Extractor:
    """
    Coordinator for extracting a complete structural model from an IFC file.

    This class orchestrates the extraction process using specialized extractors
    for different parts of the structural model (members, connections, loads, etc.).
    """

    def __init__(self, ifc_file: Union[str, ifcopenshell.file]):
        """
        Initialize an Extractor.

        Args:
            ifc_file: Path to an IFC file or an ifcopenshell.file object

        Raises:
            ValueError: If ifc_file is invalid
            FileNotFoundError: If the IFC file does not exist
        """
        self.logger = logging.getLogger(__name__)
        # What the analysis will not do exactly as the file says. They end
        # up in ``model.analysis_warnings`` and from there in the results
        # Warnings for the results (``utils.messages.warning``)
        self.warnings: List[Dict[str, Any]] = []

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

        # Get unit scale factors for different unit types
        self.unit_scales = self._get_unit_scales()

        # Initialize specialized extractors with unit scales
        self.members_extractor = MembersExtractor(self.ifc, self.unit_scales)
        self.connections_extractor = ConnectionsExtractor(self.ifc, self.unit_scales)
        self.loads_extractor = LoadsExtractor(self.ifc, self.unit_scales)

    def _get_unit_scales(self) -> Dict[str, float]:
        """
        Calculate unit scale factors for different unit types.

        Returns:
            Dict[str, float]: Dictionary of unit scale factors
        """
        unit_scales = {}

        for unit_type in (
            "LENGTHUNIT",
            "FORCEUNIT",
            "PRESSUREUNIT",
            "MASSUNIT",
            "PLANEANGLEUNIT",
            "THERMODYNAMICTEMPERATUREUNIT",
            "AREAUNIT",
        ):
            try:
                # An area has a unit of its own: Bonsai's default project has
                # lengths in millimetres and areas in square metres. A file
                # that declares none has no scale here, see MembersExtractor.
                if (
                    unit_type == "AREAUNIT"
                    and not ifcopenshell.util.unit.get_project_unit(self.ifc, unit_type)
                ):
                    continue
                scale = ifcopenshell.util.unit.calculate_unit_scale(self.ifc, unit_type)
            except ModelExtractionError:
                raise
            except Exception as error:
                raise ModelExtractionError(
                    f"The {unit_type} of the IFC file cannot be worked out, so "
                    f"its values cannot be converted: {error}",
                    code="E-IFC-004",
                ) from error
            unit_scales[unit_type] = scale
            self.logger.info(f"Unit scale for {unit_type}: {scale}")

        # A mass in kilograms: IfcOpenShell's scales are to grams, which makes
        # a kilogram 1000 and a pound 453.6 (unit_to_si works in kilograms)
        mass_unit = ifcopenshell.util.unit.get_project_unit(self.ifc, "MASSUNIT")
        if mass_unit is not None:
            unit_scales["MASSUNIT"] = unit_to_si(mass_unit)

        # Derived units as the file declares them, which need not be made of its
        # length and mass units. Each extractor says what none declared means.
        for unit_type in (
            "MASSDENSITYUNIT",
            "MOMENTOFINERTIAUNIT",
            "LINEARFORCEUNIT",
            "PLANARFORCEUNIT",
            "TORQUEUNIT",
            "LINEARMOMENTUNIT",
            "MODULUSOFELASTICITYUNIT",
            "SHEARMODULUSUNIT",
            "THERMALEXPANSIONCOEFFICIENTUNIT",
            "LINEARSTIFFNESSUNIT",
            "ROTATIONALSTIFFNESSUNIT",
            "MODULUSOFLINEARSUBGRADEREACTIONUNIT",
            "MODULUSOFROTATIONALSUBGRADEREACTIONUNIT",
            "MODULUSOFSUBGRADEREACTIONUNIT",
        ):
            try:
                unit = ifcopenshell.util.unit.get_project_unit(self.ifc, unit_type)
                if unit:
                    unit_scales[unit_type] = unit_to_si(unit)
            except Exception as error:
                raise ModelExtractionError(
                    f"The {unit_type} of the IFC file cannot be worked out, so "
                    f"its values cannot be converted: {error}",
                    code="E-IFC-004",
                ) from error

        # Warn when the model is not in SI base units so engineers know
        # their values will be scaled. Most structural tools use metres, but
        # some Bonsai/Revit workflows default to millimetres.
        _si_labels = {
            "LENGTHUNIT": "m",
            "FORCEUNIT": "N",
            "PRESSUREUNIT": "Pa",
            "MASSUNIT": "kg",
        }
        for unit_type, si_label in _si_labels.items():
            scale = unit_scales.get(unit_type, 1.0)
            if abs(scale - 1.0) > 1e-9:
                self.logger.warning(
                    f"Non-SI {unit_type} detected (scale = {scale}). "
                    f"Values from IFC are multiplied by {scale} to convert to {si_label}. "
                    f"If your model was created in mm, ensure all geometry and property "
                    f"values are consistent."
                )

        return unit_scales

    def extract_model(
        self,
        model_id: Optional[str] = None,
        name: Optional[str] = None,
        analysis_model: Optional[str] = None,
    ) -> StructuralModel:
        """
        Extract a complete structural model from the IFC file.

        Args:
            model_id: Optional ID for the model (will be generated if not provided)
            name: Optional name for the model (will be extracted from IFC if not provided)
            analysis_model: The GlobalId or Name of the
                ``IfcStructuralAnalysisModel`` to analyse; needed when the
                file has several (``analysis_models.py``).

        Returns:
            A complete StructuralModel containing all extracted information

        Raises:
            ModelExtractionError: ``E-IFC-008`` for an analysis model that
                is not chosen or not found; ``E-LOD-011`` for a load of the
                model on an item outside it. Members, connections and loads
                that cannot be analysed are each read first, and raised
                together (``E-IFC-012``, ``several_cannot_be_analysed()``)
                when there are several.
        """
        self.logger.info("Extracting complete structural model")
        # What cannot be analysed, every one of it before raising (94g.45)
        errors: List[ModelExtractionError] = []

        # Find structural analysis model in IFC
        analysis_models = list(self.ifc.by_type("IfcStructuralAnalysisModel"))
        if analysis_model is not None and not analysis_models:
            raise ModelExtractionError(
                f"The analysis model {analysis_model!r} was asked for, and the "
                "file has no structural analysis model.",
                code="E-IFC-008",
            )

        if analysis_models:
            analysis_model = choose_analysis_model(analysis_models, analysis_model)
            scope = model_load_groups(self.ifc, analysis_model, analysis_models)
            check_loads_on_model(self.ifc, analysis_model, scope)
            self.loads_extractor.load_group_scope = scope
            loose = items_in_no_model(self.ifc, analysis_models)
            if loose:
                guids = [item.GlobalId for item in loose]
                names = ", ".join(
                    f"{item.is_a()} {item.GlobalId}"
                    + (f" ({item.Name})" if item.Name else "")
                    for item in loose[:3]
                )
                self.warnings.append(
                    warning(
                        "W-IFC-009",
                        f"{len(loose)} structural item(s) are in no structural "
                        f"analysis model and are left out: {names}"
                        f"{', ...' if len(loose) > 3 else ''}.",
                        ifc_guids=guids,
                    )
                )
            unplaced = unplaced_items(self.ifc)
            if unplaced:
                guids = [item.GlobalId for item in unplaced]
                self.warnings.append(
                    warning(
                        "W-IFC-007",
                        f"{len(unplaced)} structural item(s) have no "
                        f"ObjectPlacement ({', '.join(guids[:3])}"
                        f"{', ...' if len(guids) > 3 else ''}); their "
                        "coordinates are read in the axes of their analysis "
                        "model's SharedPlacement, which is not the project's.",
                        ifc_guids=guids,
                    )
                )
            model = StructuralModel(
                model_id or analysis_model.GlobalId,
                name or analysis_model.Name or "Structural Analysis Model",
            )
            self._extract_items_from_analysis_model(analysis_model, model, errors)
        else:
            self.warnings.append(
                warning(
                    "W-IFC-010",
                    "The file has no structural analysis model: every "
                    "structural member, connection and load group in it is "
                    "analysed together.",
                )
            )
            model = StructuralModel(
                model_id or self._generate_model_id(),
                name or self._extract_model_name() or "Structural Analysis Model",
            )
            self._extract_items_directly(model, errors)

        errors.extend(_check_pin_jointed_members(model))
        off_members = connections_off_members(model, self.ifc)
        if off_members is not None:
            errors.append(off_members)
        if errors:
            # The loads are read from the file alone: theirs are listed too,
            # without what follows from a model with members left out
            self._collect_load_errors(self.loads_extractor.extract_load_groups, errors)
            raise several_cannot_be_analysed(errors)
        # Before the loads: a load on the part of a member cut away is off it
        self.warnings.extend(
            apply_eccentricities(self.ifc, model, self.members_extractor.length_scale)
        )
        self._collect_load_errors(lambda: self._extract_loads_for_model(model), errors)
        if errors:
            raise several_cannot_be_analysed(errors)
        # Before load-transfer surfaces: their loads are on no connection
        place_connection_loads(model)
        _per_true_area(model)
        read_bearing_edges(self.ifc, model, self.connections_extractor)
        transfer_loads(model)
        errors.extend(loads_across_membranes(model))
        if errors:
            raise several_cannot_be_analysed(errors)
        transfer_weight(model)
        # Apart from LoadsExtractor, to compare with what the solver is given
        model.ifc_load_totals = load_case_totals(self.ifc, model, self.unit_scales)
        model.ifc_member_masses = member_masses(model)
        model.ifc_combination_factors = load_combination_factors(self.ifc, model)
        self._check_combination_factors(model)
        model.mesh_settings, mesh_warnings = read_mesh_settings(
            self.ifc, analysis_model, self.unit_scales.get("LENGTHUNIT", 1.0)
        )
        self.warnings.extend(mesh_warnings)
        read_second_order(self.ifc, model, self.unit_scales.get("LENGTHUNIT", 1.0))
        read_response_spectra(self.ifc, model, self.unit_scales.get("LENGTHUNIT", 1.0))
        self._pass_on_warnings(model)
        return model

    def _check_combination_factors(self, model: StructuralModel) -> None:
        """Warn of the load combinations whose factors, read again, are not
        those their results are added up with (``W-LOD-017``)."""
        off = []
        for combination in model.load_combinations:
            read = model.ifc_combination_factors.get(combination.id, {})
            cases = differing_factors(combination.load_groups, read)
            if cases:
                off.append((combination, cases, read))
        if not off:
            return
        combination, cases, read = off[0]
        case = cases[0]
        self.warnings.append(
            warning(
                "W-LOD-017",
                f"{len(off)} load combination(s) are added up with factors that "
                "are not those the file gives when read again: the first is "
                f"{combination.name} ({combination.id}), load case {case} "
                f"{float(combination.load_groups.get(case, 0.0)):g} for the "
                f"file's {read.get(case, 0.0):g}.",
                ifc_guids=sorted(
                    {c.id for c, _, _ in off}
                    | {case for _, differ, _ in off for case in differ}
                ),
            )
        )

    # What each derived unit that depends on the length unit is used for, and
    # how one the file does not declare is read, from its length unit ``L``
    # and force unit ``F`` (94g.25). A moment per length (LINEARMOMENTUNIT)
    # does not depend on the length unit, nor does a rotational stiffness
    # along an edge. A rotational stiffness is per radian whatever the plane
    # angle unit, as ifcopenshell.util.unit reads it (#10628).
    _UNDECLARED_UNITS = {
        "LINEARFORCEUNIT": ("line loads", "{F}/{L}"),
        "PLANARFORCEUNIT": ("area loads", "{F}/{L}²"),
        "TORQUEUNIT": ("point moments", "{F}·{L}"),
        "LINEARSTIFFNESSUNIT": ("point support translational stiffnesses", "{F}/{L}"),
        "ROTATIONALSTIFFNESSUNIT": (
            "point support rotational stiffnesses",
            "{F}·{L}/rad",
        ),
        "MODULUSOFLINEARSUBGRADEREACTIONUNIT": (
            "line support translational stiffnesses",
            "{F}/{L}²",
        ),
        "MODULUSOFSUBGRADEREACTIONUNIT": ("surface support stiffnesses", "{F}/{L}³"),
    }

    def _unit_symbol(self, unit_type: str, default: str) -> str:
        """The symbol of a project unit, ``default`` if the file declares none."""
        unit = ifcopenshell.util.unit.get_project_unit(self.ifc, unit_type)
        if not unit:
            return default
        return ifcopenshell.util.unit.get_unit_symbol(unit) or unit.Name

    def _undeclared_unit_warnings(self) -> List[Dict[str, Any]]:
        """``W-IFC-005`` if values were read in units the file leaves open.

        IFC does not say what a derived unit the file does not declare means.
        It is taken as made of the length and force units, which is what the
        file's author meant only by chance when lengths are not in metres:
        Bonsai's default project has millimetres and declares no unit for
        loads, so 5000 meant as 5 kN/m² is read as 5000 N/mm² (94g.32).
        """
        if abs(self.unit_scales.get("LENGTHUNIT", 1.0) - 1.0) < 1e-9:
            return []
        found: Dict[str, List[str]] = {}
        for extractor in (self.loads_extractor, self.connections_extractor):
            for unit_type, guids in getattr(extractor, "undeclared_units", {}).items():
                listed = found.setdefault(unit_type, [])
                listed.extend(g for g in guids if g not in listed)
        if not found:
            return []
        symbols = {
            "L": self._unit_symbol("LENGTHUNIT", "m"),
            "F": self._unit_symbol("FORCEUNIT", "N"),
        }
        parts, guids = [], []
        for unit_type, (kind, unit) in self._UNDECLARED_UNITS.items():
            if unit_type not in found:
                continue
            ids = found[unit_type]
            parts.append(
                f"{kind} as {unit.format(**symbols)} ({unit_type}; {len(ids)}, "
                f"first {', '.join(ids[:3])})"
            )
            guids.extend(g for g in ids if g not in guids)
        return [
            warning(
                "W-IFC-005",
                f"The file's lengths are in {symbols['L']} and it declares no unit "
                f"for some of the values it gives, which are read in units made of "
                f"its length and force units: {'; '.join(parts)}. Declare those "
                "units to make the file say what it means.",
                ifc_guids=guids,
            )
        ]

    def _single_unit_derived_unit_warnings(self) -> List[Dict[str, Any]]:
        """``W-IFC-006`` for derived units that are one unit to the power one.

        IFC forbids them (``IfcDerivedUnit`` WR1), but they say plainly what
        they mean, so each is read as the unit it is made of. Constructivity
        writes its moduli so (``portal_01``: psi for MODULUSOFELASTICITYUNIT).
        """
        found = [
            unit
            for unit in self.ifc.by_type("IfcDerivedUnit")
            if len(unit.Elements) == 1 and unit.Elements[0].Exponent == 1
        ]
        if not found:
            return []
        parts = []
        for unit in found:
            named = unit.Elements[0].Unit
            unit_type = (
                unit.UserDefinedType
                if unit.UnitType == "USERDEFINED" and unit.UserDefinedType
                else unit.UnitType
            )
            symbol = ifcopenshell.util.unit.get_unit_symbol(named) or named.Name
            parts.append(f"{unit_type} (#{unit.id()}) as {symbol}")
        return [
            warning(
                "W-IFC-006",
                f"The file has {len(found)} derived unit(s) made of a single unit "
                f"to the power one, which IFC does not allow (IfcDerivedUnit WR1); "
                f"each is read as that unit: {'; '.join(parts)}.",
            )
        ]

    def _pass_on_warnings(self, model: StructuralModel) -> None:
        """Put the extractors' warnings where the results pick them up."""
        messages = (
            list(self.warnings)
            + self._undeclared_unit_warnings()
            + self._single_unit_derived_unit_warnings()
        )
        for extractor in (
            self.members_extractor,
            self.connections_extractor,
            self.loads_extractor,
        ):
            messages.extend(getattr(extractor, "warnings", None) or [])
        if not hasattr(model, "analysis_warnings"):
            model.analysis_warnings = []
        seen = {recorded["message"] for recorded in model.analysis_warnings}
        for found in messages:
            if found["message"] in seen:
                continue
            seen.add(found["message"])
            self.logger.warning(f"[{found['code']}] {found['message']}")
            model.analysis_warnings.append(found)

    def _collect_load_errors(self, read, errors: List[ModelExtractionError]) -> None:
        """Read loads, adding an error to *errors* for each load that cannot be
        analysed, and the error of a problem that stops the reading."""
        self.loads_extractor.errors = errors
        try:
            read()
        except ModelExtractionError as error:
            errors.append(error)
        finally:
            self.loads_extractor.errors = None

    def _add_item(self, item, model, errors: List[ModelExtractionError]) -> None:
        """Add the member or connection an IFC entity describes, or its error."""
        try:
            if is_structural_member(item):
                self._add_member(item, model)
            elif is_structural_connection(item):
                connection = self.connections_extractor.extract_connection(item)
                if connection is not None:
                    model.add_connection(connection)
        except ModelExtractionError as error:
            errors.append(error)

    def _add_member(self, entity, model) -> None:
        """Add the member an IFC entity describes; an error if it cannot be."""
        if is_load_transfer_surface(entity):
            model.add_load_transfer_surface(
                self.members_extractor._create_load_transfer_surface(entity)
            )
        elif is_structural_curve_member(entity):
            model.add_member(self.members_extractor._create_curve_member(entity))
        elif is_structural_surface_member(entity):
            model.add_member(self.members_extractor._create_surface_member(entity))

    def _extract_items_from_analysis_model(self, analysis_model, model, errors):
        """
        Extract structural items from an analysis model by traversing its groups.

        Args:
            analysis_model: The IfcStructuralAnalysisModel entity
            model: The domain model to populate
            errors: Gets the error of each member or connection of the model
                that cannot be analysed. Loads are read with their load groups.
        """
        for group in analysis_model.IsGroupedBy:
            for item in getattr(group, "RelatedObjects", None) or []:
                self._add_item(item, model, errors)

        self.logger.info(f"Added {len(model.members)} structural members to the model")
        self.logger.info(
            f"Added {len(model.connections)} structural connections to the model"
        )

    def _extract_items_directly(self, model, errors):
        """
        Every structural item of a file with no analysis model (``W-IFC-010``).

        Args:
            model: The domain model to populate
            errors: Gets the error of each member or connection that cannot
                be analysed.
        """
        for entity_type in ("IfcStructuralCurveMember", "IfcStructuralSurfaceMember"):
            for entity in self.ifc.by_type(entity_type):
                self._add_item(entity, model, errors)
        self.logger.info(f"Added {len(model.members)} structural members to the model")

        for entity_type in (
            "IfcStructuralPointConnection",
            "IfcStructuralCurveConnection",
            "IfcStructuralSurfaceConnection",
        ):
            for entity in self.ifc.by_type(entity_type):
                self._add_item(entity, model, errors)
        self.logger.info(
            f"Added {len(model.connections)} structural connections to the model"
        )

    def _extract_loads_for_model(self, model):
        """
        Extract loads, load groups, and load combinations for the model.

        Args:
            model: The domain model to populate with loads and load groups

        Raises:
            ModelExtractionError: If a load of a group cannot be analysed.
        """
        load_groups = self.loads_extractor.extract_load_groups()
        for group in load_groups:
            # The weight of the members is a load too (SelfWeightCoefficients)
            # and so is an earthquake, which has no loads (40dt.1)
            if group.has_actions or has_response_spectrum(self.ifc.by_guid(group.id)):
                model.add_load_group(group)

        grouped = {
            load.action_id or load.id for group in load_groups for load in group.actions
        }
        # A load of a load group of another analysis model is that model's
        loose = [
            action
            for action in self.ifc.by_type("IfcStructuralAction")
            if action.GlobalId not in grouped
            and not (
                self.loads_extractor.load_group_scope is not None
                and any(
                    rel.is_a("IfcRelAssignsToGroup")
                    and rel.RelatingGroup.is_a("IfcStructuralLoadGroup")
                    for rel in action.HasAssignments or []
                )
            )
        ]
        if loose:
            self.warnings.append(
                warning(
                    "W-LOD-002",
                    f"{len(loose)} load(s) of the file belong to no load group or "
                    "load case and are not applied (the first is "
                    f"{loose[0].GlobalId}).",
                    ifc_guids=[action.GlobalId for action in loose],
                )
            )

        for combo in self.loads_extractor.extract_load_combinations():
            model.add_load_combination(combo)
            # A combination may name a group that has no loads of its own
            for group_id in combo.load_groups:
                if model.get_load_group(group_id) is None:
                    for group in load_groups:
                        if group.id == group_id:
                            model.add_load_group(group)
                            break

        self.logger.info(f"Added {len(model.load_groups)} load groups to the model")
        self.logger.info(
            f"Added {len(model.load_combinations)} load combinations to the model"
        )

    def _generate_model_id(self) -> str:
        """
        Generate a unique ID for the model.

        Returns:
            A unique ID string
        """
        return str(uuid.uuid4())

    def _extract_model_name(self) -> Optional[str]:
        """
        Extract a name for the model from the IFC file.

        Returns:
            A name string or None if extraction fails
        """
        # Try to get name from project
        projects = list(self.ifc.by_type("IfcProject"))
        if projects and hasattr(projects[0], "Name") and projects[0].Name:
            return projects[0].Name

        # Try to get name from the filename
        if hasattr(self.ifc, "wrapped_data") and hasattr(
            self.ifc.wrapped_data, "filename"
        ):
            filename = self.ifc.wrapped_data.filename
            return os.path.splitext(os.path.basename(filename))[0]

        return None


def extraction_findings(ifc_file: ifcopenshell.file) -> List[Dict[str, Any]]:
    """What ``analyze`` would stop on as it reads the file, without meshing.

    Each analysis model is read as ``analyze`` reads it (the whole file when
    there is none), and each error found is one finding, the parts of an
    ``E-IFC-012`` each their own (``ifc-analysis check``, 94g.51).

    Args:
        ifc_file: The opened file.

    Returns:
        Entries in the form of ``result["errors"]``, with the analysis model's
        Name (else GlobalId) under ``analysis_model`` when the file has any;
        an error found in several models is listed once.
    """
    models = list(ifc_file.by_type("IfcStructuralAnalysisModel"))
    found: Dict[tuple, Dict[str, Any]] = {}
    for model in models or [None]:
        try:
            Extractor(ifc_file).extract_model(
                analysis_model=model.GlobalId if model is not None else None
            )
        except ModelExtractionError as error:
            for part in error.errors or [error]:
                key = (part.code, part.message)
                if key in found:
                    continue
                entry = {
                    "code": part.code,
                    "message": str(part),
                    "ifc_guids": list(part.ifc_guids),
                    "severity": "critical",
                }
                if model is not None:
                    entry["analysis_model"] = model.Name or model.GlobalId
                found[key] = entry
    return list(found.values())
