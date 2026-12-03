# Kompatibilität und Testgrenzen

[English](COMPATIBILITY.md) · **Deutsch**

Hier findest du Rückmeldungen aus dem Betrieb, die verwendeten Schnittstellen
und den Umfang der automatisierten Tests mit simulierten Diensten.

| Komponente | Version oder Referenz | Nachweis und Grenzen |
| --- | --- | --- |
| Tandoor Bring Sync | [Paketversion](../selfservice/VERSION) | Die [Benutzeranleitung](USER_GUIDE.de.md) beschreibt unterstützte Abläufe und Grenzen. |
| Tandoor Recipes | Frühere Betreiber-Referenz **2.7.2** und [Praxistest mit **2.7.8**](#operator-validation) | Gemeldet sind Sitzungsprüfung, Einrichtung, Bring!-Anmeldung, Listenauswahl, erste Tandoor → Bring!-Ergänzungen und das Setzen und Entfernen von Haken in beiden Apps mit Testlisten. Die Installation wurde nicht unabhängig untersucht. |
| Tandoor REST-API | Unversionierte `/api/`-Routen in 2.7.2 | Der [Router](https://github.com/TandoorRecipes/recipes/blob/2.7.2/cookbook/urls.py) registriert die Endpunkte unten. OpenAPI nutzt `TANDOOR_VERSION`. Die [Versionsdatei](https://github.com/TandoorRecipes/recipes/blob/2.7.2/cookbook/version_info.py) im Quellcode ist ein Build-Platzhalter. Ein eigener Live-API-Versionswert ist nicht bestätigt. |
| Inoffizieller Bring!-Python-Client | **`bring-api==1.1.2`** | Festgelegt in den Abhängigkeiten und verifiziert über [Upstream-README](https://github.com/miaucl/bring-api/blob/1.1.2/README.md) und Wheel-Metadaten. |
| Bring!-Dienst-API | Inoffiziell, ohne unabhängig bestätigte öffentliche stabile Version | Die Paketversion bezeichnet den Client. Anmeldung, Endpunkte und Historie können sich unabhängig ändern. |

## Implementierte Tandoor-Aufrufe

| Endpunkt | Zweck |
| --- | --- |
| `GET /api/user-preference/` | Sitzung und Token-Inhaber über eine eindeutige numerische ID prüfen. |
| `GET /api/shopping-list/` | Lesbare Listen und Namen abrufen, Folgeseiten prüfen und Vorschau/Aktivierung absichern. |
| `GET /api/shopping-list-entry/` | Einträge, Folgeseiten und Identität prüfen, nach Liste und Eigentümer filtern. Bei möglicherweise gekürzten 1.000 Einträgen abbrechen. |
| `GET /api/shopping-list-entry/{id}/` | Sichtbarkeit eines bekannten Eintrags prüfen. HTTP 404 kann bei Zugriffsfiltern auftreten. |
| `PATCH /api/shopping-list-entry/{id}/` | Erledigung beim Abgleich ändern. |
| `DELETE /api/shopping-list-entry/{id}/` | Für den Abgleich deaktiviert. |

Berechtigungen, Folgeseiten und Antwortformate werden mit simulierten Diensten
getestet. Persönliche Tokens müssen dem aktuellen Nutzer gehören und
Einkaufslisten lesen und schreiben dürfen. Einrichtung und Vorschau prüfen
keinen Schreibzugriff durch einen Testartikel. Für Tandoor 2 gilt der Link
`/settings/api`. Ältere oder angepasste Installationen können andere Wege
zu den API-Einstellungen haben.

## Bring!-Funktionen und Herkunft

Die Bridge nutzt Anmeldung, Listenauswahl, Momentaufnahmen und UUID-basierte
`batch_update_list`-Aufrufe zum Hinzufügen, Erledigen und Entfernen. Laut
[Upstream-Hinweisen](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#credits)
zweigte der Client nach dem 11. Februar 2024 zur neueren API ab. Die
[Batch-Dokumentation](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#manipulating-lists-with-batch_update_list)
beschreibt den neueren Endpunkt und UUID-Operationen. Daraus folgt keine
öffentliche API-Version oder Genehmigung durch Bring! Labs AG.

Listen-UUIDs identifizieren geteilte Ziele kontenübergreifend. Bring!-Freitext
kann strukturierte Tandoor-Felder für Lebensmittel, Menge und Einheit nicht
zuverlässig erzeugen. Gekürzte Kaufhistorie und unklare Schreibantworten
unterliegen den Konflikt- und Wiederherstellungsregeln. Die Anbieterhilfen
führen zum separaten Bring!-Passwort. [Anmeldereferenz](AUTHENTICATION_RESEARCH.de.md)

<a name="operator-validation"></a>

## Betreiberabnahme und Offline-Migration

Für die getestete Ausgangsbasis meldete der Betreiber mit Tandoor 2.7.8 eine
erfolgreiche Neuinstallation aus vorgebautem Image, Compose-Datei und `.env`,
Abgleich in beide Richtungen, Erneuerung eines Tandoor-API-Tokens und gesunde
Web- und Worker-Endpunkte. Eine separate Offline-Prüfung bestätigte auf einer
isolierten Kopie den Übergang von Speicherformat 5 auf 6. Wiederholung mit
derselben Instanz-ID gelang, eine falsche Instanz-ID wurde abgewiesen. Für
Betrieb, Datensicherung und Rückkehr zum früheren Speicherstand gelten die
[Wartungshinweise](MAINTENANCE.de.md).

Die Meldung stammt aus einer Installation. Bring!-Zugangsdaten-Erneuerung,
Mehrnutzerbetrieb, Live-Abgleich auf dem übernommenen Volume und vollständiger
Betriebsrollback waren nicht Teil dieser Abnahme. Für den neuen Release-SHA
und seine Image-Digests ist eine eigene Prüfung erforderlich.

## Weitere gemeldete und automatisierte Prüfungen

- Frühere Betreiberprüfungen mit Testlisten decken die oben genannten
  Abläufe ab. Es gab keinen unabhängigen Produktionszugriff.
- Offline-Tests prüfen verschlüsselten Start, Neustart und Transaktions-Rollback,
  Eigentumskollisionen, unabhängige Worker-Fehler, Abgleich, Konflikt und
  Entfernen sowie Sitzung, Origin, CSRF und erneute Aktivierungsprüfungen.
  Chromium sendet echte HTML-Formulare gegen eine lokale Testanwendung.
- Lokale Containerprüfungen decken Build mit festen Abhängigkeiten,
  Compose, Betrieb ohne Root, schreibgeschütztes Image, reduzierte Rechte,
  Persistenz und Neustart mit entbehrlichem Volume ab.
- Live-Nachweise fehlen hier für Freigaben und Überschreiben,
  unklare Antworten, Konfliktlösung, Listenüberschneidung, parallele
  Verbindungen, alle TLS-Proxyvarianten und weitere Upstream-Versionen.

Halte bei Praxistests Revision, Dienstversionen, Proxy, Szenario und Ergebnis
fest. Halte Zugangsdaten und Cookies privat.

Erneute Verbindung nutzt UUID-basierte Bring!-ADD/COMPLETE-Aufrufe mit
`itemId` und `spec`. Das Ergebnis jedes freigegebenen Schreibens wird gelesen
und exakt verglichen. Kann die API die bestätigten Werte für Name, Menge oder
Erledigung nicht herstellen, pausiert der Abgleich ohne neue Übernahme oder
Wiederholung. Fehlende Kaufhistorie ist kein Löschbeleg.

Ungültige Freigaben bleiben verschlüsselt markiert. Alte pausierte Freigaben
werden vor weiteren Netzwerkzugriffen markiert. Rückkehr zu früheren Werten
reaktiviert nichts. Eine neue Bestätigung verlangt frische Daten, ausschließlich
unversuchte Restentscheidungen und keinen Journalvorgang für diese Identitäten.
Die alte Freigabe bleibt im verschlüsselten Eigentumsverlauf. Nach einem
dauerhaft verbrauchten Versuch kann nur exakte sichtbare Gleichheit ohne
weiteres Schreiben abschließen. Offline-Tests prüfen unter anderem Ablauf,
Neustart, fehlende oder geänderte Zustände, Teilfortschritt, Historie und
Revisionsprüfung. Die Dienste bieten kein entferntes atomisches Compare-and-swap.

<a name="deletion-evidence-boundary"></a>

## Grenzen von Löschbelegen

In Tandoor **2.7.2**, Commit
[`d0a5878`](https://github.com/TandoorRecipes/recipes/blob/d0a587832523a3e561932ce649c018b535fd43b5/cookbook/views/api.py#L2338),
filtert `ShoppingListEntryViewSet.get_queryset` nach Bereich,
Ersteller/Haushalt sowie Rezept- und Essensplansichtbarkeit auch bei Details.
Der Filter für kürzlich erledigte Einträge und die Obergrenze von 1.000 Einträgen
gelten für die Sammlung. Ein weggefilterter Eintrag kann bei der Detailabfrage mit
HTTP 404 antworten. Gültiger Token und lesbare Listen belegen keinen
fortgesetzten Zugriff auf Artikel oder Rezepte.

Die Einkaufslisten-API bietet in 2.7.2 und im geprüften Entwicklungsstand eine
seitenweise Listenabfrage und Einzelabfragen. `updated_after` schränkt die
bereits nach Sichtbarkeit gefilterte Sammlung weiter ein. `bulk` schreibt per
POST. Beide bieten weder Sammelabfragen für Einzeldetails noch Löschbelege oder
Benachrichtigungen über Sichtbarkeitsänderungen.
Die Bridge fragt weiterhin die vollständige Liste ab. Bei einem zugeordneten
Eintrag, der in der vollständigen Liste fehlt, enden reguläre Detailabfragen
24 Stunden nach der ersten Prüfung. Ältere gespeicherte Wiederholungsdaten
verwenden den letzten erfassten HTTP 404 als Fristbeginn. Änderungen an
Einzelberechtigungen, die sich nur am Detailendpunkt zeigen und weder in der
Liste noch beim Verbindungszugriff erkennbar sind, bleiben bei ausgesetzten
Detailabfragen unerkannt.
[Implementierung der Tandoor-Einkaufslisten-API](https://github.com/TandoorRecipes/recipes/blob/22b5841a7828f56c75b32567c45f50bd6c46acbc/cookbook/views/api.py#L2320-L2423)

Bei der automatischen Prüfung eines offenen Schreibvorgangs gilt dieselbe
gespeicherte Frist, auch wenn noch keine Zuordnung besteht. Fehlt der Eintrag
oder läuft die Frist ab, bleibt der Vorgang in Quarantäne. Wenn der Eintrag in
der Listenabfrage wieder auftaucht, kann die Bridge dessen aktuellen Stand mit
dem protokollierten Ergebnis vergleichen. Manuell gestartete Wiederherstellungs-
und Eigentumsprüfungen lesen bei Bedarf aktuelle Daten. Ein automatischer
Entfernungskandidat darf die Detailabfrage erst nach aktuellen Prüfungen der
Entfernungsbedingungen und Eigentumsrechte außerhalb der Frist auslösen. Andere
geschützte Schreibvorgänge erfordern weiterhin einen sichtbaren Quelleintrag und
frische Prüfungen.

Die API liefert keine ausdrückliche Löschbestätigung. Auch zwei vollständige
Lesevorgänge mit 600 Sekunden Abstand unterscheiden dauerhaften Rechteverlust
nicht von Löschen. Die optionale Vorwärtsentfernung akzeptiert dieses Risiko
mit informierter Zustimmung und nutzt die Einzelprüfungen aus der
[Benutzeranleitung](USER_GUIDE.de.md#optionales-automatisches-entfernen-tandoor--bring).
Alte automatische Löschung in beiden Richtungen ist entfallen. Bestehende
Daten und normaler Abgleich bleiben nutzbar. Alle neuen Verbindungen verwenden
moderne Quellenwahl mit ausgeschalteter Entfernung.

Tests simulieren Wartezeit, Neustart, Wiederauftauchen, verborgene Historie,
Lesefehler, Berechtigungen, Quellenwechsel, mehrere Nutzer und Verbindungen,
zeitgleiche Änderungen und unklare Antworten ohne Wiederholung. Sie nutzen
den realen SQLite-Speicher und Koordinator mit simulierten APIs.

## Wiederaufnahme einzelner Artikel

Der festgelegte Bring!-Client 1.1.2 sendet die vom Aufrufer übergebene UUID
beim Hinzufügen und liefert die UUIDs der offenen und kürzlich gekauften
Artikel. Ein Loopback-Test mit dem echten Client prüft Datenformat,
Sprachumsetzung und Rücklesung. Bring! kann mit ADD eine vorhandene UUID
aktualisieren. Die Bridge vergibt eine neue UUID, prüft beide sichtbaren
Listenbereiche auf frühere UUIDs und Namenskollisionen und übernimmt die
neue Zuordnung erst nach genauer Rücklesung. Die getrennte Behandlung
verschiedener UUIDs und ausgeblendeter Käufe muss mit entbehrlichen Listen
im Live-Dienst geprüft werden. [Dokumentation des Clients](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#manipulating-lists-with-batch_update_list)

Tandoor 2.7.x stellt Artikelwerte bereit. Die Bridge erhält weder den
Bearbeiter noch einen Ereignisverlauf. Eine Änderung, die erstmals mit
dem Verschwinden des Bring!-Artikels sichtbar wird, liefert den Ausgangsstand.
Abhaken und Öffnen zwischen Abfragen können unsichtbar bleiben. Die APIs bieten
kein bedingtes Erstellen oder einen atomaren Vergleich über beide Dienste.
Ein unklarer Versuch bleibt gesperrt und kann lesend geprüft werden.
