# Benutzerhandbuch

[English](USER_GUIDE.md) · **Deutsch**

## Verbindung einrichten

Melde dich bei Tandoor an und öffne `/bring-sync/` auf derselben HTTPS-Website. Verwende zunächst Testlisten.

1. Erstelle in den API-Einstellungen von Tandoor einen persönlichen Token mit Lese- und Schreibrechten für Einkaufslisten. Der Assistent prüft das Konto und den Listenzugriff. Schreibrechte werden erst beim Abgleich benötigt.
2. Gib die E-Mail-Adresse aus deinem Bring!-Profil und dein Bring!-Passwort ein. Wenn du dich mit Google, Apple oder Facebook anmeldest, folge den Schritten im Assistenten, um ein Bring!-Passwort für dasselbe Konto festzulegen. Verwende genau die Adresse aus dem Profil, gegebenenfalls auch eine Apple-Relay-Adresse.
3. Wähle eine oder mehrere Tandoor-Listen, Artikel **Ohne Listenzuordnung** oder beides. Lege fest, ob nur deine eigenen oder alle für dich sichtbaren Artikel abgeglichen werden. Wähle eine Bring!-Liste als Ziel.
4. Prüfe die Vorschau und bestätige sie. Die Vorschau verändert keine der Listen. Wenn sich die Listen vor der Bestätigung ändern, prüfe die neue Vorschau. Die Einrichtung verfällt nach 60 Minuten oder bei einem Neustart der Bridge.

### Mehrere Haushalte in einem Tandoor-Bereich

