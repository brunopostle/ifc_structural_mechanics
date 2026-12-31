---
papersize: a4
geometry: margin=20mm
mainfont: Libertinus Serif
monofont: DejaVu Sans Mono
header-includes:
  - |
    ```{=latex}
    \usepackage{float}
    \floatplacement{figure}{H}
    \setkeys{Gin}{width=\linewidth}
    ```
---

# Wind loads from CFD: validation

Bruno Postle, December 2026. This is work in progress. Read
[What this does not show](#what-this-does-not-show) before you use the loads.

`ifc-analysis wind` calculates wind loads on an IFC structural analysis model
with open source tools only:

- [IfcOpenShell](https://ifcopenshell.org) reads and writes the model.
- [OpenFOAM](https://www.openfoam.com) calculates the wind.
- `ifc_structural_mechanics` (ISM) and CalculiX do the structural analysis.

The design codes give wind pressure coefficients for simple shapes only. For
other shapes, an engineer usually needs a wind tunnel test. The tool uses a
different method:

1. A steady CFD run in OpenFOAM calculates the mean wind pressures on the
   surfaces of the IFC structural analysis model.
2. A design code (EN 1991-1-4, BS EN 1991-1-4 with the UK National Annex, or
   ASCE 7-22) converts the mean pressures into design pressures.
3. The tool writes the loads into a copy of the IFC file. Each wind direction
   becomes one load case.
4. ISM, or a different program that reads IFC structural loads, analyses the
   model.

This document answers three questions:

- Do the loads arrive in the structural model without loss?
- Are the mean pressures correct?
- Is the factor that converts mean pressures into peak design pressures
  sufficient?

The validation of the structural analysis itself is in
[validation_report.md](validation_report.md). The design of the wind tool, and
the reasons for its settings, are in
[design/wind.md](design/wind.md).

## Summary

- **The loads arrive without loss.** In each load case, the total force in the
  IFC file agrees with the OpenFOAM pressure force to 1.4e-4 of its largest
  component. The ISM reactions balance the loads to 3e-3 N. ISM also adds up
  the actions in the IFC file by a separate method. This check finds no lost
  or moved load. The tool does this check on every run, and stops with an
  error if it fails.
- **The approaching wind is correct.** In a domain without a building, the
  wind speed at each height changes by less than 2% from inlet to outlet. The
  wind profile agrees with the log law.
- **The mean pressures agree with a wind tunnel.** The comparison uses the
  UWO/NIST generic low building (Test 3, 40 ft eaves, open country). At 655
  pressure taps, the correlation between the CFD and the measured mean Cp is
  0.978 and 0.969 for two wind directions. The rms difference is 0.11 and
  0.13. The CFD also gets the suction at the leading edge of the roof. Where
  the CFD is different, its suction is a little larger.
- **The mean pressures on a box are 10-45% less than the cpe,10 of EN
  1991-1-4.** This is not an error in the CFD. The code derives cpe,10 from
  peak pressures. The CFD gives mean pressures.
- **The design pressure is k x mean Cp x qp, with k = 1.25 for EN 1991-1-4
  and k = 1.6 for ASCE 7-22.** The wind tunnel time series of seven low
  buildings give the true zone peaks. k = 1.25 is sufficient in 94 of 98 zone
  cases. In the other four the loads are up to 7% less than the zone peak, and
  16% less in one case. k = 1.6 is sufficient in 86 of 94 ASCE cases. The
  factor needed does not follow h/b. The tool gives a warning for a building
  outside the range of these data.

## Method

![Wind speed in the vertical plane through the middle of the UWO building, wind from the left](images/wind_uwo_im_090_section.png)

The command is:

    ifc-analysis wind model.ifc --output model_wind.ifc -d 0 -d 90 -d 180 -d 270

These are the steps for each direction. [design/wind.md](design/wind.md) gives
the details.

1. **Geometry.** The tool reads the IFC file with the ISM extractor. It takes
   the mid-surfaces of these items:
   - The surface members (walls, slabs and roofs).
   - The load-transfer surfaces. These are cladding surfaces that have no
     stiffness. They transfer their load to a frame.

   All the surfaces become one solid in an STL file, turned so that the wind
   blows along +x. Openings are closed, because both codes take the envelope
   as closed and add internal pressure separately. Surfaces that lie on the
   ground are left out.

   The CFD uses the surfaces of the analysis model, not the architectural
   bodies. The reason is that the loads go on these surfaces. A frame
   structure must model its cladding as load-transfer surfaces.
2. **Mesh.** `snappyHexMesh` makes the mesh. H is the height of the building.
   The domain extends at least 5H upstream, 15H downstream and 5H to each
   side, and it is at least 6H high. The sides and the top are then widened
   until the building blocks not more than 3% of the cross-section (COST 732).
   The cells at the surfaces are L/48, where L is the smaller of H and two
   times the narrowest plan width.
3. **Wind.** The inlet has a neutral atmospheric boundary layer
   (`atmBoundaryLayerInlet`). It has a log profile with the roughness length
   z0 of the site's terrain. The ground is rough (`atmNutkWallFunction`). The
   turbulence model is realizable k-epsilon. `simpleFoam` runs for 800
   iterations. The run has converged when the force on the building stays
   within 1% of its final value over the last quarter of the iterations.
4. **Design pressure.** On each CFD face, the design pressure is the CFD mean
   pressure, divided by the CFD's own mean velocity pressure at the reference
   height ze, times k qp(ze) of the code. Thus the speed of the CFD run does
   not matter. Only the shape of its profile, from z0, matters. k is the peak
   factor of sections 5 and 6.
5. **Return to IFC.** The force on each CFD face goes to the members that it
   overlaps, in proportion to the area of overlap. The forces of each member
   are added in bins along its own long and short directions. Each bin becomes
   an `IfcStructuralLoadSingleForce` at the centroid of the area that carried
   it. Together these forces make a DISCRETE `IfcStructuralSurfaceAction` on
   the member. Each direction gets an `IfcStructuralLoadCase` (VARIABLE_Q,
   WIND_W). The total force does not change. The moment changes by not more
   than the force times half a bin.
6. **Check.** The tool reads the copy back as an analysis reads it. The force
   of each load case must agree with the CFD to 0.1% of its largest
   component, and the moment to the force times half a bin. If not, the tool
   stops with error E-WND-014 and writes no file.
7. **Internal pressure.** Separate load cases (`Wind internal +0.2`,
   `Wind internal -0.3`) give the code's internal pressure on the members of
   the envelope.

**Where the figures come from.** The CFD runs in this document were made with
the research scripts of the [`openfoam-wind`](https://github.com/brunopostle/openfoam-wind) repository, before the tool moved
into ISM. The tool uses the same OpenFOAM case. It gives the research run of
the box (section 3, 0 degrees) to four figures: 6.828e4 N along the wind,
4.967e4 N up. Two settings changed after the research runs:

- The 3% blockage limit. On the UWO building at 90 degrees, the blockage went
  from 3.9% to 2.9%. The force along the wind went down by 0.9%, and the force
  up by 1.6%. The box and the shed have the same domain as before.
- 800 iterations instead of 400. The research runs had converged in 400
  iterations: over the last 50, the forces changed by less than 0.1%.

The research runs referred Cp to a single factor on all forces. The tool
applies k qp(ze) / qm,CFD(ze) face by face. The mean pressures, which this
document validates, are the same.

## 1. The loads arrive without loss

The round trip compares four forces for each wind load case:

- The OpenFOAM pressure force on the building. This comes from the `forces`
  function object, turned back to the axes of the model.
- The force that ISM read from the IFC file.
- The force that ISM gave to CalculiX.
- The reactions.

The check uses two models:

- **building_01** from the IfcOpenShell
  [analysis-models](https://github.com/IfcOpenShell/analysis-models). This is
  a small building of walls, slabs and beams, with an opening in its roof. It
  has four directions and a factor of 1. Each direction has 867 forces on 12
  members.
- **A portal frame shed.** Its walls and roof are load-transfer surfaces
  between the columns and the eaves beams. It has two directions and a factor
  of 2.52.

| model, load case | CFD force (x, y, z), N | IFC actions, N | ISM reactions, N | imbalance, N |
|---|---|---|---|---|
| building_01, Wind 000 | 9110.6, -7.2, 321.4 | 9110.7, -6.9, 321.1 | -9110.7, 6.9, -321.1 | 1.9e-4 |
| building_01, Wind 090 | 20.0, 9045.8, 608.7 | 20.1, 9046.3, 608.1 | -20.1, -9046.3, -608.1 | 1.2e-4 |
| building_01, Wind 180 | -9102.6, -3.2, 658.1 | -9102.3, -1.9, 656.8 | 9102.3, 1.9, -656.8 | 2.3e-4 |
| building_01, Wind 270 | -1.4, -9083.3, 580.5 | -1.3, -9082.8, 580.0 | 1.3, 9082.8, -580.0 | 1.7e-4 |
| shed, Wind 000 (x 2.52) | 23276.1, -2.4, 23165.1 | 23276.1, -2.4, 23165.1 | -23276.1, 2.4, -23165.1 | 3.3e-3 |
| shed, Wind 090 (x 2.52) | 1.2, 35592.8, 37780.1 | 1.2, 35592.8, 37780.1 | -1.2, -35592.8, -37780.1 | 3.3e-3 |

ISM does a second check in each analysis. It calculates the force and the
moment of the actions in the file by a separate method, and records them in
`load_conversion` in results.json (warning W-LOD-014 if they do not agree).
For building_01, the two methods agree to 4e-4 N and 3e-3 Nm. All load cases
pass.

On the shed, when this was measured, the moment that the solver got was
different from the moment in the file, by 23 kNm and 58 kNm. At that time a
load-transfer surface with more than two supported edges sent each part of its
load to the nearest one. Since 2026-12-30 each part is shared between the
nearest edge and the edge opposite, which keeps the moment. The shed has not
been measured again. Where no supported edge is opposite, the nearest edge
takes the whole of that part. ISM then gives the moment that is lost (warning
W-LOD-019) and allows for it. Thus its check can still find a lost load.

The tool's own check (step 6 of the method) has since run on larger models:

- `harbor-house`, a house of 247 walls, floors and roofs: the forces agreed
  to 3 N in 106 kN, and the moments to the force times 0.004 m.
- `examples/blender/sliver_shell.ifc`, a shell of 420 plates, 386 of them
  8 mm wide, four directions: the solver's loads matched the IFC file and the
  CFD to 0.0002 N.

This work found three conditions that a user must know about:

- A member that the air does not reach gets no wind load. An example is an
  interior wall. The tool finds these members from the geometry and lists
  them (warning W-WND-001).
- A member that stands alone and is narrower than two surface cells may get
  no CFD face. The tool stops with error E-WND-003. Make the cells smaller
  with `--refine`.
- An edge of a load-transfer surface must have a member or a support. If no
  item holds the edge, ISM stops with error E-LOD-014. It does not lose the
  load. On the first run, the foot edges of the shed cladding had this
  problem.

## 2. The approaching wind keeps its profile

In RANS, an atmospheric boundary layer profile can decay along an empty
domain. If it decays, the building gets a different wind from the specified
wind. This test uses the domain of the box without the box (41k cells, z0
0.05 m). The table gives the mean wind speed at probes along the domain, in
m/s. The values are at the cell centres. The centre of the first cell is at
1.67 m.

| height probed, m | x = -45 m (inlet) | 5 m (the building) | 60 m | 150 m (outlet) | spread |
|---|---|---|---|---|---|
| 1 and 2 (first cell) | 16.67 | 16.75 | 16.86 | 16.95 | 1.7% |
| 5 | 21.75 | 21.78 | 21.88 | 22.04 | 1.4% |
| 10 | 24.15 | 24.23 | 24.34 | 24.53 | 1.6% |
| 20 | 27.85 | 27.92 | 28.04 | 28.25 | 1.4% |
| 40 | 31.32 | 31.42 | 31.46 | 31.39 | 0.4% |

With z0 0.05 m, the log law gives 16.7 m/s at 1.67 m. It gives 25.0 m/s at
10 m, and 24.2 m/s at the cell centre of 8.33 m. Thus the pressures can use the
inlet profile as their reference. The tool does this.

Do not use a probe upstream of the building as the reference. The building
slows the air in front of it. At 2H upstream of the box, a probe at roof
height reads 22.8 m/s, not 25.0 m/s. A reference from this probe makes Cp
approximately 17% too large.

## 3. A box against EN 1991-1-4

![Mean Cp on the 10 x 20 x 10 m box, wind along +x from the near left, referred to the inlet's dynamic pressure at 10 m](images/wind_box_000_cp.png)

The box is closed. It is 10 m along the wind, 20 m across the wind and 10 m
high, with z0 0.05 m. The reference for Cp is the mean dynamic pressure of the
inlet at 10 m, which is the height of the box. The table compares the average
Cp in each zone with cpe,10 from EN 1991-1-4:2005, Tables 7.1 and 7.2, with
h/d = 1.

| zone | 0 deg, surfaces 0.21 m | envelope 0-45 deg, surfaces 0.42 m | cpe,10 |
|---|---|---|---|
| A (side wall, front) | -0.70 | -0.68 | -1.20 |
| B (side wall, rest) | -0.46 | -0.45 | -0.80 |
| D (windward wall) | +0.63 | +0.62 | +0.80 |
| E (leeward wall) | -0.26 | -0.44 | -0.50 |
| F (roof, windward corners) | -1.12 | -1.25 | -1.80 |
| G (roof, windward edge) | -1.07 | -0.95 | -1.20 |
| H (roof, middle) | -0.53 | -0.54 | -0.70 |

The code's cpe is the largest value for wind directions within 45 degrees
(EN 1991-1-4 7.1). Thus the table gives the envelope of four runs.

Two more runs checked the sensitivity:

- Standard k-epsilon gave almost the same values.
- Surface cells of half the size increased F by 12%. The other zones changed
  by a few per cent.

All zones are less than cpe,10. The side walls and the roof corners have the
largest differences. Steady RANS with k-epsilon is known to calculate too
little suction at sharp edges. Section 4 shows that this is not the cause
here.

The box is the model of the end-to-end test
`tests/integration/test_wind_openfoam.py`, which runs OpenFOAM on every push
to CI (job `test-openfoam`).

## 4. Against a wind tunnel

![Measured and computed mean Cp, UWO Test 3 IM1 building, UWO angle 90 (wind across the long side)](images/wind_uwo_im_090.png)

The University of Western Ontario (UWO) tested generic low buildings for NIST
(Ho, Surry and Morrish, BLWT-SS20-2003). The published data include the time
series and the statistics of each pressure tap.

This comparison uses Test 3, file IM1:

- The building is 125 x 80 ft (38.1 x 24.4 m) on plan.
- The roof is a gable with a slope of 1/4:12.
- The eaves are at 40 ft (12.19 m).
- The terrain is open country, with a scaled z0 of 0.03 m.
- Two wind angles are compared.

The reference for the tunnel Cp is the mean dynamic pressure at eave height.
The reference for the CFD Cp is the dynamic pressure of the inlet profile at
eave height. Each tap is compared with the nearest CFD face. The nearest face
is not more than 0.17 m from the tap, with a median of 0.09 m.

| surface | UWO 90 deg | CFD | UWO 0 deg | CFD |
|---|---|---|---|---|
| windward wall | +0.53 | +0.52 | +0.61 | +0.61 |
| side walls | -0.44 | -0.53 | -0.33 | -0.39 |
| leeward wall | -0.14 | -0.22 | -0.11 | -0.16 |
| roof, windward half | -0.88 | -0.88 | | |
| roof, leeward half | -0.23 | -0.30 | | |
| roof | | | -0.56 | -0.57 |
| correlation, all 655 taps | 0.978 | | 0.969 | |
| rms difference | 0.11 | | 0.13 | |

![The same at UWO angle 0 (wind along the long side)](images/wind_uwo_im_000.png)

The CFD calculates the mean pressures that the tunnel measured. This includes
the suction at the leading edge of the roof. Where the two are different, the
CFD suction is a little larger.

Thus the CFD does not fail at the edges of the box in section 3. The
difference has a different cause. The code derives cpe,10 from peak pressures,
and the CFD gives mean pressures. These are different quantities. Section 5
measures the difference.

![Mean Cp on the UWO building, CFD, wind from the near left](images/wind_uwo_im_090_cp.png)

![Wind speed at half eave height, seen from above](images/wind_uwo_im_090_plan.png)

![Streamlines released upstream at 0.3 times the eave height](images/wind_uwo_im_090_streamlines.png)

## 5. Peak pressures against mean pressures

Steady RANS gives mean pressures. A static design load needs a peak value. EN
1991-1-4 gets the peak from the peak velocity pressure qp = (1 + 7 Iv) qm. This
covers the gusts in the approaching wind. It does not cover the turbulence
that the building makes where the flow separates.

The UWO time series show the true peaks. Section 4 shows that the CFD means
agree with the tunnel means. Thus this section uses the tunnel means in place
of the CFD means.

For each of the 37 wind angles of IM1:

1. The building is divided into the zones of EN 1991-1-4: roof zones F, G, H
   and I (7.2.3, flat roof with sharp eaves) and wall zones A to E (7.2.2).
   The zones are for the principal wind direction nearest the wind angle.
2. At each instant, the average Cp of each zone is calculated. The weight of
   each tap is the area nearest that tap.
3. The record is divided into 10 parts, and the extreme of each part is found.
   A Gumbel distribution is fitted to the 10 extremes, by the method of
   moments.
4. From this fit, the expected extreme in 10 minutes at full scale is
   calculated. EN 1991-1-4 uses a mean wind over 10 minutes. The full record
   is 0.64 h at full scale.

The table gives the largest values for each wind sector. One sector is the
wind along the ridge (UWO angle 0, plus or minus 45 degrees). The other sector
is the wind across the ridge (90 and 270 degrees, which are the same by
symmetry). The peak is divided by 1 + 7 Iv = 2.165, the value at eave height
for z0 0.03 m. Thus all values in the table are coefficients on qp.

| zone | cpe,10 | mean, along / across | peak, along / across | factor needed, along / across |
|---|---|---|---|---|
| F (roof, windward corners) | -1.80 | -1.32 / -1.39 | -1.46 / -1.45 | 1.10 / 1.04 |
| G (roof, windward edge) | -1.20 | -1.41 / -1.11 | -1.39 / -1.21 | 0.98 / 1.09 |
| H (roof, middle) | -0.70 | -0.73 / -0.83 | -0.82 / -0.82 | 1.13 / 0.98 |
| I (roof, leeward) | -0.20 | -0.40 / -0.36 | -0.40 / -0.34 | 1.01 / 0.95 |
| A (side wall, front) | -1.20 | -0.73 / -0.77 | -0.83 / -0.82 | 1.13 / 1.06 |
| B (side wall, middle) | -0.80 | -0.27 / -0.36 | -0.37 / -0.43 | 1.37 / 1.21 |
| C (side wall, rear) | -0.50 | -0.11 / - | -0.19 / - | 1.68 / - |
| D (windward wall) | +0.71 / +0.73 | +0.68 / +0.60 | +0.80 / +0.67 | 1.18 / 1.12 |
| E (leeward wall) | -0.32 / -0.37 | -0.31 / -0.48 | -0.35 / -0.44 | 1.10 / 0.92 |

The factor needed is the peak divided by the mean. The results are:

- On the roof and on walls A, D and E, mean x qp is not more than 18% less
  than the peak.
- The roof edge and corner zones, where the flow separates, need no larger
  factor than the other zones. Zone F needs 1.04 to 1.10.
- Side wall zones B and C need 1.21 to 1.68. But their coefficients are small,
  and cpe,10 is 2 to 6 times their peak.
- A floor at cpe,10 does not solve the problem. It is still 8-12% less than
  the peak in zones H, D and E with the wind along the ridge.
- The peaks over the full record are approximately 10% larger than the peaks
  over 10 minutes.

On this building, k = 1.2 covers all zones except the side wall zones B and C.
Section 6 tests this on more buildings, and the tool uses k = 1.25 as a
result.

These peaks are averages over a full zone. They apply to frames and to other
members that span a zone. Purlins, cladding and fixings carry load from
smaller areas, and they get larger peaks.

## 6. The peak factor on other buildings

Section 5 finds the peak factor from one building. A different building can
need a different factor. A tool must also know which buildings the factor
applies to. This section does the calibration of section 5 again on six more
buildings from the same UWO/NIST database. It answers two questions:

1. Does the factor that a building needs change with its proportions?
2. Which range of buildings does the calibration cover?

This section uses the wind tunnel data only. It does not run the CFD on the
six buildings. Section 4 shows that the CFD means agree with the tunnel means
for im1.

### The buildings

All seven buildings are closed and low, with a gable roof, in open country
(z0 0.03 m), at a scale of 1:100. The roof slopes are 1/4:12 (1.2 degrees) and
1:12 (4.8 degrees). EN 1991-1-4 7.2.3 gives the flat roof zones for slopes of
less than 5 degrees. Thus all seven roofs use the zones of section 5.

| data set | test | plan (ft) | eave height (ft) | roof slope | h/b |
|---|---|---|---|---|---|
| ou1 | 5 | 160 x 250 | 12 | 1:12 | 0.05-0.07 |
| ii1 | 3 | 80 x 125 | 12 | 1/4:12 | 0.10-0.15 |
| ox1 | 5 | 160 x 250 | 40 | 1:12 | 0.16-0.25 |
| jn1 | 4 | 40 x 62.5 | 12 | 1:12 | 0.19-0.30 |
| ik1 | 3 | 80 x 125 | 24 | 1/4:12 | 0.19-0.30 |
| im1 | 3 | 80 x 125 | 40 | 1/4:12 | 0.32-0.50 |
| jp1 | 4 | 40 x 62.5 | 40 | 1:12 | 0.64-1.00 |

im1 is the building of sections 4 and 5. h/b is the eave height divided by
the long and by the short side of the plan. Thus the buildings cover eave
heights of 3.7 m to 12.2 m, plan sides of 12 m to 76 m, and h/b of 0.05 to
1.0.

Each data set has 37 wind angles, except ox1, which has no file for angle 20.
Each record is 0.64 hours at full scale. The report gives this duration for
every open country test, from a full scale wind speed of 84 mph at roof height
(Ho et al. 2003, section 2.2). Thus the same record length is used for all
seven buildings.

### Method

For EN 1991-1-4, the steps are those of section 5. Each building uses
1 + 7 Iv at its own eave height.

For ASCE 7-22, the steps are the same with the zones of ASCE 7-22 Figure
27.3-1: windward wall WW, leeward wall LW, side walls SW, and roof zones R1 to
R4 (0 to h/2, h/2 to h, h to 2h and more than 2h from the windward edge).
There are three more differences:

- The peak is the expected peak in one hour. ASCE 49 refers peaks to one
  hour.
- The design pressure is Cp G qh, with G = 0.85 for a rigid building. qh is
  the velocity pressure of the 3 s gust at roof height (exposure C).
- Each peak is divided by G qh / qm. qm is the mean dynamic pressure at eave
  height. qh / qm comes from Kz, the Durst ratio 1.52 for open terrain, and a
  log profile with z0 0.03 m.

The roof zones of h/L of 0.5 or less are used for all buildings. jp1 has h/L
of 0.64 and 1.0, where Figure 27.3-1 has fewer roof zones. The factor needed
is the peak of a zone divided by its own mean. Thus it does not use the code's
Cp, but jp1's R1 to R3 are not the code's zones for that building.

The factor needed is the peak divided by the mean, in each sector (wind along
the ridge, wind across the ridge). The tables give the larger of the two
sectors. The counts and percentiles use each sector separately. They use the
main zones only: all zones except EN side wall zones B and C. In those two
zones, the cpe,10 of the code is 2 to 6 times the peak (section 5).

### Results

Factor needed, EN 1991-1-4 (the tool uses k = 1.25):

| set | h/b | F | G | H | I | A | B | C | D | E |
|---|---|---|---|---|---|---|---|---|---|---|
| ou1 | 0.05-0.07 | 1.22 | 0.90 | 0.86 | 0.97 | 1.12 | 1.11 | 1.76 | 0.94 | 1.00 |
| ii1 | 0.10-0.15 | 1.19 | 1.02 | 1.00 | 1.07 | 1.10 | 1.22 | 3.49 | 1.04 | 1.17 |
| ox1 | 0.16-0.25 | 1.04 | 0.89 | 1.00 | 0.84 | 1.03 | 1.01 | 1.08 | 1.17 | 0.84 |
| jn1 | 0.19-0.30 | 1.20 | 1.19 | 1.14 | 1.15 | 1.23 | 1.39 | 3.08 | **1.28** | **1.34** |
| ik1 | 0.19-0.30 | 1.11 | 1.05 | 1.08 | 1.00 | 1.15 | 1.30 | 1.87 | 1.25 | 1.04 |
| im1 | 0.32-0.50 | 1.10 | 1.09 | 1.13 | 1.01 | 1.13 | 1.37 | 1.68 | 1.18 | 1.10 |
| jp1 | 0.64-1.00 | 1.19 | **1.27** | 1.13 | **1.49** | 1.16 | 1.35 | 1.24 | 1.20 | 1.23 |

Factor needed, ASCE 7-22 (the tool uses k = 1.6):

| set | h/b | WW | LW | SW | R1 | R2 | R3 | R4 |
|---|---|---|---|---|---|---|---|---|
| ou1 | 0.05-0.07 | 1.23 | 1.18 | 1.59 | 1.03 | 1.07 | 1.10 | 1.22 |
| ii1 | 0.10-0.15 | 1.23 | 1.40 | **1.76** | 1.14 | 1.22 | 1.54 | 1.26 |
| ox1 | 0.16-0.25 | 1.53 | 1.04 | 1.24 | 1.28 | 1.43 | 1.52 | 1.01 |
| jn1 | 0.19-0.30 | 1.49 | 1.59 | **1.62** | 1.38 | 1.48 | 1.54 | 1.37 |
| ik1 | 0.19-0.30 | **1.61** | 1.33 | 1.53 | 1.32 | 1.45 | 1.56 | 1.27 |
| im1 | 0.32-0.50 | 1.60 | 1.42 | 1.47 | 1.33 | **1.87** | 1.25 | 1.36 |
| jp1 | 0.64-1.00 | 1.57 | **1.61** | 1.53 | 1.42 | **1.86** | **1.85** | - |

Bold values in the main zones are more than the tool's k. EN zones B and C are
not main zones (see Method). jp1 has no R4, because its roof is less than 2h
deep.

Over all buildings, sectors and main zones:

| code | k | cases | cases that need more than k | median | 90th percentile | 95th percentile | largest |
|---|---|---|---|---|---|---|---|
| EN 1991-1-4 | 1.25 | 98 | 4 | 1.06 | 1.21 | 1.25 | 1.49 |
| ASCE 7-22 | 1.6 | 94 | 8 | 1.31 | 1.59 | 1.63 | 1.87 |

With k = 1.2, the value from section 5 alone, 10 of the 98 EN cases need more.

### How accurate one estimate is

The buildings are symmetric about their long axis. Thus wind from angle theta
and wind from 360 - theta must give the same zone peaks. The difference
between the two estimates shows the error in each:

- The 10-minute peaks (EN) of a pair differ by a median of 5% to 6%. In 10% of
  the pairs they differ by 12% to 17%. ox1 is worse (37%), because many of its
  zone coefficients are small.
- The one-hour peaks (ASCE) differ by a median of 6% to 8%.

The factor needed is the largest value over the 9 to 10 angles of a sector.
Thus the errors of each estimate make the factor needed larger, not smaller.

### Findings

- **k = 1.25 is sufficient in 94 of 98 cases.** The four others are jn1 with
  the wind along the ridge (zone E 1.34, zone D 1.28) and jp1 with the wind
  across the ridge (zone G 1.27, zone I 1.49). In these cases the static loads
  are up to 7% less than the zone peak, and 16% less in jp1 zone I.
- **k = 1.6 is sufficient in 86 of 94 cases.** The largest shortfall is 14%
  (1.6 / 1.87), in zone R2 of im1 and jp1.
- **The factor needed does not follow h/b.** The cases that need more than
  1.2 occur at all values of h/b, from 0.07 (ou1) to 1.0 (jp1). jn1 is low,
  with h/b of 0.30 or less. It needs more than jp1, the most slender
  building, in five of the seven main zones.
- **The differences between buildings are of the same size as the error of
  one estimate.** Two estimates of the same peak differ by 12% or more in 10%
  of the mirror pairs.
- **The most slender building has the largest values on the leeward roof**
  (EN I 1.49, ASCE R3 1.85). jp1 is at the edge of the data. No building in
  the database is more slender.

### What this means for the tool

- k = 1.25 (EN) is the 95th percentile of the factor needed. It is the tool's
  choice, not a value of EN 1991-1-4. The report of each run declares it, and
  each load case records it (`BBIM_Wind.PeakFactor`). k = 1.6 (ASCE) is
  approximately the 95th percentile (1.63).
- k is not an upper bound. The engineer must know that some zones of some
  buildings get loads up to 7% (EN) or 14% (ASCE) less than the measured
  peak, and 16% (EN) in the most slender building.
- The calibration covers closed low buildings with a flat or nearly flat
  gable roof (slope of 1:12 or less), in open country. The tool gives warning
  W-WND-005 for a building outside the data: higher than 14.2 m to the top of
  its surfaces (the ridge of ox1), or higher than 1.04 times its narrowest
  plan width (the ridge of jp1 over its 40 ft width).
- No limit inside the data can be justified, because the factor needed does
  not follow h/b.

## What this does not show

- **Small areas.** Sections 5 and 6 calibrate the peak factor on full zones.
  They do not give loads for cladding and fixings. Use the code for these
  items.
- **Steep roofs, open buildings, other terrain.** All the calibration
  buildings are closed, with roofs of 1:12 or less, in open country. The
  suburban data sets of the database were not used. The tool does not warn
  about these conditions; the report's Limits section lists them.
- **Other buildings in the CFD comparison.** The CFD comparison of section 4
  uses one wind tunnel building. Section 6 uses tunnel data only. Tall
  buildings, surrounding buildings and interference are not tested.
- **Asymmetric and torsional load cases** (EN 1991-1-4 7.1.2, ASCE 7-22
  Figure 27.3-8). Each direction gives the full pressure field only.
- **Internal pressure.** The CFD models only the air outside a closed
  building. The tool adds the code's internal pressure as separate load
  cases. The coefficients are the code's for an enclosed building with no
  dominant opening, unless the file gives others. This document does not
  validate them.
- **Friction.** The loads are pressure only. They do not include the friction
  on long surfaces (EN 1991-1-4 5.3(3)).
- **Dynamic response.** The loads are static only. The tool runs a modal
  analysis and gives warning W-WND-007 for a building with a fundamental
  frequency under 1 Hz. It does not calculate the structural factor cs cd
  (EN) or Gf (ASCE), along-wind resonance or vortex shedding.
- **Mesh independence.** One step of surface refinement was tried on the box.
  F increased by 12% between cells of 0.42 m and 0.21 m. There is no full mesh
  study. `--mesh-check` runs the direction of the largest force again with
  cells of half the size, and gives warning W-WND-006 if the force changes by
  more than 5%.
- **Other solvers.** The work uses one CFD code and one family of turbulence
  models.

## Status of CFD in the codes

- EN 1991-1-4 (clause 1.5) permits proven or properly validated numerical
  methods.
- ASCE 7-22 does not list CFD as a procedure. Its commentary on Chapter 31
  requires peer review, and verification and validation, for CFD loads.

This document is the validation that the loads depend on. The engineer must
still do the checks in [What this does not show](#what-this-does-not-show).

## Reproducing this

All results come from `simpleFoam` on 6 processes, with OpenFOAM v2606 in the
container `opencfd/openfoam-run:2606`, under podman on Fedora 43. The ISM
version was 0.3.0.

| result | z0 | turbulence | surface cells | cells |
|---|---|---|---|---|
| UWO comparison, 90 and 0 deg | 0.03 m | realizable k-eps | level 4, 0.26 m | 280k, 286k |
| box, 0 deg, fine | 0.05 m | realizable k-eps | level 4, 0.21 m | 183k |
| box, 0-45 deg envelope | 0.05 m | realizable k-eps | level 3, 0.42 m | 125k-141k |
| box, 0 deg, standard k-eps | 0.05 m | k-epsilon | level 3, 0.42 m | 125k |
| empty domain | 0.05 m | realizable k-eps | none | 41k |
| round trip, building_01 and shed | 0.05 m | realizable k-eps | level 4 | |

The box is `tests/test_data/wind_box.ifc`. To run it with the tool:

    ifc-analysis wind tests/test_data/wind_box.ifc --output box_wind.ifc -d 270 --roughness 0.05

The wind tunnel analysis of sections 4 to 6 (the tap comparison, the zone
peaks, the Gumbel fits and the tables) is not part of ISM. Its scripts, and
the tables and force histories of every run in this document, are in the
[`openfoam-wind`](https://github.com/brunopostle/openfoam-wind) repository (`tools/` and `docs/results/`). The UWO/NIST data
are from NIST (see References). Section 6 downloads seven data sets of 1.2 GB
to 1.9 GB each.

## References

- Ho, T.C.E., Surry, D. and Morrish, D. (2003). *NIST/TTU Cooperative
  Agreement - Windstorm Mitigation Initiative: Wind Tunnel Experiments on
  Generic Low Buildings*. BLWT-SS20-2003, Alan G. Davenport Wind Engineering
  Group, University of Western Ontario.
  [Report](https://www.nist.gov/document/blwt-ss20-2003pdf);
  [data](https://www.nist.gov/el/mssd/nist-aerodynamic-database/university-western-ontario-data-sets).
- EN 1991-1-4:2005, *Eurocode 1: Actions on structures - Part 1-4: General
  actions - Wind actions*. Tables 7.1 and 7.2; 4.5 for the peak velocity
  pressure.
- ASCE/SEI 7-22, *Minimum Design Loads and Associated Criteria for Buildings
  and Other Structures*. Figure 27.3-1.
- Franke, J., Hellsten, A., Schlünzen, H. and Carissimo, B. (2007). *Best
  practice guideline for the CFD simulation of flows in the urban
  environment*. COST Action 732.
- OpenFOAM v2606, OpenCFD Ltd. The case started from its
  `windAroundBuildings` tutorial.
- [IfcOpenShell analysis-models](https://github.com/IfcOpenShell/analysis-models)
  for building_01.
