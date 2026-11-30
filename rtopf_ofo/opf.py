"""Traditional AC OPF wrapper around ``pandapower.runopp``."""
from __future__ import annotations

import copy
import time

import numpy as np
import pandapower as pp
import pandapower.pypower.opf_consfcn
from scipy.sparse import coo_matrix

from .grid import GridState


class _ColumnAssembly:
    """Stands in for the lil_matrix of pandapower's OPF constraints: the only use is one assignment ``M[:, cols] = A``,
    which takes over 90 % of the OPF time with a lil_matrix (13 s instead of 1 s for 1354 buses, pandapower 3.5.6)."""

    def __init__(self, shape):
        self.shape = shape

    def __setitem__(self, key, A):
        A = A.tocoo()
        cols = np.ravel(key[1])[A.col]
        self._M = coo_matrix((A.data, (A.row, cols)), shape=self.shape).tocsr()

    @property
    def T(self):
        return self._M.T


pandapower.pypower.opf_consfcn.lil_matrix = _ColumnAssembly


def solve_opf(grid, pd, qd):
    """Solve the AC OPF at the loads ``pd``/``qd`` (p.u., per load in grid
    order) and return ``(GridState, cost, seconds)``.

    Generator costs, voltage limits and branch limits are the ones of the
    case; the angle reference is shifted to bus ``grid.ref``. Branch limits
    are current limits (like the OFO), not the apparent power limits of
    PowerModels, and angle difference limits are not modelled: the cost is
    slightly below the PowerModels AC OPF.
    """
    base = grid.baseMVA
    net = copy.deepcopy(grid.net)
    net.poly_cost = net.poly_cost.iloc[0:0]

    net.load["p_mw"] = np.asarray(pd, dtype=float) * base
    net.load["q_mvar"] = np.asarray(qd, dtype=float) * base
    net.bus["min_vm_pu"] = grid.bus_vmin
    net.bus["max_vm_pu"] = grid.bus_vmax
    net.gen["in_service"] = grid.unit_in_service
    net.gen["controllable"] = True
    net.gen["min_p_mw"] = grid.unit_pmin * base
    net.gen["max_p_mw"] = grid.unit_pmax * base
    net.gen["min_q_mvar"] = grid.unit_qmin * base
    net.gen["max_q_mvar"] = grid.unit_qmax * base
    net.gen["vm_pu"] = 1.0

    gencost = grid.mpc["gencost"].astype(float)
    for g in range(grid.n_unit):
        pp.create_poly_cost(
            net,
            int(g),
            "gen",
            cp0_eur=float(gencost[g, 6]),
            cp1_eur_per_mw=float(gencost[g, 5]),
            cp2_eur_per_mw2=float(gencost[g, 4]),
        )

    t0 = time.perf_counter()
    pp.runopp(net, init="flat", calculate_voltage_angles=True, suppress_warnings=True)
    seconds = time.perf_counter() - t0

    if not bool(getattr(net, "OPF_converged", True)):
        raise RuntimeError("pandapower.runopp did not converge")

    vm = net.res_bus.vm_pu.to_numpy(dtype=float).copy()
    va = np.deg2rad(net.res_bus.va_degree.to_numpy(dtype=float)).copy()
    va -= va[grid.ref]
    pg_mw = net.res_gen.p_mw.to_numpy(dtype=float)
    qg_mv = net.res_gen.q_mvar.to_numpy(dtype=float)
    cost = float(np.sum(gencost[:, 4] * pg_mw ** 2 + gencost[:, 5] * pg_mw + gencost[:, 6]))
    state = GridState(vm=vm, va=va, pg=pg_mw / base, qg=qg_mv / base)
    return state, cost, seconds
