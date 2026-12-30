# Deployer

The tool of [Composition](04-composition.md): it reads a `component.yaml`, adds what it
requires, validates the result, and generates the deployment files.

> Status: local development and a single production server. Part of `necsora-core` (formerly `necsora-deployer`).

## Usage

```bash
pip install "necsora-core @ git+https://github.com/Necsora-community/necsora-core@v0.13.0"
necsora-deploy component.yaml --catalog http://localhost:8080 -o deploy
IDENTITY_SIGNING_KEY=... docker compose -f deploy/docker-compose.yaml up
```

- `--catalog` (or `$NECSORA_CATALOG_URL`): the manifests of the components required with a `version` are
  read from the catalog: `POST /v1/resolutions` picks compatible versions, then `getManifest` fetches
  each one. If the catalog needs a token, put it in `$NECSORA_CATALOG_TOKEN`.
- `--components`: folder with `<name>/component.yaml`, searched before the catalog (offline use, tests).
- Components with a local `source:` are read from that folder and built the way the folder says:
  the `build:` section of its own `docker-compose.yaml` (the service named like the component, or the
  only one with a `build:`), else a `Dockerfile` at its root. With neither, `runtime.image` is used.
- The composition is checked first; nothing is written if it is invalid.

## What it generates

| Output | Contents |
|---|---|
| `docker-compose.yaml` | One service per component, one container per resource (`postgres`, `broker` → NATS, `smtp` → Mailpit, `redis`) and the gateway |
| `Caddyfile` | The gateway: the root at `/`, the others under their path, with the prefix removed |
| `.env.example` | The variables the compose file reads from `.env` |

Only the gateway is published: `http://localhost:8000` locally (`GATEWAY_PORT` changes it).

## Authentication

`--auth oidc` sets `AUTH_MODE=oidc` on every component, which then checks the token of each call
against `OIDC_ISSUER_URL` and `OIDC_AUDIENCE` (from `.env`). The default for local development is
`none`.

## Production

```bash
necsora-deploy component.yaml --components manifests --target production -o deploy
cp deploy/.env.example deploy/.env   # fill it in, from your secret manager
docker compose -f deploy/docker-compose.yaml up -d --build
```

One server with Docker. Authentication is always OIDC, the gateway listens on 80 and 443 and gets
a certificate for `gateway.host` (or `GATEWAY_HOST`), the database password comes from `.env`,
mail goes to your own server (`<RESOURCE>_URL`), and services restart after a reboot. The files
contain absolute paths: generate them on the server that runs them. Backups are not handled.

## Not yet

- `replicas`, `provider`
- Resource types `llm` and `object-storage` (reported as an error)
- Orchestrators and hosted platforms
