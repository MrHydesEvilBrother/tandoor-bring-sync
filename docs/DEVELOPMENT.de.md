# Entwicklung und lokale Prüfungen

[English](DEVELOPMENT.md) · **Deutsch**

Verwende Englisch für Quellcode, Bezeichner, Kommentare, Logs, interne
Ausnahmen, Tests, Commits und PRs. Pflege Dokumentation und Oberfläche auf
Englisch und Deutsch. Die Paketversion steht in `selfservice/VERSION`.
Änderungen am Speicherformat oder an der Synchronisations-Engine brauchen einen Plan für Migration und Tests.

## Lokale Validierung

Führe die Befehle in einem geprüften Checkout mit Python 3.12 aus. Die
Tests verwenden synthetische Zugangsdaten und simulieren die Dienste mit
lokalen aiohttp-Servern. Der Healthcheck prüft, ob der Prozess im Container
erreichbar ist.

```sh
python -m venv .venv
.venv/bin/pip install --only-binary=:all: --require-hashes -r requirements.lock
.venv/bin/python -m compileall -q bridge selfservice scripts tests
.venv/bin/python -m unittest discover -s tests -v
```

<a name="optional-source-builds"></a>

## Optionale Quellcode-Builds

Für die Entwicklung brauchst du einen geprüften Checkout, Docker mit BuildKit
sowie Zugriff auf Docker Hub und PyPI. Kopiere bei einer Neuinstallation
`.env.example` nach `.env` und setze Tandoor-Adresse und Proxy-Einstellungen.
Der lokale Build verwendet kein `IMAGE_TAG`.

```sh
cp .env.example .env
# Setze die Laufzeitwerte in .env vor dem nächsten Befehl.
docker compose -f compose-build.yaml config --quiet
docker compose -f compose-build.yaml up -d --build
```

Das lokale Image erhält den Tag `tandoor-bring-sync:local`. Die
Anwendungsversion steht im Paket. Der Backend-Port ist an die Loopback-Adresse
des Hosts gebunden. Richte bei Bedarf einen [Reverse Proxy](REVERSE_PROXY.de.md)
ein. Für normale Traefik- oder Portainer-Installationen nutze das
[vorgebaute Image](INSTALL.de.md). Hinweise zur Umstellung älterer Stacks
ohne Datenverlust stehen in der [Wartungsanleitung](MAINTENANCE.de.md).

## Übersetzung der Oberfläche

`selfservice/locales/en.json` ist die Rückfallsprache. `de.json` nutzt
dieselben Schlüssel und benannten Platzhalter. `selfservice/i18n.py` lädt
Ressourcen aus dem Paket. Der Renderer löst Schlüssel pro Anfrage auf und
maskiert Text und Werte für HTML. Halte HTML aus den Katalogen, übersetze
keine internen Fehler oder von Nutzern oder Diensten gelieferte Artikelnamen und zeige keine rohen Ausnahmen oder
gespeicherten Fehlertexte an.

Ergänze neue Meldungen in beiden Katalogen mit passenden Platzhaltern und
prüfe beide Sprachen. Für eine weitere Sprache braucht es auch Auswahl,
akzeptierte manuelle Werte und Tests für Erkennung und Speicherung.
`bring_sync_language` ist Secure, HttpOnly, SameSite=Lax, ein Jahr gültig
und auf das Präfix begrenzt. Sprach-POSTs behalten Sitzung, Origin und CSRF.

`Accept-Language` nutzt gewichtete Bereiche, ignoriert ungültige und mit
Null bewertete Angaben, löst regionale Varianten auf und fällt auf Englisch
zurück. Bei Gleichstand gilt die Reihenfolge. Migrierte deutsche
Schema-1-Hinweise bleiben Konfliktmarker. Die Oberfläche verwendet ihre
zentral übersetzte Zusammenfassung.

## Builds

