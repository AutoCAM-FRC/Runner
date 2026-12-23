"""job_document keeps a failed job's Fusion document in the drop folder."""
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]


def stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    return module


class Count:
    def __init__(self, n):
        self.count = n


class FakeDoc:
    def __init__(self, parts):
        root = types.SimpleNamespace(allOccurrences=Count(parts), bRepBodies=Count(0))
        design = types.SimpleNamespace(rootComponent=root, designType=None)
        self.products = types.SimpleNamespace(itemByProductType=lambda _: design)
        self.closed = None

    def activate(self):
        pass

    def close(self, save):
        self.closed = save


def load_safety(doc, saves):
    app = types.SimpleNamespace(
        activeDocument=None,
        userInterface=types.SimpleNamespace(
            workspaces=types.SimpleNamespace(
                itemById=lambda _: types.SimpleNamespace(activate=lambda: None)
            )
        ),
        documents=types.SimpleNamespace(add=lambda _: doc),
    )
    core = stub(
        "adsk.core",
        Application=types.SimpleNamespace(get=lambda: app),
        DocumentTypes=types.SimpleNamespace(FusionDesignDocumentType=0),
    )
    fusion = stub(
        "adsk.fusion",
        Design=types.SimpleNamespace(cast=lambda d: d),
        DesignTypes=types.SimpleNamespace(DirectDesignType=1),
    )
    adsk = stub("adsk", core=core, fusion=fusion, doEvents=lambda: None)
    package = stub("rr", __path__=[])
    drop_spec = importlib.util.spec_from_file_location("rr.commands.SaveToDrop", ROOT / "commands/SaveToDrop.py")
    drop = importlib.util.module_from_spec(drop_spec)
    drop_spec.loader.exec_module(drop)
    drop.save_failed = lambda app, doc, name, pump: saves.append(name) or f"{name} FAILED"
    modules = {
        "adsk": adsk,
        "adsk.core": core,
        "adsk.fusion": fusion,
        "rr": package,
        "rr.config": stub("rr.config", INITIAL_PATH="", TOOLS_PATH=""),
        "rr.lib": stub("rr.lib", __path__=[]),
        "rr.lib.http_retry": stub("rr.lib.http_retry", new_session=lambda: None),
        "rr.lib.job_safety": stub(
            "rr.lib.job_safety", JobValidationError=ValueError, assignments=None, part_kind=None, stock=None
        ),
        "rr.commands": stub("rr.commands", __path__=[]),
        "rr.commands.MultiImport": stub("rr.commands.MultiImport", importFiles=None),
        "rr.commands.DxfImport": stub("rr.commands.DxfImport", import_dxf=None),
        "rr.commands.PlateGeometry": stub("rr.commands.PlateGeometry", orient=None, validate=None),
        "rr.commands.SaveToDrop": drop,
        "rr.workflows": stub("rr.workflows", __path__=[]),
    }
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location("rr.workflows.safety", ROOT / "workflows/safety.py")
        safety = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(safety)
    return safety


class JobDocumentTests(unittest.TestCase):
    def test_failed_job_is_saved_and_named_in_the_error(self):
        doc, saves = FakeDoc(parts=3), []
        safety = load_safety(doc, saves)
        with self.assertRaises(ValueError) as caught:
            with safety.job_document("Plate5Job9"):
                raise ValueError("Tool too short")
        self.assertEqual(saves, ["Plate5Job9"])
        self.assertEqual(caught.exception.saved_to, '"Plate5Job9 FAILED" in the AutoCAM Drop folder')
        self.assertIs(doc.closed, False)

    def test_uses_local_archive_if_cloud_save_fails(self):
        doc = FakeDoc(parts=3)
        safety = load_safety(doc, [])
        with (
            patch.object(safety, "save_failed", return_value=None),
            patch.object(safety, "export_failed_archive", return_value="diagnostic.f3d") as export,
            self.assertRaises(ValueError) as caught,
        ):
            with safety.job_document("Plate5Job9"):
                raise ValueError("Tool too short")
        self.assertEqual(caught.exception.saved_to, '"diagnostic.f3d" on the Runner')
        self.assertEqual(export.call_args.args[1:], (doc, "Plate5Job9"))
        self.assertIs(doc.closed, False)

    def test_empty_document_is_not_saved(self):
        doc, saves = FakeDoc(parts=0), []
        safety = load_safety(doc, saves)
        with self.assertRaises(ValueError) as caught:
            with safety.job_document("Plate5Job9"):
                raise ValueError("Download failed")
        self.assertEqual(saves, [])
        self.assertFalse(hasattr(caught.exception, "saved_to"))

    def test_successful_job_is_not_saved_as_failed(self):
        doc, saves = FakeDoc(parts=3), []
        safety = load_safety(doc, saves)
        with safety.job_document("Plate5Job9"):
            pass
        self.assertEqual(saves, [])
        self.assertIs(doc.closed, False)

    def test_unnamed_document_is_not_saved(self):
        doc, saves = FakeDoc(parts=3), []
        safety = load_safety(doc, saves)
        with self.assertRaises(ValueError):
            with safety.job_document():
                raise ValueError("boom")
        self.assertEqual(saves, [])


if __name__ == "__main__":
    unittest.main()
