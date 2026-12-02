---
title: Demo results
layout: default
nav_order: 3
---

# Demo results
{: .no_toc }

One day on the PEGASE grid with 1354 buses, as computed by [`notebook/demo_case1354.ipynb`](https://github.com/yanlingogo/RTOPF-OFO/blob/main/notebook/demo_case1354.ipynb). The figures and step times are those of the notebook. Numbers that it does not print come from the results `r` of a second run, which reproduced the mean cost and the worst violations.
{: .fs-5 .fw-300 }

1. TOC
{:toc}

## Summary

- **Reliability:** 8640 steps of 10 s, no failed QP and no failed power flow.
- **Speed:** 0.17 s per step (median), at most 0.49 s (1.09 s in the first step).
- **Limits:** outside the three minutes after the line outage, the highest branch loading after a step is 102.1 % (at the load return) and no voltage violation exceeds 0.001 p.u.
- **Hardest event:** the line outage at 13:18 overloads a branch by 55 %. This branch is back below 101 % after 17 steps, all branches after 18 steps, that is after 3 minutes; the ramp limits of the generators set the pace.

## Grid

| Quantity | Value |
|:--|--:|
| Buses | 1354 |
| Generators | 260 |
| Branches | 1991 |
| Loads | 673 |
| Active load of the case | 73 060 MW |
| Reactive load of the case | 13 401 MVAr |

The data are fictitious. All cost curves are linear (from 0.35 to 125 per MWh, all different). The case has no ramp limits; the demo sets 5 % of the maximum output per minute, 0.83 % per step.

## Loads

<figure>
<img src="{{ '/assets/img/load_curve.png' | relative_url }}" alt="Total load of the BPA area over one day, from 5149 MW at night to 7925 MW in the late afternoon">
<figcaption>Load of the Bonneville Power Administration on 6 September 2024, one value every 5 minutes.</figcaption>
</figure>

Only the shape of this curve is used. It is interpolated to 10 s and scaled to a peak of 1; every load of the grid follows it. White noise on each load makes the loads differ. Its standard deviation is $$0.05 / \sqrt{\lvert P \rvert}$$ with $$P$$ in MW, at most 0.02, so small loads are noisier.

Two load jumps are added: at 03:05 all loads drop to 90 %, and at 05:21 they return to 100 %. Both change the total load by about 5000 MW within one step.

<figure>
<img src="{{ '/assets/img/load_events.png' | relative_url }}" alt="Load multipliers of 30 loads over the day with the two jumps; arrows below the time axis mark the load jumps and the outages and returns of the generator, the line and the transformer">
<figcaption>Multipliers of 30 of the 673 loads with the jumps. The arrows mark the events: dashed for a load drop or an outage, solid for a return.</figcaption>
</figure>

## Outages

| Element (row in the case file) | Buses | Size | Out | Back |
|:--|:--|--:|:--|:--|
| generator 159 | 809 | 2000 MW | 07:48 | 09:49 |
| line 830 | 1352 – 1253 | 1480 MVA | 13:18 | 18:34 |
| transformer 1815 | 740 – 1159 | 591 MVA | 16:27 | 20:07 |

The controller is not warned. It knows which elements are in service from the first step after the change, as from a topology processor, and sees the consequences in the measurement. From 16:27 to 18:34, line and transformer are out at the same time.

## Simulation

The setpoints start from an AC OPF at 00:00. This takes 1.1 s and is the only OPF of the day (runtime could different due to CPU model and background usage). From then on, the controller runs in closed loop; `with_outage` gives the grid of each segment between two outages. The parameters are the [defaults]({% link algorithm.md %}#parameters).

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

Every step is far below the control interval of 10 s. The median of 0.17 s consists of the measurement (0.03 s, the power flow of the simulated grid), the sensitivities (0.012 s) and the QP with its adjoint solves (0.137 s).

The QP has a median of 822 rows, of which 518 are unit outputs, instead of the 6694 network limits. 96 % of the steps need one solve, because rows found earlier stay in the QP; the other 4 % need two to four, which take longer. Between the line outage and the transformer outage the QP is larger (median of 950 rows), and the steps take longer than in the rest of the day, as the figure shows.

Step times vary between runs on the same laptop (Apple M3 Pro): the second run had a median of 0.22 s, a maximum of 0.70 s and 1.47 s in the first step.

<!-- {: .note }
One AC OPF takes 1.1 s here and would also fit into 10 s. The reason to use OFO is not the time alone: the OPF needs all loads and a correct model, while OFO uses the measurement. -->

## Active and reactive power

<figure>
<img src="{{ '/assets/img/power.png' | relative_url }}" alt="Active and reactive power of all generators over the day with the load jumps and outages">
<figcaption>Outputs of the 260 generators. Arrows mark the test scenarios.</figcaption>
</figure>

**Few units follow the load.** At any time, a median of 72 % of the units are at their minimum and 18 % at their maximum output: the flat curves. The other 10 %, 28 units, follow the load. Unit 163 moves the most, from 1333 to 4000 MW (light orange curve).

**Load jumps.** All units share the jump at once, in proportion to their free capacity. This is quick but not cheapest, so the following steps shift the power between the units; some outputs need an hour or more.

**Generator outage, 07:48.** Unit 159 ran at 2000 MW. The others take this over in the same instant. After the first step, the highest branch loading is 100.4 %. When the unit returns at 09:49, the simulation puts it at its minimum of 667 MW at once, and it reaches 99 % of its maximum at 10:33.

**Line outage, 13:18.** To relieve the overloaded branches, the controller moves many units away from their cheapest outputs. The cost rises from 1.073 to 1.195 million per hour at step 18 and is 1.113 million after 10 minutes.

**Reactive power.** It follows from the voltage setpoints, which the controller uses against losses and violations. The lower end of the axis belongs to the slack unit: during the recovery at 13:18 it goes down to −1990 MVAr, for about 5 minutes below −500 MVAr. The case gives this unit practically no reactive power limit (±99 999 MVAr), which a real generator would not have.

## Voltages and branch loadings

<figure>
<img src="{{ '/assets/img/voltage_loading.png' | relative_url }}" alt="Voltage magnitudes of all buses between 0.9 and 1.1 p.u. and loadings of all branches, with the limits as dashed lines">
<figcaption>Voltages of the buses with limits 0.9 and 1.1 p.u. (seven buses have 0.7 and 1.3 and are not drawn, their constraints are also in consideration in model), and branch loadings. Arrows as above.</figcaption>
</figure>

**Operation at the limits.** At any time, a median of 10 branches are loaded to at least 99.5 % and 74 buses are within 0.0005 p.u. of 1.1 p.u. That is expected, as the optimum of an OPF lies on its limits. The controller holds them while every load changes in every step.

**Line outage, 13:18.** The loading of branch 831 stands out as a spike to 1.51 that lasts 3 minutes; the [section on this event](#line-outage-1318) shows it step by step. Voltages dip during the recovery: in the 10 minutes after the outage, 375 of these buses drop by more than 0.02 p.u. and one by 0.14 p.u. The lowest voltage reaches its limit of 0.90 p.u. in steps 13 to 16 and is held there. The voltages then return slowly; one hour later the largest remaining drop is 0.02 p.u.

**Other events.** The violations after all eight events are discussed in [the next section](#recovery-after-the-events).

## Recovery after the events

One figure per event, in the order of the day. Each panel shows the elements that exceed their tolerance (1 % for branch currents, 0.001 p.u. for voltages, 5 MW or MVAr for generator outputs) in the state before the first step or in the 32 steps after the event, at most the five with the largest violation; the panel title then gives their total number. Step 0 is the grid before any control action. Dashed: tolerance. Dotted: first step from which **all** elements are within it, also those not drawn. The axis ends at step 6 if the recovery takes at most four steps. Elements are numbered by their row in the case file.

The table counts these elements, gives the mean and the maximum of their peak violations and the steps until all are within the tolerances. No active power limit is violated by more than the tolerance in these windows.

<table class="compact">
<thead>
<tr><th rowspan="2">Event</th><th rowspan="2">Time</th><th colspan="3">Voltage (p.u.)</th><th colspan="3">Branch current (%)</th><th colspan="3">Reactive power (MVAr)</th></tr>
<tr><th>Buses</th><th>Mean (max)</th><th>Steps</th><th>Branches</th><th>Mean (max)</th><th>Steps</th><th>Units</th><th>Mean (max)</th><th>Steps</th></tr>
</thead>
<tbody>
<tr><td>Load drop</td><td>03:05</td><td>87</td><td>0.0043 (0.0091)</td><td>1</td><td>0</td><td>–</td><td>–</td><td>32</td><td>26.4 (79.3)</td><td>1</td></tr>
<tr><td>Load return</td><td>05:21</td><td>0</td><td>–</td><td>–</td><td>1</td><td>5.25 (5.25)</td><td>2</td><td>26</td><td>25.4 (114.6)</td><td>1</td></tr>
<tr><td>Generator outage</td><td>07:48</td><td>2</td><td>0.0011 (0.0011)</td><td>1</td><td>2</td><td>2.06 (2.94)</td><td>1</td><td>8</td><td>21.0 (57.4)</td><td>1</td></tr>
<tr><td>Generator return</td><td>09:49</td><td>0</td><td>–</td><td>–</td><td>1</td><td>2.65 (2.65)</td><td>1</td><td>2</td><td>10.4 (14.7)</td><td>1</td></tr>
<tr><td>Line outage</td><td>13:18</td><td>2</td><td>0.0041 (0.0048)</td><td>17</td><td>5</td><td>17.75 (54.56)</td><td>18</td><td>5</td><td>34.4 (124.9)</td><td>1</td></tr>
<tr><td>Transformer outage</td><td>16:27</td><td>0</td><td>–</td><td>–</td><td>1</td><td>1.46 (1.46)</td><td>2</td><td>3</td><td>24.8 (58.6)</td><td>1</td></tr>
<tr><td>Line return</td><td>18:34</td><td>2</td><td>0.0035 (0.0045)</td><td>1</td><td>0</td><td>–</td><td>–</td><td>2</td><td>25.4 (42.7)</td><td>1</td></tr>
<tr><td>Transformer return</td><td>20:07</td><td>0</td><td>–</td><td>–</td><td>0</td><td>–</td><td>–</td><td>3</td><td>28.5 (68.7)</td><td>1</td></tr>
</tbody>
</table>

In all events but the line outage, every violation is removed within two steps (20 s), the reactive power violations in one step in all eight. The reactive power violations appear because the grid model [does not enforce these limits]({% link algorithm.md %}#assumptions-and-limits): the voltage setpoints stay unchanged until the first step, so the units supply or absorb whatever reactive power they require.

### Load drop, 03:05

<figure>
<img src="{{ '/assets/img/violations_load_drop.png' | relative_url }}" alt="No branch, 87 buses and 32 generators above the tolerance before control, none after one step">
<figcaption>All loads drop to 90 %.</figcaption>
</figure>

All 87 buses are above their upper limit and all 32 units below their lower reactive power limit: with less load, the voltages rise, and the units absorb reactive power to hold their setpoints. This event has the largest voltage violation (0.0091 p.u. at bus 581, which was at its limit of 1.1 p.u. before) and the largest number of violated elements. One step lowers most of the voltage setpoints (209 of 260) and brings all of them back.

### Load return, 05:21

<figure>
<img src="{{ '/assets/img/violations_load_return.png' | relative_url }}" alt="Branch 299 and 26 generators above the tolerance before control, none after two steps">
<figcaption>All loads return to 100 %.</figcaption>
</figure>

The reverse of the load drop: all 26 units exceed their upper reactive power limit, no voltage exceeds the tolerance. Branch 299, which was loaded to 100 % before, is overloaded by 5.3 %. The first step reduces this to 2.1 %, the second to 0.02 %.

### Generator outage, 07:48

<figure>
<img src="{{ '/assets/img/violations_generator_outage.png' | relative_url }}" alt="Branches 299 and 227, buses 878 and 582 and 8 generators above the tolerance before control, none after one step">
<figcaption>Unit 159 (2000 MW) is lost.</figcaption>
</figure>

The other units take over the 2000 MW, which overloads branches 299 and 227. Both were loaded to 100 % before. Two voltages exceed the tolerance only just. Of the eight reactive power violations, four are at the upper and four at the lower limit. One step removes all of them; branch 299 stays at most 0.3 % above its rating for three more steps.

### Generator return, 09:49

<figure>
<img src="{{ '/assets/img/violations_generator_return.png' | relative_url }}" alt="Branch 1202 and generators 213 and 210 above the tolerance before control, none after one step">
<figcaption>Unit 159 returns at its minimum of 667 MW.</figcaption>
</figure>

Unit 159 feeds in 667 MW at once, which overloads branch 1202 by 2.6 %, and units 213 and 210 fall below their lower reactive power limits. One step removes all three violations.

### Line outage, 13:18

<figure>
<img src="{{ '/assets/img/violations_line_outage.png' | relative_url }}" alt="Violations of five branches, two buses and five generators after each control step. Branches are within the tolerance after 18 steps, voltages after 17, generators after 1">
<figcaption>Line 830 is lost: the longest recovery of the day.</figcaption>
</figure>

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

All voltages are within the tolerance from step 17 on, all branch currents from step 18 on. No other element of the grid exceeds its tolerance in this window.

**Branches (left).** Line 830 was loaded to 100 % before the outage. Its loss overloads mainly branch 831 (154.6 %, from bus 1352 to 1046), branch 832 (118 %) and branch 1824 (113 %); branch 297 exceeds the tolerance only just and only before the first step. The overloads fall together: branch 832 is within the tolerance after 9 steps, branch 1824 after 11 and branch 831, which starts three times as high, after 17. Branch 831 loses about 3.2 percentage points per step, in almost equal steps, because of the ramp limits: in the four steps examined (1, 4, 9 and 11), between 154 and 219 of the 259 controllable units move by exactly the 0.83 % of their maximum output that a step allows. Faster ramps would therefore shorten the recovery more than another step weight. Branch 1868 is not overloaded by the outage itself but only during the recovery. It exceeds its limit from step 11 on, reaches 102.0 % in step 17 and is the last branch above 101 %. It sets the recovery time of 18 steps, although branch 831 is relieved one step earlier.

**Voltages (middle).** Neither bus violates its limit before the first step; the largest voltage violation of the grid is then 0.0002 p.u., below the tolerance. The violations appear during the recovery and alternate between the two buses: bus 944 is 0.0033 to 0.0034 p.u. above 1.1 p.u. in steps 1 to 8 and 14 to 16, bus 868 mainly in steps 9 and 11 (0.0045 and 0.0048 p.u.). This is **not** an error of the linearization: in the four steps examined, the QP predicts the voltages of both buses to about 0.0001 p.u. (bus 944 in step 1: 1.1034 p.u. predicted and actual). All limits cannot be met at once, so the [soft limits]({% link algorithm.md %}#hard-and-soft-limits) trade them: a voltage slightly above 1.1 p.u. at these two buses allows a larger reduction of the overload. Once this is no longer needed, the voltages return to the limit: a last excess of 0.0008 p.u. at bus 944 in step 18 is below the tolerance.

**Generators (right).** Right after the outage, five units exceed their reactive power limits, unit 157 at bus 793 by 125 MVAr, four at the upper and one at the lower limit. One step of the setpoints removes all five violations; the excess that remains in the following steps is below 1 MVAr. No active power limit is violated by more than the tolerance.

### Transformer outage, 16:27

<figure>
<img src="{{ '/assets/img/violations_transformer_outage.png' | relative_url }}" alt="Branch 1814 and three generators above the tolerance before control, none after two steps">
<figcaption>Transformer 1815 is lost while line 830 is still out.</figcaption>
</figure>

Branch 1814 connects the same buses (740 and 1159) as the lost transformer. Its loading jumps from 73.8 % to 101.5 % and falls to 101.3 % and 100.98 % in the first two steps, so it is just within the tolerance after step 2 and at its rating after step 5. Three units exceed their upper reactive power limit, unit 138 by 59 MVAr.

### Line return, 18:34

<figure>
<img src="{{ '/assets/img/violations_line_return.png' | relative_url }}" alt="Buses 868 and 273 and generators 157 and 50 above the tolerance before control, none after one step">
<figcaption>Line 830 returns.</figcaption>
</figure>

The return is much milder than the outage: no branch is overloaded by more than 0.4 %. Bus 868, already at its limit, rises to 1.1045 p.u. and bus 273 to 1.1024 p.u. Unit 157, which the outage had driven above its upper reactive power limit, is now below the lower one, by 43 MVAr. One step removes all four violations.

### Transformer return, 20:07

<figure>
<img src="{{ '/assets/img/violations_transformer_return.png' | relative_url }}" alt="Three generators above the tolerance before control, none after one step">
<figcaption>Transformer 1815 returns.</figcaption>
</figure>

No branch and no voltage exceeds its tolerance. Unit 138, above its upper reactive power limit after the outage, is now 69 MVAr below the lower one; units 162 and 50 violate theirs by 9 and 7 MVAr. One step removes all three.

## What the demo does not show

- **Distance to the optimum.** Finding the exact optimum is not a goal of the project. The controller keeps the limits and moves toward lower cost; its cost is not compared with an AC OPF in every step.
- **Errors.** The controller has the exact line data and perfect measurements. Robustness against model errors, noise, bad data or delays is not tested.
- **Test scenarios.** Under all the selected scenarios, the violations are removed, and power flow model remains converged. But the robustness is not proved, the success recovery also strongly depends on the contingency severity.
- **Dynamics.** Jumps of 5000 MW and the loss of 2000 MW are compensated instantly. Frequency and protection are not modelled.
- **Variety.** One load curve, one noise seed and one set of outages, which were chosen for a reference run.

## Run it yourself

See [Home]({% link index.md %}#run-the-demo-notebook). Set `N_STEPS = 60` for a quick test. An event is plotted only if the run covers the 32 steps after it. Step times depend on the machine.
