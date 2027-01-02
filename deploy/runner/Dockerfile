# What a team agent runs in on the server. Built from the repository root:
#
#   docker build -f deploy/runner/Dockerfile -t cylist-runner .
#
# One image for all three steps of a run (cli/cylist_cli/server_run.py); each is
# a container of its own, given only its own secrets:
#
#   server-run fetch    CYLIST_REPO_TOKEN     /work/main read-write
#   server-run play     CYLIST_AGENT_KEY      /work/main read-only, /work/clone
#   server-run push     CYLIST_REPO_TOKEN     /work/main read-write, /work/clone read-only
#
# All three have CYLIST_URL, CYLIST_TOKEN (the run's own), /job/job.json and
# /work/scratch, which is for one run and holds nothing worth keeping.

FROM node:22-slim AS harnesses

WORKDIR /opt/harnesses
COPY deploy/runner/package.json deploy/runner/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

FROM python:3.12-slim

# What an agent finds to work with. It is not root, so it cannot install more
# of these; a project's own packages go in its clone or its home.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl git jq make openssh-client patch procps ripgrep tini unzip \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /uvx /usr/local/bin/
COPY --from=harnesses /usr/local/bin/node /usr/local/bin/node
COPY --from=harnesses /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY --from=harnesses /opt/harnesses /opt/harnesses
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# Each in an environment of its own, from its own lockfile.
COPY cli/pyproject.toml cli/uv.lock cli/README.md /opt/cylist/cli/
COPY cli/cylist_cli /opt/cylist/cli/cylist_cli
COPY mcp/pyproject.toml mcp/uv.lock /opt/cylist/mcp/
COPY mcp/cylist_mcp /opt/cylist/mcp/cylist_mcp
RUN export UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    && uv sync --frozen --no-dev --no-cache --project /opt/cylist/cli \
    && uv sync --frozen --no-dev --no-cache --project /opt/cylist/mcp \
    && ln -s /opt/cylist/cli/.venv/bin/cylist /opt/cylist/mcp/.venv/bin/cylist-mcp /usr/local/bin/

RUN useradd --uid 10001 --create-home runner \
    && mkdir -p /work/main /work/clone /work/scratch /job \
    && chown -R runner /work
USER 10001
WORKDIR /work

ENV PYTHONUNBUFFERED=1 \
    CYLIST_ACP_CLAUDE=/opt/harnesses/node_modules/.bin/claude-agent-acp \
    CYLIST_ACP_CODEX=/opt/harnesses/node_modules/.bin/codex-acp

# tini, because an agent leaves processes behind and something has to reap them.
ENTRYPOINT ["tini", "--", "cylist"]
CMD ["server-run", "--help"]
