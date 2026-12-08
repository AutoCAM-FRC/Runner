import os
from ..config import *
import sys
import requests
import adsk.core

sys.path.append(OVERRIDE_PATH)


def setupTempDir():
    for path in (TEMP_PATH, INITIAL_PATH, FINAL_PATH, TOOLS_PATH):
        if not os.path.exists(path):
            os.makedirs(path)
    return TEMP_PATH


def downloadFiles(temp_dir, data, session):
    from .safety import get_json, download
    for part in data["payload"]["assignments"]:
        info = get_json(session, f"/api/parts/{int(part['part_id'])}")
        download(info['file'], os.path.join(temp_dir, 'initial', f"{int(part['part_id'])}.step"), step=True)
