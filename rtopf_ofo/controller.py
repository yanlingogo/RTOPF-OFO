"""Controller layer: analytic linearization and the OFO quadratic step."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import gurobipy as gp
from scipy.sparse import bmat, csr_matrix, diags
from scipy.sparse.linalg import splu


@dataclass
class OfoParams:
    """OFO step parameters (p.u., screen is the raw row margin)."""
    G: float = 8000.0 # QP step scaling for the active power 
    G_v: float = 1e6 # QP step scaling for the voltage set-points
    dv_max: float = 0.01 # maximum voltage change per step (p.u.)
    penalty: float = 1e6 # penalty weight for the slack constraints
    screen: float = 0.01 # tolerance for the constraints generation scheme


@dataclass
class Linearization:
    """Analytic power-flow Jacobians and output sensitivities at the measurement."""
    n_x: int # number of state variables 
    n_w: int # number of control variables
    Gx: csr_matrix # Jacobain of the power flow model w.r.t the state variables
    Gw: csr_matrix # Jacobian of the power flow model w.r.t the control variables
    lu: object # LU factorization of Gx for fast solves
    h_net: np.ndarray # outputs at the measurement state
    Hx: csr_matrix # Jacobian of the outputs w.r.t the state variables
    Hw: csr_matrix # Jacobian of the outputs w.r.t the control variables
    lo_net: np.ndarray # lower bounds on the outputs
    hi_net: np.ndarray # upper bounds on the outputs
    u0: np.ndarray # initial control variables
    k0: float # power imbalance before the measurement state
    vgroups: list # 
    gd: np.ndarray # gradient of the cost function w.r.t the control variables
    cp0: float # cost of reference generators
    ck: float # cost of the other generators
    w_vref: int = 0
    w_pg: np.ndarray = None
    w_vpv: np.ndarray = None
    free_units: np.ndarray = None
    pv: np.ndarray = None # indices of the PV buses
    pq: np.ndarray = None # indices of the PQ buses
    ref: int = 0 # index of the reference bus


@dataclass
class Step:
    """One OFO step's set-points and QP diagnostics."""
    vset: np.ndarray
    pg_set: np.ndarray
    dk: float # estimated change in the power imbalance
    qp_ok: bool # whether the QP was solved successfully
    qp_solves: int # number of QP solves performed
    qp_rows: int # number of rows in the QP
    qp_slack: float # maximum slack in the QP solution
    t_sens: float # time spent on building the linear model
    t_qp: float ## time spent on solving the QP
    qp_added: list = field(default_factory=list)   # rows violated by a first QP solution


_GRB_ENV = None


def _grb_env():
    # create a single Gurobi environment for all QPs to avoid repeated initialization overhead
    global _GRB_ENV
    if _GRB_ENV is None:
        _GRB_ENV = gp.Env(params={"OutputFlag": 0})
    return _GRB_ENV


def _voltage_groups(grid):
    """Slots of voltage controllers joined by in-service branches with |x| < 1e-3."""
    n_bus = grid.n_bus
    parent = list(range(n_bus))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(grid.n_branch):
        if not grid.branch_status[i] or abs(grid.branch_x[i]) >= 1e-3:
            continue
        a, b = find(grid.branch_f[i]), find(grid.branch_t[i])
        if a != b:
            parent[a] = b
    slot = {grid.ref: 0}
    for j, bus in enumerate(np.flatnonzero(grid.pv)):
        slot[bus] = 1 + len(grid.free_units) + j
    groups = {}
    for bus, s in slot.items():
        groups.setdefault(find(bus), []).append(s)
    return [sorted(v) for v in groups.values() if len(v) > 1]


def _pf_jacobians(grid, V, Ibus):
    """dS/dVa and dS/dVm by the MATPOWER dSbus_dV formulas."""
    # To apply the chain rule later, first calculate the partial Jacobian
    Ybus = grid.Ybus
    dI_dVa = Ybus @ diags(1j * V)
    dI_dVm = Ybus @ diags(V / np.abs(V))
    dS_dVa = diags(V) @ dI_dVa.conjugate() + diags(np.conj(Ibus)) @ diags(1j * V)
    dS_dVm = diags(V) @ dI_dVm.conjugate() + diags(np.conj(Ibus)) @ diags(V / np.abs(V))
    dP_dth = dS_dVa.real
    dQ_dth = dS_dVa.imag
    dP_dvm = dS_dVm.real
    dQ_dvm = dS_dVm.imag
    return dP_dth, dQ_dth, dP_dvm, dQ_dvm


