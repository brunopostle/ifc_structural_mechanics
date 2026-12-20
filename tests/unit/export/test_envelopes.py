"""Envelopes point by point over load combinations (ISM issue 3)."""

import pytest

from ifc_structural_mechanics.export import envelopes


def _diagram(distances, moments):
    return {"distance_m": list(distances), "Mf1_Nm": list(moments)}


class TestDiagramEnvelope:
    def test_each_station_its_own_combination(self):
        """A support moment and a span moment from different combinations."""
        envelope = envelopes.diagram_envelope(
            {
                0: _diagram([0, 1, 2], [0, -10, 40]),
                3: _diagram([0, 1, 2], [0, -20, 25]),
            },
            keys=("Mf1_Nm",),
        )
        assert envelope["distance_m"] == [0, 1, 2]
        moments = envelope["Mf1_Nm"]
        assert moments["max"] == [0, -10, 40]
        assert moments["min"] == [0, -20, 25]
        assert moments["max_from"] == [0, 0, 0]
        assert moments["min_from"] == [0, 3, 3]

    def test_stations_of_every_diagram_straight_between(self):
        envelope = envelopes.diagram_envelope(
            {0: _diagram([0, 2], [0, 20]), 1: _diagram([0, 1, 2], [5, 5, 5])},
            keys=("Mf1_Nm",),
        )
        assert envelope["distance_m"] == [0, 1, 2]
        assert envelope["Mf1_Nm"]["max"] == [5, 10, 20]
        assert envelope["Mf1_Nm"]["max_from"] == [1, 0, 0]
        assert envelope["Mf1_Nm"]["min"] == [0, 5, 5]

    def test_a_jump_in_one_diagram_is_a_jump_in_the_envelope(self):
        envelope = envelopes.diagram_envelope(
            {
                0: _diagram([0, 1, 1, 2], [0, 10, -10, 0]),
                1: _diagram([0, 1, 2], [0, 3, 0]),
            },
            keys=("Mf1_Nm",),
        )
        assert envelope["distance_m"] == [0, 1, 1, 2]
        assert envelope["Mf1_Nm"]["max"] == [0, 10, 3, 0]
        assert envelope["Mf1_Nm"]["min"] == [0, 3, -10, 0]
        assert envelope["Mf1_Nm"]["max_from"][1:3] == [0, 1]

    def test_a_tie_names_the_first(self):
        envelope = envelopes.diagram_envelope(
            {2: _diagram([0, 1], [1, 1]), 5: _diagram([0, 1], [1, 1])},
            keys=("Mf1_Nm",),
        )
        assert envelope["Mf1_Nm"]["max_from"] == [2, 2]
        assert envelope["Mf1_Nm"]["min_from"] == [2, 2]

    def test_none_without_diagrams(self):
        assert envelopes.diagram_envelope({}) is None


class TestFields:
    def test_cases_times_factors(self):
        by_case = {"D": {"uz_m": [0.0, -1.0]}, "L": {"uz_m": [0.0, -2.0]}}
        combined = envelopes.combined_fields(by_case, {"D": 1.35, "L": 1.5}, ["uz_m"])
        assert list(combined["uz_m"]) == pytest.approx([0.0, -4.35])

    def test_a_case_without_fields_gives_none(self):
        assert (
            envelopes.combined_fields({"D": {"uz_m": [0.0]}}, {"W": 1.0}, ["uz_m"])
            is None
        )

    def test_point_by_point(self):
        envelope = envelopes.field_envelope(
            {0: {"uz_m": [-1.0, -3.0]}, 1: {"uz_m": [-2.0, -2.0]}}, ["uz_m"]
        )
        assert envelope["uz_m"] == {
            "max": [-1.0, -2.0],
            "min": [-2.0, -3.0],
            "max_from": [0, 1],
            "min_from": [1, 0],
        }


class TestValues:
    def test_each_component(self):
        envelope = envelopes.value_envelope(
            {0: {"fz_N": 10.0, "fx_N": 1.0}, 1: {"fz_N": 30.0, "fx_N": -1.0}}
        )
        assert envelope["fz_N"] == {
            "max": 30.0,
            "min": 10.0,
            "max_from": 1,
            "min_from": 0,
        }
        assert envelope["fx_N"]["min_from"] == 1

    def test_a_tie_names_the_first(self):
        envelope = envelopes.value_envelope({4: {"fz_N": 1.0}, 2: {"fz_N": 1.0}})
        assert envelope["fz_N"]["max_from"] == 2
        assert envelope["fz_N"]["min_from"] == 2
