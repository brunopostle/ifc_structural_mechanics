"""Load cases and combinations analysed to second order (cmk6).

BBIM_SecondOrder on the load group, and imperfection groups with
BBIM_Imperfection that it groups, on real files written by ``plane_model``.
"""

import ifcopenshell
import pytest

from ifc_structural_mechanics.analysis.second_order import second_order_sets
from ifc_structural_mechanics.ifc.extractor import Extractor
from ifc_structural_mechanics.utils.error_handling import (
    AnalysisError,
    ModelExtractionError,
)
from tests.helpers import plane_model, second_order


def _column(tmp_path, **kwargs):
    """A column with its load case alone in a combination, ``ULS``."""
    kwargs.setdefault("combinations", {"ULS": {"Load": 1.0}})
    return plane_model(
        str(tmp_path / "column.ifc"),
        {"a": (0.0, 0.0), "b": (0.0, 3.0)},
        [("a", "b")],
        {
            "a": (True, True, True, False, False, True),
            "b": (True, True, False, False, False, False),
        },
        {"b": (0.0, -1000.0)},
        hinged=False,
        **kwargs,
    )


def _extract(path):
    return Extractor(path).extract_model()


def _load_case(model):
    (case,) = [g for g in model.load_groups if g.is_load_case]
    return case


def _combination(model):
    (combination,) = model.load_combinations
    return combination


def _edit(path, change):
    """Change the file in place: ``change(ifc)``."""
    ifc = ifcopenshell.open(path)
    change(ifc)
    ifc.write(path)
    return path


def _value(ifc, name):
    (prop,) = [p for p in ifc.by_type("IfcPropertySingleValue") if p.Name == name]
    return prop


def test_sway_and_bow_of_a_combination(tmp_path):
    path = second_order(
        _column(tmp_path), "ULS", sway=(0.005, -0.002), bows=[(0.002, 2, None)]
    )
    settings = _combination(_extract(path)).second_order
    assert settings.sway == (0.005, -0.002)
    (bow,) = settings.bows
    assert (bow.ratio, bow.axis) == (0.002, 2)
    ifc = ifcopenshell.open(path)
    (member,) = ifc.by_type("IfcStructuralCurveMember")
    assert bow.members == [member.GlobalId]


def test_a_buckling_mode_in_the_file_length_unit(tmp_path):
    """BucklingAmplitude is a length in the file's unit; BucklingMode is 1
    when not given."""
    path = second_order(_column(tmp_path), "ULS", buckling=(None, 0.012))
    settings = _combination(_extract(path)).second_order
    assert (settings.buckling_mode, settings.buckling_amplitude) == (1, 0.012)
    assert settings.imperfect

    def millimetres(ifc):
        (unit,) = [u for u in ifc.by_type("IfcSIUnit") if u.UnitType == "LENGTHUNIT"]
        unit.Prefix = "MILLI"
        _value(ifc, "BucklingAmplitude").NominalValue = ifc.createIfcLengthMeasure(
            -12.0
        )
        ifc.createIfcPropertySingleValue(
            "BucklingMode", None, ifc.createIfcInteger(3), None
        )
        (pset,) = [
            p for p in ifc.by_type("IfcPropertySet") if p.Name == "BBIM_SecondOrder"
        ]
        pset.HasProperties = list(pset.HasProperties) + [
            ifc.by_type("IfcPropertySingleValue")[-1]
        ]

    _edit(path, millimetres)
    settings = _combination(_extract(path)).second_order
    assert settings.buckling_mode == 3
    assert settings.buckling_amplitude == pytest.approx(-0.012)


@pytest.mark.parametrize(
    "buckling, value",
    [
        ((None, 0.01), ("BucklingAmplitude", ("IfcLengthMeasure", 0.0))),
        ((None, 0.01), ("BucklingAmplitude", ("IfcRatioMeasure", 0.002))),
        ((2, 0.01), ("BucklingMode", ("IfcInteger", 0))),
        ((2, 0.01), ("BucklingMode", ("IfcInteger", 11))),
        ((2, 0.01), ("BucklingMode", ("IfcReal", 2.0))),
    ],
)
def test_a_buckling_setting_of_another_kind_is_refused(tmp_path, buckling, value):
    path = second_order(_column(tmp_path), "ULS", buckling=buckling)
    name, new = value
    _edit(
        path,
        lambda ifc: setattr(_value(ifc, name), "NominalValue", ifc.create_entity(*new)),
    )
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"


def test_a_buckling_mode_without_an_amplitude_is_refused(tmp_path):
    path = second_order(_column(tmp_path), "ULS", buckling=(2, 0.01))

    def without_amplitude(ifc):
        amplitude = _value(ifc, "BucklingAmplitude")
        (pset,) = amplitude.PartOfPset
        pset.HasProperties = [p for p in pset.HasProperties if p != amplitude]

    _edit(path, without_amplitude)
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"
    assert "no BucklingAmplitude" in str(raised.value)


