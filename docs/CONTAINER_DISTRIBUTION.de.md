# Container-Quellen und Lizenzhinweise

[English](CONTAINER_DISTRIBUTION.md)

Die Anwendung steht unter MIT. Debian, CPython und die Wheels behalten ihre
jeweiligen Lizenzen. Das gilt auch für Inhalte in unteren OCI-Layern. Das
Quellpaket für beta.1 gilt für beide auditierten Manifeste aus der
[Release-Datei](container-sources-beta.1.json). Diese Dokumentation ändert weder
den Quell-Commit noch die ursprünglichen Image-Digests.

## Download und Prüfung

Die Dateien `*-container-sources-*.tar` und die zugehörige
`*-container-sources.SHA256SUMS` gehören in den [GitHub Release für beta.1](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases/tag/v0.2.0-beta.1) neben die
Anleitung zum Binärdownload. Den Release auf der GHCR-Paketseite unmittelbar
beim Digest verlinken. Die Quellen müssen ohne Registry-Konto oder zusätzliche
Kosten erreichbar bleiben, solange das Projekt die passenden Binärdateien
anbietet. Alle Teile sind einzeln entpackbare Tar-Archive.

```sh
sha256sum -c tandoor-bring-sync-0.2.0-beta.1-container-sources.SHA256SUMS
mkdir container-sources
for part in tandoor-bring-sync-0.2.0-beta.1-container-sources-*.tar; do
  tar -xf "$part" -C container-sources
done
(cd container-sources && sha256sum -c SHA256SUMS)
```

`SOURCE-MANIFEST.json` ordnet den Images und Layern die Originalquellen mit
SHA-256-Prüfsummen zu. `sources/debian/` enthält die `.dsc`-Dateien, Archive,
Patches und Buildregeln. CPython, das passende Buildrezept des Python-Images und
native Quellen liegen in `sources/native/`. Quellcode und Dockerfile der
Anwendung liegen in `sources/application.tar`. Die Python-Sdists erfassen auch
die in unteren Layern verbliebenen Pakete. Rust-Archive werden gegen die
passenden Cargo-Lockdateien geprüft. Die Quellen der Rust-Standardbibliotheken
entsprechen den in den Wheels eingebetteten Compiler-Revisionen. Lizenztexte und Copyright-Hinweise liegen
in `notices/`.

Das Paket enthält die GPL- und LGPL-Quellen der ausgelieferten Paketversionen.
Quellen, Builddateien und Hinweise ermöglichen auch den Austausch und Neubau
von LGPL-Komponenten einschließlich statischer Bestandteile. Die MPL-Quellen
umfassen orjson, certifi und die betroffenen Debian-CA-Zertifikatsdateien.
Bei Weitergabe gelten die Lizenzen der jeweiligen Komponenten.

## Quellpaket für beta.1 erzeugen

Die [englische Befehlsfolge](CONTAINER_DISTRIBUTION.md#generate-for-beta1) lädt
die beiden Original-Artefakte aus Actions-Run `46919101598`, archiviert den
Release-Commit und startet den Generator. Benötigt werden Git, Python ab 3.11,
curl, einige GB freier Speicher sowie HTTPS-Zugriff auf Debian Snapshot, PyPI,
crates.io und die Quellen in der Release-Datei. Falls der GitHub-CLI-Zugang
fehlt, die beiden Artefakte in der GitHub-Oberfläche herunterladen und ihre
ZIP-Pfade direkt angeben. Der Generator prüft die OCI-Digests und begrenzt
Release-Assets auf jeweils 1,8 Milliarden Bytes. GitHub erlaubt pro Asset
weniger als 2 GiB. Nach Freigabe kann der Owner die geprüften Archive und Checksums
als Assets zum vorhandenen Release hinzufügen.

## Künftige Releases

1. Getestete native OCI-Artefakte, Anwendungssourcen und den Multiarch-Digest
   sichern. Eine Kopie der Release-Datei auf Version, Commit und Digests
   aktualisieren.
2. Der Generator liest die Debian-Paketdaten jedes Layers einschließlich
   `Built-Using` und `Static-Built-Using`, prüft `.dsc`-Checksummen und lädt
   gemeinsame Quellen nur einmal. Geänderte Python-Bootstrap-Pakete, native
   Wheel-Binärdateien und SBOMs sowie ergänzende native Pins gezielt prüfen
   und in der Datei aktualisieren. Derselbe Befehl erzeugt mit
   `--inventory-only` in einem leeren Ausgabeverzeichnis die beobachteten
   Versions- und Prüfsummenfelder für den Abgleich. Bei einer Abweichung bricht der Generator ab.
3. Den Generator mit der neuen Release-Datei ausführen und die Checksums
   prüfen. Die erzeugten Dateien mit den zugehörigen Images bereitstellen.

## Notices bei der Image-Weitergabe

Das Original enthält bereits Projekt-, Wheel- und Debian-Lizenztexte. Der
ergänzende Satz enthält unter anderem den Copyright- und Lizenzhinweis für
das einkompilierte yyjson sowie Hinweise für statisches libffi, OpenSSL,
Rust-Crates und pip-Vendor-Code. Bei einem eigenständigen öffentlichen
Registry-Pull muss dieser Satz mit dem Image weitergegeben werden. Dafür
genügt eine zusätzliche OCI-Schicht mit den Notices und beiden Dokumenten.
Das [Dockerfile für diese Schicht](container-notices.Dockerfile) nimmt den
auditierten Multiarch-Digest als unveränderliche Basis. Die [Befehle für den lokalen OCI-Build](CONTAINER_DISTRIBUTION.md#convey-the-notices-with-the-image)
erzeugen den Build-Kontext aus dem geprüften Quellpaket. An den Originalen und dem
beta.1-Tag wird nichts ersetzt. Kandidat und Original erhalten getrennte
Image-Referenzen mit dokumentierten Digests.

Die Original-OCI-Archive können gemeinsam mit den Lizenzhinweisen in einem
Download bereitgestellt werden. Das entsprechende Quellpaket gehört direkt
neben diesen Download. Damit bleiben auch die originalen Image-Digests
erhalten.
