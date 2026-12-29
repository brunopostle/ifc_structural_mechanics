"""``write_report()``: the report of an analysis, beside its results.

It reads ``results.json`` of an output directory and writes
``<output>/report/``: ``report.md``, its pictures in ``pictures/`` and its
long tables as CSV in ``tables/``. It never runs the analysis, so a report can
be built again from an output directory alone (``ifc-analysis report``).
"""

import csv
import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..utils.error_handling import ReportError
from ..utils.messages import warning
from . import pictures as report_pictures
from .structural import REACTION_KEYS, Results, member_envelope, report_text

logger = logging.getLogger(__name__)

REPORT = "report"
TABLES = "tables"

# The results.json major version the report reads
SCHEMA_MAJOR = "1"


@dataclass
class ReportBuild:
    """What ``write_report()`` wrote.

    Attributes:
        path: ``report.md``.
        pictures: The pictures drawn, relative to the report.
        tables: The CSV files written.
        warnings: Warnings about the report itself (``W-REP-...``).
    """

    path: Path
    pictures: List[str] = field(default_factory=list)
    tables: List[Path] = field(default_factory=list)
    warnings: List[Dict[str, Any]] = field(default_factory=list)


def read_results(output_dir: Path) -> Dict[str, Any]:
    """``results.json`` of an output directory, its version checked."""
    path = Path(output_dir) / "results.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ReportError(
            f"Cannot read {path}: {error}. A report is made from the results of "
            "a successful analysis.",
            code="E-REP-001",
        ) from error
    version = str(data.get("schema_version", ""))
    if version.split(".")[0] != SCHEMA_MAJOR:
        raise ReportError(
            f"{path} is of schema version {version or 'unknown'}; the report "
            f"reads version {SCHEMA_MAJOR}.x.",
            code="E-REP-001",
        )
    return data


def read_ifc(ifc_path: Path, data: Dict[str, Any]) -> Tuple[Dict[str, str], List[Any]]:
    """What the report takes from the IFC file analysed: each structural
    item's Name by GlobalId, and the ``Pset_Uncertainty`` of the items and
    loads analysed (``ifc/uncertainty.py``).

    Raises:
        ReportError: When the file is not the one the results are of.
    """
    from ..ifc.reading import open_ifc
    from ..ifc.uncertainty import stated_uncertainty

    ifc_path = Path(ifc_path)
    expected = ((data.get("run") or {}).get("input_file") or {}).get("sha256")
    digest = hashlib.sha256(ifc_path.read_bytes()).hexdigest()
    if expected and digest != expected:
        raise ReportError(
            f"{ifc_path} is not the file these results are of (its SHA-256 is "
            f"{digest}, the results' input file's {expected}). Give the file "
            "that was analysed, or none.",
            code="E-REP-002",
        )
    ifc = open_ifc(str(ifc_path))
    names = {}
    for entity in ifc.by_type("IfcStructuralItem"):
        if entity.Name:
            names[entity.GlobalId] = entity.Name
    load_groups = data.get("load_case_ifc_guids")
    uncertainty = stated_uncertainty(
        ifc,
        model_guid=(data.get("model") or {}).get("id"),
        load_group_guids=(
            None if load_groups is None else [g for g in load_groups.values() if g]
        ),
    )
    return names, uncertainty


def _write_csv(path: Path, headings: List[str], rows: List[List[Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headings)
        writer.writerows(rows)
    return path


def _basis(results: Results, entity: Dict[str, Any]) -> str:
    """The ``UncertaintyBasis`` the file gives an entity, ``not given`` for
    a ``Pset_Uncertainty`` without one; empty when it has none."""
    stated = results.uncertain.get(entity.get("ifc_guid") or entity.get("id"))
    if stated is None:
        return ""
    return stated.basis or "not given"


def _tables(report_dir: Path, results: Results) -> List[Path]:
    """Every support under every result, and every member's largest values,
    as CSV in the report's units."""
    written = []
    tables_dir = report_dir / TABLES
    if tables_dir.is_dir():
        for old in tables_dir.glob("*.csv"):
            old.unlink()
    if results.analysis_type != "linear_static":
        return written
    if results.supports:
        rows = []
        for s in results.supports:
            for name in results.result_names():
                values = results.support_result(s, name)
                rows.append(
                    [
                        results.label(s),
                        s.get("ifc_guid") or s.get("id"),
                        _basis(results, s),
                        name,
                    ]
                    + [
                        "" if values.get(k) is None else values[k] / 1000.0
                        for k in REACTION_KEYS
                    ]
                )
        written.append(
            _write_csv(
                tables_dir / "support_reactions.csv",
                [
                    "Support",
                    "GlobalId",
                    "Uncertainty",
                    "Result",
                    "Fx (kN)",
                    "Fy (kN)",
                    "Fz (kN)",
                    "Mx (kNm)",
                    "My (kNm)",
                    "Mz (kNm)",
                ],
                rows,
            )
        )
    if results.members:
        from .structural import MEMBER_QUANTITIES

        rows = []
        for m in results.members:
            e = member_envelope(results, m)
            rows.append(
                [
                    results.label(m),
                    m.get("ifc_guid") or m.get("id"),
                    _basis(results, m),
                    m.get("type"),
                    m.get("status", ""),
                ]
                + ["" if e[h] is None else e[h] for h, *_ in MEMBER_QUANTITIES]
            )
        written.append(
            _write_csv(
                tables_dir / "members.csv",
                ["Member", "GlobalId", "Uncertainty", "Type", "Status"]
                + [f"{h} ({u})" for h, u, *_ in MEMBER_QUANTITIES],
                rows,
            )
        )
    return written


def write_report(
    output_dir,
    ifc_path: Optional[Path] = None,
    report_dir: Optional[Path] = None,
    draw_pictures: bool = True,
    progress=logger.info,
) -> ReportBuild:
    """Write the report of an analysis from its output directory.

    A picture that cannot be drawn is a warning (``W-REP-001``), which the
    report states where the pictures would be, not an error: the analysis is
    done.

    Args:
        output_dir: The analysis's output directory, with ``results.json``.
        ifc_path: The IFC file analysed, to name the members and supports
            and list what it marks uncertain (``Pset_Uncertainty``);
            GlobalIds without it, and the report says it was not read.
        report_dir: Where to write; ``<output_dir>/report`` by default. The
            report, pictures and tables of an earlier build there are
            replaced.
        draw_pictures: False to build without pictures (the report says so).
        progress: Told what is being done.

    Returns:
        What was written.

    Raises:
        ReportError: ``E-REP-001`` when there are no results to read,
            ``E-REP-002`` when *ifc_path* is not the file analysed.
    """
    output_dir = Path(output_dir)
    data = read_results(output_dir)
    if ifc_path is not None:
        names, uncertainty = read_ifc(ifc_path, data)
        results = Results(data, names, uncertainty)
    else:
        results = Results(data)
    report_dir = Path(report_dir) if report_dir is not None else output_dir / REPORT
    report_dir.mkdir(parents=True, exist_ok=True)
    build = ReportBuild(path=report_dir / "report.md")
    if draw_pictures:
        drawn, why = report_pictures.draw(output_dir, report_dir, results, progress)
    else:
        drawn, why = [], "the report was built without them (--no-pictures)"
    text = report_pictures.missing(drawn, why)
    if text is not None:
        build.warnings.append(warning("W-REP-001", text))
    build.pictures = [p.path for p in drawn]
    build.tables = _tables(report_dir, results)
    build.path.write_text(report_text(results, drawn, why))
    return build