def test_combination_with_an_imperfection_group_is_formed(tmp_path):
    """The imperfection group is not taken for a stranger in the combination
    (W-LOD-005), and the combination has its own run."""
    path = _column(tmp_path, combinations={"ULS": {"Load": 1.5}})
    second_order(path, "ULS", bows=[(0.002, 1, None)])
    model = _extract(path)
    (combination,) = model.load_combinations
    assert combination.second_order.bows[0].ratio == 0.002
    assert not [w for w in model.analysis_warnings if w["code"] == "W-LOD-005"]
    (load_set, settings) = second_order_sets(model)[0]
    assert load_set.kind == "load_combination"
    assert load_set.factors == {_load_case(model).id: 1.5}


def test_without_settings_nothing_is_second_order(tmp_path):
    model = _extract(_column(tmp_path))
    assert getattr(_combination(model), "second_order", None) is None
    assert second_order_sets(model) == []


def test_disabled_is_first_order_and_keeps_its_imperfections(tmp_path):
    path = second_order(_column(tmp_path), "ULS", bows=[(0.002, 1, None)])
    _edit(
        path,
        lambda ifc: setattr(
            _value(ifc, "Enabled"), "NominalValue", ifc.createIfcBoolean(False)
        ),
    )
    assert getattr(_combination(_extract(path)), "second_order", None) is None


@pytest.mark.parametrize(
    "name, value",
    [
        ("BowAxis", ("IfcInteger", 3)),
        ("BowAxis", ("IfcReal", 1.0)),
        ("BowRatio", ("IfcRatioMeasure", 0.0)),
        ("BowRatio", ("IfcLabel", "L/500")),
        ("Enabled", ("IfcLabel", "yes")),
    ],
)
def test_a_setting_of_another_kind_is_refused(tmp_path, name, value):
    path = second_order(_column(tmp_path), "ULS", bows=[(0.002, 1, None)])
    _edit(
        path,
        lambda ifc: setattr(
            _value(ifc, name), "NominalValue", ifc.create_entity(*value)
        ),
    )
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"


def test_an_unknown_setting_is_refused(tmp_path):
    path = second_order(_column(tmp_path), "ULS")
    _edit(path, lambda ifc: setattr(_value(ifc, "Enabled"), "Name", "Theory"))
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"


def test_imperfections_of_a_first_order_load_group_are_refused(tmp_path):
    """Stated and not used would be another structure than the one meant."""
    path = second_order(_column(tmp_path), "ULS", bows=[(0.002, 1, None)])

    def drop_second_order(ifc):
        (pset,) = [
            p for p in ifc.by_type("IfcPropertySet") if p.Name == "BBIM_SecondOrder"
        ]
        pset.Name = "Pset_Other"

    _edit(path, drop_second_order)
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"


def test_second_order_on_another_group_is_refused(tmp_path):
    path = second_order(_column(tmp_path), "ULS")

    def move_to_a_plain_group(ifc):
        (pset,) = [
            p for p in ifc.by_type("IfcPropertySet") if p.Name == "BBIM_SecondOrder"
        ]
        group = ifc.createIfcGroup(ifcopenshell.guid.new(), None, "Other")
        (rel,) = pset.DefinesOccurrence
        rel.RelatedObjects = [group]

    _edit(path, move_to_a_plain_group)
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"


def test_a_bow_of_something_else_is_refused(tmp_path):
    path = second_order(_column(tmp_path), "ULS", bows=[(0.002, 1, None)])

    def bow_a_connection(ifc):
        (group,) = [g for g in ifc.by_type("IfcGroup") if g.Name.startswith("Bow")]
        (rel,) = group.IsGroupedBy
        rel.RelatedObjects = ifc.by_type("IfcStructuralPointConnection")[:1]

    _edit(path, bow_a_connection)
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"


def test_a_load_case_is_refused(tmp_path):
    """Second order is for combinations: a nonlinear result cannot be added
    to others, and a load case by itself is a combination of it alone."""
    path = second_order(_column(tmp_path, combinations=None), "Load")
    with pytest.raises(ModelExtractionError) as raised:
        _extract(path)
    assert raised.value.code == "E-IFC-011"
    assert "combination of it alone" in str(raised.value)


def test_support_displacements_are_taken(tmp_path):
    path = _column(tmp_path, support_displacements={"a": (0, 0, -0.001, 0, 0, 0)})
    model = _extract(second_order(path, "ULS"))
    ((load_set, _),) = second_order_sets(model)
    assert load_set.name == "ULS"


def test_support_displacements_with_a_buckling_mode_are_refused(tmp_path):
    """The buckling run of the combination's loads cannot take them."""
    path = _column(tmp_path, support_displacements={"a": (0, 0, -0.001, 0, 0, 0)})
    model = _extract(second_order(path, "ULS", buckling=(1, 0.01)))
    with pytest.raises(AnalysisError) as raised:
        second_order_sets(model)
    assert raised.value.code == "E-LOD-017"
