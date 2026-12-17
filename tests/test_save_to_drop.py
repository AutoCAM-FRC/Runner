import importlib.util
import pathlib
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("save_to_drop", ROOT / "commands/SaveToDrop.py")
drop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drop)


class Collection:
    def __init__(self, items=()):
        self.items = list(items)

    @property
    def count(self):
        return len(self.items)

    def item(self, i):
        return self.items[i]

    def itemByName(self, name):
        return next((x for x in self.items if x.name == name), None)


class Files:
    """Fusion's DataFiles: count and item only, no itemByName."""

    def __init__(self, items):
        self.items = list(items)

    @property
    def count(self):
        return len(self.items)

    def item(self, i):
        return self.items[i]


class Folder:
    def __init__(self, name, files=()):
        self.name = name
        self.dataFiles = Files(files)
        self.dataFolders = Collection()
        self.dataFolders.add = self._add

    def _add(self, name):
        folder = Folder(name)
        self.dataFolders.items.append(folder)
        return folder


def project(*folders):
    root = Folder("root")
    root.dataFolders.items.extend(folders)
    return types.SimpleNamespace(rootFolder=root)


class Doc:
    def __init__(self, accepts=True, saves=True):
        self.accepts, self.saves = accepts, saves
        self.isSaved, self.dataFile, self.saved = False, None, None

    def saveAs(self, name, folder, description, tag):
        self.saved = (name, folder)
        if self.saves:
            self.isSaved, self.dataFile = True, object()
        return self.accepts


def app_with(*projects, active=None):
    logs = []
    data = types.SimpleNamespace(dataProjects=Collection(projects), activeProject=active)
    return types.SimpleNamespace(data=data, log=logs.append), logs


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class DropFolderTests(unittest.TestCase):
    def test_uses_existing_drop_folder_in_any_project(self):
        existing = Folder(drop.DROP_FOLDER)
        app, _ = app_with(project(), project(existing))
        self.assertIs(drop.drop_folder(app.data), existing)

    def test_creates_drop_folder_in_active_project_when_missing(self):
        active = project()
        app, _ = app_with(project(), active, active=active)
        folder = drop.drop_folder(app.data)
        self.assertEqual(folder.name, drop.DROP_FOLDER)
        self.assertIn(folder, active.rootFolder.dataFolders.items)

    def test_saves_and_replaces_same_named_file(self):
        stale = types.SimpleNamespace(name="Plate5Job9", deleted=False)
        stale.deleteMe = lambda: setattr(stale, "deleted", True)
        folder = Folder(drop.DROP_FOLDER, [stale])
        app, logs = app_with(project(folder))
        doc = Doc()
        self.assertTrue(drop.save_document(app, doc, "Plate5Job9"))
        self.assertTrue(stale.deleted)
        self.assertEqual(doc.saved, ("Plate5Job9", folder))
        self.assertIn("Saved", logs[-1])

    def test_refused_save_is_logged_not_raised(self):
        app, logs = app_with(project(Folder(drop.DROP_FOLDER)))
        self.assertFalse(drop.save_document(app, Doc(accepts=False), "Plate1Job1"))
        self.assertIn("refused", logs[-1])

    def test_save_that_never_finishes_times_out(self):
        app, logs = app_with(project(Folder(drop.DROP_FOLDER)))
        clock = Clock()
        ok = drop.save_document(app, Doc(saves=False), "Plate1Job1", clock=clock, sleep=clock.sleep)
        self.assertFalse(ok)
        self.assertIn("did not finish", logs[-1])

    def test_no_projects_is_logged_not_raised(self):
        app, logs = app_with()
        self.assertFalse(drop.save_document(app, Doc(), "Plate1Job1"))
        self.assertIn("No Fusion project", logs[-1])


class SaveFailedTests(unittest.TestCase):
    def test_saves_failed_document_with_suffix(self):
        folder = Folder(drop.DROP_FOLDER)
        app, _ = app_with(project(folder))
        doc = Doc()
        self.assertEqual(drop.save_failed(app, doc, "Plate5Job9"), "Plate5Job9 FAILED")
        self.assertEqual(doc.saved, ("Plate5Job9 FAILED", folder))

    def test_document_the_job_already_saved_keeps_its_name(self):
        app, _ = app_with(project(Folder(drop.DROP_FOLDER)))
        doc = Doc()
        doc.dataFile = types.SimpleNamespace(name="Plate5Job9")
        self.assertEqual(drop.save_failed(app, doc, "Plate5Job9"), "Plate5Job9")
        self.assertIsNone(doc.saved)

    def test_failed_save_returns_none_without_raising(self):
        app, logs = app_with(project(Folder(drop.DROP_FOLDER)))
        self.assertIsNone(drop.save_failed(app, Doc(accepts=False), "Plate5Job9"))
        self.assertIn("refused", logs[-1])

    def test_unexpected_error_is_logged_not_raised(self):
        app, logs = app_with(project(Folder(drop.DROP_FOLDER)))

        class Broken:
            @property
            def dataFile(self):
                raise RuntimeError("document is gone")

        self.assertIsNone(drop.save_failed(app, Broken(), "Plate5Job9"))
        self.assertIn("document is gone", logs[-1])


if __name__ == "__main__":
    unittest.main()
