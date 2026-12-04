# Versionierung und Quellcode-Releases

[English](RELEASING.md) · **Deutsch**

Betreiberreferenz für GitHub-Quellcode-Releases. Container-Images stehen in
der [GHCR-Referenz](GHCR.de.md).

`selfservice/VERSION` ist die maßgebliche Anwendungsversion. Python-Metadaten,
`python -m selfservice.version` und die Fußzeile lesen sie aus dem Paket.
Im laufenden Betrieb braucht die Bridge dafür weder Git noch eine
Umgebungsvariable. Release Please übernimmt die Version ins OCI-Label.
`tests/test_version.py` prüft, dass beide Werte übereinstimmen. Das Manifest
hält den Stand der Release-Automatisierung fest.
Ändere die Fußzeile nicht separat. Veröffentlichte Quellcode-Versionen
und Vorabstatus stehen unter [GitHub Releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases).
Die aktuelle Richtlinie erstellt Betas für Praxistests.

## Geprüfte Release-PRs und automatische Veröffentlichung

Release-please-action v4.4.1 ist auf Commit
`5c625bfb5d1ff62eadeeb3772007f7f66fdcf071` festgelegt und enthält Release
Please **17.3.0**. CI testet dieselbe Bibliothek. Erhalte Vorabstrategie,
`prerelease: true`, `prerelease-type: beta`, Pre-Major-Verhalten und Tags
mit `v` ohne Komponentenpräfix. Fixes, Features und inkompatible Änderungen
schreiten auf der 0.2.0-Betalinie voran. Stabilisierung braucht eine separat
geprüfte Richtlinienänderung. Alte Bootstrap-/Release-as-Overrides bleiben aus.

1. Normale Entwicklungs-PRs werden nach Prüfung und erforderlicher CI mit
   Conventional-Commit-Titeln zusammengeführt. **Prepare reviewed releases**
   auf main erstellt oder aktualisiert den Release-PR. Ein offener PR
   veröffentlicht noch nichts.
2. Die Automation fordert CI für den exakten aktuellen Release-Head an.
   Prüfe Versionsänderungen und Release-Notizen. Warte auf das native
   **validate** für den aktuellen Head sowie erforderliche Merge-Commit-Checks.
   Wenn main weiterläuft, lass Release Please den PR aktualisieren und prüfe
   die neue Revision. Halte Schutzregeln und erneute Reviews ein.
3. Der normale Merge des geprüften Release-PRs genehmigt die Veröffentlichung
   von Quelle und Tag. Der nächste main-Lauf nutzt Release Please, um das
   Beta-Prerelease und den Tag zu erzeugen. Es braucht keine separate
   Variablenfreigabe. `RELEASE_PUBLISH_ENABLED` wird nicht mehr gelesen.
4. Prüfe Release, Tag und Lauf. Release Please verwaltet Statuslabels und
   kann idempotent erneut laufen. Lasse Labels erhalten, verschiebe keine
   Tags und dupliziere keine Releases. Der manuelle Release-Workflow auf
   main ist zur Wiederaufnahme verfügbar und hat dasselbe Veröffentlichungsverhalten.

VERSION, OCI-Label, Manifest und Änderungsprotokoll werden gemeinsam geändert.

Wenn Release Please aus den bereits gemergten Änderungen keine Release Notes
erstellt, bereite einen regulären Pull Request vor. Formuliere die Release Notes
als Conventional-Commit-Betreffzeilen und ergänze `Release-As: <version>` als
Footer. Übernimm den Footer in den Squash-Commit, damit Release Please nach dem
geprüften Merge den Release-PR für diese Version vorbereiten kann.
Der aktuelle Release-PR und sein Head stehen unter
[offenen Pull Requests](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/pulls).

## Separat genehmigte Image-Veröffentlichung

Die manuelle [GHCR-Prozedur](GHCR.de.md) beschreibt private Tests, private
Release-Images, separat genehmigte öffentliche Images und Wiederaufnahme.
Ein Quellcode-Release gibt keine Image-Veröffentlichung frei.

## Erster Release im neuen Repository

Beim geprüften Erstimport stehen VERSION und das OCI-Label auf
`0.2.0-beta.1`. Das Manifest `0.0.0` kennzeichnet einen Stand ohne Release.
Der erste Commit auf `main` verwendet diese Nachricht.

```text
fix: align release metadata for the clean repository

Release-As: 0.2.0-beta.1
```

