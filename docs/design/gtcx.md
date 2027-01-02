# Export to GTCX (Advance Design)

`ifc2gtcx model.ifc` (or `ifc-analysis gtcx model.ifc`), `export/gtcx.py`,
2027-01-02. GTCX is GRAITEC's exchange format, read by Advance Design with
File > Import > Graitec BIM. **Its schema is not published.** The exporter writes
what was seen in files exported by Advance Design, in the same order and with the
same fields, and refuses everything else (`E-GTC-001` to `003`): a file without a
beam or a hinge would be another structure. To add something, first get a small
file exported from Advance Design that has it.

## What was seen

A zip of `Contents/<name>.gtc` (XML, UTF-8), `_rels/.rels` pointing to it, and
`[Content_Types].xml`. Objects in the order materials, load cases, loads,
combinations, level, slabs, supports, model. `long`, `double` (8 decimals) or
`string` attributes; SI units (density in N/m³, with g = 9.80665); global axes.
Objects refer to each other by `m_nID`.

| Object | What its fields hold |
|---|---|
| `CGREXMaterial` | `m_nType` 2 steel, 1 concrete |
| `CGREXLoadCase` | `m_LoadNature` and `ParentID` (the family): 9 and 1 dead, 1 and 4 live, 7 and 3 the modal case (number 0, in every file). `GravityField_X/Y/Z` on the dead one: its self-weight |
| `CGREXLoad` | 1 point and 1 torsor (Point Load), 2 and 2 (Linear Load), n and 3 (Area load). `m_OrientTo` 1 global; 0 on a load drawn on a plate in its own axes, which is then inside that slab's `m_tabLoads` |
| `CGREXCombination` | case references and factors; `m_strName` is the formula; the first is number 101 |
| `CGREXSlab` | a plane polygon; `m_dfOffset` is minus half the thickness, `m_pNormal` follows the winding |
| `CGREXSUPPORT` | 1 or 2 points; `m_pRelease` is FLT_MAX in each fixed direction |

## Decisions

- **Everything goes through the domain model**, as an analysis does, so units,
  placements and local axes are not read twice.
- **Variable load cases are all in the live load family** (`W-GTC-001`): the codes of
  wind and snow have not been seen. The loads and the combinations written are right;
  the psi and gamma of combinations Advance Design makes itself would not be.
- The name of an IFC combination goes in `m_strTitle`, as the name is the formula.
- The modal load case is always written, as Advance Design does.
- An area load has its value at the first three corners of its outline, so an outline
  starts at a corner that turns.
- **`--uniform`**: wind from CFD is thousands of point forces a case. One uniform load a
  plate keeps each plate's force, moves the moment a little (`W-GTC-003` says how much),
  and is a file Advance Design can be expected to handle.
- `m_LoadType`, `CombinationType` and the like are written as seen; their other
  values are not known.

## Checked

`sliver_shell.ifc` against Advance Design's own export of the same shell: the same
fields in the same order for every kind of object, and the same 420 plates (corners to
0.5 µm, its rounding). Each load case's force and moment agree with
`ifc/load_totals.py`, which reads them from the file another way
(`tests/unit/export/test_gtcx.py`). **Not checked yet: a file of ours imported into
Advance Design.** The command prints each load case's total for that: compare them with
the sums of the reactions there, with the opposite sign.

Not written, for want of an example: curve members, openings, pinned and elastic
supports, hinges, wind and snow families, temperatures, support movements.
