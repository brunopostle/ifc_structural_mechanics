from abc import ABC, abstractmethod
from typing import Any, Dict


class BaseConfig(ABC):
    """Settings held in a dictionary, starting from the subclass's defaults.

    They are changed by the subclass's setters, which check what they are
    given; there is no configuration file.
    """

    def __init__(self) -> None:
        self._config: Dict[str, Any] = self._get_default_config()

    @abstractmethod
    def _get_default_config(self) -> Dict[str, Any]:
        """The default settings."""
