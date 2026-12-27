FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OMP_NUM_THREADS=2 \
    OPENBLAS_NUM_THREADS=1

WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /models/ta /models/en

RUN curl --fail --location --retry 10 --retry-all-errors --retry-max-time 600 \
      https://huggingface.co/csndhanasekar/sherpa-onnx-indicconformer-ta-int8/resolve/main/model.int8.onnx \
      --output /models/ta/model.int8.onnx \
    && curl --fail --location --retry 10 --retry-all-errors --retry-max-time 600 \
      https://huggingface.co/csndhanasekar/sherpa-onnx-indicconformer-ta-int8/resolve/main/tokens.txt \
      --output /models/ta/tokens.txt \
    && curl --fail --location --retry 10 --retry-all-errors --retry-max-time 600 \
      https://huggingface.co/csndhanasekar/sherpa-onnx-indicconformer-ta-int8/resolve/main/LICENSE \
      --output /models/ta/LICENSE \
    && curl --fail --location --retry 10 --retry-all-errors --retry-max-time 600 \
      https://huggingface.co/VocaHQ/sherpa-onnx-nemo-parakeet-tdt-ctc-110m-en-int8/resolve/main/model.int8.onnx \
      --output /models/en/model.int8.onnx \
    && curl --fail --location --retry 10 --retry-all-errors --retry-max-time 600 \
      https://huggingface.co/VocaHQ/sherpa-onnx-nemo-parakeet-tdt-ctc-110m-en-int8/resolve/main/tokens.txt \
      --output /models/en/tokens.txt

COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY app.py NOTICE.md ./

RUN useradd --system --uid 10001 sherpa \
    && chown -R sherpa:sherpa /app /models
USER sherpa

EXPOSE 8080
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1"]
