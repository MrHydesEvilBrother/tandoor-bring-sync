# Koordination produktiver Schreibvorgänge

[English](WRITER_COORDINATION.md) · **Deutsch**

Technische Referenz. Der sequenzielle Worker speichert Eigentum und
Schreibversuch vor jeder Listenänderung. Lokale Lebenszyklusvorgänge
aktualisieren geschützte Identitäten in derselben Vault-Transaktion.
[Protokoll und Wiederherstellung](OWNERSHIP.de.md)

## Architektur und Grenzen

`ownership_assignments` enthält wiederverwendbare Ziel-/Eintragssperren.
`sync_intents` enthält den neuesten Vorgang pro Eintrag. Nur abgeschlossene
Slots dürfen mit neuer UUID, Revision und Digest-Kette fortgeschrieben
werden. Reservierung und Journal binden sich über UUID und Revision.
Passende alte C2a-Reservierungen blockieren. Sie bleiben Nachweise.
Ein Vault und ein Worker teilen die Transaktionslogik.

`SynchronizationCoordinator` stellt `begin`, `delivery_fence`, `pending`,
`uncertain`, `restore_quarantined`, `save` und `recover_verified` bereit.
Die Abgleichlogik liest frisch und liefert ausschließlich über `deliver`.
SQLite-Transaktionen umfassen keine Netzwerkanfragen. Geprüfter Abschluss
speichert Zuordnung, Nachweis, Journal und Graphbindung gemeinsam.

## Vollständiges Schreibinventar

Alle folgenden Vorgänge prüfen Besitzer und erwartete Zeilenrevision.
Bei Identitätsänderungen gilt der aktuelle verschlüsselte Graph. Bei
historischen Konflikten wird kein Inhaber bevorzugt.

| Schreiber | Änderungen und Grenzen |
| --- | --- |
| `setup_action(activate)` → `Vault.activate_connection`, alte Adapter | Geprüfte Leseabfragen vor Einfügen und Reservierung in einer Transaktion. Neue Verbindungs-ID muss frei sein. B2 nutzt versiegelten Gesamtkatalog. Archividentitäten bleiben gesperrt. |
| `setup_action` → `configure_sources` | Prüft Katalog und B2-Nachweis, reserviert und speichert Auswahl, Generation und Opt-in. Entfernte Quellen bleiben geschützt. Offene Vorgänge sperren die Transaktion. |
| `renewal_action` → `renewal.renew` | Prüft dieselben Konten und Listen in einer sitzungsgebundenen Lesevorschau. Speichert Zugangsdaten und Generation mit Zeilen- und Journalprüfung in einer Transaktion. Zuordnungen, Reservierungen und offene Vorgänge bleiben erhalten. Exakte offene Vorgangs-IDs können weiterhin per Lesezugriff bestätigt werden. |
| `sync_profile` → Koordinator, Anlegen/Übernehmen | Exakter Eintrag, Ziel und Bring!-UUID. Erst Versuch-Commit, dann Schreiben und geprüfter Abschluss samt Zuordnung. Gleiche Werte können nach frischen Abfragen lokal übernommen werden. Fremde, archivierte und alte Sperren blockieren. |
| Vorhandene Zuordnungen → `save` → `_save` | Lokale Beobachtungen, Zeitgeber, Hinweise und Archivsichtbarkeit. Offene Vorgänge schützen Vergleichsstände. Schreibzweige nutzen `deliver`. |
| `sync_profile` → `deliver`, Haken setzen oder entfernen, Inhalt ändern | Versuch-Commit → Bring! ADD/COMPLETE oder Tandoor PATCH → frische Prüfung → gemeinsamer Abschluss. Bindet Besitzer, Zugriff, Ersteller, Umfang, Revision, Generation und exaktes Vorher/Nachher. |
| Stillgelegte alte Löschpfade | Kein neues älteres REMOVE oder Tandoor DELETE. Alte Zuordnungen, Zeitgeber, Reservierungen und Versuche bleiben. Quelleneditor erhält alte UUID-Anker. |
| Moderne optionale Vorwärtsentfernung → `deliver` | Verschlüsselter Wartekandidat, vollständige und einzelne Prüfungen mit mindestens 600 Sekunden Abstand, dauerhafter Versuch, einmal REMOVE, frische Prüfung, atomarer Abschluss. Nur unveränderte offene Zuordnung nach ausdrücklicher Freigabe. Revisions-, Konfigurations- und Eigentumsprüfung. Unklarheit sperrt Wiederholung. |
| Worker-Abschluss → `save` | `last_success`, `last_error`, `source_sync_pending` nach gespeicherten Operationen. Keine volle Erfolgsmeldung bei offenen Versuchen. |
| `run_cycle` und `sync_profile.pause` | Fehler oder Pause lesen gespeicherte Revision erneut und sichern nur Status und gegebenenfalls strengere Freigabesicherung. Erhalten Versuchszustand und alte Vergleichswerte. |
| Anfangsfreigabe → Anlegen/`put`/`configure_sources` | Freigabe mit Sollwerten, Umfang, Ziel und Frist sowie geschützte Identität speichern gemeinsam. Sitzung, Vorschau, Revision und Konfiguration müssen passen. |
| Verbrauch, Ungültigkeit und Abschluss der Freigabe → Koordinator | Verbrauch vor Zustellung, dann Journalsperre. Speichert Zuordnung und Abschluss zusammen. Ablauf/Zugriff/Revision/Generation und Betriebsschutz gelten. Nur exakte Gleichheit ermöglicht Abschluss ohne neue Zustellung. |
| `recovery_action` → Abgleich/Koordinator oder `Vault.renew_reconciliation` | Prüft Konflikt, exaktes ursprüngliches Ergebnis ohne Löschen oder erneuerbare unbenutzte Freigaben. Sitzung, fünf Minuten, einmaliges Token, Identität, Mitgliedschaft, Revision und frische Zustände sind gebunden. Nutzt vorhandenes `deliver` oder schließt ursprünglichen Slot schreibfrei ab. Erneuerung speichert ursprüngliche Historie und kapazitätsgeprüfte Freigabe atomar. Keine erneute Zustellung, Freigabe von Reservierungen oder Entfernung. |
| `mapping_action(confirm)` → `resolve_mapping` / `resolve_mappings` | Frische Leseprüfung und Sitzungsbindung vor rein lokaler Archivierung. Exakte Identitäten, Konfiguration, Revision und Zustand. Archive bleiben auch nach Trennen gesperrt. |
| Wiederaufnahme → Koordinator | Nach aktuellen Nachweisen wird einmal mit einer frischen UUID hinzugefügt. Rücklesung und Aktivierung werden gemeinsam gespeichert. Vorgänger, Archivnachweise und unklare Vorgänge bleiben geschützt. |
| `refresh_names` → `save_connection` | Liest Namen und Zugriffsrechte. Speichert nur Namen mit Revisionsprüfung. Konfigurationshash und Berechtigung ändern sich dadurch nicht. |
| `disconnect` / `disconnect_action(confirm)` → `delete_connection` / `retire_connection` | Sitzung, ausgewählte Identität, Revision und einmalige Frist. Entfernt nur Verbindungsdokument und Zugangsdaten. Historische Identitäten bleiben. Offene Versuche erfordern geprüfte Stilllegung samt Bestätigung und Erhalt aller Vorgänge und Zielsperren. |
| Alte `put`, `delete`, `get` | `get` liest. Schreiber prüfen Besitzer, Dokument, Revision, Konfiguration, Historie und offene Vorgänge. Sie haben keinen alternativen Schreibpfad nach außen. |
| `_initialize`, `_create_ledger`, `_create_authority` | Offline vor dem Worker. `BEGIN IMMEDIATE` prüft Schema, verschlüsselte Identität und Graph in beide Richtungen. Behält alle alten Konfliktinhaber und C2a-Nachweise. Gültige Verbindungstexte ab Schema 2 und Originalschlüssel bleiben. |

