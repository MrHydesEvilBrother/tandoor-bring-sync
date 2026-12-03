# Dauerhaftes Eigentum und verifizierter Abgleich

[English](OWNERSHIP.md) · **Deutsch**

Technische Referenz zum sequenziellen Worker. Bevor der Worker in Tandoor oder Bring! eine Änderung schreibt, prüft er die
Zuständigkeit und protokolliert den genauen Versuch. Änderungen an Verbindungen
erhalten die geschützten Daten in derselben Vault-Transaktion. Die alten
C1/C2a-Informationen dienen als Nachweise. Phase B2 reserviert bei geprüfter
Aktivierung aktuelle Artikel atomar. Das verschlüsselte `independent_active`
markiert den geprüften Katalog. Ungeprüfte Mehrfachprofile bleiben pausiert.
Frische Mitgliedschaft und Ersteller werden vor späteren Operationen geprüft.
Nur betroffene Arbeit pausiert bei Überschneidung. Verschobene Artikel bleiben
geschützt. Rückwärtslöschen ist gesperrt. Vorwärtsentfernung ist standardmäßig
aus und erfordert Zustimmung. [Aktivierung und Speicher](CONNECTION_STORAGE.de.md)

## Identität, Eigentum und Vorgänge

Tandoor-Identität ist (kanonische Origin, positive Eintrags-ID). Die Origin
enthält Schema, normalisierten Host und wirksamen Port. DNS-Aliasse gelten
nicht als identisch. Auswahl, Name und Ersteller bestimmen Eignung. Derselbe
Eintrag in mehreren Quellen zählt einmal. Bring!-Ziel-UUIDs gelten global,
unabhängig von Login und Origin. `source_item_uuid` und alte UUID-Anker bleiben.

1. **Dauerhafte Reservierungen** binden Verbindungen und Ziele sowie Origin und
   Eintrag. Sie können für mehrere Vorgänge genutzt werden. Verschlüsselte
   Nachweise umfassen ursprünglichen Besitzer, Verbindung, Artikel-UUID,
   Zuordnungen, Freigaben und Archiv.
2. **Einzelvorgänge** enthalten UUID, Art, exakte Vorher-/Soll-Zustände beider
   Dienste, Konfiguration, Generation, Verbindungsrevision, Versuchszustand
   und monoton steigende Journalrevision. Pro Eintrag gibt es einen aktuellen
   Slot. Eine neue Operation darf nur einen abgeschlossenen Slot ersetzen
   und übernimmt einen schlüsselgebundenen Digest der vorherigen Operation.
   Diese Kette ist kein vollständiges Audit.
3. **Historische Sperren** überstehen Zuordnungsentfernung, Quellenänderung
   und Trennen. Archivierte IDs bleiben gesperrt. Der Wechsel erlaubt nur
   zulässigen, geprüften Nachfolgern desselben Besitzers eine Übergabe unter
   Erhalt des alten Inhabers und abgeschlossener Nachweise.
4. **C2a-Sperren** bleiben bytegenau erhalten. Ein passend erworbener alter
   Claim sperrt produktive Freigabe auch für dieselbe Verbindung.

Normales Trennen kann ein Ziel nur ohne offenen Versuch freigeben. Historische
Artikel bleiben geschützt. Offene Versuche blockieren Quellenbearbeitung und
normales Trennen. Die geprüfte Stilllegung nutzt eine einmalige, fünf Minuten
gültige Sitzungsbestätigung für exakte offene Versuche und Konfiguration.
Sie entfernt das Verbindungsdokument samt Zugangsdaten und markiert erhaltene
Inhaber als getrennt. Alle Vorgänge, Artikel- und offenen Zielsperren bleiben.
Timeouts und fehlende oder abgeschnittene entfernte Daten lösen keine Sperren.

## Verbindliches Schreibprotokoll

`worker.run_cycle` übergibt `SynchronizationCoordinator` an `sync_profile`.
Der Abgleich verlangt diesen Adapter. Es gibt einen Abgleich und einen
sequenziellen Worker. Für Bring! ADD/COMPLETE/REMOVE und Tandoor PATCH gilt:

1. Prüfe Token-Inhaber, Zielzugriff, ausgewählte Quellen, Artikelidentität,
   Ersteller und Mitgliedschaft. Lies beide aktuellen Zustände mit begrenzten
   Parsern und gegebenenfalls Detailanfragen. Vergleiche die erwarteten
   Vorher-Zustände. C1-Momentaufnahmen allein reichen nicht aus.
