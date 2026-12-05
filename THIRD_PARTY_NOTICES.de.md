# Drittanbieterhinweise und Lizenzen

[English](THIRD_PARTY_NOTICES.md) · **Deutsch**

Für die Bridge gilt die [MIT-Lizenz](LICENSE). Das Projekt ist unabhängig von Tandoor Recipes und Bring! Labs AG. Für die Server-Software von Tandoor und den Bring!-Dienst gelten eigene Bedingungen. Die MIT-Lizenz des inoffiziellen Python-Clients gewährt keine Nutzungsrechte am Dienst.

## Mitwirkende und Herkunft

[Tandoor Recipes](https://github.com/TandoorRecipes/recipes), die Mitwirkenden des Projekts und [vabene1111](https://github.com/vabene1111) stellen die Anwendung bereit. Die Bridge greift über deren HTTP-API darauf zu.

[bring-api](https://github.com/miaucl/bring-api) nennt [miaucl](https://github.com/miaucl) und [tr4nt0r](https://github.com/tr4nt0r) als Mitwirkende. Das Projekt geht auf [eliasballs Python-Implementierung](https://github.com/eliasball/python-bring-api) zurück, eine Portierung von [foxriver76s Node-Implementierung](https://github.com/foxriver76/node-bring-api). [Danksagung des Projekts](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#credits)

## Python-Pakete

Die Tabelle verlinkt auf die Originaldateien mit Urheberrechtshinweisen, Lizenzen und weiteren Hinweisen. Im Container liegen sie unter `/app/docs/third-party/`.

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

`aiohttp` enthält die MIT-lizenzierte Komponente llhttp. Für die betreffenden Dateien von `orjson` gelten die Bedingungen der MPL. Bewahre bei der Weitergabe die geltenden Originalhinweise und Lizenztexte zusammen mit den Dateien auf.

## Container-Komponenten

Das Image enthält außerdem CPython, Debian-Pakete und native Bibliotheken. Dazu zählen auch Komponenten in tieferen Image-Layern. Debian-Pakethinweise findest du unter `/usr/share/doc/<package>/copyright`. Die Quellarchive der [veröffentlichten Releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases) enthalten plattformspezifische Quellmanifeste und Hinweise für Linux auf amd64 und arm64. [Passenden Quellcode herunterladen und prüfen](docs/CONTAINER_DISTRIBUTION.de.md)

Die Browsertests verwenden [Playwright](https://github.com/microsoft/playwright/blob/v1.62.1/LICENSE) (Apache-2.0) sowie separat installiertes Chrome oder Chromium mit den jeweiligen Komponentenlizenzen. Diese Werkzeuge sind im Anwendungs-Image nicht enthalten.
