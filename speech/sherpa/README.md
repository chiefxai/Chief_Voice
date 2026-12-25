# Sherpa Indic STT service

CPU-only private Cloud Run service for Tamil and English offline recognition.
The Docker build packages the INT8 IndicConformer NeMo CTC models so runtime
instances do not download model files.

## API

- `GET /api/health`
- `GET /api/models`
- `POST /api/transcribe` with `{ "model", "sample_rate", "encoding": "pcm_s16le", "audio_base64" }`

Audio is mono signed 16-bit PCM, limited to 15 seconds per request. Sherpa ONNX
resamples input to the model rate when needed. The endpoint is intended for
authenticated service-to-service calls from the ChiefVoice API.

Models:

- `indicconformer-ta-ctc-int8` — Tamil
- `parakeet-tdt-ctc-110m-en-int8` — English

Both models are selectable on agent profiles. Each agent STT selection uses a
single recognition model; bilingual TTS responses choose Tamil or English from
the response script when both are in the agent's supported languages.

The voice runtime performs utterance segmentation before calling this
non-streaming recognizer. See [NOTICE.md](NOTICE.md) for model attribution.
