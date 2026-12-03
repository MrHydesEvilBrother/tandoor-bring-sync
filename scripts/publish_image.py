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

from image_bundle import IMAGE, SOURCE, digest, inspect, materialize

VERSION = re.compile(r'^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-beta\.(0|[1-9]\d*))?$')


def version_key(version):
    match = VERSION.fullmatch(version)
    if match is None:
        raise ValueError('Unsupported release version')
    major, minor, patch, beta = match.groups()
    return int(major), int(minor), int(patch), beta is None, int(beta or 0)


class Registry:
    def command(self, *args):
        return subprocess.check_output(['skopeo', *args], stderr=subprocess.PIPE, timeout=300)

    def raw(self, ref):
        try:
            return self.command('inspect', '--raw', 'docker://' + ref)
        except subprocess.CalledProcessError as error:
            message = error.stderr.decode(errors='replace').lower()
            failed = any(reason in message for reason in ('unauthorized', 'authentication', 'denied', 'forbidden',
                'timeout', 'timed out', 'certificate', 'x509', 'connection', '429', '502', '503'))
            if not failed and any(reason in message for reason in ('manifest unknown', 'manifest_unknown', 'name unknown', 'name_unknown')):
                return None
            raise RuntimeError('Registry state is unavailable; no retry or absence inferred') from None

    def version(self, ref):
        config = json.loads(self.command('inspect', '--override-arch', 'amd64', '--config', 'docker://' + ref))
        labels = config.get('config', {}).get('Labels', {})
        if (labels.get('org.opencontainers.image.source') != SOURCE or
                not re.fullmatch('[a-f0-9]{40}', labels.get('org.opencontainers.image.revision', ''))):
            raise ValueError('Alias has unknown provenance')
        result = labels['org.opencontainers.image.version']
        version_key(result)
        return result

    def tags(self, image):
        return json.loads(self.command('list-tags', 'docker://' + image))['Tags']

    def copy(self, source, destination):
        self.command('copy', '--all', '--preserve-digests', source, 'docker://' + destination)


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
    if len(roots) != 1:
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
            registry.copy('oci:' + directory + ':tested', target)
    published = registry.raw(target)
    if published is None or digest(published) != candidate:
        raise RuntimeError('Version publication could not be verified; inspect the registry before retrying')
    if update_latest:
        if registry.raw(alias) != alias_before:
            raise ValueError('Alias changed concurrently; no overwrite authorized')
        if alias_before is None or digest(alias_before) != candidate:
            registry.copy('docker://' + image + '@' + candidate, alias)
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
