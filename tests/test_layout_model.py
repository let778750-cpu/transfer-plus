import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.layout_model import load_layout_model


class LayoutModelTests(unittest.TestCase):
    def setUp(self):
        self.fallback = Mock()
        self.runtime = Mock()
        self.runtime.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        self.model_type = type("OnnxModel", (), {})
        session = self.runtime.InferenceSession.return_value
        session.get_modelmeta().custom_metadata_map = {"stride": "32", "names": "{0: 'text'}"}
        self.enterContext(patch.dict(sys.modules, {
            "onnxruntime": self.runtime,
            "babeldoc.docvision.base_doclayout": SimpleNamespace(DocLayoutModel=self.fallback),
            "babeldoc.docvision.doclayout": SimpleNamespace(OnnxModel=self.model_type,
                get_doclayout_onnx_model_path=lambda: Path("original.onnx")),
        }))
        self.enterContext(patch("sys.platform", "win32"))

    def test_direct_session_uses_the_original_model_and_metadata(self):
        result = load_layout_model()
        self.runtime.InferenceSession.assert_called_once_with(
            "original.onnx", providers=["CPUExecutionProvider"])
        self.assertIs(type(result), self.model_type)
        self.assertEqual((result._stride, result._names), (32, {0: "text"}))
        self.assertIs(result.model, self.runtime.InferenceSession.return_value)

    def test_other_platforms_use_original_provider_selection(self):
        with patch("sys.platform", "darwin"):
            self.assertIs(load_layout_model(), self.fallback.load_available.return_value)
        self.runtime.InferenceSession.assert_not_called()

    def test_session_initialization_failure_uses_upstream_loader(self):
        self.runtime.InferenceSession.side_effect = RuntimeError("unsupported option")
        self.assertIs(load_layout_model(), self.fallback.load_available.return_value)
        self.fallback.load_available.assert_called_once_with()
