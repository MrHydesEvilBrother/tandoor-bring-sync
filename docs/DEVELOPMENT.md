# Development conventions

**English** · [Deutsch](DEVELOPMENT.de.md)

Use English for source, identifiers, comments, logs, internal exceptions, tests, commits and PRs. Maintain English and German documentation and UI resources together. The packaged version comes from `selfservice/VERSION`. Avoid schema changes and synchronization rewrites without a migration/review plan.

## Local validation

Run from a reviewed checkout with Python 3.12. This suite uses synthetic credentials and mocked services.

```sh
python -m venv .venv
.venv/bin/pip install --only-binary=:all: --require-hashes -r requirements.lock
.venv/bin/python -m compileall -q bridge selfservice scripts tests
.venv/bin/python -m unittest discover -s tests -v
```

Tests use local aiohttp servers and mocked services. Use synthetic data and
credentials. Container health checks establish process availability.

## Optional source builds

For development, use a reviewed checkout, Docker with BuildKit, and access to
Docker Hub, Debian Snapshot and PyPI. Copy `.env.example` to `.env` for a new installation and
set the Tandoor URL and proxy settings. A local build does not use `IMAGE_TAG`.

```sh
cp .env.example .env
# Set the runtime values in .env before continuing.
docker compose -f compose-build.yaml config --quiet
docker compose -f compose-build.yaml up -d --build
```

The local image is tagged `tandoor-bring-sync:local`; see the packaged version
for the application version. The backend binds to host loopback. Configure
a [reverse proxy](REVERSE_PROXY.md) as needed. For normal Traefik or Portainer
installations, use the [prebuilt image](INSTALL.md). To migrate an older stack
without losing its data, follow [maintenance](MAINTENANCE.md).

## Localization

`selfservice/locales/en.json` is the fallback catalog; `de.json` has matching semantic keys and named format placeholders. `selfservice/i18n.py` loads resources relative to the package, including in the image. UI code resolves keys at the request boundary and escapes translated text and values before HTML insertion. Keep HTML structure out of catalogs. Do not translate internal errors or upstream/user-supplied item names. Never show an internal exception or stored error string verbatim to a user.

For a new UI message add a semantic key to both catalogs, reference it in the renderer or HTTP error boundary and test both languages. Named placeholders must match between catalogs. For a new language, add its catalog, add it to the selector/accepted manual preferences and extend negotiation, persistence and catalog tests. Manual preference is stored in `bring_sync_language` (Secure, HttpOnly, SameSite=Lax, one year, prefix-scoped). It is untrusted presentation state only. Language POSTs retain normal session/Origin/CSRF checks; changing language does not change identity, scope, encryption or sync state.

`Accept-Language` accepts valid weighted language ranges, ignores zero-quality/malformed ranges, resolves regional variants to base languages and falls back to English. Stable order breaks equal-quality ties. Migrated schema-1 profiles retain German notices verbatim as truthy conflict markers; the UI renders a central localized summary. Stored notices are not a translation API.

## Builds

The base image uses a multi-platform digest. The Dockerfile pins the selected
Debian 13 (Trixie) security backports to exact package versions and a dated,
Debian-signed security snapshot. The snapshot has a per-source exception to APT's
expiry check so the same signed archive can be used for future rebuilds.
CI and Docker install binary wheels from `requirements.lock` with enforced
SHA-256 hashes on Python 3.12. Keep the lock and `requirements.txt` pins in sync
and verify wheel hashes and native components on amd64 and arm64 when updating
pins or the base. pip and Python's bundled `ensurepip` bootstrap are removed
from the final runtime filesystem after installation. An HTTPS-inspecting
development proxy can supply a CA bundle via the BuildKit secret `proxy_ca` for
APT and pip. The mount is temporary. Runtime TLS uses the normal trust store.

## Wizard and presentation development

`selfservice/setup.py` holds encrypted short-lived drafts, list-discovery validation and read-only snapshot generation. `pages.py` provides localized presentation data; `views.py` uses stdlib `string.Template` with automatic HTML escaping. Templates are under `selfservice/templates/`; styles are under `selfservice/assets/`. Keep markup in templates, not backend string expressions. `${t_key}` placeholders resolve central catalogs. `Markup` is only for project-owned rendered fragments, never for arbitrary user/API strings. Forms and native details remain server-rendered. A dependency-free local ui.js progressively enhances language selection and field-help dismissal; CSP permits only same-origin scripts and forbids inline handlers. Every new field/help message must have matching English/German translations.

Drafts use an absolute monotonic deadline and one-use random revisions under per-user locks. A draft is never written to Vault or consumed by the worker. Do not add a shortcut that stores a profile before explicit preview confirmation. When adding a step, retain Origin/session/CSRF checks and invalidate downstream choices when upstream credentials change. Keep list-access and snapshot checks at activation. Connection document schema 2 retains those fields through the single-profile adapter; list labels remain optional metadata. The engine and deterministic item UUIDs are unchanged.

### Real-browser check (mocked APIs)