`Vault._save` ist der gemeinsame revisionsgebundene Schreiber in der
verwalteten Transaktion. Änderungen an Zuordnungen und Freigaben prüfen und
erhalten Schutz vor Commit. Reine Metadaten ändern keine Sperren. Bei
beschädigtem Graph bleibt die Historie gesperrt. C1-Leser, Entwürfe und
Sprachwahl sind keine Verbindungsschreiber. `bridge.BringClient.add` hat
keinen produktiven Aufrufer. `sync.tandoor_write` wird nur über das
geschützte `deliver` aufgerufen. SQL-Testfixtures sind keine Produktivpfade.

## Sperren und konkurrierende Handles

Reihenfolge **Verbindung → Besitzer → SQLite**. Besitzer-Leser warten nicht
auf eine Verbindung. Vault verwendet `BEGIN IMMEDIATE`, WAL mit
`synchronous=FULL` und Rollback bei `BaseException`. Verschachtelte
öffentliche Transaktionen oder manuelles BEGIN als Umgehung werden
abgewiesen. Revisionen des Aufrufers ändern sich erst nach Commit.

Handles prüfen denselben dauerhaften Slot. Ein offener Versuch sperrt
konkurrierende Zustellung, Quellenänderung und gewöhnliches Trennen.
Geprüfte Stilllegung bewahrt alle Sperren. Ein konkurrierender Worker
kann Ungewissheit bestätigen und keinen neuen Versuch anlegen. Bei einem
Revisionsrennen bleibt eine entfernte Wirkung ein gespeicherter offener
Vorgang zur Leseprüfung. Der Vergleichsstand wird nicht überschrieben.

