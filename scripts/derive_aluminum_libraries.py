"""Derive AL 5052 and AL 7075 Fusion tool libraries from the team's 6061 libraries.

Starting points, not proven recipes: every change is a ratio against the
team's working 6061 presets so the libraries stay consistent with what the
Swift and IQ already cut well. Test-cut and tune before trusting them.
"""

import copy
import json
import math
import sys
import uuid

GRADES = {
    # 5052-H32: soft and gummy (~60 HB). Smears and builds up on the edge
    # instead of shearing, and long stringy chips pack full-width slots.
    # Keep rpm and chipload (lower chipload means rubbing, which makes
    # built-up edge worse); take shallower passes so chips can clear the
    # slot, and enter gentler. Use WD-40/mist and air blast when cutting.
    "5052": {
        "label": "AL 5052",
        "chipload": 1.00,
        "stepdown": 0.75,
        "stepover": 1.00,
        "entry": 0.80,  # plunge and ramp feeds
        "drill_plunge": 0.85,  # gummy chips pack in drill flutes; peck
        "max_sfm": None,
        "note": "5052-H32 from 6061: same rpm and chipload (do not starve the cut, it rubs and builds edge), "
                "0.75x depth per pass for chip clearance, 0.8x plunge/ramp. Use mist/WD-40 and air.",
    },
    # 7075-T6: much harder (~150 HB vs 95), higher cutting forces, chips
    # break cleanly and finish is good. On a router the limit is force and
    # rigidity, so cut depth per pass by about a third and trim chipload;
    # cap surface speed at ~1000 SFM for carbide (6061 tolerates ~1500).
    "7075": {
        "label": "AL 7075",
        "chipload": 0.90,
        "stepdown": 0.65,
        "stepover": 1.00,
        "entry": 0.80,
        "drill_plunge": 0.85,
        "max_sfm": 1000.0,
        "note": "7075-T6 from 6061: 0.65x depth per pass and 0.9x chipload for the higher cutting force, "
                "surface speed capped at 1000 SFM, 0.8x plunge/ramp. Air blast to clear chips.",
    },
}


def is_drill(tool):
    return "drill" in (tool.get("type", "") + " " + tool.get("description", "")).lower()


def rnd(value, step):
    return round(round(value / step) * step, 4)


def derive_preset(preset, tool, grade):
    g = GRADES[grade]
    p = copy.deepcopy(preset)
    p["guid"] = str(uuid.uuid4())
    p["name"] = g["label"]
    p["description"] = g["note"]
    diameter = float(tool["geometry"]["DC"])
    flutes = int(tool["geometry"].get("NOF") or 1)
    n = float(preset["n"])

    if is_drill(tool):
        plunge = rnd(float(preset["v_f_plunge"]) * g["drill_plunge"], 0.5)
        p["v_f_plunge"] = plunge
        p["f_n"] = plunge / n
        p["expressions"] = {**p.get("expressions", {}), "tool_feedPlunge": f"{plunge} in/min"}
        return p

    if g["max_sfm"]:
        n = min(n, math.floor(g["max_sfm"] * 12 / (math.pi * diameter) / 100) * 100)
    fz = float(preset["v_f"]) / (float(preset["n"]) * flutes) * g["chipload"]
    cut = rnd(fz * n * flutes, 0.5)
    plunge = rnd(float(preset["v_f_plunge"]) * g["entry"] * n / float(preset["n"]), 0.5)
    ramp = rnd(float(preset.get("v_f_ramp") or preset["v_f_plunge"]) * g["entry"] * n / float(preset["n"]), 0.5)
    stepdown = rnd(float(preset["stepdown"]) * g["stepdown"], 0.001)
    stepover = rnd(float(preset["stepover"]) * g["stepover"], 0.001)
    p.update({
        "n": n, "n_ramp": n, "v_f": cut, "v_f_leadIn": cut, "v_f_leadOut": cut, "v_f_transition": cut,
        "v_f_plunge": plunge, "v_f_ramp": ramp, "stepdown": stepdown, "stepover": stepover,
        "f_z": cut / (n * flutes), "f_n": cut / n, "v_c": math.pi * diameter * n / 12,
    })
    p["expressions"] = {
        **p.get("expressions", {}),
        "tool_spindleSpeed": f"{n:g} rpm", "tool_feedCutting": f"{cut} in/min",
        "tool_feedPlunge": f"{plunge} in/min", "tool_feedRamp": f"{ramp} in/min",
        "tool_stepdown": f"{stepdown} in", "tool_stepover": f"{stepover} in",
    }
    return p


def derive_library(library, grade):
    lib = copy.deepcopy(library)
    tools = []
    for tool in lib["data"]:
        t = copy.deepcopy(tool)
        t["guid"] = str(uuid.uuid4())
        t["description"] = f"{grade} - " + tool["description"].replace("6061Al - ", "Aluminum ")
        presets = tool["start-values"]["presets"]
        t["start-values"]["presets"] = [derive_preset(presets[0], tool, grade)]
        tools.append(t)
    lib["data"] = tools
    return lib


if __name__ == "__main__":
    source = json.load(open(sys.argv[1]))
    out_dir = sys.argv[2]
    machines = {"1": "IQ", "2": "Swift"}  # source library id -> machine label
    for lib_id, label in machines.items():
        for grade in GRADES:
            lib = derive_library(source[lib_id]["lib"], grade)
            path = f"{out_dir}/Aluminum{grade}{label}.json"
            json.dump(lib, open(path, "w"), indent=2)
            print(path)
