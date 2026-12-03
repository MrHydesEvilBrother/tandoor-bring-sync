"""Validate and combine tested per-platform OCI archives without rebuilding.

No registry access. Digest every input, reject foreign files/platforms/provenance,
and retain the exact tested config/layers. Used by read-only CI and publication.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile

IMAGE = 'ghcr.io/mrhydesevilbrother/tandoor-bring-sync'
SOURCE = 'https://github.com/MrHydesEvilBrother/tandoor-bring-sync'
INDEX = 'application/vnd.oci.image.index.v1+json'
MANIFEST = 'application/vnd.oci.image.manifest.v1+json'


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def digest(data):
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def archive_files(archive):
    with tarfile.open(archive, 'r:*') as stream:
        files = {}
        for member in stream:
            name = member.name.removeprefix('./')
            if member.isdir():
                continue
            if (not member.isfile() or name in files or
                    not re.fullmatch(r'(oci-layout|index.json|blobs/sha256/[a-f0-9]{64})', name)):
                raise ValueError('Unexpected OCI archive member')
            files[name] = stream.extractfile(member).read()
        return files


def materialize(archive, destination):
    """Write validated paths as the caller, never restore archive ownership.

    Older rootless skopeo versions try to chown OCI-archive transport headers.
    Directory transport avoids that operation without changing image blobs.
    """
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ValueError('OCI layout destination must be empty')
    for name, data in archive_files(archive).items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def inspect(archives, revision, version, architectures):
    blobs, manifests = {}, {}
    if not re.fullmatch('[a-f0-9]{40}', revision):
        raise ValueError('Expected a full revision')
    for archive in archives:
        files = archive_files(archive)
        if json.loads(files['oci-layout']) != {'imageLayoutVersion': '1.0.0'}:
            raise ValueError('Unsupported OCI layout')
        for name, data in files.items():
            if name.startswith('blobs/'):
                if digest(data) != 'sha256:' + name.rsplit('/', 1)[1]:
                    raise ValueError('OCI blob digest mismatch')
                blobs[name] = data

        def read(descriptor):
            if not re.fullmatch('sha256:[a-f0-9]{64}', descriptor['digest']):
                raise ValueError('Invalid OCI digest')
            data = files['blobs/sha256/' + descriptor['digest'][7:]]
            if len(data) != descriptor['size']:
                raise ValueError('OCI descriptor size mismatch')
            return data

        def visit(descriptor):
            value = json.loads(read(descriptor))
            if descriptor['mediaType'] == INDEX:
                for child in value['manifests']:
                    visit(child)
                return
            if descriptor['mediaType'] != MANIFEST:
                raise ValueError('Only OCI images without attestations are supported')
            config = json.loads(read(value['config']))
            arch = config['architecture']
            labels = config.get('config', {}).get('Labels', {})
            if (config['os'] != 'linux' or arch not in architectures or arch in manifests or
                    labels.get('org.opencontainers.image.revision') != revision or
                    labels.get('org.opencontainers.image.version') != version or
                    labels.get('org.opencontainers.image.source') != SOURCE):
                raise ValueError('Image platform or provenance mismatch')
            for layer in value['layers']:
                read(layer)
            manifests[arch] = {k: descriptor[k] for k in ('mediaType', 'digest', 'size')}
            manifests[arch]['platform'] = {'os': 'linux', 'architecture': arch}

        for descriptor in json.loads(files['index.json'])['manifests']:
            visit(descriptor)
    if set(manifests) != set(architectures):
        raise ValueError('Missing tested architecture')
    index = {'schemaVersion': 2, 'mediaType': INDEX,
             'manifests': [manifests[a] for a in sorted(manifests)]}
    return blobs, index


def bundle(archives, output, revision, version, architectures, epoch):
    blobs, index = inspect(archives, revision, version, architectures)
    files = {**blobs, 'oci-layout': encoded({'imageLayoutVersion': '1.0.0'}), 'index.json': encoded(index)}
    # Keep one named descriptor for tools to select the exact tested index blob.
    root = files['index.json']
    root_digest = digest(root)
    files['blobs/sha256/' + root_digest[7:]] = root
    files['index.json'] = encoded({'schemaVersion': 2, 'manifests': [{
        'mediaType': INDEX, 'digest': root_digest, 'size': len(root),
        'annotations': {'org.opencontainers.image.ref.name': 'tested'}}]})
    with tarfile.open(output, 'w') as stream:
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.size, member.mode, member.mtime = len(data), 0o644, epoch
            stream.addfile(member, io.BytesIO(data))
    return root_digest


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--revision', required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--architectures', default='amd64,arm64')
    parser.add_argument('--epoch', required=True, type=int)
    parser.add_argument('--output', required=True)
    parser.add_argument('--layout')
    parser.add_argument('archives', nargs='+', type=Path)
    args = parser.parse_args()
    print(bundle(args.archives, args.output, args.revision, args.version, args.architectures.split(','), args.epoch))
    if args.layout:
        materialize(args.output, args.layout)
