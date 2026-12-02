---
title: Algorithm
layout: default
nav_order: 2
---

# Algorithm
{: .no_toc }

What the controller computes in every step, and why. The equations follow the code in [`controller.py`](https://github.com/yanlingogo/RTOPF-OFO/blob/main/rtopf_ofo/controller.py) and [`grid.py`](https://github.com/yanlingogo/RTOPF-OFO/blob/main/rtopf_ofo/grid.py).
{: .fs-5 .fw-300 }

1. TOC
{:toc}

## The idea

An optimal power flow (OPF) finds the cheapest generator setpoints that consider all operating limits. Solved offline, it needs the loads in advance and a model that matches the grid: an error in either goes straight into the setpoints.

Online feedback optimization (OFO) runs an optimization algorithm in closed loop with the measurement updated by power flow calculation instead.[^ofo] The setpoints are the inputs $$u$$, the voltages, currents and generator outputs are the outputs $$y = h(u, d)$$, where $$d$$ are the loads. Instead of computing $$h(u,d)$$, the controller **measures** $$y$$. The solved power flow model is used for the calculation of **sensitivities** $$\partial h / \partial u$$. Each OFO step calculates the setpoints for resolving violations, and the next power flow calculation shows what really happened.

<figure>
{% include loop.svg %}
<figcaption>The loop of one step. The loads act on the grid only; the controller sees them through the measurement.</figcaption>
</figure>

## Steps in short

| Step | What happens | Code |
|:--|:--|:--|
| 1 | The loads change. All units share the imbalance, and the grid settles in a new state, which is measured. | `Grid.share_imbalance` |
| 2 | The power flow equations are linearized at the measurement and the Jacobian is factorized. | `linearize`, `jacobian_casadi.jacobians` |
| 3 | The cost gradient and the sensitivities of the outputs rows close their limits are computed. | `_p0_k_sensitivities`, `_row_sensitivities` |
| 4 | A solved QP gives the change of the setpoints. Rows that its solution violates are added, and it is solved again (constraints generation). | `ofo_step` |
| 5 | The grid moves to the new setpoints. | `Grid.apply` |

Function `run_series` repeats these steps. Steps 1 and 5 are the simulated grid; in a real application they would be the measurement system and the generators. Steps 2 to 4 are the controller.

## Notation

The buses are split into the reference bus $$r$$, the **PV** buses, whose unit holds the voltage, and the **PQ** buses. The unit at the reference bus is the slack unit; all other units are the *free* units $$\mathcal F$$.

| Symbol | Meaning | Size in the demo |
|:--|:--|--:|
| $$w = (\Delta V_r,\ \Delta P_{PV},\ \Delta V_{PV})$$ | step of the inputs: voltage set-point of the reference bus, active power setpoints of the free units, voltage setpoints of the PV buses | 1 + 259 + 259 = 519 |
| $$x = (\theta_{\neq r},\ V_{PQ},\ k)$$ | state: angles, PQ voltage magnitudes, imbalance | 1353 + 1094 + 1 = 2448 |
| $$y$$ | network outputs, see [below](#outputs-and-limits) | 5338 |
| $$k$$ | total active power imbalance taken over by the units | 1 |
| $$\alpha_g$$ | share of unit $$g$$ in the imbalance, $$\sum_g \alpha_g = 1$$ | 260 |
| $$P_g$$ | scheduled active power of unit $$g$$ | 260 |
| $$p_g = P_g + \alpha_g k$$ | actual active power of unit $$g$$ | 260 |

Values with a hat, such as $$\hat p$$, $$\hat k$$ or $$\hat y$$, are measured.

## The problem behind the controller

The controller steers the grid toward a solution of the AC OPF. The traditional AC OPF formulation is given below with:

$$
\begin{aligned}
\min_{u}\quad & \Phi = \sum_g \left( c_{2,g}\, p_g^2 + c_{1,g}\, p_g + c_{0,g} \right) \\
\text{s.t.}\quad & \text{AC power flow equations at the present loads} \\
& V_i^{\min} \le V_i \le V_i^{\max}, \qquad \lvert I_{f,\ell} \rvert,\ \lvert I_{t,\ell} \rvert \le I_\ell^{\max} \\
& p_g^{\min} \le p_g \le p_g^{\max}, \qquad q_g^{\min} \le q_g \le q_g^{\max} .
\end{aligned}
$$

Branch limits are current limits: the rating `rateA` of the case file in p.u. is the largest current at both ends.

## Step 1: measurement

### Sharing the imbalance

When the loads change, generation and consumption no longer match. The grid model shares the mismatch among all units (*distributed slack*) instead of giving it to the slack unit. First, every unit keeps its last output as its schedule,

$$
P_g = \min\!\left( \max( p_g^{\text{last}},\ p_g^{\min} ),\ p_g^{\max} \right),
$$

then the unit shares follow from the free capacity in the direction of the imbalance:

$$
\alpha_g = \frac{h_g}{\sum_j h_j}, \qquad
h_g = \begin{cases} p_g^{\max} - P_g & k \ge 0 \quad \text{(generation is missing)} \\ P_g - p_g^{\min} & k < 0 \quad \text{(too much generation)} \end{cases}
$$

The sign of $$k$$ is only known after a power flow. The code runs it with the upward shares and repeats it with the downward shares if $$k < 0$$. If no unit has free capacity, the shares follow $$\max(p_g^{\max}, 0)$$.

Since the schedule of the next step is the actual output of this one, the shared imbalance becomes part of the schedules, and $$k$$ starts at zero again.

### What is measured

Voltage magnitudes and angles of all buses, active and reactive power of all units, the imbalance $$\hat k$$, and the loads at the generator buses, which shift the limits of the net reactive power injection $$q$$ at the PV buses and of the net active and reactive power injections $$p_0$$ and $$q_0$$ at the reference bus. There is no measurement noise. In the simulation, these values come from an AC power flow of the grid, solved with pandapower's `runpp` (Newton–Raphson, tolerance $$10^{-8}$$ MVA, warm-started from the last state). `runpp` supports a distributed slack (`distributed_slack=True`): the `slack_weight` of every unit is set to its share $$\alpha_g$$, so the power flow itself shares the imbalance as described above.

## Step 2: linearization

### Power balance

With $$S_i(\theta, V) = P_i + \mathrm j Q_i$$ the complex power injected at bus $$i$$ by the network equations, $$d^p, d^q$$ the loads and $$a_i$$ the sum of the $$\alpha_g$$ at bus $$i$$, the grid satisfies

$$
\begin{aligned}
P_i(\theta, V) - \textstyle\sum_{g \in i} P_g - a_i\, k + d_i^p &= 0 && \text{at every bus} \\
Q_i(\theta, V) + d_i^q &= 0 && \text{at every PQ bus.}
\end{aligned}
$$

These are as many equations as states $$x$$. Linearized at the measurement:

$$ G_x\, \Delta x + G_w\, w = 0 , $$

$$
G_x = \begin{bmatrix}
\dfrac{\partial P}{\partial \theta_{\neq r}} & \dfrac{\partial P}{\partial V_{PQ}} & -a \\[2ex]
\dfrac{\partial Q_{PQ}}{\partial \theta_{\neq r}} & \dfrac{\partial Q_{PQ}}{\partial V_{PQ}} & 0
\end{bmatrix},
\qquad
G_w = \begin{bmatrix}
\dfrac{\partial P}{\partial V_r} & -C & \dfrac{\partial P}{\partial V_{PV}} \\[2ex]
\dfrac{\partial Q_{PQ}}{\partial V_r} & 0 & \dfrac{\partial Q_{PQ}}{\partial V_{PV}}
\end{bmatrix}.
$$

$$C$$ maps free units to buses. The loads are constants and drop out. The derivatives are the usual complex ones, with $$\boldsymbol V$$ the complex voltages and $$\boldsymbol I = Y \boldsymbol V$$:

$$
\begin{aligned}
\frac{\partial S}{\partial \theta} &= \operatorname{diag}(\boldsymbol V)\, \overline{Y \operatorname{diag}(\mathrm j \boldsymbol V)} + \operatorname{diag}(\overline{\boldsymbol I}) \operatorname{diag}(\mathrm j \boldsymbol V) \\
\frac{\partial S}{\partial V} &= \operatorname{diag}(\boldsymbol V)\, \overline{Y \operatorname{diag}(\boldsymbol V / \lvert \boldsymbol V \rvert)} + \operatorname{diag}(\overline{\boldsymbol I}) \operatorname{diag}(\boldsymbol V / \lvert \boldsymbol V \rvert)
\end{aligned}
$$

$$G_x$$ is sparse and is factorized once per step (`scipy.sparse.linalg.splu`). Eliminating the state gives

$$ \Delta x = -G_x^{-1} G_w\, w . $$

Besides these analytic derivatives, the project can compute the Jacobians by automatic differentiation with [CasADi](https://web.casadi.org/). On a large grid such as case1354 this is even faster per step; only the sparse expression model takes some time to build once per topology. See [below](#hand-written-or-automatic-derivatives).

### Outputs and limits

The network outputs are linearized as $$\Delta y = H_x \Delta x + H_w w$$:

| Output | Buses or branches | Limits | Rows in the demo |
|:--|:--|:--|--:|
| $$V^2$$ | reference and PQ buses | $$(V^{\min})^2,\ (V^{\max})^2$$ | 1095 |
| reactive injection $$q$$ | PV buses | $$q^{\min} - d^q,\ q^{\max} - d^q$$ | 259 |
| $$\lvert I_f \rvert^2,\ \lvert I_t \rvert^2$$ | rated branches | $$\le (I^{\max})^2$$ | 3982 |
| injections $$p_0,\ q_0$$ | reference bus | limits of the slack unit minus the load | 2 |

They have 6694 finite limits. For output row $$i$$ the sensitivity is

$$ S_i = H_{w,i} - H_{x,i}\, G_x^{-1} G_w . $$

### Hand-written or automatic derivatives

By default, $$G_x, G_w, H_x, H_w$$ are assembled from the formulas above. With `OfoParams(jacobian="casadi")`, [CasADi](https://web.casadi.org/) derives them by automatic differentiation instead: the power balance and the outputs are written once as expressions in $$x$$ and $$w$$, and CasADi evaluates their Jacobians at the measurement in every step. Both give the same matrices (differences smaller than $$10^{-12}$$), so the rest of the step is the same. The expressions depend on the topology, so they are built again after every outage or return (about 0.5 s on case1354); after that, the linearization takes about 4 ms per step instead of about 7 ms.

### Adjoint solves

The dense matrix of all $$S_i$$ would cost 519 solves with $$G_x$$ and would hold 5338 × 519 numbers, but only a few hundred rows matter in a step. For these rows, the code solves the adjoint system

$$ G_x^{\mathsf T} z_i = H_{x,i}^{\mathsf T}, \qquad S_i = H_{w,i} - z_i^{\mathsf T} G_w , $$

one solve per row with the existing factorization. The same is done for $$p_0$$ and for the imbalance, which gives $$S_{p_0}$$ and $$S_k = \partial k / \partial w$$.

## Step 3: cost gradient

A step changes the output of a free unit directly and through the imbalance, and the output of the slack unit through $$p_0$$:

$$
\nabla \Phi^{\mathsf T} w = \sum_{g \in \mathcal F} \Phi_g'\, w_g
\;+\; \Big( \sum_{g \in \mathcal F} \alpha_g \Phi_g' \Big)\, S_k\, w
\;+\; \Phi_r'\, S_{p_0}\, w ,
\qquad \Phi_g' = 2 c_{2,g}\, \hat p_g + c_{1,g} .
$$

The last two terms carry the effect of the losses: a voltage step has no direct cost, but it changes the losses, hence $$k$$ and $$p_0$$, and therefore has a gradient.

## Step 4: quadratic program

### Formulation

$$
\begin{aligned}
\min_{w,\, \delta_k,\, s}\quad & w^{\mathsf T} B\, w + 2\, \nabla \Phi^{\mathsf T} w + \rho\, \mathbf 1^{\mathsf T} s \\
\text{s.t.}\quad
& \delta_k = S_k\, w && \text{change of the imbalance} \\
& \underline w \le w \le \overline w && \text{input limits, ramps, voltage step} \\
& w_i = w_j && \text{coupled voltage controllers} \\
& \frac{\sigma_i\, S_i\, w}{c_i} - s_i \le \frac{\sigma_i\,( y_i^{\lim} - \hat y_i )}{c_i} && \text{network limits} \\
& \frac{\sigma_g\,( w_g + \alpha_g \delta_k )}{c_g} - s_g \le \frac{\sigma_g\,( p_g^{\lim} - P_g - \alpha_g \hat k )}{c_g} && \text{unit outputs, } \alpha_g > 0 \\
& s \ge 0
\end{aligned}
$$

$$\sigma = +1$$ for an upper and $$-1$$ for a lower limit; $$c = \max(\lvert y^{\lim} \rvert, 0.01)$$ makes the rows comparable. $$B$$ is diagonal, with $$G$$ for active power and $$G_v$$ for voltages. Gurobi solves the problem.

This is the projected gradient step of Häberle et al.[^haeberle]: without constraints, its solution is

$$ w = -B^{-1} \nabla \Phi , $$

a gradient step with step size $$1/G$$ (or $$1/G_v$$). With constraints, it is the point closest to this step, in the metric $$B$$, that satisfies the limits linearized at the **measured** outputs $$\hat y$$. Here is the feedback: a model error that shifts the outputs does not shift the limits, because the remaining margin $$y^{\lim} - \hat y$$ is measured.

### Hard and soft limits

| Limit | Type | Reason |
|:--|:--|:--|
| setpoints within $$[p^{\min}, p^{\max}]$$ and $$[V^{\min}, V^{\max}]$$ | hard | the controller chooses them |
| ramp: $$\lvert w_g \rvert \le r_g\, \Delta t / 60$$, with $$r_g$$ in p.u. per minute | hard | physical |
| voltage step: $$\lvert w \rvert \le$$ `dv_max` | hard | the linearization is only valid near the measurement |
| voltages, currents, reactive power, $$p_0$$, $$q_0$$, unit outputs | soft, penalty $$\rho$$ | after an outage they can be impossible to meet within one step |

$$\rho$$ is large, so limits normally outweigh cost; an input with a very small effect on a limit may still not be moved for it. If the limits cannot be met in one step, the slack $$s$$ keeps the QP feasible and the step reduces the violation as far as the ramps allow. The next steps continue. Soft limits are also traded against each other: after the [line outage of the demo]({% link demo.md %}#line-outage-1318), the QP accepts a small voltage violation to reduce a large overload faster.

A soft limit is needed for the unit outputs as well, because the share $$\alpha_g k$$ adds to the set-point.

### Coupled voltage controllers

Voltage controllers that are joined by branches with $$\lvert x \rvert < 10^{-3}$$ p.u. hold practically the same node. Different steps would drive large reactive currents between them, so they get the same step: the demo has 17 such groups of 2 to 4 controllers.

### Which rows enter the QP

Only few of the 6694 network limits are close to binding, and each row needs an adjoint solve. The code therefore starts with

- the network rows whose margin $$\sigma (y^{\lim} - \hat y)$$ is below `screen` (violated ones included)
- rows that had to be added in earlier steps of the same segment (`keep`)
- all unit output rows, which need no solve

and then repeats:

1. Solve the QP.
2. Predict **all** outputs for its solution with one forward solve, $$\Delta x = -G_x^{-1} G_w w$$.
3. Add every missing row that is violated by more than $$10^{-7}$$ (scaled). If there is none, stop.

At the end, the solution satisfies the linearized limits of the rows that were left out, so it also solves the QP with all rows. In the first step of the demo, 264 network rows and 518 unit rows grow to 798 rows in 3 solves.

## Step 5: response of the grid

The setpoints $$P + w_P$$ and $$\hat V + w_V$$ are sent to the units. The grid model runs a power flow at the same loads and with the same shares $$\alpha$$. The result is the state of the grid until the next measurement. The slack unit has no input: it keeps its schedule plus its share of $$k$$.

The linear prediction and this response differ by the curvature of the power flow equations, so a limit may be exceeded slightly after a step that met it in the prediction. The next step corrects this.

## When algorithm fails

| Event | Reaction |
|:--|:--|
| The measurement power flow does not converge | keep the setpoints, hold the last converged state, results `NaN` |
| $$G_x$$ is singular | keep the setpoints, `qp_ok = False` |
| Gurobi does not report an optimal or suboptimal solution | keep the setpoints, `qp_ok = False` |
| The power flow after the step does not converge | hold the last converged state, results `NaN` |

A power flow that does not converge from the previous state is first tried again from a DC power flow. `SeriesResult` counts the events in `converged`, `qp_ok` and `qp_infeasible`.

## Parameters

| `OfoParams` | Default | Unit | Meaning |
|:--|--:|:--|:--|
| `G` | 8000 | cost per p.u.² | weight of active power steps; larger values give smaller, slower steps |
| `G_v` | 10⁶ | cost per p.u.² | weight of voltage steps |
| `dv_max` | 0.01 | p.u. | largest voltage step |
| `penalty` | 10⁶ | cost | weight $$\rho$$ of a scaled limit violation |
| `screen` | 0.01 | unit of the row | margin below which a network row is in the first QP |

If steps oscillate, increase `G` and `G_v`. If the controller follows the loads too slowly and ramps are not the reason, decrease them. `screen` only affects the number of solves, not the solution.

## Assumptions and limits

- **Full measurement.** The voltage phasors of all buses and all unit outputs are known without error. A real application would use a state estimation.
- **No delay.** The setpoints act on the loads they were computed for; computing time and communication are not simulated.
- **Reactive power limits are not enforced by the grid.** The power flow keeps a bus at its voltage set-point even if the unit exceeds its reactive power limit. Only the controller brings it back.
- **Steady state.** The grid moves from one power flow solution to the next, without dynamics.
- **Same model twice.** The controller takes line data and limits from the case file, and the pandapower grid is built from the same file. The demo therefore does not test errors of the line data.
- **No proof.** Häberle et al.[^haeberle] prove convergence for their setting, with sufficiently small steps. For this implementation, with ramps, soft limits and moving loads, there is none; the weights are tuned in simulation.

## References

Related work on OFO in power systems: curative actions after outages[^curative] and control of a subtransmission grid.[^subtransmission] The grid model is pandapower.[^pandapower]

[^ofo]: A. Hauswirth, Z. He, S. Bolognani, G. Hug, F. Dörfler, "Optimization algorithms as robust feedback controllers", *Annual Reviews in Control*, vol. 57, 100941, 2024. [doi:10.1016/j.arcontrol.2024.100941](https://doi.org/10.1016/j.arcontrol.2024.100941)

[^haeberle]: V. Häberle, A. Hauswirth, L. Ortmann, S. Bolognani, F. Dörfler, "Non-convex feedback optimization with input and output constraints", *IEEE Control Systems Letters*, vol. 5, no. 1, pp. 343–348, 2021. [doi:10.1109/LCSYS.2020.3002152](https://doi.org/10.1109/LCSYS.2020.3002152)

[^curative]: L. Ortmann, G. Hotz, S. Bolognani, F. Dörfler, "Real-time curative actions for power systems via online feedback optimization", *IEEE Belgrade PowerTech*, 2023. [doi:10.1109/PowerTech55446.2023.10202825](https://doi.org/10.1109/PowerTech55446.2023.10202825)

[^subtransmission]: L. Ortmann, J. Maeght, P. Panciatici, F. Dörfler, S. Bolognani, "Subtransmission grid control via online feedback optimization", *Applied Energy*, vol. 404, 127142, 2026. [doi:10.1016/j.apenergy.2025.127142](https://doi.org/10.1016/j.apenergy.2025.127142)

[^pandapower]: L. Thurner et al., "pandapower – an open-source Python tool for convenient modeling, analysis, and optimization of electric power systems", *IEEE Transactions on Power Systems*, vol. 33, no. 6, pp. 6510–6521, 2018. [doi:10.1109/TPWRS.2018.2829021](https://doi.org/10.1109/TPWRS.2018.2829021)
