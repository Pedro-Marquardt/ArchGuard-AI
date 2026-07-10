# syntax=docker/dockerfile:1
FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive

# Native libs required at runtime:
#   libcairo2/libpango-1.0-0 -> cairosvg (SVG -> PNG diagram uploads)
#   libgl1/libglib2.0-0      -> opencv-python-headless / onnxruntime
#   curl                     -> container HEALTHCHECK against Streamlit's own health endpoint
RUN apt-get update && apt-get install -y --no-install-recommends \
    libcairo2 libpango-1.0-0 libgl1 libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
# sentence-transformers pulls torch; default Linux wheels bundle NVIDIA CUDA (~2 GB).
# Pre-install CPU-only torch so pip skips cuda-toolkit / nvidia-* packages.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -f http://localhost:8501/_stcore/health || exit 1

CMD ["streamlit", "run", "app/main.py", "--server.port=8501", "--server.address=0.0.0.0"]
