FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir uv==0.13.8
WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY apps/control_api apps/control_api
COPY apps/gateway/pyproject.toml apps/gateway/pyproject.toml
COPY packages packages
RUN uv sync --frozen --package byok-control-api --no-dev

RUN useradd --create-home --uid 10001 byok && chown -R byok:byok /app
USER byok

EXPOSE 8001
CMD ["uv", "run", "--frozen", "--no-sync", "--package", "byok-control-api", "uvicorn", "byok_control_api.main:app", "--host", "0.0.0.0", "--port", "8001"]