Neuanlage sperrt nur Besitzer und SQLite, ausgewählte Änderungen zuerst
die Verbindung. Der Worker liest nach Warten erneut. Der versiegelte Katalog
bindet den sicherheitsrelevanten Zustand anderer Besitzer. Künftige
Mehrfachsperren müssen zuerst kanonische UUID-Reihenfolge, dann numerische
Besitzerreihenfolge, dann SQLite verwenden. [Speicher und Aktivierung](CONNECTION_STORAGE.de.md)

## Prüfung und Grenzen

Tests nutzen echtes SQLite und simulierte Dienste. Sie prüfen wiederholte
Vorgänge, Status, Quellenwechsel, Überschneidung, verschiedene IDs gleichen
Namens, Archiv, Trennen, lokale Übernahme, deaktivierte alte Löschung und
verlorene Antworten. Prozesstests decken Unterbrechung vor und nach
Reservierung, Versuch, Zustellung, Verifikation und Commit ab. Starttests prüfen frühere Beta-Volumes, Geheimtext und Wiederöffnung. Browserprüfungen erfassen beide Sprachen, mobile Ansichten,
Sitzung, Origin und CSRF.

Die Dienste bieten keine entfernte atomare Vergleichsoperation, verteilte
Sperre oder Garantie genau einer Zustellung. Unklare Entfernung lässt
sich nicht durch Abwesenheit oder HTTP 404 bestätigen. Alter Vorher-Zustand
nach einem Versuch hält die Quarantäne aufrecht. Andere unabhängig geprüfte
Einträge können fortfahren. `test_quarantine.py` und `test_quarantine_ui.py`
prüfen Teilfortschritt, Neustart, Freigabeverbrauch, Abbruch, Zeitüberschreitung,
Stilllegung, veraltete Prüfung und HTTP-Berechtigung. Chromium prüft
Teilstatus und Stilllegungsformulare. Unklare Schreibvorgänge können nur lesend geprüft werden. Der Worker
arbeitet sequenziell und Rückwärtslöschen bleibt gesperrt. Vorwärtsentfernung verlangt [Risikozustimmung](USER_GUIDE.de.md#optionales-automatisches-entfernen-tandoor--bring).
Alte C2a-Sperren erfordern gegebenenfalls unabhängige Prüfung. Vor einem
Update ist das ganze gestoppte Volume zu sichern.

`read_activation` liest ohne Persistenz. `reserve_activation` prüft in der
verwalteten Transaktion das Siegel, den berechtigungsrelevanten Katalogzustand,
die gemeinsame Anfragefrist, die Konfiguration und alte Sperren. Die Prüfung
reserviert Identitäten. `mark_reviewed_owner` setzt nur
Aktivierungsstatus und Revision. `_check_scope` prüft Mitgliedschaft vor
Versuch und vor Abschluss oder Übernahme. Alle entfernten Schreibvorgänge
nutzen denselben Zustellpfad.

## Diagnosebeobachtungen

Vault speichert begrenzte verschlüsselte Beobachtungen mit Änderungen.
Versuch, Ungewissheit und verifizierter Abschluss gehören zu ihren
Journal-Transaktionen. Betreiberlogs erscheinen nach Commit. `activity`
ist aus dem Vorschau-Fingerabdruck ausgenommen. Revision und alle Schutzprüfungen
bleiben. Diagnosen vervollständigen keinen Vorgang und bereinigen keine
Schutzdaten. [Felder und Aufbewahrung](CONNECTION_STORAGE.de.md#bounded-diagnostic-metadata)

## Nachfolgeschreiber

`replacement_action` → `replacement.replace` sperrt Vorgänger, dann Besitzer.
Die einmalige Sitzungsprüfung bindet den berechtigungs- und
synchronisationsrelevanten Zustand des Vorgängers sowie beide Zielzustände.
Netzwerkzugriffe liegen außerhalb der Transaktion. Frische B2-Nachweise
prüfen Quellen und konkurrierende Eigentümer. SQLite vergleicht Katalog und
Originalrevision, blockiert offene/C2a-Arbeit, erhält abgeschlossene Slots,
reserviert zulässige Identitäten und pausiert den Vorgänger. Prüft den
Graphen vor Commit. Abbruch, Neustart und fehlgeschlagener Commit
hinterlassen keinen neuen Datensatz. Verlorene Antwort oder Trennen
des Nachfolgers machen einen erfolgreichen Wechsel nicht rückgängig.

Zuordnungen, Archive, Freigaben und Ziele bleiben erhalten. Nur zulässige
Einträge desselben Besitzers können in die geprüfte Nachfolgerkette wechseln.
Keine entfernte Änderung, Bereinigung oder Wiederholung erfolgt durch den
Wechsel. Der Koordinator prüft jede spätere Operation. Tests decken
Worker-Zustellung und Wiederherstellung, geteilte Mitgliedschaft sowie
Fehler und Prozessende um den Commit ab.
[Nichtrückwärtskompatible Metadaten und Rollback](CONNECTION_STORAGE.de.md#backup-update-and-rollback)
