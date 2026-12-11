"""Download every model at image build time so the first claim does not wait for it."""
from huggingface_hub import snapshot_download

for repo, patterns in [
    ("facebook/mms-lid-256", ["*.json", "*.safetensors"]),
    ("openai/whisper-small", ["*.json", "*.safetensors", "*.txt"]),
    ("boumehdi/wav2vec2-large-xlsr-moroccan-darija", ["*.json", "*.bin", "*.safetensors", "*.txt"]),
    ("facebook/mms-1b-all", ["*.json", "model.safetensors", "adapter.shi.safetensors", "adapter.kab.safetensors"]),
]:
    print("fetching", repo, flush=True)
    snapshot_download(repo, allow_patterns=patterns)

from rapidocr import RapidOCR  # noqa: E402  (downloads its ONNX models on first construction)

RapidOCR(params={"Global.log_level": "warning"})
print("models ready", flush=True)
