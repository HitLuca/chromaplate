FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY scripts ./scripts
COPY web ./web
EXPOSE 8000
VOLUME ["/app/out"]
CMD [".venv/bin/python", "scripts/web.py", "--host", "0.0.0.0", "--port", "8000"]
