# Fehlersuche

[English](TROUBLESHOOTING.md) · **Deutsch**

| Symptom | Was du prüfen kannst |
| --- | --- |
| Compose verlangt eine Variable | Nutze die bearbeitete `.env` im selben Ordner wie `docker-compose.yml` oder lade sie in Portainers Stack-Variablen. Setze `TANDOOR_URL` und `IMAGE_TAG`. Prüfe bei Traefik Hostname und gemeinsames Netz. Exportierte Shell-Variablen können `.env` überschreiben. |
| Der Host-Port ist belegt | Wähle einen freien `BRIDGE_PORT` und passe das Ziel im Host-Proxy an. [Host-Port prüfen](INSTALL.de.md#host-port-prüfen) |
| Image lässt sich nicht abrufen | Prüfe, ob der genaue Tag in GHCR verfügbar ist. Prüfe bei privaten Images Leserechte für das Paket und `read:packages` beim klassischen Token. Melde Docker oder Portainer bei GHCR an, je nachdem, womit du das Image lädst. Portainer hat eigene Registry-Einstellungen. [Installation](INSTALL.de.md#zugriff-auf-private-images) |
| HTTP 401 | Melde dich bei Tandoor unter derselben HTTPS-Origin an. Prüfe Name, Domain, Pfad und Ablauf des Cookies. Die Bridge muss die Sitzung über HTTPS prüfen können. |
| HTTP 403 | Prüfe Origin und CSRF-Token des Formular-POSTs. Origin muss genau `TANDOOR_URL` entsprechen. Prüfe bei `null`, ob eine `no-referrer`-Regel die Einstellung überschreibt. Stelle `same-origin` wieder her und lade das Formular neu. |
| HTTP 404 | Leite `/bring-sync/` an die Bridge weiter und entferne das Präfix genau einmal. Prüfe, ob die Route vor Tandoors Auffangregel greift. |
| HTTP 502 oder Container nicht betriebsbereit | Prüfe Logs, Startkonfiguration und Netzwerk. Für einen Proxy auf dem Host muss der Zielport zu `BRIDGE_PORT` passen. Ein Proxy im gemeinsamen Docker-Netzwerk nutzt `tandoor_bring:8080`. |
| Bestehende Installation wirkt leer oder kann den Speicher nicht öffnen | Stoppe die Bridge und prüfe den tatsächlichen Mount unter `/data`, den Projekt- oder Stack-Namen, das Volume und seine Rechte. Stelle bei Bedarf die passende vollständige Sicherung wieder her. Bewahre den Originalschlüssel auf. [Sicherung und Rollback](MAINTENANCE.de.md#sicherung-und-rollback) |

Nutze `docker compose logs tandoor_bring` mit deinen üblichen Projekt- und
Dateioptionen oder öffne die Container-Logs in Portainer. Der Healthcheck prüft,
ob der Prozess erreichbar ist. Prüfe bei Listen- oder Abgleichproblemen
Token-Inhaber, Lese- und Schreibrechte sowie den Zugriff auf Bring!-Konto und
-Liste mit Testlisten. Teile in Support-Anfragen nur bereinigte Diagnosedaten.
[Proxy-Referenz](REVERSE_PROXY.de.md) · [Benutzeranleitung](USER_GUIDE.de.md)
