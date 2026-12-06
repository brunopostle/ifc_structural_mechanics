from typing import Any, Dict, List

from .base_config import BaseConfig


class AnalysisConfig(BaseConfig):
    """What analysis to run and how: its type, modes, gravity, joints, sections."""

    #: The analyses there are, by the name ``--analysis-type`` takes
    ANALYSIS_TYPES = {
        "linear_static": "Linear static structural analysis",
        "linear_buckling": "Linear buckling analysis",
        "modal": "Natural frequencies and mode shapes",
    }

    def _get_default_config(self) -> Dict[str, Any]:
        return {
            "analysis_type": "linear_static",
            "num_modes": 10,
            "gravity": False,
            "strict_connections": False,
            "open_sections": "equivalent",
            "solver": "spooles",
        }

    def get_analysis_type(self) -> str:
        """
        Get the configured analysis type.

        Returns:
            str: The current analysis type.
        """
        return self._config["analysis_type"]

    def get_gravity(self) -> bool:
        """Get whether gravity loading is enabled."""
        return self._config.get("gravity", False)

    def get_gravity_direction(self) -> List[float]:
        """The direction of gravity: down, global -z."""
        return [0.0, 0.0, -1.0]

    def set_analysis_type(self, analysis_type: str) -> None:
        """Set the analysis type.

        Args:
            analysis_type: Must be a key in ANALYSIS_TYPES.

        Raises:
            ValueError: If analysis_type is not supported.
        """
        if analysis_type not in self.ANALYSIS_TYPES:
            raise ValueError(
                f"Unsupported analysis type: {analysis_type}. "
                f"Supported types: {list(self.ANALYSIS_TYPES.keys())}"
            )
        self._config["analysis_type"] = analysis_type

    def get_num_modes(self) -> int:
        """Get how many modes a modal analysis asks the solver for."""
        return int(self._config["num_modes"])

    def set_num_modes(self, num_modes: int) -> None:
        """Set how many modes a modal analysis asks the solver for.

        Raises:
            ValueError: If ``num_modes`` is less than one.
        """
        if int(num_modes) < 1:
            raise ValueError(
                f"A modal analysis needs one mode or more, not {num_modes}"
            )
        self._config["num_modes"] = int(num_modes)

    def get_strict_connections(self) -> bool:
        """Get whether only the connections in the IFC file are analysed."""
        return self._config.get("strict_connections", False)

    def set_strict_connections(self, strict: bool) -> None:
        """Analyse only the connections in the IFC file, or also implied ones.

        By default a curve member lying in a surface member is tied to it
        along its length even when the file does not connect them there.
        """
        self._config["strict_connections"] = bool(strict)

    OPEN_SECTION_MODELS = ("equivalent", "user_element")

    def get_open_sections(self) -> str:
        """Get how sections other than solid rectangles are analysed."""
        return self._config.get("open_sections", "equivalent")

    def set_open_sections(self, model: str) -> None:
        """Choose how sections other than solid rectangles are analysed.

        Args:
            model (str): ``"equivalent"`` (the default) for a native beam
                element with a rectangle of the same axial, bending and shear
                stiffness; ``"user_element"`` for CalculiX's U1 element with
                the section's own properties. U1 has the section's own
                torsional stiffness, but stock CalculiX cannot mix it with any
                other beam or shell element, its partial end releases become
                full pins, and its reactions come out with the wrong sign.

        Raises:
            ValueError: If ``model`` is neither.
        """
        if model not in self.OPEN_SECTION_MODELS:
            raise ValueError(
                f"Invalid open section model: {model}. "
                f"Supported: {list(self.OPEN_SECTION_MODELS)}"
            )
        self._config["open_sections"] = model

    #: The equation solvers a step can name; "default" names none, and the
    #: CalculiX build's own default is used
    SOLVERS = ("spooles", "pardiso", "pastix", "default")

    def get_solver(self) -> str:
        """Get the equation solver the analysis steps name."""
        return self._config.get("solver", "spooles")

    def set_solver(self, solver: str) -> None:
        """Choose the equation solver the analysis steps name.

        Args:
            solver (str): ``"spooles"`` (the default), which the analysis is
                tested with; ``"pardiso"`` or ``"pastix"``, which only some
                CalculiX builds have; ``"default"`` to name none, so that the
                build's own default solves it. A build with PaStiX makes it
                the default, and the PaStiX of the Windows build of 2025-10-24
                took over half an hour on the second step of a model it solved
                in 16 s alone (ifc_structural_mechanics-g0h).

        Raises:
            ValueError: If ``solver`` is none of these.
        """
        if solver not in self.SOLVERS:
            raise ValueError(
                f"Invalid solver: {solver}. Supported: {list(self.SOLVERS)}"
            )
        self._config["solver"] = solver

    def set_gravity(self, gravity: bool) -> None:
        """Enable or disable gravity loading."""
        self._config["gravity"] = bool(gravity)
