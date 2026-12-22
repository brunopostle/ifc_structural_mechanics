"""Wind loads from CFD for IFC structural analysis models.

``geometry`` writes the analysis model's surfaces as CFD geometry, one surface;
``mapping`` shares the CFD pressures out among the members and writes them as a
wind load case in the IFC file. The CFD itself is OpenFOAM, installed apart (the ``wind``
extra installs PyVista to read its output). See ``docs/design/wind.md``.
"""
