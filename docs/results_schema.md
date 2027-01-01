# results.json

`analyze_ifc()` (and `ifc-analysis analyze`) writes `results.json` beside the
solver's files: the results of the analysis keyed to the IFC GlobalIds of the
members, supports and load groups they belong to. It is the contract with
other tools, such as a viewer that draws results over the model or a
calculation report. This page describes schema **1.42**.

It is read together with the IFC file it was made from, which
`run.input_file` names and pins with its SHA-256: check that before going
by its GlobalIds. What the file itself says plainly (names, descriptions,
representations, profile names, classifications, property sets) is left to
it. What the analysis decided or worked out from it is here, in SI units and
global axes, because a reader of the IFC would have to do it all again to
have it and might not come to the same answer: positions after placements
and units (`position_m`), section axes, what a support holds, the
approximations made. A report or a viewer takes labels and drawings from the
IFC and every number from here.

`results.json` is written by `ResultsExporter`
(`src/ifc_structural_mechanics/export/results_exporter.py`) and
`analyze_ifc()`, which adds `run` and `warnings`. An example, `beam_01.ifc`
with its load case and two combinations, is in
[`examples/beam_01_results.json`](examples/beam_01_results.json). It is made
with

```sh
ifc-analysis analyze examples/analysis-models/ifcFiles/beam_01.ifc \
    --output /tmp/beam_01 --mesh-size 0.5
cp /tmp/beam_01/results.json docs/examples/beam_01_results.json
```

## JSON Schema

The same, for a program to check a file against, is a JSON Schema
(draft 2020-12) in the package:
`src/ifc_structural_mechanics/export/results_schema.json`, which
`ifc_structural_mechanics.export.results_schema()` returns as a dict.

```python
import json, jsonschema
from ifc_structural_mechanics.export import results_schema

jsonschema.validate(json.load(open("results.json")), results_schema())
```

It describes exactly the version of the library it comes with, and a key it
does not know is an error: check a file with the schema of its own
`schema_version`. Every `results.json` the test suite writes is validated
against it, so it cannot fall behind what is written. The prose here says
what the values mean, which the schema does not.

## Versions

`schema_version` is `"<major>.<minor>"`, compared as two numbers (1.10 comes
after 1.9).

- A **minor** version adds keys, or values to a list of choices (`moments`
  gained `springs` in 1.9). A reader written for 1.x reads any later 1.y if it
  ignores keys it does not know and treats an unknown choice as it would a
  missing value.
- A **major** version removes or renames a key, or changes what a value
  means or its unit. None so far: 1.7 is the nearest, see below.

Keys are often absent rather than zero or `null` where a value cannot be
had (the moments of a support whose `moments` is `not_computed`, for
instance). Absent means unknown; never read it as zero.

### Changelog

