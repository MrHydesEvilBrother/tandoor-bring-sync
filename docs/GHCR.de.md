# GHCR-Images und Veröffentlichung

[English](GHCR.md) · **Deutsch**

Image: **`ghcr.io/mrhydesevilbrother/tandoor-bring-sync`**. GitHub-Quellcode-
Release und veröffentlichtes Image sind getrennte Artefakte.

<a name="tags-and-availability"></a>

## Tags und Verfügbarkeit

| Tag | Bedeutung |
| --- | --- |
| `latest` | Verweist auf das neueste ausdrücklich freigegebene und geprüfte öffentliche Image, einschließlich Betas. |
| `v<version>` | Unveränderlicher Versions-Tag, etwa das veröffentlichte `v0.2.0-beta.1`. Bei einer Wiederholung muss der OCI-Digest identisch sein. |
| `dev-<vollständiger main-SHA>` | Nur für private Tests. Solche Tags gehören in kein Paket, das öffentlich werden soll. |

Setze `IMAGE_TAG` in `.env` oder in den Stack-Variablen von Portainer. Verwende
`latest`, sobald der Tag verfügbar ist, oder lege dich für kontrollierte Updates
und Rollbacks auf eine feste Version fest. Sichere vor einem Update das
Datenvolume, lade das Image und stelle den Container erneut bereit. Öffentliche
Images kannst du ohne Anmeldung laden.
[Installation](INSTALL.de.md) · [Sicherung und Rollback](MAINTENANCE.de.md)

## Paket privat initialisieren

Für beta.1 das [geprüfte Auslieferungsarchiv](CONTAINER_DISTRIBUTION.de.md) verwenden.
Der erste Versions-Tag verweist auf dessen Index mit Lizenzhinweisen.

Der Owner genehmigt dieses einmalige Verfahren separat. Ausgangspunkt sind der
geprüfte erste Release-Please-Tag und die erfolgreiche Main-CI für genau dessen
SHA. Baue je ein natives Image für amd64 und arm64 mit OCI-Quelle, Revision und
Version. Nutze die Build-, Inhalts-, Smoke- und Scan-Schritte aus
[image-build.yaml](../.github/workflows/image-build.yaml). Führe die Container-
und Zweidateien-Tests mit isolierten Testdaten aus. Halte Manifest-Digests,
Scan-Ergebnisse und Herkunft fest. Bewahre die geprüften OCI-Archive privat auf
und bündele sie mit [`scripts/image_bundle.py`](../scripts/image_bundle.py).
Gleiche den gemeinsamen Index mit den geprüften nativen Manifesten ab.

Der Owner prüft den freien Paketnamen unabhängig und benötigt genehmigten
privaten Registry-Zugriff. Erst dann kopiert er den exakt geprüften OCI-Index
digesttreu und mit allen Plattformen unter dem festen Versionstag in das neue
private Paket. Frühere Images und Belege bleiben privat. Das neue Paket enthält
ausschließlich genehmigte Inhalte. Prüfe unmittelbar die private Sichtbarkeit,
Version, Plattform-Digests und Repository-Zuordnung.

## Zielidentität und Berechtigungen

Prüfe Zielrepository und Paket mit einem vom Owner autorisierten Lesezugang.
Bestätige IDs, Owner, Namen, Containertyp, Erstellungszeitpunkte, aktuelle
Sichtbarkeit und Repository-Zuordnung. Konfiguriere die Werte außerhalb des
Quellbaums.

| Einstellung | Geltungsbereich |
| --- | --- |
| `GHCR_TARGET_REPOSITORY_ID`, `GHCR_TARGET_PACKAGE_ID` | Actions-Variablen im Repository mit den verifizierten numerischen IDs. |
| `GHCR_APPROVED_IDENTITY` | Secret je freigegebenem geschütztem Environment. Wert sind die beiden verifizierten Dezimal-IDs als `repository-id:package-id`. |
| `GHCR_METADATA_READ_TOKEN` | Optionales Environment-Secret mit eng begrenztem Lesezugang, falls dem Workflow-Token die vollständige Zuordnung fehlt. Ausschließlich für Metadaten. |
| `GHCR_PRIVATE_TEST_ENABLED`, `GHCR_RELEASE_ENABLED`, `GHCR_PUBLIC_RELEASE_ENABLED` | Actions-Variablen im Repository. Nur konkret genehmigte Gates auf `true` setzen. Öffentliche Releases benötigen Release- und Public-Gate. |

