# MDOS Community

**[简体中文](README.zh-CN.md)** · [Contributing](CONTRIBUTING.md) · [Issues](https://github.com/centurynewusainc-stack/MDOS-Community/issues) · [Third-party notices](THIRD_PARTY_NOTICES.md)

MDOS is an experimental AI work assistant for small teams. It connects a recommendation to the documents behind it, the person who made a decision, and what happened next. This repository contains the **web workspace and Python API**. Most of the application UI is in Simplified Chinese.

Imagine a supplier revises a delivery date. Upload both versions of the note, open the passage that changed, and decide which date to use. Review a proposed follow-up before making it a task. When the order arrives, return to the decision and record the outcome. That chain of evidence is the part of MDOS we want to improve with contributors.

## What you can explore

| Area | In this edition | Limits |
| --- | --- | --- |
| Knowledge | Upload, parse, read, search and annotate documents. Follow evidence references and document revisions. | Indexing uses Qdrant. Extraction quality varies with file format and layout. |
| Work assistant | Review a daily briefing, inspect supporting material, manage suggested actions and create task drafts. | Generative features require an available model. Automatic preparation and reminders are off in the example configuration. |
| Memory and decisions | Review proposed facts, compare evidence, record assumptions and revisit outcomes. | Suggestions need human review. We have no published accuracy benchmark. |
| Collaboration | Workspaces, member roles, projects, tasks, comments and workflow history. | Local development scope. There is no included hosted service or billing infrastructure. |
| Integrations | Interfaces for model providers, authorized sources and continuous inputs. | Mail, calendar and native desktop capabilities are experimental or gated. No native app, macOS bridge, deployment scripts or populated database are included. |

When the schema is current, the API can resume unfinished ingestion and run its cloud-source scheduler. Keep it on an isolated database with no real connectors. The legacy CalDAV code needs an extra dependency that is outside the standard installation.

New workspaces start with model execution disabled. The code separates local model use, cloud mode and content permissions. Local hash-based indexing can work without a provider key. It has different retrieval characteristics from a learned embedding model. A cloud configuration may transmit selected content to a provider. Start with fictional material and keep any provider credentials outside Git.

## Run the checks first

Use Python 3.11 and Node.js 22.23 with npm 10. The following commands assume a POSIX shell in a clean checkout. Package installation needs the respective package registries. Once installed, these tests require no PostgreSQL, Redis, Qdrant or model account.

```sh
git clone https://github.com/centurynewusainc-stack/MDOS-Community.git
cd MDOS-Community
cd backend
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run_tests.py
cd ../mainos
npm ci
npm run check
npm test
npm run build:dev
```

The backend runner uses a temporary working directory, synthetic fixtures and disposable SQLite data. It blocks socket connections, verifies the migration graph and generates the OpenAPI schema. Frontend tests cover logic, API contracts and rendered components. These checks do not exercise a live PostgreSQL migration, native apps or provider integrations.

## Try the web workspace locally

1. Provide a **new, empty PostgreSQL database** named `mdos_community` for development, plus dedicated local Redis and Qdrant instances. The example uses ports 5432, 6379 and 6333. Use a database role that owns only this development database. Keep the services and the app on loopback.
2. From the repository root, create the local configuration. This command refuses to overwrite an existing file. It writes two random keys directly into `backend/.env`. Keep the encryption key stable if you retain any saved settings.

```sh
cd backend
(
  umask 077
  .venv/bin/python - <<'PY'
from pathlib import Path
from secrets import token_urlsafe
with Path(".env").open("x", encoding="utf-8") as out:
    out.write(Path(".env.example").read_text(encoding="utf-8"))
    for name in ("SECRET_KEY", "SETTINGS_ENCRYPTION_KEY"):
        out.write(f"{name}={token_urlsafe(48)}\n")
PY
)
```

3. Edit the ignored `backend/.env` for your local PostgreSQL role and authentication method. **Check the target before migrating.** Alembic writes to the effective `DATABASE_URL`. Exported settings override the file, including database, Redis and Qdrant URLs, signing keys and provider credentials. The following commands discard inherited settings and restrict the initial migration to the local example database. Run them from `backend/`.

```sh
env -i HOME="$HOME" PATH="$PATH" .venv/bin/python - <<'PY'
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from app.config import settings
url = make_url(settings.DATABASE_URL)
if (url.drivername, url.host, url.port, url.database) != ("postgresql+asyncpg", "127.0.0.1", 5432, "mdos_community") or url.query:
    raise SystemExit("Expected the isolated local mdos_community database")
command.upgrade(Config("alembic.ini"), "head")
PY
env -i HOME="$HOME" PATH="$PATH" .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

4. In another terminal, from the repository root, run the frontend. Vite forwards `/api` to the local API.

```sh
cd mainos
env -i HOME="$HOME" PATH="$PATH" npm run dev
```

5. Check [liveness](http://127.0.0.1:8000/health/live) and [dependency readiness](http://127.0.0.1:8000/health/ready). Use [the local API console](http://127.0.0.1:8000/docs) to call `POST /api/v1/auth/register` once with a test email, a unique password, a full name and an optional workspace name. Keep the returned token private. Sign in at [the web workspace](http://127.0.0.1:8080/login/) with the same email and password. The login page also supports invitations.

Start with two synthetic text files about the same decision. Search for a detail, inspect its source, and record an assumption. Model-dependent steps can stay disabled. Never expose this development setup to the public internet.

## Where to contribute

- [Document processing](backend/app/services/document_processor.py) and [retrieval](backend/app/services/rag_service.py) need small reproducible cases for duplicate, revised and conflicting evidence.
- [The work assistant](backend/app/services/work_secretary_service.py) and [the UI](mainos/src/components) need better explanations for stale suggestions, inaccessible documents and unavailable models.
- [The API](backend/app/api/v1) and [migrations](backend/migrations) need disposable PostgreSQL integration tests. English localization and keyboard navigation are also welcome.

See the [bilingual contribution guide](CONTRIBUTING.md) for a first task and [security notes](SECURITY.md) before sharing reports.

## Credits and license

Thank you to the maintainers of FastAPI, SQLAlchemy, Alembic, MarkItDown, Qdrant, React, TanStack, Tiptap, Tailwind CSS, shadcn/ui, Radix, Lucide, Vite, the Lovable build tooling, Unicode CLDR, and the other libraries listed in [third-party notices](THIRD_PARTY_NOTICES.md).

Original MDOS contributions are available under the [MIT License](LICENSE). Embedded components and data retain their [upstream terms](LICENSES).