| Version | Date | Change |
| --- | --- | --- |
| 1.0 | 2026-04-12 | Members with their largest displacement and von Mises stress per load case and their envelope, `global_displacements`, `global_reactions`. Added later under 1.0 without a bump (2026-10-10/11): `section_forces`, `section_force_diagrams`, `section_axes`, `max_normal_stress_Pa`, `utilisation_ratio`, `section_model`, `max_relative_displacement_m`. |
| 1.1 | 2026-10-11 | `supports[]` with the reaction at each support; `applied_load_N` and `imbalance_N` in `global_reactions`. |
| 1.2 | 2026-10-12 | `load_combinations` and the `by_load_combination` results beside each `by_load_case`. |
| 1.3 | 2026-10-12 | Skew supports: `axes`, `restrained_in_axes`, `by_load_case_in_axes`. |
| 1.4 | 2026-10-12 | `analysis_type`, and `buckling` with the buckling factors. |
| 1.5 | 2026-10-13 | `tied_to_surface_members`. |
| 1.6 | 2026-10-13 | Support moments from the solver's forces on the expanded nodes (`moments: "solver"`). |
| 1.7 | 2026-10-14 | The moments of `global_reactions` are those of the supports about the origin; before 1.7 they were always zero. `applied_moment_Nm`, `moment_imbalance_Nm`. |
| 1.8 | 2026-10-14 | `forces` on `global_reactions` entries (`solver` or `supports`). |
| 1.9 | 2026-10-18 | Elastic supports (`springs`, `moments: "springs"`) and surface supports (`type: "surface"`). |
| 1.10 | 2026-10-18 | `run` (how the results were made), `warnings`, `limits`. |
| 1.11 | 2026-10-18 | `prescribed_displacements` on supports the file moves. |
| 1.12 | 2026-10-18 | Modal analysis: `analysis_type` `"modal"`, `modal` with the frequencies, participation factors and effective masses; `frequency` and `mass` in `units`; `num_modes` in `run.settings`. |
| 1.13 | 2026-10-18 | `deflected_shapes` of curve members; their `mode_shapes` in a buckling or modal analysis. For an export as IFC structural results: `connections` with the movement of each point connection, `load_case_ifc_guids`, `ifc_result_group`. Surface members' `surface_mesh`, `surface_axes`, `surface_fields` and `surface_mode_shapes`. Lists of numbers are written on one line. |
| 1.14 | 2026-11-11 | An angle's `section_axes` are its principal axes, and its section forces and `max_normal_stress_Pa` are about them; they were along its legs, about which it was analysed. No key changes. |
| 1.15 | 2026-11-11 | `max_distortion_m` of members, per load case, per combination and in their envelopes: how much a member changes shape, without the rigid motion that fits it best. `max_relative_displacement_m` is unchanged, but is described as it always was: it leaves out a translation of the member as a whole, not a turn. |
| 1.16 | 2026-11-27 | `local_mesh_sizes_m` in `run.settings`: the finer element sizes asked for at members and connections (`--mesh-size-at`). |
| 1.17 | 2026-11-27 | A buckling analysis finds the factors of each load combination (or each load case when there is none), not of every load at once: `buckling.load_sets`, and `buckling_combinations` and `buckling_load_cases` in `run.settings` (`--combination`, `--case`). `reference_load_case` and `modes` are those of the governing set; `load_cases` names one set of results per set of loads, which may be a combination's, with its GlobalId in `load_case_ifc_guids`. |
| 1.18 | 2026-11-30 | A load case's own `Coefficient` multiplies its loads, self-weight, support displacements and temperatures, in every analysis: its results are those of the factored loads, and a combination's factors multiply them. `load_case_coefficients` lists those other than 1. Before 1.18 it was read only for groups inside a combination. |
| 1.19 | 2026-11-30 | `analysis_model` in `run.settings`: the analysis model asked for (`--model`), by GlobalId or Name; `model` is the one analysed. A file with several models needs one chosen, and only its load cases and combinations are in the results. |
| 1.20 | 2026-11-30 | `lateral_torsional_buckling` in the results of a doubly symmetric I member per load case and combination of a static analysis: its elastic critical moment by formula, its `C1` and `factor`, the critical moment over its largest strong-axis moment (`W-SEC-007`). |
| 1.21 | 2026-12-03 | `load_conversion` in the `global_reactions` entry of each load case: its loads as given to the solver against the file's own, worked out apart, self-weight left out of both (`W-LOD-014`). |
| 1.22 | 2026-12-03 | `self_weight_conversion` in the `global_reactions` entry of each load case with self-weight: the weight of the elements given to the solver, read back from its input file, against that of the file's members (`W-LOD-015`). |
| 1.23 | 2026-12-04 | `mesh_from_file` in `run.settings`: which of `mesh_size_m`, `element_order` and `local_mesh_sizes_m` the analysis model gave in its property set `BBIM_Meshing`, not the command line. `mesh_size_m`, `element_order` and `local_mesh_sizes_m` are those used, wherever they came from. |
| 1.24 | 2026-12-04 | A surface member's local `z`, and so the `z` of its `surface_axes` and which side of it `surface_fields` call top, is the normal of its face's plane (IFC's local z of an `IfcStructuralItem`), whatever the face's `SameSense`; so is a surface connection's. Before 1.24 a face whose `SameSense` was false turned them over, and with them the direction of a temperature difference through it. No key changes. |
| 1.25 | 2026-12-04 | `mass_conversion` in `modal`: the mass given to the solver, read back from its input file, against that of the file's members (`W-LOD-016`). |
| 1.26 | 2026-12-06 | `load_conversion` and `self_weight_conversion` in the `global_reactions` entry of each load combination too, with its `factors` and `ifc_factors`: the factors its results are added up with against those read again from the file another way (`W-LOD-017`). |
| 1.28 | 2026-12-09 | `load_masses` in `modal`, and `mass_source` `materials and loads`, when load cases are taken as mass (`--mass-from`, `mass_from` in `run.settings`): each case's factor, the mass it gave and on how many nodes, and what of it is not weight (`left_out`, `W-LOD-018`). |
| 1.27 | 2026-12-06 | `solver` in `run.settings`: the equation solver the analysis steps named (`--solver`), `spooles` unless another was asked for; `default` named none, and the CalculiX build's own solved them. Before 1.27 the steps named none. |
| 1.29 | 2026-12-20 | `purpose` on each entry of `load_combinations`, the file's `Purpose` of the combination (null when it has none). Members' `combination_governing`, the combination each value of `combination_envelope` is from, and `purpose_envelopes` and `purpose_governing`, the same over the combinations of each Purpose. |
| 1.30 | 2026-12-20 | `location_envelopes` of members and supports: the largest and smallest value over the combinations, and over those of each Purpose, at each station of a curve member's diagrams and deflected shapes, at each point of a surface member's mesh and for each reaction, with the index in `load_combinations` of the combination each is from. |
| 1.32 | 2026-12-26 | `second_order[].imperfections.buckling_mode`: the buckling mode whose shape moved the nodes of a second-order run (`BBIM_SecondOrder` `BucklingMode`, `BucklingAmplitude`), with its factor, the amplitude and the buckling run's input file. |
| 1.33 | 2026-12-26 | A second-order run's `global_reactions` entry has `moment_imbalance_Nm` again, and its `applied_moment_Nm` is the moment of the loads where the run leaves them (imperfections and displacements), not where the file puts them. |
| 1.34 | 2026-12-26 | A second-order run takes support displacements and temperature loads; its `global_reactions` moments (`mx_Nm`, `my_Nm`, `mz_Nm`) are about where the supports the file moves have moved to, and `moment_imbalance_Nm` counts them. |
| 1.35 | 2026-12-26 | A second-order run's section forces are taken across each member's deformed axis, in section axes turned with it: its moments no longer jump between elements, and its shear and axial force are across and along the deformed member. |
| 1.36 | 2026-12-26 | A second-order run's support moments are taken about where its imperfections moved the support nodes, and its `global_reactions` moments count the supports they move (a support held out of a swayed frame's plane took P times its sway, ISM #4). `deflected_shapes_by_combination` and `surface_fields_by_combination` on members: those of each combination analysed to second order, from its own run. |
| 1.37 | 2026-12-27 | A second-order run's section forces are taken across each deformed cross-section, the plane its nodes moved to, not across the tangent of the deformed centre line, which leans from it by the shear strain: the shear at the fixed foot of a swayed column is its horizontal reaction plus N times the lean, where it read 1 to 2% more. |
| 1.39 | 2026-12-29 | `slack_members`: the `TENSION_MEMBER` and `COMPRESSION_MEMBER` that go slack under each load combination, or load case of a file without combinations, and how slack. `analysis` `slack_members` on such an entry of `load_combinations`: its results are not the sum of its load cases', and it has `deflected_shapes_by_combination` and `surface_fields_by_combination` of its own. Such results were refused before (`E-RES-009`). `ifc_result_group.is_linear` is false when load cases have slack members. |
| 1.40 | 2026-12-29 | `section_model` `membrane`: a `MEMBRANE_ELEMENT` surface member, refused before (`E-IFC-007`). |
| 1.41 | 2026-12-30 | `response_spectrum`: the load cases that are an earthquake given as a response spectrum (`BBIM_ResponseSpectrum`), their modes, base reactions and displacements; `by_response_spectrum` on members and supports, their results under each. A load combination with one has two entries in `load_combinations`, `<name> +E` and `<name> -E`, with `analysis` `response_spectrum` and `earthquake` `+` or `-`. |
| 1.42 | 2027-01-01 | `response_spectrum.residual_mass_input_file`. `response_spectrum.input_file` is the modal run, whose result file has each mode's results on the scale of its shape: there is no static run with a step per mode any more. |
| 1.38 | 2026-12-27 | `num_modes` in `run.settings` of a buckling analysis: how many buckling factors each set of loads was asked for (`--modes`, 10 unless asked). Before 1.38 a buckling analysis always asked for 10 and `--modes` did nothing. |
| 1.31 | 2026-12-26 | `second_order`: each load combination analysed to second order (`BBIM_SecondOrder`), with its imperfections, its input file and whether it converged (`W-SLV-004`); its results, under its name where they always are, are those of its own nonlinear run, not the sum of its load cases'. `analysis` `second_order` on such an entry of `load_combinations`. |

## Outline

```json
{
  "schema_version": "1.42",
  "units": {"length": "m", "force": "N", "moment": "N*m",
            "stress": "Pa", "displacement": "m",
            "frequency": "Hz", "mass": "kg"},
  "model": {"id": "...", "name": "..."},
  "run": {
    "created": "2026-10-18T10:28:58+00:00",
    "library": {"name": "ifc_structural_mechanics", "version": "0.1.0"},
    "solver": {"name": "CalculiX", "version": "2.23"},
    "input_file": {"name": "portal_01.ifc", "sha256": "8e9b..."},
    "settings": {"analysis_type": "linear_static", "mesh_size_m": 0.5,
                 "element_order": 2, "strict_connections": false,
                 "open_sections": "equivalent", "gravity": false,
                 "solver": "spooles"}
  },
  "analysis_type": "linear_static" | "linear_buckling" | "modal",
  "limits": {},
  "load_cases": ["Dead", "Live"],
  "load_combinations": [
    {"name": "ULS", "ifc_guid": "...", "factors": {"Dead": 1.35, "Live": 1.5},
     "purpose": "ULS"}
  ],
  "members": [
    {
      "ifc_guid": "...",
      "id": "...",
      "type": "curve" | "surface",
      "status": "ok" | "warning" | "fail",
      "section_model": "equivalent_rectangle",
      "tied_to_surface_members": ["..."],
      "envelope": {
        "max_displacement_m": 0.001,
        "max_relative_displacement_m": 0.0008,
        "max_distortion_m": 0.0008,
        "max_von_mises_Pa": 1.5e6,
        "max_normal_stress_Pa": 1.4e6,
        "utilisation_ratio": 0.006,
        "section_forces": {"max_N_N": 0.0, "max_T_Nm": 0.0,
                           "max_Mf1_Nm": 1.0e4, "max_Mf2_Nm": 0.0,
                           "max_Vf1_N": 1.0e4, "max_Vf2_N": 0.0}
      },
      "by_load_case": {
        "Dead": {"max_displacement_m": 0.001, "max_von_mises_Pa": 1.5e6,
                 "max_normal_stress_Pa": 1.4e6, "section_forces": {...}}
      },
      "section_axes": {"x": [1.0, 0.0, 0.0], "1": [0.0, 0.0, 1.0],
                       "2": [0.0, -1.0, 0.0]},
      "section_force_diagrams": {"Dead": {"distance_m": [...], "N_N": [...],
                                          ...}},
      "deflected_shapes": {"Dead": {"distance_m": [...], "ux_m": [...],
                                    "uy_m": [...], "uz_m": [...],
                                    "rx_rad": [...], "ry_rad": [...],
                                    "rz_rad": [...]}}
    }
  ],
  "global_displacements": {
    "envelope": {"max_displacement_m": 0.001, "max_tx_m": 0.0, ...},
    "by_load_case": {"Dead": {...}}
  },
  "global_reactions": {
    "by_load_case": {"Dead": {"fx_N": 0.0, "fy_N": 0.0, "fz_N": 5000.0,
                              "mx_Nm": 0.0, "my_Nm": -1.25e4, "mz_Nm": 0.0,
                              "resultant_N": 5000.0,
                              "forces": "solver" | "supports",
                              "applied_load_N": [0.0, 0.0, -5000.0],
                              "imbalance_N": 0.0,
                              "applied_moment_Nm": [0.0, 1.25e4, 0.0],
                              "moment_imbalance_Nm": 0.0}},
    "total": {...}
  },
  "supports": [
    {
      "ifc_guid": "...",
      "id": "...",
      "type": "point" | "line" | "surface",
      "position_m": [0.0, 0.0, 0.0],
      "restrained": ["tx", "ty", "tz", "ry"],
      "springs": [{"kind": "translation" | "rotation",
                   "direction": [0.0, 0.0, 1.0], "stiffness": 1.0e7,
                   "unit": "N/m/m2"}],
      "forces": "solver" | "member_end_forces" | "unreliable",
      "moments": "solver" | "member_end_forces" | "none_restrained"
                 | "springs" | "not_computed",
      "by_load_case": {
        "Dead": {"fx_N": 0.0, "fy_N": 0.0, "fz_N": 5000.0,
                 "mx_Nm": 0.0, "my_Nm": -1.0e4, "mz_Nm": 0.0,
                 "resultant_N": 5000.0}
      },
      "axes": {"x": [...], "y": [...], "z": [...]},
      "by_load_case_in_axes": {"Dead": {"fx_N": ..., ..., "mz_Nm": ...}},
      "prescribed_displacements": {
        "by_load_case": {"Settlement": {"translation_m": [0.0, 0.0, -0.01],
                                        "rotation_rad": [0.0, 0.0, 0.0]}},
        "by_load_combination": {...}
      }
    }
  ],
  "connections": [
    {"ifc_guid": "...", "id": "...", "position_m": [0.0, 0.0, 3.0],
     "by_load_case": {"Dead": {"translation_m": [0.0, 0.0, -0.001],
                               "rotation_rad": [0.0, 0.0002, 0.0]}},
     "by_load_combination": {...}}
  ],
  "load_case_ifc_guids": {"Dead": "...", "Gravity": null},
  "load_case_coefficients": {"Live": 1.5},
  "ifc_result_group": {"theory_type": "FIRST_ORDER_THEORY", "is_linear": true},
  "warnings": [
    {"code": "W-SEC-002", "title": "Sections analysed as equivalent rectangles",
     "message": "3 member(s) whose section is not a solid rectangle ...",
     "severity": "warning", "entity_type": null, "ccx_id": null,
     "domain_id": null, "ifc_guids": ["..."]}
  ]
}
```

Units are SI throughout, as `units` says. Directions are global unless a key
says otherwise (`_in_axes`, the section force diagrams).

## How the results were made: `run`

(schema 1.10)

- `created`: when the file was written, UTC, ISO 8601.
- `library`: this library's name and version.
- `solver`: CalculiX and its version as it printed it; the version is
  `null` if it did not print one. Version 2.21 and earlier get some reactions wrong (see `forces`).
- `input_file`: the name of the IFC file analysed and the SHA-256 of its
  bytes. A viewer can compare it with the file it has open to know whether
  the results are stale.
- `settings`: the options of the analysis that change its results:
  `analysis_type`, `mesh_size_m` (the default element size),
  `element_order` (2: B32R beams and S6 shells; 1: B31 and S3),
  `strict_connections` (true: only the connections of the file, no beams
  tied to the slabs they lie in), `open_sections` (`equivalent` or
  `user_element`), `gravity` (a `Gravity` load case of self-weight was
  added) and `solver` (the equation solver the steps named: `spooles`,
  `pardiso` or `pastix`, or `default`, none, for the CalculiX build's own;
  schema 1.27); in a modal analysis, `num_modes`, how many modes were asked for
  (schema 1.12; in a buckling analysis too since 1.38, how many for each set of
  loads, 10 unless asked: before it was always 10 and not recorded), and `mass_from`, only when some were asked for, the load cases
  taken as mass with their factors (`--mass-from`; schema 1.28); `local_mesh_sizes_m`, only when some were asked for, the
  finer element size at each member or connection by its GlobalId
  (`--mesh-size-at`; schema 1.16); in a buckling analysis of some of the
  load combinations or load cases, `buckling_combinations` and
  `buckling_load_cases`, their names as asked for (`--combination`,
  `--case`; schema 1.17); `analysis_model`, only when one was asked for,
  its GlobalId or Name as given (`--model`; schema 1.19): `model` has the
  GlobalId and name of the one analysed; `mesh_from_file`, only when the
  analysis model gave some of the meshing settings in its property set
  `BBIM_Meshing` and the command line did not, those settings (schema 1.23):
  `mesh_size_m`, `element_order` and `local_mesh_sizes_m` above are always
  those used, and include these.

## Warnings: `warnings`

(schema 1.10)

Every warning of the analysis, the same list as `analyze_ifc()` returns in
`result["warnings"]`: each approximation the analysis made that the user did
not ask for, and each result it has reason to doubt. A report has to state
them. Each has a `code` (`W-<stage>-<nnn>`, explained in
[messages.md](messages.md)), a `title`, a `message` about this model and
`ifc_guids`, the GlobalIds of the entities it is about, by which a viewer can
mark them; a warning about the model as a whole has none. `severity` is
always `warning`; `entity_type`, `domain_id` and `ccx_id` are mostly `null`.

An analysis that fails writes no `results.json`; its errors are in
`result["errors"]`.

## Pass or fail: `status` and `limits`

(`limits` schema 1.10)

A member's `status` is `fail` when a value in its `envelope` or
`combination_envelope` is over the limit of the same key in `limits`, and
`ok` otherwise. `limits` is what was given to `ResultsExporter`, for example
`{"max_von_mises_Pa": 250e6, "max_displacement_m": 0.02}`. `analyze_ifc()`
gives none, so `limits` is `{}` and every member is `ok`: `status` says
nothing about the member's design then. `warning` is a value the schema
allows and the library does not give at present.

## Analysis type, buckling and modes

`analysis_type` (schema 1.4) says what was run. A buckling analysis finds
the buckling factors of sets of loads, each by itself (schema 1.17): each
load combination of the file, its load cases times their factors and the
self-weight they include with them; each load case when the file has no
combination, and `Gravity` for `--gravity`; every load at once, `Reference
loads`, when it has no load case. `--combination` and `--case` choose some
of them. Load cases that are alternatives (wind or snow) mean nothing
together, which is why every load at once, as before 1.17, is no answer.
Each set has a set of results under its loads, named in `load_cases` by the
name of its combination or load case: the displacements a static analysis
of it gives. It has no reactions or stresses. `buckling` is then present:

```json
"buckling": {"reference_load_case": "ULS snow",
             "modes": [{"mode": 1, "factor": 12.3}, ...],
             "load_sets": [
               {"name": "ULS snow", "kind": "load_combination",
                "ifc_guid": "...", "factors": {"Dead": 1.35, "Snow": 1.5},
                "modes": [{"mode": 1, "factor": 12.3}, ...],
                "governing": true},
               {"name": "ULS wind", "kind": "load_combination", ...}]}
```

Each `factor` is what the set's loads have to be multiplied by for the
model to buckle in that mode, lowest mode first; ten modes are found for
each set. `kind` is `load_combination`, `load_case` or `all_loads`;
`ifc_guid` is that of the combination or load case, `null` for one the
analysis made itself; `factors` is a combination's, by load case. The
governing set is the one whose least positive factor is least: the one
that buckles first. A negative factor is a buckling with the loads
reversed, which is not what a combination stands for, and a set with no
positive factor among its modes draws `W-RES-006`. `reference_load_case`
and `modes` are those of the governing set (before 1.17, of the one set).
Files made before 2027-01-01 may lack the lowest factors when the loads are
over twice the critical ones, and have only higher modes: run those again.

The shape of each mode of the governing set along each curve member is in
its `mode_shapes` (schema 1.13), as a deflected shape is, by the name
`Mode <n>`; those of the other sets are only in the solver's result file.
Each mode is scaled so that its largest translation along any member is
one: a shape, not displacements. (The solver's own scale means nothing; it
was 5.6e-4 for the first mode of a column and 2.3e-5 for its tenth.)

A modal analysis (schema 1.12) finds the natural frequencies of the model as
it stands on its supports. It applies no load, so `load_cases` is empty,
`members` have no results but their `mode_shapes`, `global_displacements` and
`global_reactions` are empty and `supports` is empty. `modal` is then present:

```json
"modal": {
  "mass_source": "materials",
  "modes": [
    {"mode": 1, "frequency_Hz": 18.54, "period_s": 0.0539,
     "angular_frequency_rad_s": 116.5, "eigenvalue": 13571.3,
     "mechanism": false,
     "participation_factors": {"x": 0.0, "y": -1.072, "z": 0.0,
                               "rx": 0.0, "ry": 0.0, "rz": -2.337},
     "effective_mass_kg": {"x": 0.0, "y": 1.149, "z": 0.0},
     "effective_mass_moment_kgm2": {"rx": 0.0, "ry": 0.0, "rz": 5.460}},
    ...
  ],
  "total_effective_mass_kg": {"x": 1.839, "y": 1.843, "z": 1.853},
  "total_effective_mass_moment_kgm2": {"rx": 0.031, "ry": 5.641, "rz": 5.622},
  "mass_fraction": {"x": 0.0, "y": 0.886, "z": 0.815,
                    "rx": 0.826, "ry": 0.996, "rz": 0.999},
  "mass_conversion": {"ifc_mass_kg": 1.872, "written_mass_kg": 1.872,
                      "difference_kg": 0.0, "within_tolerance": true}
}
```

- `mass_source`: where the mass comes from. `materials`: the density of
  each member's material (`Pset_MaterialCommon.MassDensity`) over its section
  and thickness, with the rotary inertia of the section. A load that stands
  for mass (finishes, partitions, a share of the imposed load) is not
  counted, since nothing in IFC says which loads are mass; warning `W-LOD-011`
  says when the file has load cases. `materials and loads` when some load
  cases were named as mass as well (`--mass-from NAME:FACTOR`, schema 1.28).
- `load_masses` (schema 1.28), only then: each load case taken as mass, its
  `factor`, the mass it gave (`mass_kg`: each node's force along gravity,
  divided by g = 9.81, times the case's Coefficient and the factor, a point
  mass on the node) and on how many `nodes`. `left_out` is what of the case
  is not weight and so not mass (`W-LOD-018`): `upward_N`, `sideways_N` and
  `moment_Nm`, the sizes at each node added up, and `self_weight` when the
  case includes the members' weight, which is their mass already. The point
  masses are not in `mass_conversion`, which is the members'.
- `modes`: lowest frequency first. `eigenvalue` is the square of the angular
  frequency. `mechanism` is true for a mode with a negative eigenvalue or a
  frequency below 0.01 Hz: something the model does not resist, which
  warning `W-CHK-003` reports. Its `period_s` is `null` and its other values
  mean nothing.
- `participation_factors` and `effective_mass_kg` are along the global axes;
  the rotations (`rx`...) are about the global axes through the origin, so
  their effective masses are moments of inertia (kg·m²) about it.
- `total_effective_mass_kg` is the mass of every node free to move in that
  direction (the solver's), less what stands on rigid supports.
  `mass_fraction` is what the modes found add up to over it; a design code
  usually asks for 0.9 in each direction that matters. Analyse with more
  modes (`--modes`) to reach it.
- `mass_conversion` (schema 1.25) is the mass given to the solver against the
  file's, as `self_weight_conversion` is for self-weight: `ifc_mass_kg` is the
  file's members' (length times section area, or face less openings times
  thickness, times density), `written_mass_kg` that of every element as the
  input file gives them (`analysis/input_mass.py`), the whole structure's,
  supported nodes included. `within_tolerance` is false past 1/1000 of it,
  with `W-LOD-016`, which also names any member whose own mass is off by that
  much (those that overlap another, `W-MSH-001`, only when the total is off).
  It is absent for a model some of whose members or elements cannot be
  weighed.

The shape of each mode along each curve member is in its `mode_shapes`
(schema 1.13), as for buckling, but as the solver scales it: so that its
generalised mass is one. They are not displacements either.
`ifc-analysis plot <output directory> --mode <n>` draws one.

## Load cases and combinations

`load_combinations` (schema 1.2) lists the load combinations of the file,
each with the factor of every load case in it. A combination's results are
those of its load cases, each multiplied by its factor and added: the solver
runs the load cases only, and the analysis has to be linear static. What is
added is what is linear in the load (displacement vectors, stress components,
section forces at each cross-section, forces at support nodes); magnitudes,
von Mises stress, the largest values along a member and its section force
diagram are then worked out from the sums, exactly as for a load case. They
are found beside each `by_load_case`, under the combination's name:

- `members[]`: `by_load_combination`, `combination_envelope` (the
  largest of each value over the combinations; `envelope` remains that of
  the load cases) and `section_force_diagrams_by_combination`. `status`
  fails if either envelope is over a limit. `combination_governing`
  (schema 1.29) names the combination each value of `combination_envelope`
  is from, the first in the list where two give the same value.
- `members[]`: `purpose_envelopes` and `purpose_governing` (schema 1.29):
  the same envelope and governing combinations over the combinations of each
  `purpose`, by its text. The `Purpose` of an `IfcStructuralLoadGroup` is
  free text, which IFC suggests be 'SLS', 'ULS' or 'ALS'; combinations are
  grouped by it exactly as written ('ULS' and 'uls' are two), and those with
  none are in `combination_envelope` only. A purpose's envelope is a part of
  `combination_envelope`, so `status` stays that of the whole: `limits`
  apply to every combination alike.
- `global_displacements` and `global_reactions`: `by_load_combination`.
- `supports[]`: `by_load_combination` and, where the support has axes of
  its own, `by_load_combination_in_axes`.
- `members[]` and `supports[]`: `location_envelopes` (schema 1.30), see
  below.

A load combination with the property set `BBIM_SecondOrder` (`Enabled`
true) is analysed to second order (schema 1.31): by itself, as one
geometrically nonlinear CalculiX run of its load cases times their factors,
on the geometry moved by its imperfections
(`docs/design/known_limitations.md`). Its results are where a combination's
always are, under its name, and are those of that run, not the sum of its
load cases'; its entry in `load_combinations` has `analysis` `second_order`.
Load cases are always first order: a nonlinear result cannot be added to
others, and a load case analysed to second order is a combination of it
alone (`BBIM_SecondOrder` on a load case is refused, `E-IFC-011`). Its
`global_reactions` entry balances the loads about where they have moved to:
`applied_moment_Nm` is their moment where the imperfections and the
displacements leave them (before 1.33 where the file puts them, with no
`moment_imbalance_Nm`), and `mx_Nm`, `my_Nm`, `mz_Nm` are the reactions'
moment where the supports the file moves, or its imperfections, have moved
to (since 1.34; the imperfections since 1.36, and each support's own moment is
about where they put it). With a
loaded node the result file does not reach, or a turned support of several
nodes, or one of several nodes the imperfections move apart, both are where
the file puts them and the entry has no `moment_imbalance_Nm`. Support displacements and temperature loads are
applied times their load cases' factors, except with a buckling-mode
imperfection (`E-LOD-017`). First-order combinations are sums
of the load cases as before. Its displacements are from the moved geometry, as the solver gives them
(a curve member's `deflected_shapes_by_combination` and a surface member's
`surface_fields_by_combination` have them under its name, since 1.36:
`deflected_shapes` and `surface_fields` are of load cases); its
section forces are those of the deformed structure, taken across its
deformed cross-sections and in section axes turned with them (since 1.35;
before, across the undeformed axis, where the shear carried N times the
member's turn and the moment jumped by that times half an element at each
element boundary; since 1.37 each cross-section is the plane its nodes moved
to, where 1.35 and 1.36 took it square to the deformed centre line, which
leans from it by the shear strain).

A load combination in which a `TENSION_MEMBER` would be in compression, or
a `COMPRESSION_MEMBER` in tension, has results with those members slack
(schema 1.39), and `analysis` `slack_members`. **They are not the sum of its
load cases'**: read them under its name, as for a second-order one, and its
deflected shapes and surface fields from `deflected_shapes_by_combination`
and `surface_fields_by_combination`. Its load cases stay linear, each with
every member's stiffness both ways, so that the other combinations are their
sums (`W-RES-008` names a load case that is wrong by itself). In a file with
no combinations each load case has its own members slack instead, and load
cases with any cannot be added (`ifc_result_group.is_linear` is false).
`slack_members` says which: `of`, `load_combination` or `load_case`, and
`sets`, each set of loads with any: its `name`, `ifc_guid` and `members`,
each with `ifc_guid`, `carries` (`tension` or `compression`) and `slack_m`,
how much nearer its ends are than its length (further apart, for one that
carries compression). A slack member still has its own loads and weight,
which hang from the end that holds it with the sign it carries. The fields
in the result files are the load cases' times their factors plus, for each
slack member, `slack_m / unit_slack_m` times its step of `input_file`
(`steps` has the members in the order of the steps, on the same mesh).

`second_order` lists each such run: `name`, `ifc_guid`, `converged` (false when CalculiX found no
equilibrium: then it has no results, `W-SLV-004`), `input_file` (relative to
the output directory) and `imperfections`: `sway`, the `SwayX` and `SwayY`
it was inclined by, measured up from `sway_base_z_m`, the lowest support
node; `bows`, each imperfection group's `group` (GlobalId), `ratio`, `axis`,
`members` and `largest_bow_m`; `buckling_mode` (schema 1.32), when the shape
of a buckling mode of the combination's loads moved the nodes
(`BucklingMode`, `BucklingAmplitude`): its `mode`, its buckling `factor`,
`amplitude_m` (how far the node it moves most was moved, signed) and the
buckling run's `input_file`; and `largest_offset_m`, the furthest a node
was moved.

A load case with the property set `BBIM_ResponseSpectrum` is an earthquake,
worked out by modal response spectrum analysis (schema 1.41;
`docs/design/known_limitations.md`). **Its results are magnitudes**: how large
each value gets, with no sign, and not at one time. It is not in `load_cases`
(which has the steps of the result file, in order) but in `response_spectrum`:
`input_file` (the CalculiX run whose result file has the results of each mode,
on the scale of its shape, named in `steps`), `modal_input_file` (the run that
found the modes: the same one since schema 1.42), `residual_mass_input_file`
(the static run for the mass they do not move, with `ResidualMass` only),
`load_masses`, and `load_cases`, each with its `direction`, `rule`,
`damping_ratio`, `spectrum`, `mass_fraction` (the share of the mass its modes
move), `modes` (`period_s`, `acceleration_m_s2`, `effective_mass_kg`,
`base_shear_N`), `global_reactions` and `global_displacements`. A member's
results under it are in `by_response_spectrum`, by the load case's name
(`envelope`, `section_force_diagram`, `deflected_shape`, `surface_field`), and a
support's in `by_response_spectrum` and `by_response_spectrum_in_axes`.

A load combination that includes one has **two results**, listed as two entries
of `load_combinations` with the same `ifc_guid` and `factors`: `<name> +E`, its
other load cases times their factors plus the magnitudes of its earthquakes
times the size of theirs, and `<name> -E`, the same less them (`earthquake` `+`
and `-`). Every value lies between the two, and the envelopes hold both. Values
that are sizes (`max_displacement_m`, `max_von_mises_Pa`, `resultant_N`) are the
sum of sizes in both: none can be larger. Moments and axial forces of one
result are therefore not reached together, and using them together is safe but
may be too much. Neither has a deformed shape, applied loads, an equilibrium
check or a lateral-torsional check. Deflected shapes and surface fields are in
`deflected_shapes_by_combination` and `surface_fields_by_combination`.

A load case that has no loads was not solved and adds nothing; a combination
that includes one names it in `cases_without_loads`, and one made only of
such cases is listed without results. Two combinations of one name have the
GlobalId added to the name of the second. Combinations that cannot be formed
(no load case, or something in them that is not a load case) are not listed;
the analysis warns about them. A load case includes the weight of the members
when the file says so (`SelfWeightCoefficients`). Self-weight asked for with
`--gravity` is a load case of its own, `Gravity`, which no combination of
the file includes.

### Envelopes point by point

`combination_envelope` gives the largest of each value anywhere along a
member, from one combination. A design needs it place by place: the largest
moment over a support and the largest in a span usually come from different
combinations, and a short span may govern a deflection check with less
deflection than the long span beside it. `location_envelopes` has `all`,
over every combination with results, and `by_purpose`, over those of each
`purpose`:

- a curve member's `section_forces`: `distance_m` and, for each of `N_N`,
  `Vf1_N`, `Vf2_N`, `T_Nm`, `Mf1_Nm` and `Mf2_Nm`, `max` and `min` at each
  distance. The combinations' diagrams need not have the same stations: the
  envelope is at each station of any of them, a diagram straight between its
  own, and a distance is listed twice, before and after, where any of them
  jumps.
- a curve member's `deflected_shapes`: the same for `ux_m` to `rz_rad`, at
  the distances of its `deflected_shapes`.
- a surface member's `surface_fields`: the same for each field, at each
  point of its `surface_mesh`.
- a support's `reactions`, and `reactions_in_axes` where it has axes of its
  own: one `max` and `min` of each component.

Beside each `max` and `min` list, `max_from` and `min_from` give, value by
value, the index in `load_combinations` of the combination it is from (the
first listed where two give the same value). The signs are those of the
diagrams, shapes, fields and reactions: `max` of `Mf1_Nm` is the most
tension on the +1 side, `min` the most on the other.

```json
"location_envelopes": {
  "all": {
    "section_forces": {
      "distance_m": [0.0, 0.425, ...],
      "Mf1_Nm": {"max": [...], "min": [...],
                 "max_from": [2, 2, ...], "min_from": [1, 1, ...]},
      ...
    },
    "deflected_shapes": {"distance_m": [...], "uz_m": {...}, ...}
  },
  "by_purpose": {"ULS": {...}, "SLS": {...}}
}
```

`ifc-analysis plot ./results --field Mf1 --envelope both --purpose ULS` draws
the largest and smallest along each curve member, labelled with the
combination of each extreme; `--field uz` a translation, from
`deflected_shapes`; `--field mx --envelope max` (or `min`) a surface field;
`--reactions --envelope both` the largest and smallest of each reaction
component (in each support's axes with `--reaction-components support`).

## Total reactions: `global_reactions`

Each entry of `global_reactions` has the solver's total reaction and (schema 1.1) `applied_load_N`, the
whole load of the case as written to the solver `[fx, fy, fz]`, and
`imbalance_N`, the size of what is left when it is added to the reaction.
It should be nothing. CalculiX 2.21 and earlier misreport the force along a
member at a support that holds the member's rotation, and the analysis warns
when that happens. `forces` (schema 1.8) says where the entry's forces come
from: `solver`, its own total, or `supports`, those of `supports` added
up, when the solver's total does not balance the loads, some supports' forces
had to be taken from member ends and none is `unreliable`. If one is, the
total is the solver's and does not balance.

The moments of a `global_reactions` entry (schema 1.7) are those of the
reactions about the origin of the global axes: for each support of
`supports`, its moments and the moment of its force at `position_m`,
added up. The solver has no such figure, and until 1.7 these keys were
always zero. They are absent when a support has no moments (`moments` is
`not_computed`) or the model's supports are not known. Note that they are
made of the forces `supports` gives, which are not the solver's where it
got them wrong (`forces`). `applied_moment_Nm` is the moment about the same point of
the loads as written to the solver, forces where they act and moments
applied, `[mx, my, mz]`, and `moment_imbalance_Nm` the size of what is
left when it is added to the reactions' moment. It should be nothing next to
either: a restraint the analysis added to hold the model (see the warnings)
is in neither `supports` nor here, and what it takes shows up as this.

`load_conversion` (schema 1.21) compares, for a load case, the loads given to
the solver with the file's own: `ifc_force_N` and `ifc_moment_Nm` are the
whole force of the case's actions and its moment about the origin, worked out
from the file apart from the reading of the loads (`ifc/load_totals.py`), and
`written_force_N` and `written_moment_Nm` the same of what was written. Both
leave self-weight out, so they differ from `applied_load_N` by it.
`difference_N` and `difference_Nm` are the sizes of the differences, and
`within_tolerance` is false when they exceed 1/1000 of the case's loads (the
moment that times the size of the model, plus what moving point loads up to
0.1 m to a node can make), with `W-LOD-014`. It is absent for a load case
with an action the check does not count.

`self_weight_conversion` (schema 1.22) does the same for self-weight, in a load
case that has some (its `SelfWeightCoefficients`, or `Gravity` from
`--gravity`): `ifc_weight_N` is the file's members' mass (length times section
area, or face less openings times thickness, times density) times the case's
acceleration, read from the file apart from the reading of the loads, and
`written_weight_N` the mass of the elements as the input file gives them
(density, section or thickness, length or area; `analysis/input_mass.py`) times
the acceleration written, with the weight of U1 elements written on their
nodes. `within_tolerance` is false past 1/1000 of the weight, with `W-LOD-015`,
which also names any member whose own mass is off by that much. Members that
overlap another (`W-MSH-001`) lose their shared elements to the first, and are
named only when the total is off. It is absent for a case with no
self-weight, and for a model some of whose members or elements cannot be
weighed.

A load combination has both too (schema 1.26), its load cases' times their
factors: `factors` are those its results are added up with, by load case name
(as in `load_combinations`), and `ifc_factors` those read again from the file
another way, up from each load case through the groups it is assigned to
(`ifc/load_totals.py`). The `written_` side is the cases' as written times
`factors`, the `ifc_` side the cases' as the file states them times
`ifc_factors`, so that where each case agrees, a difference is of the factors.
`within_tolerance` is false where the factors differ as well, and `W-LOD-017`
says so; a factor wrong on a case of self-weight alone shows only in
`self_weight_conversion`. Either is absent where it would be for one of the
combination's cases.

`global_reactions.total` is only present when there is a single load case;
each case is analysed on its own, so several cases have no common total.

## Supports: `supports[]`

`supports` (schema 1.1) has the reaction at each support: what the support
exerts on the structure, at `position_m`, in global axes. `restrained`
lists the global directions the support holds (t for translation, r for
rotation). A skew support holds directions that are not global ones, which
are not in that list: `restrained_in_axes` (schema 1.3) has what it holds
along its own `axes`. The forces are the solver's, summed over the
support's nodes. For a line support `position_m` is the middle of its edge,
for a surface support (schema 1.9) the mean of the corners of its face.

`springs` (schema 1.9) is present for an elastic support: one that holds a
direction with a stiffness that is neither zero nor rigid. Each spring is a
translation along `direction` or a rotation about it, in global axes, with
its `stiffness` as the file gives it: `unit` is N/m or N*m/rad, per metre
along a line support (`/m`) and per square metre over a surface support
(`/m2`, a modulus of subgrade reaction). `restrained` lists only what is
held rigidly. The springs' part of the reaction is their stiffness times
their displacement, which is exact; it is in `by_load_case` with the rest.

`prescribed_displacements` (schema 1.11) is present for a support the file
moves (an `IfcStructuralLoadSingleDisplacement`: a settlement, or a support
turned): what it is moved by in each load case and combination that moves
it, in global axes, metres and radians. A load case that only moves
supports has an `applied_load_N` of zero, and reactions that balance each
other. So has a load case that only changes the temperature of members (an
`IfcStructuralLoadTemperature`), which is a load case like any other in
`by_load_case`.

### Where the moments come from: `moments`

The solver gives a beam or shell node no moment, so the moments come from
elsewhere, and `moments` says where:

- `none_restrained`: the support holds no rotation; the moments are those
  of its nodal forces about `position_m` (zero for a point support).
- `springs` (schema 1.9): the support holds no rotation rigidly and has a
  rotational spring; the moments are those of the springs and of its nodal
  forces about `position_m`.
- `solver` (schema 1.6): the support holds a rotation. The solver expands
  beams and shells into solids and gives the force on each of their nodes;
  the moments are those of the forces on the nodes the support's own were
  expanded into, about `position_m`, less the moments applied at the
  support itself. They are in equilibrium with the loads as the forces are,
  for a member end, a clamped slab edge and a support a member runs on past
  alike. For a line support they include what its forces do about the middle
  of its edge. At a node of U1 user elements, which are not expanded and whose
  nodal forces CalculiX gets wrong, force and moment are the elements'
  stiffness times the solver's displacements (`aiz.19`), good to about
  1 in 10 000 (the result file has six figures).
- `member_end_forces`: the solver's forces at the support are wrong (see
  `forces`) or cannot be attributed to its nodes, and
  every member it connects is a curve member ending there. The moments are
  the section forces at those member ends, moved to `position_m`, about the
  restrained axes. They are integrated from stresses and are good to about
  1 %.
- `not_computed`: neither can be had: the solver's forces are wrong or not
  attributable, and the support joins a surface member, a member that runs on
  past it, one tied to a surface member along its length, or one without
  section forces. The moment keys are absent, not
  zero.

`ifc-analysis plot <output> --reactions` draws the moments of the supports
whose `moments` is `solver`, `member_end_forces` or `springs` as curved
arrows; those of `none_restrained` are only the moment of the forces about
`position_m`, and are not drawn.

### Where the forces come from: `forces`

`forces` says where the forces come from. `solver` is the normal case.
CalculiX 2.21 and earlier misreport the force at a support that holds a
rotation. Where the solver's force at such a support is more than 3 % from
the force at the ends of its members, or the reactions of the load case do
not balance its loads, the support has `member_end_forces` (good to about
1 %), and its moments come from there as well, less any point load applied
at the support itself, which the member has none of. The solver is wrong at
member ends only, so if the supports then balance the loads to 1 % the others
are as the solver has them. If they do not, a support that holds a rotation
and has no member ends to go by (see `moments`) has `unreliable`: the
solver's figures are given, may be wrong, and it has no moments. The analysis
warns in both cases.

`axes`, `restrained_in_axes` and `by_load_case_in_axes` are present when
the support has axes of its own (a `ConditionCoordinateSystem`, or the edge
of a line support); the last gives the same reactions along them.
`ifc-analysis plot <output> --reaction-components support` draws them.

## For an export as IFC structural results

(schema 1.13) What writing the results back into the IFC file as an
`IfcStructuralResultGroup` per load case needs, beside what is above:

- `connections` lists every point connection that joins a curve member,
  support or not, with how it moves in each load case and combination:
  `translation_m` and `rotation_rad`, in global axes, the
  `IfcStructuralLoadSingleDisplacement` of an `IfcStructuralPointReaction`.
  They are taken from the `deflected_shapes` of the curve members joined
  there: the point of each member's axis nearest the connection, carried out
  to it as a rigid body (a member that stops short of its joint is joined to
  it by a stiff link). The translation is the mean over those members, which
  agree to 3 in 10 000 in `building_01`. The rotation is that of the members
  not released at the connection, and is absent where every member is: a
  pin has no one rotation. A combination's are its cases' times their
  factors, a rotation only where each case has one. Line and surface
  connections, and point connections that join surface members only, are
  not listed.
- `load_case_ifc_guids` gives the GlobalId of the `IfcStructuralLoadCase`
  of each load case, by its name, or `null` for one the analysis made itself
  (`Gravity`, the `Reference loads` of a buckling analysis). Load
  combinations have theirs in `load_combinations`; in a buckling analysis
  a set of results under a combination's loads has the combination's
  (schema 1.17).
- `load_case_coefficients` gives, by name, the `Coefficient` of each load
  case that has one other than 1 (schema 1.18). IFC makes it the factor of
  every load and load result of the case, so the case's results are those
  of its loads times it, and a combination's factors multiply them again
  (warning `W-LOD-013` where both differ from 1). Absent when no case has
  one.
- `ifc_result_group` is what the result group says of the results:
  `theory_type` (`IfcAnalysisTheoryTypeEnum`) is `FIRST_ORDER_THEORY` for a
  linear static analysis and for the displacements of a buckling analysis
  under its reference loads, `NOTDEFINED` for a modal one, and `is_linear`
  is true.
- The members' section force diagrams are in the axes of `section_axes`,
  as vectors.

## Members: `members[]`

`max_relative_displacement_m` is the largest difference in displacement
between two of a member's points in any one global direction: it leaves out a
translation of the member as a whole, but not a turn, so a member that only
turns (an unloaded overhang beyond a support, turning with the span beside
it) has one.

`max_distortion_m` (schema 1.15) is how much a member changes shape: the same
difference once the rigid motion, rotation and translation, that takes the
member's points where they went best (in least squares) is taken off. A
member that only moves or turns has none, whatever the size of the turn. On a
bent member the best-fitting turn takes part of the bending with it: a
cantilever's is about a fifth of its tip deflection, a simply supported
span's its whole deflection. It is present when the result file gives the
positions of the member's points, which it does in an analysis.

### Section forces

Curve members carry `section_forces`: the largest magnitudes over the member
of the axial force N, the torque T, the bending moments Mf1 (stress varying
over the section's depth; strong-axis bending of a section deeper than wide)
and Mf2, and the shear forces Vf1 (along the depth) and Vf2, plus
`max_tension_N` and `max_compression_N`. They are integrated from the
solver's stresses over each cross-section, and at the ends of an element
under a load that varies along it put right by the load on its nodes, so that
the shear at a support is the support's. U1 user elements have no
stresses: theirs are worked out from each element's stiffness and the
displacements of its two nodes, less its share of the loads along it, and
have no middle cross-section.

`section_force_diagrams` holds the same forces along the member, signed, per
load case: parallel lists `distance_m` (from the member's start), `N_N`,
`Vf1_N`, `Vf2_N`, `T_Nm`, `Mf1_Nm`, `Mf2_Nm`. A distance listed twice
is a jump, before and after. `section_axes` gives the directions they refer
to: `x` from the first point of the member's IFC edge to the last, `1`
the section's first direction (the profile's depth; for an angle, the
principal axis nearer it, schema 1.14) and `2 = x cross 1`.
Each force is what the part of the member beyond the cross-section exerts on
the part before it: N is positive in tension, Mf1 is positive when the +1 side
is in tension, Mf2 when the +2 side is, T is right-handed about x.

![The bending moment of portal_01 drawn from its section_force_diagrams](images/portal_01_moments.png)

*`ifc-analysis plot <output> --field Mf1 --reactions --loads` draws `Mf1_Nm`
from `distance_m` along `x`, offset along `1`, so that a moment is on the
tension side.*

### Surface members: fields for contours

(schema 1.13) A surface member has its mesh, `surface_mesh`: `points_m`
and `triangles`, each the indices of three points. A six-node shell element
is four linear triangles through all its nodes. `surface_fields` gives, per
load case, a value at each point:

- `ux_m`, `uy_m`, `uz_m`: the translation of the middle surface, in global
  axes.
- `nx_N_per_m`, `ny_N_per_m`, `nxy_N_per_m`: membrane forces per length,
  tension positive.
- `mx_Nm_per_m`, `my_Nm_per_m`, `mxy_Nm_per_m`: plate moments per length,
  positive when the side `z` points to is in tension (`mx` bends about `y`,
  with the stress along `x`).
- `vx_N_per_m`, `vy_N_per_m`: transverse shear per length.

Forces and moments are in `surface_axes`: `z` the member's normal (that of
its face's plane, whatever the face's `SameSense`), `x` global X laid onto
the surface (global Y where it is nearly at right angles to X), `y = z × x`. A slab has the global axes, z up; a wall in a vertical
plane has `y` up or down depending on which way its normal points.

They come from the solids the solver expands each shell into. At each point
the stresses of the solid nodes over it are turned into those axes, fitted
with a straight line through the thickness and integrated over it. The
shears are found from the moments by equilibrium (`vx = dmx/dx + dmxy/dy`,
`vy = dmxy/dx + dmy/dy`): the solver's own transverse shear stress was too
large next to a clamped edge (12 % over the reaction along `slab_01`'s, where
these give 1.7 % under at a 0.25 m mesh). Checked: `slab_01` clamped along
two edges is a fixed-ended strip to 1.1 % at the clamps and 2 to 3 % at
midspan, where its free edges take some of the moment; a wall's membrane
forces along its foot add up to the reaction of the line support there to
0.3 %. A point where two surface members meet appears in each, with each
member's own values. Values have six significant figures, as the solver's
file does.

`ifc-analysis plot --field mx` (or `nx`, `ny`, `nxy`, `my`, `mxy`, `vx`,
`vy`) draws one of them over the surface members, a combination as its
cases times their factors:

![The plate moment mx of slab_01, clamped along its left edge and hinged along its right, with its surface_axes](images/slab_01_mx.png)

Fields are given for load cases only: everything in them is linear in the
load, so a combination's are its cases' times the factors in
`load_combinations`. The same holds for the deflected shapes of curve
members. For each of `building_02`'s 16 combinations the two together were
26 MB of its 62 (measured, without indentation). The section force
diagrams are given for combinations, since their jumps are found again in
the sum, and so are the movements of `connections`, which an IFC export
writes per result group: those are the cases' times their factors. In a buckling or modal analysis
`surface_mode_shapes` has the translation at each point in each mode,
scaled as `mode_shapes` are.

### Deflected shape

`deflected_shapes` (schema 1.13) holds how a curve member's axis moves and
its cross-sections turn along it, per load case, as parallel lists:
`distance_m` from the member's start (along `x` of `section_axes`, which a
member without section forces lacks: from the first point of its IFC edge
to the last), the translation `ux_m`, `uy_m`, `uz_m` of the axis and the
rotation `rx_rad`, `ry_rad`, `rz_rad` of the cross-section, both in global
axes. There is a point at both ends and (quadratic elements) the middle of
every element, so a viewer draws the deflected line without the solver's
files; a point two elements share is listed once. They are given for load
cases only, as the surface fields are: a combination's shape is its cases'
times their factors, exactly.