Beschränke `ghcr-private-publication` und `ghcr-public-publication` auf den
geprüften `main`-Ref, Pflichtfreigaben und deaktivierten Admin-Bypass. Bleibt die
private Environment-Freigabe tarifbedingt unwirksam, bleibt die automatisierte
private Veröffentlichung gesperrt. Erteile Paketzugriff nur freigegebenen
Identitäten und Actions des neuen Repositorys.

Der Workflow prüft Dispatch, Repository, vorhandenes Paket und ausdrückliche
Bestätigung anhand der IDs und der erwarteten Sichtbarkeit. Die
Erstellungszeitpunkte schließen historische Objekte aus. Die lesende Vorprüfung
kann bauen, wenn der eingeschränkte Token die Repository-Zuordnung auslässt.
Vor der Registry-Anmeldung verlangt der geschützte Publish-Job jedoch ID und
vollen Namen des zugeordneten Repositorys aus der Packages-API und prüft
beides nach der Veröffentlichung erneut. Liefert der berechtigte Lesezugang diese
Felder nicht, bleibt die Veröffentlichung gesperrt.

## Image-Lauf genehmigen

Starte [images.yaml](../.github/workflows/images.yaml) auf dem aktuellen `main`.
Bestätige für jeden Lauf den vollständigen Quell-SHA und die verifizierte
Paket-ID. Für ein Release gib den vorhandenen Tag aus der geprüften und
gemergten Release-Please-PR und explizit `publish-private-release` oder
`publish-public-release` an. Repository und Paket müssen die genehmigte
Sichtbarkeit bereits besitzen. Ein privater Test verlangt
`publish-private-test` und erzeugt einen Tag mit dem vollständigen Commit-SHA.
Der geschützte Publish-Job prüft zuerst den unveränderlichen Versions-Tag.
Ist das öffentliche Image das neueste, setzt er `latest` auf denselben
OCI-Digest. Betas und stabile Releases folgen derselben Versionsreihenfolge.
Eine stabile Version steht über Betas mit derselben Versionsnummer. Nur ein
geschützter, ausdrücklich freigegebener öffentlicher Release-Lauf darf
`latest` aktualisieren.

Der Workflow ändert keine Sichtbarkeit. Vor der separat genehmigten
Sichtbarkeitsänderung alle Versionen einschließlich ungetaggter Manifeste prüfen.
Historische Versionen und private Testinhalte dürfen dabei nicht offenliegen.
Danach anonyme Manifest- und Image-Pulls mit leerem Registry-Anmeldespeicher
prüfen. Ein öffentliches GHCR-Paket lässt sich bei GitHub nicht wieder privat
schalten.

## Den öffentlichen Tag `latest` einführen

1. Lass in `.env.example` den veröffentlichten Tag `v0.2.0-beta.1` stehen, bis
   `latest` öffentlich verfügbar ist.
2. Sobald der geprüfte Workflow in `main` übernommen wurde, starte ihn auf dem
   aktuellen `main` mit `mode=release`, `visibility=public`,
   `authorization=publish-public-release`, der verifizierten Paket-ID und dem
   genauen Commit-SHA und Git-Tag des freigegebenen Releases. Für beta.1 gleiche
   den SHA, den öffentlichen Image-Digest und die zugehörigen Release-Dateien
   mit dem [Digest-Nachweis für beta.1](container-beta.1-digests.json) ab.
   Der Workflow verwendet das bereits geprüfte OCI-Bündel und lässt den
   Versions-Tag bestehen. Alternativ kannst du `latest` zusammen mit beta.2
   einführen, sobald das geprüfte Image und die passenden Quellen bereitstehen.
   In beiden Fällen ist die Freigabe im geschützten Environment erforderlich.
3. Prüfe ohne Registry-Anmeldung, ob `latest` und der Versions-Tag auf denselben
   geprüften Multi-Plattform-Digest zeigen. Teste einen öffentlichen Pull mit
   leerem Image-Cache. Setze anschließend `IMAGE_TAG=latest` in `.env.example`.

## Verteilung und Lizenzgrenzen

Die [Anleitung zu Container-Quellen und Lizenzhinweisen](CONTAINER_DISTRIBUTION.de.md)
beschreibt die passenden Release-Assets und die Weitergabe der Notices.

Vor der Verteilung die exakten amd64- und arm64-Digests, Image-Inhalte,
Schwachstellenscans und die Inventare der Abhängigkeiten und nativen
Komponenten prüfen. Anwendungslizenz und
[Drittanbieterhinweise](../THIRD_PARTY_NOTICES.de.md) erhalten und
Quellcodepflichten für tatsächlich ausgelieferte Komponenten klären. Für die
inoffizielle Bring!-Anbindung gelten die Nutzungsbedingungen des Dienstes.
Siehe [Kompatibilität und Testgrenzen](COMPATIBILITY.de.md).
