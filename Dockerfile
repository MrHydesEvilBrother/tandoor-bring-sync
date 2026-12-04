# syntax=docker/dockerfile:1@sha256:4edf897a3ffa55b89f906fc8cc78afdb3f1834cc9c7083565e611a8a7d5fe99e
FROM python:3.12-slim-trixie@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
ARG VCS_REF=unknown
ARG SOURCE_DATE_EPOCH
LABEL org.opencontainers.image.revision="${VCS_REF}"
LABEL org.opencontainers.image.licenses="MIT"
# Generated from selfservice/VERSION by release-please; verified in CI.
# x-release-please-start-version
LABEL org.opencontainers.image.version="0.2.0-beta.3"
# x-release-please-end
LABEL org.opencontainers.image.source="https://github.com/MrHydesEvilBrother/tandoor-bring-sync"
# DSA-6657-1 and DSA-6661-1. Keep the security archive and versions fixed for repeatable builds.
RUN --mount=type=secret,id=proxy_ca,mode=0444 <<'SH'
set -eu
printf '%s\n' 'deb [check-valid-until=no signed-by=/usr/share/keyrings/debian-archive-keyring.pgp] https://snapshot.debian.org/archive/debian-security/20261129T120000Z/ trixie-security main' > /tmp/trixie-security.list
set -- -o Dir::Etc::sourcelist=/tmp/trixie-security.list -o Dir::Etc::sourceparts=-
if [ -f /run/secrets/proxy_ca ]; then set -- "$@" -o Acquire::https::CAInfo=/run/secrets/proxy_ca; fi
apt-get "$@" -o APT::Update::Error-Mode=any update
apt-get "$@" install -y --no-install-recommends --only-upgrade --no-remove \
    libzstd1=1.5.7+dfsg-1+deb13u1 login.defs=1:4.17.4-2+deb13u1 passwd=1:4.17.4-2+deb13u1
rm -rf /var/lib/apt/lists/* /tmp/trixie-security.list
# ldconfig's auxiliary cache records filesystem details from the build.
rm -f /var/cache/ldconfig/aux-cache /var/log/apt/history.log /var/log/apt/term.log /var/log/dpkg.log
SH
COPY requirements.txt requirements.lock /app/
# Optional CA bundle supports development behind an inspecting HTTPS proxy.
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export PIP_CERT=/run/secrets/proxy_ca; fi; \
    python -m pip --disable-pip-version-check install --no-cache-dir --no-compile --only-binary=:all: --require-hashes -r requirements.lock \
    && python -m pip check \
    && python -m pip uninstall --yes pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip \
    && groupadd --gid 10001 bridge \
    && useradd --uid 10001 --gid 10001 --no-create-home --no-log-init bridge \
    && chage --lastday 0 bridge \
    && rm -f /etc/shadow- \
    && install -d -m 700 -o 10001 -g 10001 /data
COPY bridge/ /app/bridge/
COPY selfservice/ /app/selfservice/
COPY LICENSE THIRD_PARTY_NOTICES.md /app/
COPY docs/third-party/ /app/docs/third-party/
# Normalize source permissions even when the build context uses private file modes.
RUN chmod -R u=rwX,go=rX /app
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"
CMD ["python", "-m", "selfservice"]