The solver reports on the faces of the solids it expands a beam into, which
move by more than the axis where the beam turns; at each cross-section the
movement of its nodes is fitted with that of a rigid body, which is the
axis. A cantilever with a load at its tip agrees with Timoshenko's beam to
1.5 in 10 000 at every point. `max_displacement_m` of a member is still
read on the faces. A member of U1 user elements, which are not expanded,
has the translations of its own nodes and no rotations.

`max_normal_stress_Pa` is the largest of |N|/A + |Mf1| y/Iy + |Mf2| z/Iz over
those cross-sections, with the properties of the member's real section;
`utilisation_ratio` divides it by the material's yield strength when one is
known. `max_von_mises_Pa` is the solver's own value and is absent for members
analysed as equivalent rectangles.

`lateral_torsional_buckling` (schema 1.20) is given in a static analysis,
per load case and combination, to each I member symmetric about both axes
whose ends are both held by a joint, a support or another member:

```json
"lateral_torsional_buckling": {"critical_moment_Nm": 167017.5,
                               "moment_factor_C1": 1.557, "factor": 2.33}
```

`critical_moment_Nm` is the elastic critical moment
`C1 pi^2 E Iz / L^2 sqrt(Iw/Iz + L^2 G It / (pi^2 E Iz))` of the real section,
`L` the member's length, both ends held against moving sideways and twisting,
the load at the shear centre and no axial force. `moment_factor_C1` is the
AISC `Cb` of the `Mf1` diagram (from the largest moment and those at the
quarter points), at most 2.3. `factor` is the critical moment over the
largest `|Mf1|`: the load factor at which the member buckles sideways and
twists, which the buckling analysis of such members overestimates
(`W-SEC-006`). It is a critical moment, not a resistance. Its assumptions are
`W-SEC-007`; open-section members not given one are named in `W-SEC-008`
(see `analysis/lateral_torsional.py`).

