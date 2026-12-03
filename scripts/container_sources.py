#!/usr/bin/env python3
"""Stage and verify corresponding source for a pair of audited OCI artifacts."""
import argparse
import concurrent.futures
import contextlib
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from urllib.parse import quote
import zipfile


SNAPSHOT = 'https://snapshot.debian.org'
LIMIT = 1_800_000_000
OCI_SHA = re.compile(r'sha256:([a-f0-9]{64})\Z')
COPYRIGHT = re.compile(r'(?:^|/)(?:licen[cs]e|notice|copyright|copying|authors)(?:[._/-][^/]*)?$', re.I)
PYTHON_METADATA = re.compile(r'^usr/local/lib/python[^/]+/site-packages/(.+?)\.dist-info/METADATA$')
NATIVE_SBOM = re.compile(r'^usr/local/lib/python[^/]+/site-packages/.+?\.dist-info/sboms/.+\.json$')
ARCHES = ('amd64', 'arm64')


def checksum(path, algorithm='sha256'):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def fields(raw):
    record = {}
    key = None
    for line in raw.splitlines():
        if line.startswith((' ', '\t')) and key is not None:
            record[key] += '\n' + line.strip()
        elif ':' in line and not line.startswith((' ', '\t')):
            key, value = line.split(':', 1)
            record[key] = value.lstrip()
    return record


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')


def safe_relative(name):
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError(f'Unsafe archive name: {name}')
    return path