Jede Person verwaltet ihre eigenen Verbindungen. Tandoor zeigt Listennamen im gesamten Bereich an und bestimmt über Haushalte und weitere Zugriffsregeln, welche Artikel sichtbar sind. Nutze pro Haushalt eine eigene Tandoor-Liste und eine eigene Bring!-Zielliste, um Überschneidungen zu vermeiden. [Listensichtbarkeit in Tandoor](https://github.com/TandoorRecipes/recipes/issues/4986)

Eine Bring!-Zielliste kann kontenübergreifend nur zu einer aktiven Verbindung gehören. Das gilt auch für geteilte Listen. Wenn eine Verbindung alle sichtbaren Artikel abgleicht, sind überlappende Tandoor-Quellen gesperrt. Mehrere Personen können dieselbe Quelle wählen, wenn sie nur eigene Artikel abgleichen, unterschiedliche Bring!-Ziele verwenden und keine Konflikte mit vorhandenen Artikelzuordnungen bestehen.

## Was wird abgeglichen?

| Vorgang | Richtung |
| --- | --- |
| Neue offene Artikel und Änderungen an Name, Menge oder Einheit | Tandoor → Bring! |
| Abhaken und erneutes Öffnen verknüpfter Artikel | Beide Richtungen |
| Neue Artikel und Freitextänderungen in Bring! | Bleiben in Bring! |
| Automatisches Entfernen | Standardmäßig aus. Nur von Tandoor nach Bring! verfügbar. |

Die Bridge lässt unverknüpfte Bring!-Artikel unverändert. Ein Eintrag, der in mehreren gewählten Tandoor-Listen steht, wird einmal abgeglichen. Verschiedene Einträge mit gleichem Namen können mehrfach erscheinen. Die Bridge prüft Änderungen im Hintergrund, üblicherweise etwa einmal pro Minute. Große Listen, langsame Dienste und unvollständige Antworten können den Abgleich verzögern oder pausieren. Verwende für dieselben Listen keine weiteren Synchronisierungen.

### Optionales Entfernen

Aktiviere das Entfernen von Tandoor nach Bring! nur, wenn du das Risiko akzeptierst, dass ein Zugriffsverlust in Tandoor wie eine Löschung aussehen kann. Die Option lässt sich bei der Einrichtung oder unter **Tandoor-Quellen bearbeiten** ein- und ausschalten. Bestätige anschließend die Vorschau.

Die Bridge wartet mindestens zehn Minuten und prüft den fehlenden Artikel zu Beginn und am Ende dieses Zeitraums. Das gilt auch nach einem Neustart. Taucht der Artikel wieder auf, schlägt der Zugriff fehl oder ändert sich die Quellenauswahl, bricht das vorgesehene Entfernen ab. Nur der verknüpfte, weiterhin offene und unveränderte Bring!-Artikel darf entfernt werden. Erledigte, bearbeitete, archivierte und unverknüpfte Artikel bleiben erhalten. Unklare Ergebnisse müssen geprüft werden. Probiere die Option zunächst mit Testlisten aus.

## Verbindungen verwalten

Unter **Meine Verbindungen** findest du Listen, Status und die letzten Abgleichaktivitäten.

- **Weitere Verbindung hinzufügen** verbindet andere Listen mit gespeicherten oder neuen Zugangsdaten.
- **Tandoor-Quellen bearbeiten** passt die Auswahl an. Ziel und Verlauf bleiben erhalten, ebenso der Schutz bereits verknüpfter Artikel aus abgewählten Quellen. Ungeklärte Änderungen können die Bearbeitung blockieren.
- **Zugangsdaten erneuern** aktualisiert Token, Passwort oder beides für dieselben Konten. Prüfe die Vorschau und bestätige sie innerhalb von fünf Minuten. Die Bridge prüft den Listenzugriff. Zuordnungen und ungeklärte Änderungen bleiben erhalten.
- **Bring!-Konto oder Liste ersetzen** ermöglicht einen Wechsel nach Vorschau und Bestätigung. Die bisherige Verbindung wird stillgelegt. Die neue startet ohne automatisches Entfernen. Das alte Ziel bleibt reserviert. Gleiche Namen stellen keine Verknüpfungen wieder her. Prüfe deshalb, ob Duplikate entstehen können.
- **Verbindung trennen und vorher prüfen** beendet den Abgleich und entfernt die aktiven lokalen Zugangsdaten. Die Listen bleiben bestehen. Eine bereits laufende Änderung kann noch abgeschlossen werden. Widerrufe ungenutzte Tokens in Tandoor.

## Konflikte und unklare Ergebnisse

Öffne **Sichere nächste Schritte** bei der betroffenen Verbindung und folge der angebotenen Prüfung.

| Situation | Vorgehen |
| --- | --- |
| Widersprüchliche Änderungen oder neue Unterschiede beim Einrichten oder erneuten Verbinden | Prüfe die betroffenen Artikel und bestätige nur die gewünschte Änderung. Du kannst Inhalt und Status aus Tandoor oder nur den Erledigt-Status aus Bring! übernehmen. Texte aus Bring! lassen sich nicht nach Tandoor übernehmen. |
| Eine frühere Änderung ist möglicherweise angekommen | Wähle, falls angeboten, **Ursprüngliches Ergebnis prüfen**. Die Bridge liest beide Listen und kann ein übereinstimmendes Ergebnis für unterstützte Vorgänge ohne Löschung bestätigen. Ein fehlender Artikel bestätigt keine Löschung. Wiederhole keine Änderung mit unklarem Ausgang. |
| Eine andere Verbindung schützt den Artikel oder die Liste | Prüfe die Listenauswahl. Bitte die Administration um Hilfe, falls die andere Verbindung jemand anderem gehört. |
| Der verknüpfte Bring!-Artikel fehlt | Der Tandoor-Artikel bleibt erhalten. Der Abgleich für diese Zuordnung pausiert. Ändere bei einem offenen Artikel Name, Menge oder Einheit oder öffne ihn erneut, nachdem die Bridge ihn als erledigt erkannt hat. |
| Ein Artikel ist archiviert | Das Archivieren einer Zuordnung verändert keine Liste. Für offene Tandoor-Artikel gelten dieselben Regeln zur Wiederaufnahme wie bei pausierten Artikeln. Alternativ kannst du unter **Archivierte Zuordnungen** den **Abgleich fortsetzen** und die Vorschau prüfen. Ein früherer sichtbarer Artikel, eine Namenskollision oder eine ungeklärte Änderung kann das Hinzufügen verhindern. |

Bestätige die Prüfung vor Ablauf der Frist und wiederhole sie, wenn sich die Daten ändern. Während des Abgleichs können gleichzeitig Änderungen in den Diensten stattfinden. Prüfe beide Listen und wende dich an die Administration, wenn sich das Ergebnis nicht klären lässt. Das Trennen oder erneute Einrichten einer Verbindung macht keine Änderungen rückgängig und klärt keine offenen Vorgänge.

Bei Zugriffs- und Abgleichproblemen hilft die [Fehlerbehebung](TROUBLESHOOTING.de.md).
