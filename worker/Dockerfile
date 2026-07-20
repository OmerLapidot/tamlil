# GPU worker for SageMaker "bring your own container" async inference:
# faster-whisper (ivrit-ai turbo ct2) + pyannote speaker diarization,
# merged via merge.py into the app's transcript.json schema.
#
# Deploy target is ml.g5.xlarge (x86_64 + NVIDIA GPU) -- built explicitly
# for linux/amd64 since this is authored/built from an ARM Mac (Colima),
# where it runs under QEMU emulation. CUDA itself only works on real
# NVIDIA hardware (SageMaker), so this image cannot be *run* with GPU
# support locally; the pipeline LOGIC is validated separately via a local
# CPU uv env (transcribe.py's CPU fallback -- see worker's report).
FROM --platform=linux/amd64 nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# python3.12 (Ubuntu 22.04 ships 3.10 by default -- deadsnakes PPA has
# 3.12) + ffmpeg (audio decode/resample: the pipeline's first step) + pip.
RUN apt-get update && apt-get install -y --no-install-recommends \
      software-properties-common curl ca-certificates gnupg \
    && add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update && apt-get install -y --no-install-recommends \
      python3.12 python3.12-venv python3.12-dev \
      ffmpeg \
    && curl -sS https://bootstrap.pypa.io/get-pip.py | python3.12 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/worker

# ---------------------------------------------------------------------
# Pinned dependency set -- the exact combination proven to work together
# locally on 2026-07-12 / re-verified 2026-07-14 (CPU smoke test, see
# report): torch==2.7.1 paired with a matching torchaudio==2.7.1 (a
# mismatched torchaudio build fails to even import -- "Symbol not found"
# at dlopen), numpy<2.0 (pyannote.audio 3.1.x still uses the
# NumPy<2-removed np.NaN alias), huggingface_hub<1.0 (pyannote/faster-
# whisper's model-download call signatures predate huggingface_hub 1.0).
# torch/torchaudio come from the CUDA 12.6 wheel index (torch==2.7.1 has
# no published cu124 build -- PyTorch's cu124 index tops out at 2.6.0;
# 2.7.1 is published for cu126/cu128 -- hence the base image above is
# 12.6.3, not 12.4.1) so GPU inference actually works on the ml.g5.xlarge
# deploy target; everything else is plain PyPI (no GPU-specific build).
# The torch wheel bundles its own CUDA runtime libs (nvidia-cublas-cu12
# etc, pulled in as pip deps) so it doesn't need to exactly match the
# base image's CUDA toolkit version -- only the host GPU driver needs to
# support CUDA 12.6, which current-generation g5 instances do.
# ---------------------------------------------------------------------
RUN python3.12 -m pip install --no-cache-dir \
      torch==2.7.1 torchaudio==2.7.1 \
      --index-url https://download.pytorch.org/whl/cu126 \
    && python3.12 -m pip install --no-cache-dir \
      "numpy<2.0" \
      "huggingface_hub<1.0" \
      "faster-whisper>=1.0" \
      "pyannote.audio>=3.1,<3.2" \
      "boto3>=1.34" \
      "fastapi>=0.115" \
      "uvicorn[standard]>=0.30"

