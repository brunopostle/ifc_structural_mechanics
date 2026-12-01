from ifc_structural_mechanics.config.system_config import CCX_VARIABLE, SystemConfig


def test_system_config_calculix_from_the_environment(monkeypatch):
    """IFC_ANALYSIS_CCX names the executable, before the PATH."""
    monkeypatch.setenv(CCX_VARIABLE, "/opt/ccx/bin/ccx_2.23")
    assert SystemConfig().get_calculix_path() == "/opt/ccx/bin/ccx_2.23"


def test_system_config_calculix_from_the_path(monkeypatch):
    monkeypatch.delenv(CCX_VARIABLE, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    assert SystemConfig().get_calculix_path() == "/usr/bin/ccx"
