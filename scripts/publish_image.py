"""Single-attempt publication of a tested OCI bundle; never builds.

Called only by the manually gated workflow after fresh GitHub policy validation.
GHCR has mutable tags, not create-if-absent/CAS: serialize every supported writer
and restrict package write access to this workflow. Unknown reads fail closed.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from image_bundle import IMAGE, INDEX, SOURCE, digest, inspect, materialize

VERSION = re.compile(r'^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-beta\.(0|[1-9]\d*))?$')
REGISTRY_ERROR = re.compile(
    r': (BLOB_UNKNOWN|BLOB_UPLOAD_INVALID|BLOB_UPLOAD_UNKNOWN|DENIED|DIGEST_INVALID|'
    r'MANIFEST_BLOB_UNKNOWN|MANIFEST_INVALID|MANIFEST_UNKNOWN|MANIFEST_UNVERIFIED|'
    r'NAME_INVALID|NAME_UNKNOWN|SIZE_INVALID|TAG_INVALID|TOOMANYREQUESTS|'
    r'UNAUTHORIZED|UNAVAILABLE|UNSUPPORTED):'
)


def version_key(version):
    match = VERSION.fullmatch(version)
    if match is None:
        raise ValueError('Unsupported release version')
    major, minor, patch, beta = match.groups()
    return int(major), int(minor), int(patch), beta is None, int(beta or 0)


class Registry:
    def command(self, *args, stdin=None):
        operation = ' '.join(args[:2]) if args[0] == 'auth' else args[0]
        try:
            return subprocess.run(['crane', *args], input=stdin, capture_output=True,
                                  check=True, timeout=300).stdout
        except subprocess.CalledProcessError as error:
            message = error.stderr.decode(errors='replace').strip()
            if args[0] == 'manifest':
                ref = args[1]
                image, _, tag = ref.rpartition(':')
                host, _, repository = image.partition('/')
                if message == (f'Error: fetching manifest {ref}: '
                               f'GET https://{host}/v2/{repository}/manifests/{tag}: '
                               'MANIFEST_UNKNOWN: manifest unknown'):
                    return None
            # Registry responses and URLs can contain credentials. Emit only
            # recognized codes and fixed descriptions, never subprocess output.
            diagnostic = REGISTRY_ERROR.search(message)
            status = re.search(r'unexpected status code ([45][0-9]{2})\b', message)
            if status and (not diagnostic or status.start() < diagnostic.start()):
                reason = 'HTTP ' + status[1]
            elif diagnostic:
                reason = diagnostic[1]
            else:
                lower = message.lower()
                reason = next((description for marker, description in (
                    ('x509:', 'TLS certificate verification failed'),
                    ('tls handshake', 'TLS handshake failed'),
                    ('no such host', 'DNS lookup failed'),
                    ('connection refused', 'connection refused'),
                    ('connection reset', 'connection reset'),
                    ('timeout', 'request timed out'),
                    ('loading ', 'could not load the local OCI layout'),
                    ('permission denied', 'permission denied'),
                ) if marker in lower), 'unrecognized transport error')
            raise RuntimeError(f'Crane {operation} failed (exit {error.returncode}): {reason}') from None
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'Crane {operation} timed out after 300 seconds') from None
        except OSError:
            raise RuntimeError(f'Could not start Crane for {operation}') from None

    def login(self, username, token):
        self.command('auth', 'login', '--username', username, '--password-stdin', 'ghcr.io',
                     stdin=token.encode())

    def raw(self, ref):
        return self.command('manifest', ref)

    def version(self, ref):
        config = json.loads(self.command('config', '--platform', 'linux/amd64', ref))
        labels = config.get('config', {}).get('Labels', {})
        if (labels.get('org.opencontainers.image.source') != SOURCE or
                not re.fullmatch('[a-f0-9]{40}', labels.get('org.opencontainers.image.revision', ''))):
            raise ValueError('Alias has unknown provenance')
        result = labels['org.opencontainers.image.version']
        version_key(result)
        return result

    def tags(self, image):
        return self.command('ls', image).decode().splitlines()

    def push(self, directory, destination):
        # With one descriptor, push selects the verified index blob inside the
        # layout. --index would push the enclosing index.json and change the digest.
        self.command('push', directory, destination)

    def tag(self, source, tag):
        self.command('tag', source, tag)


def publish(archive, revision, version, tag, *, visibility, registry=None, image=IMAGE):
    registry = registry or Registry()
    version_key(version)
    if tag not in ('dev-' + revision, 'v' + version):
        raise ValueError('Only exact dev-SHA or reviewed version tags are permitted')
    public = visibility == 'public'
    if visibility not in ('private', 'public') or (public and tag != 'v' + version):
        raise ValueError('Public publication requires an exact release version tag')
    inspect([archive], revision, version, ['amd64', 'arm64'])
    with tarfile.open(archive) as stream:
        roots = json.load(stream.extractfile('index.json'))['manifests']
    if len(roots) != 1 or roots[0]['mediaType'] != INDEX:
        raise ValueError('Expected one tested multi-platform bundle root')
    candidate = roots[0]['digest']
    target = image + ':' + tag
    existing = registry.raw(target)
    if existing is not None and digest(existing) != candidate:
        raise ValueError('Immutable tag already exists with different content; never overwritten')
    alias = image + ':latest'
    alias_before, update_latest = None, False
    if public:
        alias_before = registry.raw(alias)
        versions = [t[1:] for t in registry.tags(image) if t.startswith('v') and VERSION.fullmatch(t[1:])]
        versions.append(version)
        current = None
        if alias_before is not None:
            current = registry.version(alias)
            if registry.raw(image + ':v' + current) != alias_before:
                raise ValueError('Latest is not an exact published version')
            versions.append(current)
        newest = max(versions, key=version_key)
        if newest != version and current != newest:
            raise ValueError('Publish the newest authorized public version to initialize or advance latest')
        update_latest = newest == version
    # Repeat the immutable-tag read directly before the only possible write.
    if registry.raw(target) != existing:
        raise ValueError('Registry tag changed during preparation')
    if existing is None:
        with tempfile.TemporaryDirectory(prefix='tested-oci-') as directory:
            materialize(archive, directory)
            registry.push(directory, target)
    published = registry.raw(target)
    if published is None or digest(published) != candidate:
        raise RuntimeError('Version publication could not be verified; inspect the registry before retrying')
    if update_latest:
        if registry.raw(alias) != alias_before:
            raise ValueError('Alias changed concurrently; no overwrite authorized')
        if alias_before is None or digest(alias_before) != candidate:
            registry.tag(image + '@' + candidate, 'latest')
        observed = registry.raw(alias)
        if observed is None or digest(observed) != candidate:
            raise RuntimeError('Alias publication could not be verified')
    return candidate


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--visibility', required=True, choices=('private', 'public'))
    args = parser.parse_args()
    print(publish(args.archive, args.revision, args.version, args.tag, visibility=args.visibility))
