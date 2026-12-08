FROM ghcr.io/astral-sh/uv:0.11.3 AS uv
FROM python:3.13-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/src/38_deployable_agent

COPY src/07_association_toolkit/pyproject.toml src/07_association_toolkit/README.md ../07_association_toolkit/
COPY src/07_association_toolkit/src/ ../07_association_toolkit/src/
COPY src/14_association_knowledge/pyproject.toml src/14_association_knowledge/README.md ../14_association_knowledge/
COPY src/14_association_knowledge/src/ ../14_association_knowledge/src/
COPY src/38_deployable_agent/pyproject.toml src/38_deployable_agent/uv.lock src/38_deployable_agent/service_*.py ./
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-bookworm
COPY --from=build /app/src/38_deployable_agent/.venv /app/src/38_deployable_agent/.venv
ENV PATH="/app/src/38_deployable_agent/.venv/bin:$PATH" \
    AGENT_DB=/var/lib/agent/state.sqlite3 \
    PYTHONUNBUFFERED=1
RUN install -d -o 10001 -g 10001 -m 0700 /var/lib/agent
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "service_api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
