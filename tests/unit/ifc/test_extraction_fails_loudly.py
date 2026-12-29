"""Extraction either gives the model the file describes or says why not.

Each case here used to be swallowed: a member dropped, a load sent to the
origin or left out, steel assumed for a material with no stiffness. The
analysis then ran on another structure and nothing in the results said so.
"""

import os

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from ifc_structural_mechanics.ifc.entity_identifier import (  # noqa: E402
    get_connection_input,
)
from ifc_structural_mechanics.ifc.extractor import Extractor  # noqa: E402
from ifc_structural_mechanics.utils.error_handling import (  # noqa: E402
    ModelExtractionError,
)
from tests.helpers import PLANE_PIN, PLANE_ROLLER, plane_model  # noqa: E402

IFC_DIR = os.path.join("examples", "analysis-models", "ifcFiles")

# An entity is only valid while its file is alive
_FILES = []


def _open(name):
    model = ifcopenshell.open(os.path.join(IFC_DIR, f"{name}.ifc"))
    _FILES.append(model)
    return model


def _warnings(model):
    return [w["message"] for w in Extractor(model).extract_model().analysis_warnings]


def _surface_connection_on(model, slab):
    """A surface support over the whole of a slab's face, in its model."""
    face = slab.Representation.Representations[0].Items[0]
    shape = model.create_entity(
        "IfcProductDefinitionShape",
        None,
        None,
        [
            model.create_entity(
                "IfcTopologyRepresentation",
                slab.Representation.Representations[0].ContextOfItems,
                "Reference",
                "Face",
                [face],
            )
        ],
    )
    condition = model.create_entity(
        "IfcBoundaryFaceCondition",
        None,
        model.create_entity("IfcBoolean", True),
        model.create_entity("IfcBoolean", False),
        model.create_entity("IfcModulusOfSubgradeReactionMeasure", 1.0e7),
    )
    surface = model.create_entity(
        "IfcStructuralSurfaceConnection",
        "2Xq$8rX9P0Uw2P5bHS7Y0g",
        slab.OwnerHistory,
        None,
        None,
        None,
        slab.ObjectPlacement,
        shape,
        condition,
    )
    group = model.by_type("IfcRelAssignsToGroup")[0]
    group.RelatedObjects = list(group.RelatedObjects) + [surface]
    return surface