CI installs Playwright 1.62.1 as test-only tooling and uses the runner's existing Chrome. To run locally, make that Playwright package available to Node, start `python tests/browser_fixture.py` with the application dependencies, then run `CHROMIUM_PATH=/path/to/chromium node tests/browser_check.cjs` and `CHROMIUM_PATH=/path/to/chromium node tests/browser_ui_improvements.cjs`. Set `CAPTURE_SCREENSHOTS=1` to write synthetic screenshots under `work/screenshots/`. The fixture listens only on loopback port 8765 and simulates prefix-stripping proxy requests, Tandoor session identity and shopping services. It deliberately bypasses the production HTTPS-origin startup validation only inside the test process. Never deploy this fixture. Production authentication and HTTPS requirements are unchanged.

The browser check exercises real forms, secure manual-language cookies on loopback, both languages, list dropdowns, preview and activation, local CSS loading, dark theme, keyboard focus and 320/390/768/1440px layouts. It does not establish compatibility with a real Tandoor/Bring! account, production HTTPS proxy or a complete assistive-technology audit.

The browser fixture forwards security headers (including Referrer-Policy and duplicate Set-Cookie headers) through its simulated prefix-stripping proxy. Chromium must submit actual HTML forms: do not intercept requests or inject a valid Origin. The regression checks `same-origin` on documents/redirects, browser-generated Origin, English/German changes and reload persistence, and wizard entry. Negative checks retain rejection of missing/foreign/null Origin, missing/invalid CSRF, and absent/expired sessions. A test-only meta referrer policy reproduces a browser-generated null Origin. Loopback HTTP is a Chromium trustworthy-origin exception for Secure preference cookies; it does not validate production TLS/proxy configuration. Unit tests additionally cover every wizard step's guards. CI always runs the browser check on pull requests and main pushes, alongside the Compose configuration checks, Python tests and the hardened container smoke check.


## Production ownership and synchronization

Read the [storage and activation reference](CONNECTION_STORAGE.md), the
[ownership protocol](OWNERSHIP.md) and the [writer inventory](WRITER_COORDINATION.md)
before changing any writer. Keep SQLite transactions free of network awaits and
route remote writes through the production coordinator. Keep tests for stale
evidence, concurrency, process interruption, retained history and no blind retry.

## Bulk archive implementation

`Vault.resolve_mappings` checks the exact reviewed set against the original
catalog and uses the transaction-only `_resolve_mapping` helper for each item.
All saves share one immediate transaction. Interruption, exception or commit
failure rolls back the batch. Review tokens use encrypted session-bound setup
storage and expire at restart. Committed archives remain durable. The batch limit
is `mapping_review.MAX_BATCH`. [User procedure](USER_GUIDE.md#review-and-archive-mappings)

## Squash commits and beta progression

Use Conventional Commit squash subjects. Check the stored main subject
because Release Please reads it. See [release lifecycle and CI](RELEASING.md).

## Release lifecycle regression checks

Run the same pinned Release Please library as CI with Node 22. The tests
exercise the real parser, strategy, manifest, PR/tag/release construction,
and retry behavior using mocked GitHub transport. Dispatcher checks cover
bot/repository/ref identity, reviewed policy, exact SHA, races and active or
successful run deduplication. Image policy tests use synthetic metadata.

```sh
npm install --prefix .venv/release-check --no-audit --no-fund release-please@17.3.0
export NODE_PATH="$PWD/.venv/release-check/node_modules"
node tests/release_check.cjs
node tests/ci_dispatch_check.cjs
node tests/image_policy_check.cjs
```

## Explicit best-effort forward removal

[User procedure](USER_GUIDE.md#optional-automatic-tandoor--bring-removal) ·
[Evidence boundary](COMPATIBILITY.md#deletion-evidence-boundary) ·
[Encrypted state](CONNECTION_STORAGE.md#optional-forward-removal-state)

## Reviewed destination/account successors

[Activation and rollback boundaries](CONNECTION_STORAGE.md#future-destination-change-reviewed-successor-not-in-place-mutation) ·
[Retained graph](OWNERSHIP.md#reviewed-destinationaccount-replacement)

## Image packaging and tests

`docker-compose.yml` and `compose-traefik.yaml` are standalone pull-only
examples with required `IMAGE_TAG`. The optional `compose-build.yaml` is
for local source builds. CI renders all three examples and checks their runtime
configuration and hardening. `tests/compose_smoke.py` uses a disposable loopback
registry to verify the generic example with only Compose and `.env` present. It checks a real
pull, hardened startup, health, volume identity, restart and recreation.
Native amd64/arm64 builds run this check and `tests/docker_smoke.py`. Validation
CI also reports each tested OCI digest, package inventory, scanner and database
versions, and vulnerability findings in the native job logs. These runs use
runner-local OCI archives for testing and scanning. Only the manually authorized
GHCR workflow uploads the tested archives for its downstream publication job.

The build verifies the context exclusions for settings, data and secrets.
`image_bundle.py` verifies OCI digests/platform/source/version, then combines the
exact tested manifests. `publish_image.py` rejects incompatible immutable
tags, unknown reads and racing state. The manual workflow rechecks policy
after protected approval. [Publication and interrupted-run recovery](GHCR.md)

Use the reviewed commit timestamp for `SOURCE_DATE_EPOCH`; the workflow
normalizes timestamps and uses pinned frontend/base images. Never substitute
an untested rebuild. To update wheel hashes, download binary wheels for
Python 3.12 on both pinned Debian platforms and compute SHA-256 hashes.
Keep unchanged pins and run both native builds. Keep the
[distribution review](GHCR.md#distributionlicense-boundary) separate.
