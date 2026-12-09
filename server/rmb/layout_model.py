"""Load the pinned BabelDOC layout detector for a local translation worker."""
import ast
import logging
import sys
import threading


def load_layout_model():
    from babeldoc.docvision.base_doclayout import DocLayoutModel

    if sys.platform != "win32":
        return DocLayoutModel.load_available()

    try:
        import onnxruntime as ort
        from babeldoc.docvision.doclayout import OnnxModel, get_doclayout_onnx_model_path
        # Load the original graph and metadata once. Keep the pinned BabelDOC
        # Windows provider selection and ORT's default session/thread options.
        path = get_doclayout_onnx_model_path()
        providers = [name for name in ort.get_available_providers() if name.lower().startswith("cpu")]
        session = ort.InferenceSession(str(path), providers=providers)
        metadata = session.get_modelmeta().custom_metadata_map
        model = OnnxModel.__new__(OnnxModel)
        model.model_path = path
        model.model = session
        model._stride = ast.literal_eval(metadata["stride"])
        model._names = ast.literal_eval(metadata["names"])
        model.lock = threading.Lock()
        return model
    except Exception as exc:
        logging.getLogger(__name__).debug("Using BabelDOC's default layout session: %s", type(exc).__name__)
        return DocLayoutModel.load_available()
