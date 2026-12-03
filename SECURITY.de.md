# Sicherheitsrichtlinie und Vertrauensgrenzen

[English](SECURITY.md) · **Deutsch**

Melde Sicherheitsprobleme vertraulich über
[GitHub Private Vulnerability Reporting](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/security/advisories/new).
Beschreibe, wie sich das Problem mit möglichst wenigen Schritten und Testdaten
nachstellen lässt. Gib den betroffenen Commit, die Auswirkungen und bereinigte Logs an. Halte Zugangsdaten, Cookies und vollständige
Profile privat.

<a name="authentication-and-storage"></a>

## Anmeldung, Speicher und sicherer Betrieb

Jede Anfrage an eine Benutzerschnittstelle prüft die Tandoor-Sitzung über den
konfigurierten HTTPS-Endpunkt `/api/user-preference/`. Innerhalb der gebundenen
Installation erlaubt die bestätigte numerische Benutzer-ID den Zugriff auf
die eigenen verschlüsselten Verbindungen.
Verbindungs-IDs allein erteilen keine Rechte. Der HTTP-Client bewahrt keine
Upstream-Cookies zwischen Nutzern auf.

POSTs erfordern die exakte konfigurierte Origin, einen größenbegrenzten
URL-kodierten Anfrageinhalt und einen sitzungsgebundenen HMAC-Token, der in
konstanter Zeit geprüft wird. Dieser Token schützt vor untergeschobenen
Formularaktionen (CSRF). Auch die Sprachwahl nutzt diese Prüfungen und verleiht
keine Rechte. `Referrer-Policy: same-origin` erhält bei Formularen auf derselben
Origin die Browser-Origin und unterdrückt den Referer bei fremden Zielen.
Fehlende, fremde und `null`-Origins werden abgelehnt. Proxys müssen Origin
unverändert weitergeben. Antworten untersagen Caching, Einbettung und externe
Inhalte. Die Inhaltsrichtlinie (CSP) erlaubt lokale Stile und Skripte derselben
Origin ohne Inline-Ausführung. API-Weiterleitungen sind deaktiviert und
Folgeseiten auf den erwarteten Endpunkt begrenzt.

Fernet verschlüsselt Profile mit Integritätsprüfung einschließlich Zugangsdaten
und Zuordnungen. SQLite sieht undurchsichtige Verbindungs-IDs, numerische
Besitzer-IDs, Revisionsnummern und Zeilenanzahlen. Zugangsdaten, Quell- und
Zielkennungen sowie Abgleichzustand bleiben verschlüsselt. Der private
`vault.key` braucht Modus 0600. Zur Wiederherstellung gehören Originalschlüssel
und passende Datenbank. Startprüfungen laufen vor dem Worker.

