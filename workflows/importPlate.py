import json
from collections import Counter
import adsk.core
from ..commands.AutoArrange import AutoArrange, ApplyLayout
from ..commands.ScreenshotEnvelope import screenshotEnvelope
from .safety import job_document, plate_inputs, import_plate, preserve_failed_document
from .job_status import ensure_completion_response, failure_message, post_completion, send_job_error
from ..lib.job_safety import fingerprint, part_features


def start(data, session):
    try:
        payload = data["payload"]
        rows, current, hashes, labels = plate_inputs(payload, session)
        name = f"Plate{int(payload['plate_id'])}ArrangeJob{int(data['id'])}"
        with job_document(name) as doc:
            occurrences, geometry = import_plate(rows, current, labels)
            part_ids = [r["part_id"] for r in rows for _ in range(r["quantity"])]
            # A website that nests true shapes sends its layout; older websites
            # send none and get the bounding-box packer, exactly as before.
            layout = payload.get("layout")
            if layout is not None:
                names = [labels.get(pid, f"Part {pid}") for pid in part_ids]
                arranged = ApplyLayout(current["length"], current["width"], layout, names)
            else:
                arranged = AutoArrange(current["length"], current["width"])

            def quantities(indices):
                return [
                    {"part_id": pid, "quantity": qty}
                    for pid, qty in sorted(
                        Counter(part_ids[i] for i in indices).items()
                    )
                ]

            if arranged.excess or arranged.oversized:
                error = RuntimeError("Parts do not fit within one plate and its edge/cutter margins.")
                preserve_failed_document(adsk.core.Application.get(), doc, name, error)
                response = session.post(
                    session.base_url + "/api/jobs/complete",
                    files={
                        "data": (
                            None,
                            json.dumps(
                                {
                                    "error": failure_message(error),
                                    "excess_parts": quantities(arranged.excess),
                                    "oversized_parts": quantities(arranged.oversized),
                                }
                            ),
                            "application/json",
                        )
                    },
                    timeout=30,
                )
            else:
                inputs = {"assignments": rows, "stock": current, "files": hashes}
                arrangement = {
                    "version": 1,
                    "mode": arranged.mode,
                    "inputs": inputs,
                    "fingerprint": fingerprint(inputs),
                    "placements": arranged.placements,
                    "geometry": geometry,
                    "spacing": 0.26,
                    # Holes and inside corners per part; websites that don't
                    # know this field drop it.
                    "features": part_features(part_ids, geometry),
                }
                if layout is not None:
                    arrangement.update(
                        spacing=arranged.spacing,
                        frame=arranged.frame,
                        proposed=arranged.proposed,
                    )
                image = screenshotEnvelope(
                    current["length"], current["width"], str(payload["plate_id"])
                )
                with open(image, "rb") as stream:
                    png = stream.read()
                response = post_completion(
                    session,
                    lambda: {
                        "data": (
                            None,
                            json.dumps({"arrangement": arrangement}),
                            "application/json",
                        ),
                        "file": ("plate.png", png, "image/png"),
                    },
                    30,
                    "Arrange completion",
                )
            ensure_completion_response(session, response, "Arrange completion")
    except Exception as error:
        adsk.core.Application.get().log(str(error))
        send_job_error(session, error)
