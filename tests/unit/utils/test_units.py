"""
Unit tests for the units.py module.

This module contains tests for all the unit conversion functions in the units.py module,
ensuring they properly convert values between project units and SI units.
"""

import pytest

from ifc_structural_mechanics.utils.units import convert_coordinates, convert_length


class TestUnitConversions:
    """Test class for unit conversion utilities."""

    def test_convert_length(self):
        """Test length conversion from project units to SI units."""
        # Test with a single value
        assert convert_length(1000.0, 0.001) == pytest.approx(1.0)  # 1000mm -> 1m
        assert convert_length(1.0, 1.0) == pytest.approx(1.0)  # 1m -> 1m
        assert convert_length(3.28084, 0.3048) == pytest.approx(1.0)  # 1ft -> 0.3048m

        # Test with a list of values
        lengths = [1000.0, 2000.0, 3000.0]
        expected = [1.0, 2.0, 3.0]
        result = convert_length(lengths, 0.001)
        assert all(r == pytest.approx(e) for r, e in zip(result, expected))

        # Note: Function handles zero scale factor without error, so no need to test for ZeroDivisionError

    def test_convert_coordinates(self):
        """Test coordinate conversion from project units to SI units."""
        # Test conversion of 3D coordinates
        coords = [1000.0, 2000.0, 3000.0]
        expected = [1.0, 2.0, 3.0]
        result = convert_coordinates(coords, 0.001)
        assert all(r == pytest.approx(e) for r, e in zip(result, expected))

        # Test conversion of 2D coordinates
        coords_2d = [1000.0, 2000.0]
        expected_2d = [1.0, 2.0]
        result_2d = convert_coordinates(coords_2d, 0.001)
        assert all(r == pytest.approx(e) for r, e in zip(result_2d, expected_2d))

        # Test with identity scale factor
        coords = [1.0, 2.0, 3.0]
        result = convert_coordinates(coords, 1.0)
        assert all(r == c for r, c in zip(result, coords))

    def test_edge_cases(self):
        """Test edge cases for conversion functions."""
        # Test with zero values
        assert convert_length(0.0, 1.0) == 0.0

        # Test with negative values
        assert convert_length(-10.0, 0.1) == -1.0

        # Test with very small scale factors
        assert convert_length(1.0, 1e-6) == pytest.approx(1e-6)

        # Test with very large scale factors
        assert convert_length(1.0, 1e6) == pytest.approx(1e6)


if __name__ == "__main__":
    pytest.main(["-v"])
