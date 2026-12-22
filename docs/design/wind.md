# Wind loads from CFD

Status: design. Nothing in this note is implemented in ISM yet. The research
code and its validation are in the `openfoam-wind` repository
(`docs/validation.md`).

## Decisions

- **The wind tool is part of ISM** (Bruno, 2026-12-22). It uses the ISM
  extractor to read the analysis model. A separate package would depend on ISM
  internals. It goes in `src/ifc_structural_mechanics/wind/`.
- **OpenFOAM is an optional dependency.** The extra `wind` installs the Python
  packages. OpenFOAM itself is not a Python package. The tool runs it in a
  container or from a local installation.
- **Two design codes from the start** (Bruno, 2026-12-22):
  - BS EN 1991-1-4:2005+A1:2010 with the UK National Annex.
  - ASCE/SEI 7-22.

  Each code module is for one edition. The second generation of EN 1991-1-4
  will replace the 2005 edition. It becomes a separate module. The `Code`
  property names the edition.

  The code is a module behind one interface. Other national annexes can be
  added later.

## What the tool does

1. It reads an IFC file that has an `IfcStructuralAnalysisModel`.
2. It reads the site wind data from the IFC file.
3. For each wind direction, it runs a steady CFD calculation in OpenFOAM.
4. It converts the surface pressures into design loads by the rules of the
   chosen code.
5. It writes one `IfcStructuralLoadCase` per direction into a copy of the IFC
   file.
6. It writes a report with the checks, the pressure fields and pictures.

The CLI command is `ifc-analysis wind model.ifc --output model_wind.ifc`. The
tool never changes the input file.

## Inputs come from the IFC file

This follows the standing ISM rule. The IFC file states what is analysed. CLI
options only override values for trial runs, and the report records them.

One file can hold a permanent structure and temporary structures, such as
falsework or a structure for an event. Each has its own analysis model. They
share the site, but the design wind speed is different. A temporary structure
uses a shorter return period or a season (EN 1991-1-6 and the UK NA, or
ASCE 37). Thus the data is in two levels:

- **The site.** The data that is the same for every structure on the site.
  This is on the `IfcSite`.
- **The design situation.** The data that changes with the structure. This is
  on the `IfcStructuralAnalysisModel`. A value here replaces the value on the
  site.

The property set is `BBIM_Wind` at both levels (Bruno, 2026-12-22).

| Level | Property | BS EN 1991-1-4 + UK NA | ASCE 7-22 |
|---|---|---|---|
| Site | Basic wind speed | vb,map (10 min mean, m/s) | V from the map of the risk category |
| Site | Terrain | country or town, distance to the sea, distance into town | exposure B, C or D |
| Site | Orography | site altitude, topography | Kzt inputs |
| Site | Directional factors | c_dir per sector | Kd |
| Model | Code | `BS EN 1991-1-4` | `ASCE 7-22` |
| Model | Return period | c_prob from the return period | risk category, or the ASCE 37 factor |
| Model | Season | c_season, or the months of use | ASCE 37 duration |
| Model | Directions | degrees from true north | degrees from true north |

The report gives each value and the level it came from.

The tool turns the directions into model axes with `TrueNorth` of the
geometric representation context. The research code measures the direction
from model x. This is a trap for real sites.

## Pipeline

Each stage is a module with a clear input and output.

1. **Geometry** (`wind/geometry.py`, from `tools/ifc_to_cfd.py`). The mid-
   surfaces of the surface members and of the load-transfer surfaces become
   one solid of an STL. The CFD thus sees one surface. Its cells do not
   follow the members. This is necessary for shells of many narrow plates,
   for example plates of 80 x 2000 mm. A patch for each such plate would need
   cells of about 20 mm over the whole shell.
2. **Case** (`wind/case.py`). The tool writes a complete OpenFOAM case into a
   new directory for each direction. The case templates are package data. The
   domain size, the refinement levels and the inlet profile come from the
   model size and the site data.
3. **Solve** (`wind/backends.py`). A backend runs OpenFOAM: podman, a local
   installation, or a remote machine. The tool checks the residuals and the
   force history. A run that does not converge is an error. The tool then
   writes no loads for that direction.
4. **Pressure source.** The next stage needs only the pressure and the wall
   shear stress on the faces of the CFD surface. Thus wind tunnel tap data or a
   different CFD code can also supply loads.
