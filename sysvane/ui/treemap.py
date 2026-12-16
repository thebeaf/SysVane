"""Cushion treemap (van Wijk & van de Wetering), the look WinDirStat made famous.

Layout is squarified (Bruls, Huizing & van Wijk). Rendering paints cushion coefficients and
a colour index per pixel with cheap slice fills, then shades the whole image in one numpy pass.
"""
from __future__ import annotations


import numpy as np

PALETTE = np.array([
    (60, 120, 240), (232, 74, 60), (60, 200, 90), (240, 200, 40), (40, 200, 230), (200, 80, 220),
    (240, 140, 40), (150, 210, 60), (230, 90, 160), (100, 140, 200), (180, 150, 100), (120, 120, 210),
    (190, 190, 190),        # 12: other file types
    (140, 140, 140),        # 13: folders too small to subdivide / grouped tiny files
], dtype=np.float32)
OTHER, FOLDER = 12, 13

H0, F = 0.40, 0.88                       # cushion height and per-level scale factor
LIGHT = np.array([-1.0, -1.0, 10.0])
LIGHT = LIGHT / np.linalg.norm(LIGHT)
AMBIENT, DIFFUSE = 0.18, 0.82


def palette_color(rank: int) -> tuple[int, int, int]:
    r = PALETTE[rank if rank < OTHER else OTHER]
    return int(r[0]), int(r[1]), int(r[2])


def _squarify(sizes: np.ndarray, x: float, y: float, w: float, h: float) -> list[tuple[float, float, float, float]]:
    """Rectangles for sizes (descending) filling (x, y, w, h)."""
    total = float(sizes.sum())
    if total <= 0 or w <= 0 or h <= 0:
        return []
    areas = sizes.astype(np.float64) * (w * h / total)
    rects = []
    i, n = 0, len(areas)
    while i < n:
        short = min(w, h)
        row = [areas[i]]
        j = i + 1
        s = areas[i]

        def worst(rsum, rmax, rmin):
            return max(short * short * rmax / (rsum * rsum), (rsum * rsum) / (short * short * rmin))

        cur = worst(s, areas[i], areas[i])
        while j < n:
            a = areas[j]
            nxt = worst(s + a, row[0], a)
            if nxt > cur:
                break
            row.append(a)
            s += a
            cur = nxt
            j += 1
        if w >= h:                                   # lay the row as a column on the left
            cw = s / h if h else 0
            yy = y
            for a in row:
                hh = a / cw if cw else 0
                rects.append((x, yy, cw, hh))
                yy += hh
            x += cw
            w -= cw
        else:                                        # lay the row along the top
            rh = s / w if w else 0
            xx = x
            for a in row:
                ww = a / rh if rh else 0
                rects.append((xx, y, ww, rh))
                xx += ww
            y += rh
            h -= rh
        i = j
    return rects


class TreemapRender:
    """Result of a render: RGB image plus hit-testing data."""

    def __init__(self, width: int, height: int) -> None:
        self.w, self.h = width, height
        self.rgb: np.ndarray | None = None
        self.leaf_rects: np.ndarray = np.zeros((0, 4), np.float32)
        self.leaf_nodes: np.ndarray = np.zeros(0, np.int64)
        self.node_rects: dict[int, tuple[float, float, float, float]] = {}

    def node_at(self, x: float, y: float) -> int | None:
        r = self.leaf_rects
        if len(r) == 0:
            return None
        hit = np.nonzero((r[:, 0] <= x) & (x < r[:, 0] + r[:, 2]) & (r[:, 1] <= y) & (y < r[:, 1] + r[:, 3]))[0]
        return int(self.leaf_nodes[hit[-1]]) if len(hit) else None


