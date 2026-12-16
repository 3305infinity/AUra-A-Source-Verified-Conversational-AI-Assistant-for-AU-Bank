# Audio and video ingestion

Written for: operators setting up AUra and engineers working on the media path.

AUra transcribes audio and video **on this host only**. No media is ever sent
to a hosted speech service. That is not a configuration choice you can reverse
with an environment variable — there is no hosted ASR adapter in the codebase,
and `build_transcription_provider` refuses to construct any provider that
transmits audio without a recorded approval. See `provider-decisions.md`.

Transcription is **off by default**. A fresh deployment accepts and stores
audio and video, then reports `PROVIDER_UNAVAILABLE` — the file is kept and
can be reprocessed once you enable a provider. It is never silently skipped,
and never reported as empty.

---

## 1. Install the system dependencies

### FFmpeg

AUra decodes media with **PyAV**, which bundles ffmpeg's libraries and links
them into the process. It does **not** shell out to the `ffmpeg` binary, so
there is no command line for a filename to be interpolated into. Installing
the binary is still worthwhile for debugging files by hand, and the test suite
uses it to build fixtures.

```bash
# Windows
winget install Gyan.FFmpeg
# macOS
brew install ffmpeg
# Debian/Ubuntu
sudo apt install ffmpeg
```

Verify: `ffmpeg -version`.

### Python extras

```bash
pip install -e ".[media,asr-local]"
```

| Extra | Pins | Provides |
|---|---|---|
| `media` | `av==13.1.0` | container probing, audio demux |
| `asr-local` | `faster-whisper==1.1.0` | on-device Whisper |

`faster-whisper` pulls in `ctranslate2` and `onnxruntime`. On Windows this
needs the Microsoft Visual C++ redistributable, which is usually already
present.

## 2. Download a model

Models are **never** downloaded automatically — not at API startup, not during
a request, not by a worker picking up a job. `AURA_ASR_ALLOW_DOWNLOAD` defaults
to `false`, and the adapter passes `local_files_only=True` when it is. A
missing model produces an error naming this command:

```bash
python scripts/download_model.py --whisper --whisper-model small
```

| Model | Download | RAM (int8) | Relative speed | Notes |
|---|---|---|---|---|
| `tiny` | ~75 MB | ~400 MB | fastest | Weak. Misreads currency; test-only. |
| `base` | ~145 MB | ~500 MB | fast | |
| `small` | ~480 MB | ~1 GB | moderate | **Default.** Reasonable floor for banking content. |
| `medium` | ~1.5 GB | ~2.6 GB | slow | |
| `large-v3` | ~3.1 GB | ~4.7 GB | slowest | Best for Hindi and code-switched speech. |

Measured here: `tiny`/`int8` on CPU transcribed 8.6 s of English in 6.6 s —
roughly 0.8× real time. Larger models are considerably slower; `medium` on CPU
runs slower than real time, so a one-hour recording takes more than an hour.
Budget accordingly, or use a GPU.

## 3. Configure

```bash
AURA_ASR_PROVIDER=local_whisper      # disabled | mock | local_whisper
AURA_ASR_LOCAL_MODEL=small
AURA_ASR_LOCAL_DEVICE=cpu            # cpu | cuda | auto
AURA_ASR_LOCAL_COMPUTE_TYPE=int8     # int8 | int8_float16 | float16 | float32
AURA_ASR_MAX_DURATION_SECONDS=3600
AURA_ASR_TIMEOUT_SECONDS=1800
AURA_ASR_LANGUAGE=                   # blank = detect; or en, hi
AURA_ASR_BATCH_SIZE=0                # 0 = sequential
AURA_ASR_ALLOW_DOWNLOAD=false
AURA_MAX_MEDIA_UPLOAD_BYTES=209715200
```

Notes on the ones that are easy to get wrong:

- **`AURA_ASR_LOCAL_DEVICE=auto`** resolves to `cuda` only if `torch.cuda` is
  available, and the resolved value — never the word "auto" — is what gets
  logged and reported.
- **`AURA_ASR_LANGUAGE`** blank is usually right. Whisper detects the language
  per file, which a mixed Hindi/English corpus needs. Set it only when the
  content is known to be one language; detection does mislabel short or noisy
  clips.
