FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir uv==0.13.8
WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY apps/gateway apps/gateway
COPY apps/control_api/pyproject.toml apps/control_api/pyproject.toml
COPY packages packages
RUN uv sync --frozen --package byok-gateway --no-dev

RUN useradd --create-home --uid 10001 byok && chown -R byok:byok /app
USER byok

EXPOSE 8000
CMD ["uv", "run", "--frozen", "--no-sync", "--package", "byok-gateway", "uvicorn", "byok_gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]