def put(root, relative, data):
    path = root / safe_relative(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() != data:
        raise ValueError(f'Conflicting file: {relative}')
    path.write_bytes(data)


def paragraphs(text):
    return [fields(part) for part in re.split(r'\n[ \t]*\n', text) if part.strip()]


def package_versions(status):
    records = []
    for package in paragraphs(status):
        if package.get('Status') != 'install ok installed':
            continue
        binary = package['Package']
        version = package['Version']
        source, _, source_version = package.get('Source', binary).partition(' ')
        records.append((source, source_version.strip('()') or re.sub(r'\+b\d+$', '', version), binary, version))
        for field in ('Built-Using', 'Static-Built-Using'):
            for item in package.get(field, '').split(','):
                if item.strip():
                    match = re.fullmatch(r'\s*([\w+.-]+)\s+\(=\s+([^ )]+)\)\s*', item)
                    if match is None:
                        raise ValueError(f'Unexpected Debian {field} in {binary}')
                    records.append((*match.groups(), f'{binary} ({field})', version))
    return records


@contextlib.contextmanager
def input_tar(path, temp):
    if path.suffix == '.zip':
        with zipfile.ZipFile(path) as archive, archive.open('image.tar') as src, temp.open('wb') as dst:
            shutil.copyfileobj(src, dst)
        path = temp
    with tarfile.open(path) as archive:
        yield archive


def inventory(path, arch, reference, stage, temp):
    native = {}
    native_payload = {}
    packages = set()
    debian = {}
    bundled = set()
    layer_digests = []
    with input_tar(path, temp) as image:
        def read(name):
            with image.extractfile(name) as stream:
                return stream.read()

        def blob(desc):
            digest = OCI_SHA.fullmatch(desc['digest'])
            if digest is None:
                raise ValueError('Invalid OCI digest')
            data = read('blobs/sha256/' + digest[1])
            if len(data) != desc['size'] or hashlib.sha256(data).hexdigest() != digest[1]:
                raise ValueError('OCI descriptor mismatch')
            return data

        def manifest(desc):
            value = json.loads(blob(desc))
            if 'manifests' not in value:
                return desc['digest'], value
            children = [node for node in value['manifests']
                        if not node.get('platform') or node['platform'].get('architecture') == arch]
            if len(children) != 1:
                raise ValueError('Expected one matching native manifest')
            return manifest(children[0])

        roots = json.loads(read('index.json'))['manifests']
        if len(roots) != 1:
            raise ValueError('Expected one artifact root')
        image_digest, value = manifest(roots[0])
        manifest_size = image.getmember('blobs/sha256/' + image_digest[7:]).size
        if image_digest != reference['manifests'][arch]:
            raise ValueError(f'{arch} manifest differs from the release lock')
        config = json.loads(blob(value['config']))
        if (config['os'], config['architecture']) != ('linux', arch):
            raise ValueError('Incorrect OCI platform')
        labels = config['config']['Labels']
        if labels['org.opencontainers.image.revision'] != reference['revision'] or \
                labels['org.opencontainers.image.version'] != reference['version']:
            raise ValueError('Wrong source revision or version')
        env = dict(item.split('=', 1) for item in config['config']['Env'])
        diff_ids = config['rootfs']['diff_ids']
        for index, (desc, diff_id) in enumerate(zip(value['layers'], diff_ids, strict=True)):
            data = blob(desc)
            if desc['mediaType'].endswith('+gzip'):
                data = gzip.decompress(data)
            if 'sha256:' + hashlib.sha256(data).hexdigest() != diff_id:
                raise ValueError('OCI uncompressed layer checksum mismatch')
            layer_digests.append(desc['digest'])
            notices = {}
            with tarfile.open(fileobj=io.BytesIO(data)) as layer:
                for entry in layer:
                    name = str(safe_relative(entry.name))
                    if not entry.isfile():
                        continue
                    if name == 'var/lib/dpkg/status':
                        raw = layer.extractfile(entry).read()
                        for source, version, binary, binary_version in package_versions(raw.decode()):
                            key = (source, version)
                            debian.setdefault(key, set()).add((index, binary, binary_version))
                    elif name.startswith('usr/share/common-licenses/') or (
                            name.startswith('usr/share/doc/') and name.endswith('/copyright')) or (
                            name.startswith('usr/local/') and name.endswith('/LICENSE.txt')) or (
                            name.startswith('app/') and COPYRIGHT.search(name)):
                        notices[name] = layer.extractfile(entry).read()
                    elif match := PYTHON_METADATA.fullmatch(name):
                        pkg, ver = match[1].rsplit('-', 1)
                        packages.add((pkg.replace('_', '-'), ver))
                    elif NATIVE_SBOM.fullmatch(name):
                        native[name] = json.load(layer.extractfile(entry))
                    elif '/site-packages/' in name and re.search(r'\.so(?:\.|$)', name):
                        native_payload[name] = hashlib.sha256(layer.extractfile(entry).read()).hexdigest()
                    elif '/ensurepip/_bundled/' in name and name.endswith('.whl'):
                        bundled.add(PurePosixPath(name).name)
            for name, raw in notices.items():
                dest = f'notices/oci/{index:02d}/{name}'
                target = stage / dest
                if target.is_file() and target.read_bytes() != raw:
                    dest = f'notices/oci/{arch}/{index:02d}/{name}'
                if not (stage / dest).is_file():
                    put(stage, dest, raw)
    return {
        'manifest': image_digest, 'manifest_size': manifest_size,
        'oci_tar_sha256': checksum(temp if path.suffix == '.zip' else path), 'layers': layer_digests,
        'debian': debian, 'wheels': packages, 'sboms': native, 'native_payload': native_payload,
        'bundled_bootstrap_wheels': bundled, 'python': (env['PYTHON_VERSION'], env['PYTHON_SHA256']),
    }


class Downloads:
    def __init__(self, cache):
        self.cache = cache

    def get(self, url, expected=None, algorithm='sha256', key=None):
        if not url.startswith('https://'):
            raise ValueError('Source URL must use HTTPS')
        cache_key = expected or hashlib.sha256(url.encode()).hexdigest()
        dest = self.cache / (algorithm if expected else 'urls') / (key or cache_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            if expected and checksum(dest, algorithm) != expected:
                raise ValueError(f'Cached checksum mismatch: {url}')
            return dest
        fd, filename = tempfile.mkstemp(dir=dest.parent)
        os.close(fd)
        temp = Path(filename)
        try:
            subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location',
                            '--proto', '=https', '--proto-redir', '=https',
                            '--http1.1', '--retry', '4', '--retry-all-errors',
                            '--max-time', '300', '--output', temp, url], check=True)
            if expected and checksum(temp, algorithm) != expected:
                raise ValueError(f'Source checksum mismatch: {url}')
            temp.replace(dest)
            return dest
        finally:
            temp.unlink(missing_ok=True)

    def json(self, url):
        return json.loads(self.get(url).read_bytes())