def _state_input_maps(grid):
    n = grid.n_bus
    ref = grid.ref
    nonref = grid.nonref
    pq = grid.pq
    pv_buses = np.flatnonzero(grid.pv)
    free = grid.free_units
    n_free = len(free)
    n_pq = len(pq)
    n_pv = len(pv_buses)
    n_x = (n - 1) + n_pq + 1
    n_w = 1 + n_free + n_pv

    th_col = np.full(n, -1)
    th_col[nonref] = np.arange(n - 1)
    vm_col = np.full(n, -1)
    vm_col[pq] = (n - 1) + np.arange(n_pq)
    w_pg = np.full(grid.n_unit, -1)
    w_pg[free] = 1 + np.arange(n_free)
    w_vpv = np.full(n, -1)
    w_vpv[pv_buses] = 1 + n_free + np.arange(n_pv)
    return n_x, n_w, th_col, vm_col, w_pg, w_vpv

# OFO variable and constraint ordering
#
# All indices are zero-based. Within each block, keep the order of the
# corresponding bus, generator, or branch index array.
#
# State columns (dx, used by Gx and Hx)
#   1. Voltage angle changes at non-reference buses (th_col).
#   2. Voltage magnitude changes at PQ buses (vm_col).
#   3. Distributed-slack adjustment change dk (last column).
#
# Control columns (w, used by Gw and Hw; new set-points are u0 + w)
#   1. Reference-bus voltage magnitude change (column 0).
#   2. Active-power set-point changes for non-reference units (w_pg).
#   3. Voltage magnitude set-point changes at PV buses (w_vpv).
# The index maps use -1 for devices without a column in that map.
#
# Power-balance rows (Gx and Gw)
#   1. Active-power balance at all buses, including the reference bus.
#   2. Reactive-power balance at PQ buses.
# The linearized balance is Gx @ dx + Gw @ w = 0.
#
# Network output rows (h_net, Hx, Hw, lo_net, and hi_net)
#   1. Squared voltage magnitude at the reference bus, then at PQ buses.
#   2. Net reactive-power injection at PV buses.
#   3. Squared current at both ends of each rated branch, interleaved
#      in branch order [from_0, to_0, from_1, to_1, ...].
#   4. Net active-power injection p0, then net reactive-power injection q0,
#      at the reference bus. p0 and q0 are the last two rows.
# The predicted output is h_net + Hx @ dx + Hw @ w.
#
# QP row IDs used by the screening and slack arrays
#   1. Finite network lower bounds in network output order.
#   2. Finite network upper bounds in network output order.
#   3. Active-power upper bounds for non-reference units with alpha > 0.
#   4. Active-power lower bounds for the same units, in the same order.
# For the network blocks, src maps each QP row ID back to its output row.
# keep and qp_added use QP row IDs. Reuse them only while the row layout
# stays fixed, as within a simulation segment.


