# Anmeldereferenz für den Einrichtungsassistenten

[English](AUTHENTICATION_RESEARCH.md) · **Deutsch**

Die [Benutzeranleitung](USER_GUIDE.de.md) führt durch die Einrichtung.
Hier findest du die zugehörigen Schnittstellen und Anleitungen der Anbieter.
Ergebnisse von Tests mit echten Konten stehen in der
[Kompatibilitätsübersicht](COMPATIBILITY.de.md).

## Tandoor-API-Einstellungen

Der offizielle [Tandoor-Router](https://github.com/TandoorRecipes/recipes/blob/develop/vue3/src/apps/tandoor/main.ts)
definiert `/settings` mit Unterroute `api`.
[ApiSettings.vue](https://github.com/TandoorRecipes/recipes/blob/develop/vue3/src/components/settings/ApiSettings.vue)
verwaltet Tokens. [AccessTokenEditor.vue](https://github.com/TandoorRecipes/recipes/blob/develop/vue3/src/components/model_editors/AccessTokenEditor.vue)
setzt den anfänglichen Umfang auf `read write`. Der Assistent baut
`/settings/api` aus der konfigurierten öffentlichen Tandoor-Origin.
Er verwendet keinen frei eingegebenen Host. Ältere oder angepasste
Installationen können andere Routen haben. Sitzung und Einkaufslisten-API
müssen mit der eingesetzten Tandoor-Version geprüft werden.

Die Token-Prüfung bestätigt denselben Benutzer und lesbare Einkaufslisten.
Schreibrechte müssen in Tandoor eingerichtet werden. Die Vorschau führt keinen
Testschreibzugriff aus. Andere Client-Anmeldungen in der
[offiziellen Dokumentation](https://docs.tandoor.dev/features/authentication/)
ersetzen das bestehende Sitzungscookie der Weboberfläche nicht.

## Bring!-Anmeldung über andere Anbieter

Die offizielle [Hilfe zu weiteren Geräten](https://www.getbring.com/help-center-main-categories/further-devices)
beschreibt die Anmeldung über Profil-E-Mail und separates Passwort bei
Apple-Konten und nennt das Fehlen einer öffentlichen API. Die
[Profilhilfe](https://www.getbring.com/help-center-main-categories/profile-settings)
beschreibt Ändern und Wiederherstellen des Passworts und dieselbe Konto-E-Mail
über Anmeldewege hinweg. Der [Apple-Watch-Artikel](https://www.getbring.com/blog-posts/bring-shopping-list-for-apple-watch)
beschreibt E-Mail-Zugriff nach Passwort-Einrichtung für Google und Facebook.

Für diese Bridge wurde keine unterstützte öffentliche delegierte Anmeldung
über Google, Apple oder Facebook bestätigt. Bring!s eigene Anmeldung erteilt
einem beliebigen OAuth-Client keinen API-Zugriff. Die Bridge nutzt daher kein
OAuth, keine Anbieteranmeldung, keine abgefangenen Zugangsdaten oder Cookies
und keine Browserautomation gegen Bring! oder die Anbieter. Browsertests
verwenden nur die lokale Testanwendung mit simulierten Diensten.

Drei Hilfekarten führen zur Mobil-App, genauen Bring!-Profil-E-Mail und
Passwort-Einrichtung oder -Wiederherstellung. Die Apple-Hilfe nennt
Relay-Adressen und Weiterleitung. Einstellungen können je nach App-Version
abweichen. Die Oberfläche nennt alternative Wege und offiziellen Support.
Die gewohnte Anmeldung in Bring! bleibt nutzbar. Gib in der Bridge nur
das separate Bring!-Passwort ein. Die inoffizielle API unterliegt Änderungen
und den geltenden Nutzungsbedingungen.

Deutschsprachige Hilfe:
[Profil und Einstellungen](https://www.getbring.com/help-center-main-categories/profil-und-einstellungen) ·
[Weitere Geräte](https://www.getbring.com/help-center-main-categories/weitere-gerate).
Die Anwendung bindet keine Inhalte oder Grafiken dieser Seiten ein.
