"""
Tests for the result domain model classes.
"""

import math

import pytest

from ifc_structural_mechanics.domain.result import (
    DisplacementResult,
    ReactionForceResult,
    Result,
    StrainResult,
    StressResult,
)


class TestResult:
    """Tests for the base Result class."""

    def test_initialization(self):
        """Test initialization of a result."""
        result = Result("test-type", "element-1")
        assert result.result_type == "test-type"
        assert result.reference_element == "element-1"
        assert result.values == {}
        assert result.metadata == {}

    def test_add_get_value(self):
        """Test adding and getting result values."""
        result = Result("test-type", "element-1")

        # Add a value
        result.add_value("key1", 10.0)
        assert result.values["key1"] == 10.0
        assert result.get_value("key1") == 10.0
        assert result.has_value("key1")

        # Add another value
        result.add_value("key2", "value2")
        assert result.values["key2"] == "value2"
        assert result.get_value("key2") == "value2"
        assert result.has_value("key2")

        # Override a value
        result.add_value("key1", 20.0)
        assert result.values["key1"] == 20.0
        assert result.get_value("key1") == 20.0

        # Test getting a non-existent value
        with pytest.raises(KeyError):
            result.get_value("non-existent")

        # Test has_value for non-existent key
        assert not result.has_value("non-existent")

    def test_add_metadata(self):
        """Test adding result metadata."""
        result = Result("test-type", "element-1")

        # Add metadata
        result.add_metadata("meta1", "data1")
        assert result.metadata["meta1"] == "data1"

        # Add another metadata
        result.add_metadata("meta2", 42)
        assert result.metadata["meta2"] == 42

        # Override metadata
        result.add_metadata("meta1", "updated")
        assert result.metadata["meta1"] == "updated"

    def test_validation(self):
        """Test validation of results."""
        result = Result("test-type", "element-1")

        # Result with no values should be invalid
        assert not result.validate()

        # Result with values should be valid
        result.add_value("key1", 10.0)
        assert result.validate()

        # Result with empty reference_element should be invalid
        invalid_result = Result("test-type", "")
        invalid_result.add_value("key1", 10.0)
        assert not invalid_result.validate()


class TestDisplacementResult:
    """Tests for the DisplacementResult class."""

    def test_initialization(self):
        """Test initialization of a displacement result."""
        # Test with load case
        result = DisplacementResult("element-1", "load-case-1")
        assert result.result_type == "displacement"
        assert result.reference_element == "element-1"
        assert result.metadata["load_case"] == "load-case-1"

        # Test without load case
        result = DisplacementResult("element-1")
        assert result.result_type == "displacement"
        assert result.reference_element == "element-1"
        assert not result.metadata  # No metadata if no load case

    def test_translations_rotations(self):
        """Test setting and getting translations and rotations."""
        result = DisplacementResult("element-1")

        # Set translations
        result.set_translations([1.0, 2.0, 3.0])
        assert result.get_value("tx") == 1.0
        assert result.get_value("ty") == 2.0
        assert result.get_value("tz") == 3.0
        assert result.get_translations() == [1.0, 2.0, 3.0]

        # Set rotations
        result.set_rotations([0.1, 0.2, 0.3])
        assert result.get_value("rx") == 0.1
        assert result.get_value("ry") == 0.2
        assert result.get_value("rz") == 0.3
        assert result.get_rotations() == [0.1, 0.2, 0.3]

        # Test invalid translations
        with pytest.raises(ValueError):
            result.set_translations([1.0, 2.0])  # Only 2 values

        # Test invalid rotations
        with pytest.raises(ValueError):
            result.set_rotations([0.1, 0.2, 0.3, 0.4])  # 4 values

        # Test get_translations with partial values
        partial_result = DisplacementResult("element-2")
        partial_result.add_value("tx", 1.0)
        partial_result.add_value("tz", 3.0)
        assert partial_result.get_translations() == [1.0, 0.0, 3.0]

        # Test get_rotations with no values
        assert partial_result.get_rotations() == [0.0, 0.0, 0.0]

    def test_magnitude(self):
        """Test calculating displacement magnitude."""
        result = DisplacementResult("element-1")

        # Set translations
        result.set_translations([3.0, 4.0, 0.0])

        # Test magnitude calculation (3-4-5 triangle)
        assert result.get_magnitude() == 5.0

        # Test with different values
        result.set_translations([1.0, 1.0, 1.0])
        assert result.get_magnitude() == math.sqrt(3.0)

    def test_validation(self):
        """Test validation of displacement results."""
        result = DisplacementResult("element-1")

        # Result with no displacement values should be invalid
        assert not result.validate()

        # Result with only translations should be valid
        result.set_translations([1.0, 2.0, 3.0])
        assert result.validate()

        # Result with only rotations should be valid
        result = DisplacementResult("element-1")
        result.set_rotations([0.1, 0.2, 0.3])
        assert result.validate()

        # Result with partial values should be valid
        result = DisplacementResult("element-1")
        result.add_value("tx", 1.0)
        assert result.validate()