def linearize(grid, meas):
    """Analytic Jacobians and output sensitivities at the measured state."""
    # input at the measurement
    n = grid.n_bus
    ref = grid.ref
    nonref = grid.nonref
    pq = grid.pq
    pv_buses = np.flatnonzero(grid.pv)
    free = grid.free_units
    n_free = len(free)
    n_pq = len(pq)
    n_pv = len(pv_buses)
    n_x, n_w, th_col, vm_col, w_pg, w_vpv = _state_input_maps(grid)

    vm = meas.vm
    va = meas.va
    V = vm * np.exp(1j * va)
    Ibus = grid.Ybus @ V
    dP_dth, dQ_dth, dP_dvm, dQ_dvm = _pf_jacobians(grid, V, Ibus)

    Pnet = (V * np.conj(Ibus)).real
    Qnet = (V * np.conj(Ibus)).imag
    alpha = meas.weights
    alpha_bus = np.bincount(grid.unit_bus, weights=alpha, minlength=n)
    Pd, Qd = grid._agg_loads(meas.pd, meas.qd)

    # Gx/Gw of the power balance equations (P at every bus, Q at PQ buses).
    Pw_pg = csr_matrix((-np.ones(n_free), (grid.unit_bus[free], np.arange(n_free))), shape=(n, n_free))
    Gx = bmat([
        [dP_dth[:, nonref], dP_dvm[:, pq], -alpha_bus.reshape(-1, 1)],
        [dQ_dth[pq][:, nonref], dQ_dvm[pq][:, pq], None],
    ], format="csr")
    Gw = bmat([
        [dP_dvm[:, ref:ref + 1], Pw_pg, dP_dvm[:, pv_buses]],
        [dQ_dvm[pq][:, ref:ref + 1], None, dQ_dvm[pq][:, pv_buses]],
    ], format="csr")

    try:
        lu = splu(Gx.tocsc())
    except RuntimeError:
        lu = None

    # Network output rows: v (ref then PQ), q (PV), lf/lt of rated branches, p0, q0.
    rated = np.flatnonzero(grid.branch_rate_a > 0.0)
    nb_r = len(rated)
    n_vq = 1 + n_pq + n_pv
    n_net = n_vq + 2 * nb_r + 2
    h_net = np.zeros(n_net)
    rows_hx = []
    cols_hx = []
    vals_hx = []
    rows_hw = []
    cols_hw = []
    vals_hw = []

    def add_hx(rows, cols, vals):
        if len(rows):
            rows_hx.append(np.asarray(rows))
            cols_hx.append(np.asarray(cols))
            vals_hx.append(np.asarray(vals))

    def add_hw(rows, cols, vals):
        if len(rows):
            rows_hw.append(np.asarray(rows))
            cols_hw.append(np.asarray(cols))
            vals_hw.append(np.asarray(vals))

    # v rows
    v_buses = np.concatenate([[ref], pq])
    v_rows = np.arange(1 + n_pq)
    h_net[v_rows] = vm[v_buses] ** 2
    add_hw([0], [0], [2.0 * vm[ref]])
    add_hx(v_rows[1:], vm_col[pq], 2.0 * vm[pq])

    # q rows
    q_rows = (1 + n_pq) + np.arange(n_pv)
    h_net[q_rows] = Qnet[pv_buses]
    add_hx(np.repeat(q_rows, n - 1), np.tile(th_col[nonref], n_pv),
           dQ_dth[pv_buses][:, nonref].toarray().ravel())
    add_hx(np.repeat(q_rows, n_pq), np.tile(vm_col[pq], n_pv),
           dQ_dvm[pv_buses][:, pq].toarray().ravel())
    add_hw(q_rows, np.zeros(n_pv, dtype=int), dQ_dvm[pv_buses, ref].toarray().ravel())
    add_hw(np.repeat(q_rows, n_pv), np.tile(w_vpv[pv_buses], n_pv),
           dQ_dvm[pv_buses][:, pv_buses].toarray().ravel())

    # branch current squared rows, lf/lt interleaved per rated branch
    if nb_r:
        i = rated
        r_lf = n_vq + 2 * np.arange(nb_r)
        r_lt = r_lf + 1
        If = (grid.Yf @ V)[i]
        It = (grid.Yt @ V)[i]
        f = grid.branch_f[i]
        t = grid.branch_t[i]
        Yf = grid.Yf.tocsr()
        Yt = grid.Yt.tocsr()
        cff = _grab(Yf, i, f)
        cft = _grab(Yf, i, t)
        ctf = _grab(Yt, i, f)
        ctt = _grab(Yt, i, t)
        h_net[r_lf] = np.abs(If) ** 2
        h_net[r_lt] = np.abs(It) ** 2

        def emit(rr, bus, c, I):
            dtheta = 2.0 * np.real(np.conj(I) * 1j * c * V[bus])
            dvm = 2.0 * np.real(np.conj(I) * c * np.exp(1j * va[bus]))
            is_ref = bus == ref
            is_pv = grid.pv[bus]
            is_pq = ~is_pv & ~is_ref
            if np.any(is_pq):
                add_hx(rr[is_pq], vm_col[bus[is_pq]], dvm[is_pq])
            if np.any(is_pv):
                add_hw(rr[is_pv], w_vpv[bus[is_pv]], dvm[is_pv])
            if np.any(is_ref):
                add_hw(rr[is_ref], np.zeros(np.sum(is_ref), dtype=int), dvm[is_ref])
            if np.any(~is_ref):
                add_hx(rr[~is_ref], th_col[bus[~is_ref]], dtheta[~is_ref])

        emit(r_lf, f, cff, If)
        emit(r_lf, t, cft, If)
        emit(r_lt, f, ctf, It)
        emit(r_lt, t, ctt, It)

    # p0 and q0 rows
    p0_row = n_vq + 2 * nb_r
    q0_row = p0_row + 1
    h_net[p0_row] = Pnet[ref]
    h_net[q0_row] = Qnet[ref]
    add_hx([p0_row] * (n - 1), th_col[nonref], dP_dth[ref, nonref].toarray().ravel())
    add_hx([p0_row] * n_pq, vm_col[pq], dP_dvm[ref, pq].toarray().ravel())
    add_hw([p0_row], [0], [dP_dvm[ref, ref]])
    add_hw([p0_row] * n_pv, w_vpv[pv_buses], dP_dvm[ref, pv_buses].toarray().ravel())
    add_hx([q0_row] * (n - 1), th_col[nonref], dQ_dth[ref, nonref].toarray().ravel())
    add_hx([q0_row] * n_pq, vm_col[pq], dQ_dvm[ref, pq].toarray().ravel())
    add_hw([q0_row], [0], [dQ_dvm[ref, ref]])
    add_hw([q0_row] * n_pv, w_vpv[pv_buses], dQ_dvm[ref, pv_buses].toarray().ravel())

    Hx = csr_matrix((np.concatenate(vals_hx), (np.concatenate(rows_hx), np.concatenate(cols_hx))),
                    shape=(n_net, n_x)) if vals_hx else csr_matrix((n_net, n_x))
    Hw = csr_matrix((np.concatenate(vals_hw), (np.concatenate(rows_hw), np.concatenate(cols_hw))),
                    shape=(n_net, n_w)) if vals_hw else csr_matrix((n_net, n_w))
    Hx.eliminate_zeros()
    Hw.eliminate_zeros()

    # Output limits aligned with the network rows.
    lo_net = np.full(n_net, -np.inf)
    hi_net = np.full(n_net, np.inf)
    lo_net[v_rows] = grid.bus_vmin[v_buses] ** 2
    hi_net[v_rows] = grid.bus_vmax[v_buses] ** 2
    qmin_sum = np.bincount(grid.unit_bus, weights=grid.unit_qmin, minlength=n)
    qmax_sum = np.bincount(grid.unit_bus, weights=grid.unit_qmax, minlength=n)
    lo_net[q_rows] = qmin_sum[pv_buses] - Qd[pv_buses]
    hi_net[q_rows] = qmax_sum[pv_buses] - Qd[pv_buses]
    if nb_r:
        lo_net[r_lf] = lo_net[r_lt] = -np.inf
        hi_net[r_lf] = hi_net[r_lt] = grid.branch_rate_a[rated] ** 2
    p0min = float(np.sum(grid.unit_pmin[grid.ref_units]) - Pd[ref])
    p0max = float(np.sum(grid.unit_pmax[grid.ref_units]) - Pd[ref])
    q0min = float(np.sum(grid.unit_qmin[grid.ref_units]) - Qd[ref])
    q0max = float(np.sum(grid.unit_qmax[grid.ref_units]) - Qd[ref])
    lo_net[p0_row] = p0min
    hi_net[p0_row] = p0max
    lo_net[q0_row] = q0min
    hi_net[q0_row] = q0max

    # OFO input at the measurement and cost linear terms.
    u0 = np.zeros(n_w)
    u0[0] = meas.vset[ref]
    u0[w_pg[free]] = meas.pg[free] - alpha[free] * meas.k
    u0[w_vpv[pv_buses]] = meas.vset[pv_buses]
    dC = 2.0 * grid.unit_cost[:, 0] * meas.pg + grid.unit_cost[:, 1]
    gd = np.zeros(n_w)
    gd[w_pg[free]] = dC[free]
    cp0 = float(np.sum(grid.unit_beta[grid.ref_units] * dC[grid.ref_units]))
    ck = float(np.sum(alpha[free] * dC[free]))

    return Linearization(
        n_x=n_x, n_w=n_w, Gx=Gx, Gw=Gw, lu=lu, h_net=h_net, Hx=Hx, Hw=Hw,
        lo_net=lo_net, hi_net=hi_net, u0=u0, k0=meas.k, vgroups=_voltage_groups(grid),
        gd=gd, cp0=cp0, ck=ck, w_vref=0, w_pg=w_pg, w_vpv=w_vpv,
        free_units=free, pv=pv_buses, pq=pq, ref=ref)


