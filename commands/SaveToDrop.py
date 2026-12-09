"""Save each finished CAM document to the "AutoCAM Drop" folder in Fusion.

Students open the saved design from the Fusion data panel to review or tweak
toolpaths. A failed save never fails the job: the G-code is the product, so
the error is logged and the job still completes.
"""
import time
import traceback

DROP_FOLDER = "AutoCAM Drop"
SAVE_TIMEOUT_S = 60
POLL_INTERVAL_S = 0.5


def _items(collection):
    return [collection.item(i) for i in range(collection.count)]


def drop_folder(data):
    """The existing drop folder in any project, else a new one in the active project."""
    projects = _items(data.dataProjects)
    for project in projects:
        folder = project.rootFolder.dataFolders.itemByName(DROP_FOLDER)
        if folder:
            return folder
    project = data.activeProject or (projects[0] if projects else None)
    if project is None:
        raise RuntimeError("No Fusion project is available to save into.")
    return project.rootFolder.dataFolders.add(DROP_FOLDER)


def _replace_existing(folder, name):
    # DataFiles has no itemByName, unlike DataFolders.
    for existing in _items(folder.dataFiles):
        if existing.name == name:
            existing.deleteMe()


def _wait_until_saved(doc, pump, clock, sleep):
    deadline = clock() + SAVE_TIMEOUT_S
    while clock() < deadline:
        if doc.isSaved and doc.dataFile is not None:
            return True
        pump()
        sleep(POLL_INTERVAL_S)
    return False


def save_document(app, doc, name, *, pump=lambda: None, clock=time.monotonic, sleep=time.sleep):
    """Save doc as name in the drop folder. Returns True when Fusion confirms it."""
    try:
        folder = drop_folder(app.data)
        _replace_existing(folder, name)
        if not doc.saveAs(name, folder, "Saved by AutoCAM", ""):
            raise RuntimeError("Fusion refused the save.")
        if not _wait_until_saved(doc, pump, clock, sleep):
            raise RuntimeError(f"Fusion did not finish saving within {SAVE_TIMEOUT_S}s.")
        app.log(f"Saved '{name}' to the {DROP_FOLDER} folder.")
        return True
    except Exception:
        app.log(f"Could not save '{name}' to the {DROP_FOLDER} folder:\n{traceback.format_exc()}")
        return False


def save_to_drop(name):
    """Save the active job document to the drop folder."""
    import adsk.core

    app = adsk.core.Application.get()
    return save_document(app, app.activeDocument, name, pump=adsk.doEvents)
