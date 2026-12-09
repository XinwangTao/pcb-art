"""Gerber (RS-274X) writer / parser / rasterizer, plus Excellon drill files.

Implements the frozen interface of ``pcb-art/tools/CONTRACT.md`` (module 2).
Only ``numpy`` is required; every algorithm is implemented here.

Conventions
-----------
* Millimetre ("art") coordinates: origin bottom-left, y grows upwards.
* On disk: ``%FSLAX46Y46*%`` + ``%MOMM*%``; integer = ``round(mm * 1e6)``.
  Coordinates are written as-is (no y flip).
* ``rasterize`` flips y to the image convention (row 0 is the top row).
* A flash is represented as a single-vertex stroke whose width is the aperture
  diameter: the documented round-cap stroke rule then paints exactly the
  aperture disc.  ``parse`` returns flashes that way, so the documented return
  structure (regions + strokes + apertures) is sufficient to re-render.
* Gerber has no field for the board outline size, so the writer emits one extra
  machine-readable comment line, ``G04 #@! pcb-art,size_mm,W,H*``.  It is a
  plain comment for every Gerber consumer (JLCPCB included) and makes
  ``parse()["size_mm"]`` round-trip the true board size, which downstream code
  needs to rasterise several layers onto one aligned canvas.  Foreign files
  without it fall back to the geometry bbox extent.
* ``parse`` tags every stroke/region with the file order in ``"_order"``;
  ``rasterize`` replays that order (a ``%LPC*%`` region clears only what was
  painted before it, exactly like a Gerber viewer).  Documents built by hand
  without ``"_order"`` use the simplified rule from the contract: even-odd fill
  of all dark contours, strokes added, then all clear contours subtracted.
"""

import math
import re

import numpy as np

__all__ = ["Gerber", "parse", "rasterize", "save_excellon", "parse_excellon"]

_UM_PER_MM = 1_000_000            # 4.6 format
_APERTURE_FMT = "%.6f"            # fixed 6 decimal places (contract allows this)
_DEFAULT_DP = 6                   # decimal digits assumed before FS is parsed


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _mm_to_int(value):
    return int(round(float(value) * _UM_PER_MM))


def _clean_path(points):
    """Return a list of ``(x, y)`` float tuples (empty input -> [])."""
    arr = np.asarray(points, dtype=np.float64)
    if arr.size == 0:
        return []
    arr = arr.reshape(-1, 2)
    return [(float(x), float(y)) for x, y in arr]


def _fmt_dec(value):
    """Decimal text: up to 6 decimals, trailing zeros removed, >= 1 decimal."""
    text = "%.6f" % float(value)
    text = text.rstrip("0")
    if text.endswith("."):
        text += "0"
    if text in ("-0.0",):
        text = "0.0"
    return text


def _fmt_coord(value):
    """KiCad-style decimal: 3 decimals when exact, up to 6 when not.

    Typical drill data ("2.5", "12.345") is rendered exactly like the contract
    sample ("T1C2.500", "X12.345Y67.890"); values needing more digits keep
    their precision so round trips stay within 1e-5 mm.
    """
    value = float(value)
    scaled = round(value * 1000.0)
    if abs(scaled / 1000.0 - value) < 1e-12:
        text = "%.3f" % (scaled / 1000.0)
        return "0.000" if text in ("-0.000",) else text
    return _fmt_dec(value)


def _ap_dia_from_params(template, params):
    """Aperture diameter in file units (templates C/R/O/P; C is what we write)."""
    if not params:
        return 0.0
    parts = [p for p in re.split(r"[Xx]", str(params).strip()) if p != ""]
    values = []
    for part in parts:
        try:
            values.append(float(part))
        except ValueError:
            pass
    if not values:
        return 0.0
    if template.upper().startswith("C"):
        return values[0]
    return max(values)


def _col_range(xmin, xmax, ox, s, width):
    c0 = int(math.floor((xmin - ox) / s - 0.5))
    c1 = int(math.ceil((xmax - ox) / s - 0.5))
    if c1 < 0 or c0 > width - 1:
        return None
    return max(c0, 0), min(c1, width - 1)


