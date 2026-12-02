# Drittanbieter-Software und Nutzungshinweise

[English](THIRD_PARTY_NOTICES.md) · **Deutsch**

Für den Projektcode gilt die [MIT-Lizenz](LICENSE). Die Brücke ist ein
unabhängiges, inoffizielles Projekt. Bring! Labs AG und die Entwickler von
Tandoor Recipes sind weder beteiligt noch Sponsor oder offizieller Support.
Namen von Diensten begründen keine Markenrechte oder Genehmigung.

Bring! wird über den inoffiziellen Python-Client `bring-api` angesprochen.
Dessen MIT-Lizenz erteilt keine Erlaubnis zur Nutzung des Dienstes über
dessen Nutzungsbedingungen hinaus. Anmeldung und private API können sich
ändern. Tandoor wird per HTTP-API angesprochen. Sein Servercode ist nicht
enthalten. Seine Lizenz und Nutzungsbedingungen gelten separat.

## Mitwirkende und Herkunft

[Tandoor Recipes](https://github.com/TandoorRecipes/recipes), seine
Mitwirkenden und [vabene1111](https://github.com/vabene1111) stellen die
Rezept- und Einkaufslisten-Anwendung bereit. Das
[README für 2.7.2](https://github.com/TandoorRecipes/recipes/blob/2.7.2/README.md)
nennt Projekt- und Sponsoring-Links. Die Brücke verteilt den Servercode nicht.

Das [README von bring-api 1.1.2](https://github.com/miaucl/bring-api/blob/1.1.2/README.md)
nennt [miaucl](https://github.com/miaucl) und [tr4nt0r](https://github.com/tr4nt0r).
Das Projekt geht auf [eliasballs Python-Implementierung](https://github.com/eliasball/python-bring-api)
zurück, einen minimalen Port von [foxriver76s Node-Implementierung](https://github.com/foxriver76/node-bring-api).
Diese Anerkennung ergänzt die unveränderten Hinweise unten. Upstream
dokumentiert den Wechsel zur neueren API. Eine stabile öffentliche
Dienstversion ist nicht unabhängig bestätigt. [Kompatibilität](docs/COMPATIBILITY.de.md)

## Python-Inventar

Versionen und Lizenzangaben wurden anhand installierter Python-3.12-
Linux-Wheels und deren Lizenzdateien geprüft. Unveränderte Originaldateien
liegen unter `docs/third-party/` und im Image unter `/app/docs/third-party/`.
Installierte Pakete behalten ihre Hinweise. `requirements.lock` enthält
Hash-Prüfungen für beide Plattformen. Originaltexte einschließlich
Copyright- und Vendor-Ausnahmen sind maßgeblich.

| Paket | Angegebene Lizenz oder Kombination | Originalhinweise |
| --- | --- | --- |
| `aiohappyeyeballs==2.7.1` | PSF-2.0 | [Wheel-Hinweise](docs/third-party/aiohappyeyeballs-2.7.1/) |
| `aiohttp==3.14.5` | Apache-2.0 AND MIT | [Wheel-Hinweise](docs/third-party/aiohttp-3.14.5/) |
| `aiosignal==1.4.0` | Apache 2.0 | [Wheel-Hinweise](docs/third-party/aiosignal-1.4.0/) |
| `attrs==26.1.0` | MIT | [Wheel-Hinweise](docs/third-party/attrs-26.1.0/) |
| `bring-api==1.1.2` | MIT | [Wheel-Hinweise](docs/third-party/bring-api-1.1.2/) |
| `cffi==2.1.1` | MIT-0 | [Wheel-Hinweise](docs/third-party/cffi-2.1.1/) |
| `cryptography==50.0.2` | Apache-2.0 OR BSD-3-Clause | [Wheel-Hinweise](docs/third-party/cryptography-50.0.2/) |
| `frozenlist==1.8.0` | Apache-2.0 | [Wheel-Hinweise](docs/third-party/frozenlist-1.8.0/) |
| `idna==3.20` | BSD-3-Clause | [Wheel-Hinweise](docs/third-party/idna-3.20/) |
| `mashumaro==3.23` | Apache-2.0 | [Wheel-Hinweise](docs/third-party/mashumaro-3.23/) |
| `multidict==7.2.1` | Apache-2.0 | [Wheel-Hinweise](docs/third-party/multidict-7.2.1/) |
| `orjson==3.13.0` | MPL-2.0 AND (Apache-2.0 OR MIT) | [Wheel-Hinweise](docs/third-party/orjson-3.13.0/) |
| `propcache==0.5.4` | Apache-2.0 | [Wheel-Hinweise](docs/third-party/propcache-0.5.4/) |
| `pycparser==3.12` | BSD-3-Clause | [Wheel-Hinweise](docs/third-party/pycparser-3.12/) |
| `typing_extensions==4.16.0` | PSF-2.0 | [Wheel-Hinweise](docs/third-party/typing_extensions-4.16.0/) |
| `yarl==1.25.1` | Apache-2.0 | [Wheel-Hinweise](docs/third-party/yarl-1.25.1/) |

`aiohttp` enthält zusätzlich zum Apache-2.0-Code die MIT-lizenzierte
llhttp-Komponente samt Hinweis. `cryptography` erlaubt Apache-2.0 **oder**
BSD-3-Clause. `orjson` führt MPL-2.0 **und** (Apache-2.0 **oder** MIT).
MPL-Dateien behalten ihre Pflichten bei Verbreitung oder Änderung.
Apache- und andere anwendbare Hinweise und Lizenztexte bleiben bei
Weitergabe zusammen mit den Artefakten erhalten.

## Container und native Komponenten

Das Image enthält Python, Debian-Pakete und deren jeweilige Lizenzen.
Debian-Hinweise liegen unter `/usr/share/doc/<package>/copyright`.
Native Wheels können Rust-/C-Bibliotheken, OpenSSL oder weitere
Plattformbestandteile bündeln. Erhalte Hinweise aus Wheels und Basis-Image.
Das Python-Inventar deckt nicht alle nativen Komponenten ab. Vor öffentlicher
Verteilung müssen Inventar, Lizenzen und Quellpflichten für amd64 und arm64
geprüft werden. Öffentliche Images brauchen separate Freigabe.
[Verteilungsgrenzen](docs/GHCR.de.md#verteilung-und-lizenzgrenzen)

Prüfe bei Updates und Plattformwechsel Paketversionen, Metadaten, Texte
und native Komponenten. PyPI-Metadaten stehen unter
`https://pypi.org/project/<distribution>/<version>/`. Open-Source-Lizenzen
des Clients bestimmen keine Dienstzugriffsrechte.

## Browserwerkzeuge für Tests

Die optionalen Browsertests und CI nutzen
[Playwright 1.62.1](https://github.com/microsoft/playwright/blob/v1.62.1/LICENSE)
unter Apache-2.0 sowie separat installiertes Chrome/Chromium mit dessen
jeweiligen Komponentenlizenzen. Diese Werkzeuge gehören weder zu den
Laufzeitabhängigkeiten noch zum Anwendungs-Image. Fixtures und Screenshots
verwenden künstliche Konten und Listen.
