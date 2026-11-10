FROM python:3.12-slim
WORKDIR /app

# Prevent Python from buffering stdout and stderr
ENV PYTHONUNBUFFERED=1

# system dependencies (VERY IMPORTANT)
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*


RUN pip install uv

COPY pyproject.toml .
COPY uv.lock .

# Install pinned versions from uv.lock (not a fresh resolve of pyproject.toml),
# otherwise new upstream releases can break the image on rebuild.
RUN uv export --frozen --no-hashes --no-emit-project --no-dev -o /tmp/requirements.txt \
    && uv pip install --system --no-cache -r /tmp/requirements.txt



COPY . .

RUN python -m app.migrations graph

CMD ["sh", "-c", "python -m app.migrations upgrade && exec gunicorn app.main:app -w 5 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000"]


