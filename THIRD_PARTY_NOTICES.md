# Third-party notices and licenses

**English** · [Deutsch](THIRD_PARTY_NOTICES.de.md)

The bridge is available under the [MIT license](LICENSE). It is independent of Tandoor Recipes and Bring! Labs AG. Tandoor's server software and Bring!'s service have separate terms. The MIT license of the unofficial Python client does not grant service access rights.

## Upstream credits

[Tandoor Recipes](https://github.com/TandoorRecipes/recipes), its contributors and [vabene1111](https://github.com/vabene1111) provide the upstream application. The bridge accesses its HTTP API.

[bring-api](https://github.com/miaucl/bring-api) credits [miaucl](https://github.com/miaucl) and [tr4nt0r](https://github.com/tr4nt0r). It derives from [eliasball's Python implementation](https://github.com/eliasball/python-bring-api), a port of [foxriver76's Node implementation](https://github.com/foxriver76/node-bring-api). See the [upstream credits](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#credits).

## Python packages

Original copyright, license and notice files are linked below and included in the container at `/app/docs/third-party/`.

| Distribution | Declared license / combination | Retained evidence |
| --- | --- | --- |
| `aiohappyeyeballs==2.7.1` | PSF-2.0 | [Wheel notices](docs/third-party/aiohappyeyeballs-2.7.1/) |
| `aiohttp==3.14.5` | Apache-2.0 AND MIT | [Wheel notices](docs/third-party/aiohttp-3.14.5/) |
| `aiosignal==1.4.0` | Apache 2.0 | [Wheel notices](docs/third-party/aiosignal-1.4.0/) |
| `attrs==26.1.0` | MIT | [Wheel notices](docs/third-party/attrs-26.1.0/) |
| `bring-api==1.1.2` | MIT | [Wheel notices](docs/third-party/bring-api-1.1.2/) |
| `cffi==2.1.1` | MIT-0 | [Wheel notices](docs/third-party/cffi-2.1.1/) |
| `cryptography==50.0.2` | Apache-2.0 OR BSD-3-Clause | [Wheel notices](docs/third-party/cryptography-50.0.2/) |
| `frozenlist==1.8.0` | Apache-2.0 | [Wheel notices](docs/third-party/frozenlist-1.8.0/) |
| `idna==3.20` | BSD-3-Clause | [Wheel notices](docs/third-party/idna-3.20/) |
| `mashumaro==3.23` | Apache-2.0 | [Wheel notices](docs/third-party/mashumaro-3.23/) |
| `multidict==7.2.1` | Apache-2.0 | [Wheel notices](docs/third-party/multidict-7.2.1/) |
| `orjson==3.13.0` | MPL-2.0 AND (Apache-2.0 OR MIT) | [Wheel notices](docs/third-party/orjson-3.13.0/) |
| `propcache==0.5.4` | Apache-2.0 | [Wheel notices](docs/third-party/propcache-0.5.4/) |
| `pycparser==3.12` | BSD-3-Clause | [Wheel notices](docs/third-party/pycparser-3.12/) |
| `typing_extensions==4.16.0` | PSF-2.0 | [Wheel notices](docs/third-party/typing_extensions-4.16.0/) |
| `yarl==1.25.1` | Apache-2.0 | [Wheel notices](docs/third-party/yarl-1.25.1/) |

`aiohttp` ships the MIT-licensed llhttp component. MPL terms apply to the covered `orjson` files. Keep applicable original notices and license texts with redistributed artifacts.

## Container components

The image also contains CPython, Debian packages and native libraries, including components present in lower image layers. Debian package notices are under `/usr/share/doc/<package>/copyright`. The [published releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases) include platform-specific source manifests and notices for Linux amd64 and arm64 in their source archives. [Obtain and verify the corresponding sources](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/blob/main/docs/CONTAINER_DISTRIBUTION.md)

Browser tests use [Playwright](https://github.com/microsoft/playwright/blob/v1.62.1/LICENSE) (Apache-2.0) and a separately installed Chrome or Chromium under its component licenses. The application image excludes these tools.
