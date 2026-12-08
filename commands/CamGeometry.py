"""Geometry checks across Fusion's Design-to-Manufacture boundary."""

AXES = ("x", "y", "z")


def _corners(box):
    return tuple(getattr(point, axis) for point in (box.minPoint, box.maxPoint) for axis in AXES)


def _is_empty(bounds):
    return all(abs(bounds[i + 3] - bounds[i]) < 1e-9 for i in range(3))


def _bodies_bounds(model):
    """Union of the model's solid body boxes, or None when it has no bodies."""
    bodies = getattr(model, "bRepBodies", None)
    if bodies is None or bodies.count == 0:
        return None
    boxes = [_corners(bodies.item(i).boundingBox) for i in range(bodies.count)]
    return tuple(min(b[i] for b in boxes) for i in range(3)) + tuple(max(b[i] for b in boxes) for i in range(3, 6))


def bounds_signature(model):
    bounds = _corners(model.boundingBox)
    if _is_empty(bounds):
        # Fusion reports an empty box for occurrences of components built through
        # the API (DXF parts) even though their bodies are placed; use the bodies.
        return _bodies_bounds(model) or bounds
    return bounds
