"""Plant layer: pandapower grid, distributed-slack measurement and plant response."""
from __future__ import annotations

import copy
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pandapower as pp
from scipy.sparse import csr_matrix, diags
from pandapower.converter.pypower import from_ppc
from matpowercaseframes import CaseFrames

BASE_MVA = 100.0


@dataclass
class GridState:
    """Bus-level plant state: vm, va per bus and pg, qg per unit."""
    vm: np.ndarray
    va: np.ndarray
    pg: np.ndarray
    qg: np.ndarray


@dataclass
class Measurement:
    """Measured state at the new loads before the OFO step."""
    vm: np.ndarray
    va: np.ndarray
    pg: np.ndarray
    qg: np.ndarray
    k: float # acitve power imbalance 
    weights: np.ndarray # weight in the distributed slack scheme
    p0_sched: float # active injectin power
    pd: np.ndarray
    qd: np.ndarray
    vset: np.ndarray # set voltage magnitude of the generators
    loading: np.ndarray # loading ratio of the branches
    viol_v: float
    viol_i: float
    viol_g: float
    converged: bool


class Grid:
    """MATPOWER case loaded into pandapower plus per-unit case arrays in case order."""

    def __init__(self, net, mpc):
        self.net = net
        self.mpc = mpc
        base = mpc["baseMVA"]
        bus = mpc["bus"]
        gen = mpc["gen"]
        branch = mpc["branch"]
        gencost = mpc["gencost"]
        self.baseMVA = float(base)
        self.n_bus = len(bus)
        self.n_unit = len(gen)
        self.n_branch = len(branch)

        self.bus_vmin = bus[:, 12].astype(float)
        self.bus_vmax = bus[:, 11].astype(float)
        self.bus_gs = bus[:, 4].astype(float) / base
        self.bus_bs = bus[:, 5].astype(float) / base

        self.unit_bus = gen[:, 0].astype(int)
        self.unit_pmin = gen[:, 9].astype(float) / base
        self.unit_pmax = gen[:, 8].astype(float) / base
        self.unit_qmin = gen[:, 4].astype(float) / base
        self.unit_qmax = gen[:, 3].astype(float) / base
        self.unit_in_service = np.ones(self.n_unit, dtype=bool)
        c = gencost.astype(float)
        self.unit_cost = np.column_stack((
            c[:, 4] * base * base,   # c1, p.u. quadratic
            c[:, 5] * base,          # c2, p.u. linear
            c[:, 6],                 # c3
        ))
        # ramp_agc is MATPOWER gen column 17 (0-based 16); positive values are p.u./min.
        if gen.shape[1] > 16:
            ramp = gen[:, 16].astype(float) / base
            self.unit_ramp = np.where(ramp > 0.0, ramp, np.inf)
        else:
            self.unit_ramp = np.full(self.n_unit, np.inf)

        self.ref = int(np.where(bus[:, 1].astype(int) == 3)[0][0])
        self.nonref = np.array([i for i in range(self.n_bus) if i != self.ref])
        self._refresh_pv()

        self.branch_f = branch[:, 0].astype(int)
        self.branch_t = branch[:, 1].astype(int)
        self.branch_r = branch[:, 2].astype(float)
        self.branch_x = branch[:, 3].astype(float)
        self.branch_b = branch[:, 4].astype(float)
        self.branch_rate_a = branch[:, 5].astype(float) / base
        self.branch_tap = branch[:, 8].astype(float)
        self.branch_shift = np.deg2rad(branch[:, 9].astype(float))
        self.branch_status = branch[:, 10].astype(float) == 1.0
        self.branch_transformer = self.branch_tap != 0.0
        self.branch_tap = np.where(self.branch_transformer, self.branch_tap, 1.0)

        self.load_bus = np.array([i for i in range(self.n_bus) if bus[i, 2] != 0 or bus[i, 3] != 0])
        self.load_map = net.load.index.to_numpy()

        # case unit/branch row -> pandapower element (gens are recreated in case order)
        self.gen_map = np.arange(self.n_unit, dtype=int)
        lookup = net._from_ppc_lookups["branch"]
        self.branch_pp_type = lookup.element_type.to_numpy()
        self.branch_pp_idx = lookup.element.astype(int).to_numpy()

        self._build_admittances()

    def _refresh_pv(self):
        """PV buses are non-reference buses with an in-service unit with qmax > qmin."""
        self.pv = np.zeros(self.n_bus, dtype=bool)
        mask = (self.unit_bus != self.ref) & (self.unit_qmax > self.unit_qmin)
        self.pv[self.unit_bus[mask]] = True
        self.pq = self.nonref[~self.pv[self.nonref]]
        self.free_units = np.flatnonzero(self.unit_bus != self.ref)
        self.ref_units = np.flatnonzero(self.unit_bus == self.ref)
        # reference units split p0 by Pmax (equal split on zero total capacity).
        pmax_ref = self.unit_pmax[self.ref_units]
        total = pmax_ref.sum()
        beta = pmax_ref / total if total > 0 else np.full(len(self.ref_units), 1.0 / len(self.ref_units))
        self.unit_beta = np.zeros(self.n_unit)
        self.unit_beta[self.ref_units] = beta

    def _build_admittances(self):
        """π-model Ybus/Yf/Yt in case order (PowerModels convention), scipy CSR."""
        n = self.n_bus
        nb = self.n_branch
        active = self.branch_status
        f = self.branch_f[active]
        t = self.branch_t[active]
        r = self.branch_r[active]
        x = self.branch_x[active]
        b = self.branch_b[active]
        tap = self.branch_tap[active]
        shift = self.branch_shift[active]
        rows = np.flatnonzero(active)

        ys = 1.0 / (r + 1j * x)
        bfr = b / 2.0
        bto = b / 2.0
        yfr = 1j * bfr
        yto = 1j * bto
        tt = tap * np.exp(1j * shift)
        c_ff = (ys + yfr) / np.abs(tt) ** 2
        c_ft = -ys / np.conj(tt)
        c_tf = -ys / tt
        c_tt = ys + yto

        # Ybus
        yb_rows = np.concatenate([f, f, t, t])
        yb_cols = np.concatenate([f, t, f, t])
        yb_vals = np.concatenate([c_ff, c_ft, c_tf, c_tt])
        Ybus = csr_matrix((yb_vals, (yb_rows, yb_cols)), shape=(n, n))
        Ybus = Ybus + diags(self.bus_gs + 1j * self.bus_bs, 0, shape=(n, n))
        self.Ybus = Ybus.tocsr()

        # Yf/Yt have one row per branch (also out-of-service rows stay zero)
        yf_rows = np.concatenate([rows, rows])
        yf_cols = np.concatenate([f, t])
        yf_vals = np.concatenate([c_ff, c_ft])
        self.Yf = csr_matrix((yf_vals, (yf_rows, yf_cols)), shape=(nb, n)).tocsr()
        yt_rows = np.concatenate([rows, rows])
        yt_cols = np.concatenate([f, t])
        yt_vals = np.concatenate([c_tf, c_tt])
        self.Yt = csr_matrix((yt_vals, (yt_rows, yt_cols)), shape=(nb, n)).tocsr()

    def _agg_loads(self, pd, qd):
        Pd = np.zeros(self.n_bus)
        Qd = np.zeros(self.n_bus)
        np.add.at(Pd, self.load_bus, pd)
        np.add.at(Qd, self.load_bus, qd)
        return Pd, Qd

    def with_outage(self, gens=(), branches=()):
        """Independent copy with branches out and units at zero p/q limits."""
        gens = np.atleast_1d(np.asarray(gens, dtype=int)).ravel()
        branches = np.atleast_1d(np.asarray(branches, dtype=int)).ravel()
        if np.any(np.isin(gens, self.ref_units)):
            raise ValueError("the slack unit cannot be taken out of service")
        grid = copy.deepcopy(self)
        if len(gens):
            grid.unit_pmin[gens] = grid.unit_pmax[gens] = 0.0
            grid.unit_qmin[gens] = grid.unit_qmax[gens] = 0.0
            grid.unit_in_service[gens] = False
            grid.net.gen.loc[grid.gen_map[gens], "in_service"] = False
        if len(branches): # in the matpower case file, the branch and transformer are different from terminal voltages
            grid.branch_status[branches] = False
            etype = grid.branch_pp_type[branches]
            for kind in ("line", "trafo", "impedance"):
                sel = branches[etype == kind]
                if len(sel):
                    getattr(grid.net, kind).loc[grid.branch_pp_idx[sel], "in_service"] = False
        grid._refresh_pv()
        grid._build_admittances()
        return grid

    def _set_plant(self, pg_set, vset, weights, pd, qd):
        """Write set-points, loads and distributed-slack weights into the pandapower net."""
        base = self.baseMVA
        gen = self.net.gen
        gen["p_mw"] = pg_set * base
        gen["slack_weight"] = weights
        gen["in_service"] = self.unit_in_service
        vm_pu = np.where(self.unit_in_service, vset[self.unit_bus], 1.0)
        gen["vm_pu"] = vm_pu
        self.net.load["p_mw"] = pd * base
        self.net.load["q_mvar"] = qd * base

    def _run_pf(self, vm=None, va=None):
        """Run one distributed-slack power flow with a finite warm start, else dc."""
        warm = (vm is not None and va is not None
                and np.all(np.isfinite(vm)) and np.all(np.isfinite(va)))
        if warm:
            self.net.res_bus = pd.DataFrame(
                {"vm_pu": vm, "va_degree": np.degrees(va), "p_mw": 0.0, "q_mvar": 0.0},
                index=self.net.bus.index)
        try:
            pp.runpp(self.net, distributed_slack=True, tolerance_mva=1e-8,
                     init="results" if warm else "dc")
        except pp.LoadflowNotConverged:
            # one flat fallback, never a stale warm start
            try:
                pp.runpp(self.net, distributed_slack=True, tolerance_mva=1e-8, init="dc")
            except pp.LoadflowNotConverged:
                return False
        vm = self.net.res_bus.vm_pu.to_numpy(dtype=float)
        va = self.net.res_bus.va_degree.to_numpy(dtype=float)
        return bool(np.all(np.isfinite(vm)) and np.all(np.isfinite(va)))

    def _extract(self, P):
        """Extract bus voltages and unit outputs after a converged power flow."""
        vm = self.net.res_bus.vm_pu.to_numpy(dtype=float).copy()
        va = np.deg2rad(self.net.res_bus.va_degree.to_numpy(dtype=float)).copy()
        pg = np.zeros(self.n_unit)
        qg = np.zeros(self.n_unit)
        idx = np.flatnonzero(self.unit_in_service)
        if len(idx):
            res = self.net.res_gen.reindex(idx)
            pg[idx] = res.p_mw.to_numpy(dtype=float) / self.baseMVA
            qg[idx] = res.q_mvar.to_numpy(dtype=float) / self.baseMVA
        k = float(np.sum(pg - P))
        return dict(vm=vm, va=va, pg=pg, qg=qg, k=k)

    def _run_and_extract(self, P, weights, pd, qd, vset, vm_guess=None, va_guess=None):
        """Run the plant power flow and return the measured dict (None if not converged)."""
        self._set_plant(P, vset, weights, pd, qd)
        if not self._run_pf(vm_guess, va_guess):
            return None
        return self._extract(P)

    def _make_measurement(self, meas, P, weights, pd, qd, vset):
        if meas is None:
            Pd, _ = self._agg_loads(pd, qd)
            p0_sched = float(np.sum(P[self.ref_units]) - Pd[self.ref])
            return Measurement(
                vm=np.full(self.n_bus, np.nan), va=np.full(self.n_bus, np.nan),
                pg=P.copy(), qg=np.full(self.n_unit, np.nan),
                k=np.nan, weights=weights.copy(), p0_sched=p0_sched,
                pd=pd.copy(), qd=qd.copy(), vset=vset.copy(),
                loading=np.full(self.n_branch, np.nan),
                viol_v=np.nan, viol_i=np.nan, viol_g=np.nan, converged=False)
        vm, va, pg, qg, k = meas["vm"], meas["va"], meas["pg"], meas["qg"], meas["k"]
        loading = self.branch_loading(vm, va)
        viol_v, viol_i, viol_g = self._violations(vm, va, pg, qg, P, weights, pd, qd, k)
        Pd, _ = self._agg_loads(pd, qd)
        p0_sched = float(np.sum(P[self.ref_units]) - Pd[self.ref])
        return Measurement(
            vm=vm, va=va, pg=pg, qg=qg, k=k, weights=weights.copy(), p0_sched=p0_sched,
            pd=pd.copy(), qd=qd.copy(), vset=vset.copy(), loading=loading,
            viol_v=viol_v, viol_i=viol_i, viol_g=viol_g, converged=True)

    def share_imbalance(self, state, pd, qd):
        """Run the power flow at the new loads with distributed slack and measure it."""
        pd = np.asarray(pd, dtype=float)
        qd = np.asarray(qd, dtype=float)
        P = np.clip(state.pg, self.unit_pmin, self.unit_pmax)
        weights = headroom_weights(self, P, up=True)
        vset = np.full(self.n_bus, np.nan)
        vset[self.ref] = state.vm[self.ref]
        vset[self.pv] = state.vm[self.pv]
        meas = self._run_and_extract(P, weights, pd, qd, vset, state.vm, state.va)
        if meas is not None and meas["k"] < 0:
            weights = headroom_weights(self, P, up=False)
            meas = self._run_and_extract(P, weights, pd, qd, vset, meas["vm"], meas["va"])
        return self._make_measurement(meas, P, weights, pd, qd, vset)

    def apply(self, meas, step):
        """Plant response at the controller set-points (same loads/weights/p0_sched)."""
        pd = np.asarray(meas.pd, dtype=float)
        qd = np.asarray(meas.qd, dtype=float)
        P = step.pg_set
        weights = meas.weights
        meas_new = self._run_and_extract(P, weights, pd, qd, step.vset, meas.vm, meas.va)
        if meas_new is None:
            return GridState(
                vm=np.full(self.n_bus, np.nan), va=np.full(self.n_bus, np.nan),
                pg=np.full(self.n_unit, np.nan), qg=np.full(self.n_unit, np.nan)), dict(
                loading=np.full(self.n_branch, np.nan), k=np.nan, cost=np.nan,
                viol_v=np.nan, viol_i=np.nan, viol_g=np.nan, converged=False)
        vm, va, pg, qg, k = meas_new["vm"], meas_new["va"], meas_new["pg"], meas_new["qg"], meas_new["k"]
        loading = self.branch_loading(vm, va)
        viol_v, viol_i, viol_g = self._violations(vm, va, pg, qg, P, weights, pd, qd, k)
        cost = float(np.sum(self.unit_cost[:, 0] * pg ** 2 + self.unit_cost[:, 1] * pg + self.unit_cost[:, 2]))
        return GridState(vm=vm, va=va, pg=pg, qg=qg), dict(
            loading=loading, k=k, cost=cost, viol_v=viol_v, viol_i=viol_i, viol_g=viol_g,
            converged=True)

    def branch_loading(self, vm, va):
        """I/rate_a per rated branch, max of both ends; 0 if out of service, NaN if unrated."""
        V = vm * np.exp(1j * va)
        If = self.Yf @ V
        It = self.Yt @ V
        loading = np.full(self.n_branch, np.nan)
        rated = self.branch_rate_a > 0.0
        in_service = rated & self.branch_status
        loading[in_service] = np.maximum(np.abs(If[in_service]), np.abs(It[in_service])) / self.branch_rate_a[in_service]
        loading[rated & ~self.branch_status] = 0.0
        return loading

    def _violations(self, vm, va, pg, qg, P, weights, pd, qd, k):
        """Worst voltage, loading and generation violations."""
        Pd, Qd = self._agg_loads(pd, qd)
        viol_v = float(max(0.0, np.max(np.maximum(vm - self.bus_vmax, self.bus_vmin - vm))))
        loading = self.branch_loading(vm, va)
        finite = loading[np.isfinite(loading)]
        viol_i = float(max(0.0, np.max(finite - 1.0))) if len(finite) else 0.0

        pmin_sum = np.bincount(self.unit_bus, weights=self.unit_pmin, minlength=self.n_bus)
        pmax_sum = np.bincount(self.unit_bus, weights=self.unit_pmax, minlength=self.n_bus)
        qmin_sum = np.bincount(self.unit_bus, weights=self.unit_qmin, minlength=self.n_bus)
        qmax_sum = np.bincount(self.unit_bus, weights=self.unit_qmax, minlength=self.n_bus)
        Pbus = np.bincount(self.unit_bus, weights=P, minlength=self.n_bus)
        Qbus = np.bincount(self.unit_bus, weights=qg, minlength=self.n_bus)
        alpha_bus = np.bincount(self.unit_bus, weights=weights, minlength=self.n_bus)

        p0 = float(np.sum(pg[self.ref_units]) - Pd[self.ref])   # actual output, incl. its slack share
        q0 = float(np.sum(qg[self.ref_units]) - Qd[self.ref])
        gv = max(0.0, p0 - (pmax_sum[self.ref] - Pd[self.ref]), (pmin_sum[self.ref] - Pd[self.ref]) - p0,
                 q0 - (qmax_sum[self.ref] - Qd[self.ref]), (qmin_sum[self.ref] - Qd[self.ref]) - q0)

        # bus-level slack-shared active injections at non-reference buses
        active_buses = self.nonref[alpha_bus[self.nonref] > 0]
        if len(active_buses):
            Pbus = Pbus + alpha_bus * k
            gv = max(gv,
                     float(np.max(Pbus[active_buses] - pmax_sum[active_buses])),
                     float(np.max(pmin_sum[active_buses] - Pbus[active_buses])))
        # reactive net-injection limits at PV buses
        pv = np.flatnonzero(self.pv)
        if len(pv):
            gv = max(gv,
                     float(np.max(Qbus[pv] - qmax_sum[pv])),
                     float(np.max(qmin_sum[pv] - Qbus[pv])))
        # free-unit output limits
        free = self.free_units
        Pg = P[free] + weights[free] * k
        gv = max(gv,
                 float(np.max(Pg - self.unit_pmax[free])),
                 float(np.max(self.unit_pmin[free] - Pg)))
        return viol_v, viol_i, float(gv)


