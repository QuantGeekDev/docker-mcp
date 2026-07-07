FROM python:3.12-alpine

WORKDIR /app

RUN apk add --no-cache docker-cli

RUN pip install --no-cache-dir uv

COPY pyproject.toml README.md ./
COPY src/ src/

RUN uv pip install --system --no-cache .

EXPOSE 8080

ENV DOCKER_MCP_TRANSPORT=http
ENV DOCKER_MCP_HOST=0.0.0.0
ENV DOCKER_MCP_PORT=8080

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')"

ENTRYPOINT ["docker-mcp"]
