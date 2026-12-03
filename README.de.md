# Tandoor ↔ Bring! Sync

[English](README.md) · **Deutsch**

Diese selbst gehostete Bridge überträgt Einkaufslistenartikel von Tandoor
Recipes nach Bring!. Bei verknüpften Artikeln gleicht sie in beiden Apps ab,
welche Artikel du abgehakt hast. Melde dich wie gewohnt bei Tandoor an und
wähle die Listen aus, die du verbinden möchtest.

## Funktionen

- Überträgt offene Artikel aus Tandoor mit Namen, Mengen und Einheiten nach Bring!.
- Gleicht das Setzen und Entfernen von Haken bei verknüpften Artikeln in beide Richtungen ab.
- Unterstützt unabhängige Verbindungen mit verschlüsselten Zugangsdaten und einer Vorschau vor der Aktivierung.
- Lässt unverknüpfte Bring!-Artikel unverändert und hält betroffene Zuordnungen bei Konflikten zur Prüfung an.
- Kann den Abgleich pausierter oder archivierter Artikel nach geeigneten Änderungen in Tandoor oder nach manueller Prüfung fortsetzen.

Neue Bring!-Einträge und Freitextänderungen werden nicht an Tandoor übertragen.
Das automatische Entfernen von Artikeln ist standardmäßig aus. Wenn du es
für Tandoor → Bring! einschaltest, gelten zusätzliche Prüfungen und Grenzen.
Betreibe pro Datenvolume eine Instanz.
[Benutzeranleitung](docs/USER_GUIDE.de.md)

## Installation

Die [Installationsanleitung](docs/INSTALL.de.md) erklärt die Einrichtung mit
Docker Compose oder Portainer und einem HTTPS-Reverse-Proxy. Mit
`docker-compose.yml` und `.env` kannst du das öffentliche Image ohne Anmeldung
aus GHCR laden. Quellcode-Releases und Container-Images erscheinen getrennt.

Die passenden Container-Quellen und Lizenzinformationen findest du unter [Releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases) zur Verfügung.

## Screenshots

Die Screenshots zeigen die Bridge mit synthetischen Testdaten.

### Dark Mode

<img src="docs/screenshots/connection-status-de.png" alt="Verbindungsübersicht im Dark Mode mit Quelllisten, Zielliste und erfolgreichem Abgleich" width="720">

<details>
<summary>Einrichtungsassistent mit Hilfe zur Bring!-Anmeldung</summary>

<img src="docs/screenshots/setup-wizard-de.png" alt="Bring!-Einrichtung mit aufklappbaren Anleitungen für Google, Apple und Facebook oberhalb der Eingabefelder" width="720">

</details>

### Light Mode

<img src="docs/screenshots/connection-status-de-light.png" alt="Verbindungsübersicht im Light Mode mit erfolgreichem Abgleich" width="720">

## Dokumentation

- [Bridge verwenden](docs/USER_GUIDE.de.md)
- [Aktualisieren, sichern und wiederherstellen](docs/MAINTENANCE.de.md)
- [Reverse Proxy einrichten](docs/REVERSE_PROXY.de.md) und [Fehler beheben](docs/TROUBLESHOOTING.de.md)
- [Sicherheit](SECURITY.de.md), [Kompatibilität](docs/COMPATIBILITY.de.md) und [Drittanbieterhinweise](THIRD_PARTY_NOTICES.de.md)
- [Vollständige Übersicht der englischen und deutschen Dokumentation](docs/INDEX.de.md)

## Projektstatus

Das Projekt befindet sich in der Beta. Die verfügbaren Image-Tags stehen in
der [GHCR-Anleitung](docs/GHCR.de.md#tags-and-availability).
[Kompatibilität und Testgrenzen](docs/COMPATIBILITY.de.md)

Diese inoffizielle Integration ist unabhängig von Tandoor Recipes und Bring! Labs AG.
Sie verwendet eine inoffizielle Bring!-API, die sich ändern kann. [Änderungsprotokoll (Englisch)](CHANGELOG.md)

## Danke

Vielen Dank an alle, die [Tandoor Recipes](https://github.com/TandoorRecipes/recipes)
und [bring-api](https://github.com/miaucl/bring-api) entwickeln und dazu beitragen.
Ohne eure Arbeit wäre diese Integration nicht möglich.
[Ausführliche Drittanbieterhinweise](THIRD_PARTY_NOTICES.de.md)
