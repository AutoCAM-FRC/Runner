"""Save each finished CAM document to the "AutoCAM Drop" folder in Fusion.

Students open the saved design from the Fusion data panel to review or tweak
toolpaths. A failed save never fails the job: the G-code is the product, so
the error is logged and the job still completes.
"""
from datetime import datetime
from pathlib import Path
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


def save_failed(app, doc, name, *, pump=lambda: None, clock=time.monotonic, sleep=time.sleep):
    """Keep a failed job's document so someone can open it and see what went wrong.

    Returns the name it is saved under in the drop folder, or None. A document
    the job already saved keeps its name; otherwise it is saved as
    "<name> FAILED". Never raises: the job's own error is what matters.
    """
    try:
        saved = getattr(doc, "dataFile", None)
        if saved is not None:
            return getattr(saved, "name", None) or name
        failed = f"{name} FAILED"
        if save_document(app, doc, failed, pump=pump, clock=clock, sleep=sleep):
            return failed
    except Exception:
        app.log(f"Could not keep the failed job's document:\n{traceback.format_exc()}")
    return None


def export_failed_archive(app, doc, name):
    """Keep a local F3D recovery file when Fusion cloud saving fails."""
    try:
        from adsk.fusion import Design

        design = Design.cast(doc.products.itemByProductType("DesignProductType"))
        folder = Path.home() / "Documents" / "AutoCAM Failed Jobs"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        archive = folder / f"{name} FAILED {stamp}.f3d"
        manager = design.exportManager
        options = manager.createFusionArchiveExportOptions(str(archive))
        if not manager.execute(options) or not archive.is_file():
            raise RuntimeError("Fusion refused the recovery archive.")
        app.log(f"Saved a local Fusion recovery archive to {archive}.")
        return archive
    except Exception:
        app.log(f"Could not export the failed job's document:\n{traceback.format_exc()}")
        return None


def save_to_drop(name):
    """Save the active job document to the drop folder."""
    import adsk.core

    app = adsk.core.Application.get()
    return save_document(app, app.activeDocument, name, pump=adsk.doEvents)
