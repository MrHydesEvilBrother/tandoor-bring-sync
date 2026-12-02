# Fehlersuche

[English](TROUBLESHOOTING.md) · **Deutsch**

| Symptom | Was du prüfen kannst |
| --- | --- |
| Compose verlangt eine Variable | Nutze die bearbeitete `.env` im selben Ordner wie `docker-compose.yml` oder lade sie in Portainers Stack-Variablen. Setze `TANDOOR_URL` und `IMAGE_TAG`. Prüfe bei Traefik Hostname und gemeinsames Netz. Exportierte Shell-Variablen können `.env` überschreiben. |
| Image lässt sich nicht abrufen | Prüfe, ob der genaue Tag in GHCR verfügbar ist. Prüfe bei privaten Images Leserechte für das Paket und `read:packages` beim klassischen Token. Melde das Werkzeug an, das das Image abruft. Portainer hat eigene Registry-Einstellungen. [Installation](INSTALL.de.md#zugriff-auf-private-images) |
| HTTP 401 | Melde dich bei Tandoor unter derselben HTTPS-Origin an. Prüfe Name, Domain, Pfad und Ablauf des Cookies. Die Brücke muss die Sitzung über HTTPS prüfen können. |
| HTTP 403 | Prüfe Origin und CSRF-Token des Formular-POSTs. Origin muss genau `TANDOOR_URL` entsprechen. Prüfe bei `null`, ob eine `no-referrer`-Regel die Einstellung überschreibt. Stelle `same-origin` wieder her und lade das Formular neu. |
| HTTP 404 | Leite `/bring-sync/` an die Brücke weiter und entferne das Präfix genau einmal. Prüfe, ob die Route vor Tandoors Auffangregel greift. |
| HTTP 502 oder Container nicht betriebsbereit | Prüfe Logs, Startkonfiguration, Netzwerkverbindung und Zielport 8080. Nutze für einen Proxy in Docker die Dienstadresse im gemeinsamen Netz. |
| Bestehende Installation wirkt leer oder kann den Speicher nicht öffnen | Stoppe die Brücke und prüfe den tatsächlichen Mount unter `/data`, den Projekt- oder Stack-Namen, das Volume und seine Rechte. Stelle bei Bedarf die passende vollständige Sicherung wieder her. Bewahre den Originalschlüssel auf. [Sicherung und Rollback](MAINTENANCE.de.md#sicherung-und-rollback) |

Nutze `docker compose logs tandoor_bring` mit deinen üblichen Projekt- und
Dateioptionen oder öffne die Container-Logs in Portainer. Der Healthcheck prüft,
ob der Prozess erreichbar ist. Prüfe bei Listen- oder Abgleichproblemen
Token-Inhaber, Lese- und Schreibrechte sowie den Zugriff auf Bring!-Konto und
-Liste mit Testlisten. Teile in Support-Anfragen nur bereinigte Diagnosedaten.
[Proxy-Referenz](REVERSE_PROXY.de.md) · [Benutzeranleitung](USER_GUIDE.de.md)
