# Fehlerbehebung

[English](TROUBLESHOOTING.md) · **Deutsch**

| Problem | Lösung |
| --- | --- |
| Variable fehlt oder Port ist belegt | Verwende die bearbeitete `.env` im Compose-Verzeichnis oder lade sie in den Portainer-Stack. Setze die erforderlichen [Konfigurationswerte](INSTALL.de.md#zwei-dateien-herunterladen). Wähle bei einem Portkonflikt einen freien `BRIDGE_PORT` und passe das Ziel im Host-Proxy an. |
| Das Image lässt sich nicht herunterladen | Prüfe den exakten Tag und die unterstützten Plattformen im [öffentlichen Paket](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/pkgs/container/tandoor-bring-sync). |
| HTTP 401 | Melde dich bei Tandoor unter derselben HTTPS-Adresse an. Prüfe Cookie-Name, Domain, Pfad und Gültigkeit. Stelle sicher, dass die Bridge Tandoor über HTTPS erreicht. |
| HTTP 403 beim Absenden eines Formulars | Leite den ursprünglichen `Origin`-Header des Browsers unverändert weiter und behalte `Referrer-Policy: same-origin` der Bridge bei. Lade das Formular nach Prüfung der [Proxy-Einstellungen](REVERSE_PROXY.de.md) neu. |
| HTTP 404 oder 502 | Prüfe bei 404, ob die Route Vorrang hat und `/bring-sync` genau einmal entfernt. Prüfe bei 502 den Containerstatus und die Zieladresse im Proxy. Ein Host-Proxy nutzt Loopback und `BRIDGE_PORT`. Ein Docker-Proxy im gemeinsamen Netzwerk nutzt `tandoor_bring:8080`. |
| Verbindungen fehlen oder der Speicher lässt sich nicht öffnen | Stoppe die Bridge. Prüfe das tatsächlich unter `/data` eingehängte Volume, den Projekt- oder Stack-Namen, Dateirechte, HTTPS-Adresse und UUID. Bewahre den ursprünglichen Schlüssel auf und [spiele bei Bedarf die passende Sicherung ein](MAINTENANCE.de.md#sicherung-und-rollback). |
| Die Einrichtung gelingt, aber der Abgleich schlägt fehl | Prüfe, ob der Tandoor-Token zum angemeldeten Konto gehört und Einkaufslisten lesen und schreiben darf. Prüfe den Zugriff auf die ausgewählten Listen in beiden Diensten. Folge bei Konflikten den [sicheren nächsten Schritten](USER_GUIDE.de.md#konflikte-und-unklare-ergebnisse). |

Prüfe die letzten Abgleichaktivitäten und die Containerprotokolle in Portainer oder mit `docker compose logs tandoor_bring`. Teile bereinigte Fehlercodes und UTC-Zeitstempel. Halte Zugangsdaten, Cookies und Listeninhalte privat.
