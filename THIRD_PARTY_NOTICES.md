# Third-party software and service notices

**English** · [Deutsch](THIRD_PARTY_NOTICES.de.md)

This project's own code retains its existing [MIT license](LICENSE). The project is independent and unofficial: it is not affiliated with, sponsored by, endorsed by, or officially supported by Bring! Labs AG or the developers of Tandoor Recipes. Tandoor and Bring! are third-party names/services; no trademark rights or endorsement are granted here.

Bring! access uses the unofficial Python `bring-api` client. The client software's MIT license does **not** grant permission to use Bring!'s underlying service beyond its applicable terms. Authentication and private API behavior may change or stop working at any time. Tandoor is accessed over HTTP APIs; its server source is not included in this project, and its own software license/service terms remain separate.

## Upstream developer credits

[Tandoor Recipes](https://github.com/TandoorRecipes/recipes), its contributors and [vabene1111](https://github.com/vabene1111) supply the upstream recipe/shopping-list application. Attribution was checked against the [2.7.2 README](https://github.com/TandoorRecipes/recipes/blob/2.7.2/README.md), which references vabene1111's project/sponsorship links. Tandoor is accessed through its HTTP API; this bridge does not redistribute its server source.

The unofficial [bring-api](https://github.com/miaucl/bring-api) project identifies [miaucl](https://github.com/miaucl) and [tr4nt0r](https://github.com/tr4nt0r) in its [1.1.2 README](https://github.com/miaucl/bring-api/blob/1.1.2/README.md). Its credits describe derivation from [eliasball](https://github.com/eliasball)'s [Python implementation](https://github.com/eliasball/python-bring-api), itself a minimal port of [foxriver76](https://github.com/foxriver76)'s [Node implementation](https://github.com/foxriver76/node-bring-api). These credits supplement the unmodified copyright/license texts below; they do not replace them. Upstream documents the fork's divergence to non-legacy API functionality, without establishing an independently verified public stable Bring! service version; see [Compatibility](docs/COMPATIBILITY.md).

This project is not officially affiliated with, endorsed by, or supported by Tandoor Recipes, Bring! Labs AG or the referenced developers. Acknowledgment does not imply sponsorship, approval of this bridge or authorization from Bring! to use its service.

## Python inventory

The following versions and license expressions were checked against the installed Python 3.12 Linux wheel metadata and the actual license/notice files shipped with those distributions. Copies of those unmodified files are retained under `docs/third-party/` and copied to `/app/docs/third-party/` in the image; installed packages retain their own notices as well. Runtime wheel bytes for both supported architectures are hash-checked in `requirements.lock`. License texts are authoritative, including any copyright notices and vendored-code exceptions. Third-party legal texts are preserved verbatim, rather than translated.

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

`aiohttp` includes the MIT-licensed llhttp vendor component in addition to its Apache-2.0 code; its copied vendor license is included. `cryptography` permits Apache-2.0 **or** BSD-3-Clause. `orjson` declares MPL-2.0 **and** (Apache-2.0 **or** MIT); do not describe the entire dependency graph as MIT-only. MPL-covered files retain their file-level obligations if distributed or modified. Apache notices and license texts and other applicable notices must remain with redistributed artifacts.

## Container and native components

The Docker base contains Python (PSF and bundled component licenses) and Debian packages under their respective licenses, not this project's MIT license. Python's license is in the base image; Debian package copyright/license files are under `/usr/share/doc/<package>/copyright`. Native Python wheels can include additional Rust/C libraries, OpenSSL or platform components. Preserve the wheel and base-image notices. This Python inventory is not a complete native-component SBOM or redistribution certification; a platform-specific native/license inventory and source-obligation review are required before public image distribution. Public image publication has a separate authorization gate. Native inventory/source-obligation checks for both amd64 and arm64 remain outstanding before any separately approved public package distribution; see [GHCR.md](docs/GHCR.md#distributionlicense-boundary).

Recheck versions, wheel metadata, license files and native components when updating dependencies or changing platforms. Source metadata can be inspected at `https://pypi.org/project/<distribution>/<version>/`; do not infer service permissions from an API client's open-source license.

## Test-only browser tools

The optional browser check/CI uses [Playwright 1.62.1](https://github.com/microsoft/playwright/blob/v1.62.1/LICENSE) under Apache-2.0 and an independently installed Chrome/Chromium browser under its applicable component licenses. These tools are not runtime dependencies, are not bundled into the application image and do not change service-access permissions. The repository's browser fixtures and screenshots contain only synthetic account/list data.
