"""The report of a structural analysis: Markdown, pictures and CSV tables.

``write_report()`` builds ``<output>/report/report.md`` from the
``results.json`` of an output directory; ``ifc-analysis analyze`` writes it
after each analysis and ``ifc-analysis report`` again from an output
directory. ``markdown`` has what the reports of ``ifc-analysis wind`` share.
"""

from .build import ReportBuild, write_report

__all__ = ["ReportBuild", "write_report"]
