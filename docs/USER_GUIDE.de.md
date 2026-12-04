# Tandoor ↔ Bring! – Benutzeranleitung

[English](USER_GUIDE.md) · **Deutsch**

[Installation](INSTALL.de.md) · [Updates und Sicherung](MAINTENANCE.de.md) · [Fehlersuche](TROUBLESHOOTING.de.md)

## Verbindung einrichten und Sprache wählen

Melde dich bei Tandoor an und öffne `/bring-sync/` auf derselben HTTPS-Adresse, zum Beispiel `https://tandoor.example.invalid/bring-sync/`. Verwende für die ersten Tests separate Einkaufslisten. Jeder Nutzer sieht nur seine eigenen Verbindungen.

1. **Tandoor:** Erstelle unter `/settings/api` einen persönlichen API-Token mit Einkaufslisten-Rechten `read write` oder nutze den Link zu den API-Einstellungen im Assistenten. Der Assistent prüft dein Konto und liest die Listen, testet aber keine Schreibrechte.
2. **Bring!:** Gib die E-Mail-Adresse aus deinem Bring!-Profil und dein Bring!-Passwort ein. Wenn du dich über Google, Apple oder Facebook anmeldest, öffne oberhalb der Eingabefelder die Anleitung für deinen Anmeldedienst und lege ein eigenes Bring!-Passwort für dasselbe Konto fest. Deine gewohnte Bring!-Anmeldung bleibt unverändert. Verwende die genaue Profiladresse, gegebenenfalls auch eine Apple-Relay-Adresse. [Anmeldung im Detail](AUTHENTICATION_RESEARCH.de.md)
3. **Listen und Umfang:** Wähle eine oder mehrere Tandoor-Listen, Einträge **Ohne Listenzuordnung** oder beides. Entscheide, ob nur deine eigenen oder alle für dich sichtbaren Artikel synchronisiert werden sollen. Wähle eine Bring!-Zielliste. Bei unklaren doppelten Listennamen benenne die Liste in Bring! um und lade die Auswahl neu.
4. **Vorschau und Bestätigung:** Prüfe die ausgewählten Listen, den Umfang und die geplanten Ergänzungen. In der Vorschau werden noch keine Artikel verändert. Bestätige, um die Verbindung zu speichern. Haben sich Daten geändert, prüfe die aktualisierte Vorschau.

Über die Sprachauswahl kannst du zwischen Deutsch und Englisch wechseln. Der Einrichtungsentwurf läuft nach 60 Minuten ab. Auch ein Neustart der Bridge verwirft den Entwurf. Deine Tandoor-Sitzung muss gültig bleiben. Wurde das Formular durch einen neueren Tab ersetzt, lade es neu. Änderungen der Zugangsdaten setzen spätere Auswahlen zurück.

### Mehrere Haushalte in einem Tandoor-Bereich