`section_model` is only present on members not analysed as they are.
`equivalent_rectangle`: a member whose section CalculiX has no shape for (I, T,
L, C), analysed as a rectangle of the same stiffness. It has no
`max_von_mises_Pa`: the stresses in the result file are the rectangle's.
`membrane` (schema 1.40): a `MEMBRANE_ELEMENT` surface member, analysed as a
shell 10 times thinner of a material 10 times stiffer and denser. Its forces
per length in its plane and its `max_von_mises_Pa` are its own (the solver's
stresses are 10 times as large); its moments and the shear across it are what
the 1% of bending stiffness left in it carries.

`tied_to_surface_members` is only present on curve members that were tied
along their length to the surface members they lie in (a beam under a slab, a
column in a wall), and lists those. Force passes between the two at every
node, so the member's section forces are its share only. Where that happens
at a point (the end of a wall) they change abruptly from one cross-section to
the next and their largest values, the envelope with them, depend on the mesh
size.

### How results are attributed to members

Per-member displacement and stress are attributed element by element. CalculiX
expands beam and shell elements into solids and reports on the solids' nodes,
which it numbers itself; each solid keeps the number of the element it came
from. So a member's result nodes are the nodes of its elements in the result
file's own connectivity (`element_nodes`). Elements the result file does not
list (U1 user elements) fall back to the member's mesh nodes.