Das Basis-Image hat einen Multi-Plattform-Digest. Das Dockerfile verwendet
exakte Paketversionen aus einem datierten, von Debian signierten Snapshot für
die ausgewählten Sicherheitsbackports von Debian 13 (Trixie). Die Ausnahme von
der APT-Ablaufprüfung gilt nur für diese Quelle. So bleibt derselbe signierte
Paketstand für spätere Builds verfügbar. CI und Docker installieren binäre
Wheels aus `requirements.lock` mit verbindlicher SHA-256-Prüfung unter
Python 3.12. Halte den Lockfile und `requirements.txt` synchron und prüfe
Wheel-Hashes und native Komponenten bei Updates auf amd64 und arm64. Nach der
Installation entfernt der Build pip und das mit Python gelieferte `ensurepip`
aus dem Laufzeitdateisystem. Ein HTTPS-Entwicklungsproxy kann sein CA-Bundle
als temporäres BuildKit-Secret `proxy_ca` für APT und pip bereitstellen. Die
Laufzeit verwendet den normalen TLS-Vertrauensspeicher.

## Assistent und Darstellung

`selfservice/setup.py` verwaltet verschlüsselte Entwürfe, Listenprüfung und
Vorschau ohne Schreibzugriff auf die Listen. `pages.py` liefert Daten. `views.py` verwendet
`string.Template` mit HTML-Maskierung. Markup gehört in `selfservice/templates/`,
Stile und Skripte in `selfservice/assets/`. `${t_key}` nutzt zentrale
Kataloge. `Markup` ist für projekteigene Fragmente reserviert. Formulare
und Details bleiben serverseitig. Lokales `ui.js` ergänzt Sprachwahl und
Hilfeschließen. CSP erlaubt nur Skripte derselben Origin ohne Inline-Handler.
Neue Felder und Hilfen brauchen beide Sprachen.

Entwürfe verwenden eine absolute monotone Frist, einmalige Revisionen und
Nutzersperren. Sie gelangen weder in Vault noch in den Worker. Speichere
erst nach ausdrücklicher Vorschau-Bestätigung. Erhalte Sitzung, Origin, CSRF,
erneute Zugriffskontrolle und Momentaufnahmen. Verwirf Folgeauswahlen bei
geänderten Zugangsdaten. Optionale Listennamen bleiben Metadaten.

### Browserprüfung mit simulierten APIs

CI installiert Playwright 1.62.1 und nutzt Chrome. Lokal stelle das Paket
für Node bereit und starte mit installierten Anwendungsabhängigkeiten
`python tests/browser_fixture.py`. Führe mit `CHROMIUM_PATH=/path/to/chromium`
`node tests/browser_check.cjs` und `node tests/browser_ui_improvements.cjs`
aus. `CAPTURE_SCREENSHOTS=1` speichert synthetische Screenshots unter `work/screenshots/`. Die
Fixture läuft nur auf Loopback-Port 8765, simuliert einen Proxy mit
Präfixentfernung und setzt ausschließlich im Testprozess die HTTPS-Prüfung
beiseite. Setze sie nicht als Anwendung ein.

Chromium verwendet echte Formulare, beide Sprachen, Sprach-Cookie,
Listenauswahl, Vorschau, Aktivierung, CSS, dunkles Design, Tastaturfokus
und Breiten 320/390/768/1440. Teste Browser-Origin ohne injizierte Header.
Der Test-Proxy erhält `Referrer-Policy` und mehrere `Set-Cookie`-Header.
Fehlende, fremde und `null`-Origin sowie ungültige CSRF oder Sitzung
werden abgewiesen. Loopback-HTTP gilt in Chromium als vertrauenswürdig
für Secure-Cookies. Diese Prüfung deckt weder echten HTTPS-Proxy,
echte Konten noch ein vollständiges Barrierefreiheitsaudit ab.

## Produktiver Abgleich und Eigentum

Lies [Speicher und Aktivierung](CONNECTION_STORAGE.de.md),
[Eigentumsprotokoll](OWNERSHIP.de.md) und [Schreibinventar](WRITER_COORDINATION.de.md)
vor Änderungen an einem Schreiber. Halte SQLite-Transaktionen frei von
Netzwerkzugriffen. Nutze den produktiven Koordinator. Erhalte Tests für alte
Nachweise, Parallelität, Abbruch, Historie und Schutz vor Wiederholung.

## Archivierung in Gruppen