def _row_range(ymin, ymax, ytop, s, height):
    r0 = int(math.floor((ytop - ymax) / s))
    r1 = int(math.ceil((ytop - ymin) / s))
    if r1 < 0 or r0 > height - 1:
        return None
    return max(r0, 0), min(r1, height - 1)


# ---------------------------------------------------------------------------
# writer
# ---------------------------------------------------------------------------

class Gerber(object):
    """Accumulate Gerber primitives and write a valid RS-274X file."""

    def __init__(self, size_mm, file_function=None):
        self.size_mm = (float(size_mm[0]), float(size_mm[1]))
        self.file_function = file_function
        self._apertures = []          # [(code, dia_mm)] in allocation order
        self._aperture_codes = {}     # rounded dia -> code
        self._ops = []                # ("stroke", pts, code) / ("region", pts, pol)
                                      # / ("flash", (x, y), code)

    # -- primitive API ------------------------------------------------------

    def region(self, poly, polarity="D"):
        pts = _clean_path(poly)
        if len(pts) < 3:
            return
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]                    # G37 closes the contour itself
        pol = "C" if str(polarity).upper().startswith("C") else "D"
        self._ops.append(("region", pts, pol))

    def stroke(self, path, width_mm):
        pts = _clean_path(path)
        width = float(width_mm)
        if not pts or width <= 0.0:
            return
        code = self._aperture(width)
        self._ops.append(("stroke", pts, code))

    def flash(self, xy, dia_mm):
        dia = float(dia_mm)
        if dia <= 0.0:
            return
        code = self._aperture(dia)
        self._ops.append(("flash", (float(xy[0]), float(xy[1])), code))

    def _aperture(self, dia):
        key = round(float(dia), 9)
        code = self._aperture_codes.get(key)
        if code is None:
            code = 10 + len(self._apertures)
            self._aperture_codes[key] = code
            self._apertures.append((code, key))
        return code

    # -- serialisation ------------------------------------------------------

    def save(self, path):
        lines = ["%TF.GenerationSoftware,pcb-art,artgen,1*%"]
        if self.file_function:
            lines.append("%%TF.FileFunction,%s*%%" % str(self.file_function))
        lines += [
            "%TF.FilePolarity,Positive*%",
            "%FSLAX46Y46*%",
            "%MOMM*%",
            "%LPD*%",
            "G01*",
            # deterministic machine-readable size marker (plain G04 comment)
            "G04 #@! pcb-art,size_mm,%.6f,%.6f*" % self.size_mm,
        ]
        for code, dia in self._apertures:
            lines.append("%%ADD%dC,%s*%%" % (code, _APERTURE_FMT % dia))

        cur_ap = None
        for op in self._ops:
            kind = op[0]
            if kind == "stroke":
                _, pts, code = op
                if code != cur_ap:
                    lines.append("D%d*" % code)
                    cur_ap = code
                lines.append("X%dY%dD02*" % (_mm_to_int(pts[0][0]), _mm_to_int(pts[0][1])))
                for x, y in pts[1:]:
                    lines.append("X%dY%dD01*" % (_mm_to_int(x), _mm_to_int(y)))
            elif kind == "region":
                _, pts, pol = op
                if pol == "C":
                    lines.append("%LPC*%")
                lines.append("G36*")
                lines.append("X%dY%dD02*" % (_mm_to_int(pts[0][0]), _mm_to_int(pts[0][1])))
                for x, y in pts[1:]:
                    lines.append("X%dY%dD01*" % (_mm_to_int(x), _mm_to_int(y)))
                # Close the contour EXPLICITLY by drawing back to the start,
                # even though G37 already closes it. The spec makes the explicit
                # segment redundant, so a conforming reader sees no difference --
                # but readers that measure closure as "distance from the last
                # D01 to the D02 start" (pcb-auto's fabcheck does exactly this)
                # otherwise report every multi-vertex region as an open outline.
                # Cheap, harmless, and it makes the file check out in more tools.
                if len(pts) > 2:
                    lines.append("X%dY%dD01*" % (_mm_to_int(pts[0][0]), _mm_to_int(pts[0][1])))
                lines.append("G37*")
                if pol == "C":
                    lines.append("%LPD*%")
            else:  # flash
                _, (x, y), code = op
                if code != cur_ap:
                    lines.append("D%d*" % code)
                    cur_ap = code
                lines.append("X%dY%dD03*" % (_mm_to_int(x), _mm_to_int(y)))
        lines.append("M02*")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# reader
