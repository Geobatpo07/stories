# Production deployment

Stories is built as a statically generated Next.js application. DuckDB is required while
building pages but not for ordinary page requests after a successful production build.

## Required configuration

```text
NEXT_PUBLIC_SITE_URL=https://<canonical-production-origin>
DUCKDB_PATH=./database/generated/knowledge.duckdb
```

`NEXT_PUBLIC_SITE_URL` must be the canonical HTTPS origin with no trailing slash. It is
used by canonical metadata, Open Graph, structured breadcrumbs, RSS, sitemap, and robots.

## Build command

```bash
pnpm install --frozen-lockfile
pnpm build:knowledge
pnpm build
```

Both commands must run in the same workspace. Generated knowledge is intentionally not
committed; the pipeline creates it before Next.js collects and statically renders pages.
Do not deploy a previous `.next` directory with a newly generated manifest.

`build:knowledge` uses the TypeScript producer unless `STORIES_BUILD_PRODUCER=python` is set.
`vercel.json` currently leaves it unset, so production runs the TypeScript producer. It was
briefly flipped to the Python producer for the Phase 7 cutover (see `build/README.md`) but
reverted 2026-12-16: Vercel's build image only ships Python 3.15, and `duckdb==1.5.2` (pinned
to the Node reader, see `backend/duckdb-compat.json`) has no cp315 wheel on any stable release
— see the dated note under Phase 7 in `docs/adr/ADR-004-full-python-backend-ladybugdb-mcp.md`
for the full story and the condition for flipping it back. Render is unaffected; it still runs
the real Python backend on a pinned 3.12 venv.

Vercel's zero-config Next.js detection only runs `pnpm build` — it has no way to know
`build:knowledge` must run first, and a deploy relying on that default fails with a missing
manifest. `vercel.json` at the repo root overrides both `installCommand` and `buildCommand`
to the sequence above, so a Vercel project linked to this repo needs no manual dashboard
configuration.

The host must support the native DuckDB package during build. The deployed server does
not need a writable database. Preserve the Node and pnpm versions declared in
`package.json`.

## Deploying the Studio (Python API on a separate host)

Host `backend/` (FastAPI/uvicorn) anywhere that runs a long-lived ASGI process — Render, Fly.io, a
VPS. The repository ships a Render Blueprint, `render.yaml` (Render dashboard → New → Blueprint →
this repo). It builds with a venv inside `backend/` (`python3 -m venv .venv && .venv/bin/pip
install uv && .venv/bin/uv sync --frozen`) and starts `uvicorn main:app`. Do not install uv with
the astral.sh curl script there: it writes to `$HOME/.local/bin`, which the start phase does not
see ("uv: No such file or directory"). The Blueprint sets the non-secret variables; the secrets
(`REVALIDATE_SECRET`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `RESEND_API_KEY`,
`GITHUB_PUBLISH_TOKEN`) are `sync: false` and must be entered in the Render dashboard. The
Blueprint uses `plan: free`, which spins the service down when idle: the first Studio request
after a pause is slow. It declares no health check path, because no route answers an
unauthenticated GET. No Vercel-specific setup is required for this to work correctly, because the Studio's browser
traffic never needs to reach Python directly: with `NEXT_PUBLIC_PYTHON_API_BASE_URL` left unset in
production, the editor's save/publish calls (`lib/studio-client.ts`) fall back to same-origin
relative paths, which land on the Next.js relay routes that already exist and are already tested
(`app/api/studio/**/route.ts`, `app/api/auth/*/route.ts`, via `pythonApiRelay` in
`lib/python-api.ts`). Those routes forward the session cookie themselves, server-to-server — a
server-to-server `fetch()` is never subject to the browser's cross-origin cookie rules, so the
Python host can be on a completely different domain with no CORS configuration and no shared
cookie domain needed.

Set, in the Next.js app's (Vercel) environment:

- `PYTHON_API_BASE_URL` — the Python host's URL (e.g. `https://stories-api.onrender.com`). This is
  the only Python-location variable production needs; it is read server-side only.