Die Namen der Einkaufslisten sind für alle Mitglieder im Tandoor-Bereich sichtbar. Welche Einträge du siehst, hängt von deinem Haushalt und deinen weiteren Zugriffsrechten in Tandoor ab. Verwende pro Haushalt eine eigene benannte Quellliste in Tandoor und eine eigene Zielliste in Bring!, um Konflikte bei der Auswahl zu vermeiden. Die Listennamen bleiben im ganzen Bereich sichtbar, und Tandoor regelt weiterhin den Zugriff auf die Einträge. [TandoorRecipes/recipes#4986](https://github.com/TandoorRecipes/recipes/issues/4986)

Die Bridge sperrt eine überlappende Quellenauswahl, sobald eine der Verbindungen alle sichtbaren Artikel abgleicht. Verschiedene Nutzer können dieselbe Tandoor-Liste auswählen, wenn beide nur ihre eigenen Artikel abgleichen und unterschiedliche Bring!-Ziellisten verwenden. Die bestehenden Prüfungen zur Zuordnung einzelner Artikel gelten weiterhin. [Technische Zuordnungsregeln](OWNERSHIP.de.md)

<a name="was-funktioniert-bereits"></a>
<a name="löschungen-und-grenzen"></a>

## Was wird synchronisiert?

| Vorgang | Richtung und Grenzen |
| --- | --- |
| Neue offene Artikel sowie Änderungen an Name, Menge oder Einheit | Tandoor → Bring! |
| Haken setzen oder entfernen | In beide Richtungen bei verknüpften Artikeln |
| Neue Bring!-Artikel und Freitextänderungen | Bleiben in Bring! |
| Automatisches Entfernen | Standardmäßig aus. Bring! → Tandoor bleibt immer deaktiviert. |

Bereits vorhandene, nicht verknüpfte Bring!-Artikel bleiben unverändert. Ein Tandoor-Eintrag in mehreren ausgewählten Listen wird nur einmal synchronisiert. Verschiedene Artikel mit gleichem Namen können mehrfach erscheinen.

Die Synchronisation läuft etwa einmal pro Minute. Nutze nicht zwei Synchronisierungsdienste für dieselben Listen. Unvollständige Listenabfragen können die Synchronisation pausieren.

Fehlende Artikel werden bis zu 24 Stunden in immer größeren Abständen geprüft. Die normale Listenabfrage läuft weiter, sodass dort wieder sichtbare Artikel sofort berücksichtigt werden können. Ein fehlender Artikel ist kein Beweis für eine Löschung. Ist das Ergebnis einer vorherigen Änderung unklar, bleibt der betroffene Artikel auch nach Ende der automatischen Prüfung geschützt. Nutze bei Bedarf **Ursprüngliches Ergebnis prüfen**, sofern angeboten. [Technische Grenzen und Abfrageverhalten](COMPATIBILITY.de.md#deletion-evidence-boundary)

### Optionales automatisches Entfernen Tandoor → Bring!

Aktiviere diese Funktion nur, wenn aus Tandoor gelöschte Artikel auch in Bring! entfernt werden sollen.

1. Aktiviere die Option bei der Einrichtung oder unter **Tandoor-Quellen bearbeiten**. Bestätige den Risikohinweis und die Vorschau. Zum Abschalten entferne das Häkchen und bestätige erneut.
2. Ein Artikel muss mindestens zehn Minuten in Tandoor fehlen, mit erfolgreichen Prüfungen zu Beginn und am Ende der Wartezeit. Ein Neustart verkürzt diese Wartezeit nicht. Taucht der Artikel wieder auf, schlägt eine Zugriffsprüfung fehl oder ändert sich die Quellenauswahl, wird die Entfernung gestoppt.
3. Nur der verknüpfte, noch offene und unveränderte Bring!-Artikel darf entfernt werden. Erledigte, bearbeitete, unbeteiligte und archivierte Artikel bleiben erhalten. Unklare Ergebnisse bleiben gesperrt.

**Wichtig:** Fehlender Zugriff auf einen Artikel oder ein Rezept kann wie eine Löschung aussehen. Das lässt sich nicht zuverlässig unterscheiden. Lass die Funktion ausgeschaltet, wenn du dieses Risiko nicht eingehen möchtest.

Teste zuerst mit separaten Listen: Synchronisiere einen offenen Artikel, lösche ihn in Tandoor und prüfe Bring! vor und nach Ablauf von zehn Minuten. Wiederhole den Test mit ausgeschalteter Option und mit einem erledigten oder bearbeiteten Bring!-Artikel. Diese Artikel müssen erhalten bleiben. [Technische Grenzen und Testumfang](COMPATIBILITY.de.md#deletion-evidence-boundary)

Ältere Verbindungen mit einer einzelnen Quellliste unterstützen kein automatisches Entfernen. Über **Tandoor-Quellen bearbeiten** kannst du die Verbindung ohne Verlust der Historie aktualisieren und die Funktion bei Bedarf aktivieren.

<a name="verbindungen-und-archivierung-im-alltag"></a>

## Unabhängige Verbindungen

Unter **Meine Verbindungen** siehst du die Listen, den Status und die letzten Aktivitäten jeder Verbindung. Bei einer Verbindung öffnet sich direkt das Dashboard, bei mehreren zunächst die Übersicht.

- **Weitere Verbindung hinzufügen:** Richte separate Listen mit gespeicherten oder neuen Zugangsdaten ein. Ein Abbruch verändert keine bestehenden Verbindungen.
- **Tandoor-Quellen bearbeiten:** Ändere die Quelllisten. Zugangsdaten, Artikelumfang, Zielliste und Historie bleiben erhalten. Bereits verknüpfte Artikel aus abgewählten Quellen bleiben geschützt. Offene Konflikte oder unklare Änderungen können die Bearbeitung verhindern.
- **Namen gespeicherter Listen laden:** Ersetze bei älteren Verbindungen angezeigte Listen-IDs durch die aktuellen Namen.
- **Verbindung trennen und vorher prüfen:** Entferne die lokale Verbindung und ihre aktiven Zugangsdaten. Artikel in Tandoor und Bring! werden dadurch nicht gelöscht. Bei unklaren Änderungen ist eine zusätzliche Bestätigung erforderlich. Eine bereits laufende Anfrage kann noch abgeschlossen werden. Widerrufe nicht mehr benötigte Tandoor-Tokens bei Bedarf separat.

Eine Bring!-Liste darf nur einer aktiven Verbindung zugeordnet sein, auch wenn mehrere Nutzer beteiligt sind. Überschneidungen bei Tandoor-Quellen können ebenfalls Konflikte auslösen. Kläre Warnungen, bevor du versuchst, dieselben Artikel erneut zu verbinden. [Technische Zuordnungsregeln](OWNERSHIP.de.md)

### Zugangsdaten für dieselbe Verbindung erneuern

1. Öffne die Verbindung und wähle **Zugangsdaten erneuern**. Gib einen neuen Tandoor-API-Token, ein neues Bring!-Passwort oder beides ein. Lass die Bring!-E-Mail-Adresse frei, um das gespeicherte Login zu verwenden. Hat sich die Adresse desselben Kontos geändert, gib die aktuelle Adresse zusammen mit dem Passwort ein.
2. Prüfe und bestätige die Vorschau innerhalb von fünf Minuten. Die Bridge prüft die angemeldete Tandoor-Benutzer-ID auf der gebundenen Installation, die authentifizierte Bring!-Konto-ID und den Zugriff auf die eingerichteten Listen. Die Vorschau prüft den Lesezugriff. Der Abgleich benötigt weiterhin die entsprechenden Schreibrechte bei den Diensten.
3. Dieselbe Verbindung behält Artikel-IDs, Zuordnungen, Archive und offene Schreibvorgänge. Ein exakt sichtbares Ergebnis kann einen bestehenden Schreibvorgang nach der Erneuerung bestätigen. Unklare Ergebnisse bleiben gegen Wiederholung geschützt.

Neue Verbindungen speichern die Bring!-Konto-ID bei der Einrichtung. Prüfe bei einer Altverbindung ohne gespeicherte Konto-ID das funktionierende Bring!-Login vor dem Passwortwechsel. Verwende dafür **Zugangsdaten erneuern** mit dem aktuellen Bring!-Passwort. Ist das bisherige Passwort bereits ungültig und wurde die Konto-ID nie gespeichert, kann die Bridge die Kontinuität des Kontos nicht bestätigen. Eine übereinstimmende E-Mail-Adresse und der Zugriff auf dieselbe geteilte Liste reichen als Nachweis nicht aus.

Nach Erneuerung, Ersatz oder Trennung werden die dadurch außer Gebrauch genommenen Zugangsdaten aus den aktiven Verbindungsdatensätzen entfernt. Die für Zuständigkeit, Artikel-UUIDs, Zuordnungen, Archive und unklare Schreibvorgänge erforderliche Historie bleibt erhalten. Andere aktive Verbindungen können eigene Kopien derselben Zugangsdaten verwenden. Ältere Sicherungen und SQLite-Dateien können verschlüsselte Kopien enthalten. Widerrufe einen Tandoor-Token in Tandoor und ändere ein Bring!-Passwort in Bring!, wenn der alte Zugang unwirksam werden muss, etwa bei Verdacht auf Offenlegung. Prüfe vorher, welche anderen Verbindungen den Zugang verwenden. [Sicherung und Rollback](MAINTENANCE.de.md#sicherung-und-rollback)

### Bring!-Konto oder Zielliste ersetzen

1. Öffne die bestehende Verbindung und wähle **Bring!-Konto oder Liste ersetzen**.
2. Wähle Konto und Zielliste, prüfe die Vorschau und bestätige beide Hinweise sowie gegebenenfalls die angebotene Abgleichfreigabe. Tandoor-Zugangsdaten, Quellen und Umfang bleiben gleich.
3. Die bisherige Verbindung wird deaktiviert. Die neue Verbindung startet mit neuen Artikelzuordnungen und ausgeschaltetem automatischem Entfernen. Beim Wechsel selbst werden keine Einkaufslisten verändert. Gleiche Namen werden nicht automatisch verknüpft, sodass doppelte Artikel entstehen können.

Konflikte, unklare Änderungen, reservierte Ziellisten oder fehlender Zugriff auf das bisherige Konto können den Wechsel verhindern. Die bisherige Zielliste bleibt reserviert. Das Trennen der neuen Verbindung aktiviert die alte nicht erneut. Wende dich für eine Rückkehr zum vorherigen Stand an den Betreiber, bevor du weitere Änderungen vornimmst. [Sicherung und Rollback](MAINTENANCE.de.md#sicherung-und-rollback)

### Zuordnungen prüfen und archivieren

Eine Zuordnung verknüpft einen Tandoor-Artikel mit seinem Gegenstück in Bring!.
Fehlt dieses Gegenstück, pausiert der Abgleich für den Artikel. Der Artikel
bleibt in Tandoor, auch nach einem Neustart der Bridge. Änderst du Menge, Einheit
oder Namen eines offenen Artikels in Tandoor, kann der Abgleich weiterlaufen.
Beim Abhaken entsteht kein offener Bring!-Artikel. Wenn die Bridge den
Artikel als erledigt erfasst hat, kann der Abgleich weiterlaufen, sobald du
den Haken wieder entfernst.
Dazu musst du die Bridge nicht öffnen.

**Zuordnung abschließen** bewahrt die ursprüngliche Zuordnung im verschlüsselten
Archiv und lässt beide Einkaufslisten unverändert. Für archivierte Artikel
gelten dieselben Regeln zur automatischen Wiederaufnahme. Soll ein unveränderter
archivierter Artikel wieder abgeglichen werden, öffne **Archivierte Zuordnungen**,
wähle **Abgleich fortsetzen**, prüfe den geplanten Bring!-Artikel und bestätige.
Der Artikel muss in Tandoor offen sein. Ein sichtbarer früherer Artikel, ein
gleicher Name in Bring!, ein Konflikt mit einer bestehenden Reservierung oder ein unklarer Schreibvorgang
kann das Hinzufügen verhindern.

**Alle archivieren** prüft bis zu 20 Zuordnungen gemeinsam. Ist eine davon nicht sicher archivierbar, wird keine aus der Gruppe archiviert. Du kannst die Artikel stattdessen einzeln prüfen. Archivierte Artikel sind für sich genommen kein Fehler. [Technische Zuordnungsregeln und Grenzen](OWNERSHIP.de.md)

<a name="wenn-die-einrichtung-stockt"></a>

Bei Problemen mit der Einrichtung hilft die [Fehlersuche](TROUBLESHOOTING.de.md).

<a name="vorsicht-bei-einer-erneuten-verbindung-derselben-listen"></a>
<a name="geschützte-zuordnungen-und-unklare-vorgänge"></a>

## Sichere Hinweise bei Konflikten und unklaren Vorgängen

Öffne **Sichere nächste Schritte** in der betroffenen Verbindung und folge der angebotenen Prüfung.

| Anzeige | Nächster Schritt |
| --- | --- |
| Widersprüchliche Änderungen oder Bring!-Freitext | Öffne **Auflösung prüfen**. Wähle Tandoor-Inhalt und Erledigungsstatus oder nur den Bring!-Erledigungsstatus. Abweichender Bring!-Text kann weiterhin markiert bleiben. |
| Anfängliche Unterschiede ohne Freigabe | Prüfe die Vorschau im Quelleneditor, sofern angeboten. Bestätige, bevor du ein Überschreiben zulässt. |
| Abgelaufene oder ungültige unbenutzte Freigabe | Nutze **Unbenutzte Freigaben prüfen**, sofern angeboten. Prüfe alle noch freigabefähigen Entscheidungen erneut. |
| Unklares Ergebnis oder Quarantäne | Nutze **Ursprüngliches Ergebnis prüfen**. Die Funktion liest beide Dienste und kann einen unterstützten Vorgang ohne Löschung nur bei Übereinstimmung mit dem gespeicherten Ergebnis abschließen. Sie sendet keine neue Änderung. |
| Eigentumskonflikt oder überlappende Quellen | Prüfe deine Verbindungen und Quellenauswahl. Bitte bei geschützten oder fremden Zuordnungen den Administrator um Hilfe. |
| Pausierter oder archivierter Artikel | Ändere den Artikel in Tandoor oder entferne dort den Haken. Bei archivierten Artikeln kannst du auch **Abgleich fortsetzen** prüfen. |
| Anhaltender Fehler | Prüfe Zugriff und letzte Aktivitäten; siehe [Fehlersuche](TROUBLESHOOTING.de.md). |

Prüfungen verfallen nach fünf Minuten und müssen bei geänderten Daten wiederholt werden. Wenn eine erneute Freigabe oder Wiederherstellung nicht mehr möglich ist, wende dich an deinen Administrator. Trennen oder Neueinrichtung klären keine ungewissen Änderungen und machen bereits erfolgte Änderungen nicht rückgängig. [Technische Wiederherstellungsreferenz](OWNERSHIP.de.md#recovery-and-uncertainty)

Die Bridge bearbeitet jede Verbindung mit einem Zeit- und Anfragelimit. Bei
einem langsamen Dienst oder einer großen Liste können Aufgaben auf spätere
Durchläufe fallen. Für einen durch das Zeitlimit unterbrochenen Schreibvorgang
gelten dieselben Wiederherstellungsregeln wie bei einer verlorenen Antwort.
Die gespeicherte Absicht bleibt geschützt, bis das Ergebnis geprüft werden
kann. [Worker-Überwachung](MAINTENANCE.de.md#web-erreichbarkeit-und-worker-fortschritt)

### Abgleichdiagnose und Datenschutz

Unter **Letzte Abgleichaktivitäten** findest du aktuelle Ergebnisse und Warnungen. Administratoren können die Container-Logs in Portainer oder mit `docker compose logs tandoor_bring` prüfen. Gib nur Uhrzeit (UTC) und relevante Fehlercodes weiter, keine Passwörter, Tokens oder Einkaufslisteninhalte. [Diagnose im Detail](CONNECTION_STORAGE.de.md#bounded-diagnostic-metadata)
