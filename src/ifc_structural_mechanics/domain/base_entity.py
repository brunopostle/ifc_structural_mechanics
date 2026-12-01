"""
Base entity class for IFC structural analysis domain models.

This module provides a base class that defines common functionality for all
domain entities in the structural analysis model, including validation,
property access, and serialization.
"""

import uuid
from typing import Any, Dict, Optional


class DomainEntity:
    """
    Base class for all domain entities in the structural analysis model.

    This class provides common functionality for all domain entities, including:
    - Unique identifier management
    - Entity type specification
    - Property validation
    - Metadata management
    - Serialization to dictionary format

    All domain entities should inherit from this class to ensure consistent
    behavior and reduce code duplication across the domain model.
    """

    def __init__(
        self,
        id: Optional[str] = None,
        entity_type: Optional[str] = None,
        allow_validation_bypass: bool = False,
    ) -> None:
        """
        Initialize a domain entity with a unique identifier and type.

        Args:
            id: Unique identifier for the entity. If None, a UUID will be generated.
            entity_type: Type of the entity (e.g., "member", "connection", "load").
                If None, the class name will be used.
            allow_validation_bypass: If True, allows bypassing validation for testing
                or incremental construction.

        Raises:
            ValueError: If validation fails and allow_validation_bypass is False.
        """
        # Set ID (generate UUID if not provided)
        self.id = id if id is not None else str(uuid.uuid4())

        # Set entity type (use class name if not provided)
        self.entity_type = (
            entity_type if entity_type is not None else self.__class__.__name__.lower()
        )

        # Initialize metadata dictionary for additional properties
        self.metadata: Dict[str, Any] = {}

        # Initialize validation bypass flag
        self._allow_validation_bypass = allow_validation_bypass

        # Perform validation unless bypassed
        if not allow_validation_bypass:
            self.validate()

    def validate(self) -> bool:
        """
        Validate the entity properties.

        This method should be overridden by subclasses to implement specific
        validation logic. The base implementation validates the ID.

        Returns:
            True if the entity is valid.

        Raises:
            ValueError: If validation fails.
        """
        self._validate_id()
        return True

    def _validate_id(self) -> None:
        """
        Validate the entity ID.

        Raises:
            ValueError: If the ID is not a valid string.
        """
        if self.id is None:
            raise ValueError("Entity ID cannot be None")
        if not isinstance(self.id, str):
            raise ValueError(f"Entity ID must be a string, got {type(self.id)}")
        if self.id == "":
            raise ValueError("Entity ID cannot be empty")

    def add_metadata(self, key: str, value: Any) -> None:
        """
        Add metadata to the entity.

        Args:
            key: Key for the metadata.
            value: Value to store.
        """
        self.metadata[key] = value

    def as_dict(self) -> Dict[str, Any]:
        """
        Convert the entity to a dictionary representation.

        Returns:
            Dictionary representation of the entity.
        """
        result = {"id": self.id, "entity_type": self.entity_type}

        # Include metadata if not empty
        if self.metadata:
            result["metadata"] = self.metadata.copy()

        return result
