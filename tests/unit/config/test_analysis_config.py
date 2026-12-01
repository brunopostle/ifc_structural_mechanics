import os
import tempfile

import pytest
import yaml

from ifc_structural_mechanics.config.analysis_config import AnalysisConfig


def test_analysis_config_default_initialization():
    """
    Test default initialization of AnalysisConfig.
    """
    config = AnalysisConfig()

    # Check default analysis type
    assert config.get_analysis_type() == "linear_static"


def test_analysis_config_load_from_file():
    """
    Test loading configuration from a YAML file.
    """
    # Create a temporary config file
    with tempfile.NamedTemporaryFile(
        mode="w", delete=False, suffix=".yaml"
    ) as temp_config:
        config_data = {
            "analysis_type": "linear_buckling",
            "solver_params": {"num_eigenvalues": 10, "solver_method": "lanczos_plus"},
            "result_output": {
                "displacement": False,
                "stress": True,
                "strain": True,
                "reaction_forces": True,
            },
        }
        yaml.safe_dump(config_data, temp_config)
        temp_config_path = temp_config.name

    try:
        # Load the configuration
        config = AnalysisConfig(temp_config_path)

        # Verify loaded configuration
        assert config.get_analysis_type() == "linear_buckling"
    finally:
        # Clean up the temporary file
        os.unlink(temp_config_path)


def test_analysis_config_invalid_configuration():
    """
    Test error handling for invalid configurations.
    """
    # Create a temporary config file with invalid data
    with tempfile.NamedTemporaryFile(
        mode="w", delete=False, suffix=".yaml"
    ) as temp_config:
        invalid_config_data = {
            "analysis_type": "non_existent_type",
            "solver_params": {"max_iterations": "not_an_integer"},
            "result_output": {"displacement": "not_a_boolean"},
        }
        yaml.safe_dump(invalid_config_data, temp_config)
        temp_config_path = temp_config.name

    try:
        # Attempt to load invalid configuration
        with pytest.raises(ValueError):
            AnalysisConfig(temp_config_path)
    finally:
        # Clean up the temporary file
        os.unlink(temp_config_path)


def test_analysis_config_supported_analysis_types():
    """
    Test the supported analysis types.
    """
    # Check that all predefined analysis types have necessary attributes
    for analysis_type, type_config in AnalysisConfig.ANALYSIS_TYPES.items():
        # Verify key attributes
        assert "description" in type_config
        assert "default_solver_params" in type_config

        # Verify solver parameters exist
        assert isinstance(type_config["default_solver_params"], dict)
        assert len(type_config["default_solver_params"]) > 0


def test_modal_analysis_asks_for_ten_modes_by_default():
    config = AnalysisConfig()
    config.set_analysis_type("modal")
    config.validate()
    assert config.get_num_modes() == 10
    config.set_num_modes(4)
    assert config.get_num_modes() == 4


def test_modal_analysis_needs_a_mode():
    config = AnalysisConfig()
    config.set_analysis_type("modal")
    with pytest.raises(ValueError):
        config.set_num_modes(0)


def test_choosing_modes_leaves_the_defaults_alone():
    """The parameters are a copy: one analysis does not change the next."""
    config = AnalysisConfig()
    config.set_analysis_type("modal")
    config.set_num_modes(3)
    assert AnalysisConfig.ANALYSIS_TYPES["modal"]["default_solver_params"] == {
        "num_modes": 10
    }