def render(result, root: int, width: int, height: int, cancel=None) -> TreemapRender:
    out = TreemapRender(width, height)
    if width < 4 or height < 4 or result.size[root] <= 0:
        out.rgb = np.full((height, width, 3), 40, np.uint8)
        return out
    s0 = np.zeros((height, width), np.float32)
    s1 = np.zeros_like(s0)
    s2 = np.zeros_like(s0)
    s3 = np.zeros_like(s0)
    col = np.full((height, width), FOLDER, np.uint8)
    leaves_r: list[tuple[float, float, float, float]] = []
    leaves_n: list[int] = []
    rank_cache: dict[int, int] = {}
    min_px = 2.0

    def rank_of(node: int) -> int:
        r = rank_cache.get(node)
        if r is None:
            r = result.ext_rank(node)
            r = r if r < OTHER else OTHER
            rank_cache[node] = r
        return r

    def paint(rect, coeffs, color_idx):
        x, y, w, h = rect
        x0, y0 = int(round(x)), int(round(y))
        x1, y1 = int(round(x + w)), int(round(y + h))
        if x1 <= x0 or y1 <= y0:
            return
        s0[y0:y1, x0:x1] = coeffs[0]
        s1[y0:y1, x0:x1] = coeffs[1]
        s2[y0:y1, x0:x1] = coeffs[2]
        s3[y0:y1, x0:x1] = coeffs[3]
        col[y0:y1, x0:x1] = color_idx

    def ridge(coeffs, rect, hh):
        x, y, w, h = rect
        c = list(coeffs)
        if w > 0:
            c[0] += 4 * hh * (2 * x + w) / w
            c[1] -= 4 * hh / w
        if h > 0:
            c[2] += 4 * hh * (2 * y + h) / h
            c[3] -= 4 * hh / h
        return c

    stack = [(root, (0.0, 0.0, float(width), float(height)), (0.0, 0.0, 0.0, 0.0), H0)]
    visited = 0
    while stack:
        node, rect, coeffs, hh = stack.pop()
        out.node_rects[node] = rect
        visited += 1
        if cancel is not None and visited % 4000 == 0 and cancel.is_set():
            break
        x, y, w, h = rect
        coeffs = ridge(coeffs, rect, hh)
        is_dir = bool(result.is_dir[node])
        kids = result.children(node) if is_dir else None
        if not is_dir or kids is None or len(kids) == 0 or w < min_px * 2 or h < min_px * 2:
            paint(rect, coeffs, FOLDER if is_dir else rank_of(node))
            leaves_r.append(rect)
            leaves_n.append(node)
            continue
        sizes = result.size[kids]
        keep = sizes > 0
        kids, sizes = kids[keep], sizes[keep]
        if len(kids) == 0:
            paint(rect, coeffs, FOLDER)
            leaves_r.append(rect)
            leaves_n.append(node)
            continue
        # don't lay out items smaller than ~1 pixel: group the tail
        px_per_byte = (w * h) / float(sizes.sum())
        big = sizes * px_per_byte >= 1.0
        if not big.all():
            nbig = int(big.sum())
            rest = int(sizes[nbig:].sum())
            kids_l = kids[:nbig]
            sizes_l = np.append(sizes[:nbig], rest) if rest > 0 else sizes[:nbig]
        else:
            kids_l, sizes_l = kids, sizes
        rects = _squarify(sizes_l, x, y, w, h)
        for k, r in enumerate(rects):
            if k < len(kids_l):
                stack.append((int(kids_l[k]), r, coeffs, hh * F))
            else:                                           # the grouped tail
                paint(r, ridge(coeffs, r, hh * F), FOLDER)
                leaves_r.append(r)
                leaves_n.append(node)

    # shading pass for the whole image
    xs = np.arange(width, dtype=np.float32) + 0.5
    ys = (np.arange(height, dtype=np.float32) + 0.5)[:, None]
    nx = -(2 * s1 * xs + s0)
    ny = -(2 * s3 * ys + s2)
    cosa = (nx * LIGHT[0] + ny * LIGHT[1] + LIGHT[2]) / np.sqrt(nx * nx + ny * ny + 1.0)
    inten = AMBIENT + DIFFUSE * np.clip(cosa, 0, 1)
    rgb = PALETTE[col] * inten[..., None] * 1.05
    out.rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    out.leaf_rects = np.array(leaves_r, np.float32).reshape(-1, 4)
    out.leaf_nodes = np.array(leaves_n, np.int64)
    return out
