# Minimal image for the Portugal Data API MCP server (stdio transport).
#
# The image contains only the MCP stdio front-end. The datasets, the scraping
# and the x402 payment rail stay on the hosted service side, reachable over
# MCP Streamable HTTP at https://hermesportugal.duckdns.org/mcp-ptdata/
#
# Build:  docker build -t portugal-data-mcp .
# Run:    docker run -i --rm portugal-data-mcp

FROM python:3.12-slim

WORKDIR /app

COPY server.py /app/server.py

ENV PYTHONUNBUFFERED=1 \
    PORTUGAL_DATA_API_URL=https://hermesportugal.duckdns.org/mcp-ptdata/

ENTRYPOINT ["python", "/app/server.py"]
