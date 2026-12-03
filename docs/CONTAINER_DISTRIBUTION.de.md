# Container-Quellen und Lizenzhinweise

[English](CONTAINER_DISTRIBUTION.md)

Bei einer öffentlichen Compose-Installation kannst du das Image ohne
Anmeldung aus GHCR laden. Der Versions-Tag `v0.2.0-beta.1` verweist auf das
fertige Image mit den Lizenzhinweisen. Die Git-Referenz und die geprüften
Laufzeit-Layer bleiben erhalten. Für beide Architekturen enthält derselbe
zusätzliche Layer die Hinweise unter
`/usr/share/doc/tandoor-bring-sync-container/`. Siehe auch
[Einführung von `latest`](GHCR.de.md#den-öffentlichen-tag-latest-einführen).

## Artefakte mit PowerShell herunterladen

Der [Build-only-Workflow](../.github/workflows/container-distribution.yaml)
verarbeitet die beiden ursprünglichen Artefakte aus Actions-Run `46919101598`.
Er schreibt weder nach GHCR noch in Releases. Die folgenden Befehle setzen
eine bei GitHub angemeldete CLI voraus. Auf dem Windows-Rechner sind Docker
und WSL entbehrlich.

```powershell
$Repo = 'MrHydesEvilBrother/tandoor-bring-sync'
$Branch = 'docs/beta1-container-distribution'
$Head = gh pr view 2 --repo $Repo --json headRefOid --jq '.headRefOid'
$Run = gh run list --repo $Repo --branch $Branch --event pull_request --limit 30 --json databaseId,workflowName,headSha |
    ConvertFrom-Json | Where-Object { $_.workflowName -eq 'Prepare container distribution' -and $_.headSha -eq $Head } |
    Select-Object -First 1 -ExpandProperty databaseId
if (-not $Run) { throw 'Der Build-only-Run für den aktuellen PR-Commit fehlt.' }
gh run watch $Run --repo $Repo --exit-status
if ($LASTEXITCODE -ne 0) { throw 'Die Vorbereitung ist fehlgeschlagen.' }
gh run download $Run --repo $Repo --name release-oci --name release-sources --dir beta1-distribution
if ($LASTEXITCODE -ne 0) { throw 'Der Artefakt-Download ist fehlgeschlagen.' }
$Receipt = Get-Content .\beta1-distribution\release-oci\container-distribution.json -Raw | ConvertFrom-Json
$Hash = (Get-FileHash .\beta1-distribution\release-oci\image.tar -Algorithm SHA256).Hash.ToLowerInvariant()
if ($Hash -ne $Receipt.final.archive_sha256) { throw 'OCI-Prüfsumme stimmt nicht.' }
foreach ($Asset in $Receipt.source_assets) {
    $Path = Join-Path .\beta1-distribution\release-sources $Asset.name
    $Digest = 'sha256:' + (Get-FileHash $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($Digest -ne $Asset.sha256) { throw "Prüfsumme stimmt nicht für $($Asset.name)." }
}
$Receipt.final.index
```

Der Run lässt sich auch im Actions-Tab von PR #2 öffnen. Nach Aufnahme des
Workflows in den Standardbranch kann der Owner den Build-only-Workflow
manuell ausführen. Die ursprünglichen Actions-Artefakte müssen dafür
weiterhin verfügbar sein. OCI und Quellen aus einem erfolgreichen Run
dauerhaft sichern. Die geprüfte Zuordnung steht im
[Digest-Protokoll](container-beta.1-digests.json).

## Lokaler Ersatzweg mit PowerShell

Benötigt werden Git, GitHub CLI, Python ab 3.11 und `curl.exe`. In PowerShell
`git archive --output` verwenden, damit die TAR-Datei binär geschrieben wird.

```powershell
$Repo = 'MrHydesEvilBrother/tandoor-bring-sync'
$Sha = 'f6445d7c0d4d5ab930f7426f0680c2a86571118d'
gh auth setup-git
gh repo clone $Repo tbs -- --branch docs/beta1-container-distribution --config core.autocrlf=false
Set-Location tbs
gh run download 46919101598 --repo $Repo --name image-amd64 --name image-arm64 --dir inputs
git archive --format=tar --output=inputs/application.tar $Sha
py -3.12 scripts/prepare_container_distribution.py `
  --amd64 inputs/image-amd64/image.tar --arm64 inputs/image-arm64/image.tar `
  --app-source inputs/application.tar --release-lock docs/container-sources-beta.1.json `
  --output distribution
```

Dieser Weg benötigt mehrere GB freien Speicher und HTTPS-Zugriff auf Debian
Snapshot, PyPI, crates.io und die Quellen aus der Release-Datei. Ein kurzer
lokaler Checkout-Pfad lässt Platz für die Namen der Upstream-Lizenzdateien.
`distribution/oci/container-distribution.json` enthält die Prüfsummen für
diesen Lauf.

## Freigabe und künftige Releases

Zur späteren Freigabe alle Quell-TARs, ihre Checksummen und das
Digest-Protokoll an den vorhandenen GitHub Release hängen. Das Quellangebot
beim Binärdownload und auf der GHCR-Paketseite verlinken. Die Links im neuen
OCI-Layer führen zum passenden Release. Vor der ersten autorisierten
Publikation unter `v0.2.0-beta.1` den freien Ziel-Tag und den vorgesehenen
Paketdatensatz nach dem [GHCR-Verfahren](GHCR.de.md) prüfen. Das vorbereitete
`image.tar` ist das einzige dafür vorgesehene Image.

Der bestehende Release-Workflow bereitet künftig Quellen und Notice-Layer
nach den nativen Tests automatisch vor. Unveränderte Python- und native
Komponenten verwenden ihre geprüften Pins. Debian-Quellen kommen direkt aus
den echten Layer-Inventaren. Bei neuen nativen Komponenten oder abweichenden
Prüfsummen zeigt der [Inventar-Modus](CONTAINER_DISTRIBUTION.md#later-releases)
die zu aktualisierenden Angaben. Vor einer öffentlichen Registry-Anmeldung
gleicht der Workflow die GitHub-Release-Assets mit dem Quellprotokoll ab.
