FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/opt/models/fastembed HF_HUB_DISABLE_TELEMETRY=1

# Tesseract is installed as an alternative OCR engine (OCR_ENGINE=tesseract); RapidOCR is the default.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake models into the image so containers start offline and fast.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')" \
 && python -c "from rapidocr import RapidOCR; RapidOCR()"

COPY app ./app
RUN useradd --create-home --uid 10001 appuser && mkdir -p /data/uploads && chown -R appuser /data /opt/models
USER appuser

ENV STORAGE_DIR=/data/uploads
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers"]
