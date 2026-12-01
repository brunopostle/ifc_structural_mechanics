"""
Tests for the StructuralModel class.
"""

import pytest

from ifc_structural_mechanics.domain.structural_model import StructuralModel


# Mock classes for testing
class MockElement:
    def __init__(self, id):
        self.id = id


class MockMember(MockElement):
    pass


class MockConnection(MockElement):
    pass


class MockLoadGroup(MockElement):
    pass


class MockLoadCombination(MockElement):
    pass


class MockResult(MockElement):
    pass


class TestStructuralModel:
    """Test cases for the StructuralModel class."""

    def test_initialization(self):
        """Test that a model can be initialized correctly."""
        # Test with all parameters
        model = StructuralModel(
            id="test_model", name="Test Model", description="Test description"
        )
        assert model.id == "test_model"
        assert model.name == "Test Model"
        assert model.description == "Test description"
        assert model.members == []
        assert model.connections == []
        assert model.load_groups == []
        assert model.load_combinations == []
        assert model.results == []

        # Test with only required parameters
        model = StructuralModel(id="test_model")
        assert model.id == "test_model"
        assert model.name is None
        assert model.description is None
        assert model.members == []
        assert model.connections == []
        assert model.load_groups == []
        assert model.load_combinations == []
        assert model.results == []

    def test_initialization_with_invalid_id(self):
        """Test that initialization fails with an empty ID."""
        with pytest.raises(ValueError):
            StructuralModel(id="")

        with pytest.raises(ValueError):
            StructuralModel(id=None)

    def test_add_member(self):
        """Test adding a member to the model."""
        model = StructuralModel(id="test_model")
        member = MockMember(id="member1")
        model.add_member(member)
        assert len(model.members) == 1
        assert model.members[0] == member

    def test_add_duplicate_member(self):
        """Test that adding a duplicate member raises an error."""
        model = StructuralModel(id="test_model")
        member = MockMember(id="member1")
        model.add_member(member)

        # Try to add a member with the same ID
        duplicate_member = MockMember(id="member1")
        with pytest.raises(ValueError):
            model.add_member(duplicate_member)

    def test_get_member(self):
        """Test getting a member by ID."""
        model = StructuralModel(id="test_model")
        member1 = MockMember(id="member1")
        member2 = MockMember(id="member2")
        model.add_member(member1)
        model.add_member(member2)

        # Get existing member
        result = model.get_member("member1")
        assert result == member1

        # Try to get a non-existent member
        result = model.get_member("non_existent")
        assert result is None

    def test_add_connection(self):
        """Test adding a connection to the model."""
        model = StructuralModel(id="test_model")
        connection = MockConnection(id="connection1")
        model.add_connection(connection)
        assert len(model.connections) == 1
        assert model.connections[0] == connection

    def test_add_duplicate_connection(self):
        """Test that adding a duplicate connection raises an error."""
        model = StructuralModel(id="test_model")
        connection = MockConnection(id="connection1")
        model.add_connection(connection)

        # Try to add a connection with the same ID
        duplicate_connection = MockConnection(id="connection1")
        with pytest.raises(ValueError):
            model.add_connection(duplicate_connection)

    def test_get_connection(self):
        """Test getting a connection by ID."""
        model = StructuralModel(id="test_model")
        connection1 = MockConnection(id="connection1")
        connection2 = MockConnection(id="connection2")
        model.add_connection(connection1)
        model.add_connection(connection2)

        # Get existing connection
        result = model.get_connection("connection1")
        assert result == connection1

        # Try to get a non-existent connection
        result = model.get_connection("non_existent")
        assert result is None

    def test_add_load_group(self):
        """Test adding a load group to the model."""
        model = StructuralModel(id="test_model")
        load_group = MockLoadGroup(id="load_group1")
        model.add_load_group(load_group)
        assert len(model.load_groups) == 1
        assert model.load_groups[0] == load_group

    def test_add_duplicate_load_group(self):
        """Test that adding a duplicate load group raises an error."""
        model = StructuralModel(id="test_model")
        load_group = MockLoadGroup(id="load_group1")
        model.add_load_group(load_group)

        # Try to add a load group with the same ID
        duplicate_load_group = MockLoadGroup(id="load_group1")
        with pytest.raises(ValueError):
            model.add_load_group(duplicate_load_group)

    def test_get_load_group(self):
        """Test getting a load group by ID."""
        model = StructuralModel(id="test_model")
        load_group1 = MockLoadGroup(id="load_group1")
        load_group2 = MockLoadGroup(id="load_group2")
        model.add_load_group(load_group1)
        model.add_load_group(load_group2)

        # Get existing load group
        result = model.get_load_group("load_group1")
        assert result == load_group1

        # Try to get a non-existent load group
        result = model.get_load_group("non_existent")
        assert result is None

    def test_add_load_combination(self):
        """Test adding a load combination to the model."""
        model = StructuralModel(id="test_model")
        load_combination = MockLoadCombination(id="load_combination1")
        model.add_load_combination(load_combination)
        assert len(model.load_combinations) == 1
        assert model.load_combinations[0] == load_combination

    def test_add_duplicate_load_combination(self):
        """Test that adding a duplicate load combination raises an error."""
        model = StructuralModel(id="test_model")
        load_combination = MockLoadCombination(id="load_combination1")
        model.add_load_combination(load_combination)

        # Try to add a load combination with the same ID
        duplicate_load_combination = MockLoadCombination(id="load_combination1")
        with pytest.raises(ValueError):
            model.add_load_combination(duplicate_load_combination)


class TestRegisterNodeMemberships:
    """Tests for StructuralModel.register_node_memberships()."""

    def test_nodes_mapped_to_member(self):
        model = StructuralModel(id="m")
        model.register_node_memberships([1, 2, 3], "beam_1")
        assert model.node_to_member[1] == "beam_1"
        assert model.node_to_member[2] == "beam_1"
        assert model.node_to_member[3] == "beam_1"

    def test_multiple_members(self):
        model = StructuralModel(id="m")
        model.register_node_memberships([1, 2], "beam_1")
        model.register_node_memberships([3, 4], "beam_2")
        assert model.node_to_member[1] == "beam_1"
        assert model.node_to_member[3] == "beam_2"

    def test_empty_node_list(self):
        model = StructuralModel(id="m")
        model.register_node_memberships([], "beam_1")
        assert model.node_to_member == {}

    def test_later_registration_overwrites(self):
        """If the same node is registered twice, the later call wins."""
        model = StructuralModel(id="m")
        model.register_node_memberships([5], "beam_1")
        model.register_node_memberships([5], "beam_2")
        assert model.node_to_member[5] == "beam_2"

    def test_node_to_member_starts_empty(self):
        model = StructuralModel(id="m")
        assert model.node_to_member == {}
