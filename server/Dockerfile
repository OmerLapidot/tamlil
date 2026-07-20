FROM public.ecr.aws/docker/library/python:3.12-slim

# Lambda Web Adapter: lets the plain FastAPI/uvicorn HTTP server run
# behind Lambda's invoke API unchanged.
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.8.4 /lambda-adapter /opt/extensions/lambda-adapter

# WeasyPrint's runtime libs (pango/cairo/gdk-pixbuf) + a Hebrew-capable
# font. fonts-noto-core ships Noto Sans Hebrew, which is the fallback
# font in export/pdf_export.py's font-family list ("David", "Arial
# Hebrew", "Noto Sans Hebrew", sans-serif) -- David/Arial Hebrew don't
# exist on Linux, so Noto Sans Hebrew is what actually renders Hebrew
# glyphs in the container. Verified present via `apt list` before
# relying on it (see deploy-d2-report.md for the check).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libcairo2 \
    libgdk-pixbuf-2.0-0 \
    libffi8 \
    shared-mime-info \
    fonts-noto-core \
    fontconfig \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /var/task

# Install pinned deps from the lockfile-derived requirements (exact
# versions, generated via `uv export` from uv.lock) BEFORE copying app
# code so this layer stays cached across code changes. Pinning matters
# for a deploy artifact: a `>=` floor could silently pull a newer
# WeasyPrint whose pango expectations differ and break Hebrew PDF
# rendering in prod. requirements.lock.txt ships in git (not ignored).
COPY requirements.lock.txt ./
RUN pip install --no-cache-dir -r requirements.lock.txt

# Copy ALL top-level server modules, not a hand-maintained list: app.py imports
# quotas + storage (which imports storage_s3), and an explicit list silently
# omitted quotas.py once already -- shipping a Lambda that crashed on startup
# with `ModuleNotFoundError: No module named 'quotas'`. `*.py` auto-includes any
# new sibling module so that class of bug can't recur. (convert_fixtures.py is a
# local-only fixture generator that comes along but is never imported at
# runtime, so it's inert here.) data/ is NOT copied -- it comes from S3 in prod
# (TAMLIL_STORAGE=s3).
COPY *.py ./
COPY export/ ./export/

ENV PORT=8000 \
    AWS_LWA_PORT=8000 \
    TAMLIL_STORAGE=s3

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
