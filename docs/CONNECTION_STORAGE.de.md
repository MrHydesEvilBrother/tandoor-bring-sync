# Verbindungsspeicher, Eigentumsjournal und Start

[English](CONNECTION_STORAGE.md) · **Deutsch**

Technische Referenz zu [Vault](../selfservice/vault.py) und
[Aktivierung](../selfservice/activation.py). Für den Betrieb siehe
[Updates und Sicherungen](MAINTENANCE.de.md#sicherung-und-rollback).

## Speicherversion 6

SQLite verwendet Speicherversion **6** und verschlüsselte
Verbindungsdokumente nach Schema **2**. Beide sind unabhängig von der
Anwendungsversion. `profiles.sqlite3` enthält Verbindungen, Reservierungen
und Vorgänge. `vault.key` (Modus 0600) enthält den originalen Fernet-Schlüssel.
[Eigentumsprotokoll und alte Sperren](OWNERSHIP.de.md)

Der authentifizierte Datensatz in `tandoor_binding` speichert die exakte
Adresse und die administrativ vergebene Installations-UUID. Bei der Offline-
Übernahme von Version 5 werden die Adressen der Verbindungen und Besitzdaten
geprüft. Der Vorgang schreibt nur die Bindung und neue Speicherversion. Alle
verschlüsselten Verbindungen, Reservierungen und Schreibabsichten bleiben
erhalten. [Bindung und Übernahme](INSTALL.de.md#bindung-an-die-tandoor-installation)

## Format und Berechtigungsgrenze

| Gespeicherte Daten | Sichtbarkeit und Bindung |
| --- | --- |
| `connections(id, uid, revision, ciphertext)` mit Index `uid` | Undurchsichtige UUID, numerischer Besitzer, Revision und Zeilenanzahl sind sichtbar. Die verschlüsselten Werte `connection_id`, `user_id`, `revision` und `schema` müssen zur Zeile passen. |
| Konfiguration und Status | Origin, Quellen, Umfang, Ziel-UUID, Zugangsdaten, Zuordnungen, Vergleichsstände, Zeitgeber, Hinweise und Namen sind verschlüsselt. Pausenzustand und aktive Ziel-UUIDs bleiben verschlüsselt. |
| Reservierungs- und Vorgangstabellen | Pseudonyme Indizes mit Schlüssel, undurchsichtige IDs, Revisionen und Beziehungen sind sichtbar. Identitäten, Momentaufnahmen und Nachweise bleiben verschlüsselt. |

Neue Verbindungskennungen sind zufällige UUID4 und gewähren keine Rechte. HTTP nutzt
den über die Sitzung bestätigten Besitzer. Fremde, unbekannte und gelöschte
IDs liefern dieselbe 404-Antwort. `/connections/{cid}` nutzt Routen-ID und
serverseitige Entwürfe und liest nur eigene Daten. Unqualifizierte Bedienung
und alte Vault-Adapter wählen bei mehreren Profilen keines aus. Nur die
vertrauenswürdige Aktivierung und der Worker lesen den globalen Katalog.

## Start und Speicherprüfung

Nur wenn Schlüssel und alle Datenbankdateien fehlen, wird ein neues Volume
initialisiert. Bestehende Datenbanken werden ohne Neuanlage geöffnet. Vault
prüft das Schema vor WAL und erneut in einer Offline-Transaktion mit
`BEGIN IMMEDIATE`. Tabellen und Speicherversion eines neuen Vaults werden
gemeinsam gespeichert. Bei einem Neustart prüft Vault Tabellen, Indizes,
SQLite-Integrität, Geheimtext und Eigentumsbeziehungen vor dem Worker-Start.
Ungültige oder unvollständige Daten sperren den Start.

Der Wechsel von einem Speicherformat vor der privaten Beta.7 erfordert ein leeres Volume.
Bewahre das gestoppte alte Volume mit Image und Konfiguration für den Rollback
auf. [Neuinstallation](MAINTENANCE.de.md#neuinstallation-für-020-beta7)

## Zugangsdaten und ersetzte Verbindungen

Die Erneuerung bindet die authentifizierte Bring!-Konto-UUID an die bestehende
Verbindung und prüft das Tandoor-Konto auf der gebundenen Installation sowie
die eingerichteten Quell- und Ziellisten. Vorschau und Bestätigung verwenden
aktuelle Lesezugriffe und einen einmaligen sitzungsgebundenen Entwurf. Die
abschließende SQLite-Transaktion prüft Zeilenrevision, Instanzbindung und
Schreibjournal. Sie ändert nur Zugangsdaten und ihre Prüfmetadaten. Die neue
Zugangsdaten-Generation entwertet frühere Entfernungsfristen und
Unterdrückungsnachweise für künftige Schreibvorgänge. Zuordnungen,
Artikel-UUIDs, Quellgeneration und Journalzeilen bleiben erhalten. Ein exakt
sichtbares Ergebnis eines ursprünglichen nicht destruktiven Schreibvorgangs
kann mit den neuen Zugangsdaten bestätigt werden. Dafür gilt ausschließlich
der Lesezugriff für die ursprüngliche Vorgangs-ID und Quellgeneration.
[Zuständigkeit und Wiederherstellung](OWNERSHIP.de.md)

Ein bestätigter Konto- oder Listenwechsel entfernt Token, Bring!-E-Mail und
Passwort aus dem Vorgänger in derselben Transaktion wie die Nachfolgeverbindung
und die Übergabe der Zuständigkeit. Abstammung, Zielreservierung, Zuordnungen,
Archivnachweise und Schreibverlauf bleiben geschützt. Ersetzte Profile sind
als Quelle für die Wiederverwendung von Zugangsdaten ausgeschlossen.

Beim Start entfernt die vorhandene SQLite-Transaktion die drei Zugangsfelder
aus bereits ersetzten Profilen beider lesbaren Speicherversionen. Ein altes,
ersetztes Schema-2-Dokument mit Zugangsdaten wird nur bei dieser Umstellung
gelesen. Aktive Verbindungen benötigen weiterhin Zugangsdaten. SQLite-Tabellen
und Versionsnummern 5/6 bleiben bestehen. Herkunft und vollständige
Zuständigkeitsdaten werden vor dem Commit geprüft. Bei Fehler oder Unterbrechung
wird die Umstellung zurückgerollt. Ein erneuter Start kann sie sicher wiederholen.
Zeilenrevisionen und verschlüsselte Journalzeilen bleiben erhalten. Ältere
Binärversionen erwarten Zugangsdaten in allen Verbindungszeilen und lehnen
bereinigte Historie ab. Nutze für ein Rollback das vollständige, gestoppte
Vorab-Backup samt Originalschlüssel, damaligem Image und Konfiguration.
Alte verschlüsselte Kopien können in SQLite-Seiten, WAL-Dateien,
Speicher-Snapshots und historischen Sicherungen verbleiben.
[Sicherung und Rollback](MAINTENANCE.de.md#sicherung-und-rollback)

## Kapazität der Historie

Der geprüfte Katalog unterstützt 2.000 Verbindungsdatensätze einschließlich
ersetzter Verbindungen. Das Journal unterstützt 2.000 Alt-Vorgänge, je 50.000
Einträge für Reservierungen, Zuständigkeiten und Synchronisierungsabsichten
sowie 2.000 Halter pro Zuständigkeit. Ein Nachfolger kann 10.000 archivierte
Quellausschlüsse übernehmen. Die bestehenden Grenzen für Freigaben und
Wiederaufnahmen je Artikel gelten weiter. Bei Kapazitätsmeldungen bewahre den
Tresor und seine Sicherungen zur Prüfung auf. Die Historie schützt vor
unberechtigter Wiederverwendung und erneuter Ausführung.

## Pausenzustand und Wiederaufnahme

Eine pausierte Zuordnung speichert Name, Menge, Einheit und Erledigungsstatus
in kanonischer Form, gebunden an Quellidentität, Listen und Konfiguration.
`item_targets` speichert die geprüfte Bring!-UUID auch nach Entfernen der
aktiven Zuordnung. Der verschlüsselte Inhaber speichert jede Vorgängerzuordnung
mit Archivnachweisen und dem genauen letzten abgeschlossenen Vorgang. Das
Journal reserviert die neue UUID vor dem Senden. Nach der Rücklesung werden
die aktive UUID und der Journalabschluss gemeinsam gespeichert. Die frühere
UUID bleibt geschützt. [Eigentumsprotokoll](OWNERSHIP.de.md#item-reactivation)

## Eigentum und Kollisionen

Siehe [Eigentum und C1/C2a/C2b1-Schnittstellen](OWNERSHIP.de.md#erhaltene-c1c2ac2b1-schnittstellen).
Derselbe Besitzer kann eine kanonische Quelle nicht doppelt nutzen. Geteilte
Listen schließen konkurrierende eigene/geteilte Umfänge aus. Eigene Umfänge
verschiedener Besitzer brauchen getrennte Ziele und aktuelle Nachweise über
Ersteller und Listenmitgliedschaft. Bring!-Ziel-UUIDs gelten kontenübergreifend.
Vergleiche normalisierte UUIDs und erhalte gespeicherte Werte. Bekannte
Überschneidungen verschiedener Listen und alte widersprüchliche Datensätze
sperren betroffene Arbeit. Zulässiges Trennen kann einen alten Konflikt
lösen. Historische Artikel und offene Versuche bleiben geschützt.

## B2-Verbindungsverwaltung

### Aktivierung und dauerhafte Reservierungen

Die besitzergebundene Übersicht unterstützt geprüfte unabhängige
Verbindungen. `read_activation` prüft Token-Inhaber, Listenrechte und die
vollständige Listenzugehörigkeit der Einträge für die neue oder bearbeitete
Verbindung und alle weiteren aktiven Verbindungen desselben Besitzers. Die
Prüfung liest auch Verbindungen, die sich mit einer dieser Auswahlen überschneiden
könnten. Bei „Eigene Einträge“ schließen sich unterschiedliche Ersteller aus.
Eine Auswahl ausschließlich benannter Listen schließt sich mit einer Auswahl
ausschließlich unzugeordneter Einträge aus. Beide Nachweise stützen sich auf die
geprüfte Konfiguration der gebundenen Tandoor-Installation. Ein Eintrag kann in
mehreren benannten Listen stehen. Fehlt der Zugriff auf eine solche Verbindung
und bleibt eine Überschneidung möglich, wird der Vorgang abgebrochen. Erkannte
Überschneidungen und widersprüchliche Listenzugehörigkeiten sperren die
Aktivierung ebenfalls. Alle Reservierungen für Einträge und Ziele gelten weiter.

Der versiegelte Nachweis bindet Konfiguration und Revision der zu ändernden
Verbindung sowie den berechtigungs- und synchronisationsrelevanten Katalogzustand.
Zeitstempel, Aktivitäten und gewöhnliche Fehlermeldungen des Workers können sich
ändern, ohne den Katalognachweis zu verwerfen. Zugangsdaten, Quellenauswahl,
Abgleichstände, Freigaben und sicherheitsrelevante Fehler bleiben gebunden. Für
die geänderte Verbindung gilt weiterhin der strikte Revisionsvergleich (CAS).
Die Vorschau prüft Bring!-Zugriff und vergleicht aktuelle Momentaufnahmen.

`Vault.activate_connection` und `configure_sources` prüfen Nachweis,
Katalog, Eigentumsgraph und alte Sperren, reservieren aktuelle Einträge
und speichern die Änderung in einer sofortigen Transaktion. Sie erzeugen
keinen entfernten Schreibversuch. Erfolgreiche Prüfung speichert
`independent_active` verschlüsselt und erhöht betroffene Revisionen.
Ungeprüfte Mehrfachprofile bleiben bis zur vollständigen Prüfung pausiert.
Vor späterer Zustellung prüft der Koordinator frische positive
Quellenbelege gegen aktuelle konkurrierende Auswahlen.

### Routen, Entwürfe und Sperren

Die [Sicherheitsreferenz](../SECURITY.de.md#setup-draft-and-activation-boundaries)
beschreibt Entwürfe und Anfragen. Verbindungsspezifische Routen für Einrichtung,
Namensabruf, Zuordnungen und Trennen wählen einen eigenen Datensatz. Ersteinrichtung
nutzt `/setup/…`. Origin, Sitzung und CSRF gelten weiterhin. Bestätigung zum
Trennen bindet Verbindung, Konfiguration, Generation und offene Vorgänge für
fünf Minuten. Geprüfte Stilllegung erfordert eine zusätzliche Bestätigung.

Schreiber sperren **Verbindung → Besitzer → SQLite**. Neue Einrichtung sperrt
**Besitzer → SQLite** und wartet nie auf eine Verbindung. Je Anfrage teilen sich
Sitzungsprüfung, Sperrwartezeiten, Abfragen bei beiden Diensten und der Beginn des
Commits eine Frist von 60 Sekunden. SQLite wartet höchstens für die verbleibende
Zeit auf eine Schreibsperre. Läuft die Frist vor dem Commit ab, wird die
Transaktion zurückgerollt. Ein bereits begonnener SQLite-Commit läuft zu Ende.
Der versiegelte Gesamtkatalog erkennt parallele Änderungen ohne Sperren aller
Verbindungen. [Schreibinventar](WRITER_COORDINATION.de.md)

### Geprüfter Ziel- oder Kontonachfolger

Der Wechsel erhält Tandoor-Origin, Token, Quellen und Umfang. Die Vorschau prüft mit Lesezugriff beide Listen, vollständige offene und gekaufte Ansichten,
Quellenrechte und konkurrierende Reservierungen. Sie ist sitzungsgebunden,
einmalig und fünf Minuten gültig. Geänderte Daten, ungültige Sitzung, Lesefehler
oder Neustart verlangen neue Prüfung. Bekannte ungleiche Nachfolger-UUIDs
brauchen ausdrückliche Abgleichfreigabe. Abbruch speichert nichts.

Eine Transaktion prüft Nachweis, Katalog und Originalzeile, legt einen
Nachfolger an, reserviert zulässige Zuordnungen und pausiert den Vorgänger
dauerhaft. Verschlüsselte Metadaten verknüpfen beide. Der Nachfolger nutzt
neue UUIDs, ausgeschaltetes Entfernen und keine übernommenen Ausgangswerte.
Archivierte IDs bleiben ausgeschlossen. Abgeschlossene Versuche bleiben
im Vorgängerverlauf. Das alte Ziel bleibt reserviert und dieselbe Liste
kann nur über die geprüfte Nachfolgerkette gemeinsam genutzt werden.
Offene/C2a-Vorgänge, Konflikte, fehlender Altzugriff oder fremde Reservierungen
blockieren. Der Wechsel schreibt keine Listen. Trennen reaktiviert den
Vorgänger nicht. [Gespeicherte Beziehungen](OWNERSHIP.de.md#reviewed-destinationaccount-replacement)

## B1-Quellenauswahl und Änderung

`source_selection` speichert höchstens 100 sortierte, eindeutige positive
signed-64-bit-Listen-IDs und `include_unassigned`. Mindestens eine Quelle ist
nötig. Nicht zugeordnete Einträge haben ein ausdrücklich leeres
`shopping_lists`-Array. UI-Platzhalter gehören nicht in gespeicherte IDs.
Eigener/geteilter Umfang bleibt unabhängig. `source_selection_active` zeigt
geprüfte Aktivierung. Optionale `source_names` betreffen nur ausgewählte IDs.

Quellenänderung erhält Zugangsdaten, Ziel, Umfang und Historie. Die Vorschau
bindet Konfiguration, Zugangsdaten, Vergleichsstände, Freigaben, Warnungen,
Zeitgeber und beide Momentaufnahmen. Reine Verwaltungsdaten wie Zeilenrevision,
`last_success`, `source_sync_pending` und `activity` allein machen sie nicht
ungültig. Relevante Änderungen brauchen Bestätigung. Ein bestätigter Wechsel
erhöht `source_config_revision`. Spätere Rückkehr zu denselben Werten belebt
keine alte Vorschau. Der Worker kann zwischen Anfragen laufen.

## Lebenszyklus, Sperren und Worker

Anlegen und Speichern prüfen Besitzer, exakte ID und Zeilenrevision.
Ein alter Schreibstand überschreibt keinen neuen und belebt keine gelöschte
Zeile. Normale Worker-Speicherung darf Zugangsdaten, Quellen und
Aktivierungsmerkmale nicht ändern. Nach Warten auf Sperren wird neu gelesen.

Der Worker läuft nacheinander und wartet danach 60 Sekunden. Bereits laufende
Verbindungen werden übersprungen. Er liest maßgebliche Zeilen und verwendet
entschlüsselte Daten nur bei identischem Besitzer, ID, Revision und Geheimtext
erneut. Die Abgleichlogik erhält eine Kopie. Ein unlesbarer Datensatz sperrt
globale Prüfung und entfernte Arbeit für den Durchlauf. Ein API-Fehler betrifft
seine Verbindung. Katalogvergleich und Überschneidungsprüfung können weiterhin
quadratischen Aufwand haben. Pro Volume ist ein Prozess erforderlich. SQLite
bietet weder verteilte Sperren noch genau einmal zugestellte Operationen.

<a name="backup-update-and-rollback"></a>

## Sicherung, Update und Rollback

Nutze die [Offline-Sicherung und Wiederherstellung](MAINTENANCE.de.md#sicherung-und-rollback).
Notiere geprüfte Revision, Image-Digest oder Artefakt, Stack-Dateien, Umgebung,
Volume und Netz. Sichere das vollständige gestoppte Volume samt Originalschlüssel,
Datenbank, Begleitdateien, Berechtigungen und numerischen Besitzern.

Die private Beta.7 lehnt auf Speicherformat 6 übernommene Volumes ab. Verwende für einen
Rollback das vollständige Volume-Backup vor der Übernahme, das dazu passende
Image und die zugehörige Konfiguration. Eine lokale Wiederherstellung
macht Änderungen an den Einkaufslisten nicht rückgängig.

[Einzelne Zuordnungen archivieren und prüfen](USER_GUIDE.de.md#zuordnungen-prüfen-und-archivieren)

## Zustand der optionalen Entfernung

Ohne `auto_tandoor_delete` gilt aus. Nur aktivierte moderne Dokumente speichern
`true`. Geprüfte Einrichtung oder Quellenänderung bindet das Feld in
Aktivierung und Journal-Konfiguration. Quellenänderungen und beobachtete
Fehler verwerfen verschlüsselte Wartebelege (`deletion_candidate`), während
Zuordnungen, Archive, Reservierungen und Versuche erhalten bleiben. Geprüfte
Entfernung schließt das Journal bei erhaltenem Eigentum ab. Unklare
Entfernung behält die Zuordnung. Abwesenheit und Wiederholung lösen sie nicht.
[Ablauf und Nachweisgrenzen](COMPATIBILITY.de.md#deletion-evidence-boundary)

<a name="bounded-diagnostic-metadata"></a>

## Begrenzte Diagnosedaten

Verschlüsseltes `activity` hält bis zu 300 Ereignisse je Verbindung, je 1 KiB
JSON, mit endlichen UTC-Zeitwerten, erlaubten Codes, Namen bis 128 Zeichen,
Eintragskennungen bis 20 Stellen und optionalem Wartebeginn. Schreiber
bereinigen nach 14 Tagen, Leser filtern zusätzlich. Normale Speicherung
erhält den gespeicherten Verlauf. `review_state` lässt dieses Feld aus, während
Revision, Konfiguration und Sicherheitsprüfungen weiter gelten.

Beobachtungen gehören zur Zustandstransaktion. Versuch, Ungewissheit und
Verifikation gehören zum jeweiligen Journalübergang. Betreiber-JSON erscheint
nach Commit mit UTC und erlaubten Codes ohne Artikel-/Nutzerkennung,
Einkaufsdaten, Anmeldedaten oder rohe Fehler. `candidate_started` ist eine
Beobachtung. `removal_attempted` erfasst die gespeicherte Absicht,
`removal_verified` folgt dem geprüften lokalen Abschluss,
`removal_uncertain` sperrt Wiederholung. `operation_uncertain` gilt für
weitere Schreibvorgänge und `sync_failed` nennt grobe Gründe. Compose rotiert
drei Dateien zu 5 MB. Es gibt keine externe Telemetrie oder Aktivitätsdatei im
Klartext. Ein Absturz kann einen Versuch ohne späteren Diagnoseeintrag
hinterlassen. Bereinigung erhält Journal und Eigentum und muss SQLite-Dateien
nicht verkleinern.
