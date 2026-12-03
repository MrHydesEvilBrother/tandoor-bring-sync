# Tandoor ↔ Bring! Sync

[English](README.md) · **Deutsch**

Eine selbst gehostete Brücke, die Einkaufslisteneinträge von Tandoor Recipes an
Bring! überträgt und den Status verknüpfter Einträge in beiden Apps abgleicht.
Melde dich wie gewohnt bei Tandoor an und wähle die Listen, die du verbinden möchtest.

## Funktionen

- Offene Tandoor-Einträge mit Namen, Mengen und Einheiten an Bring! übertragen.
- Abhaken und Wiederöffnen verknüpfter Einträge in beide Richtungen abgleichen.
- Unabhängige Verbindungen mit verschlüsselten Zugangsdaten und einer Vorschau vor der Aktivierung einrichten.
- Nicht zugeordnete Bring!-Einträge behalten und Konflikte zur Prüfung pausieren.
- Pausierte und archivierte Zuordnungen nach geeigneten Änderungen in Tandoor oder geprüfter manueller Wiederaufnahme sicher fortsetzen.

Neue Bring!-Einträge und Freitextänderungen werden nicht an Tandoor übertragen.
Löschen ist standardmäßig deaktiviert. Für das optionale Entfernen in Bring! aufgrund von
Tandoor-Änderungen gelten Schutzregeln und Grenzen. Betreibe eine Instanz pro Datenvolume.
[Benutzeranleitung](docs/USER_GUIDE.de.md)

## Installation

Die [Installationsanleitung](docs/INSTALL.de.md) führt durch Docker Compose
oder Portainer und den HTTPS-Reverse-Proxy. Ein öffentlich verfügbares
GHCR-Image lässt sich mit `docker-compose.yml` und `.env` anonym abrufen.
GitHub-Quellcode-Releases und Container-Images erscheinen getrennt.

Die zugehörigen Container-Quellen und Lizenzinformationen stehen unter [Releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases) zur Verfügung.

## Dokumentation

- [Brücke verwenden](docs/USER_GUIDE.de.md)
- [Aktualisieren, sichern und wiederherstellen](docs/MAINTENANCE.de.md)
- [Reverse Proxy einrichten](docs/REVERSE_PROXY.de.md) und [Fehler suchen](docs/TROUBLESHOOTING.de.md)
- [Sicherheit](SECURITY.de.md), [Kompatibilität](docs/COMPATIBILITY.de.md) und [Drittanbieterhinweise](THIRD_PARTY_NOTICES.de.md)
- [Vollständige Übersicht der englischen und deutschen Dokumentation](docs/INDEX.de.md)

## Projektstatus

Beta-Software. Verfügbare Image-Tags und die Trennung von Image und Quellcode-Release
beschreibt die [GHCR-Anleitung](docs/GHCR.de.md#tags-and-availability).
[Kompatibilität und Testgrenzen](docs/COMPATIBILITY.de.md)

Diese inoffizielle Integration ist unabhängig von Tandoor Recipes und Bring! Labs AG.
Sie verwendet eine inoffizielle Bring!-API, die sich ändern kann. [Änderungsprotokoll (Englisch)](CHANGELOG.md)