def stage_file(root, dest, source):
    dest = root / safe_relative(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if checksum(dest) != checksum(source):
            raise ValueError(f'Conflicting source file: {dest}')
    else:
        try:
            os.link(source, dest)
        except FileExistsError:
            if checksum(dest) != checksum(source):
                raise ValueError(f'Conflicting source file: {dest}')
        except OSError:
            shutil.copyfile(source, dest)
    return dest.relative_to(root).as_posix()


def source_notices(source, prefix, root):
    if not tarfile.is_tarfile(source):
        return
    with tarfile.open(source) as archive:
        for member in archive:
            path = safe_relative(member.name)
            if member.isfile() and member.size <= 2_000_000 and COPYRIGHT.search(str(path).lower()):
                put(root, f'notices/upstream/{prefix}/{path}', archive.extractfile(member).read())


def debian_source(item, downloads, stage):
    (name, version), included = item
    encoded = quote(version, safe='')
    url = f'{SNAPSHOT}/mr/package/{name}/{encoded}/srcfiles'
    cached = downloads.cache / 'debian' / name / encoded / 'source-index.json'
    if cached.is_file():
        ids = json.loads(cached.read_text())
    else:
        ids = [row['hash'] for row in downloads.json(url)['result']]
    files = {}
    for digest in ids:
        records = downloads.json(f'{SNAPSHOT}/mr/file/{digest}/info')['result']
        for filename in {row['name'] for row in records}:
            entry = (digest, f'{SNAPSHOT}/file/{digest}')
            if filename in files and files[filename] != entry:
                raise ValueError(f'Duplicate Snapshot filename: {filename}')
            files[filename] = entry
    dsc_names = [f for f in files if f.startswith(name + '_') and f.endswith('.dsc')]
    if len(dsc_names) != 1:
        raise ValueError(f'Expected one .dsc for {name} {version}')
    dsc_name = dsc_names[0]
    digest, dsc_url = files[dsc_name]
    dsc = downloads.get(dsc_url, digest, 'sha1')
    contents = dsc.read_text().split('-----BEGIN PGP SIGNATURE-----')[0]
    if contents.startswith('-----BEGIN PGP SIGNED MESSAGE-----'):
        contents = contents.split('\n\n', 1)[1]
    meta = fields(contents)
    if (meta['Source'], meta['Version']) != (name, version):
        raise ValueError(f'Wrong Debian source descriptor: {dsc_name}')
    ds = stage_file(stage, f'sources/debian/{name}/{dsc_name}', dsc)
    result = [{'path': ds, 'url': dsc_url, 'sha256': checksum(dsc)}]
    for row in meta['Checksums-Sha256'].splitlines():
        if not row:
            continue
        sha256, size, filename = row.split()
        sha1, file_url = files[filename]
        source = downloads.get(file_url, sha1, 'sha1')
        if source.stat().st_size != int(size) or checksum(source) != sha256:
            raise ValueError(f'Debian .dsc content checksum mismatch: {filename}')
        path = stage_file(stage, f'sources/debian/{name}/{filename}', source)
        result.append({'path': path, 'url': file_url, 'sha256': sha256})
        if '.debian.tar' in filename or not any('.debian.tar' in f for f in files):
            source_notices(source, f'debian/{name}/{filename}', stage)
    return {'name': name, 'version': version, 'included': sorted(included), 'files': result}


def pypi_source(item, downloads, stage):
    name, version = item
    index = downloads.json(f'https://pypi.org/pypi/{name}/{version}/json')
    options = [row for row in index['urls'] if row['packagetype'] == 'sdist']
    if len(options) != 1:
        raise ValueError(f'Expected one source distribution: {name} {version}')
    row = options[0]
    url, digest = row['url'], row['digests']['sha256']
    payload = downloads.get(url, digest)
    filename = row['filename']
    path = stage_file(stage, f'sources/python/{filename}', payload)
    source_notices(payload, f'python/{filename}', stage)
    if name == 'orjson':
        with tarfile.open(payload) as archive:
            yyjson = [m for m in archive if m.name.endswith('/include/yyjson/yyjson.c')]
            if len(yyjson) != 1:
                raise ValueError('Missing vendored yyjson copyright source')
            header = archive.extractfile(yyjson[0]).read().split(b'*/', 1)[0] + b'*/\n'
            if b'Copyright' not in header or b'Permission is hereby granted' not in header:
                raise ValueError('Unexpected yyjson license header')
            put(stage, f'notices/upstream/python/{filename}/yyjson-LICENSE', header)
    return {'name': name, 'version': version, 'path': path, 'url': url, 'sha256': digest}


def native_source(item, downloads, stage):
    filename = item['filename']
    payload = downloads.get(item['url'], item['sha256'])
    path = stage_file(stage, f'sources/native/{filename}', payload)
    if item.get('notice'):
        stage_file(stage, f'notices/upstream/native/{filename}', payload)
    else:
        source_notices(payload, f'native/{filename}', stage)
    return {**item, 'path': path}


def crates_from_sources(items, stage):
    versions = {}
    for row in items:
        if row['name'] not in ('orjson', 'cryptography'):
            continue
        with tarfile.open(stage / row['path']) as source:
            locks = [m for m in source if m.name.count('/') == 1 and m.name.endswith('/Cargo.lock')]
            if len(locks) != 1:
                raise ValueError(f'Missing top-level Cargo.lock for {row["name"]}')
            data = source.extractfile(locks[0]).read()
            put(stage, f'metadata/{row["name"]}-Cargo.lock', data)
            for crate in tomllib.loads(data.decode())['package']:
                if crate.get('source') == 'registry+https://github.com/rust-lang/crates.io-index':
                    versions[(crate['name'], crate['version'])] = crate['checksum']
    return versions


def rust_source(item, downloads, stage):
    (name, version), expected = item
    filename = f'{name}-{version}.crate'
    url = f'https://static.crates.io/crates/{name}/{filename}'
    payload = downloads.get(url, expected)
    path = stage_file(stage, f'sources/rust/{filename}', payload)
    source_notices(payload, f'rust/{filename}', stage)
    return {'name': name, 'version': version, 'path': path, 'url': url, 'sha256': expected}


def parallel(executor, fn, values, downloads, stage):
    rows = list(executor.map(lambda value: fn(value, downloads, stage), values))
    print(f'{len(rows)} source sets verified by {fn.__name__}', flush=True)
    return rows


def make_assets(stage, out, stem):
    paths = sorted((path for path in stage.rglob('*') if path.is_file()), key=Path.as_posix)
    parts = [[]]
    size = 0
    for path in paths:
        member_size = path.stat().st_size + 4096
        if member_size + 10240 >= LIMIT:
            raise ValueError(f'Individual source file exceeds per-asset limit: {path.name}')
        if size + member_size + 10240 >= LIMIT:
            parts.append([])
            size = 0
        parts[-1].append(path)
        size += member_size
    sums = []
    for i, part in enumerate(parts, 1):
        output = out / f'{stem}-{i:02d}-of-{len(parts):02d}.tar'
        with tarfile.open(output, 'w', format=tarfile.PAX_FORMAT, dereference=True) as archive:
            for path in part:
                info = tarfile.TarInfo(path.relative_to(stage).as_posix())
                info.size = path.stat().st_size
                info.mode = 0o644
                with path.open('rb') as stream:
                    archive.addfile(info, stream)
        if output.stat().st_size >= LIMIT:
            raise ValueError(f'Generated asset exceeds configured cap: {output.name}')
        sums.append(f'{checksum(output)}  {output.name}')
        print(f'{output.name} {output.stat().st_size} bytes', flush=True)
    (out / f'{stem}.SHA256SUMS').write_text('\n'.join(sums) + '\n', encoding='utf-8', newline='\n')


def observe(args, reference, stage):
    return {arch: inventory(getattr(args, arch), arch, reference, stage, stage.parent / 'image.tar')
            for arch in ARCHES}


def native_sbom_digest(data):
    return {PurePosixPath(name).name: hashlib.sha256(
        json.dumps(sbom, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        for name, sbom in data['sboms'].items()}


def assemble(args, stage, reference=None):
    reference = reference or json.loads(args.release_lock.read_text())
    docs_dir = args.release_lock.parent
    seen = observe(args, reference, stage)
    if args.inventory_only:
        write_json(args.output / 'observed-wheel-inputs.json', {
            'python': seen['amd64']['python'],
            'bootstrap_wheels': sorted(set.union(*(data['bundled_bootstrap_wheels'] for data in seen.values()))),
            'oci_wheels': sorted(set.union(*(data['wheels'] for data in seen.values()))),
            'native_sbom_sha256': {arch: native_sbom_digest(data) for arch, data in seen.items()},
            'native_payload_sha256': {arch: data['native_payload'] for arch, data in seen.items()},
        })
        return
    inputs = {arch: {key: value for key, value in data.items() if key != 'debian' and key != 'sboms'}
              for arch, data in seen.items()}
    for value in inputs.values():
        for key in ('bundled_bootstrap_wheels', 'wheels'):
            value[key] = sorted(value[key])
    for arch, data in seen.items():
        write_json(stage / f'metadata/sboms-{arch}.json', data['sboms'])
        if data['native_payload'] != reference['native_payload_sha256'][arch]:
            raise ValueError(f'{arch} native wheel binaries changed; update the release lock')
    if any(data['python'] != tuple(reference['python']) for data in seen.values()):
        raise ValueError('CPython version/hash changed; update the release lock')
    if any(data['bundled_bootstrap_wheels'] != set(reference['bootstrap_wheels']) for data in seen.values()):
        raise ValueError('A lower-layer Python bootstrap wheel changed; update the release lock')
    wheels = set.union(*(data['wheels'] for data in seen.values()))
    if wheels != {tuple(row) for row in reference['oci_wheels']}:
        raise ValueError('OCI wheel set changed; review native provenance and update the release lock')
    if args.app_source.name.endswith('.tar'):
        with args.app_source.open('rb') as src:
            embedded = subprocess.check_output(['git', 'get-tar-commit-id'], stdin=src).decode().strip()
        if embedded != reference['revision']:
            raise ValueError('Application git archive is for another commit')
    else:
        raise ValueError('Provide an uncompressed git archive .tar of the exact source SHA')
    app = stage / 'sources/application.tar'
    app.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.app_source) as original, tarfile.open(
            app, 'w', pax_headers={'comment': reference['revision']}) as canonical:
        for member in sorted(original, key=lambda member: member.name):
            path = safe_relative(member.name)
            if member.isdir():
                continue
            if not (member.isfile() or member.issym()):
                raise ValueError(f'Unsupported application source entry: {path}')
            entry = tarfile.TarInfo(str(path))
            entry.mode = 0o755 if member.mode & 0o111 else 0o644
            entry.size = member.size
            entry.type = member.type
            entry.linkname = member.linkname
            canonical.addfile(entry, original.extractfile(member) if member.isfile() else None)

    manifests = [{'digest': seen[arch]['manifest'], 'size': seen[arch]['manifest_size'],
                  'mediaType': 'application/vnd.oci.image.manifest.v1+json',
                  'platform': {'os': 'linux', 'architecture': arch}} for arch in ARCHES]
    index = {'schemaVersion': 2, 'mediaType': 'application/vnd.oci.image.index.v1+json',
             'manifests': manifests}
    multiarch = 'sha256:' + hashlib.sha256(json.dumps(index, sort_keys=True,
                                                    separators=(',', ':')).encode()).hexdigest()
    if multiarch != reference['multiarch_manifest']:
        raise ValueError('Combined manifest digest differs from release lock')

    debian = {}
    for arch, data in seen.items():
        for key, included in data['debian'].items():
            debian.setdefault(key, set()).update((arch, *row) for row in included)
    downloads = Downloads(args.cache)
    expected_sboms = reference['native_sbom_sha256']
    for arch, data in seen.items():
        if native_sbom_digest(data) != expected_sboms[arch]:
            raise ValueError('Native wheel SBOM changed; update the release lock')
    all_python = wheels | {tuple(row) for row in reference['extra_python']}
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
        python_sources = parallel(executor, pypi_source, sorted(all_python), downloads, stage)
        native = parallel(executor, native_source, reference['native_sources'], downloads, stage)
        crates = crates_from_sources(python_sources, stage)
        rust = parallel(executor, rust_source, sorted(crates.items()), downloads, stage)
        deb = parallel(executor, debian_source, sorted(debian.items()), downloads, stage)

    write_json(stage / 'container-source-lock.json', reference)
    for filename in ('CONTAINER_DISTRIBUTION.md', 'CONTAINER_DISTRIBUTION.de.md'):
        stage_file(stage, filename, docs_dir / filename)
    stage_file(stage, 'build/container_sources.py', Path(__file__).resolve())
    write_json(stage / 'SOURCE-MANIFEST.json', {
        'revision': reference['revision'], 'version': reference['version'], 'images': inputs,
        'multiarch_manifest': reference['multiarch_manifest'], 'source': {
            'debian': deb, 'python': python_sources, 'native': native, 'rust': rust,
        },
    })
    local_sums = [f'{checksum(path)}  {path.relative_to(stage).as_posix()}'
                  for path in sorted(stage.rglob('*'), key=Path.as_posix) if path.is_file()]
    (stage / 'SHA256SUMS').write_text('\n'.join(local_sums) + '\n', encoding='utf-8', newline='\n')
    make_assets(stage, args.output, f'tandoor-bring-sync-{reference["version"]}-container-sources')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--amd64', type=Path, required=True)
    parser.add_argument('--arm64', type=Path, required=True)
    parser.add_argument('--app-source', type=Path)
    parser.add_argument('--inventory-only', action='store_true',
                        help='Write observed wheel inputs for comparison with the release lock')
    parser.add_argument('--release-lock', type=Path, required=True)
    parser.add_argument('--cache', type=Path, default=Path('.container-source-cache'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=10)
    args = parser.parse_args()
    if not args.inventory_only and args.app_source is None:
        parser.error('--app-source is required to build the bundle')
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        parser.error('Output directory must be empty')
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        stage = Path(temp) / 'bundle'
        stage.mkdir()
        assemble(args, stage)


if __name__ == '__main__':
    main()
