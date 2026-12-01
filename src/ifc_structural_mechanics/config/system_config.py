import os
import shutil
from typing import Any, Dict, Optional

from .base_config import BaseConfig

#: The environment variable that names the CalculiX executable to run
CCX_VARIABLE = "IFC_ANALYSIS_CCX"


class SystemConfig(BaseConfig):
    """Where the external tools are: the CalculiX executable."""

    def _get_default_config(self) -> Dict[str, Any]:
        # A ccx that is not on the PATH, or another than the one that is
        return {"calculix": os.environ.get(CCX_VARIABLE) or shutil.which("ccx")}

    def get_calculix_path(self) -> Optional[str]:
        """The CalculiX executable, or None if none was found.

        It is checked where it is needed, with a coded error that says what
        to install (``calculix_runner.find_calculix``).
        """
        return self._config["calculix"]
