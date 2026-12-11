# VeriClaim demo: pipeline + all readers (photo detector, OCR, speech) + web demo on port 8700.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV HF_HOME=/models YOLO_CONFIG_DIR=/tmp/ultralytics YOLO_VERBOSE=False PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8700
COPY pyproject.toml requirements.lock ./
COPY vericlaim ./vericlaim
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision \
 && pip install --no-cache-dir -e ".[multimodal,audio]"
COPY app/prefetch.py ./app/prefetch.py
RUN python app/prefetch.py
COPY . .
EXPOSE 8700
CMD ["python", "app/server.py"]
