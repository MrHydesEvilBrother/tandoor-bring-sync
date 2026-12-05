# Container-Quellcode und Lizenzhinweise

[English](CONTAINER_DISTRIBUTION.md) · **Deutsch**

Suche anhand von Version und Digest deines Images das passende [GitHub-Release](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases). Falls du `latest` verwendet hast, findest du den Release-Link und die erwarteten Prüfsummen im Image unter `/usr/share/doc/tandoor-bring-sync-container/SOURCE-OFFER.txt`. Die Datei `container-distribution.json` im Release enthält die Image-Digests und Prüfsummen der Downloads.

1. Lade alle Teile `*-container-sources-*.tar` sowie die Datei `*-container-sources.SHA256SUMS` des Releases herunter. Die Dateien sind öffentlich und kostenlos zugänglich.
2. Prüfe im Download-Verzeichnis die SHA-256-Prüfsumme jedes Teils. Verwende unter Linux `sha256sum -c <datei-mit-prüfsummen>` mit dem tatsächlichen Dateinamen. In PowerShell vergleichst du für jedes Archiv die Ausgabe von `Get-FileHash -Algorithm SHA256` mit der angegebenen Prüfsumme.
3. Entpacke alle TAR-Dateien in dasselbe leere Verzeichnis. Prüfe die entpackten Dateien anhand der darin enthaltenen `SHA256SUMS`.

`SOURCE-MANIFEST.json` ordnet den amd64- und arm64-Images ihre Quellen zu. Das Archiv enthält die Bridge und ihr Dockerfile unter `sources/application.tar`, die Quellen der Abhängigkeiten und der Basiskomponenten sowie die Originalhinweise unter `notices/`. Beachte bei einer Weitergabe die geltenden Lizenzen, Urheberrechtshinweise und Quellcodepflichten. Die [Drittanbieterhinweise](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/blob/main/THIRD_PARTY_NOTICES.de.md) nennen die Urheber der Python-Pakete und die Ablageorte der Lizenztexte im Image.
