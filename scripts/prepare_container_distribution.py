#!/usr/bin/env python3
"""Build a distributable OCI archive from tested native images without a registry."""
import argparse
import copy
import gzip
import io
import json
from pathlib import Path
import tarfile
import tempfile

import container_sources as sources
from image_bundle import INDEX, digest, encoded, inspect


NOTICE_ROOT = 'usr/share/doc/tandoor-bring-sync-container'
LAYER_TYPE = 'application/vnd.oci.image.layer.v1.tar+gzip'


def put_blob(blobs, data, media_type):
    sha = digest(data)
    blobs['blobs/sha256/' + sha[7:]] = data
    return {'digest': sha, 'size': len(data), 'mediaType': media_type}


def read_blob(blobs, descriptor):
    return blobs['blobs/sha256/' + descriptor['digest'][7:]]


def write_oci(path, blobs, index):
    root = put_blob(blobs, encoded(index), INDEX)
    root['annotations'] = {'org.opencontainers.image.ref.name': 'tested'}
    files = {**blobs, 'oci-layout': encoded({'imageLayoutVersion': '1.0.0'}),
             'index.json': encoded({'schemaVersion': 2, 'manifests': [root]})}
    with tarfile.open(path, 'w') as archive:
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.mode = 0o644
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return root['digest']


def notice_content(stage, reference, assets):
    version = reference['version']
    release = f'https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases/tag/v{version}'
    lines = '\n'.join(f'{a["sha256"][7:]}  {a["name"]}' for a in assets)
    offer = (f'Corresponding source / Vollständiger entsprechender Quellcode\n\n'
             f'Release v{version}\n{release}\n\n'
             f'Source revision / Quell-Commit: {reference["revision"]}\n'
             f'Tested OCI index / Geprüfter OCI-Index: {reference["multiarch_manifest"]}\n\n'
             f'SHA-256 of GitHub Release assets / SHA-256 der Release-Assets\n{lines}\n')
    files = {'SOURCE-OFFER.txt': offer.encode(),
             'CONTAINER_DISTRIBUTION.md': (stage / 'CONTAINER_DISTRIBUTION.md').read_bytes(),
             'CONTAINER_DISTRIBUTION.de.md': (stage / 'CONTAINER_DISTRIBUTION.de.md').read_bytes()}
    for path in sorted((stage / 'notices').rglob('*')):
        if path.is_file():
            files[path.relative_to(stage).as_posix()] = path.read_bytes()
    if len(files) == 3:
        raise ValueError('The source bundle supplied no third-party notices')
    return {f'{NOTICE_ROOT}/{name}': raw for name, raw in files.items()}


def notice_layer(files):
    directories = {str(parent) for name in files for parent in sources.safe_relative(name).parents
                   if str(parent).startswith(NOTICE_ROOT)}
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        for directory in sorted(directories):
            entry = tarfile.TarInfo(directory)
            entry.type = tarfile.DIRTYPE
            entry.mode = 0o755
            archive.addfile(entry)
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.mode = 0o644
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    raw = stream.getvalue()
    compressed = io.BytesIO()
    with gzip.GzipFile(fileobj=compressed, mode='wb', mtime=0) as layer:
        layer.write(raw)
    return raw, compressed.getvalue()


def check_notice_destination(data):
    parents = {str(p) for p in sources.safe_relative(NOTICE_ROOT).parents}
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as archive:
        for entry in archive:
            path = str(sources.safe_relative(entry.name))
            if path == NOTICE_ROOT or path.startswith(NOTICE_ROOT + '/'):
                raise ValueError('Original image already has content in the reserved notice directory')
            if path in parents and not entry.isdir():
                raise ValueError('Notice destination has an existing non-directory ancestor')


def verify_notice_layer(raw, expected):
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        found = {}
        for entry in archive:
            path = str(sources.safe_relative(entry.name))
            if (not path.startswith(NOTICE_ROOT + '/') and path != NOTICE_ROOT) or path in found:
                raise ValueError('Unexpected notice path')
            if entry.uid != 0 or entry.gid != 0 or any(p.startswith('.wh.') for p in Path(path).parts):
                raise ValueError('Unexpected notice layer metadata')
            if entry.isdir() and entry.mode == 0o755:
                continue
            if not entry.isfile() or entry.mode != 0o644:
                raise ValueError('The notice layer may contain only regular documents and directories')
            found[path] = archive.extractfile(entry).read()
    if found != expected:
        raise ValueError('Notice layer does not match the assembled license documents')


def add_notices(original, descriptor, final, addition, diff_id):
    original_manifest = json.loads(read_blob(original, descriptor))
    original_config = json.loads(read_blob(original, original_manifest['config']))
    config = copy.deepcopy(original_config)
    config['rootfs']['diff_ids'].append(diff_id)
    config.setdefault('history', []).append({'created_by': 'Add container license notices and source offer'})
    manifest = copy.deepcopy(original_manifest)
    config_desc = put_blob(final, encoded(config), manifest['config']['mediaType'])
    manifest['config'].update(config_desc)
    for old in original_manifest['layers']:
        file_path = 'blobs/sha256/' + old['digest'][7:]
        if file_path not in final:
            check_notice_destination(original[file_path])
            final[file_path] = original[file_path]
    manifest['layers'].append(addition)
    new = put_blob(final, encoded(manifest), descriptor['mediaType'])
    return {**descriptor, **new}


