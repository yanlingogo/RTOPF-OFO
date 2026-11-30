"""Time-series runner: one measurement / OFO step / plant response per instant."""
from __future__ import annotations

import time
from dataclasses import dataclass, fields

import numpy as np

from .controller import OfoParams, ofo_step
from .grid import GridState


@dataclass
class SeriesResult:
    """Per-step arrays of one ``run_series`` call.

    Matrices have one column per step, in the same order as ``t``.
    """
    t: np.ndarray
    f: np.ndarray
    p0: np.ndarray
    k: np.ndarray
    vviol: np.ndarray
    iviol: np.ndarray
    gviol: np.ndarray
    vviol_before: np.ndarray
    iviol_before: np.ndarray
    gviol_before: np.ndarray
    vm: np.ndarray
    vm_before: np.ndarray
    loading: np.ndarray
    loading_before: np.ndarray
    pg: np.ndarray
    pg_before: np.ndarray
    qg: np.ndarray
    qg_before: np.ndarray
    vset: np.ndarray
    converged: np.ndarray
    qp_ok: np.ndarray
    fallback: np.ndarray
    qp_infeasible: np.ndarray
    qp_solves: np.ndarray
    qp_rows: np.ndarray
    qp_slack: np.ndarray
    nr_iters: np.ndarray
    t_step: np.ndarray
    t_measure: np.ndarray
    t_sens: np.ndarray
    t_qp: np.ndarray
    end_state: GridState


