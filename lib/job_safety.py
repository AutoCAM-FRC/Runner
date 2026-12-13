"""Deterministic input checks shared by the runner and its offline tests."""

import hashlib
import json
import math


class JobValidationError(ValueError):
    pass


def positive(value, label):
    if isinstance(value, bool):
        raise JobValidationError(f"{label} must be a positive number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise JobValidationError(f"{label} must be a positive number.")
    if not math.isfinite(number) or number <= 0:
        raise JobValidationError(f"{label} must be a positive finite number.")
    return number


def integer(value, label):
    number = positive(value, label)
    if not number.is_integer() or number > 10000:
        raise JobValidationError(f"{label} must be a whole number between 1 and 10000.")
    return int(number)


def assignments(payload):
    rows = payload.get("assignments")
    if not isinstance(rows, list) or not rows:
        raise JobValidationError("Assign at least one part before arranging.")
    result = []
    seen = set()
    for row in rows:
        pid = integer(row.get("part_id"), "Part ID")
        if pid in seen:
            raise JobValidationError("Duplicate part assignments are not supported.")
        seen.add(pid)
        result.append(
            {"part_id": pid, "quantity": integer(row.get("quantity"), "Quantity")}
        )
    if sum(r["quantity"] for r in result) > 1000:
        raise JobValidationError("A single plate is limited to 1000 part instances.")
    return sorted(result, key=lambda r: r["part_id"])


def stock(plate):
    category = plate.get("category") or {}
    result = {k: positive(plate.get(k), k) for k in ("length", "width", "true_depth")}
    result["thickness"] = positive(category.get("thickness"), "Nominal thickness")
    result["material"] = str(category.get("material") or "").strip()
    if not result["material"]:
        raise JobValidationError("The plate must have a material.")
    if result["true_depth"] + 1e-6 < result["thickness"]:
        raise JobValidationError(
            "Actual stock is thinner than the declared part thickness."
        )
    return result


def check_thickness(
    measured_inches, nominal_inches, actual_stock_inches, tolerance=0.002
):
    measured = positive(measured_inches, "Measured model thickness")
    nominal = positive(nominal_inches, "Nominal thickness")
    actual = positive(actual_stock_inches, "Actual stock thickness")
    if abs(measured - nominal) > tolerance:
        raise JobValidationError(
            f"Model thickness is {measured:.4f} in; category is {nominal:.4f} in (tolerance {tolerance:.4f} in)."
        )
    if actual + 1e-6 < measured:
        raise JobValidationError(
            f"Stock ({actual:.4f} in) is thinner than the model ({measured:.4f} in)."
        )
    if actual - measured > tolerance + 1e-6:
        raise JobValidationError(
            f"Stock ({actual:.4f} in) is thicker than the model ({measured:.4f} in) "
            f"by more than {tolerance:.4f} in. Automatic plate CAM has no facing operation. "
            "Use matching stock or face it to thickness with a reviewed manual setup."
        )
    return measured


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def pack_rectangles(rectangles, length, width, spacing=0.26, frame=0.5):
    """Conservative single-sheet nesting; no extension or silhouette assumptions.

    Free-rectangle partitioning preserves a cutter gap. Rotation is limited to 90
    degrees. A rejection can be conservative; an accepted layout never relies on
    parts fitting inside other parts or on overlapping bounding boxes.
    """
    length = positive(length, "Plate length")
    width = positive(width, "Plate width")
    spacing = positive(spacing, "Part spacing")
    frame = positive(frame, "Frame")
    if length <= 2 * frame or width <= 2 * frame:
        raise JobValidationError("Plate dimensions must exceed the two edge margins.")
    free = [(frame, frame, length - 2 * frame + spacing, width - 2 * frame + spacing)]
    placed, excess, oversized = [], [], []
    items = sorted(
        rectangles,
        key=lambda r: (
            -max(r["length"], r["width"]),
            -r["length"] * r["width"],
            r["index"],
        ),
    )
    for item in items:
        a = positive(item["length"], "Part length")
        b = positive(item["width"], "Part width")
        if not any(
            x <= length - 2 * frame + 1e-8 and y <= width - 2 * frame + 1e-8
            for x, y in ((a, b), (b, a))
        ):
            oversized.append(item["index"])
            continue
        candidates = []
        for i, (x, y, w, h) in enumerate(free):
            for rotated, (rw, rh) in enumerate(((a, b), (b, a))):
                if rw + spacing <= w + 1e-8 and rh + spacing <= h + 1e-8:
                    candidates.append(
                        (
                            min(w - rw - spacing, h - rh - spacing),
                            y,
                            x,
                            i,
                            rotated,
                            rw,
                            rh,
                        )
                    )
        if not candidates:
            excess.append(item["index"])
            continue
        _, _, _, i, rotated, rw, rh = min(candidates)
        x, y, w, h = free.pop(i)
        occupied_w, occupied_h = rw + spacing, rh + spacing
        if w > occupied_w + 1e-8:
            free.append((x + occupied_w, y, w - occupied_w, h))
        if h > occupied_h + 1e-8:
            free.append((x, y + occupied_h, occupied_w, h - occupied_h))
        placed.append(
            {
                "index": item["index"],
                "x": x,
                "y": y,
                "rotated": bool(rotated),
                "length": rw,
                "width": rh,
            }
        )
    return {
        "placed": sorted(placed, key=lambda p: p["index"]),
        "excess": excess,
        "oversized": oversized,
        "mode": "conservative-bounding-box",
    }


def _fmt_bounds(bounds):
    if not bounds:
        return "none"
    return "[" + ", ".join(f"{v:.4f}" for v in bounds) + "]"


def validate_cam_model_bounds(expected, actual, tolerance_cm=0.002):
    """Reject a stale CAM model before generating any toolpath (coordinates in cm)."""
    remaining = list(actual)
    for bounds in expected:
        for index, candidate in enumerate(remaining):
            if len(bounds) == len(candidate) == 6 and all(
                math.isfinite(a) and math.isfinite(b) and abs(a - b) <= tolerance_cm
                for a, b in zip(bounds, candidate)
            ):
                remaining.pop(index)
                break
        else:
            nearest = min(
                remaining,
                key=lambda c: max((abs(a - b) for a, b in zip(bounds, c)), default=math.inf),
                default=None,
            )
            raise JobValidationError(
                "Fusion CAM model positions differ from the approved geometry. "
                "Arrange again; if this repeats, restart Fusion and use a manual setup. "
                f"(expected {_fmt_bounds(bounds)}, nearest {_fmt_bounds(nearest)} cm)"
            )
    if remaining or not expected:
        raise JobValidationError(
            "Fusion CAM model contains missing or extra parts. Arrange again."
        )


def part_kind(content):
    """Return "step" or "dxf" for a part upload, or raise for anything else."""
    head = content[:4096]
    if b"ISO-10303-21" in head:
        return "step"
    if head.startswith(b"AutoCAD Binary DXF"):
        raise JobValidationError("Binary DXF is not supported. Export the part as an ASCII DXF.")
    text = head.decode("latin-1").replace("\r", "")
    if text.lstrip().startswith("0\n") and "SECTION" in text:
        return "dxf"
    raise JobValidationError(
        "Part file is neither a STEP solid nor a DXF outline. Upload a .step/.stp or .dxf file."
    )


# A drill operation takes holes within this many inches of its own diameter.
DRILL_MATCH_IN = 0.003
_SAME_CM = 1e-4


def round_hole_diameter(edges):
    """Diameter in inches of a loop made only of circles/arcs sharing one
    centre and radius, else None. Each edge is (kind, (x, y) cm, radius cm)."""
    if not edges or any(kind not in ("circle", "arc") for kind, _, _ in edges):
        return None
    _, (cx, cy), radius = edges[0]
    for _, (x, y), r in edges[1:]:
        if abs(x - cx) > _SAME_CM or abs(y - cy) > _SAME_CM or abs(r - radius) > _SAME_CM:
            return None
    return 2 * radius / 2.54


def needs_pocket(features, drill_diameters):
    """Whether the pocket must cut something on this part. Drills run first and
    the pocket only rest-machines, so a part whose holes all match a selected
    drill leaves the pocket empty, and that is complete. Recesses, non-round
    cutouts and holes no drill takes must come out of the pocket."""
    if features.get("recessed") or features.get("cutouts"):
        return True
    return any(
        not any(abs(hole - drill) <= DRILL_MATCH_IN + 1e-6 for drill in drill_diameters)
        for hole in features.get("holes", ())
    )
