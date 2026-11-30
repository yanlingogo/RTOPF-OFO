# RTOPF-OFO

Real-time optimal power flow (OPF) by online feedback optimization (OFO), demonstrated on the PEGASE 1354-bus grid in a
24-hour simulation with changing loads, two load jumps and outages of a generator, a line and a transformer.

## Requirements

- [uv](https://docs.astral.sh/uv/), which installs Python (3.11 to 3.14) and all packages
- a Gurobi 13 license that is valid for your use. The size-limited license that comes with `gurobipy` is **not** enough:
  cell 4 stops with `Model too large for size-limited license`. The notebook contains the results of a full run, so they
  can be read without a license.

## Run the demo

    uv sync

Open `notebook/demo_case1354.ipynb` with `.venv` as the kernel (in VS Code: *Select Kernel* > *Python Environments*), and
run the cells in order. Without VS Code:

    uv run --with jupyterlab jupyter lab notebook/demo_case1354.ipynb

The full day (8640 steps of 10 s) takes about 40 minutes on a laptop. For a quick test of the first 10 minutes, set
`N_STEPS = 60` in cell 4; cell 8 shows the recovery after the line outage at 13:18 and needs `N_STEPS >= 4820`.
Cells are counted from 0.

## Documentation

**<https://yanlin-kit-iaioc.github.io/RTOPF-OFO/>** explains the
[algorithm](https://yanlin-kit-iaioc.github.io/RTOPF-OFO/algorithm.html) and the
[results of the demo](https://yanlin-kit-iaioc.github.io/RTOPF-OFO/demo.html). Its source is in `docs/`; preview (Ruby 3 and Bundler):

    cd docs
    bundle install
    bundle exec jekyll serve

After a new run of the notebook, update its figures with `python docs/extract_figures.py`.

## Structure

- `rtopf_ofo/grid.py`: the simulated grid in pandapower; power flow with distributed slack (`share_imbalance`:
  measurement at the new loads, `apply`: response to the set-points)
- `rtopf_ofo/controller.py`: the controller; sensitivities at the measured state and the quadratic program (`ofo_step`).
  It never runs a power flow.
- `rtopf_ofo/series.py`: the loop of both over a load series
- `rtopf_ofo/scenario.py`: load profiles; `rtopf_ofo/opf.py`: the AC OPF for the start point at 00:00
- `case/`: grid and load data

## Data

- `pglib_opf_case1354_pegase.m`: [PGLib-OPF](https://github.com/power-grid-lib/pglib-opf) v23.07, CC BY 4.0; authors and
  references in the file header. The data are fictitious.
- `bpa_load_2024-09-06.csv`: total load published by the Bonneville Power Administration; source in the file header

## License

MIT, see [LICENSE](LICENSE). The data in `case/` keep their own terms, see above. The KIT logo
(`docs/assets/img/kit_logo_en.svg`) is a protected mark and is not covered by the MIT License.

## Limits

- One unit per bus, all units in service at the start, quadratic cost rows; `load_grid` raises an error otherwise.
- The slack unit cannot be taken out of service.
- The controller takes line data and limits from the case file; the pandapower net is the simulated grid.