5. **Code** (`wind/codes/`). This stage converts pressures into design
   pressures. Refer to [Design pressures](#design-pressures).
6. **Map** (`wind/mapping.py`, from `tools/cfd_to_ifc.py`).
   - Each CFD face's force goes to the members it overlaps in their planes.
     The share of each member is its area of overlap.
   - A face that overlaps no member goes to the nearest member. Such a face
     overhangs a free edge.
   - A face loads only a member whose plane is within one cell and whose
     normal is within 60 degrees of its own. Thus a sharp fold does not move
     load from one plate to the next.
   - Every face's force goes to a member, so the total stays exact.
   - The forces of each member are summed in bins along its own long and
     short directions. A member gets ceil(length / bin) bins along and
     ceil(width / bin) across. A narrow plate thus gets one row of points
     along its middle. A square grid would put points off a narrow plate.
   - Each bin becomes one `IfcStructuralLoadSingleForce` at the centroid of
     the area that carried it. The forces are in a DISCRETE
     `IfcStructuralSurfaceAction` of each member.
7. **Check** (from `tools/check_roundtrip.py`). The tool compares the CFD
   force, the force in the IFC file and the force that ISM gives the solver.
   This check runs every time.
8. **Write.** Each load case is VARIABLE_Q, WIND_W. The property set
   `BBIM_Wind` on the load case records the source, the direction, the
   factor, the bin size and the tool version. A second run replaces the load cases of the first run. Thus load
   combinations that refer to them stay correct.

Pressure fields and pictures do not go into the IFC file. This follows the
ISM rule that results are not written into the IFC file. They go into the
report.

## Design pressures

The CFD gives a mean pressure coefficient Cp at each face. It refers Cp to the
mean velocity pressure at a reference height. Each code then gives the design
pressure in a different way.

**BS EN 1991-1-4 + UK NA.**

- The design pressure is k x Cp x qp(ze).
- qp(ze) is the peak velocity pressure at the reference height ze. The UK NA
  gives qp from vb, the exposure factor and the orography factor.
- ze follows clause 7.2.2. A tall building uses strips over its height.
- k is the peak factor. The research code uses k = 1.2. It comes from the
  UWO/NIST data (`openfoam-wind` validation, section 5).

**ASCE 7-22.**

- The design pressure is qz x Kd x G x Cp.
- qz comes from the 3 s gust speed V. It is already a gust value, as qp is in
  EN.
- The windward wall uses qz at its height z. The other surfaces use qh at the
  mean roof height.
- G is 0.85 for a rigid building. A flexible building (n1 < 1 Hz) uses Gf.
- The design pressure from the CFD is k x Cp x G x qh, with Kd as the code
  gives it.
- The 1.2 factor of EN is not valid for ASCE. `openfoam-wind`
  `tools/uwo_peaks_asce.py` and `tools/uwo_peak_table_asce.py` calibrate k on
  the same UWO data (results in `docs/results/uwo_im_peaks_asce.txt`). The
  zones are those of Figure 27.3-1. The peak is the expected peak in one
  hour, because ASCE 49 refers peaks to one hour. qh / qm is 2.25 at eave
  height (exposure C, Durst ratio 1.52, z0 0.03 m). Thus G x qh / qm is 1.91.
  EN has 2.17.
- The factor k needed is 1.15 to 1.60 in all zones except one. Zone R2 (roof,
  h/2 to h from the windward edge) needs 1.87 with the wind along the ridge.
- The factor is larger than EN's for three reasons. G = 0.85 reduces the
  load. The one-hour peak is larger than the 10-minute peak. qh / qm is a
  little larger than qp / qm, which works the other way.
- The code's own Cp x G x qh is up to 40% less than the measured zone peaks
  on the roof (R1, R4). Thus k = 1.6 gives loads larger than the code in
  most zones.
- **Decision: k = 1.6** (Bruno, 2026-12-22). It covers all zones except R2
  with the wind along the ridge. There it is 15% less than the peak. k = 1.9
  covers all zones.

**Internal pressure.** Both codes give internal pressure coefficients. The
tool writes them as two extra load cases (positive and negative) on the inner
faces of the envelope. An envelope surface has CFD faces on one side only.

**Friction.** OpenFOAM's `wallShearStress` gives the tangential force. The map
stage adds it to the pressure force.

## Pictures

The pictures let the engineer check by eye that the CFD model is the
building. They also show that the flow and the pressures look right. The
report has these pictures for each wind direction:

- Cp on the surfaces, from the windward side and from the leeward side.
- The wind speed in a vertical plane along the wind, through the middle of
  the building.
- The wind speed in a horizontal plane at half the height of the building.
- Streamlines around the building.
- The loads as the IFC file holds them, from `ifc-analysis plot --loads`.
  This closes the loop from the CFD pressures to the structural model.

Each picture shows north and the wind direction, in the axes of the model.

The research code makes the first four with ParaView (`tools/render_cfd.py`).
ParaView is not a Python package. ISM uses PyVista, which reads the same VTK
files. Thus the module renders with PyVista, from the `viz` extra.

For a simple shape, a picture can also show the zones of the code (EN A to E
and F to I, ASCE Figure 27.3-1) over the CFD Cp. This is an option, because
the code zones have no meaning for a complex shape.

## Asymmetric and torsional load cases

The wind pressure on a building is never fully even. A gust can hit one half
of a face and not the other half. This turns the building about its vertical
axis. A mean pressure field does not show this, because the gusts average out.
Both codes add load cases for it:

- **ASCE 7-22, Figure 27.3-8.** For buildings, the code gives four cases.
  - Case 1: the full pressures in each principal direction.
  - Case 2: 75% of Case 1, moved sideways by 15% of the building width. This
    gives a torsion moment.
  - Case 3: 75% of the pressures of both principal directions at the same
    time.
  - Case 4: 75% of Case 3, with a torsion moment as in Case 2.
- **EN 1991-1-4, clause 7.1.2.** Remove the pressure from the parts of the
  surfaces where it helps the structure. For buildings, this gives a torsion
  load case. The UK NA gives an eccentricity.

The CFD gives Case 1 for each direction. The tool can make the other cases
from it. For example, it can scale the forces up on one side of the centre of
the face and down on the other side, so that the total force is 75% and the
resultant moves by the eccentricity. These cases matter most for buildings
with a soft torsional system, for example a core at one end.

**Status: later** (Bruno, 2026-12-22). The first version writes Case 1 only.
The report must say that the asymmetric and torsional load cases are not
included.

## Status of CFD in the codes

- EN 1991-1-4 (clause 1.5) permits proven or properly validated numerical
  methods. The draft revision (FprEN 1991-1-4:2024) adds an annex about wind
  tunnel tests and numerical simulations. Check its final text.
- ASCE 7-22 does not list CFD as a procedure. Its commentary on Chapter 31
  requires peer review, and verification and validation, for CFD loads. ASCE
  49 applies to CFD as a numerical wind tunnel.

The report must state the validation that the loads depend on. It must also
state which checks the engineer must still do.

## Warnings and errors

The messages use a new stage `WND` in `utils/messages.py`. Examples:

- A member with no CFD face on it has one of two causes. No air reaches it,
  as for a floor inside a closed building. Or it stands alone and is smaller
  than the CFD cells, so the CFD does not see it. The CFD output cannot tell
  these apart. Thus the size decides:
  - A member narrower than two surface cells is an error (`E-WND-003`). Make
    the cells smaller.
  - A larger member is a warning (`W-WND-001`). It gets no wind load.

  A narrow plate inside a shell is not affected. The faces of the shell
  cover it.
- A run that does not converge is an error.
- A model outside the calibration range of the peak factor is a warning. An
  example is a height-to-width ratio much larger than the UWO building.
- A flexible structure is a warning. The tool reads n1 from an ISM modal
  analysis. EN uses cs cd (clause 6.2), and ASCE uses Gf.
- A change in total force above a limit between two mesh levels is a warning.
  This check is optional because it doubles the run time.

## Surroundings

CFD can include the shielding and channelling from nearby buildings. The
codes do not let you rely on shielding unless it is permanent. Thus
surroundings are opt-in. They come from `IfcBuilding`s and
`IfcGeographicElement`s outside the analysis model. They take no load. The
report names each one.

## Tests

- The code modules are tested against published worked examples. These tests
  do not need OpenFOAM.
- The map stage is tested with synthetic CFD faces.
- One end-to-end test runs OpenFOAM. It is marked slow, and a separate CI job
  installs OpenFOAM.

## Open questions

- How the ASCE 37 factors for temporary structures apply to CFD loads.
