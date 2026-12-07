"""Opening an IFC file, and refusing one the reader had to leave parts of.

IfcOpenShell reads past what it cannot parse. An entity its declared schema
does not have (balrobs' ``IFCCONNECTIONCURVEECCENTRICITY`` in an IFC4 file,
2026-12-07) is left out, every reference to it becomes ``$``, and the only
trace is a line in IfcOpenShell's own log. Analysed, such a file is another
structure than the one written: his eccentric connection was computed as a
centric one. So the log is read after every open and an error in it stops the
analysis (``E-IFC-010``).
"""

import re
from typing import List

import ifcopenshell

from ..utils.error_handling import ModelExtractionError

# "[error] [2026-12-07 20:21:46] Entity with name ... at offset 306"
_LOG_LINE = re.compile(r"^\[(\w+)\]\s*(?:\[[^\]]*\]\s*)?(.*)$")

# How many of the reader's errors a message lists
_LISTED = 5


def open_ifc(path: str) -> ifcopenshell.file:
    """Open an IFC file, refusing it if the reader left anything out.

    Args:
        path: The file.

    Returns:
        The file as IfcOpenShell reads it.

    Raises:
        ModelExtractionError: ``E-IFC-010`` if IfcOpenShell logged errors
            while reading it.
        Whatever ``ifcopenshell.open()`` raises for a file it cannot read
            at all.
    """
    # The log is IfcOpenShell's for the whole process: reading it empties it,
    # so what an earlier read left is not taken for this one's
    ifcopenshell.get_log()
    ifc = ifcopenshell.open(path)
    errors = reader_errors(ifcopenshell.get_log())
    if errors:
        listed = "; ".join(errors[:_LISTED])
        more = f" (and {len(errors) - _LISTED} more)" if len(errors) > _LISTED else ""
        raise ModelExtractionError(
            f"{path} cannot be analysed as written: the IFC reader left out "
            f"what its declared schema ({ifc.schema}) does not allow, and "
            f"references to it are empty: {listed}{more}. Correct the file.",
            code="E-IFC-010",
        )
    return ifc


def reader_errors(log: str) -> List[str]:
    """The errors in IfcOpenShell's log, without their level and time."""
    found = []
    for line in log.splitlines():
        match = _LOG_LINE.match(line.strip())
        if match and match.group(1).lower() == "error":
            found.append(match.group(2))
    return found
