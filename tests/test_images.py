"""Offline OCI provenance, publication and installation policy regressions."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import traceback
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from image_bundle import SOURCE, IMAGE, INDEX, MANIFEST, encoded, digest, inspect, bundle, materialize
from publish_image import publish, version_key, Registry

SHA = 'a' * 40


def fixture(directory, version='0.2.0-beta.7'):
    paths = []
    for arch in ('amd64', 'arm64'):
        blobs = {}
        def add(data, media):
            value = encoded(data) if isinstance(data, dict) else data
            key = digest(value)
            blobs['blobs/sha256/' + key[7:]] = value
            return {'mediaType': media, 'size': len(value), 'digest': key}
        config = add({'architecture': arch, 'os': 'linux', 'config': {'Labels': {
            'org.opencontainers.image.revision': SHA, 'org.opencontainers.image.version': version,
            'org.opencontainers.image.source': SOURCE}}}, 'application/vnd.oci.image.config.v1+json')
        layer = add(b'synthetic-layer-' + arch.encode(), 'application/vnd.oci.image.layer.v1.tar')
        manifest = add({'schemaVersion': 2, 'mediaType': MANIFEST, 'config': config, 'layers': [layer]}, MANIFEST)
        data = {**blobs, 'oci-layout': encoded({'imageLayoutVersion': '1.0.0'}),
                'index.json': encoded({'schemaVersion': 2, 'manifests': [manifest]})}
        target = Path(directory, arch + '.tar')
        with tarfile.open(target, 'w') as stream:
            for name, value in data.items():
                member = tarfile.TarInfo(name); member.size = len(value)
                stream.addfile(member, io.BytesIO(value))
        paths.append(target)
    output = Path(directory, 'bundle.tar')
    bundle(paths, output, SHA, version, ['amd64', 'arm64'], 1234)
    with tarfile.open(output) as stream:
        root = json.load(stream.extractfile('index.json'))['manifests'][0]['digest']
        raw = stream.extractfile('blobs/sha256/' + root[7:]).read()
    return paths, output, raw


class FakeRegistry:
    def __init__(self, version):
        self.candidate_version = version
        self.refs, self.versions, self.writes = {}, {}, []
    def raw(self, ref): return self.refs.get(ref)
    def version(self, ref): return self.versions[ref]
    def tags(self, image): return [r[len(image)+1:] for r in self.refs if r.startswith(image + ':')]
    def push(self, directory, destination):
        layout = Path(directory)
        root, = json.loads((layout / 'index.json').read_bytes())['manifests']
        raw = (layout / 'blobs' / 'sha256' / root['digest'].removeprefix('sha256:')).read_bytes()
        self.writes.append(destination)
        self.refs[destination] = raw
        self.versions[destination] = self.candidate_version

    def tag(self, source, tag):
        image, candidate = source.split('@', 1)
        for ref, raw in self.refs.items():
            if ref.startswith(image + ':') and digest(raw) == candidate:
                destination = image + ':' + tag
                self.writes.append(destination)
                self.refs[destination] = raw
                self.versions[destination] = self.versions[ref]
                return
        raise AssertionError('Expected an already published digest')


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.paths, self.archive, self.raw = fixture(self.temp.name)
        self.registry = FakeRegistry('0.2.0-beta.7')

    def send(self, version='0.2.0-beta.7', tag='v0.2.0-beta.7', *, visibility='private'):
        return publish(self.archive, SHA, version, tag, visibility=visibility, registry=self.registry)

    def test_bundle_preserves_both_tested_platforms_and_is_deterministic(self):
        blobs, index = inspect([self.archive], SHA, '0.2.0-beta.7', ['amd64', 'arm64'])
        self.assertEqual([m['platform']['architecture'] for m in index['manifests']], ['amd64', 'arm64'])
        output = Path(self.temp.name, 'again.tar')
        bundle(list(reversed(self.paths)), output, SHA, '0.2.0-beta.7', ['amd64', 'arm64'], 1234)
        self.assertEqual(output.read_bytes(), self.archive.read_bytes())
        self.assertGreater(len(blobs), 3)

    def test_rootless_layout_preserves_blobs_and_does_not_restore_tar_ownership(self):
        layout = Path(self.temp.name, 'layout')
        materialize(self.archive, layout)
        self.assertEqual(layout.stat().st_uid, os.getuid())
        with tarfile.open(self.archive) as stream:
            for member in stream:
                self.assertEqual((layout / member.name).read_bytes(), stream.extractfile(member).read())
                self.assertEqual((layout / member.name).stat().st_uid, os.getuid())
        with self.assertRaises(ValueError): materialize(self.archive, layout)

    def test_wrong_source_version_platform_and_duplicate_platform_reject_before_publication(self):
        for args in [(self.paths, 'b'*40, '0.2.0-beta.7', ['amd64','arm64']),
                     (self.paths, SHA, '1.0.0', ['amd64','arm64']),
                     (self.paths[:1], SHA, '0.2.0-beta.7', ['amd64','arm64']),
                     ([self.paths[0],self.paths[0]], SHA, '0.2.0-beta.7', ['amd64','arm64'])]:
            with self.assertRaises(ValueError): inspect(*args)
        self.assertEqual(self.registry.writes, [])

    def test_corrupt_blob_and_archive_path_reject_without_extracting(self):
        for name in ('../vault.key', 'blobs/sha256/' + 'f'*64):
            target = Path(self.temp.name, 'bad.tar')
            with tarfile.open(target, 'w') as stream:
                member=tarfile.TarInfo(name);member.size=3;stream.addfile(member,io.BytesIO(b'bad'))
            with self.assertRaises((ValueError, KeyError)): inspect([target], SHA, '0.2.0-beta.7', ['amd64'])
        self.assertFalse(Path(self.temp.name).parent.joinpath('vault.key').exists())

    def test_dev_tags_are_exact_and_never_make_aliases(self):
        self.send(tag='dev-' + SHA)
        self.assertEqual(self.registry.writes, [IMAGE + ':dev-' + SHA])
        with self.assertRaises(ValueError): self.send(tag='dev-' + SHA, visibility='public')
        for tag in ('latest','beta','dev-short','v1.0.0'):
            with self.assertRaises(ValueError): self.send(tag=tag)

    def test_immutable_version_existing_different_content_never_overwrites(self):
        self.registry.refs[IMAGE + ':v0.2.0-beta.7'] = b'different manifest'
        with self.assertRaises(ValueError): self.send(visibility='public')
        self.assertEqual(self.registry.writes, [])

    def test_identical_rerun_and_resume_after_version_commit_do_not_republish_version(self):
        self.send(); self.send(visibility='public'); self.send(visibility='public')
        self.assertEqual(self.registry.writes, [IMAGE + ':v0.2.0-beta.7', IMAGE + ':latest'])
        self.assertEqual(self.registry.raw(IMAGE + ':latest'), self.raw)

    def test_lost_version_response_recovers_by_observation_without_overwriting(self):
        push = self.registry.push
        def lost(source, destination):
            push(source, destination)
            raise RuntimeError('Synthetic response lost after registry commit')
        self.registry.push = lost
        with self.assertRaises(RuntimeError): self.send(visibility='public')
        self.registry.push = push
        self.send(visibility='public')
        self.assertEqual(self.registry.writes, [IMAGE + ':v0.2.0-beta.7', IMAGE + ':latest'])

    def test_public_beta_and_stable_share_latest_in_release_order(self):
        self.send(visibility='public')
        self.assertEqual(self.registry.raw(IMAGE + ':latest'), self.raw)
        for version in ('0.2.0', '0.2.1-beta.1'):
            _, archive, raw = fixture(self.temp.name, version)
            self.registry.candidate_version = version
            publish(archive, SHA, version, 'v' + version, visibility='public', registry=self.registry)
            self.assertEqual(self.registry.raw(IMAGE + ':latest'), raw)
        self.assertEqual(self.registry.writes, [IMAGE + ':' + tag for tag in (
            'v0.2.0-beta.7', 'latest', 'v0.2.0', 'latest', 'v0.2.1-beta.1', 'latest')])
        self.assertLess(version_key('0.2.0-beta.9'), version_key('0.2.0-beta.10'))
        self.assertLess(version_key('0.2.0-beta.10'), version_key('0.2.0'))

    def test_private_release_never_reads_or_moves_latest(self):
        self.registry.refs[IMAGE + ':latest'] = b'public digest'
        self.send()
        self.assertEqual(self.registry.writes, [IMAGE + ':v0.2.0-beta.7'])
        self.assertEqual(self.registry.raw(IMAGE + ':latest'), b'public digest')

    def test_alias_not_created_for_old_version_and_existing_alias_never_moves_backwards(self):
        future = b'newer reviewed manifest'
        self.registry.refs[IMAGE + ':v0.2.0-beta.8'] = future
        with self.assertRaises(ValueError): self.send(visibility='public')
        self.assertEqual(self.registry.writes, [])
        self.registry.refs[IMAGE + ':latest'] = future
        self.registry.versions[IMAGE + ':latest'] = '0.2.0-beta.8'
        self.send(visibility='public')
        self.assertEqual(self.registry.raw(IMAGE + ':latest'), future)
        self.assertEqual(self.registry.writes, [IMAGE + ':v0.2.0-beta.7'])

    def test_existing_alias_must_resolve_to_an_immutable_version(self):
        self.registry.refs[IMAGE + ':latest'] = b'unknown manifest'
        self.registry.versions[IMAGE + ':latest'] = '0.2.0-beta.6'
        with self.assertRaisesRegex(ValueError, 'Latest is not an exact published version'):
            self.send(visibility='public')
        self.assertEqual(self.registry.writes, [])

    def test_unknown_registry_reads_and_racing_tags_fail_closed(self):
        def unavailable(_): raise RuntimeError('Unknown registry response')
        self.registry.raw = unavailable
        with self.assertRaises(RuntimeError): self.send()
        self.assertFalse(self.registry.writes)
        self.registry=FakeRegistry('0.2.0-beta.7'); calls=0
        def changing(_):
            nonlocal calls
            calls+=1
            return None if calls==1 else b'concurrent'
        self.registry.raw = changing
        with self.assertRaises(ValueError): self.send(tag='dev-'+SHA)
        self.assertFalse(self.registry.writes)

    def test_mismatched_version_digest_blocks_latest(self):
        def altered_push(_, destination):
            self.registry.refs[destination] = b'changed manifest'
        self.registry.push = altered_push
        with self.assertRaisesRegex(RuntimeError, 'Version publication could not be verified'):
            self.send(visibility='public')
        self.assertIsNone(self.registry.raw(IMAGE + ':latest'))

    def test_hash_lock_preserves_all_pins_and_binary_only_installation(self):
        root=Path(__file__).resolve().parents[1]
        pins=[s for s in (root/'requirements.txt').read_text().splitlines() if s and not s.startswith('#')]
        locked=[s.removesuffix(' \\') for s in (root/'requirements.lock').read_text().splitlines() if '==' in s]
        self.assertEqual(pins, locked)
        docker=(root/'Dockerfile').read_text()
        for required in ('--require-hashes','--only-binary=:all:','COPY docs/third-party/', 'org.opencontainers.image.revision'):
            self.assertIn(required,docker)


class RegistryTests(unittest.TestCase):
    def test_crane_push_selects_one_layout_descriptor_and_tag_uses_digest(self):
        registry = Registry()
        version_ref = IMAGE + ':v0.2.0-beta.7'
        source = IMAGE + '@sha256:' + 'b' * 64
        with patch('publish_image.subprocess.run') as run:
            registry.push('/tmp/tested-layout', version_ref)
            self.assertEqual(run.call_args.args[0], ['crane', 'push', '/tmp/tested-layout', version_ref])
            registry.tag(source, 'latest')
            self.assertEqual(run.call_args.args[0], ['crane', 'tag', source, 'latest'])

    def test_login_uses_stdin_for_token(self):
        with patch('publish_image.subprocess.run') as run:
            Registry().login('actor', 'synthetic-password')
        self.assertEqual(run.call_args.args[0], [
            'crane', 'auth', 'login', '--username', 'actor', '--password-stdin', 'ghcr.io'])
        self.assertEqual(run.call_args.kwargs['input'], b'synthetic-password')
        self.assertTrue(run.call_args.kwargs['capture_output'])

    def test_only_exact_manifest_absence_is_accepted(self):
        ref = IMAGE + ':missing'
        repository = IMAGE.removeprefix('ghcr.io/')
        prefix = f'Error: fetching manifest {ref}: GET https://ghcr.io/v2/{repository}/manifests/missing: '
        missing = prefix + 'MANIFEST_UNKNOWN: manifest unknown'
        cases = [
            (missing, None),
            (prefix + 'UNAUTHORIZED: MANIFEST_UNKNOWN: manifest unknown', 'UNAUTHORIZED'),
            (prefix + 'NAME_UNKNOWN: repository name not known', 'NAME_UNKNOWN'),
            (prefix + 'unexpected status code 503: ' + missing, '503'),
            (prefix + 'x509: certificate signed by unknown authority', 'TLS certificate'),
            (prefix + 'dial tcp: lookup ghcr.io: no such host', 'DNS lookup'),
            (missing.replace('/manifests/missing', '/manifests/other'), 'MANIFEST_UNKNOWN'),
        ]
        for message, reason in cases:
            with self.subTest(message=message), patch('publish_image.subprocess.run',
                    side_effect=subprocess.CalledProcessError(1, [], stderr=message.encode())):
                if reason is None:
                    self.assertIsNone(Registry().raw(ref))
                else:
                    with self.assertRaisesRegex(RuntimeError, reason):
                        Registry().raw(ref)

    def test_failed_crane_commands_never_log_credentials_or_raw_output(self):
        stderr = (b'Error: PUT https://actor:synthetic-password@ghcr.io/v2/repo/manifests/version'
                  b'?token=synthetic-token: DENIED: Authorization: Bearer synthetic-bearer\n'
                  b'::error::synthetic-injection')
        failure = subprocess.CalledProcessError(1, ['crane'], output=b'synthetic-stdout', stderr=stderr)
        with patch('publish_image.subprocess.run', side_effect=failure):
            try:
                Registry().push('/tmp/tested-layout', IMAGE + ':v0.2.0-beta.7')
            except RuntimeError as error:
                rendered = ''.join(traceback.format_exception(error))
                self.assertIn('Crane push failed (exit 1): DENIED', rendered)
                self.assertNotIn('synthetic-', rendered)
            else:
                self.fail('Expected a sanitized failure')

    def test_crane_timeout_does_not_imply_absence(self):
        failure = subprocess.TimeoutExpired(['crane'], 300, stderr=b'synthetic-token')
        with patch('publish_image.subprocess.run', side_effect=failure):
            with self.assertRaisesRegex(RuntimeError, '^Crane manifest timed out after 300 seconds$'):
                Registry().raw(IMAGE + ':latest')


class ComposePolicyTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('docker'), 'Docker Compose CLI is unavailable')
    def test_prebuilt_and_source_build_have_same_runtime_identity_and_hardening(self):
        root=Path(__file__).resolve().parents[1]
        env={**os.environ, 'TANDOOR_URL':'https://tandoor.example.invalid','IMAGE_TAG':'dev-'+'a'*40,
             'PUBLIC_PATH':'/bring-sync','TANDOOR_SESSION_COOKIE':'sessionid','BRIDGE_PORT':'8080',
             'TANDOOR_INSTANCE_ID':'00000000-0000-4000-8000-000000000001'}
        def config(name):
            return json.loads(subprocess.check_output(['docker','compose','--env-file','.env.example','-f',name,
                'config','--format','json'],cwd=root,env=env))
        pulled,built=config('docker-compose.yml'),config('compose-build.yaml')
        p,b=pulled['services']['tandoor_bring'],built['services']['tandoor_bring']
        self.assertNotIn('build',p);self.assertIn('build',b)
        self.assertEqual(p['environment']['TANDOOR_INSTANCE_ID'], env['TANDOOR_INSTANCE_ID'])
        for field in ('volumes','ports','read_only','user','cap_drop','security_opt','tmpfs','healthcheck','environment'):
            self.assertEqual(p[field], b[field])
        self.assertTrue(p['image'].startswith(IMAGE+':dev-'))
        self.assertEqual(p['ports'][0]['host_ip'],'127.0.0.1')
        self.assertEqual(b['image'],'tandoor-bring-sync:local')
        env.update(TANDOOR_HOST='tandoor.example.invalid', TRAEFIK_NETWORK='test-proxy',
                   TRAEFIK_ENTRYPOINT='websecure', TRAEFIK_CERT_RESOLVER='letsencrypt',
                   TRAEFIK_ROUTER_PRIORITY='100', PUBLIC_PATH='/bring-sync')
        traefik=config('compose-traefik.yaml')
        t=traefik['services']['tandoor_bring']
        self.assertNotIn('build',t)
        self.assertNotIn('ports',t)
        self.assertEqual(t['image'],p['image'])
        for field in ('volumes','read_only','user','cap_drop','security_opt','tmpfs',
                      'environment','restart','init','pids_limit','mem_limit','cpus','logging'):
            self.assertEqual(t[field],p[field])
        self.assertEqual(traefik['volumes'],pulled['volumes'])
        self.assertTrue(traefik['networks']['proxy_net']['external'])
        self.assertEqual(traefik['networks']['proxy_net']['name'],'test-proxy')
        self.assertIn('proxy_net',t['networks'])
        labels=t['labels']
        self.assertEqual(labels['traefik.enable'],'true')
        self.assertEqual(labels['traefik.docker.network'],'test-proxy')
        self.assertEqual(labels['traefik.http.routers.tandoor-bring.rule'],
                         'Host(`tandoor.example.invalid`) && (Path(`/bring-sync`) || PathPrefix(`/bring-sync/`))')
        self.assertEqual(labels['traefik.http.routers.tandoor-bring.priority'],'100')
        self.assertEqual(labels['traefik.http.routers.tandoor-bring.entrypoints'],'websecure')
        self.assertEqual(labels['traefik.http.routers.tandoor-bring.tls.certresolver'],'letsencrypt')
        self.assertEqual(labels['traefik.http.routers.tandoor-bring.middlewares'],'tandoor-bring-strip')
        self.assertEqual(labels['traefik.http.middlewares.tandoor-bring-strip.stripprefix.prefixes'],'/bring-sync')
        self.assertEqual(labels['traefik.http.services.tandoor-bring.loadbalancer.server.port'],'8080')
        for tag in ('latest', 'v0.2.0-beta.2'):
            env['IMAGE_TAG'] = tag
            for name in ('docker-compose.yml', 'compose-traefik.yaml'):
                self.assertEqual(config(name)['services']['tandoor_bring']['image'], f'{IMAGE}:{tag}')
        env.pop('IMAGE_TAG')
        self.assertEqual(config('docker-compose.yml')['services']['tandoor_bring']['image'],
                         IMAGE + ':latest')
