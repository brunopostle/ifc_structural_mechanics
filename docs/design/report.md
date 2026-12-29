# The analysis report

Every successful `ifc-analysis analyze` writes a report beside its results, in
`<output>/report/`: `report.md`, its pictures in `pictures/` and its long
tables as CSV in `tables/` (`report/`, bead `94g.16`). `ifc-analysis report
<output>` writes it again from an output directory alone, and `--no-report`
leaves it out. It is modelled on the wind report (`docs/design/wind.md`,
Bruno 2026-12-24): fixed sections chosen by what the results hold, Markdown
so that pandoc or any converter turns it into PDF or Word.

```bash
pandoc report.md -o report.pdf --pdf-engine=xelatex
pandoc report.md -o report.docx
```

The report opens with the same pandoc front matter as the wind report
(`report/markdown.py`, shared): A4 with 20 mm margins, pictures as wide as
the text and held under their headings.

## What it reads

Every number comes from `results.json`; nothing is worked out again from the
solver's files, so the report and the results cannot disagree. The IFC file,
when given (`analyze` gives the file it analysed, `report --ifc`), only
names the members and supports by their `Name`; it must be the file analysed
(its SHA-256 against `run.input_file.sha256`, else `E-REP-002`). Without it
they are labelled by GlobalId, and so is each of the members, or each of
the supports, that share a Name: a file whose 28 supports are all
"Unnamed" (`examples/blender/sliver_shell.ifc`) would otherwise give 28
rows nobody can tell apart. The CSV tables have the GlobalId beside the
label. The report never imports the meshing or analysis packages.

The file also says what it is unsure of: `Pset_Uncertainty` (IFC 4.3, any
`IfcProduct`; `UncertaintyBasis` MEASUREMENT, ASSESSMENT, ESTIMATE, ...,
`UncertaintyDescription`, range diameters) on members, connections and
loads, the author's way of saying the scheme was reconstructed or assumed,
not surveyed (a house model written as a hand load takedown had it on every
member, 94g.50). `ifc/uncertainty.py` reads it for the items of the analysis
model analysed and the actions on them of the load groups analysed
(`load_case_ifc_guids`). It is read from the file, never copied into
`results.json`: the results carry what the analysis derived, the file what
it states. It is not a warning either: assumptions are the author's to make.
Without the file the Summary says it was not read.

## Sections

Present when the results have them:

- **Summary**: analysis type, size of the model, the largest displacement
  (member and result), how well the reactions balance the loads, the
  warnings' codes, and whether limits were given. With none, it says that no
  member is checked against one (`docs/results_schema.md`, `status`).
- **Analysis**: input file and its SHA-256, schema version, every
  `run.settings` value.
- **Uncertainty**: what the file marks with `Pset_Uncertainty`, each item
  with its kind, basis, description and range diameters; those that are
  members or supports are marked † in every table after it, and the CSV
  tables have their basis in a column. The Summary counts them, says the
  file marks none, or that it was not read.
- Linear static: **Loads** (each load case's whole load as given to the
  solver, self-weight, coefficient; each combination with its factors and
  Purpose), **Equilibrium** (applied load, reaction, what is left over, the
  moment left over, `load_conversion` against the file, where the forces come
  from), **Displacements** (largest overall and per axis, per result),
  **Support reactions** (a key of the supports, numbered, with what each
  holds, *all six* for every direction, and where it is; then each
  component's largest and smallest over every result by number, on two
  rows, with the result; *all* when every result gives the same; one row
  without brackets when there is only one result. A GlobalId beside six
  columns of reactions over twelve wind directions ran into the next
  column), **Members** (the largest of each quantity over
  every member, with member and result; again for the combinations of each
  Purpose), and **Appendix A** (each member's largest values; past 50
  members of a kind, only those among the 10 largest of any quantity, as
  the sliver shell's 420 plates took 8 of 12 pages; all are in
  `tables/members.csv`).
- Linear buckling: **Buckling** (each set of loads, its lowest positive
  factor, the governing set and its modes).
- Modal: **Natural frequencies** (frequency, period, effective mass along
  each axis as a share of the total and the sum so far; load cases taken as
  mass).
- **Pictures**, **Warnings** (each with code, title, message and how many
  entities), **Limits** (what the results depend on, what is not included,
  what the engineer must still check).

## Rules

- Units: kN, kNm, mm, MPa, t; the unit is in the column heading, never in
  the cells.
- Four significant figures, never scientific notation. In a column every
  value has the decimals of the column's largest, so that solver noise
  (5e-5 kN beside 16.7 kN) prints 0. Factors are printed as given (1.35).
- Absent is not zero: a value `results.json` does not have (a moment
  `not_computed`) is `n/c`, with a note.
- Where a value does not come from the solver as it gives it (forces from
  `member_end_forces` or `unreliable`, moments `not_computed`, totals from
  `supports`) a note under the table says so.
- Members with an equivalent rectangle (`W-SEC-002`): the report says their
  stresses are the rectangle's.
- Markdown escapes `|` in a cell and `$` outside code spans: GlobalIds have
  `$`, which pandoc reads as the start of TeX maths.
- Each column of a table has as many dashes as its longest cell, or the
  longest word of its heading (headings wrap), while the table fits in
  pandoc's 72 columns; past that each column has its longest word and the
  rest is shared by how much longer its cells are: pandoc shares a wide
  table's width by dashes, and a GlobalId cannot wrap. A result name in
  brackets has a no-break space, so "(Wind 330)" does not split.
- Building twice from the same results gives the same Markdown and CSV, byte
  for byte (the date is the analysis's, `run.created`); pictures may differ.
- Full tables that would be long in print (every support under every
  result, every member with GlobalId and status) are CSV in `tables/`, in
  the report's units, units in the headings.

## Pictures

Drawn with `visualization/` (`render()`), off screen: the loads of each load
case (on surface members, each member's mean load per m² as colour and the
load per m² over cells as arrows, those under 10% of the largest left out:
an arrow at each loaded node, 9,160 on the sliver shell under wind, hid the
model. Each node's force is shared among its elements by area, so a uniform
pressure written as consistent loads, none on a six-node triangle's
corners, comes back as itself; cells hold whole elements, at least two
across, else a uniform load drew arrows of every length), and the deformed shape with reactions and the bending moment Mf1 of the
result that moves most (and the slab moment mx when that is a load case) in a
static analysis; the first three modes that are not mechanisms of a modal
analysis; the first positive mode of the governing set of a buckling
analysis. Without PyVista, or where it cannot render, the report is written
without them and says why where they would be: `W-REP-001`, printed by the
command line (the results are complete; `results.json` is not changed).

## Errors

`E-REP-001` when the output directory has no `results.json` the report can
read (or of another major schema version); `E-REP-002` when the IFC file
given is not the one analysed. `analyze` prints either and exits 6; the
analysis's own results stand.

## Later

The configurable report of bead `94g.16` (a spec choosing sections and
tables, user Markdown, placeholders; then the same spec in the IFC as an
`IfcDocumentInformation` of Scope REPORT, for Bonsai to author) builds on
this one, which becomes its default. Not yet in the report: the members as
analysed (sections, materials, lengths: needs `94g.17`), deflection against
span over n (`94g.18`), surface field maxima per result (nx ... vy),
lateral-torsional buckling (`lateral_torsional_buckling`), connection
movements, prescribed displacements and springs.