def _grab(A, rows, cols):
    """A[i, j] for paired arrays (scipy sparse fancy indexing returns a 1xN matrix)."""
    return np.asarray(A[rows, cols]).ravel()


def _network_row_data(lin):
    """Finite network limits as QP rows: sign*(pred - lim) <= 0 after scaling."""
    lo_idx = np.flatnonzero(np.isfinite(lin.lo_net))
    hi_idx = np.flatnonzero(np.isfinite(lin.hi_net))
    src = np.concatenate([lo_idx, hi_idx])
    sign = np.concatenate([-np.ones(len(lo_idx)), np.ones(len(hi_idx))])
    lim = np.concatenate([lin.lo_net[lo_idx], lin.hi_net[hi_idx]])
    b = sign * (lim - lin.h_net[src])
    c = np.maximum(np.abs(lim), 1e-2)
    return src, sign, lim, b, c


def _unit_row_data(grid, meas, u0, lin):
    """Unit output rows ±(w_pg + alpha*dk) <= limit, sparse in w."""
    free = grid.free_units
    alpha = meas.weights
    g = free[alpha[free] > 0]
    m = len(g)
    if m == 0:
        A = csr_matrix((0, lin.n_w))
        return A, np.zeros(0), np.zeros(0), np.zeros(0)
    cols = lin.w_pg[g]
    signs = np.concatenate([np.ones(m), -np.ones(m)])
    gg = np.concatenate([g, g])
    cols2 = np.concatenate([cols, cols])
    lim = np.concatenate([grid.unit_pmax[g], grid.unit_pmin[g]])
    ak = signs * alpha[gg]
    b = signs * (lim - u0[cols2] - alpha[gg] * lin.k0)
    c = np.maximum(np.abs(lim), 1e-2)
    A = csr_matrix((signs, (np.arange(2 * m), cols2)), shape=(2 * m, lin.n_w))
    return A, ak, b, c


