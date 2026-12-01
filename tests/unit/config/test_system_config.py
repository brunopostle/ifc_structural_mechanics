def test_system_config_executables():
    """
    Test executable path handling.
    """
    from ifc_structural_mechanics.config.system_config import SystemConfig

    # Create a config
    config = SystemConfig()

    # Test getting executable paths
    calculix_path = config.get_calculix_path()

    # These might be None if the executables aren't in PATH
    # Just test that the methods run and return values of the expected type
    assert calculix_path is None or isinstance(calculix_path, str)

    # Test the generic method
    assert config.get_executable_path("calculix") == calculix_path

    # Test getting a non-existent executable
    assert config.get_executable_path("non_existent") is None