- **`AURA_ASR_COMPUTE_TYPE=int8`** is the CPU default and roughly halves
  memory against `float32` for a small accuracy cost. On GPU prefer
  `float16`.
- **`AURA_ASR_PROVIDER=mock`** fabricates transcripts from a file hash. It
  exists so pipeline tests can run without a model. `Settings` refuses to
  start with it in production.

## 4. Start the worker

Media never processes inside an HTTP request. Upload returns a job id; a Celery
worker does the work.

```bash
# Terminal 1
uvicorn app.main:app --app-dir apps/api --port 8000
# Terminal 2
python -m celery -A app.worker worker --loglevel=info --pool=solo   # --pool=solo on Windows
```

Set `AURA_JOB_QUEUE=inline` to process in-process instead. Convenient locally;
refused in production.

## 5. Supported formats and limits

| Family | Extensions | Extractor | Real inference verified |
|---|---|---|---|
| Audio | `.wav` `.mp3` `.m4a` `.flac` `.ogg` | `AudioExtractor` | yes |
| Audio | `.aac` | `AudioExtractor` | registered, not transcribed in a test |
| Video | `.mp4` `.mov` `.mkv` `.webm` | `VideoExtractor` | yes |
| Video | `.avi` | `VideoExtractor` | registered, not transcribed in a test |

"Real inference verified" means a test in `tests/integration/test_whisper_real.py`
transcribes an ffmpeg-encoded file of that container with the actual model and
asserts on the content. `.aac` and `.avi` are accepted by the validator and
routed to an extractor, but no test drives speech through them.

`.webm` is owned by `VideoExtractor` even when it holds audio only. A WebM or
Matroska container can carry audio, video or both; the demux takes whichever
audio track exists. Two extractors claiming one extension would make the
outcome depend on registry ordering.

Every upload is checked three ways — extension, declared MIME type, and the
magic bytes of the stored file — and all three must agree.

| Limit | Default | Setting |
|---|---|---|
| File size | 200 MB | `AURA_MAX_MEDIA_UPLOAD_BYTES` |
| Duration | 1 hour | `AURA_ASR_MAX_DURATION_SECONDS` |
| Wall clock | 30 min | `AURA_ASR_TIMEOUT_SECONDS` |

Duration is read from the container header **before** any decoding. Checking
afterwards would mean a worker spends an hour transcribing a file it then
rejects.

## 6. What you get back

Each transcript cue becomes a segment carrying its own timing, and those
timestamps survive chunking into the database — so a retrieved chunk can cite
a moment in the recording rather than just the file.

Stored on every chunk: document id, source id and version, original filename,
detected language, start and end seconds, extraction method
(`transcription`), model name and revision, and the chunk's content hash.

## 7. Known limitations

- **Hindi is untested.** The code handles it — detection and override both
  work — but no Hindi audio fixture exists on the build machine, so no claim
  is made about Hindi accuracy. Use `large-v3` for Hindi or code-switched
  speech; the smaller models are poor at both.
- **GPU is unverified.** The code path exists and resolves correctly; no CUDA
  device was available to exercise it.
- **The timeout frees the job, not the CPU.** CTranslate2 decoding is not
  interruptible. On timeout the job fails and can be retried, but the decode
  thread runs to completion in the background. It is a liveness guard, not a
  kill switch.
- **Small models misread numbers.** `tiny` rendered "199 rupees" as "$199".
  For a fee schedule that matters — do not use `tiny` for anything but tests.
- **Speakers are not separated.** There is no diarisation, so a recording with
  several voices produces one undifferentiated transcript.
- **Video frames are never read.** Only the audio stream is decoded. Slides or
  on-screen text in a video are not captured.
- **Rate limiting is per process.** Two workers do not coordinate.

## 8. Running the tests

```bash
# Container handling; mocked transcription. Needs ffmpeg + a TTS voice.
pytest tests/unit/test_media.py

# Full pipeline, mocked transcription. Needs PostgreSQL.
pytest tests/integration/test_media_pipeline.py

# REAL inference. The only evidence of transcription working.
pytest tests/integration/test_whisper_real.py
```

Every one of these skips with a specific reason when a prerequisite is missing
— a missing model, a missing voice, a missing binary. A skip is never reported
as a pass, and a mocked pass is never evidence about Whisper.