def _row_sensitivities(lin, src):
    """Dense output sensitivities for the requested network rows via adjoint solves."""
    m = len(src)
    if m == 0:
        return np.zeros((0, lin.n_w))
    Hx_rows = lin.Hx[src]
    Hw_rows = lin.Hw[src]
    M = Hx_rows.T.toarray()
    Z = lin.lu.solve(M, trans="T")  # Gx^{-T} Hx_rows^T
    return Hw_rows.toarray() - (lin.Gw.T @ Z).T


def _p0_k_sensitivities(lin):
    """d(p0)/dw and dk/dw by two adjoint solves."""
    n_x = lin.n_x
    p0_row = len(lin.h_net) - 2
    rhs = np.zeros((n_x, 2))
    rhs[:, 0] = lin.Hx[p0_row].toarray().ravel()
    rhs[n_x - 1, 1] = 1.0
    Z = lin.lu.solve(rhs, trans="T")
    S_p0 = lin.Hw[p0_row].toarray().ravel() - (lin.Gw.T @ Z[:, 0]).ravel()
    S_k = -(lin.Gw.T @ Z[:, 1]).ravel()
    return S_p0, S_k


def _step_bounds(grid, lin, u0, params, dt):
    """Box/ramp/dv_max bounds on the input step w."""
    if dt <= 0:
        raise ValueError("dt must be positive")
    n_w = lin.n_w
    ul = np.zeros(n_w)
    uu = np.zeros(n_w)
    ul[lin.w_vref] = grid.bus_vmin[grid.ref]
    uu[lin.w_vref] = grid.bus_vmax[grid.ref]
    free = lin.free_units
    ul[lin.w_pg[free]] = grid.unit_pmin[free]
    uu[lin.w_pg[free]] = grid.unit_pmax[free]
    ul[lin.w_vpv[lin.pv]] = grid.bus_vmin[lin.pv]
    uu[lin.w_vpv[lin.pv]] = grid.bus_vmax[lin.pv]
    ramp = np.full(n_w, np.inf)
    ramp[lin.w_pg[free]] = grid.unit_ramp[free]
    if np.isinf(dt):
        l = ul - u0
        u = uu - u0
    else:
        r = np.where(np.isinf(ramp), np.inf, ramp * (dt / 60.0))
        l = np.maximum(ul - u0, -r)
        u = np.minimum(uu - u0, r)
    voltage_slots = [lin.w_vref] + [lin.w_vpv[b] for b in lin.pv]
    l[voltage_slots] = np.maximum(l[voltage_slots], -params.dv_max)
    u[voltage_slots] = np.minimum(u[voltage_slots], params.dv_max)
    return l, u


