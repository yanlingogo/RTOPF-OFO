---
title: Demo results
layout: default
nav_order: 3
---

# Demo results
{: .no_toc }

One day on the PEGASE grid with 1354 buses, as computed by
[`notebook/demo_case1354.ipynb`](https://github.com/yanlingogo/RTOPF-OFO/blob/main/notebook/demo_case1354.ipynb).
The figures and step times are those of the notebook. Numbers that it does not print come from the results `r` of a second run,
which reproduced the mean cost and the worst violations.
{: .fs-5 .fw-300 }

1. TOC
{:toc}

## Summary

- **Reliability:** 8640 steps of 10 s, no failed QP and no failed power flow.
- **Speed:** 0.17 s per step (median), at most 0.49 s (1.09 s in the first step).
- **Limits:** outside the three minutes after the line outage, the highest branch loading after a step is 102.1 % (at the
  load return) and no voltage violation exceeds 0.001 p.u.
- **Hardest event:** the line outage at 13:18 overloads a branch by 55 %. This branch is back below 101 % after 17 steps, all
  branches after 18 steps, that is after 3 minutes; the ramp limits of the generators set the pace.

## Grid

| Quantity | Value |
|:--|--:|
| Buses | 1354 |
| Generators | 260 |
| Branches | 1991 |
| Loads | 673 |
| Active load of the case | 73 060 MW |
| Reactive load of the case | 13 401 MVAr |

The data are fictitious. All cost curves are linear (from 0.35 to 125 per MWh, all different). The case has no ramp
limits; the demo sets 5 % of the maximum output per minute, 0.83 % per step.

## Loads

<figure>
<img src="{{ '/assets/img/load_curve.png' | relative_url }}" alt="Total load of the BPA area over one day, from 5149 MW at night to 7925 MW in the late afternoon">
<figcaption>Load of the Bonneville Power Administration on 6 September 2024, one value every 5 minutes.</figcaption>
</figure>

Only the shape of this curve is used. It is interpolated to 10 s and scaled to a peak of 1; every load of the grid follows
it. White noise on each load makes the loads differ. Its standard deviation is $$0.05 / \sqrt{\lvert P \rvert}$$ with
$$P$$ in MW, at most 0.02, so small loads are noisier.

Two load jumps are added: at 03:05 all loads drop to 90 %, and at 05:21 they return to 100 %. Both change the total load by
about 5000 MW within one step.

<figure>
<img src="{{ '/assets/img/load_events.png' | relative_url }}" alt="Load multipliers of 30 loads over the day with the two jumps; arrows below the time axis mark the load jumps and the outages and returns of the generator, the line and the transformer">
<figcaption>Multipliers of 30 of the 673 loads with the jumps. The arrows mark the events: dashed for a load drop or an
outage, solid for a return.</figcaption>
</figure>

## Outages

| Element (row in the case file) | Buses | Size | Out | Back |
|:--|:--|--:|:--|:--|
| generator 159 | 809 | 2000 MW | 07:48 | 09:49 |
| line 830 | 1352 – 1253 | 1480 MVA | 13:18 | 18:34 |
| transformer 1815 | 740 – 1159 | 591 MVA | 16:27 | 20:07 |

The controller is not warned. It knows which elements are in service from the first step after the change, as from a
topology processor, and sees the consequences in the measurement. From 16:27 to 18:34, line and transformer are out at the
same time.

## Simulation

The set-points start from an AC OPF at 00:00. This takes 1.1 s and is the only OPF of the day. From then on, the
controller runs in closed loop; `with_outage` gives the grid of each segment between two outages. The parameters are the
[defaults]({% link algorithm.md %}#parameters).

```text
AC OPF at 00:00: cost 823,287, 1.1 s
8640 steps: 0 power flows failed, 0 QPs failed, mean cost 955,372
worst |V| violation 0.0048 p.u., highest branch loading 151.0 %, median step time 0.17 s
```

The last line covers the states **after** a step. Before the first step after the line outage, the loading is 154.6 %.

## Time per step

<figure>
<img src="{{ '/assets/img/runtime.png' | relative_url }}" alt="Time per step on a logarithmic axis: the steps lie between 0.1 and 0.5 s, except for the first one at 1.1 s, the AC OPF at 1.1 s, the control interval at 10 s">
<figcaption>Time of every step on a laptop, compared with one AC OPF and the control interval.</figcaption>
</figure>

Every step is far below the control interval of 10 s. The median of 0.17 s consists of the measurement (0.03 s, the power
flow of the simulated grid), the sensitivities (0.012 s) and the QP with its adjoint solves (0.137 s).

The QP has a median of 822 rows, of which 518 are unit outputs, instead of the 6694 network limits. 96 % of the steps need
one solve, because rows found earlier stay in the QP; the other 4 % need two to four, which take longer. Between the line
outage and the transformer outage the QP is larger (median of 950 rows), and the steps take longer than in the rest of the
day, as the figure shows.

Step times vary between runs on the same laptop (Apple M3 Pro): the second run had a median of 0.22 s, a maximum of 0.70 s and
1.47 s in the first step.

{: .note }
One AC OPF takes 1.1 s here and would also fit into 10 s. The reason to use OFO is not the time alone: the OPF needs all
loads and a correct model, while OFO uses the measurement.

## Active and reactive power

<figure>
<img src="{{ '/assets/img/power.png' | relative_url }}" alt="Active and reactive power of all generators over the day with the load jumps and outages">
<figcaption>Outputs of the 260 generators. Arrows as above.</figcaption>
</figure>

**Few units follow the load.** At any time, a median of 72 % of the units are at their minimum and 18 % at their maximum
output: the flat curves. The other 10 %, 28 units, follow the load. Unit 163 moves the most, from 1333 to 4000 MW (light
orange curve).

**Load jumps.** All units share the jump at once, in proportion to their free capacity. This is quick
but not cheapest, so the following steps shift the power between the units; some outputs need an hour or more.

**Generator outage, 07:48.** Unit 159 ran at 2000 MW. The others take this over in the same instant. After the first
step, the highest branch loading is 100.4 %. When the unit returns at 09:49, the simulation puts it
at its minimum of 667 MW at once, and it reaches 99 % of its maximum at 10:33.

**Line outage, 13:18.** To relieve the overloaded branches, the controller moves many units away from their cheapest
outputs. The cost rises from 1.073 to 1.195 million per hour at step 18 and is 1.113 million after 10 minutes.

**Reactive power.** It follows from the voltage set-points, which the controller uses against losses and violations. The
lower end of the axis belongs to the slack unit: during the recovery at 13:18 it goes down to −1990 MVAr, for about 5
minutes below −500 MVAr. The case gives this unit practically no reactive power limit
(±99 999 MVAr), which a real generator would not have.

## Voltages and branch loadings

<figure>
<img src="{{ '/assets/img/voltage_loading.png' | relative_url }}" alt="Voltage magnitudes of all buses between 0.9 and 1.1 p.u. and loadings of all branches, with the limits as dashed lines">
<figcaption>Voltages of the buses with limits 0.9 and 1.1 p.u. (seven buses have 0.7 and 1.3 and are not drawn), and
branch loadings. Arrows as above.</figcaption>
</figure>

**Operation at the limits.** At any time, a median of 10 branches are loaded to at least 99.5 % and 74 buses are within
0.0005 p.u. of 1.1 p.u. That is expected, as the optimum of an OPF lies on its limits. The controller holds them while
every load changes in every step.

**Line outage, 13:18.** The loading of branch 831 stands out as a spike to 1.51 that lasts 3 minutes; the
[last section](#recovery-after-the-line-outage) shows it step by step. Voltages dip during the recovery: in the 10 minutes
after the outage, 375 of these buses drop by more than 0.02 p.u. and one by 0.14 p.u. The lowest voltage reaches its limit of 0.90 p.u. in
steps 13 to 16 and is held there. The voltages then return slowly; one hour later the largest remaining drop is 0.02 p.u.

**Other events.** The state before the controller reacts and the state after its first step:

| Event | Branch loading before → after | Voltage violation before → after (p.u.) | Generator violation before → after (MW or MVAr) |
|:--|--:|--:|--:|
| load drop 03:05 | 95.6 → 97.3 % | 0.0091 → 0.0001 | 79 → 0.3 |
| load return 05:21 | 105.3 → 102.1 % | 0 → 0 | 115 → 0.4 |
| generator outage 07:48 | 102.9 → 100.4 % | 0.0011 → 0.0001 | 57 → 0.7 |
| generator return 09:49 | 102.7 → 100.0 % | 0.0002 → 0 | 15 → 0.1 |
| **line outage 13:18** | **154.6 → 151.0 %** | **0.0002 → 0.0034** | **125 → 0.8** |
| transformer outage 16:27 | 101.5 → 101.3 % | 0.0005 → 0 | 59 → 0.2 |
| line return 18:34 | 100.4 → 100.1 % | 0.0045 → 0 | 43 → 0 |
| transformer return 20:07 | 100.4 → 100.0 % | 0.0002 → 0 | 69 → 0 |

After every event but the line outage, one step leaves at most 2.1 % overload, and two steps less than 1 %.

## Recovery after the line outage

<figure>
<img src="{{ '/assets/img/line_outage.png' | relative_url }}" alt="Violations of five branches, two buses and five generators after each control step. Branches are within the tolerance after 18 steps, voltages after 17, generators after 1">
<figcaption>All elements above the tolerance after the outage. Step 0 is the grid before any control action. Dashed:
tolerance (1 %, 0.001 p.u., 5 MW or MVAr). Dotted: first step from which all elements are within it.</figcaption>
</figure>

The figure shows every element that exceeds its tolerance at least once in the state before control or in the 32 steps after
the outage, one curve per element. Elements are numbered by their row in the case file.

| Limit | Element | Largest violation | In step | Above tolerance in steps |
|:--|:--|--:|--:|:--|
| Branch current | branch 831 | 54.6 % | 0 | 0 – 16 |
| | branch 832 | 18.4 % | 0 | 0 – 8 |
| | branch 1824 | 12.7 % | 0 | 0 – 10 |
| | branch 1868 | 2.0 % | 17 | 15 – 17 |
| | branch 297 | 1.004 % | 0 | 0 |
| Voltage | bus 868 | 0.0048 p.u. | 11 | 7, 9, 11 |
| | bus 944 | 0.0034 p.u. | 1 | 1 – 8, 14 – 16 |
| Generator output | unit 157 | 124.9 MVAr | 0 | 0 |
| | unit 167 | 21.1 MVAr | 0 | 0 |
| | unit 231 | 9.9 MVAr | 0 | 0 |
| | unit 176 | 9.2 MVAr | 0 | 0 |
| | unit 57 | 7.2 MVAr | 0 | 0 |

All voltages are within the tolerance from step 17 on, all branch currents from step 18 on. No other element of the grid exceeds
its tolerance in this window.

**Branches (left).** Line 830 was loaded to 100 % before the outage. Its loss overloads mainly branch 831 (154.6 %, from bus
1352 to 1046), branch 832 (118 %) and branch 1824 (113 %); branch 297 exceeds the tolerance only just and only before the first
step. The overloads fall together: branch 832 is within the tolerance after 9 steps, branch 1824 after 11 and branch 831, which
starts three times as high, after 17. Branch 831 loses about 3.2 percentage points per step, in almost equal steps, because of
the ramp limits: in the four steps examined (1, 4, 9 and 11), between 154 and 219 of the 259 controllable units move by exactly
the 0.83 % of their maximum output that a step allows. Faster ramps would therefore shorten the recovery more than another
step weight. Branch 1868 is not overloaded by the outage itself but only during the recovery. It exceeds its limit from step 11
on, reaches 102.0 % in step 17 and is the last branch above 101 %. It sets the recovery time of 18 steps, although branch 831
is relieved one step earlier.

**Voltages (middle).** Neither bus violates its limit before the first step; the largest voltage violation of the grid is
then 0.0002 p.u., below the tolerance. The violations appear during the recovery and alternate between the two buses: bus 944
is 0.0033 to 0.0034 p.u. above 1.1 p.u. in steps 1 to 8 and 14 to 16, bus 868 mainly in steps 9 and 11 (0.0045 and 0.0048 p.u.).
This is **not** an error of the linearization: in the four steps examined, the QP predicts the voltages of both buses to about
0.0001 p.u. (bus 944 in step 1: 1.1034 p.u. predicted and actual). All limits cannot be met at once, so the
[soft limits]({% link algorithm.md %}#hard-and-soft-limits) trade them: a voltage slightly above 1.1 p.u. at these two buses
allows a larger reduction of the overload. Once this is no longer needed, the voltages return to the limit: a last excess of
0.0008 p.u. at bus 944 in step 18 is below the tolerance.

**Generators (right).** Right after the outage, five units exceed their reactive power limits, unit 157 at bus 793 by 125 MVAr,
because the grid model [does not enforce these limits]({% link algorithm.md %}#assumptions-and-limits). One step of the
set-points removes all five violations; the excess that remains in the following steps is below 1 MVAr. No active power limit is
violated by more than the tolerance.

## What the demo does not show

- **Distance to the optimum.** Finding the exact optimum is not a goal of the project. The controller keeps the limits and
  moves toward lower cost; its cost is not compared with an AC OPF in every step.
- **Errors.** The controller has the exact line data and perfect measurements. Robustness against model errors, noise,
  bad data or delays is not tested.
- **Dynamics.** Jumps of 5000 MW and the loss of 2000 MW are compensated instantly. Frequency and protection are not
  modelled.
- **Variety.** One load curve, one noise seed and one set of outages, which were chosen for a reference run.

## Run it yourself

See [Home]({% link index.md %}#run-the-demo-notebook). Set `N_STEPS = 60` for a quick test; the section on the line
outage needs `N_STEPS >= 4820`. Step times depend on the machine.