def verify_delta(original, original_index, final, final_index, addition, diff_id):
    for before, after in zip(original_index['manifests'], final_index['manifests'], strict=True):
        if before['platform'] != after['platform']:
            raise ValueError('Image platform changed')
        old_manifest = json.loads(read_blob(original, before))
        new_manifest = json.loads(read_blob(final, after))
        if new_manifest['layers'].pop() != addition:
            raise ValueError('Unexpected appended layer')
        for layer in old_manifest['layers']:
            if read_blob(final, layer) != read_blob(original, layer):
                raise ValueError('A tested layer changed')
        old_config = json.loads(read_blob(original, old_manifest['config']))
        new_config = json.loads(read_blob(final, new_manifest['config']))
        if (new_config['rootfs']['diff_ids'].pop() != diff_id or
                new_config['history'].pop() != {'created_by': 'Add container license notices and source offer'} or
                new_config != old_config):
            raise ValueError('Original runtime config or history changed')
        new_manifest['config'] = old_manifest['config']
        if new_manifest != old_manifest:
            raise ValueError('Original manifest fields changed')


def asset_metadata(directory):
    return [{'name': p.name, 'size': p.stat().st_size, 'sha256': 'sha256:' + sources.checksum(p)}
            for p in sorted(directory.iterdir()) if p.is_file()]


def prepare(args, temporary):
    reference = json.loads(args.release_lock.read_text())
    revision = args.revision or reference['revision']
    version = args.version or reference['version']
    originals = [args.amd64, args.arm64]
    original, index = inspect(originals, revision, version, sources.ARCHES)
    detected = {'revision': revision, 'version': version, 'multiarch_manifest': digest(encoded(index)),
                'manifests': {d['platform']['architecture']: d['digest'] for d in index['manifests']}}
    if args.tested_identity:
        reference.update(detected)
    elif any(reference[key] != value for key, value in detected.items()):
        raise ValueError('Tested OCI identity differs from the release lock')
    output = args.output
    if args.inventory_only:
        stage = temporary / 'inventory'
        stage.mkdir()
        sources.assemble(args, stage, reference)
        return
    args.output = output / 'sources'
    args.output.mkdir()
    stage = temporary / 'source-assets'
    stage.mkdir()
    sources.assemble(args, stage, reference)
    assets = asset_metadata(args.output)
    files = notice_content(stage, reference, assets)
    raw, compressed = notice_layer(files)
    verify_notice_layer(gzip.decompress(compressed), files)
    diff_id = digest(raw)
    final = {}
    addition = put_blob(final, compressed, LAYER_TYPE)
    final_index = {**index, 'manifests': [
        add_notices(original, d, final, addition, diff_id) for d in index['manifests']]}
    image_dir = output / 'oci'
    image_dir.mkdir()
    archive = image_dir / 'image.tar'
    final_digest = write_oci(archive, final, final_index)
    reloaded, read_index = inspect([archive], revision, version, sources.ARCHES)
    if read_index != final_index:
        raise ValueError('Final OCI archive does not contain the expected platform manifests')
    verify_delta(original, index, reloaded, read_index, addition, diff_id)
    receipt = {'revision': revision, 'version': version, 'tag': f'v{version}',
               'original': {'index': detected['multiarch_manifest'], 'manifests': detected['manifests']},
               'final': {'index': final_digest,
                         'manifests': {d['platform']['architecture']: d['digest']
                                       for d in final_index['manifests']},
                         'archive_sha256': sources.checksum(archive)},
               'notice_layer': {**addition, 'diff_id': diff_id, 'files': len(files)},
               'source_assets': assets}
    sources.write_json(image_dir / 'container-distribution.json', receipt)
    print(json.dumps(receipt, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--amd64', type=Path, required=True, help='Tested amd64 image.tar')
    parser.add_argument('--arm64', type=Path, required=True, help='Tested arm64 image.tar')
    parser.add_argument('--app-source', type=Path)
    parser.add_argument('--release-lock', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cache', type=Path, default=Path('.container-source-cache'))
    parser.add_argument('--jobs', type=int, default=10)
    parser.add_argument('--revision')
    parser.add_argument('--version')
    parser.add_argument('--tested-identity', action='store_true',
                        help='Use the identity of the already tested artifacts for a later release')
    parser.add_argument('--inventory-only', action='store_true')
    args = parser.parse_args()
    if not args.inventory_only and args.app_source is None:
        parser.error('--app-source is required to build the bundle')
    if args.tested_identity and not (args.revision and args.version):
        parser.error('--tested-identity requires --revision and --version')
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        parser.error('Output directory must be empty')
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        prepare(args, Path(temp))


if __name__ == '__main__':
    main()