2. Prüfe unter `BEGIN IMMEDIATE` Besitzer/ID, Revision, Konfiguration,
   verschlüsselten Graphen, alte Sperren und Aktivierung. Reserviere Artikel
   und Ziel und speichere Nachweis und exakten Versuch als **attempted**.
   Commit erfolgt vor Zustellung. Netzwerkzugriffe liegen außerhalb.
3. Prüfe die dauerhafte Zustellfreigabe. Quellenänderung, Trennen und
   konkurrierende Handles können einen offenen Versuch nicht überholen.
   Sende höchstens die gespeicherte Operation. Implizite SDK-Wiederholungen
   für 401/502/503/504 und die aiohttp-Wiederholung bei verlorener Verbindung
   sind für Schreibvorgänge deaktiviert. Frische Prüfung umgeht ETag-Cache.
   Weiterleitungen sind aus. Lesefehler kann ein späterer Lauf erneut prüfen.
4. Lies beide Dienste erneut und verlange exakte Sollwerte einschließlich der
   unveränderten Gegenseite. Eine erfolgreiche HTTP-Antwort allein reicht
   nicht aus.
5. Speichere Vergleichsstand oder zulässige Zuordnungsentfernung, verbrauchte
   Freigabe, Eigentumsnachweis und **abgeschlossenen** Versuch atomar mit
   Revisionsprüfung. Journal und Reservierung binden sich wechselseitig
   über UUID und Revision. Neue Revisionen sind erst nach Commit sichtbar.

Exakt gleiche anfängliche Werte können nach frischen Leseprüfungen lokal
als abgeschlossener `adopt`-Vorgang gespeichert werden. Ungleiche Werte
benötigen ausdrückliche Freigabe. Verbrauch wird vor Zustellung gespeichert.
Alte versuchte Freigaben ohne neues Journal können nur durch passende
Leseergebnisse abschließen. Status und Namen sind Metadaten. Identitäts-,
Freigabe- und Vergleichsänderungen prüfen dauerhaften Schutz mit. Fehlerpfade
lesen den gespeicherten Zustand und schreiben nur sicheren Status.
[Schreibinventar](WRITER_COORDINATION.de.md)

<a name="recovery-and-uncertainty"></a>

## Wiederherstellung und unklare Vorgänge

