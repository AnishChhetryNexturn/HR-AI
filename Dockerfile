FROM python:3.11-slim AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m pip install --prefix=/install .

FROM python:3.11-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    HR_AI_CONFIG_DIR=config
WORKDIR /app
RUN addgroup --system app && adduser --system --ingroup app app
COPY --from=build /install /usr/local
COPY config ./config
COPY data ./data
COPY src ./src
USER app
EXPOSE 8000
CMD ["uvicorn", "hr_ai.interfaces.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