def _zero_step_from_lin(grid, lin, meas):
    """Unchanged set-points from the measured input (used on a singular Jacobian)."""
    vset = np.full(grid.n_bus, np.nan)
    vset[grid.ref] = lin.u0[lin.w_vref]
    vset[lin.pv] = lin.u0[lin.w_vpv[lin.pv]]
    pg_set = np.zeros(grid.n_unit)
    pg_set[lin.free_units] = lin.u0[lin.w_pg[lin.free_units]]
    Pd, _ = grid._agg_loads(meas.pd, meas.qd)
    pg_set[grid.ref_units] = grid.unit_beta[grid.ref_units] * (meas.p0_sched + Pd[grid.ref])
    return Step(vset=vset, pg_set=pg_set, dk=0.0, qp_ok=False, qp_solves=0,
                qp_rows=0, qp_slack=np.nan, t_sens=0.0, t_qp=0.0)


def _failed_step(grid, meas):
    """Unchanged scheduled set-points when the measurement power flow failed."""
    return Step(vset=meas.vset.copy(), pg_set=meas.pg.copy(), dk=0.0, qp_ok=False,
                qp_solves=0, qp_rows=0, qp_slack=np.nan, t_sens=0.0, t_qp=0.0)


def ofo_step(grid, meas, params, dt, keep=()):
    """One OFO step: solve the input-space QP with the state eliminated.

    ``keep``: rows in the QP from the start (``qp_added`` of earlier steps), which saves solves.
    """
    if dt <= 0:
        raise ValueError("dt must be positive")
    if not np.isfinite(params.penalty):
        raise ValueError("penalty=inf is not supported")

    t0 = time.perf_counter()
    if not meas.converged or not np.all(np.isfinite(meas.vm)) or not np.all(np.isfinite(meas.va)):
        return _failed_step(grid, meas)
    lin = linearize(grid, meas)
    t_sens = time.perf_counter() - t0
    if lin.lu is None:
        step = _zero_step_from_lin(grid, lin, meas)
        step.t_sens = t_sens
        return step

    # B weights: power inputs get G, voltage set-points get G_v
    B = np.full(lin.n_w, params.G)
    B[lin.w_vref] = params.G_v
    B[lin.w_vpv[lin.pv]] = params.G_v

    l, u = _step_bounds(grid, lin, lin.u0, params, dt)
    src, sign, lim, b, c = _network_row_data(lin)
    n_net = len(src)
    b_scaled = b / c
    active = b < params.screen
    active[list(keep)] = True

    A_unit, ak_unit, b_unit, c_unit = _unit_row_data(grid, meas, lin.u0, lin)
    n_unit_rows = A_unit.shape[0]
    A_unit_scaled = diags(1.0 / c_unit) @ A_unit if n_unit_rows else A_unit
    ak_unit_scaled = ak_unit / c_unit if n_unit_rows else ak_unit
    b_unit_scaled = b_unit / c_unit if n_unit_rows else b_unit
    active_unit = np.ones(n_unit_rows, dtype=bool)
    active_full = np.concatenate([active, active_unit])
    n_rows = n_net + n_unit_rows

    S_p0, S_k = _p0_k_sensitivities(lin)

    env = _grb_env()
    model = gp.Model(env=env)
    # Default Method (-1) passed acceptance with the larger margin (vs Method=1).
    model.Params.OutputFlag = 0

    w = model.addMVar(lin.n_w, lb=l, ub=u, name="w")
    dk = model.addMVar(1, lb=-gp.GRB.INFINITY, name="dk")
    model.addConstr(dk == S_k @ w)
    s = model.addMVar(n_rows, lb=0.0, name="s")
    for group in lin.vgroups:
        for j in group[1:]:
            model.addConstr(w[j] == w[group[0]])

    def add_rows(rows):
        rows = np.asarray(rows, dtype=int)
        net_rows = rows[rows < n_net]
        unit_idx = rows[rows >= n_net] - n_net
        if len(net_rows):
            S = _row_sensitivities(lin, src[net_rows])
            A = sign[net_rows, None] * S / c[net_rows, None]
            model.addConstr(A @ w - s[net_rows] <= b_scaled[net_rows])
        if len(unit_idx):
            model.addConstr(
                A_unit_scaled[unit_idx] @ w
                + ak_unit_scaled[unit_idx] * dk[0]
                - s[unit_idx + n_net]
                <= b_unit_scaled[unit_idx])

    add_rows(np.flatnonzero(active_full))

    Bdiag = diags(B)
    obj = w @ Bdiag @ w + 2.0 * lin.gd @ w + 2.0 * lin.cp0 * (S_p0 @ w) + 2.0 * lin.ck * dk[0]
    obj = obj + params.penalty * s.sum()
    model.setObjective(obj, gp.GRB.MINIMIZE)

    qp_solves = 0
    qp_added = []
    while True:
        model.optimize()
        qp_solves += 1
        if model.Status not in (gp.GRB.OPTIMAL, gp.GRB.SUBOPTIMAL):
            model.dispose()
            step = _zero_step_from_lin(grid, lin, meas)
            step.qp_solves = qp_solves
            step.qp_rows = int(np.sum(active_full))
            step.t_sens = t_sens
            step.t_qp = time.perf_counter() - t0 - t_sens
            return step
        wv = np.array(w.X)
        dkv = float(dk.X[0])
        # exact linearized violation of every row from ONE forward power-flow solve
        dx = lin.lu.solve(-(lin.Gw @ wv))
        pred = lin.h_net + lin.Hx @ dx + lin.Hw @ wv
        viol_net = sign * (pred[src] - lim) / c
        viol_unit = (A_unit_scaled @ wv + ak_unit_scaled * dkv - b_unit_scaled) if n_unit_rows else np.zeros(0)
        viol = np.concatenate([viol_net, viol_unit])
        add = (~active_full) & (viol > 1e-7)
        if not np.any(add):
            break
        rows = np.flatnonzero(add)
        add_rows(rows)
        active_full[rows] = True
        qp_added.extend(rows.tolist())

    wv = np.clip(wv, l, u)
    qp_slack = float(np.max(s.X[active_full])) if np.any(active_full) else 0.0
    t_qp = time.perf_counter() - t0 - t_sens

    # set-points from the step
    vset = np.full(grid.n_bus, np.nan)
    vset[grid.ref] = lin.u0[lin.w_vref] + wv[lin.w_vref]
    vset[lin.pv] = lin.u0[lin.w_vpv[lin.pv]] + wv[lin.w_vpv[lin.pv]]
    pg_set = np.zeros(grid.n_unit)
    pg_set[lin.free_units] = lin.u0[lin.w_pg[lin.free_units]] + wv[lin.w_pg[lin.free_units]]
    Pd, _ = grid._agg_loads(meas.pd, meas.qd)
    pg_set[grid.ref_units] = grid.unit_beta[grid.ref_units] * (meas.p0_sched + Pd[grid.ref])

    step = Step(vset=vset, pg_set=pg_set, dk=float(S_k @ wv), qp_ok=True,
                qp_solves=qp_solves, qp_rows=int(np.sum(active_full)), qp_slack=qp_slack,
                t_sens=t_sens, t_qp=t_qp, qp_added=qp_added)
    model.dispose()
    return step


