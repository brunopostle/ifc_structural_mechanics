"""
Error handling utilities for the IFC structural analysis extension.

This module defines the custom exception classes used throughout the
structural analysis extension, one per stage of the pipeline.
"""

from typing import Any, Dict, Iterable, List, Optional, Tuple


class StructuralAnalysisError(Exception):
    """
    Base exception class for all errors in the structural analysis extension.

    This is the parent class for all custom exceptions in the structural
    analysis extension, allowing for more specific error handling.
    """

    def __init__(
        self,
        message: str,
        code: Optional[str] = None,
        ifc_guids: Iterable[str] = (),
        **kwargs,
    ):
        """
        Initialize a StructuralAnalysisError.

        Args:
            message (str): Error message.
            code (Optional[str]): Its code in ``utils.messages.KINDS``, such as
                ``E-SUP-002``, which users can look up in ``docs/messages.md``.
            ifc_guids (Iterable[str]): The IFC GlobalIds of the entities it is
                about, for a viewer to highlight; a wrapper passes them on.
            **kwargs: Additional context information to include in the error.
        """
        self.code = code
        self.ifc_guids = list(dict.fromkeys(g for g in ifc_guids if g and g != "?"))
        self.message = message
        self.context = kwargs
        super().__init__(message)

    def __str__(self) -> str:
        """
        Return a string representation of the error.

        Returns:
            str: Error message with context information.
        """
        code = f"[{self.code}] " if self.code else ""
        parts = [f"error: {code}{self.message}"]
        if self.context:
            context_str = ", ".join(f"{k}={v}" for k, v in self.context.items())
            parts.append(f"Context: {context_str}")
        return " | ".join(parts)


class ModelExtractionError(StructuralAnalysisError):
    """
    Error raised during model extraction from IFC.

    This exception is raised when there are issues extracting
    structural model information from IFC entities.

    Attributes:
        errors: The errors this one gathers, one for each entity that cannot be
            analysed (``E-IFC-012``, ``several_cannot_be_analysed()``); empty
            for an error about one thing.
    """

    def __init__(self, message: str, **kwargs):
        """Initialize as a ``StructuralAnalysisError``, gathering no errors."""
        super().__init__(message, **kwargs)
        self.errors: List["ModelExtractionError"] = []


def several_cannot_be_analysed(
    errors: List[ModelExtractionError], shown: int = 3
) -> ModelExtractionError:
    """The error to raise for the entities that cannot be analysed.

    One of them is raised as it is. Several make an ``E-IFC-012`` that lists
    them by their own code, the first one's message and the GlobalIds of the
    first few others for each, and holds them in ``errors``.

    Args:
        errors: At least one error, each about one entity.
        shown: How many GlobalIds of the others to name for each code.
    """
    # A load in two load groups is read, and refused, twice
    unique: Dict[Tuple[Optional[str], str], ModelExtractionError] = {}
    for error in errors:
        unique.setdefault((error.code, error.message), error)
    errors = list(unique.values())
    if len(errors) == 1:
        return errors[0]
    by_code: Dict[Optional[str], List[ModelExtractionError]] = {}
    for error in errors:
        by_code.setdefault(error.code, []).append(error)
    lines = []
    for code, group in by_code.items():
        line = f"[{code}] {group[0].message}"
        others = [e.ifc_guids[0] if e.ifc_guids else "?" for e in group[1:]]
        if others:
            line += (
                f" Also {len(others)} more: {', '.join(others[:shown])}"
                f"{', ...' if len(others) > shown else ''}."
            )
        lines.append(f"{len(group)} x {line}")
    combined = ModelExtractionError(
        f"{len(errors)} entities cannot be analysed, under "
        f"{len(by_code)} code(s):\n" + "\n".join(f"  {line}" for line in lines),
        code="E-IFC-012",
        ifc_guids=[guid for error in errors for guid in error.ifc_guids],
    )
    combined.errors = list(errors)
    return combined


class MeshingError(StructuralAnalysisError):
    """
    Error raised during meshing operations.

    This exception is raised when there are issues generating
    or processing finite element meshes.
    """


class AnalysisError(StructuralAnalysisError):
    """
    Error raised during structural analysis.

    This exception is raised when there are issues during
    the execution of the structural analysis.
    """

    def __init__(
        self,
        message: str,
        error_details: Optional[List[Dict[str, Any]]] = None,
        **kwargs,
    ):
        """
        Initialize an AnalysisError.

        Args:
            message (str): Error message.
            error_details (Optional[List[Dict[str, Any]]]): Detailed information about the error.
            **kwargs: ``code``, ``ifc_guids`` and context, as for
                ``StructuralAnalysisError``.
        """
        if error_details is not None:
            kwargs["error_details"] = error_details
        super().__init__(message, **kwargs)
        self.error_details = error_details or []


class ResultProcessingError(StructuralAnalysisError):
    """
    Error raised during result processing.

    This exception is raised when there are issues processing
    or converting analysis results.
    """


class WindLoadError(StructuralAnalysisError):
    """
    Error raised while making wind loads from a CFD run (``wind/``).

    This exception is raised when the CFD geometry, the CFD output or the
    load mapping cannot give a member its wind load.
    """


class ReportError(StructuralAnalysisError):
    """
    Error raised while building the report of an analysis (``report/``).

    This exception is raised when the results to report cannot be read, or
    the IFC file given to name the members is not the one analysed.
    """


class GtcxExportError(StructuralAnalysisError):
    """
    Error raised while writing a model as GTCX (``export/gtcx.py``).

    This exception is raised when the model has something that the export
    cannot write, so that nothing is left out of the file quietly.
    """