`Vault.resolve_mappings` prüft die genaue Gruppe gegen den ursprünglichen
Katalog und nutzt pro Eintrag den transaktionsgebundenen Helfer
`_resolve_mapping`. Eine sofortige Transaktion speichert alles. Abbruch,
Ausnahme und fehlgeschlagener Commit rollen alles zurück. Die verschlüsselte
Sitzungsprüfung verfällt beim Neustart. Archiv bleibt dauerhaft.
Die Gruppengrenze steht in `mapping_review.MAX_BATCH`.
[Benutzerablauf](USER_GUIDE.de.md#zuordnungen-prüfen-und-archivieren)

## Squash-Commits und Betas

Verwende Conventional-Commit-Titel beim Squash. Prüfe den gespeicherten
main-Commit, den Release Please liest. [Release-Ablauf und CI](RELEASING.de.md)

## Release-Regressionstests

Nutze Node 22 und dieselbe Release Please-Version wie CI. Die Tests prüfen
Parser, Strategie, Manifest, PR/Tag/Release und Wiederholung mit simuliertem
GitHub-Transport. Der Dispatcher-Test prüft Bot/Repository/Ref, geprüfte
Richtlinie, exakten SHA, Rennen und Vermeiden doppelter Läufe. Image-
Richtlinientests verwenden künstliche Metadaten.

```sh
npm install --prefix .venv/release-check --no-audit --no-fund release-please@17.3.0
export NODE_PATH="$PWD/.venv/release-check/node_modules"
node tests/release_check.cjs
node tests/ci_dispatch_check.cjs
node tests/image_policy_check.cjs
```

## Optionale Vorwärtsentfernung

[Benutzerablauf](USER_GUIDE.de.md#optionales-automatisches-entfernen-tandoor--bring) ·
[Nachweisgrenze](COMPATIBILITY.de.md#deletion-evidence-boundary) ·
[Verschlüsselter Zustand](CONNECTION_STORAGE.de.md#zustand-der-optionalen-entfernung)

## Geprüfte Nachfolgeverbindungen

[Aktivierung und Rollback](CONNECTION_STORAGE.de.md#geprüfter-ziel--oder-kontonachfolger) ·
[Erhaltene Beziehungen](OWNERSHIP.de.md#reviewed-destinationaccount-replacement)

## Image-Paketierung und Tests

`docker-compose.yml` und `compose-traefik.yaml` sind eigenständige
Konfigurationen zum Image-Abruf mit erforderlichem `IMAGE_TAG`.
`compose-build.yaml` dient lokalen Quellcode-Builds. CI prüft alle drei
Varianten auf gültige Konfiguration und Sicherheitsvorgaben.
`tests/compose_smoke.py` nutzt eine separate lokale Registry, lädt das Image
in der Standardvariante mit nur Compose und `.env` und prüft gehärteten
Start, Health, Volume, Neustart und Neuerstellung. Beide nativen Plattformen führen diese Prüfung und
`tests/docker_smoke.py` aus. Die Validierungs-CI protokolliert für beide
Architekturen die OCI-Digests, den Paketbestand, Scanner- und Datenbankversion
sowie die Schwachstellenbefunde. Tests und Scans nutzen lokale OCI-Archive auf
dem Runner. Nur der manuell genehmigte GHCR-Workflow lädt die getesteten Archive
für den nachgelagerten Veröffentlichungsjob hoch.

Der Build prüft Ausschluss von Einstellungen, Daten und Geheimnissen.
`image_bundle.py` prüft OCI-Digests, Plattform, Quelle und Version und
kombiniert die exakt getesteten Manifeste. `publish_image.py` lehnt andere
Digests unveränderlicher Tags, unbekannte Antworten und Rennen ab. Der
manuelle Workflow prüft die Richtlinie erneut nach Freigabe.
[Veröffentlichung und abgebrochene Läufe](GHCR.de.md)

`SOURCE_DATE_EPOCH` stammt vom geprüften Commit. Der Workflow normalisiert
Zeitstempel und nutzt feste Frontend-/Basis-Images. Verwende kein ungeprüft
neu gebautes Image. Für neue Wheel-Hashes lade binäre Python-3.12-Wheels für
beide festgelegten Debian-Plattformen, ermittle SHA-256 und erhalte unveränderte
Pins. Führe beide nativen Builds aus.
[Verteilungsprüfung](GHCR.de.md#verteilung-und-lizenzgrenzen)