def sensitivity_dense(grid, meas):
    """Dense output sensitivities w.r.t. the Python input order (for tests)."""
    lin = linearize(grid, meas)
    if lin.lu is None:
        raise RuntimeError("singular power flow Jacobian")
    R = -lin.lu.solve(lin.Gw.toarray())
    S_net = lin.Hw.toarray() + lin.Hx @ R
    n = grid.n_bus
    out = {}
    row = 0
    v = {}
    for bus in [grid.ref] + list(grid.pq):
        v[int(bus)] = S_net[row, :].copy()
        row += 1
    out["v"] = v
    q = {}
    for bus in lin.pv:
        q[int(bus)] = S_net[row, :].copy()
        row += 1
    out["q"] = q
    lf = {}
    lt = {}
    rated = np.flatnonzero(grid.branch_rate_a > 0.0)
    for i in rated:
        lf[int(i)] = S_net[row, :].copy()
        row += 1
        lt[int(i)] = S_net[row, :].copy()
        row += 1
    out["lf"] = lf
    out["lt"] = lt
    out["p0"] = S_net[row, :].copy()
    row += 1
    out["q0"] = S_net[row, :].copy()
    row += 1
    krow = R[lin.n_x - 1, :].copy()
    pg = {}
    for g in grid.free_units:
        if meas.weights[g] > 0:
            col = lin.w_pg[g]
            pg[int(g)] = (np.eye(lin.n_w)[col] + meas.weights[g] * krow).copy()
    out["pg"] = pg
    out["k"] = krow
    return out