# ---------------------------------------------------------------------
# Bundle the models into the image at build time -- no Hugging Face
# network access needed at runtime (HF_HUB_OFFLINE=1 below locks that
# down). Both faster-whisper's model download and pyannote.audio's
# Pipeline.from_pretrained (segmentation + wespeaker embedding sub-models
# included) go through huggingface_hub and respect HF_HOME, so pointing
# it at a persistent in-image path here and reusing the same path at
# runtime is sufficient for both -- confirmed against the actual local HF
# cache produced by this exact pair of calls (2026-07-12/14).
#
# merge.py is copied in before this step (not after) so the pyannote
# checkpoint weights_only=False shim -- needed because torch>=2.6 defaults
# torch.load(weights_only=True), which rejects pyannote's pickled (non-
# tensor) checkpoint contents -- is exercised here too, at build time, the
# same way transcribe.py applies it at runtime. That way a shim regression
# fails the BUILD, not a later invocation.
# ---------------------------------------------------------------------
# faster-whisper honors HF_HOME, but pyannote.audio does NOT: its cache dir is
# PYANNOTE_CACHE (default ~/.cache/torch/pyannote -- see
# pyannote/audio/core/model.py CACHE_DIR). Without pinning it, the build (run as
# root) downloaded pyannote's config.yaml + sub-models to /root/.cache/torch/
# pyannote, while the runtime (run as appuser, HF_HUB_OFFLINE=1) looked in
# /home/appuser/.cache/torch/pyannote -- empty -> it tried the Hub -> offline ->
# LocalEntryNotFoundError, and every transcription failed at the diarization
# step. Pin PYANNOTE_CACHE to a fixed absolute path so build and runtime (any
# user) resolve the SAME bundled cache. CACHE_DIR is read at import time, so the
# env must be set before the download RUN below (and it persists to runtime).
ENV HF_HOME=/opt/hf-cache \
    PYANNOTE_CACHE=/opt/pyannote-cache
COPY merge.py transcribe.py serve.py ./
RUN python3.12 -c "from transcribe import _get_whisper_model, _get_diarization_pipeline; \
_get_whisper_model('cpu'); _get_diarization_pipeline('cpu')"

ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    PORT=8080

# SageMaker hosting launches a serving container as `docker run <image> serve`
# -- it OVERRIDES the image CMD with the single argument `serve`. The NVIDIA
# base image's ENTRYPOINT (/opt/nvidia/nvidia_entrypoint.sh) then does
# `exec "$@"` -> `exec serve`, so a `serve` executable MUST exist on PATH. Our
# `CMD ["python3.12","serve.py"]` below is therefore IGNORED under SageMaker;
# without this shim the container dies instantly at startup with
# `exec: serve: not found`, uvicorn never binds, and the endpoint fails its
# ping health check ("primary container ... did not pass the ping health
# check"). Create it while still root (USER appuser is switched to below);
# 0755 so the non-root runtime user can execute it. The CMD is kept for local
# `docker run` / compose convenience where no `serve` arg is passed.
RUN printf '#!/usr/bin/env bash\nexec python3.12 /opt/worker/serve.py\n' > /usr/local/bin/serve \
    && chmod 0755 /usr/local/bin/serve

# ---------------------------------------------------------------------
# Run as a non-root user. This container downloads and executes ffmpeg
# + PyTorch model inference over audio uploaded by end users -- least
# privilege limits the blast radius if that pipeline (or a future dep)
# is ever exploited. Everything created by the RUN/COPY steps above
# (the app dir /opt/worker AND the bundled model cache /opt/hf-cache,
# both populated as root during the build) must be chowned to the new
# user BEFORE switching to it with USER, otherwise the runtime process
# couldn't read its own code or its own bundled models. /tmp (where
# run_job's tempfile.TemporaryDirectory lands downloaded audio) needs
# no chown -- it's already world-writable (sticky bit) in the base
# image. useradd/chown are core coreutils/shadow-utils already present
# in the base Ubuntu image, no extra apt install needed.
# ---------------------------------------------------------------------
RUN useradd -m -u 1000 appuser \
    && chown -R appuser:appuser /opt/worker /opt/hf-cache /opt/pyannote-cache

USER appuser

# Build-time GUARD: prove the runtime user (appuser) can load BOTH models fully
# OFFLINE from the bundled caches -- the exact runtime condition. This is what
# would have caught the pyannote cache-path bug (models present but under a
# path/user the runtime couldn't read) at build instead of on the first live
# job. HF_HUB_OFFLINE is already set above; run as appuser (post-USER) so a
# permission/path mismatch fails the BUILD. Loads on CPU (no GPU at build).
RUN HF_HUB_OFFLINE=1 python3.12 -c "from transcribe import _get_whisper_model, _get_diarization_pipeline; \
_get_whisper_model('cpu'); _get_diarization_pipeline('cpu'); print('offline model load OK as appuser')"

EXPOSE 8080

CMD ["python3.12", "serve.py"]