Fehlende Schlüssel, ein vorhandener Schlüssel mit fehlender, leerer oder
unbekannter Datenbank, beschädigte Daten und unbekannte Schemaversionen
blockieren den Start. Nur ein unbenutztes Volume erhält ein neues Paar aus
Schlüssel und Datenbank. Bestehende Datenbanken werden ohne Neuanlage geöffnet.
SQLite-Statistiken aus `ANALYZE` sind bei geprüftem Layout zulässig. Beim
Rollback gehören die vollständige passende Sicherung von vor der Migration,
Originalschlüssel, kompatibles Image und Konfiguration zusammen. Prüfe vor
der Wiederaufnahme beide Dienste, da externe Änderungen beim lokalen
Rollback erhalten bleiben.
[Speicherformat und Rollback](docs/CONNECTION_STORAGE.de.md#backup-update-and-rollback)

Speicherformat 6 bindet jedes Volume an die exakte konfigurierte HTTPS-Origin
und eine administrativ vergebene UUIDv4 (`TANDOOR_INSTANCE_ID`). Die Bridge
speichert die Bindung verschlüsselt und mit Integritätsprüfung. Der Start
erfordert eine gültige, übereinstimmende Bindung. Die Bridge prüft sie auch vor
geschützten Webanfragen, lokalen Schreibtransaktionen und ausgehenden Anfragen.
Der Worker lehnt gespeicherte Verbindungen mit abweichender Origin ab.

Volumes mit Speicherformat 5 erfordern eine ausdrückliche Offline-Übernahme.
Die Administration prüft zuvor die ursprüngliche Tandoor-Datenbank und die
zusammengehörigen Backups. Die Übernahme prüft die Origins der Verbindungen
und Besitzdaten und speichert die Bindung atomar. Schlüssel, verschlüsselte
Profile, Zuordnungen, Artikel-UUIDs, Reservierungen und ausstehende
Schreibvorgänge bleiben erhalten. Ältere Speicherformate erfordern ein neues
Volume. [Installationsbindung und Offline-Übernahme](docs/INSTALL.de.md#bindung-an-die-tandoor-installation)

Vertraue dem Host, den Docker-/Portainer-Administratoren und dem laufenden
Prozess. Schlüssel und Datenbank zusammen erlauben Entschlüsselung. Passwörter
stehen bei Verarbeitung im Arbeitsspeicher und die inoffizielle Bring!-Bibliothek
erhält sie zur Anmeldung. Betreibe genau eine Bridge-Replik mit eigenem Volume
pro Tandoor-Installation. Die Compose-Beispiele laufen mit UID/GID 10001,
reduzierten Rechten und schreibgeschütztem Dateisystem. Dauerhafte Daten liegen außerhalb des Images.

Verwende einen [HTTPS-Reverse-Proxy auf derselben Origin](docs/REVERSE_PROXY.de.md).
Lass die TLS-Prüfung aktiv, beschränke Cookie-Domains, erhalte Origin und halte
den Backend-Port von öffentlichen Schnittstellen fern. Schütze Proxy-Logs.
Die Oberfläche gibt keine rohen Ausnahmen oder alten gespeicherten Fehlertexte
aus. Für Aktivitätsanzeige und Betreiberlogs gelten eigene Datenschutzgrenzen.
[Diagnosefelder und Aufbewahrung](docs/CONNECTION_STORAGE.de.md#bounded-diagnostic-metadata)

## Verbleibende Risiken

Tandoor 2.7.2 stellt über seine unterstützte API keine stabile Datenbankkennung
bereit. Die administrativ vergebene UUID hält die Zuordnung der Bereitstellung
fest. Ein Datenbankwechsel unter derselben HTTPS-Origin kann bei
unveränderter Bindung unerkannt bleiben. Übereinstimmende
numerische Benutzer-IDs können dann Zugriff auf alte Verbindungsdaten erlauben.
Stoppe die Bridge vor dem Datenbankwechsel. Verwende für eine andere oder neu
initialisierte Datenbank eine neue UUID und ein leeres Volume. Stelle nur
nachweislich zusammengehörige Tandoor- und Bridge-Backups wieder her.
[Datenbankwechsel und Wiederherstellung](docs/INSTALL.de.md#domainwechsel-wiederherstellung-und-ersatz)

Prüfe die Integration vor der öffentlichen Freigabe mit echten Tandoor- und
Bring!-Diensten und entbehrlichen Listen. Die [Kompatibilitätsreferenz](docs/COMPATIBILITY.de.md)
unterscheidet Betreiberberichte, simulierte Tests und ungeprüfte Fälle. Die
optionale Entfernung Tandoor → Bring! ist standardmäßig aus. Auch zehn Minuten
Wartezeit unterscheiden bleibenden Sichtbarkeitsverlust nicht immer von Löschen.
Entfernte Änderungen können zeitlich mit Schreibvorgängen kollidieren. Nutze
die angebotenen Konfliktprüfungen. Eigentumsprüfungen sperren kollidierende Ziele
und pausieren betroffene Arbeit. Vermeide weitere Synchronisierer für dieselben
Listen.

Feste Abhängigkeiten und Basis-Images brauchen weiterhin
Schwachstellenprüfungen und gezielte Updates. SHA-256-Prüfungen kontrollieren
die Paketdateien. Container behalten Hinweise aus nativen Komponenten,
Basis-Image und Wheels. Vor öffentlicher Verteilung ist eine Prüfung nativer
Komponenten, Lizenzen und Quellpflichten für jede Plattform erforderlich.
Nicht gesetzte Image-Freigabevariablen sperren den jeweiligen Pfad. Der private
Pfad lehnt öffentliche Pakete ab. Der öffentliche Pfad benötigt ein separat
genehmigtes öffentliches Paket, ein zusätzliches Gate, eine ausdrückliche
Eingabebestätigung und eine geschützte Umgebung. Der Workflow ändert die
Sichtbarkeit nicht. [GHCR](docs/GHCR.de.md)

<a name="setup-draft-and-activation-boundaries"></a>

## Entwürfe und Aktivierung

Entwürfe nehmen nicht am Abgleich teil. Sie liegen mit Fernet verschlüsselt
im Arbeitsspeicher, gehören zur Benutzer-ID und sind an den Sitzungs-HMAC
gebunden. Es gibt höchstens 100 Entwürfe zu je 1 MiB vor Verschlüsselung.
Sie verfallen 60 Minuten nach dem Start ohne Verlängerung und werden bei
Zugriff und Worker-Läufen geprüft. Neustart und Abschalten verwerfen sie.
Ablauf während der Aktivierung sperrt das Speichern. Klartext-Zugangsdaten
werden während der Verarbeitung benötigt. Sie gelangen weder in HTML,
URLs, Cookies, JavaScript noch in den Browserspeicher zurück.

Assistenten-POSTs prüfen Sitzung, Origin, CSRF und Größe. Einmalige
Formularrevisionen und Sperren pro Nutzer verhindern Änderungen aus alten
oder wiederholten Tabs. Änderungen der Zugangsdaten verwerfen nachfolgende
Auswahlen. Die Vorschau liest. Aktivierung prüft Token-Inhaber, Zugriff,
Momentaufnahmen und Sitzung erneut und speichert atomar. Bei geänderten
Werten ist eine neue Bestätigung nötig. Geteilte Listen werden direkt vor
dem lokalen Speichern nochmals auf Exklusivität geprüft. Entfernte Änderungen
nach der Prüfung unterliegen den normalen Abgleichregeln.

Ein geschützter POST kann Anzeigenamen älterer Profile nachladen und ändert
nur lokale Namensfelder. Das Dashboard widerruft keine Tokens und bietet
keinen manuellen Abgleich oder Löschknopf für entfernte Artikel. Die
Browser-Testanmeldung in `tests/browser_fixture.py` läuft auf Loopback, nutzt
simulierte Dienste und liegt außerhalb des Images.

Der Worker sperrt nach Verbindung und Besitzer und speichert nur mit der
erwarteten Revision. Ein entfernter API-Fehler betrifft seine Verbindung.
Ein unlesbarer lokaler Datensatz verhindert die globale Eigentumsprüfung
und blockiert alle entfernten Schreibzugriffe in diesem Lauf. Abfragen
lesen den aktuellen Gesamtkatalog. Ein entschlüsselter Datensatz wird
innerhalb des Laufs nur bei identischem Besitzer, ID, Revision und Geheimtext
wiederverwendet. Veränderlicher Abgleichzustand wird aus demselben frischen
Katalog kopiert. Fehlgeschlagenes Neuladen erteilt keine Berechtigung.
Lokale Sperren gelten nur lokal. [Schreibkoordination](docs/WRITER_COORDINATION.de.md)

<a name="initial-reconnection-approvals"></a>

## Freigaben bei erneuter Verbindung

Anfänglich passende UUIDs werden auf normalisierten Namen, Menge/Einheit
und Erledigung verglichen. Eine gleiche UUID erlaubt allein keine Übernahme
ungleicher Werte. Vorschau und Aktivierung behalten Sitzung, Origin, CSRF,
Revision und Ablaufprüfung bei. Verschlüsselte Einzelfreigaben binden Besitzer,
Verbindung, Origin, Quelle, Ziel, Umfang und exakte Momentaufnahmen.

Die absolute Frist beträgt höchstens fünf Minuten. Der einzelne Versuch wird
vor dem Schreiben dauerhaft verbraucht. Der Worker prüft Token-Inhaber,
Zugriff und beide Zustände erneut und prüft das Ergebnis hinterher. Nach einem
Fehler oder unklaren Vorgang kann nur beobachtete Gleichheit einen unterstützten
Vorgang ohne Löschen sicher abschließen. Bereits früher gespeicherte ungleiche
Vergleichsstände werden nicht automatisch repariert.

Die Dienste bieten keine atomare Prüfung mit gleichzeitigem Update über beide
Systeme. Fremde Änderungen zwischen letztem Lesen und Schreiben können
eintreten. Nachprüfung erkennt sichtbare Abweichungen und pausiert, kann die
Änderung aber nicht verhindern oder umkehren. Verwende entbehrliche Listen
für Praxistests. Die protokollierten Tests zertifizieren keine Live-Schreibvorgänge.

Stoppe vor Updates die Bridge und sichere das ganze Volume samt Originalschlüssel,
Datenbank, Begleitdateien und passender Konfiguration. Notiere Revision und
Image. Ältere Builds können offene Abgleichfreigaben ignorieren oder neue
Metadaten ablehnen. Verwende das passende vollständige Backup von vor dem
Update und prüfe Änderungen an beiden Listen. Ein lokaler Restore ändert
keine entfernten Daten. [Sicherung und Rollback](docs/MAINTENANCE.de.md)
