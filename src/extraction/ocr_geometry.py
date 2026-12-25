"""Validate quadrilaterals and choose an upright view using local OCR evidence."""
from math import isfinite
from statistics import mean

from src.schemas.document import BoundingBox

SUSPECT = "low_confidence_orientation_suspect"


def checked_quad(points, width, height, warnings, page_number):
    """Allow at most 0.01 pixel or point of numerical error."""
    if len(points) != 4:
        raise ValueError("Expected four OCR polygon vertices")
    raw = [(float(x), float(y)) for x, y in points]
    if any(not (isfinite(x) and isfinite(y) and -.01 <= x <= width + .01
                and -.01 <= y <= height + .01) for x, y in raw):
        raise ValueError("OCR polygon outside page bounds")
    quad = [(min(width, max(0., x)), min(height, max(0., y))) for x, y in raw]
    if raw != quad:
        warnings.append(f"Page {page_number}: clamped numerical OCR coordinate overshoot")
    # Paddle returns convex quadrilaterals. Require nonzero, consistently signed turns.
    ring = quad + quad[:2]
    turns = [(b[0]-a[0])*(c[1]-b[1]) - (b[1]-a[1])*(c[0]-b[0])
             for a, b, c in zip(ring, ring[1:], ring[2:])]
    if min(turns) <= 0 <= max(turns):
        raise ValueError("Degenerate or self-intersecting OCR polygon")
    return quad


def rectangle(points, system="image_pixels_top_left"):
    xs, ys = zip(*points)
    return BoundingBox(x0=min(xs), x1=max(xs), y0=min(ys), y1=max(ys),
                       coordinate_system=system)


def evidence(lines):
    if not lines:
        return 0., False, 0
    boxes = [rectangle(points) for _, _, points in lines]
    vertical = sum(b.y1-b.y0 > 1.6*(b.x1-b.x0) for b in boxes) > len(boxes)/2
    chars = "".join("".join(text.split()) for text, _, _ in lines)
    useful = sum(c.isascii() and c.isalnum() for c in chars)
    confidence = mean(float(score) for _, score, _ in lines)
    quality = .85 * confidence + .15 * min(1., useful / max(1, .55*len(chars)))
    return quality, vertical, useful


def upright_view(image, predict, threshold):
    """Use initial detection geometry as the cheap check. Angles are counterclockwise."""
    lines = predict(image)
    quality, vertical, count = evidence(lines)
    if not lines or (not vertical and quality >= threshold and count):
        return image, lines, 0, False
    # A detector can internally turn tall crops, while reversing their page order.
    angles = ((90, 270) if quality >= threshold else (270, 90)) if vertical else (180,)
    for angle in angles:
        candidate = image.rotate(angle, expand=True)
        retry = predict(candidate)
        score, tall, useful = evidence(retry)
        if (not tall and score >= threshold and useful >= max(1, count*.6)
                and (vertical or score >= quality + .08)):
            return candidate, retry, angle, False
    return image, lines, 0, True
