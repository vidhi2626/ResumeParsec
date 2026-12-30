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
    """Order spatially separated sections, then infer rows or columns within each."""
    if len(items) < 2:
        return list(items)
    rows = _rows(items, box)
    height = median(box(i).y1 - box(i).y0 for i in items)
    bands = [[]]
    bottom = min(box(i).y0 for i in items)
    for row in rows:
        if (bands[-1] and (len(bands[-1][-1]) == 1 or len(row) == 1)
                and min(box(i).y0 for i in row) - bottom > 1.8 * height):
            bands.append([])
        bands[-1].append(row)
        bottom = max(bottom, *(box(i).y1 for i in row))
    return [item for band in bands for item in _order_band(band, box, height, ruled)]


def _order_band(rows, box, height, ruled):
    row_major = [item for row in rows for item in row]
    if ruled or len(rows) < 2:
        return row_major
    # Repeated, fully aligned three-or-more-cell rows supply borderless table evidence.
    body_rows = [row for row in rows if len(row) > 1]
    if len(body_rows) >= 3:
        start = rows.index(body_rows[0])
        stop = rows.index(body_rows[-1])
        size = len(body_rows[0])
        if (size >= 3 and stop - start + 1 == len(body_rows)
                and all(len(row) == size for row in body_rows)
                and all(max(box(row[c]).x0 for row in body_rows) - min(box(row[c]).x0 for row in body_rows)
                        <= .65 * height for c in range(size))):
            return row_major
    if len(body_rows) == 2 and all(len(row) == 2 for row in body_rows):
        first, second = body_rows
        # A duplicated cell value across aligned lanes is evidence of a comparison
        # row. The objects and their multiplicity are left intact.
        first_values = [_item_text(item) for item in first]
        if (first_values[0] and first_values[0] == first_values[1]
                and all(abs(box(a).x0 - box(b).x0) <= .55 * height for a, b in zip(first, second))):
            return row_major
    # A singleton spanning both neighboring lanes is a boundary between sections.
    # Use only rows with multiple objects to establish the lane positions.
    if body_rows:
        left = median(box(row[0]).x0 for row in body_rows)
        right = median(box(row[-1]).x0 for row in body_rows)
        for index, row in enumerate(rows):
            if len(row) == 1 and box(row[0]).x0 <= left + height and box(row[0]).x1 >= right + height:
                return (_order_band(rows[:index], box, height, False) + row
                        + _order_band(rows[index+1:], box, height, False))
    columns = []
    right = float("-inf")
    for item in sorted(row_major, key=lambda i: box(i).x0):
        b = box(item)
        if b.x0 - right > .65 * height:
            columns.append([])
        columns[-1].append(item)
        right = max(right, b.x1)
    if len(columns) >= 2 and min(map(len, columns)) >= 2:
        top = max(min(box(i).y0 for i in col) for col in columns)
        bottom = min(max(box(i).y1 for i in col) for col in columns)
        if bottom - top >= height:
            return [i for col in columns for row in _rows(col, box) for i in row]
    return row_major


def _item_text(item):
    return item[0] if isinstance(item, tuple) else getattr(item, "text", "")


def ruled_grid(image):
    """Look for multiple long dark rules on both axes, without a layout model."""
    import numpy as np

    ink = np.asarray(image.convert("L")) < 110

    def bands(mask):
        starts = np.flatnonzero(mask & ~np.r_[False, mask[:-1]])
        ends = np.flatnonzero(mask & ~np.r_[mask[1:], False])
        return (starts + ends) // 2

    horizontal = bands(ink.mean(axis=1) > .30)
    vertical = bands(ink.mean(axis=0) > .10)
    if len(horizontal) < 3 or len(vertical) < 3:
        return False
    crossings = ink[np.ix_(horizontal, vertical)]
    return np.count_nonzero(crossings.sum(axis=0) >= 3) >= 3 and np.count_nonzero(crossings.sum(axis=1) >= 3) >= 3