Bei einer geprüften Erneuerung der Zugangsdaten kann das Ergebnis des
ursprünglichen Schreibvorgangs weiterhin per Lesezugriff bestätigt werden.
Voraussetzung sind dieselbe Verbindung, dieselben Konten, die gleiche Zielliste
und Quellgeneration sowie die exakte ID des offenen Vorgangs. Journal und
ursprünglicher Konfigurationsnachweis bleiben erhalten. Eine Auslieferung
erfordert weiterhin die aktuelle Verbindungsrevision und die ursprüngliche
Konfiguration des Vorgangs.
[Zugangsdaten im Tresor](CONNECTION_STORAGE.de.md#zugangsdaten-und-ersetzte-verbindungen)

Fehler, Abbruch oder Prozessende nach dem Versuch-Commit hinterlassen einen
versuchten oder unklaren Vorgang. Eine fehlende Antwort kann eine entfernte
Wirkung haben. Nur unterstützte Vorgänge ohne Löschen können mit exakter
sichtbarer Übereinstimmung beider Dienste, Identität, Eignung und gleicher
Konfiguration/Generation abgeschlossen werden. Die Prüfung schreibt nichts.
Sonst bleibt der Eintrag in Quarantäne und sein Vergleichsstand, seine
Freigaben, Abwesenheitszähler der Zuordnung und Beobachtungen bleiben geschützt. Unabhängige Einträge
brauchen eigene aktuelle Prüfungen. Nach einem Fehler lädt der Worker den
gespeicherten Zustand neu und verwirft ungespeicherte Veränderungen.

Fehlt der Eintrag in einer vollständigen Tandoor-Listenabfrage, gilt für die
automatische Wiederherstellung die gespeicherte Frist für Detailabfragen. Das
gilt auch für Schreibvorgänge ohne gespeicherte Zuordnung. Bei anhaltender
Abwesenheit enden die Detailabfragen nach 24 Stunden. Der offene Vorgang bleibt
in Quarantäne. Taucht der Eintrag in der Listenabfrage wieder auf, ist ein neuer
Vergleich mit dem protokollierten Ergebnis möglich. Manuell gestartete Prüfungen
verwenden weiterhin aktuelle Nachweise.
[Abfrageverhalten und Nachweisgrenzen](COMPATIBILITY.de.md#deletion-evidence-boundary)

Das Dashboard zeigt anhand dauerhafter offener Versuche Teilfortschritt auch
ohne gespeicherten Fehlertext. Der letzte volle Erfolg bleibt historisch. Ein
offener Versuch blockiert Quellenänderung. Stilllegung widerruft keine laufende
Anfrage, löst keine Ungewissheit und gibt keinen neuen Versuch frei. Ein
ungeklärtes REMOVE/DELETE bleibt ungeklärt. Abwesenheit, abgeschnittene
Historie oder HTTP 404 reichen dafür nicht. Auch eine bestätigte Entfernung
braucht Nachprüfung. Eine manuelle Übersteuerung ist nicht verfügbar.

Geht nur die Antwort nach lokalem Commit verloren, gilt der gespeicherte Slot.
Neue Versuche ersetzen nur abgeschlossene Slots. Prozesstests prüfen Abbrüche
vor und nach Reservierung, Versuch, Zustellung, Verifikation und Commit. Die
lokale Haltbarkeit stützt sich auf FULL-synchrones WAL. Die Dienste bieten
keine atomare entfernte Zustandsprüfung mit Schreiben. Beobachtete Gleichheit
gilt für den Prüfzeitpunkt und beweist keine exakt einmalige Zustellung.

Ein geprüfter moderner Konflikt kann ohne offenen Vorgang einen neuen
Vorgang mit fortgeführter Digest-Kette erhalten. Abgelaufene oder ungültige
Freigaben können nur erneuert werden, wenn alle verbleibenden Entscheidungen
unbenutzt und ohne Journalvorgang sind. Originale bleiben in
`retained.approval_history` verschlüsselt (20 Erneuerungen oder 256 KiB je
Identität, ohne Löschung). Erneuerung und Historie speichern gemeinsam.
Quarantäne kann dauerhaft bleiben. Globale Anmeldefehler, ungültige Daten,
Eigentumskonflikte und teilweise ungültige Freigaben können betroffene
Verbindungen pausieren. Zeitablauf ersetzt keine Nachweise.
[Prüfungen in der Oberfläche](USER_GUIDE.de.md#sichere-hinweise-bei-konflikten-und-unklaren-vorgängen)

## Speicherversion 5 und Neuinstallation

Speicherversion 5 nutzt Verbindungs-, C2a- und Eigentumstabellen. Die produktiven Eigentumstabellen sind:

```sql
CREATE TABLE ownership_assignments (identity_key TEXT PRIMARY KEY NOT NULL, ciphertext BLOB NOT NULL);
CREATE TABLE sync_intents (identity_key TEXT PRIMARY KEY NOT NULL, owner_key TEXT NOT NULL,
    revision INTEGER NOT NULL, ciphertext BLOB NOT NULL);
CREATE INDEX sync_intents_owner ON sync_intents(owner_key);
```

Identitätsschlüssel verwenden getrennte HMAC-Bereiche `ledger.item.v1` und
`ledger.destination.v1`. Der Besitzerindex nutzt `ledger.owner.v1`.
Konfiguration und Vorgänger-Digest nutzen `sync.configuration.v1` und
`sync.history.v1`. Zähler, verknüpfbare Schlüssel und Fernet-Zeitstempel
bleiben sichtbar. Die verschlüsselten Formate sind Version 1, mit streng
geprüften Feldern und wechselseitigen Beziehungen. Grenzen sind 50.000
Reservierungen und Journalslots sowie 2.000 alte Inhaber pro Identität.
Kapazitätsende sperrt weitere Änderungen ohne Historienverlust.

Beta.7 startet auf einem neuen Daten-Volume. Bewahre das vollständige alte
Volume, sein Image und die Konfiguration für einen Rollback auf. Eine lokale
Wiederherstellung macht entfernte Schreibvorgänge nicht rückgängig.
[Neuinstallation und Rollback](MAINTENANCE.de.md#neuinstallation-für-020-beta7)

<a name="item-reactivation"></a>

## Wiederaufnahme für einzelne Artikel

Bei einem fehlenden Gegenstück oder einer archivierten Zuordnung bleiben
Besitzer und Quellreservierung erhalten. Erst ein sichtbar gelesener
Tandoor-Artikel liefert den Ausgangsstand aus Name, Menge, Einheit und
Erledigungsstatus. Eine spätere Änderung am offenen Artikel oder das
beobachtete erneute Öffnen kann das Hinzufügen erlauben. Bekannte Änderungen
bei Zugang, Auswahl oder Konfiguration erfordern neue Nachweise. Im Archiv
kann der Besitzer das Wiederaufnehmen eines unveränderten offenen Artikels
bestätigen. Beide Wege verwenden dieselben Eigentums- und Schreibprüfungen.

Das Journal reserviert eine neue UUID4 und erhält die Vorgängerzuordnung samt
dem genauen letzten abgeschlossenen Vorgang. Die vorherige UUID bleibt
geschützt. Erst nach geprüfter Rücklesung wird die neue UUID für denselben
Tandoor-Eintrag und dieselbe Verbindung aktiv. Pro Inhaber bleiben bis zu 50
Vorgänger und 256 KiB Verlauf verschlüsselt erhalten. Am Limit bleibt der
Artikel pausiert. Ein Wechsel auf dieselbe Bring!-Liste ist gesperrt, wenn
dabei eine geprüfte aktive UUID verloren ginge.

## Erhaltene C1/C2a/C2b1-Schnittstellen

C1 `read_snapshot`, `evaluate_ownership` und `ownership_preflight` bleiben
besitzergebundene Diagnosen mit lokalem HMAC, Dokument-/Katalogbindung und
60 Sekunden Frist ab vor dem Lesen. `authorizes_remote_writes` bleibt
`False`. `reserve_claims` und `release_claims` lehnen ab. Reine
Verwaltungsänderungen können den Bericht veralten lassen. Langfristiges
produktives Eigentum verwendet diese Bindung nicht.

Die alten `OwnershipLedger`-Methoden behalten Vorschlag, Reservierung,
Versuch, Ungewissheit, Abschluss, Ungültigkeit und Aufgabe als Nachweise.
Erworbene Sperren bleiben dauerhaft. Nur nicht erworbene Vorschläge lassen
sich aufgeben. Der `complete_local`-Digest belegt lokalen Abschluss.
Tabellen, verschlüsselte Version 1 und Statusgraph bleiben geprüft.

`ConnectionLedgerCoordinator.reserve_with_labels` demonstriert atomare
Namen/Reservierung intern. Verschachtelte öffentliche Transaktionen,
Autocommit und manuelles BEGIN werden abgewiesen. Die Produktion nutzt
dauerhafte Reservierung und Versuchsprotokoll in demselben Ledger/Vault.

## Verbindungsverwaltung und geprüfte Archive

Abläufe stehen in der [Benutzeranleitung](USER_GUIDE.de.md#zuordnungen-prüfen-und-archivieren).
Pro Gruppe werden bis zu 20 Identitäten geprüft. Frische Leseanfragen bei
Prüfung und Bestätigung liegen vor einer Alles-oder-nichts-Transaktion.
Sie bindet Besitzer, Sitzung, Verbindung, exakte Menge, Identität,
Konfiguration und Ablauf. Beide Identitäten bleiben geschützt. Archive
schreiben keine entfernten Daten. Offene Versuche, offene Abstimmung und
Eigentumskonflikte blockieren Archivierung.

<a name="reviewed-destinationaccount-replacement"></a>

Pro Verbindung sind höchstens 10.000 archivierte Zuordnungen zulässig. Am Limit wird weiteres Archivieren blockiert; die vorhandene Historie bleibt erhalten.

## Geprüfter Ziel- oder Kontowechsel

Die Transaktion prüft Aktivierungsnachweis und Originalrevision, erstellt
einen neuen Nachfolger, reserviert zulässige Identitäten und pausiert den
Vorgänger dauerhaft. Verschlüsselte Metadaten verknüpfen beide. Archivierte
Quell-IDs bleiben ausgeschlossen. Alte Ziele bleiben auch bei leeren Quellen
reserviert. Beim Kontowechsel derselben Liste erlaubt nur die Nachfolgerkette
eine gemeinsame Reservierung. Beim Wechsel ändert die Bridge keine Artikel in Tandoor oder Bring!.

`retained.handoff` enthält genau `to` und `completed_intent`. Letzteres ist
null oder der gesamte abgeschlossene Originaleintrag samt geprüfter
UUID, Revision, Verbindung und Besitzer. Sein alter Live-Slot wird erst
in derselben Transaktion freigegeben, die den Eintrag erhält. Ungeklärte
und C2a-Sperren blockieren. Prüfungen folgen nur verbundenen, zyklenfreien
Nachfolgern desselben Besitzers für unarchivierte Einträge. Archive blockieren
auch beim Nachfolger. Keine Nachfolgerkette erlaubt Wiederholung.

`retained.successor_connection` bindet die historische Zielreservierung.
Ältere Builds mit Speicher 4 lehnen neue strenge Felder ab. Es gibt keine
Startmigration, Tabellen-, Versions- oder Schlüsseländerung. Ein Rollback
braucht die passende vollständige Sicherung vor dem Wechsel.
[Lebenszyklus und Grenzen](CONNECTION_STORAGE.de.md#geprüfter-ziel--oder-kontonachfolger)