# ---------------------------------------------------------------------------

def _tokenize(text):
    """Split Gerber text into ("ext", parameter) / ("cmd", command) tokens."""
    tokens = []
    index = 0
    size = len(text)
    while index < size:
        char = text[index]
        if char in " \t\r\n":
            index += 1
            continue
        if char == "%":
            end = text.find("%", index + 1)
            if end < 0:
                block = text[index + 1:]
                index = size
            else:
                block = text[index + 1:end]
                index = end + 1
            for part in block.split("*"):
                part = part.strip()
                if part:
                    tokens.append(("ext", part))
        else:
            end = text.find("*", index)
            if end < 0:
                command = text[index:].strip()
                index = size
            else:
                command = text[index:end].strip()
                index = end + 1
            if command:
                tokens.append(("cmd", command))
    return tokens


def parse(path):
    """Parse a Gerber file written by :class:`Gerber` (or KiCad) into a dict."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read().lstrip("\ufeff")
    return _parse_text(text)


def _parse_text(text):
    tokens = _tokenize(text)

    dec_x = _DEFAULT_DP
    dec_y = _DEFAULT_DP
    unit_factor = 1.0          # millimetres per file unit
    file_function = ""
    declared_size = None       # optional "G04 #@! pcb-art,size_mm,W,H*" marker

    apertures = {}             # code -> diameter in mm
    strokes = []
    regions = []
    op_serial = [0]            # file order, used by rasterize() to replay output

    def next_order():
        value = op_serial[0]
        op_serial[0] += 1
        return value

    polarity = "D"
    cur_ap = None
    in_region = False
    region_contours = []       # list[list[(x, y)]]
    stroke_pts = None
    stroke_ap = None
    cur_x = 0.0
    cur_y = 0.0

    def flush_stroke():
        nonlocal stroke_pts, stroke_ap
        if stroke_pts is not None and len(stroke_pts) >= 2:
            dia = float(apertures.get(stroke_ap, 0.0))
            if dia > 0.0:
                strokes.append({
                    "path": np.asarray(stroke_pts, dtype=np.float64),
                    "width_mm": dia,
                    "_order": next_order(),
                })
        stroke_pts = None
        stroke_ap = None

    def flush_region():
        nonlocal region_contours, in_region
        for contour in region_contours:
            pts = contour
            if len(pts) >= 2 and pts[0] == pts[-1]:
                pts = pts[:-1]
            if len(pts) >= 3:
                regions.append({
                    "poly": np.asarray(pts, dtype=np.float64),
                    "polarity": polarity,
                    "_order": next_order(),
                })
        region_contours = []
        in_region = False

    for kind, body in tokens:
        if kind == "ext":
            upper = body.upper()
            if upper.startswith("FS"):
                match = re.search(r"X(\d)(\d)", body)
                if match:
                    dec_x = int(match.group(2))
                match = re.search(r"Y(\d)(\d)", body)
                if match:
                    dec_y = int(match.group(2))
            elif upper.startswith("MO"):
                unit_factor = 25.4 if upper[2:4] == "IN" else 1.0
            elif upper.startswith("AD"):
                match = re.match(r"^D(\d+)([A-Za-z][A-Za-z0-9]*),?(.*)$",
                                 body[2:], re.IGNORECASE)
                if match:
                    dia = _ap_dia_from_params(match.group(2).upper(), match.group(3))
                    apertures[int(match.group(1))] = dia * unit_factor
            elif upper.startswith("LP"):
                polarity = "C" if upper[2:3] == "C" else "D"
            elif upper.startswith("TF.FILEFUNCTION,"):
                file_function = body.split(",", 1)[1] if "," in body else ""
            # any other extended command (TF/TA/TO/AM/TD...) is ignored
            continue

        upper = body.upper().strip()
        if upper.startswith("G04"):
            # comment; ours may carry the deterministic board-size marker
            if "SIZE_MM" in upper:
                match = re.search(
                    r"SIZE_MM[, ]+([-+0-9.]+)[,X ]+([-+0-9.]+)", upper)
                if match:
                    declared_size = (float(match.group(1)), float(match.group(2)))
            continue
        if upper.startswith("G36"):
            flush_stroke()
            in_region = True
            region_contours = []
            continue
        if upper.startswith("G37"):
            flush_region()
            continue

        # Coordinates are modal: a command may carry only X or only Y.
        match_x = re.search(r"X([+-]?\d+)", body)
        match_y = re.search(r"Y([+-]?\d+)", body)
        if match_x:
            cur_x = int(match_x.group(1)) / float(10 ** dec_x) * unit_factor
        if match_y:
            cur_y = int(match_y.group(1)) / float(10 ** dec_y) * unit_factor

        match_d = re.search(r"D0*(\d+)", upper)
        if not match_d:
            continue                               # M02, G01, G75, empty move...
        op_code = int(match_d.group(1))
        if op_code not in (1, 2, 3):
            cur_ap = op_code                       # aperture selection (D10, ...)
            continue

        if op_code == 2:                           # move
            if in_region:
                region_contours.append([(cur_x, cur_y)])
            else:
                flush_stroke()
                stroke_pts = [(cur_x, cur_y)]
                stroke_ap = cur_ap
        elif op_code == 1:                         # draw
            if in_region:
                if not region_contours:
                    region_contours.append([])
                region_contours[-1].append((cur_x, cur_y))
            else:
                if stroke_pts is None:
                    stroke_pts = [(cur_x, cur_y)]
                    stroke_ap = cur_ap
                stroke_pts.append((cur_x, cur_y))
        else:                                      # flash
            if in_region:
                continue
            flush_stroke()
            dia = float(apertures.get(cur_ap, 0.0)) if cur_ap is not None else 0.0
            if dia > 0.0:
                strokes.append({
                    "path": np.asarray([[cur_x, cur_y]], dtype=np.float64),
                    "width_mm": dia,
                    "_order": next_order(),
                })

    if in_region:
        flush_region()
    flush_stroke()

    xmin = ymin = math.inf
    xmax = ymax = -math.inf
    for entry in strokes:
        path = entry["path"]
        half = 0.5 * float(entry["width_mm"])
        xmin = min(xmin, float(path[:, 0].min()) - half)
        xmax = max(xmax, float(path[:, 0].max()) + half)
        ymin = min(ymin, float(path[:, 1].min()) - half)
        ymax = max(ymax, float(path[:, 1].max()) + half)
    for entry in regions:
        poly = entry["poly"]
        xmin = min(xmin, float(poly[:, 0].min()))
        xmax = max(xmax, float(poly[:, 0].max()))
        ymin = min(ymin, float(poly[:, 1].min()))
        ymax = max(ymax, float(poly[:, 1].max()))
    if not (xmin <= xmax and ymin <= ymax):
        xmin = xmax = ymin = ymax = 0.0
    if declared_size is not None:
        board_size = (float(declared_size[0]), float(declared_size[1]))
    else:
        # foreign Gerber without our marker: the bbox extent is the best guess
        board_size = (float(xmax - xmin), float(ymax - ymin))

    return {
        "size_mm": board_size,
        "file_function": file_function,
        "apertures": apertures,
        "strokes": strokes,
        "regions": regions,
        "xmin": float(xmin),
        "xmax": float(xmax),
        "ymin": float(ymin),
        "ymax": float(ymax),
    }


# ---------------------------------------------------------------------------
# rasterizer
# ---------------------------------------------------------------------------

def _evenodd_intervals(polys, xc, ytop, s, height, width):
    """Yield ``(row, col_starts, col_ends)`` of the even-odd interior per row.

    Crossings are taken at pixel centres with a half-open rule, so horizontal
    edges and vertices are counted exactly once and 45 degree edges never leave
    a one-pixel gap between scanlines.
    """
    poly_x = []
    poly_y = []
    for poly in polys:
        pts = np.asarray(poly, dtype=np.float64)
        if pts.shape[0] < 3:
            continue
        poly_x.append(pts[:, 0])
        poly_y.append(pts[:, 1])
    if not poly_x:
        return
    x0 = np.concatenate(poly_x)
    y0 = np.concatenate(poly_y)
    x1 = np.concatenate([np.roll(part, -1) for part in poly_x])
    y1 = np.concatenate([np.roll(part, -1) for part in poly_y])

    rows = _row_range(float(min(y0.min(), y1.min())),
                      float(max(y0.max(), y1.max())), ytop, s, height)
    if rows is None:
        return
    for row in range(rows[0], rows[1] + 1):
        y = ytop - row * s
        active = ((y0 <= y) & (y1 > y)) | ((y1 <= y) & (y0 > y))
        if not active.any():
            continue
        sy0 = y0[active]
        sy1 = y1[active]
        t = (y - sy0) / (sy1 - sy0)
        crossings = x0[active] + t * (x1[active] - x0[active])
        crossings.sort()
        count = (crossings.size // 2) * 2
        if count == 0:
            continue
        starts = np.searchsorted(xc, crossings[0:count:2], side="left")
        ends = np.searchsorted(xc, crossings[1:count:2], side="left")
        yield row, starts, ends


def _paint_evenodd(mask, polys, xc, ytop, s, height, width, clear=False):
    """Even-odd fill of several contours; ``clear`` punches (LPC) instead."""
    for row, starts, ends in _evenodd_intervals(polys, xc, ytop, s, height, width):
        diff = np.zeros(width + 1, dtype=np.int32)
        np.add.at(diff, starts, 1)
        np.add.at(diff, ends, -1)
        inside = (np.cumsum(diff[:width]) & 1).astype(bool)
        if clear:
            mask[row] &= ~inside
        else:
            mask[row] |= inside


def _paint_capsule(mask, ax, ay, bx, by, radius, xc, ytop, s, height, width, ox):
    xmin = min(ax, bx) - radius
    xmax = max(ax, bx) + radius
    ymin = min(ay, by) - radius
    ymax = max(ay, by) + radius
    cols = _col_range(xmin, xmax, ox, s, width)
    rows = _row_range(ymin, ymax, ytop, s, height)
    if cols is None or rows is None:
        return
    c0, c1 = cols
    r0, r1 = rows
    sub_x = xc[c0:c1 + 1]
    sub_y = ytop - np.arange(r0, r1 + 1, dtype=np.float64) * s
    grid_x, grid_y = np.meshgrid(sub_x, sub_y)
    dx = bx - ax
    dy = by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 0.0:
        dist2 = (grid_x - ax) ** 2 + (grid_y - ay) ** 2
    else:
        t = ((grid_x - ax) * dx + (grid_y - ay) * dy) / length2
        np.clip(t, 0.0, 1.0, out=t)
        dist2 = (grid_x - (ax + t * dx)) ** 2 + (grid_y - (ay + t * dy)) ** 2
    limit = radius * radius * (1.0 + 1e-9) + 1e-12
    mask[r0:r1 + 1, c0:c1 + 1] |= (dist2 <= limit)


def _draw_stroke(mask, path, width, xc, ytop, s, height, width_px, ox):
    radius = 0.5 * float(width)
    if radius <= 0.0:
        return
    pts = np.asarray(path, dtype=np.float64).reshape(-1, 2)
    if pts.shape[0] == 0:
        return
    if pts.shape[0] == 1:
        segments = [(pts[0, 0], pts[0, 1], pts[0, 0], pts[0, 1])]
    else:
        segments = [(pts[i, 0], pts[i, 1], pts[i + 1, 0], pts[i + 1, 1])
                    for i in range(pts.shape[0] - 1)]
    # Split long segments so each local distance field stays small.  The union
    # of the per-piece capsules equals the capsule of the whole segment.
    max_len = max(1.0, 4.0 * radius)
    for x0, y0, x1, y1 in segments:
        length = math.hypot(x1 - x0, y1 - y0)
        pieces = 1 if length <= max_len else int(math.ceil(length / max_len))
        for index in range(pieces):
            t0 = index / float(pieces)
            t1 = (index + 1) / float(pieces)
            ax = x0 + (x1 - x0) * t0
            ay = y0 + (y1 - y0) * t0
            bx = x0 + (x1 - x0) * t1
            by = y0 + (y1 - y0) * t1
            _paint_capsule(mask, ax, ay, bx, by, radius,
                           xc, ytop, s, height, width_px, ox)


def _replay_ops(doc):
    """Return document objects in file order, or None when order is unknown."""
    regions = doc.get("regions", []) or []
    strokes = doc.get("strokes", []) or []
    total = len(regions) + len(strokes)
    if total == 0:
        return None
    ordered = []
    for entry in regions:
        if "_order" not in entry:
            return None
        ordered.append((entry["_order"], "region", entry))
    for entry in strokes:
        if "_order" not in entry:
            return None
        ordered.append((entry["_order"], "stroke", entry))
    ordered.sort(key=lambda item: item[0])
    return [(kind, entry) for _, kind, entry in ordered]


def rasterize(doc, px_per_mm, origin_mm=(0.0, 0.0), shape=None):
    """Rasterise a parsed document into a boolean "has artwork" mask.

    ``origin_mm`` is the art coordinate of the image's bottom-left corner.
    ``shape`` defaults to ``ceil(size_mm * px_per_mm)``.

    Documents returned by :func:`parse` carry per-object file order
    (``"_order"``) and are replayed in that order, so a ``%LPC*%`` region clears
    exactly the artwork painted before it (true Gerber viewer semantics).
    Hand-built documents without that key use the contract's simplified rule:
    even-odd fill of all dark contours, strokes added, then clear contours
    subtracted from the result.
    """
    ppm = float(px_per_mm)
    if ppm <= 0.0:
        raise ValueError("px_per_mm must be positive")
    step = 1.0 / ppm
    ox = float(origin_mm[0])
    oy = float(origin_mm[1])

    if shape is None:
        w_mm, h_mm = doc.get("size_mm", (0.0, 0.0))
        width = int(math.ceil(float(w_mm) * ppm)) if float(w_mm) > 0.0 else 0
        height = int(math.ceil(float(h_mm) * ppm)) if float(h_mm) > 0.0 else 0
    else:
        height = int(shape[0])
        width = int(shape[1])
    if height <= 0 or width <= 0:
        return np.zeros((max(height, 0), max(width, 0)), dtype=bool)

    x_centers = ox + (np.arange(width, dtype=np.float64) + 0.5) * step
    y_top = oy + (height - 0.5) * step
    mask = np.zeros((height, width), dtype=bool)

    sequence = _replay_ops(doc)
    if sequence is not None:
        for kind, entry in sequence:
            if kind == "region":
                poly = np.asarray(entry.get("poly"), dtype=np.float64).reshape(-1, 2)
                if poly.shape[0] < 3:
                    continue
                clear = str(entry.get("polarity", "D")).upper().startswith("C")
                _paint_evenodd(mask, [poly], x_centers, y_top, step,
                               height, width, clear=clear)
            else:
                path = np.asarray(entry.get("path"), dtype=np.float64).reshape(-1, 2)
                stroke_width = float(entry.get("width_mm", 0.0))
                if path.shape[0] == 0 or stroke_width <= 0.0:
                    continue
                _draw_stroke(mask, path, stroke_width, x_centers, y_top, step,
                             height, width, ox)
        return mask

    # ---- fallback for hand-built documents (contract rule) ----------------
    dark_polys = []
    clear_polys = []
    for entry in doc.get("regions", []) or []:
        poly = np.asarray(entry.get("poly"), dtype=np.float64).reshape(-1, 2)
        if poly.shape[0] < 3:
            continue
        if str(entry.get("polarity", "D")).upper().startswith("C"):
            clear_polys.append(poly)
        else:
            dark_polys.append(poly)
    if dark_polys:
        _paint_evenodd(mask, dark_polys, x_centers, y_top, step, height, width)
    for entry in doc.get("strokes", []) or []:
        path = np.asarray(entry.get("path"), dtype=np.float64).reshape(-1, 2)
        stroke_width = float(entry.get("width_mm", 0.0))
        if path.shape[0] == 0 or stroke_width <= 0.0:
            continue
        _draw_stroke(mask, path, stroke_width, x_centers, y_top, step,
                     height, width, ox)
    if clear_polys:
        _paint_evenodd(mask, clear_polys, x_centers, y_top, step,
                       height, width, clear=True)
    return mask


# ---------------------------------------------------------------------------
# Excellon drill files (NPTH)
# ---------------------------------------------------------------------------

def save_excellon(path, holes, size_mm):
    """Write an NPTH Excellon drill file (KiCad style, JLCPCB compatible)."""
    tools = []                 # [(number, dia_mm)] in first-appearance order
    tool_of_dia = {}
    for hole in holes:
        dia = round(float(hole["dia_mm"]), 6)
        if dia not in tool_of_dia:
            number = len(tools) + 1
            tool_of_dia[dia] = number
            tools.append((number, dia))

    lines = [
        "M48",
        "; #@! TF.FileFunction,NonPlated,1,2,NPTH",
        "FMAT,2",
        "METRIC,TZ",
    ]
    for number, dia in tools:
        lines.append("T%dC%s" % (number, _fmt_coord(dia)))
    lines += ["%", "G90", "G05"]
    current = None
    for hole in holes:
        dia = round(float(hole["dia_mm"]), 6)
        number = tool_of_dia[dia]
        if number != current:
            lines.append("T%d" % number)
            current = number
        x = float(hole["xy"][0])
        y = float(hole["xy"][1])
        lines.append("X%sY%s" % (_fmt_coord(x), _fmt_coord(y)))
    lines.append("M30")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def parse_excellon(path):
    """Parse an Excellon file into ``[{"xy": (x, y), "dia_mm": float}]``."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read().lstrip("\ufeff")

    scale = 1.0                 # millimetres per file unit
    tool_dias = {}              # tool number -> diameter (file units)
    current = None
    cur_x = 0.0
    cur_y = 0.0
    holes = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(";") or line.startswith("%"):
            continue
        upper = line.upper()
        if upper.startswith("METRIC"):
            scale = 1.0
            continue
        if upper.startswith("INCH"):
            scale = 25.4
            continue
        if upper.startswith("M48") or upper.startswith("M30"):
            continue

        match = re.match(r"^T(\d+)C([-+]?[0-9.]+)$", upper)
        if match:
            tool_dias[int(match.group(1))] = float(match.group(2))
            continue
        match = re.match(r"^T(\d+)$", upper)
        if match:
            current = int(match.group(1))
            continue

        match_x = re.search(r"X([-+]?[0-9]*\.?[0-9]+)", upper)
        match_y = re.search(r"Y([-+]?[0-9]*\.?[0-9]+)", upper)
        if not match_x and not match_y:
            continue                            # FMAT,2 / G90 / G05 / ...
        if match_x:
            cur_x = float(match_x.group(1))
        if match_y:
            cur_y = float(match_y.group(1))
        dia = tool_dias.get(current, 0.0) * scale
        holes.append({"xy": (cur_x * scale, cur_y * scale), "dia_mm": dia})
    return holes
