"""Reading order in upright display coordinates, independent of OCR engines."""
from statistics import median


def _rows(items, box):
    rows = []
    for item in sorted(items, key=lambda i: (box(i).y0, box(i).x0)):
        b = box(item)
        if rows:
            a = box(rows[-1][0])
            overlap = min(a.y1, b.y1) - max(a.y0, b.y0)
            if overlap >= .45 * min(a.y1-a.y0, b.y1-b.y0):
                rows[-1].append(item)
                continue
        rows.append([item])
    return [sorted(row, key=lambda i: box(i).x0) for row in rows]


def reading_order(items, *, box=lambda item: item.bbox, ruled=False):
    """Return original objects. Require repeated, vertically coexisting columns."""
    if len(items) < 2:
        return list(items)
    rows = _rows(items, box)
    height = median(box(i).y1 - box(i).y0 for i in items)
    if not ruled:
        # A spanning heading can close the gutter. Peel leading singleton
        # rows only when the remaining body actually supports a column split.
        for start in range(min(4, len(rows))):
            if start and len(rows[start-1]) != 1:
                break
            body = [i for row in rows[start:] for i in row]
            columns = []
            right = float("-inf")
            for item in sorted(body, key=lambda i: box(i).x0):
                b = box(item)
                if b.x0 - right > .65 * height:
                    columns.append([])
                columns[-1].append(item)
                right = max(right, b.x1)
            if len(columns) < 2 or min(map(len, columns)) < 2:
                continue
            top = max(min(box(i).y0 for i in col) for col in columns)
            bottom = min(max(box(i).y1 for i in col) for col in columns)
            if bottom - top >= height:
                return [r[0] for r in rows[:start]] + [
                    i for col in columns for row in _rows(col, box) for i in row
                ]
    return [i for row in rows for i in row]


def ruled_grid(image):
    """Look for multiple long dark rules on both axes, without a layout model."""
    import numpy as np

    ink = np.asarray(image.convert("L")) < 110

    def bands(axis):
        mask = ink.mean(axis=axis) > .35
        return int(mask[0]) + int(np.count_nonzero(mask[1:] & ~mask[:-1]))

    return bands(0) >= 3 and bands(1) >= 3
