"""Which load cases are an earthquake given as a response spectrum (40dt.1).

IFC has load cases for an earthquake (``ActionSource`` ``EARTHQUAKE_E``) and
nothing for a spectrum, so it is in a property set, ``BBIM_ResponseSpectrum``,
on an ``IfcStructuralLoadCase`` with no loads, one for each direction. The
load combinations refer to that load case as to any other (ISM #6). The
spectrum is data: no design code is in here, and a behaviour factor, a ground
type or an importance class is in the accelerations or is not there.

- ``Spectrum`` (``IfcPropertyTableValue``): periods (``IfcTimeMeasure``)
  against accelerations (``IfcAccelerationMeasure``), rising periods, straight
  lines between them.
- ``Direction`` (``IfcLabel``): ``X``, ``Y`` or ``Z``, a global axis.
- ``CombinationRule`` (``IfcLabel``): ``CQC`` or ``SRSS``.
- ``DampingRatio`` (``IfcRatioMeasure``): of every mode, needed by ``CQC``.
- ``ResidualMass`` (``IfcBoolean``, optional): add the mass the modes found do
  not move, as a static load at the acceleration of the first period.
"""

from typing import Any, Dict, List, Optional, Tuple

import ifcopenshell.util.unit

from ..domain.response_spectrum import DIRECTIONS, RULES, ResponseSpectrum
from ..utils.error_handling import ModelExtractionError
from ..utils.units import unit_to_si
from .second_order import _named, _properties

PSET = "BBIM_ResponseSpectrum"
_SETTINGS = (
    "Spectrum",
    "Direction",
    "CombinationRule",
    "DampingRatio",
    "ResidualMass",
)
_RATIO = ("IfcRatioMeasure", "IfcNormalisedRatioMeasure", "IfcPositiveRatioMeasure")


def has_response_spectrum(entity: Any) -> bool:
    """Whether a load case is an earthquake given as a response spectrum."""
    return _properties(entity, PSET) is not None


def _refuse(entity: Any, message: str) -> ModelExtractionError:
    return ModelExtractionError(
        f"{PSET} of {_named(entity)}: {message}",
        code="E-EQK-001",
        ifc_guids=[entity.GlobalId],
    )


def _scale(ifc: Any, given: Any, unit_type: str, undeclared: float) -> float:
    """What a value is multiplied by to be in SI: the table's own unit, else
    the project's, else *undeclared*."""
    unit = given or ifcopenshell.util.unit.get_project_unit(ifc, unit_type)
    return unit_to_si(unit) if unit else undeclared


def _points(
    ifc: Any, entity: Any, prop: Any, length_scale: float
) -> List[Tuple[float, float]]:
    if prop is None or not prop.is_a("IfcPropertyTableValue"):
        given = "missing" if prop is None else f"an {prop.is_a()}"
        raise _refuse(
            entity,
            f"Spectrum is {given}; it must be an IfcPropertyTableValue of "
            "periods (IfcTimeMeasure) and accelerations "
            "(IfcAccelerationMeasure).",
        )
    periods = list(prop.DefiningValues or ())
    accelerations = list(prop.DefinedValues or ())
    if len(periods) != len(accelerations) or len(periods) < 2:
        raise _refuse(
            entity,
            f"Spectrum has {len(periods)} period(s) and {len(accelerations)} "
            "acceleration(s); it needs as many of one as of the other, and "
            "two at least.",
        )
    for values, measure in (
        (periods, "IfcTimeMeasure"),
        (accelerations, "IfcAccelerationMeasure"),
    ):
        other = next((v.is_a() for v in values if v.is_a() != measure), None)
        if other is not None:
            raise _refuse(entity, f"Spectrum has an {other} for an {measure}.")
    interpolation = getattr(prop, "CurveInterpolation", None)
    if interpolation not in (None, "LINEAR", "NOTDEFINED"):
        raise _refuse(
            entity,
            f"Spectrum has CurveInterpolation {interpolation}; only straight "
            "lines between its points (LINEAR) are read. Give more points.",
        )
    time = _scale(ifc, prop.DefiningUnit, "TIMEUNIT", 1.0)
    # As any derived unit a file does not declare: of its own length unit
    acceleration = _scale(ifc, prop.DefinedUnit, "ACCELERATIONUNIT", length_scale)
    points = [
        (float(t.wrappedValue) * time, float(a.wrappedValue) * acceleration)
        for t, a in zip(periods, accelerations)
    ]
    if points[0][0] < 0.0 or any(b[0] <= a[0] for a, b in zip(points, points[1:])):
        raise _refuse(entity, "the periods of Spectrum must rise from 0 or more.")
    if min(a for _, a in points) < 0.0 or max(a for _, a in points) <= 0.0:
        raise _refuse(
            entity, "the accelerations of Spectrum must be 0 or more, and not all 0."
        )
    return points


