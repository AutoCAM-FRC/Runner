"""Geometry checks across Fusion's Design-to-Manufacture boundary."""


def bounds_signature(model):
    box = model.boundingBox
    return tuple(
        getattr(point, axis)
        for point in (box.minPoint, box.maxPoint)
        for axis in ("x", "y", "z")
    )