def share_imbalance(grid, state, pd, qd):
    """Module-level wrapper for `Grid.share_imbalance`."""
    return grid.share_imbalance(state, pd, qd)


def apply(grid, meas, step):
    """Module-level wrapper for `Grid.apply`."""
    return grid.apply(meas, step)


def load_grid(path):
    """Load a MATPOWER case into a pandapower net with the slack ext_grid as a gen."""
    frames = CaseFrames(path)
    bus = frames.bus.to_numpy(dtype=float).copy()
    gen = frames.gen.to_numpy(dtype=float).copy()
    branch = frames.branch.to_numpy(dtype=float).copy()
    gencost = frames.gencost.to_numpy(dtype=float).copy()

    if np.count_nonzero(bus[:, 1].astype(int) == 3) != 1:
        raise ValueError("exactly one reference bus is supported")
    if np.any(gen[:, 7].astype(int) != 1):
        raise ValueError("out-of-service units are not supported")
    if np.any(gen[:, 4] == gen[:, 3]):
        raise ValueError("qmin == qmax units are not supported")
    _, counts = np.unique(gen[:, 0].astype(int), return_counts=True)
    if np.any(counts > 1):
        raise ValueError("several units at one bus are not supported")
    if np.any(gencost[:, 0].astype(int) != 2) or np.any(gencost[:, 3].astype(int) != 3):
        raise ValueError("only quadratic generation cost rows (NCOST = 3) are supported")

    mpc = {
        "baseMVA": float(frames.baseMVA),
        "bus": bus,
        "gen": gen,
        "branch": branch,
        "gencost": gencost,
    }
    # buses are numbered 0..n-1 in case order, in the arrays and in pandapower
    row = {int(b): i for i, b in enumerate(bus[:, 0])}
    for table, col in ((bus, 0), (gen, 0), (branch, 0), (branch, 1)):
        table[:, col] = [row[int(b)] for b in table[:, col]]

    net = from_ppc({k: np.copy(v) if isinstance(v, np.ndarray) else v for k, v in mpc.items()}, f_hz=60)
    # from_ppc turns negative loads into sgens: keep every load of the case a load, in case order
    net.load = net.load.iloc[0:0]
    net.sgen = net.sgen.iloc[0:0]
    load_bus = np.flatnonzero((bus[:, 2] != 0) | (bus[:, 3] != 0))
    pp.create_loads(net, load_bus, p_mw=bus[load_bus, 2], q_mvar=bus[load_bus, 3])
    ref_bus = int(np.where(mpc["bus"][:, 1].astype(int) == 3)[0][0])
    ref_case = int(np.where(mpc["gen"][:, 0].astype(int) == ref_bus)[0][0])
    # Replace the single ext_grid by a slack gen; rebuild gen in case order.
    net.ext_grid = net.ext_grid.iloc[0:0]
    net.poly_cost = net.poly_cost.iloc[0:0]
    net.gen = net.gen.iloc[0:0]
    for g in range(len(mpc["gen"])):
        pp.create_gen(
            net,
            int(mpc["gen"][g, 0]),
            p_mw=0.0,
            vm_pu=1.0,
            min_p_mw=float(mpc["gen"][g, 9] / 1.0),  # MW
            max_p_mw=float(mpc["gen"][g, 8] / 1.0),
            min_q_mvar=float(mpc["gen"][g, 4] / 1.0),
            max_q_mvar=float(mpc["gen"][g, 3] / 1.0),
            slack=(g == ref_case),
        )
    return Grid(net, mpc)


def headroom_weights(grid, P, up=True):
    """Per-unit distributed-slack weights from the up or down headroom of P."""
    if up:
        h = np.maximum(grid.unit_pmax - P, 0.0)
    else:
        h = np.maximum(P - grid.unit_pmin, 0.0)
    if h.sum() > 0:
        return h / h.sum()
    h = np.maximum(grid.unit_pmax, 0.0)
    return h / h.sum()