def _label(entity: Any, props: Dict[str, Any], name: str, allowed: Tuple) -> str:
    value = getattr(props.get(name), "NominalValue", None)
    text = getattr(value, "wrappedValue", None)
    if text not in allowed:
        raise _refuse(
            entity,
            f"{name} is {'missing' if value is None else repr(text)}; it must "
            f"be {' or '.join(allowed)}.",
        )
    return str(text)


def _spectrum(ifc: Any, entity: Any, length_scale: float) -> ResponseSpectrum:
    props = _properties(entity, PSET) or {}
    unknown = sorted(set(props) - set(_SETTINGS))
    if unknown:
        raise _refuse(
            entity,
            f"{', '.join(unknown)} is not one of its settings: "
            + ", ".join(_SETTINGS)
            + ".",
        )
    points = _points(ifc, entity, props.get("Spectrum"), length_scale)
    direction = _label(entity, props, "Direction", DIRECTIONS)
    rule = _label(entity, props, "CombinationRule", RULES)
    damping: Optional[float] = None
    value = getattr(props.get("DampingRatio"), "NominalValue", None)
    if value is not None:
        damping = (
            float(value.wrappedValue)
            if value.is_a() in _RATIO and 0.0 < float(value.wrappedValue) < 1.0
            else None
        )
        if damping is None:
            raise _refuse(
                entity,
                f"DampingRatio is {value.is_a()}({value.wrappedValue}); it must "
                "be a ratio (IfcRatioMeasure) between 0 and 1.",
            )
    elif rule == "CQC":
        raise _refuse(
            entity, "DampingRatio is missing, and CQC needs the damping of the modes."
        )
    residual = False
    if "ResidualMass" in props:
        value = props["ResidualMass"].NominalValue
        if value is None or value.is_a() != "IfcBoolean":
            raise _refuse(entity, "ResidualMass must be an IfcBoolean.")
        residual = bool(value.wrappedValue)
    return ResponseSpectrum(points, direction, rule, damping, residual)


def read_response_spectra(ifc: Any, model: Any, length_scale: float = 1.0) -> None:
    """Give each load case of ``model`` that is an earthquake its
    ``response_spectrum`` (``ResponseSpectrum``).

    Args:
        ifc: The IFC file.
        model: The ``StructuralModel`` read from it.
        length_scale: Metres per unit of the file's length unit.

    Raises:
        ModelExtractionError: ``E-EQK-001`` for a spectrum that cannot be
            read, on something other than a load case, or on one with loads;
            ``E-EQK-002`` for an earthquake in a load combination analysed to
            second order.
    """
    groups = {group.id: group for group in model.load_groups if group.is_load_case}
    earthquakes = {}
    for entity in ifc.by_type("IfcObject"):
        if not has_response_spectrum(entity):
            continue
        if not entity.is_a("IfcStructuralLoadGroup") or (
            not entity.is_a("IfcStructuralLoadCase")
            and entity.PredefinedType != "LOAD_CASE"
        ):
            raise _refuse(entity, "it is for a load case (IfcStructuralLoadCase).")
        group = groups.get(entity.GlobalId)
        if group is None:
            # Another analysis model's
            continue
        if group.has_actions:
            raise _refuse(
                entity,
                "the load case has loads as well. An earthquake is a load case "
                "of its own; a load combination adds the others to it.",
            )
        group.response_spectrum = _spectrum(ifc, entity, length_scale)
        earthquakes[group.id] = group
    for combination in model.load_combinations:
        if getattr(combination, "second_order", None) is None:
            continue
        named = [g for g in combination.load_groups if g in earthquakes]
        if named:
            raise ModelExtractionError(
                f"Load combination {combination.name} ({combination.id}) is "
                "analysed to second order and includes the earthquake "
                f"{earthquakes[named[0]].name}: the results of a response "
                "spectrum are magnitudes added to a linear analysis's, and "
                "there is no state of the structure to solve for.",
                code="E-EQK-002",
                ifc_guids=[combination.id, *named],
            )