- Leave `NEXT_PUBLIC_PYTHON_API_BASE_URL` **unset** on Vercel. Setting it switches the editor to
  calling Python directly from the browser and breaks the session cookie cross-domain.
  `STUDIO_ALLOWED_ORIGINS` is unnecessary on this path; `render.yaml` sets it to the site origin,
  which is harmless (CORS is only enabled for the origins listed).

Set, on the Python host itself:

- `STORIES_ENV=production` — `backend/api/settings.py`'s `is_production` otherwise falls back to
  checking for `VERCEL=1`, which a non-Vercel host never sets. This flag controls the session
  cookie's `Secure` attribute and the login rate limiter's fail-closed behavior, so set it
  explicitly rather than relying on the Vercel-shaped default.
- The usual `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `RESEND_API_KEY`,
  `STUDIO_ADMIN_RESET_FROM_EMAIL`, `GITHUB_PUBLISH_TOKEN`, `GITHUB_REPOSITORY`,
  `GITHUB_PUBLISH_BRANCH`, `REVALIDATE_SECRET`, `NEXT_PUBLIC_SITE_URL`, and
  `STORIES_STUDIO_ENABLED=true` — same values as the Next.js app.

See `.env.example` for the full local-vs-production split, including an alternative: deploying
Next.js and the Python API as two services of the same Vercel project (ADR-004 phase 6, Vercel
Services, Beta as of this writing). That gets genuine same-origin routing at the platform level
instead of same-origin-via-relay as above, but is not required for the Studio to work correctly —
only worth adopting if consolidating onto one Vercel project matters on its own terms.

## Publishing from the Studio (Python API)

The Python Studio API (`backend/`, ADR-004 phase 4) publishes by committing to GitHub, because the
deployed filesystem is read-only. It first fetches the branch head, builds the content tree with
the change applied using the real build pipeline, and only then creates one tree, one commit and
one fast-forward ref update (a slug change writes the new file and deletes the old one in that same
commit). Vercel builds the commit on its own; the API reports it as `deployment: pending` and does
not yet follow or revert that deployment.

Environment (Python service): `GITHUB_PUBLISH_TOKEN` (fine-grained token, this repository only,
"Contents: Read and write"), `GITHUB_REPOSITORY`, optional `GITHUB_PUBLISH_BRANCH` (default
`main`), and `REVALIDATE_SECRET`. Environment (Next.js app): `REVALIDATE_SECRET`, the same value;
`app/api/internal/revalidate` rejects every call without it (503 when it is unset). A person must
create the token and the secret; if `main` is protected, the token's owner must be allowed to push.

## Failure behavior

Production generation stops when:

- the manifest is missing or malformed;
- the knowledge database checksum differs;
- manifest and database counts disagree;
- a graph relationship targets a missing entity;
- the native DuckDB module cannot load.

This fail-closed behavior prevents partially stale research from being published.

## Post-deployment checks

Verify `/`, `/laboratory`, one detail page of each public type, `/search`, `/rss.xml`,
`/sitemap.xml`, `/robots.txt`, the 404 response, keyboard search, theme persistence, and
print preview. Confirm canonical URLs use the production origin.

Rollback by redeploying the previous complete build output. Never copy only the database
or only the manifest between releases.

## Remote MCP over OAuth

The Studio MCP tools are served at `<render-url>/mcp` and protected by OAuth 2.1 (design and
variables: `backend/mcp_server/README.md`, "Remote access"). To enable it on Render, set
`MCP_PUBLIC_URL`, `MCP_OAUTH_CLIENT_ID`, `MCP_OAUTH_CLIENT_SECRET` and `MCP_OAUTH_SIGNING_KEY`, then
add a custom connector in claude.ai / Claude Desktop with the URL `<MCP_PUBLIC_URL>/mcp` and the
client id and secret under advanced settings. The sign-in page and discovery documents live at the
root of the same host. When the connection works, delete `MCP_REMOTE_TOKEN` (the legacy `x-token`
fallback). The free Render instance sleeps: the first connection after a pause is slow.
