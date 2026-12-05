# Sicherheit

[English](SECURITY.md) · **Deutsch**

Melde Sicherheitslücken über [GitHubs vertrauliche Schwachstellenmeldung](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/security/advisories/new). Nenne die betroffene Version, die Auswirkungen und Schritte zum Nachstellen mit Testdaten. Entferne Passwörter, Tokens, Cookies und personenbezogene Daten aus Protokollen und Bildschirmfotos.

## Zugriff und Zugangsdaten

Die Bridge prüft die aktive Tandoor-Sitzung. Nur das angemeldete Konto kann seine Verbindungen verwalten. Vor Änderungen prüft die Bridge den Ursprung der Browseranfrage und einen an die Sitzung gebundenen Sicherheitstoken. Betreibe Tandoor und die Bridge [unter derselben HTTPS-Adresse](docs/REVERSE_PROXY.de.md). Halte den Backend-Port privat und schließe Cookies, Zugangsdaten und Anfrageinhalte aus den Proxy-Protokollen aus.

Zugangsdaten und Artikelzuordnungen werden verschlüsselt gespeichert. Einige Metadaten wie die numerischen Tandoor-Benutzer-IDs bleiben in der Datenbank sichtbar. Für Anfragen an Tandoor und Bring! entschlüsselt die Bridge die Zugangsdaten. Wer den Host, Docker oder Portainer kontrolliert oder Zugriff auf Datenbank und Schlüssel hat, kann auf die gespeicherten Daten zugreifen. Schütze deshalb das Volume und seine [vollständigen Sicherungen](docs/MAINTENANCE.de.md#sicherung-und-rollback). Widerrufe offengelegte Tandoor-Tokens in Tandoor und ändere offengelegte Bring!-Passwörter in Bring!.

## Verbleibende Risiken

- Ein Volume gehört zu genau einer Tandoor-Installation. Die Bridge kann einen Wechsel der Tandoor-Datenbank unter derselben Adresse nicht zuverlässig erkennen. Wiederverwendete Benutzer-IDs können Zugriff auf alte Verbindungen ermöglichen. Beachte die [Anleitung zum Wechsel der Installation](docs/MAINTENANCE.de.md#domainwechsel-und-austausch-von-tandoor).
- Der Abgleich nutzt eine inoffizielle Bring!-API. Änderungen in Tandoor oder Bring! können sich mit dem Abgleich überschneiden. Ein Zugriffsverlust in Tandoor kann wie eine Löschung aussehen und das optionale Entfernen beeinflussen. Prüfe Konflikte und unklare Ergebnisse, bevor du eingreifst. [Grenzen des Abgleichs](docs/USER_GUIDE.de.md#was-wird-abgeglichen)
- Betreibe je Volume eine Bridge-Instanz und vermeide mehrere Synchronisierungen derselben Listen. Eine lokale Wiederherstellung lässt Änderungen in beiden Diensten bestehen.
