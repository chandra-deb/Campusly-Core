FROM python:3.12-slim-bookworm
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

RUN uv pip install --system --no-cache -r pyproject.toml



COPY . .


CMD ["sh", "-c", "alembic upgrade head && gunicorn app.main:app -w 5 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000"]


