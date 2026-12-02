"""Optional CasADi backend of ``linearize``: the Jacobians by automatic differentiation.

Selected with ``OfoParams(jacobian="casadi")``; needs the optional dependency
(``uv sync --extra casadi``). The default backend ("analytic") writes the
derivatives out by hand and gives the same matrices.

The power balance g(x, w) and the network outputs h(x, w) are written once as
CasADi SX expressions in the state x and control w of ``linearize``, with the
reference angle and the distributed-slack weights per bus as parameters, since
they change from step to step. CasADi derives Gx, Gw, Hx and Hw from them. The
expressions depend on the topology (Ybus, PV buses, rated branches), so they
are built once per ``Grid`` object (about 0.5 s for case1354; ``with_outage``
returns a new object) and evaluated at every step.
"""
from __future__ import annotations

import weakref

import numpy as np
from scipy.sparse import csc_matrix, csr_matrix

try:
    import casadi as ca
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        'OfoParams(jacobian="casadi") needs the optional dependency casadi: uv sync --extra casadi'
    ) from exc


_MODELS = weakref.WeakKeyDictionary()   # Grid -> _Model, freed together with the grid


def _dm(A):
    """scipy sparse matrix as a CasADi DM with the same sparsity."""
    A = csc_matrix(A)
    A.sort_indices()
    sp = ca.Sparsity(A.shape[0], A.shape[1], A.indptr.tolist(), A.indices.tolist())
    return ca.DM(sp, A.data.tolist())


def _sel(n_rows, rows, cols, n_cols):
    """CasADi 0/1 matrix with ones at (rows, cols)."""
    return _dm(csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(n_rows, n_cols)))


class _Model:
    """Compiled CasADi function of one grid topology with preallocated buffers."""

    def __init__(self, grid, maps):
        n_x, n_w, th_col, vm_col, w_pg, w_vpv = maps
        n = grid.n_bus
        ref, nonref, pq = grid.ref, grid.nonref, grid.pq
        pv = np.flatnonzero(grid.pv)
        free = grid.free_units
        self.ybus = grid.Ybus          # identity of the topology this model was built for
        self.pv_mask = grid.pv.copy()
        self.n_x, self.n_w = n_x, n_w
        self.x_th, self.x_vm = th_col[nonref], vm_col[pq]
        self.w_vpv = w_vpv[pv]
        self.nonref, self.pq, self.pv, self.ref = nonref, pq, pv, ref
        self.unit_bus = grid.unit_bus

        x = ca.SX.sym("x", n_x)
        w = ca.SX.sym("w", n_w)
        th_ref = ca.SX.sym("th_ref")
        alpha_bus = ca.SX.sym("alpha_bus", n)

        # bus angles and magnitudes from x, w and the reference angle
        e_ref = np.zeros(n)
        e_ref[ref] = 1.0
        th = ca.mtimes(_sel(n, nonref, th_col[nonref], n_x), x) + ca.DM(e_ref) * th_ref
        vm = (ca.mtimes(_sel(n, pq, vm_col[pq], n_x), x)
              + ca.mtimes(_sel(n, np.r_[ref, pv], np.r_[0, w_vpv[pv]], n_w), w))
        e = vm * ca.cos(th)
        f = vm * ca.sin(th)

        def current(Y):
            G, B = _dm(Y.real), _dm(Y.imag)
            return ca.mtimes(G, e) - ca.mtimes(B, f), ca.mtimes(B, e) + ca.mtimes(G, f)

        Ir, Ii = current(grid.Ybus)
        P = e * Ir + f * Ii
        Q = f * Ir - e * Ii

        # power balance: P at every bus, Q at PQ buses (constant loads do not change the Jacobians)
        k = x[n_x - 1]
        Cpg = _sel(n, grid.unit_bus[free], w_pg[free], n_w)
        g = ca.vertcat(P - ca.mtimes(Cpg, w) - alpha_bus * k, Q[pq.tolist()])

        # network outputs in the row order of linearize
        rated = np.flatnonzero(grid.branch_rate_a > 0.0)
        nb = len(rated)
        Ifr, Ifi = current(grid.Yf.tocsr()[rated])
        Itr, Iti = current(grid.Yt.tocsr()[rated])
        order = np.empty(2 * nb, dtype=int)
        order[0::2] = np.arange(nb)
        order[1::2] = nb + np.arange(nb)
        lflt = ca.vertcat(Ifr ** 2 + Ifi ** 2, Itr ** 2 + Iti ** 2)[order.tolist()]
        # dense: rows of out-of-service rated branches are structural zeros
        h = ca.densify(ca.vertcat(vm[np.r_[ref, pq].tolist()] ** 2, Q[pv.tolist()], lflt, P[ref], Q[ref]))

        # Jacobians are returned transposed: the CCS arrays of J.T are the CSR arrays of J
        jacs = [ca.jacobian(g, x), ca.jacobian(g, w), ca.jacobian(h, x), ca.jacobian(h, w)]
        self.fun = ca.Function("linearize", [x, w, th_ref, alpha_bus], [h] + [J.T for J in jacs])
        self.shapes = [J.shape for J in jacs]
        self.patterns = []
        for i in range(1, 5):
            sp = self.fun.sparsity_out(i)
            self.patterns.append((np.array(sp.colind(), dtype=np.int32), np.array(sp.row(), dtype=np.int32)))

        # preallocated arguments and results, read and written in place by the evaluation
        self.x = np.zeros(n_x)
        self.w = np.zeros(n_w)
        self.th_ref = np.zeros(1)
        self.alpha_bus = np.zeros(n)
        self.res = [np.zeros(self.fun.sparsity_out(i).nnz()) for i in range(5)]
        self.buf, self.eval = self.fun.buffer()
        for i, a in enumerate((self.x, self.w, self.th_ref, self.alpha_bus)):
            self.buf.set_arg(i, memoryview(a))
        for i, r in enumerate(self.res):
            self.buf.set_res(i, memoryview(r))

    def matches(self, grid):
        return self.ybus is grid.Ybus and np.array_equal(self.pv_mask, grid.pv)

    def evaluate(self, meas):
        """Gx, Gw, h_net, Hx, Hw at the measured state (Gx/Gw/Hx/Hw as CSR)."""
        self.x[self.x_th] = meas.va[self.nonref]
        self.x[self.x_vm] = meas.vm[self.pq]
        self.x[-1] = meas.k
        self.w[0] = meas.vm[self.ref]
        self.w[self.w_vpv] = meas.vm[self.pv]
        self.th_ref[0] = meas.va[self.ref]
        self.alpha_bus[:] = np.bincount(self.unit_bus, weights=meas.weights, minlength=len(self.alpha_bus))
        self.eval()
        Gx, Gw, Hx, Hw = (
            csr_matrix((r.copy(), indices, indptr), shape=shape)
            for r, (indptr, indices), shape in zip(self.res[1:], self.patterns, self.shapes))
        return Gx, Gw, self.res[0].copy(), Hx, Hw


def jacobians(grid, meas, maps):
    """Gx, Gw, h_net, Hx, Hw of ``linearize`` by CasADi, building the model on first use for this grid."""
    model = _MODELS.get(grid)
    if model is None or not model.matches(grid):
        model = _Model(grid, maps)
        _MODELS[grid] = model
    return model.evaluate(meas)
