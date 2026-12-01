---
title: Home
layout: home
nav_order: 1
---

# RTOPF-OFO

Real-time optimal power flow (OPF) by online feedback optimization (OFO), in Python.
{: .fs-6 .fw-300 }

[Algorithm]({% link algorithm.md %}){: .btn .btn-primary .mr-2 }
[Demo results]({% link demo.md %}){: .btn .mr-2 }
[Source code](https://github.com/yanlingogo/RTOPF-OFO){: .btn }

---

RTOPF-OFO controls the active power and voltage set-points of all generators of a transmission grid so that the operating
cost falls and voltages, branch currents and generator outputs return to their limits. Every 10 s it measures the grid,
linearizes the AC power flow equations at the measured state and solves one quadratic program (QP). It does not forecast
the loads and does not solve a power flow or an AC OPF while it runs. The grid is simulated with
[pandapower](https://www.pandapower.org/).

The demo runs the controller for one day on the PEGASE grid (1354 buses, 260 generators, 1991 branches), with changing
loads, two load jumps and outages of a generator, a line and a transformer:

- 8640 control steps, no failed QP and no failed power flow
- 0.17 s per step (median), at most 0.49 s (1.09 s in the first step), for a control interval of 10 s
- the largest branch overload, 55 % after the line outage, is down to less than 1 % after 17 steps, and all branches are
  below 1 % overload after 18 steps (3 minutes)

## Installation

You need

- [uv](https://docs.astral.sh/uv/), which installs Python (3.11 to 3.14) and all packages
- a **Gurobi 13 license** that is valid for your use

```sh
git clone https://github.com/yanlingogo/RTOPF-OFO.git
cd RTOPF-OFO
uv sync
```

{: .important }
The size-limited license that comes with `gurobipy` is too small for the 1354-bus grid. The first QP then stops with
`Model too large for size-limited license`; a wrong license path gives `Unable to open Gurobi license file`. Academic
users can get a license from [Gurobi](https://www.gurobi.com/academia/academic-program-and-licenses/) free of charge.

## Quick start

Five minutes of rising load, from the repository root (about 15 s):

```python
import numpy as np
from rtopf_ofo.controller import OfoParams
from rtopf_ofo.grid import load_grid
from rtopf_ofo.opf import solve_opf
from rtopf_ofo.series import run_series

grid = load_grid("case/pglib_opf_case1354_pegase.m")

# loads in p.u., one column per instant: all loads rise from 74 % to 76 % within 5 minutes
t = np.arange(31) * 10.0
scale = np.linspace(0.74, 0.76, len(t))
pd = np.outer(grid.net.load.p_mw / grid.baseMVA, scale)
qd = np.outer(grid.net.load.q_mvar / grid.baseMVA, scale)

start, cost, seconds = solve_opf(grid, pd[:, 0], qd[:, 0])
result = run_series(grid, pd, qd, t, OfoParams(), start)

print(f"cost {cost:,.0f} at the start, {result.f[-1]:,.0f} at the end")
print(f"highest branch loading {100 * np.nanmax(result.loading):.1f} %")
```

Save it as `quickstart.py` and run `uv run python quickstart.py`. It prints

```text
cost 822,051 at the start, 850,202 at the end
highest branch loading 100.0 %
```

The case file has no ramp limits, so generators are not ramp limited here. The demo sets them in `grid.unit_ramp`
(p.u. per minute).

## Run the demo notebook

```sh
uv run --with jupyterlab jupyter lab notebook/demo_case1354.ipynb
```

In VS Code, open the notebook and select `.venv` as the kernel. The full day takes about 40 minutes on a laptop; set
`N_STEPS = 60` in the simulation cell for the first 10 minutes only. The notebook in the repository contains the results
of a full run, so you can read it without a Gurobi license. The [demo page]({% link demo.md %}) explains them.

## Main functions

| Function | Module | Task |
|:--|:--|:--|
| `load_grid(path)` | `grid` | read a MATPOWER case, return a `Grid` |
| `Grid.with_outage(gens, branches)` | `grid` | copy of the grid with elements out of service (0-based case rows) |
| `Grid.share_imbalance(state, pd, qd)` | `grid` | measurement at new loads, imbalance shared by all units |
| `Grid.apply(meas, step)` | `grid` | response of the simulated grid to new set-points |
| `ofo_step(grid, meas, params, dt)` | `controller` | one controller step, returns the set-points |
| `OfoParams` | `controller` | controller parameters, see [Algorithm]({% link algorithm.md %}#parameters) |
| `run_series(grid, pd, qd, t, params, start)` | `series` | closed loop over a load series, returns a `SeriesResult` |
| `join_runs(a, b)` | `series` | join two consecutive runs, e.g. before and after an outage |
| `base_profile`, `load_profiles`, `event_multiplier`, `scale_loads` | `scenario` | load curves of the demo |
| `solve_opf(grid, pd, qd)` | `opf` | AC OPF with pandapower, used for the start point |

All quantities are in p.u. on the base power of the case (100 MVA in the demo), angles in rad, times in s. Costs are in
the currency of the case file per hour.

{: .note }
Importing `rtopf_ofo.opf` replaces `lil_matrix` in pandapower's OPF constraints with a faster assembly, for the whole
Python process.

## Use your own grid

`load_grid` reads a MATPOWER case file. It raises an error unless the case has

- exactly one reference bus
- all units in service, with `qmin < qmax`
- at most one unit per bus
- quadratic cost rows (`model = 2`, `NCOST = 3`)

The slack unit cannot be taken out of service. Pass your loads to `run_series` as arrays with one row per load (the order
of `grid.net.load`) and one column per instant.

## Data

- `case/pglib_opf_case1354_pegase.m`: [PGLib-OPF](https://github.com/power-grid-lib/pglib-opf) v23.07, CC BY 4.0. The data
  are fictitious; authors and references are in the file header.
- `case/bpa_load_2024-09-06.csv`: total load published by the Bonneville Power Administration; source in the file header.

## License

The code is released under the [MIT License](https://github.com/yanlingogo/RTOPF-OFO/blob/main/LICENSE). The data in
`case/` keep their own terms, see above. The KIT logo is a protected mark of the Karlsruhe
Institute of Technology and is not covered by the MIT License. Gurobi is commercial software with its own license.

## Questions and contributions

Report bugs and ask questions in the [issue tracker](https://github.com/yanlingogo/RTOPF-OFO/issues). For a bug,
include the script or notebook cell, the full error message and the output of `uv pip list`.
