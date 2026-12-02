"""Scenario layer: base load profile, per-load noise, events and clock."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class LoadProfiles:
    """Per-unit load profiles: multipliers and p.u. active/reactive power per load."""
    load_ids: np.ndarray # index of the loads in the grid (1-based)
    mult: np.ndarray # scaling multipliers for each load and instant
    pd: np.ndarray
    qd: np.ndarray


def _minutes_from_midnight(hhmm: str) -> int:
    hh, mm = hhmm.split(":")
    return 60 * int(hh) + int(mm)


def _interp(x: np.ndarray, y: np.ndarray, xq: float) -> float:
    """Interpolate a value at xq from the data points (x, y)."""
    i = int(np.searchsorted(x, xq, side="right") - 1)
    if i < 0:
        return float(y[0])
    if i >= len(x) - 1:
        return float(y[-1])
    return float(y[i] + (y[i + 1] - y[i]) * (xq - x[i]) / (x[i + 1] - x[i]))


def base_profile(csv: str, t_start: str = "06:00", t_end: str = "12:00", dt: float = 6.0):
    """Return ``(t, p)``: seconds from ``t_start`` and the BPA load profile
    linearly interpolated to ``dt``-second steps, normalized to a maximum of one.
    """
    raw = pd.read_csv(csv, comment="#")
    ts = np.array([_minutes_from_midnight(str(v)) for v in raw.iloc[:, 0]], dtype=float)
    mw = raw.iloc[:, 1].to_numpy(dtype=float)

    t0 = _minutes_from_midnight(t_start)
    t1 = _minutes_from_midnight(t_end)
    if t0 < ts[0] or t1 > ts[-1]:
        raise ValueError("window must lie within the CSV time coverage")

    duration = 60.0 * (t1 - t0)
    n = int(round(duration / dt))
    if not np.isclose(n * dt, duration, rtol=1e-12, atol=1e-12):
        raise ValueError("window length must be a multiple of dt")
    t = np.arange(n + 1, dtype=float) * dt

    lo = int(np.searchsorted(ts, t0, side="left"))
    hi = int(np.searchsorted(ts, t1, side="right") - 1)
    peak = float(max(mw[lo:hi + 1].max(), _interp(ts, mw, t0), _interp(ts, mw, t1)))
    p = np.array([_interp(ts, mw, t0 + ti / 60.0) for ti in t], dtype=float)
    return t, p / peak


def load_profiles(grid, p, c: float = 0.2, sigma_max: float = np.inf, rng=None):
    """Build per-unit load profiles from the base profile ``p``.

    Each nonzero load gets white noise on its multiplier with standard
    deviation ``min(c / sqrt(|load MW|), sigma_max)``.
    """
    if rng is None:
        rng = np.random.default_rng()
    loads = grid.net.load
    n_loads = len(loads)
    base_mva = grid.baseMVA
    t_len = len(p)

    pd0 = loads.p_mw.to_numpy(dtype=float) / base_mva
    qd0 = loads.q_mvar.to_numpy(dtype=float) / base_mva
    load_ids = np.arange(1, n_loads + 1, dtype=int)

    mult = np.empty((n_loads, t_len))
    p_arr = np.asarray(p, dtype=float)
    for k in range(n_loads):
        if pd0[k] == 0.0:
            mult[k, :] = p_arr
        else:
            amp = min(c / np.sqrt(abs(base_mva * pd0[k])), sigma_max)
            mult[k, :] = p_arr + amp * rng.standard_normal(t_len)

    pd = mult * pd0[:, None]
    qd = mult * qd0[:, None]
    return LoadProfiles(load_ids=load_ids, mult=mult, pd=pd, qd=qd)


def event_multiplier(t, drop=(300.0, 900.0, 0.5), rise=(3000.0, 1.5)):
    """Load multiplier m(t): 1 outside events, ``drop[2]`` on
    ``[drop[0], drop[1])``, and ``rise[1]`` from ``rise[0]`` on.
    """
    t = np.asarray(t, dtype=float)
    ts, te, dv = drop
    rs, rv = rise
    m = np.ones(len(t))
    m[(t >= ts) & (t < te)] = dv
    m[t >= rs] = rv
    return m


def scale_loads(lp: LoadProfiles, m) -> LoadProfiles:
    """Scale a load-profile tuple by per-instant multipliers ``m``."""
    m = np.asarray(m, dtype=float)
    return LoadProfiles(
        load_ids=lp.load_ids.copy(),
        pd=lp.pd * m[None, :],
        qd=lp.qd * m[None, :],
        mult=lp.mult * m[None, :],
    )


def clock(s: float) -> str:
    """``"hh:mm:ss"`` for ``s`` seconds after 00:00."""
    c = int(round(s))
    return f"{c // 3600:02d}:{(c % 3600) // 60:02d}:{c % 60:02d}"