class TestStressResult:
    """Tests for the StressResult class."""

    def test_initialization(self):
        """Test initialization of a stress result."""
        # Test with load case
        result = StressResult("element-1", "load-case-1")
        assert result.result_type == "stress"
        assert result.reference_element == "element-1"
        assert result.metadata["load_case"] == "load-case-1"

        # Test without load case
        result = StressResult("element-1")
        assert result.result_type == "stress"
        assert result.reference_element == "element-1"
        assert not result.metadata  # No metadata if no load case

    def test_principal_stresses(self):
        """Test setting principal stresses."""
        result = StressResult("element-1")

        # Set principal stresses
        result.set_principal_stresses([100.0, 50.0, 25.0])
        assert result.get_value("s1") == 100.0
        assert result.get_value("s2") == 50.0
        assert result.get_value("s3") == 25.0

        # Test invalid principal stresses
        with pytest.raises(ValueError):
            result.set_principal_stresses([100.0, 50.0])  # Only 2 values


class TestStrainResult:
    """Tests for the StrainResult class."""

    def test_initialization(self):
        """Test initialization of a strain result."""
        # Test with load case
        result = StrainResult("element-1", "load-case-1")
        assert result.result_type == "strain"
        assert result.reference_element == "element-1"
        assert result.metadata["load_case"] == "load-case-1"

        # Test without load case
        result = StrainResult("element-1")
        assert result.result_type == "strain"
        assert result.reference_element == "element-1"
        assert not result.metadata  # No metadata if no load case


class TestReactionForceResult:
    """Tests for the ReactionForceResult class."""

    def test_initialization(self):
        """Test initialization of a reaction force result."""
        # Test with load case
        result = ReactionForceResult("element-1", "load-case-1")
        assert result.result_type == "reaction"
        assert result.reference_element == "element-1"
        assert result.metadata["load_case"] == "load-case-1"

        # Test without load case
        result = ReactionForceResult("element-1")
        assert result.result_type == "reaction"
        assert result.reference_element == "element-1"
        assert not result.metadata  # No metadata if no load case

    def test_forces_moments(self):
        """Test setting and getting forces and moments."""
        result = ReactionForceResult("element-1")

        # Set forces
        result.set_forces([100.0, 200.0, 300.0])
        assert result.get_value("fx") == 100.0
        assert result.get_value("fy") == 200.0
        assert result.get_value("fz") == 300.0
        assert result.get_forces() == [100.0, 200.0, 300.0]

        # Set moments
        result.set_moments([50.0, 60.0, 70.0])
        assert result.get_value("mx") == 50.0
        assert result.get_value("my") == 60.0
        assert result.get_value("mz") == 70.0
        assert result.get_moments() == [50.0, 60.0, 70.0]

        # Test invalid forces
        with pytest.raises(ValueError):
            result.set_forces([100.0, 200.0, 300.0, 400.0])  # 4 values

        # Test invalid moments
        with pytest.raises(ValueError):
            result.set_moments([50.0, 60.0])  # Only 2 values

        # Test get_forces with partial values
        partial_result = ReactionForceResult("element-2")
        partial_result.add_value("fx", 100.0)
        partial_result.add_value("fz", 300.0)
        assert partial_result.get_forces() == [100.0, 0.0, 300.0]

        # Test get_moments with no values
        assert partial_result.get_moments() == [0.0, 0.0, 0.0]

    def test_validation(self):
        """Test validation of reaction force results."""
        result = ReactionForceResult("element-1")

        # Result with no reaction values should be invalid
        assert not result.validate()

        # Result with only forces should be valid
        result.set_forces([100.0, 200.0, 300.0])
        assert result.validate()

        # Result with only moments should be valid
        result = ReactionForceResult("element-1")
        result.set_moments([50.0, 60.0, 70.0])
        assert result.validate()

        # Result with partial values should be valid
        result = ReactionForceResult("element-1")
        result.add_value("fx", 100.0)
        assert result.validate()
