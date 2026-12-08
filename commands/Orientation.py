from .PlateGeometry import orient


def orient_plate_pocket_side_up(occurrence):
    """Orient the base downward without editing a shared component's geometry."""
    return orient(occurrence)