Das Footer-Feld gilt für den Erstimport. Die erste Release-Please-PR setzt
Manifest und Changelog. Nach der geprüften Veröffentlichung folgt bei der
nächsten geeigneten Änderung `beta.2`. Es sind keine Bootstrap-SHAs und keine
dauerhaften Versions-Overrides erforderlich. Vor dem Merge die Prüfschritte
in `tests/release_check.cjs`, den exakten PR-Head und alle Versionsdateien
verifizieren. Die [private Paketinitialisierung](GHCR.de.md#paket-privat-initialisieren)
erfolgt separat.

<a name="required-ci-for-github_token-release-prs-no-extra-token"></a>

## Pflicht-CI für Release-PRs aus GITHUB_TOKEN

`GITHUB_TOKEN` unterdrückt gewöhnliche Folgeereignisse, erlaubt aber
`workflow_dispatch`. Nach dem Release-Job löst `validate-release-pr`
mit Actions-Schreibrecht und Contents-/PR-Leserecht **Validate development
foundation** auf dem Release-Branch aus. Eingaben sind PR-Nummer und voller
Head-SHA. Nur der Release-Job hat Contents-/PR-Schreibrecht.

Der Dispatcher checkt nur den unveränderlichen main-Commit ohne gespeicherte
Git-Anmeldedaten aus und führt keinen Code des Release-Branches aus. Er
akzeptiert genau einen offenen Bot-PR zum erwarteten Branch mit demselben
Repository, Basis main und `autorelease: pending`. Workflow und Guard
müssen mit geprüftem main übereinstimmen. Direkt vor dem Dispatch prüft
er main und PR-Head erneut. Unbekannte Identitäten, Forks, veraltete
Läufe und zwischenzeitliche Änderungen scheitern sichtbar in Actions.

Aktive oder erfolgreiche Dispatch-Läufe für denselben Head werden
wiederverwendet. Fehlgeschlagene oder abgebrochene Läufe können erneut starten.
PR-Checks können zum Test-Merge-Commit gehören. Nur der Dispatch auf dem
Release-Branch meldet seinen nativen Check für den Head. Die automatische
Auslösung läuft serialisiert. CI verwendet den Dispatch-SHA mit Leserechten
und bestätigt Identität und Head vor und nach Tests. Testcode bekommt
keine Repository-Geheimnisse. Die Verfahren benötigen keinen PAT,
externen Reporter, Auto-Merge oder `pull_request_target`. Vertraue
Personen mit Workflow-Schreibrecht. Änderungen externer Mitwirkender
gelangen nur geprüft über main in den Release-Branch.

## Manueller Ersatz bei fehlgeschlagener Auslösung

Stelle zuerst sicher, dass der Release-Branch die aktuelle geprüfte
main-CI-Richtlinie enthält. Eine lokale GitHub-CLI-Sitzung mit
Repository-Schreibrecht kann die Prüfung starten. Ersetze PR-Nummer und
Lauf-ID durch die tatsächlichen Werte.

```sh
repo=MrHydesEvilBrother/tandoor-bring-sync
release_pr=REPLACE_WITH_RELEASE_PR_NUMBER
release_branch=$(gh pr view "$release_pr" --repo "$repo" --json headRefName --jq .headRefName)
release_sha=$(gh pr view "$release_pr" --repo "$repo" --json headRefOid --jq .headRefOid)
gh workflow run ci.yaml --repo "$repo" --ref "$release_branch" \
  -f release_pr="$release_pr" -f expected_sha="$release_sha"
gh run list --repo "$repo" --workflow ci.yaml --branch "$release_branch" --event workflow_dispatch
# Setze die Lauf-ID aus der Liste ein und prüfe headSha gegen release_sha.
gh run view RUN_ID --repo "$repo" --json event,headBranch,headSha,status,conclusion
# Prüfe, dass aktueller Head und Pflichtprüfungen noch zu release_sha passen.
gh pr view "$release_pr" --repo "$repo" --json headRefOid,statusCheckRollup
```

In Actions geht auch **Validate development foundation → Run workflow**.
Wähle den Release-PR-Branch und nutze PR-Nummer und aktuellen 40-stelligen
Head-SHA. Starte den Lauf auf dem Release-Branch. Ein anderes Checkout
auf main würde den Check am falschen `GITHUB_SHA` melden.
Die Guards prüfen SHA, offenen PR, Repository, Basis, Release-Branch,
Pending-Label und aktuellen PR-Head vor und nach den Tests. Jeder neue
Head braucht seine eigene Prüfung und Freigabe.

Der native Actions-Check heißt **validate**. Er umfasst Python-, Release-,
Compose-, Docker- und Chromium-Tests. Erhalte Check-Name, Quelle und
Branch-Schutz. Falls main vorrückt, aktualisiere den PR und prüfe seinen
neuen SHA. Erforderliche Prüfungen des Test-Merge-Commits müssen ebenfalls
grün sein. Prüfe und genehmige dieselbe Revision. Erlaube Actions und
automatisch angelegte PRs. Erhalte unabhängige Reviews und verwirf alte
Freigaben nach Änderungen, falls konfiguriert. Der separate
GHCR-Publikationsjob allein benötigt Paketschreibrecht.

GitHub-Referenzen:
[Token-Ereignisse](https://docs.github.com/en/actions/how-tos/writing-workflows/choosing-when-your-workflow-runs/triggering-a-workflow#triggering-a-workflow-from-a-workflow) ·
[Dispatch-Ref/SHA](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch) ·
[Erforderliche Prüfungen](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches#require-status-checks-before-merging)

## Bestehender privater Portainer-Git-Stack

Ältere Git-basierte Portainer-Stacks sollen auf die eigenständige
`compose-traefik.yaml` mit einem verfügbaren, freigegebenen Image umgestellt
werden. Die bisherige Portainer-Basisdatei und ihre Ergänzungen werden nicht
mehr gepflegt. Behalte den alten geprüften Git-Stand und das Image, bis
Umstellung und Rollback geprüft sind.
Siehe [Umstellung, Sicherung und Rollback](MAINTENANCE.de.md#bestehende-installation-auf-das-vorgebaute-image-umstellen).
Lege keinen zweiten Stack an und entferne das Volume nicht.

## Hinweise zur Speicherkompatibilität

Halte in den Release-Hinweisen fest, dass Formate vor der privaten Beta.7 ein leeres Volume erfordern und Speicherformat 5 offline auf Format 6 übernommen werden muss. Bei kompatiblen Updates innerhalb desselben Formats bleibt das Volume nach der Sicherung erhalten. [Wartung](MAINTENANCE.de.md) · [Verteilung und Lizenzgrenzen](GHCR.de.md#verteilung-und-lizenzgrenzen).
