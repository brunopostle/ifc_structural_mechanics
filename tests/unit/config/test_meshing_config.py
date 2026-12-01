import pytest

from ifc_structural_mechanics.config.meshing_config import MeshingConfig


def test_meshing_config_default_initialization():
    """
    Test default initialization of MeshingConfig.
    """
    config = MeshingConfig()

    # Check global settings
    global_settings = config._config["global_settings"]
    assert "default_element_size" in global_settings
    assert "max_element_size" in global_settings
    assert "min_element_size" in global_settings

    # Check member type configurations
    member_types = config._config["member_types"]
    assert "curve_members" in member_types
    assert "surface_members" in member_types


def test_meshing_config_set_element_type():
    """
    Test setting element type for different member types.
    """
    config = MeshingConfig()

    # Set valid element types
    config.set_element_type("curve_members", "1D_quadratic")
    config.set_element_type("surface_members", "2D_quadratic_triangle")

    # Verify the changes
    assert config.get_element_type("curve_members") == "1D_quadratic"
    assert config.get_element_type("surface_members") == "2D_quadratic_triangle"

    # Try setting invalid element type
    with pytest.raises(ValueError, match="Invalid element type"):
        config.set_element_type("curve_members", "invalid_type")


def test_meshing_config_default_element_type():
    """
    Test that default element types are correctly set.
    """
    config = MeshingConfig()

    # Quadratic by default: linear shells are far too stiff in bending
    assert config.get_element_type("curve_members") == "1D_quadratic"
    assert config.get_element_type("surface_members") == "2D_quadratic_triangle"
    assert config.get_element_order() == 2


def test_meshing_config_element_order():
    """The mesh order follows the element types, and can be set in one call."""
    config = MeshingConfig()

    config.set_element_order(1)
    assert config.get_element_type("curve_members") == "1D_linear"
    assert config.get_element_type("surface_members") == "2D_linear_triangle"
    assert config.get_element_order() == 1

    # Gmsh has one order for the whole mesh: one quadratic type is enough
    config.set_element_type("surface_members", "2D_quadratic_triangle")
    assert config.get_element_order() == 2

    with pytest.raises(ValueError):
        config.set_element_order(3)


def test_meshing_config_element_type_validation():
    """
    Test validation of element types for different member types.
    """
    config = MeshingConfig()

    # Verify valid element types
    for member_type, types in config.ELEMENT_TYPES.items():
        for element_type in types:
            # This should not raise an exception
            config.set_element_type(member_type, element_type)

        # Verify an error is raised for invalid element types
        with pytest.raises(ValueError, match="Invalid element type"):
            config.set_element_type(member_type, "non_existent_type")


def test_meshing_config_default_mesh_size():
    """One size for every member type; the largest size grows with it."""
    config = MeshingConfig()
    config.set_default_mesh_size(2.0)
    assert config.get_default_element_size() == 2.0
    assert config.get_element_size("curve_members") == 2.0
    assert config.get_element_size("surface_members") == 2.0
    assert config.get_max_element_size() == 2.0


def test_meshing_config_mesh_size_below_the_minimum():
    config = MeshingConfig()
    with pytest.raises(ValueError):
        config.set_default_mesh_size(0.005)
    with pytest.raises(ValueError):
        config.set_default_mesh_size(0.0)


def test_meshing_config_local_size_lowers_the_minimum():
    config = MeshingConfig()
    config.set_default_mesh_size(1.0)
    config.set_local_element_size("guid", 0.002)
    assert config.get_min_element_size() == 0.002
    assert config.get_local_element_sizes() == {"guid": 0.002}