class TestMembers:
    def test_example_models_raise_no_warning(self):
        assert _warnings(_open("cantilever_01")) == []
        assert _warnings(_open("slab_01")) == []

    def test_member_without_material_profile_is_an_error(self):
        model = _open("cantilever_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        for association in model.by_type("IfcRelAssociatesMaterial"):
            model.remove(association)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert member.GlobalId in str(error.value)
        assert "no material profile" in str(error.value)

    def test_member_without_geometry_is_an_error(self):
        model = _open("cantilever_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        member.Representation = None
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert member.GlobalId in str(error.value)
        assert "no edge representation" in str(error.value)
        assert error.value.ifc_guids == [member.GlobalId]

    def test_member_without_edge_says_what_it_has_and_needs(self):
        """Bonsai can leave a Body and an Axis only (94g.28)."""
        model = _open("cantilever_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        existing = member.Representation.Representations[0]
        context, items = existing.ContextOfItems, existing.Items
        member.Representation.Representations = [
            model.create_entity(
                "IfcShapeRepresentation", context, "Body", "SweptSolid", items
            ),
            model.create_entity(
                "IfcShapeRepresentation", context, "Axis", "Curve3D", items
            ),
        ]
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-IFC-002"
        assert error.value.ifc_guids == [member.GlobalId]
        message = str(error.value)
        assert "Its representations are Body/SweptSolid, Axis/Curve3D" in message
        assert "IfcTopologyRepresentation 'Reference' of type 'Edge'" in message

    def test_member_whose_edge_has_no_length_is_an_error(self):
        """It once failed in Gmsh: 'Start and end points of line should be
        different' (94g.28)."""
        model = _open("cantilever_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        (edge,) = {
            item
            for item in model.traverse(member.Representation)
            if item.is_a("IfcEdge")
        }
        edge.EdgeEnd = edge.EdgeStart
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-IFC-002"
        assert error.value.ifc_guids == [member.GlobalId]
        assert "Its edge has no length: both ends are at (" in str(error.value)

    def test_material_without_stiffness_is_an_error(self):
        """It used to be analysed as steel."""
        model = _open("cantilever_01")
        for pset in model.by_type("IfcMaterialProperties"):
            if pset.Name == "Pset_MaterialMechanical":
                model.remove(pset)
        with pytest.raises(ModelExtractionError, match="no Young's modulus"):
            Extractor(model).extract_model()

    def test_material_without_density_is_weightless_and_says_so(self):
        """It used to weigh as much as steel."""
        model = _open("cantilever_01")
        for pset in model.by_type("IfcMaterialProperties"):
            if pset.Name == "Pset_MaterialCommon":
                model.remove(pset)
        extracted = Extractor(model).extract_model()
        assert extracted.members[0].material.density is None
        (message,) = [w["message"] for w in extracted.analysis_warnings]
        assert "no mass density" in message and "weightless" in message

    @staticmethod
    def _density(model):
        return Extractor(model).extract_model().members[0].material.density

    @staticmethod
    def _give_density(model, value):
        for pset in model.by_type("IfcMaterialProperties"):
            for prop in pset.Properties:
                if prop.Name == "MassDensity":
                    prop.NominalValue.wrappedValue = value
                    prop.Unit = None

    @staticmethod
    def _without_density_unit(model):
        (assignment,) = model.by_type("IfcUnitAssignment")
        assignment.Units = [
            unit
            for unit in assignment.Units
            if getattr(unit, "UnitType", None) != "MASSDENSITYUNIT"
        ]

    def test_density_with_its_unit(self):
        """Tonnes per cubic millimetre, the gram-based unit scaled to kilograms."""
        assert self._density(_open("beam_01")) == pytest.approx(2500.0)

    def test_density_in_pounds_per_cubic_inch(self):
        """0.284 lb/in3 is steel. A pound was once taken for 453.6 kg."""
        assert self._density(_open("portal_01")) == pytest.approx(7861, rel=1e-3)

    def test_density_with_no_unit_in_a_millimetre_file_is_in_kg_per_m3(self):
        """As in Bonsai's projects. It was once 7.85e12 kg/m3 (94g.23)."""
        model = _open("beam_01")
        self._without_density_unit(model)
        self._give_density(model, 7850.0)
        assert self._density(model) == pytest.approx(7850.0)

    def test_declared_density_unit_need_not_be_of_the_length_unit(self):
        model = _open("beam_01")
        (assignment,) = model.by_type("IfcUnitAssignment")
        (unit,) = [
            u
            for u in assignment.Units
            if getattr(u, "UnitType", None) == "MASSDENSITYUNIT"
        ]
        metre = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
        kilogram = model.create_entity(
            "IfcSIUnit", UnitType="MASSUNIT", Prefix="KILO", Name="GRAM"
        )
        unit.Elements = [
            model.create_entity("IfcDerivedUnitElement", kilogram, 1),
            model.create_entity("IfcDerivedUnitElement", metre, -3),
        ]
        self._give_density(model, 7850.0)
        assert self._density(model) == pytest.approx(7850.0)

    @pytest.mark.parametrize("value", [2.5e-9, 7.85e9])
    def test_density_with_no_unit_that_cannot_be_kg_per_m3_is_an_error(self, value):
        model = _open("beam_01")
        self._without_density_unit(model)
        self._give_density(model, value)
        with pytest.raises(ModelExtractionError, match="MASSDENSITYUNIT") as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-MAT-005"

    @staticmethod
    def _section(model):
        return Extractor(model).extract_model().members[0].section

    def test_profile_values_are_those_stated(self):
        """portal_01 in inches: a W10X30's table values, not its plain rectangles."""
        section = self._section(_open("portal_01"))
        inch = 0.0254
        assert section.area == pytest.approx(8.84 * inch**2, rel=1e-3)
        assert section.moment_of_inertia_y == pytest.approx(170 * inch**4, rel=1e-3)
        assert section.moment_of_inertia_z == pytest.approx(16.7 * inch**4, rel=1e-3)
        assert section.torsional_constant == pytest.approx(0.622 * inch**4, rel=1e-3)

    def test_profile_value_far_from_the_dimensions_gives_way_to_them(self):
        """A value in m4 in a file that declares inches, as Bonsai can write."""
        model = _open("portal_01")
        expected = self._section(_open("portal_01")).area
        for prop in model.by_type("IfcPropertySingleValue"):
            if prop.Name == "MomentOfInertiaY":
                prop.NominalValue.wrappedValue = 7.076e-5
        extracted = Extractor(model).extract_model()
        section = extracted.members[0].section
        # The outline's, fillets included (94g.26): AISC's 170 in4 to 0.3%
        assert section.moment_of_inertia_y == pytest.approx(170 * 0.0254**4, rel=3e-3)
        assert section.area == pytest.approx(expected)
        (found,) = [w for w in extracted.analysis_warnings if w["code"] == "W-SEC-005"]
        assert "MomentOfInertiaY of 'W10X30'" in found["message"]
        # Read in SI it agrees: the message names the slip (94g.27)
        assert "it looks to be in m4 where the project's unit is in4" in (
            found["message"]
        )

    def test_profile_value_in_m4_under_declared_mm4_is_named(self):
        """Bonsai's slip: 2.494e-05 for an HEB 160 under a declared mm4 (94g.27)."""
        model = _open("portal_01")
        expected = self._section(_open("portal_01")).moment_of_inertia_y
        for prop in model.by_type("IfcPropertySingleValue"):
            if prop.Name == "MomentOfInertiaY":
                prop.NominalValue.wrappedValue = expected
                millimetre = model.create_entity(
                    "IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE"
                )
                prop.Unit = model.create_entity(
                    "IfcDerivedUnit",
                    Elements=[
                        model.create_entity("IfcDerivedUnitElement", millimetre, 4)
                    ],
                    UnitType="MOMENTOFINERTIAUNIT",
                )
        extracted = Extractor(model).extract_model()
        # The value is not read in another unit than the file declares
        assert extracted.members[0].section.moment_of_inertia_y == pytest.approx(
            170 * 0.0254**4, rel=3e-3
        )
        (found,) = [w for w in extracted.analysis_warnings if w["code"] == "W-SEC-005"]
        assert "it looks to be in m4 where its own unit is mm4" in found["message"]
        assert "give MomentOfInertiaY in mm4" in found["message"]

    def test_profile_value_about_the_other_axis_is_no_unit_slip(self):
        """Iz stated as Iy: in the right unit, about another axis."""
        model = _open("portal_01")
        stated = {
            prop.Name: prop
            for prop in model.by_type("IfcPropertySingleValue")
            if prop.Name in ("MomentOfInertiaY", "MomentOfInertiaZ")
        }
        stated["MomentOfInertiaY"].NominalValue.wrappedValue = stated[
            "MomentOfInertiaZ"
        ].NominalValue.wrappedValue
        extracted = Extractor(model).extract_model()
        (found,) = [w for w in extracted.analysis_warnings if w["code"] == "W-SEC-005"]
        assert "MomentOfInertiaY of 'W10X30'" in found["message"]
        assert "looks to be in" not in found["message"]

    def test_material_without_poisson_ratio_gets_a_warning(self):
        model = _open("cantilever_01")
        for pset in model.by_type("IfcMaterialProperties"):
            if pset.Name == "Pset_MaterialMechanical":
                pset.Properties = [
                    p for p in pset.Properties if p.Name != "PoissonRatio"
                ]
        extracted = Extractor(model).extract_model()
        assert extracted.members[0].material.poisson_ratio == 0.3
        (message,) = [w["message"] for w in extracted.analysis_warnings]
        assert "no Poisson's ratio" in message and "0.3 is assumed" in message

    def test_poisson_ratio_comes_from_the_shear_modulus(self):
        """portal_01 gives E and G; 0.3 used to be assumed (aiz.83)."""
        extracted = Extractor(_open("portal_01")).extract_model()
        material = extracted.members[0].material
        assert material.poisson_ratio == pytest.approx(29e6 / (2 * 11.2e6) - 1)
        assert not any(
            "Poisson" in w["message"] or "shear modulus" in w["message"]
            for w in extracted.analysis_warnings
        )

    @staticmethod
    def _set_shear_modulus(model, value):
        for pset in model.by_type("IfcMaterialProperties"):
            for prop in pset.Properties:
                if prop.Name == "ShearModulus":
                    measure = prop.NominalValue.is_a()
                    prop.NominalValue = model.create_entity(measure, value)

    def test_impossible_shear_modulus_is_an_error(self):
        model = _open("portal_01")
        self._set_shear_modulus(model, 5e6)  # E 29e6 gives nu = 1.9
        with pytest.raises(ModelExtractionError, match="no isotropic material"):
            Extractor(model).extract_model()

    def test_shear_modulus_at_odds_with_poisson_ratio_is_used(self):
        """Wood is far softer in shear than E / 2 (1 + nu) (v0u)."""
        model = _open("beam_01")
        self._set_shear_modulus(model, 10000.0)  # E 30000, nu 0.2 give 12500
        extracted = Extractor(model).extract_model()
        material = extracted.members[0].material
        scale = material.elastic_modulus / 30000.0
        assert material.shear_modulus == pytest.approx(10000.0 * scale)
        assert material.get_shear_modulus() == pytest.approx(10000.0 * scale)
        assert material.poisson_ratio == pytest.approx(0.2)
        (found,) = [w for w in extracted.analysis_warnings if w["code"] == "W-MAT-004"]
        assert "Poisson's ratio 0.2" in found["message"]

    def test_consistent_shear_modulus_raises_no_warning(self):
        extracted = Extractor(_open("beam_01")).extract_model()
        assert not any(
            "shear modulus" in w["message"] for w in extracted.analysis_warnings
        )
        # The material is isotropic
        assert extracted.members[0].material.shear_modulus is None

    def test_shear_modulus_that_is_not_positive_is_an_error(self):
        model = _open("beam_01")
        self._set_shear_modulus(model, 0.0)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-MAT-004"

    def test_slab_without_thickness_is_an_error(self):
        """It used to be 0.1 m thick."""
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        slab.Thickness = None
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert slab.GlobalId in str(error.value)
        assert "no thickness" in str(error.value)

    def test_slab_gets_no_section(self):
        """A second extractor used to hang a default 0.1 x 0.2 section on it."""
        slab = Extractor(_open("slab_01")).extract_model().members[0]
        assert getattr(slab, "section", None) is None

    @pytest.mark.parametrize(
        "name, ifc_class, kind, says",
        [
            ("cantilever_01", "IfcStructuralCurveMember", "CABLE", "tension only"),
            ("slab_01", "IfcStructuralSurfaceMember", "MEMBRANE_ELEMENT", "membrane"),
        ],
    )
    def test_member_type_the_analysis_cannot_represent_is_an_error(
        self, name, ifc_class, kind, says
    ):
        """Cables and membranes were analysed as beams and shells that bend."""
        model = _open(name)
        member = model.by_type(ifc_class)[0]
        member.PredefinedType = kind
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-IFC-007"
        assert error.value.ifc_guids == [member.GlobalId]
        assert kind in str(error.value)
        assert says in str(error.value)

    def test_user_defined_member_type_is_an_error_that_names_it(self):
        model = _open("cantilever_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        member.PredefinedType = "USERDEFINED"
        member.ObjectType = "Strut"
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-IFC-007"
        assert "USERDEFINED (Strut)" in str(error.value)

    _BAR = ({"A": (0, 0), "B": (4, 0)}, [("A", "B")])

    def _bar(self, tmp_path, release, kind="PIN_JOINED_MEMBER"):
        nodes, members = self._BAR
        path = plane_model(
            str(tmp_path / "bar.ifc"),
            nodes,
            members,
            {"A": PLANE_PIN, "B": PLANE_ROLLER},
            {},
            release=release,
        )
        model = ifcopenshell.open(path)
        model.by_type("IfcStructuralCurveMember")[0].PredefinedType = kind
        return Extractor(model).extract_model()

    @pytest.mark.parametrize("carries", ["tension", "compression"])
    def test_one_way_bar_is_a_bar_that_carries_one_sign(self, tmp_path, carries):
        kind = f"{carries}_member".upper()
        model = self._bar(tmp_path, (True, True, True, False, False, False), kind)
        (member,) = model.members
        assert member.pin_jointed and member.carries == carries

    @pytest.mark.parametrize("kind", ["TENSION_MEMBER", "COMPRESSION_MEMBER"])
    def test_one_way_bar_held_in_bending_is_an_error(self, tmp_path, kind):
        with pytest.raises(ModelExtractionError) as error:
            self._bar(tmp_path, (True, True, True, False, True, False), kind)
        assert error.value.code == "E-IFC-007"
        assert kind in str(error.value)

    def test_pin_jointed_bar_released_at_its_connections_is_analysed(self, tmp_path):
        model = self._bar(tmp_path, (True, True, True, False, False, False))
        assert [member.pin_jointed for member in model.members] == [True]

    def test_pin_jointed_bar_may_be_held_about_its_own_axis(self, tmp_path):
        """The bar lies along X: holding rotation about X is no bending."""
        model = self._bar(tmp_path, (True, True, True, True, False, False))
        assert [member.pin_jointed for member in model.members] == [True]

    def test_pin_jointed_bar_held_in_bending_is_an_error(self, tmp_path):
        """It was analysed as a beam with moments at its ends."""
        with pytest.raises(ModelExtractionError) as error:
            self._bar(tmp_path, (True, True, True, False, True, False))
        assert error.value.code == "E-IFC-007"
        assert "PIN_JOINED_MEMBER" in str(error.value)
        assert "hold it in bending" in str(error.value)
        assert len(error.value.ifc_guids) == 3  # the bar and its two joints

    @pytest.mark.parametrize(
        "name, ifc_class, kind",
        [
            ("cantilever_01", "IfcStructuralCurveMember", "RIGID_JOINED_MEMBER"),
            ("cantilever_01", "IfcStructuralCurveMember", "NOTDEFINED"),
            ("slab_01", "IfcStructuralSurfaceMember", "SHELL"),
            ("slab_01", "IfcStructuralSurfaceMember", "BENDING_ELEMENT"),
            ("slab_01", "IfcStructuralSurfaceMember", "NOTDEFINED"),
        ],
    )
    def test_member_types_of_beams_and_shells_are_analysed(self, name, ifc_class, kind):
        model = _open(name)
        model.by_type(ifc_class)[0].PredefinedType = kind
        assert len(Extractor(model).extract_model().members) == 1


class TestConnections:
    @staticmethod
    def _curve_connection(model):
        connection = model.by_type("IfcStructuralCurveConnection")[0]
        (edge,) = [
            item
            for rep in connection.Representation.Representations
            for item in rep.Items
            if item.is_a("IfcEdge")
        ]
        return connection, edge

    def test_curve_connection_without_edge_says_what_it_needs(self):
        """94g.28: it once said only that it had no edge representation."""
        model = _open("slab_01")
        connection, _ = self._curve_connection(model)
        connection.Representation = None
        # A position of its own, so that the edge is what is missing
        connection.ObjectPlacement = model.create_entity(
            "IfcLocalPlacement",
            RelativePlacement=model.create_entity(
                "IfcAxis2Placement3D",
                model.create_entity("IfcCartesianPoint", (1.0, 0.0, 0.0)),
            ),
        )
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-SUP-005"
        assert connection.GlobalId in error.value.ifc_guids
        assert "It has no representation; it needs an" in str(error.value)
        assert "the ends of the connection" in str(error.value)

    def test_curve_connection_whose_edge_has_no_length_is_an_error(self):
        model = _open("slab_01")
        connection, edge = self._curve_connection(model)
        edge.EdgeEnd = edge.EdgeStart
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-SUP-005"
        assert connection.GlobalId in error.value.ifc_guids
        assert "Its edge has no length" in str(error.value)

    def test_connection_without_position_is_an_error(self):
        """It used to be put at the origin."""
        model = _open("cantilever_01")
        connection = model.by_type("IfcStructuralPointConnection")[0]
        connection.Representation = None
        connection.ObjectPlacement = None
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert connection.GlobalId in str(error.value)
        assert "position cannot be found" in str(error.value)
        assert error.value.ifc_guids == [connection.GlobalId]

    def test_unset_stiffnesses_are_free(self):
        """A pin with its rotations left unset is a pin (IfcOpenShell#10546)."""
        model = _open("cantilever_01")
        connection = model.by_type("IfcStructuralPointConnection")[0]
        condition = connection.AppliedCondition
        for axis in "XYZ":
            setattr(
                condition, f"TranslationalStiffness{axis}", model.createIfcBoolean(True)
            )
            setattr(condition, f"RotationalStiffness{axis}", None)
        extracted = Extractor(model).extract_model()
        stiffness = extracted.get_connection(
            connection.GlobalId
        ).get_stiffness_properties()
        assert [stiffness[k] for k in ("dx", "dy", "dz")] == [1e20] * 3
        assert [stiffness[k] for k in ("drx", "dry", "drz")] == [0.0] * 3

    @pytest.mark.parametrize("value", [None, False])
    def test_a_condition_that_holds_nothing_is_an_error(self, value):
        """As a new condition starts in an authoring tool: no support at all."""
        model = _open("cantilever_01")
        connection = model.by_type("IfcStructuralPointConnection")[0]
        condition = connection.AppliedCondition
        for kind in ("Translational", "Rotational"):
            for axis in "XYZ":
                setattr(
                    condition,
                    f"{kind}Stiffness{axis}",
                    None if value is None else model.createIfcBoolean(value),
                )
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-SUP-011"
        assert connection.GlobalId in error.value.ifc_guids
        assert "holds nothing" in str(error.value)

    def test_unset_edge_stiffness_is_free(self):
        model = _open("slab_01")
        connection = model.by_type("IfcStructuralCurveConnection")[0]
        connection.AppliedCondition.RotationalStiffnessByLengthX = None
        extracted = Extractor(model).extract_model()
        stiffness = extracted.get_connection(
            connection.GlobalId
        ).get_stiffness_properties()
        assert stiffness["drx"] == 0.0

    def test_stiffness_per_length_and_per_area_follow_the_length_unit(self):
        """N/m at a point, N/m per metre along an edge, N/m per m² over a face."""
        model = _open("slab_01")
        connection = model.by_type("IfcStructuralCurveConnection")[0]
        connection.AppliedCondition = model.create_entity(
            "IfcBoundaryEdgeCondition",
            None,
            model.create_entity("IfcModulusOfLinearSubgradeReactionMeasure", 2.0),
            model.create_entity("IfcBoolean", True),
            model.create_entity("IfcBoolean", False),
            model.create_entity("IfcModulusOfRotationalSubgradeReactionMeasure", 3.0),
            model.create_entity("IfcBoolean", False),
            model.create_entity("IfcBoolean", False),
        )
        # Millimetres and kilonewtons
        values = get_connection_input(connection, "line", 0.001, 1000.0)
        assert values["dx"] == pytest.approx(2.0 * 1000.0 / 0.001**2)
        assert values["dy"] == 1e20
        assert values["dz"] == 0.0
        assert values["drx"] == pytest.approx(3.0 * 1000.0)

        connection.AppliedCondition = model.create_entity(
            "IfcBoundaryFaceCondition",
            None,
            model.create_entity("IfcModulusOfSubgradeReactionMeasure", 4.0),
            model.create_entity("IfcBoolean", True),
            model.create_entity("IfcBoolean", True),
        )
        values = get_connection_input(connection, "surface", 0.001, 1000.0)
        assert values["dx"] == pytest.approx(4.0 * 1000.0 / 0.001**3)
        assert "drx" not in values

    def test_surface_connection_has_its_face_and_the_axes_of_its_plane(self):
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        face = slab.Representation.Representations[0].Items[0]
        face.FaceSurface.Position.RefDirection = model.create_entity(
            "IfcDirection", (0.0, 1.0, 0.0)
        )
        surface = _surface_connection_on(model, slab)
        (connection,) = [
            c
            for c in Extractor(model).extract_model().connections
            if c.id == surface.GlobalId
        ]
        assert sorted(map(tuple, connection.face)) == sorted(
            [(0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 3.0, 0.0), (0.0, 3.0, 0.0)]
        )
        assert connection.position == pytest.approx([2.5, 1.5, 0.0])
        assert connection.local_axes[0] == pytest.approx([0.0, 1.0, 0.0])
        assert connection.local_axes[2] == pytest.approx([0.0, 0.0, 1.0])
        stiffness = connection.get_stiffness_properties()
        assert stiffness["dx"] == 1e20
        assert stiffness["dz"] == pytest.approx(1.0e7)

    def test_surface_connection_with_its_edges_out_of_order(self):
        """Read end to end, as a member's face is, and reported (W-IFC-008)."""
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        loop = slab.Representation.Representations[0].Items[0].Bounds[0].Bound
        first, second, third, fourth = loop.EdgeList
        loop.EdgeList = [first, third, second, fourth]
        surface = _surface_connection_on(model, slab)
        extracted = Extractor(model).extract_model()
        connection = extracted.get_connection(surface.GlobalId)
        assert [list(map(float, c)) for c in connection.face] == [
            [0.0, 0.0, 0.0],
            [5.0, 0.0, 0.0],
            [5.0, 3.0, 0.0],
            [0.0, 3.0, 0.0],
        ]
        (found,) = [
            w
            for w in extracted.analysis_warnings
            if w["code"] == "W-IFC-008" and "surface connection" in w["message"]
        ]
        assert found["ifc_guids"] == [surface.GlobalId]

    def test_condition_for_another_kind_of_connection_is_an_error(self):
        """A point condition on a line support once held nothing, without a word."""
        model = _open("slab_01")
        for connection in model.by_type("IfcStructuralCurveConnection"):
            connection.AppliedCondition = model.create_entity(
                "IfcBoundaryNodeCondition",
                None,
                *[model.create_entity("IfcBoolean", True)] * 6,
            )
        with pytest.raises(ModelExtractionError, match="ByLengthX") as error:
            Extractor(model).extract_model()
        # Every line support, each the same error (94g.45)
        parts = error.value.errors or [error.value]
        assert len(parts) == len(model.by_type("IfcStructuralCurveConnection"))
        assert {part.code for part in parts} == {"E-SUP-007"}


class TestIfc2x3Conditions:
    """IFC2X3 calls translations Linear, and has numbers only, with -1 for rigid."""

    @staticmethod
    def _input(ifc_class, connection_class, geometry_type, *values, schema="IFC2X3"):
        """What a connection of a real file of that schema gives for six values."""
        model = ifcopenshell.file(schema=schema)
        _FILES.append(model)
        connection = model.create_entity(connection_class, "0" * 22)
        connection.AppliedCondition = model.create_entity(ifc_class, None, *values)
        # Millimetres and kilonewtons
        return get_connection_input(connection, geometry_type, 0.001, 1000.0)

    def test_point(self):
        values = self._input(
            "IfcBoundaryNodeCondition",
            "IfcStructuralPointConnection",
            "point",
            -1.0,
            0.0,
            2.0,
            -1.0,
            0.0,
            3.0,
        )
        assert values == pytest.approx(
            {
                "dx": 1e20,
                "dy": 0.0,
                "dz": 2.0 * 1000.0 / 0.001,
                "drx": 1e20,
                "dry": 0.0,
                "drz": 3.0 * 1000.0 * 0.001,
            }
        )

    def test_line(self):
        values = self._input(
            "IfcBoundaryEdgeCondition",
            "IfcStructuralCurveConnection",
            "line",
            -1.0,
            0.0,
            2.0,
            -1.0,
            0.0,
            3.0,
        )
        assert values == pytest.approx(
            {
                "dx": 1e20,
                "dy": 0.0,
                "dz": 2.0 * 1000.0 / 0.001**2,
                "drx": 1e20,
                "dry": 0.0,
                "drz": 3.0 * 1000.0,
            }
        )

    def test_surface(self):
        values = self._input(
            "IfcBoundaryFaceCondition",
            "IfcStructuralSurfaceConnection",
            "surface",
            -1.0,
            0.0,
            2.0,
        )
        assert values == pytest.approx(
            {"dx": 1e20, "dy": 0.0, "dz": 2.0 * 1000.0 / 0.001**3}
        )

    def test_unset_is_free(self):
        values = self._input(
            "IfcBoundaryNodeCondition",
            "IfcStructuralPointConnection",
            "point",
            -1.0,
            -1.0,
            None,
            -1.0,
            -1.0,
            -1.0,
        )
        assert values["dz"] == 0.0
        assert values["dx"] == values["drz"] == 1e20

    def test_in_ifc4_a_stiffness_of_minus_one_is_one(self):
        """The specification forbids the convention there: negative values are real."""
        model = ifcopenshell.file(schema="IFC4")
        _FILES.append(model)
        measure = model.create_entity("IfcLinearStiffnessMeasure", -1.0)
        rigid = model.create_entity("IfcBoolean", True)
        connection = model.create_entity("IfcStructuralPointConnection", "0" * 22)
        connection.AppliedCondition = model.create_entity(
            "IfcBoundaryNodeCondition", None, measure, rigid, rigid, rigid, rigid, rigid
        )
        values = get_connection_input(connection, "point", 1.0, 1.0)
        assert values["dx"] == -1.0
        assert values["dy"] == 1e20


class TestLoads:
    def test_load_in_no_group_is_reported(self):
        model = _open("beam_01")
        for relation in model.by_type("IfcRelAssignsToGroup"):
            if any(
                item.is_a("IfcStructuralAction") for item in relation.RelatedObjects
            ):
                model.remove(relation)
        messages = _warnings(model)
        assert any("belong to no load group" in m for m in messages)

    def test_applied_moment_is_read(self):
        """It used to be left out, and the force applied alone.

        beam_01 is in newtons and millimetres: 500 N·mm is 0.5 N·m.
        """
        model = _open("beam_01")
        action = model.by_type("IfcStructuralPointAction")[0]
        action.AppliedLoad.MomentY = 500.0
        loads = [
            load
            for group in Extractor(model).extract_model().load_groups
            for load in group.loads
        ]
        found = [load for load in loads if load.id == action.GlobalId]
        assert found
        for load in found:
            assert load.moment.tolist() == pytest.approx([0.0, 0.5, 0.0])

    def test_local_point_action_names_the_item_whose_axes_it_is_in(self):
        """It used to be applied in global axes (`aiz.85`)."""
        model = _open("beam_01")
        action = model.by_type("IfcStructuralPointAction")[0]
        action.GlobalOrLocal = "LOCAL_COORDS"
        member = action.AssignedToStructuralItem[0].RelatingElement
        loads = [
            load
            for group in Extractor(model).extract_model().load_groups
            for load in group.loads
            if load.id == action.GlobalId
        ]
        assert loads
        for load in loads:
            assert load.coordinate_system == "local"
            assert load.member_reference == member.GlobalId

    def test_local_point_action_on_no_item_is_an_error(self):
        model = _open("beam_01")
        action = model.by_type("IfcStructuralPointAction")[0]
        action.GlobalOrLocal = "LOCAL_COORDS"
        model.remove(action.AssignedToStructuralItem[0])
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert action.GlobalId in str(error.value)
        assert "assigned to no item" in str(error.value)
        assert error.value.ifc_guids == [action.GlobalId]

    def test_moment_that_varies_along_a_member_is_an_error(self):
        model = _open("portal_01")
        action = model.by_type("IfcStructuralCurveAction")[0]
        action.AppliedLoad.Values[1].LinearMomentX = 5.0
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert action.GlobalId in str(error.value)
        assert "a moment (LinearMomentX) that varies along its member" in str(
            error.value
        )

    def test_load_of_an_unsupported_kind_is_an_error(self):
        """It used to be applied as a force of zero."""
        model = _open("beam_01")
        action = model.by_type("IfcStructuralPointAction")[0]
        action.AppliedLoad = model.create_entity(
            "IfcStructuralLoadTemperature", DeltaTConstant=20.0
        )
        with pytest.raises(ModelExtractionError, match="IfcStructuralLoadTemperature"):
            Extractor(model).extract_model()

    @staticmethod
    def _planar_loads(model, action):
        return [
            load
            for group in Extractor(model).extract_model().load_groups
            for load in group.loads
            if load.id == action.GlobalId
        ]

    def test_constant_planar_action_with_a_configuration_of_one_load_is_read(self):
        """RFEM writes IfcStructuralLoadConfiguration($, (force), $) (2vh)."""
        model = _open("building_01")
        action = model.by_type("IfcStructuralPlanarAction")[0]
        expected = [
            load.magnitude.tolist() for load in self._planar_loads(model, action)
        ]
        assert expected
        action.AppliedLoad = model.create_entity(
            "IfcStructuralLoadConfiguration", None, (action.AppliedLoad,), None
        )

        found = [load.magnitude.tolist() for load in self._planar_loads(model, action)]

        assert found == expected

    def test_configuration_of_two_loads_on_a_constant_action_is_an_error(self):
        model = _open("building_01")
        action = model.by_type("IfcStructuralPlanarAction")[0]
        force = action.AppliedLoad
        action.AppliedLoad = model.create_entity(
            "IfcStructuralLoadConfiguration", None, (force, force), None
        )
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert action.GlobalId in str(error.value)
        assert "IfcStructuralLoadConfiguration" in str(error.value)


def _support_displacement(model, item, **values):
    """A point action moving *item*, in beam_01's Dead case."""
    action = model.create_entity(
        "IfcStructuralPointAction",
        ifcopenshell.guid.new(),
        AppliedLoad=model.create_entity(
            "IfcStructuralLoadSingleDisplacement", **values
        ),
        GlobalOrLocal="GLOBAL_COORDS",
    )
    model.create_entity(
        "IfcRelConnectsStructuralActivity",
        ifcopenshell.guid.new(),
        RelatingElement=item,
        RelatedStructuralActivity=action,
    )
    (dead,) = [c for c in model.by_type("IfcStructuralLoadCase") if c.Name == "Dead"]
    model.create_entity(
        "IfcRelAssignsToGroup",
        ifcopenshell.guid.new(),
        RelatedObjects=[action],
        RelatingGroup=dead,
    )
    return action


def _support(model):
    return [
        c
        for c in model.by_type("IfcStructuralPointConnection")
        if c.AppliedCondition is not None
    ][0]


class TestSupportDisplacements:
    """A prescribed displacement of a support (``aiz.58``).

    It used to stop the analysis as a load of an unsupported kind.
    """

    def test_is_read_in_metres_and_radians_beside_the_loads(self):
        """beam_01 is in millimetres."""
        model = _open("beam_01")
        support = _support(model)
        action = _support_displacement(
            model, support, DisplacementZ=-10.0, RotationalDisplacementRY=0.002
        )
        (dead,) = [
            g
            for g in Extractor(model).extract_model().load_groups
            if g.name == "Dead" and g.is_load_case
        ]
        (moved,) = dead.support_displacements
        assert moved.id == action.GlobalId
        assert moved.connection_id == support.GlobalId
        assert moved.translation == pytest.approx([0.0, 0.0, -0.01])
        assert moved.rotation == pytest.approx([0.0, 0.002, 0.0])
        assert all(load.id != action.GlobalId for load in dead.loads)

    def test_rotation_follows_the_angle_unit(self):
        model = _open("beam_01")
        (assignment,) = model.by_type("IfcUnitAssignment")
        degree = model.create_entity(
            "IfcConversionBasedUnit",
            model.create_entity("IfcDimensionalExponents", 0, 0, 0, 0, 0, 0, 0),
            "PLANEANGLEUNIT",
            "degree",
            model.create_entity(
                "IfcMeasureWithUnit",
                model.create_entity("IfcPlaneAngleMeasure", 0.017453293),
                [u for u in assignment.Units if u.UnitType == "PLANEANGLEUNIT"][0],
            ),
        )
        assignment.Units = [
            u for u in assignment.Units if u.UnitType != "PLANEANGLEUNIT"
        ] + [degree]
        _support_displacement(model, _support(model), RotationalDisplacementRY=1.0)
        (moved,) = [
            d
            for g in Extractor(model).extract_model().load_groups
            for d in g.support_displacements
        ]
        assert moved.rotation == pytest.approx([0.0, 0.017453293, 0.0])

    def test_on_a_member_is_an_error(self):
        model = _open("beam_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        action = _support_displacement(model, member, DisplacementZ=-10.0)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-LOD-007"
        assert action.GlobalId in error.value.ifc_guids
        assert "IfcStructuralCurveMember" in str(error.value)

    def test_on_a_connection_that_is_no_support_is_an_error(self):
        model = _open("beam_01")
        support = _support(model)
        support.AppliedCondition = None
        _support_displacement(model, support, DisplacementZ=-10.0)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-LOD-007"
        assert support.GlobalId in error.value.ifc_guids

    def test_distortion_is_an_error(self):
        model = _open("beam_01")
        action = _support_displacement(model, _support(model), DisplacementZ=-10.0)
        action.AppliedLoad = model.create_entity(
            "IfcStructuralLoadSingleDisplacementDistortion",
            DisplacementZ=-10.0,
            Distortion=0.1,
        )
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-LOD-001"
        assert "distortion" in str(error.value)


def _temperature(model, item, kind="IfcStructuralCurveAction", **values):
    """An action heating *item*, in the first load case of the file."""
    action = model.create_entity(
        kind,
        ifcopenshell.guid.new(),
        AppliedLoad=model.create_entity("IfcStructuralLoadTemperature", **values),
        GlobalOrLocal="LOCAL_COORDS",
        PredefinedType="CONST",
    )
    model.create_entity(
        "IfcRelConnectsStructuralActivity",
        ifcopenshell.guid.new(),
        RelatingElement=item,
        RelatedStructuralActivity=action,
    )
    cases = model.by_type("IfcStructuralLoadCase")
    if not cases:
        cases = [
            model.create_entity(
                "IfcStructuralLoadCase",
                ifcopenshell.guid.new(),
                Name="Heat",
                PredefinedType="LOAD_CASE",
                ActionType="VARIABLE_Q",
                ActionSource="NOTDEFINED",
            )
        ]
        model.by_type("IfcStructuralAnalysisModel")[0].LoadedBy = cases
    model.create_entity(
        "IfcRelAssignsToGroup",
        ifcopenshell.guid.new(),
        RelatedObjects=[action],
        RelatingGroup=cases[0],
    )
    return action


class TestTemperatureLoads:
    """Temperature changes of members (``aiz.98``).

    They used to stop the analysis as loads of an unsupported kind.
    """

    def test_is_read_beside_the_loads(self):
        model = _open("beam_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        action = _temperature(
            model, member, DeltaTConstant=20.0, DeltaTY=5.0, DeltaTZ=-10.0
        )
        extracted = Extractor(model).extract_model()
        (group,) = [g for g in extracted.load_groups if g.temperature_loads]
        (heat,) = group.temperature_loads
        assert heat.id == action.GlobalId
        assert heat.member_id == member.GlobalId
        assert (heat.delta_t_constant, heat.delta_t_y, heat.delta_t_z) == (
            20.0,
            5.0,
            -10.0,
        )
        assert all(load.id != action.GlobalId for load in group.loads)
        assert group.has_actions
        # beam_01's concrete gives its coefficient in Pset_MaterialMechanical
        (curve,) = [m for m in extracted.members if m.id == member.GlobalId]
        assert curve.material.thermal_expansion_coefficient == pytest.approx(9.9e-6)

    def test_fahrenheit(self):
        """A difference of 9 degrees F is 5 K, and alpha per F is 1.8 per K."""
        model = _open("beam_01")
        (assignment,) = model.by_type("IfcUnitAssignment")
        kelvin = model.create_entity(
            "IfcSIUnit", None, "THERMODYNAMICTEMPERATUREUNIT", None, "KELVIN"
        )
        fahrenheit = model.create_entity(
            "IfcConversionBasedUnit",
            model.create_entity("IfcDimensionalExponents", 0, 0, 0, 0, 1, 0, 0),
            "THERMODYNAMICTEMPERATUREUNIT",
            "degree Fahrenheit",
            model.create_entity(
                "IfcMeasureWithUnit",
                model.create_entity("IfcThermodynamicTemperatureMeasure", 5 / 9),
                kelvin,
            ),
        )
        assignment.Units = [
            u
            for u in assignment.Units
            if getattr(u, "UnitType", None) != "THERMODYNAMICTEMPERATUREUNIT"
        ] + [fahrenheit]
        # The file gives its coefficients per kelvin, and that unit goes first
        assignment.Units = [
            u
            for u in assignment.Units
            if getattr(u, "UnitType", None) != "THERMALEXPANSIONCOEFFICIENTUNIT"
        ]
        for prop in model.by_type("IfcPropertySingleValue"):
            if prop.Name == "ThermalExpansionCoefficient":
                prop.Unit = None
        member = model.by_type("IfcStructuralCurveMember")[0]
        _temperature(model, member, DeltaTConstant=9.0)
        extracted = Extractor(model).extract_model()
        (heat,) = [t for g in extracted.load_groups for t in g.temperature_loads]
        assert heat.delta_t_constant == pytest.approx(5.0)
        (curve,) = [m for m in extracted.members if m.id == member.GlobalId]
        assert curve.material.thermal_expansion_coefficient == pytest.approx(
            9.9e-6 * 1.8
        )

    def test_surface_member_takes_its_normal_and_dtz(self):
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        _temperature(model, slab, "IfcStructuralPlanarAction", DeltaTZ=10.0)
        extracted = Extractor(model).extract_model()
        (heat,) = [t for g in extracted.load_groups for t in g.temperature_loads]
        assert heat.delta_t_z == 10.0
        assert extracted.members[0].normal == pytest.approx([0.0, 0.0, 1.0])

    def test_a_surface_action_is_read_as_a_planar_one(self):
        """A constant surface action is what a planar action is (ISM #4)."""
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        _temperature(model, slab, "IfcStructuralSurfaceAction", DeltaTConstant=5.0)
        extracted = Extractor(model).extract_model()
        (heat,) = [t for g in extracted.load_groups for t in g.temperature_loads]
        assert heat.delta_t_constant == 5.0
        assert heat.member_id == slab.GlobalId

    def test_dty_on_a_surface_member_is_an_error(self):
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        action = _temperature(model, slab, "IfcStructuralPlanarAction", DeltaTY=10.0)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-LOD-008"
        assert action.GlobalId in error.value.ifc_guids
        assert "DeltaTY" in str(error.value)

    def test_curve_action_on_a_surface_member_is_an_error(self):
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        _temperature(model, slab, DeltaTConstant=10.0)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-LOD-008"
        assert "IfcStructuralCurveMember" in str(error.value)

    def test_varying_distribution_is_an_error(self):
        """Never read as a constant change."""
        model = _open("beam_01")
        member = model.by_type("IfcStructuralCurveMember")[0]
        action = _temperature(model, member, DeltaTConstant=10.0)
        action.PredefinedType = "LINEAR"
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert error.value.code == "E-LOD-008"
        assert "LINEAR" in str(error.value)


def _bound(model, corners, outer=False):
    """A bound through the corners: oriented edges, as the example models have."""
    create = model.create_entity
    vertices = [
        create("IfcVertexPoint", create("IfcCartesianPoint", tuple(c))) for c in corners
    ]
    edges = [
        create(
            "IfcOrientedEdge",
            EdgeElement=create(
                "IfcEdgeCurve",
                vertices[i],
                vertices[(i + 1) % len(vertices)],
                create(
                    "IfcLine",
                    create("IfcCartesianPoint", tuple(corners[i])),
                    create(
                        "IfcVector",
                        create("IfcDirection", (1.0, 0.0, 0.0)),
                        1.0,
                    ),
                ),
                True,
            ),
            Orientation=True,
        )
        for i in range(len(vertices))
    ]
    kind = "IfcFaceOuterBound" if outer else "IfcFaceBound"
    return create(kind, create("IfcEdgeLoop", edges), True)


HOLE = ((2.0, 1.0, 0.0), (3.0, 1.0, 0.0), (3.0, 2.0, 0.0), (2.0, 2.0, 0.0))


class TestFaceBounds:
    """slab_01 is 5 by 3 at z = 0, and its one bound is a plain IfcFaceBound."""

    def _slab(self, *holes, mark_outer=True):
        model = _open("slab_01")
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        face = slab.Representation.Representations[0].Items[0]
        outer = face.Bounds[0]
        if mark_outer:
            outer = model.create_entity(
                "IfcFaceOuterBound", outer.Bound, outer.Orientation
            )
        face.Bounds = [outer] + [_bound(model, hole) for hole in holes]
        return model, face

    def _member(self, model):
        return next(
            m
            for m in Extractor(model).extract_model().members
            if m.__class__.__name__ == "SurfaceMember"
        )

    def test_an_opening_is_read_as_a_hole(self):
        model, _ = self._slab(HOLE)
        member = self._member(model)
        assert len(member.geometry) == 4
        assert member.holes == [[list(corner) for corner in HOLE]]

    def test_the_outer_bound_is_the_outline_wherever_it_is_listed(self):
        """Bounds[0] was once taken: the member became the hole."""
        model, face = self._slab(HOLE)
        face.Bounds = list(face.Bounds)[::-1]
        member = self._member(model)
        assert max(corner[0] for corner in member.geometry) == pytest.approx(5.0)
        assert len(member.holes) == 1

    def test_a_face_with_no_outer_bound_is_an_error(self):
        model, _ = self._slab(HOLE, mark_outer=False)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert "E-IFC-002" in str(error.value)
        assert "outer" in str(error.value)

    def test_a_reversed_edge_gives_its_far_end(self):
        """The start of each edge element was once read, whatever its sense."""
        model, face = self._slab(mark_outer=False)
        before = self._member(model).geometry
        for edge in face.Bounds[0].Bound.EdgeList:
            element = edge.EdgeElement
            element.EdgeStart, element.EdgeEnd = element.EdgeEnd, element.EdgeStart
            edge.Orientation = False
        assert self._member(model).geometry == before

    @pytest.mark.parametrize(
        "corners, reason",
        [
            (((6.0, 1.0, 0.0), (7.0, 1.0, 0.0), (7.0, 2.0, 0.0)), "outside"),
            (((4.0, 1.0, 0.0), (6.0, 1.0, 0.0), (6.0, 2.0, 0.0)), "crosses"),
            (((0.0, 1.0, 0.0), (1.0, 1.0, 0.0), (1.0, 2.0, 0.0)), "touches"),
            (((1.0, 1.0, 0.5), (2.0, 1.0, 0.5), (2.0, 2.0, 0.5)), "plane"),
        ],
    )
    def test_an_opening_not_clear_inside_the_face_is_an_error(self, corners, reason):
        model, _ = self._slab(corners)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert "E-IFC-002" in str(error.value)
        assert reason in str(error.value)

    def test_openings_that_overlap_are_an_error(self):
        other = ((2.5, 1.5, 0.0), (3.5, 1.5, 0.0), (3.5, 2.5, 0.0), (2.5, 2.5, 0.0))
        model, _ = self._slab(HOLE, other)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert "another opening" in str(error.value)

    def test_an_opening_inside_another_is_an_error(self):
        other = ((2.2, 1.2, 0.0), (2.8, 1.2, 0.0), (2.8, 1.8, 0.0))
        model, _ = self._slab(HOLE, other)
        with pytest.raises(ModelExtractionError) as error:
            Extractor(model).extract_model()
        assert "inside another opening" in str(error.value)

    def test_an_opening_moves_with_the_placement(self):
        model, _ = self._slab(HOLE)
        slab = model.by_type("IfcStructuralSurfaceMember")[0]
        slab.ObjectPlacement = model.create_entity(
            "IfcLocalPlacement",
            None,
            model.create_entity(
                "IfcAxis2Placement3D",
                model.create_entity("IfcCartesianPoint", (10.0, 0.0, 0.0)),
            ),
        )
        # The member alone: its supports stay behind, off it (E-JNT-011)
        member = Extractor(model).members_extractor._create_surface_member(slab)
        assert member.holes[0][0] == pytest.approx([12.0, 1.0, 0.0])
