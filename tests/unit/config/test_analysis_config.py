import pytest

from ifc_structural_mechanics.config.analysis_config import AnalysisConfig


def test_analysis_config_default_initialization():
    """
    Test default initialization of AnalysisConfig.
    """
    config = AnalysisConfig()

    # Check default analysis type
    assert config.get_analysis_type() == "linear_static"


def test_modal_analysis_asks_for_ten_modes_by_default():
    config = AnalysisConfig()
    config.set_analysis_type("modal")
    assert config.get_num_modes() == 10
    config.set_num_modes(4)
    assert config.get_num_modes() == 4


def test_modal_analysis_needs_a_mode():
    config = AnalysisConfig()
    config.set_analysis_type("modal")
    with pytest.raises(ValueError):
        config.set_num_modes(0)


def test_analysis_config_unknown_analysis_type():
    config = AnalysisConfig()
    with pytest.raises(ValueError):
        config.set_analysis_type("non_existent_type")
    assert set(AnalysisConfig.ANALYSIS_TYPES) == {
        "linear_static",
        "linear_buckling",
        "modal",
    }


def test_choosing_modes_leaves_the_next_analysis_alone():
    config = AnalysisConfig()
    config.set_analysis_type("modal")
    config.set_num_modes(3)
    assert AnalysisConfig().get_num_modes() == 10
