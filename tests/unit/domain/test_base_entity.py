"""
Unit tests for the DomainEntity base class.

This module contains test cases for the DomainEntity base class and related
functionality in the domain model.
"""

import os
import sys
import unittest
import uuid
from pathlib import Path

# Add the project root to the Python path so we can import modules
project_root = Path(__file__).parent.parent.parent.parent
sys.path.append(str(project_root))

# Import directly from the file to handle possible path issues
sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../.."))
)
from ifc_structural_mechanics.domain.base_entity import DomainEntity  # noqa: E402


class TestDomainEntity(unittest.TestCase):
    """Test cases for the DomainEntity base class."""

    def test_init_with_id(self):
        """Test initialization with a provided ID."""
        test_id = "test-123"
        entity = DomainEntity(id=test_id)
        self.assertEqual(entity.id, test_id)
        self.assertEqual(entity.entity_type, "domainentity")

    def test_init_without_id(self):
        """Test initialization without an ID (should generate UUID)."""
        entity = DomainEntity()
        # Verify the ID is a valid UUID
        try:
            uuid.UUID(entity.id)
            is_valid_uuid = True
        except ValueError:
            is_valid_uuid = False
        self.assertTrue(is_valid_uuid)

    def test_init_with_entity_type(self):
        """Test initialization with a provided entity type."""
        entity_type = "test-entity"
        entity = DomainEntity(entity_type=entity_type)
        self.assertEqual(entity.entity_type, entity_type)

    def test_validate_id(self):
        """Test ID validation."""
        # Valid ID
        entity = DomainEntity(id="valid-id")
        self.assertTrue(entity.validate())

        # Create an entity with a proper ID first (UUID is generated for None)
        entity_for_test = DomainEntity()
        # Then set the ID to None manually to test validation
        entity_for_test.id = None
        # Now validate which should fail
        with self.assertRaises(ValueError):
            entity_for_test.validate()

        # Create another entity and set ID to empty string
        entity_empty = DomainEntity()
        entity_empty.id = ""
        # Validate which should fail
        with self.assertRaises(ValueError):
            entity_empty.validate()


class ConcreteEntity(DomainEntity):
    """Concrete implementation of DomainEntity for testing."""

    def __init__(self, id=None, name=None, value=None):
        """Initialize with custom properties."""
        # Set instance attributes before calling parent constructor
        # to avoid validation errors
        self.name = name
        self.value = value
        # Now call parent constructor which may trigger validation
        super().__init__(id=id, entity_type="concrete")

    def validate(self) -> bool:
        """Validate concrete entity."""
        super().validate()
        if self.value is None:
            raise ValueError("value cannot be None")
        return True


class TestConcreteEntity(unittest.TestCase):
    """Test cases for the ConcreteEntity (subclass) implementation."""

    def test_concrete_init(self):
        """Test initialization of concrete entity."""
        entity = ConcreteEntity(id="test", name="Test Entity", value=123)
        self.assertEqual(entity.id, "test")
        self.assertEqual(entity.entity_type, "concrete")
        self.assertEqual(entity.name, "Test Entity")
        self.assertEqual(entity.value, 123)

    def test_concrete_validation(self):
        """Test validation in concrete entity."""
        # Valid entity
        entity = ConcreteEntity(id="test", name="Test Entity", value=123)
        self.assertTrue(entity.validate())

        # Invalid (value is None)
        with self.assertRaises(ValueError):
            ConcreteEntity(id="test", name="Test Entity", value=None)

        # Valid with None name (allowed)
        entity = ConcreteEntity(id="test", name=None, value=123)
        self.assertTrue(entity.validate())


if __name__ == "__main__":
    unittest.main()