def run_series(grid, pd, qd, t, params: OfoParams, start: GridState, progress=None) -> SeriesResult:
    """Run one OFO step per instant from a bus-level start state.

    ``pd`` and ``qd`` are per-load p.u. arrays with one column per instant
    (including the initial instant); ``t`` holds the instant times in seconds.
    """
    pd = np.asarray(pd, dtype=float)
    qd = np.asarray(qd, dtype=float)
    if pd.ndim == 1:
        pd = pd.reshape(-1, 1)
    if qd.ndim == 1:
        qd = qd.reshape(-1, 1)
    t = np.asarray(t, dtype=float)
    n_instants = len(t)
    if n_instants < 2:
        raise ValueError("t must contain at least two instants")
    if pd.shape[1] != n_instants or qd.shape[1] != n_instants:
        raise ValueError("pd and qd must have one column per instant")
    if pd.shape != qd.shape:
        raise ValueError("pd and qd must have the same shape")
    if start is None:
        raise ValueError("start is required")

    n_steps = n_instants - 1
    nb = grid.n_bus
    ng = grid.n_unit
    nr = grid.n_branch

    tvec = t[1:].copy()
    f = np.full(n_steps, np.nan)
    p0 = np.full(n_steps, np.nan)
    k = np.full(n_steps, np.nan)
    vviol = np.full(n_steps, np.nan)
    iviol = np.full(n_steps, np.nan)
    gviol = np.full(n_steps, np.nan)
    vviol_before = np.full(n_steps, np.nan)
    iviol_before = np.full(n_steps, np.nan)
    gviol_before = np.full(n_steps, np.nan)
    vm = np.full((nb, n_steps), np.nan)
    vm_before = np.full((nb, n_steps), np.nan)
    loading = np.full((nr, n_steps), np.nan)
    loading_before = np.full((nr, n_steps), np.nan)
    pg = np.full((ng, n_steps), np.nan)
    pg_before = np.full((ng, n_steps), np.nan)
    qg = np.full((ng, n_steps), np.nan)
    qg_before = np.full((ng, n_steps), np.nan)
    vset = np.full((nb, n_steps), np.nan)
    converged = np.zeros(n_steps, dtype=bool)
    qp_ok = np.zeros(n_steps, dtype=bool)
    fallback = np.zeros(n_steps, dtype=bool)
    qp_infeasible = np.zeros(n_steps, dtype=bool)
    qp_solves = np.zeros(n_steps, dtype=int)
    qp_rows = np.zeros(n_steps, dtype=int)
    qp_slack = np.full(n_steps, np.nan)
    nr_iters = np.zeros(n_steps, dtype=int)
    t_step = np.zeros(n_steps)
    t_measure = np.zeros(n_steps)
    t_sens = np.zeros(n_steps)
    t_qp = np.zeros(n_steps)

    state = GridState(
        vm=np.array(start.vm, dtype=float).copy(),
        va=np.array(start.va, dtype=float).copy(),
        pg=np.array(start.pg, dtype=float).copy(),
        qg=np.array(start.qg, dtype=float).copy(),
    )
    end_state = GridState(
        vm=state.vm.copy(), va=state.va.copy(), pg=state.pg.copy(), qg=state.qg.copy()
    )

    keep = set()   # row numbers are fixed within a segment
    for i in range(n_steps):
        # measurement power flow at the new loads (controller time)
        t0 = time.perf_counter()
        meas = grid.share_imbalance(state, pd[:, i + 1], qd[:, i + 1])
        t_measure[i] = time.perf_counter() - t0

        if meas.converged:
            nr_iters[i] = int(grid.net._ppc.get("iterations", 0) or 0)
            vviol_before[i] = meas.viol_v
            iviol_before[i] = meas.viol_i
            gviol_before[i] = meas.viol_g
            vm_before[:, i] = meas.vm
            loading_before[:, i] = meas.loading
            pg_before[:, i] = meas.pg
            qg_before[:, i] = meas.qg
        else:
            nr_iters[i] = 0
            vviol_before[i] = np.nan
            iviol_before[i] = np.nan
            gviol_before[i] = np.nan

        # linearization + QP; the plant response is not controller time
        dt = float(t[i + 1] - t[i])
        step = ofo_step(grid, meas, params, dt, keep)
        keep.update(step.qp_added)
        t_sens[i] = step.t_sens
        t_qp[i] = step.t_qp
        t_step[i] = t_measure[i] + step.t_sens + step.t_qp
        qp_ok[i] = step.qp_ok
        qp_solves[i] = step.qp_solves
        qp_rows[i] = step.qp_rows
        qp_slack[i] = step.qp_slack
        fallback[i] = False
        qp_infeasible[i] = meas.converged and not step.qp_ok
        vset[:, i] = step.vset
        if not meas.converged:   # no state to control: hold the last one, outputs stay NaN
            f[i] = p0[i] = k[i] = np.nan
            if progress is not None:
                progress.update(1)
            continue

        new_state, info = grid.apply(meas, step)
        if info["converged"]:
            converged[i] = True
            f[i] = info["cost"]
            k[i] = info["k"]
            Pd, _ = grid._agg_loads(meas.pd, meas.qd)
            p0[i] = float(np.sum(new_state.pg[grid.ref_units]) - Pd[grid.ref])
            vviol[i] = info["viol_v"]
            iviol[i] = info["viol_i"]
            gviol[i] = info["viol_g"]
            vm[:, i] = new_state.vm
            loading[:, i] = info["loading"]
            pg[:, i] = new_state.pg
            qg[:, i] = new_state.qg
            state = new_state
            end_state = GridState(
                vm=state.vm.copy(), va=state.va.copy(), pg=state.pg.copy(), qg=state.qg.copy()
            )
        else:
            # hold the last converged state and leave the step outputs NaN
            converged[i] = False
            f[i] = np.nan
            p0[i] = np.nan
            k[i] = np.nan

        if progress is not None:
            progress.update(1)

    return SeriesResult(
        t=tvec, f=f, p0=p0, k=k,
        vviol=vviol, iviol=iviol, gviol=gviol,
        vviol_before=vviol_before, iviol_before=iviol_before, gviol_before=gviol_before,
        vm=vm, vm_before=vm_before, loading=loading, loading_before=loading_before,
        pg=pg, pg_before=pg_before, qg=qg, qg_before=qg_before, vset=vset,
        converged=converged, qp_ok=qp_ok, fallback=fallback, qp_infeasible=qp_infeasible,
        qp_solves=qp_solves, qp_rows=qp_rows, qp_slack=qp_slack, nr_iters=nr_iters,
        t_step=t_step, t_measure=t_measure, t_sens=t_sens, t_qp=t_qp,
        end_state=end_state,
    )


def join_runs(a: SeriesResult, b: SeriesResult) -> SeriesResult:
    """Concatenate two consecutive run records; end-of-run fields are taken
    from ``b``.
    """
    out = {}
    for fld in fields(SeriesResult):
        name = fld.name
        x = getattr(a, name)
        y = getattr(b, name)
        if name == "end_state":
            out[name] = y
        elif isinstance(x, GridState):
            out[name] = y
        else:
            xa = np.asarray(x)
            ya = np.asarray(y)
            if xa.ndim == 2:
                out[name] = np.concatenate([xa, ya], axis=1)
            else:
                out[name] = np.concatenate([xa, ya], axis=0)
    return SeriesResult(**out)
