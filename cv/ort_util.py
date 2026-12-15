"""Shared ONNX Runtime session setup: use the GPU when available, else CPU.

onnxruntime-gpu needs the CUDA/cuDNN DLLs; importing torch (CUDA build) loads them, otherwise
ort.preload_dlls() tries the pip-installed NVIDIA packages. Both must target the same CUDA major
version (currently CUDA 13: torch 2.14.1+cu130 with onnxruntime-gpu 1.31).
"""

import onnxruntime as ort


def make_session(model_path, device="auto"):
    """device: 'auto' (GPU if usable), 'cuda', or 'cpu'. Prints which provider actually runs."""
    providers = ["CPUExecutionProvider"]
    if device in ("auto", "cuda") and "CUDAExecutionProvider" in ort.get_available_providers():
        try:
            import torch  # noqa: F401  (loads CUDA/cuDNN DLLs for onnxruntime)
        except ImportError:
            ort.preload_dlls()
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    sess = ort.InferenceSession(model_path, providers=providers)
    active = sess.get_providers()[0]
    if device == "cuda" and active != "CUDAExecutionProvider":
        raise SystemExit("CUDA requested but ONNX Runtime fell back to CPU (check CUDA/cuDNN versions)")
    print(f"onnxruntime {ort.__version__} running on {active}")
    return sess
