"""G1 quality gate: exact nearest-neighbour fly-outliers + user adjudication.

V2.1: 0.1.0 uses EXACT brute-force O(N^2) NN. Typical single rep = 100-500
stores where this is comfortably sub-second; correctness beats throughput
(reviewer ruling). A provable-stopping ring-expansion grid is deferred to
0.2 with an equivalence test against this implementation.

Contract: C1.2 (whole-batch rigid CRS shift is UNDETECTABLE from internal
geometry - a theorem - so this module does not claim otherwise), C8 (gate
fails closed until every suspect is adjudicated).
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Dict, List, Sequence, Tuple

from spatial_ca.geometry import CleanResult, XY, project_km


def _exact_nn_distances_km(xy: Sequence[XY]) -> List[float]:
    """Exact Euclidean nearest-neighbour distance per point via provable-stopping grid.

    Uses squared distances and a uniform grid sized from the interquartile span
    so dense urban clusters and far fly-out points are both exact and sub-quadratic:
    expanding Chebyshev rings stop as soon as the exact box lower bound reaches
    best_d2, with O(N) direct fallback for isolated fly-out outliers beyond ring 8.
    """
    n = len(xy)
    if n < 2:
        return [0.0] * n
    xs = [p[0] for p in xy]
    ys = [p[1] for p in xy]
    if n <= 64:
        nn = [0.0] * n
        for i in range(n):
            xi, yi = xs[i], ys[i]
            best = float("inf")
            for j in range(n):
                if j != i:
                    dx = xi - xs[j]
                    dy = yi - ys[j]
                    d2 = dx * dx + dy * dy
                    if d2 < best:
                        best = d2
            nn[i] = math.sqrt(best)
        return nn

    sxs = sorted(xs)
    sys = sorted(ys)
    q1, q3 = n // 4, (3 * n) // 4
    span_x = max(sxs[q3] - sxs[q1], (sxs[-1] - sxs[0]) * 0.05, 1e-4)
    span_y = max(sys[q3] - sys[q1], (sys[-1] - sys[0]) * 0.05, 1e-4)
    s = max(math.sqrt(span_x * span_y / max(1.0, n * 0.5)), 1e-4)
    inv_s = 1.0 / s

    grid: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    gx_arr = [0] * n
    gy_arr = [0] * n
    for idx in range(n):
        gx = math.floor(xs[idx] * inv_s)
        gy = math.floor(ys[idx] * inv_s)
        gx_arr[idx] = gx
        gy_arr[idx] = gy
        grid[(gx, gy)].append(idx)

    # Guard degenerate hyper-dense bucket where one cell holds most points
    if len(grid) < 4:
        nn = [0.0] * n
        for i in range(n):
            xi, yi = xs[i], ys[i]
            best = float("inf")
            for j in range(n):
                if j != i:
                    dx = xi - xs[j]
                    dy = yi - ys[j]
                    d2 = dx * dx + dy * dy
                    if d2 < best:
                        best = d2
            nn[i] = math.sqrt(best)
        return nn

    nn = [0.0] * n
    grid_get = grid.get
    max_ring = 8
    for i in range(n):
        xi, yi = xs[i], ys[i]
        gx, gy = gx_arr[i], gy_arr[i]
        best = float("inf")

        bucket = grid_get((gx, gy))
        if bucket:
            for j in bucket:
                if j != i:
                    dx = xi - xs[j]
                    dy = yi - ys[j]
                    d2 = dx * dx + dy * dy
                    if d2 < best:
                        best = d2

        r = 1
        stopped = False
        while r <= max_ring:
            # Exact minimum distance from (xi, yi) to any cell with max(|cx-gx|, |cy-gy|) >= r
            lb = min(
                xi - (gx - r + 1) * s,
                (gx + r) * s - xi,
                yi - (gy - r + 1) * s,
                (gy + r) * s - yi,
            )
            if lb > 0.0 and lb * lb >= best:
                stopped = True
                break
            for cx in range(gx - r, gx + r + 1):
                for cy in (gy - r, gy + r):
                    b = grid_get((cx, cy))
                    if b:
                        for j in b:
                            dx = xi - xs[j]
                            dy = yi - ys[j]
                            d2 = dx * dx + dy * dy
                            if d2 < best:
                                best = d2
            for cy in range(gy - r + 1, gy + r):
                for cx in (gx - r, gx + r):
                    b = grid_get((cx, cy))
                    if b:
                        for j in b:
                            dx = xi - xs[j]
                            dy = yi - ys[j]
                            d2 = dx * dx + dy * dy
                            if d2 < best:
                                best = d2
            r += 1

        if not stopped:
            lb = min(
                xi - (gx - r + 1) * s,
                (gx + r) * s - xi,
                yi - (gy - r + 1) * s,
                (gy + r) * s - yi,
            )
            if lb <= 0.0 or lb * lb < best:
                for j in range(n):
                    if j != i:
                        dx = xi - xs[j]
                        dy = yi - ys[j]
                        d2 = dx * dx + dy * dy
                        if d2 < best:
                            best = d2

        nn[i] = math.sqrt(best)
    return nn


def find_suspects(clean: CleanResult, *, nn_factor: float = 8.0,
                  min_kept: int = 8, abs_floor_km: float = 10.0) -> List[Dict]:
    """Flag points far from ALL neighbours: NN >= max(nn_factor x median NN,
    abs_floor_km). The absolute floor matters in ultra-dense urban clouds
    (Guangzhou: median NN ~40 m makes a legitimate 380 m neighbour look 9x
    outlying); a fly-out must be geographically FAR, km-scale - only such
    points can explode a hull (Tianjin 110/110; Guangzhou holdout false
    positives, 2026-09-11)."""
    pts = clean.points
    n = len(pts)
    if n < max(min_kept, 4):
        return []
    xy = project_km(pts)[0]
    nn = _exact_nn_distances_km(xy)
    med = sorted(nn)[n // 2]
    if med <= 1e-6:
        return []
    thresh = max(nn_factor * med, abs_floor_km)
    return [{"original_index": clean.kept_indices[pos],
             "clean_position": pos, "reason": "far_outlier",
             "nn_km": round(nn[pos], 2),
             "lng": pts[pos][0], "lat": pts[pos][1]}
            for pos in range(n) if nn[pos] > thresh]


def adjudicate(clean: CleanResult, suspects: Sequence[Dict], *,
               confirm_drop: Sequence[int] = (),
               confirm_keep: Sequence[int] = ()) -> Dict:
    """Apply user decisions over ORIGINAL row indices; fail closed otherwise."""
    drop = set(confirm_drop)
    keep = set(confirm_keep)
    flagged = {s["original_index"] for s in suspects}
    unresolved = sorted(flagged - drop - keep)
    if unresolved:
        return {"decision": "BLOCKED_BY_DATA_QUALITY",
                "unresolved": unresolved}
    conflicts = sorted(drop & keep)
    if conflicts:
        return {"decision": "BLOCKED_BY_DATA_QUALITY",
                "error": "conflicting_adjudication",
                "conflicts": conflicts}
    unknown = sorted(drop - flagged)
    if unknown:
        return {"decision": "BLOCKED_BY_DATA_QUALITY",
                "error": "unknown_drop_indices",
                "unresolved": unknown}
    drop_flagged = drop & flagged
    new_pts = []
    new_idx = []
    for pos, orig in enumerate(clean.kept_indices):
        if orig in drop_flagged:
            continue
        new_pts.append(clean.points[pos])
        new_idx.append(orig)
    decision = ("INCLUDING_CONFIRMED_OUTLIER" if (keep & flagged)
                else "CLEANED")
    return {"decision": decision,
            "points": new_pts,
            "original_indices": new_idx,
            "index_map": {o: i for i, o in enumerate(new_idx)},
            "dropped_by_user": sorted(drop & flagged),
            "kept_confirmed_outlier": sorted(keep & flagged)}
