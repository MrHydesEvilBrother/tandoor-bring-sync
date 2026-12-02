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
import unittest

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
    def __init__(self, raw, version):
        self.raw_candidate, self.candidate_version = raw, version
        self.refs, self.versions, self.writes = {}, {}, []
    def raw(self, ref): return self.refs.get(ref)
    def version(self, ref): return self.versions[ref]
    def tags(self, image): return [r[len(image)+1:] for r in self.refs if r.startswith(image + ':')]
    def copy(self, source, destination):
        self.writes.append(destination)
        self.refs[destination] = self.raw_candidate
        self.versions[destination] = self.candidate_version


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.paths, self.archive, self.raw = fixture(self.temp.name)
        self.registry = FakeRegistry(self.raw, '0.2.0-beta.7')

    def send(self, version='0.2.0-beta.7', tag='v0.2.0-beta.7', **kwargs):
        return publish(self.archive, SHA, version, tag, registry=self.registry, **kwargs)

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
        with self.assertRaises(ValueError): self.send(tag='dev-' + SHA, create_alias=True)
        for tag in ('latest','beta','dev-short','v1.0.0'):
            with self.assertRaises(ValueError): self.send(tag=tag)

    def test_immutable_version_existing_different_content_never_overwrites(self):
        self.registry.refs[IMAGE + ':v0.2.0-beta.7'] = b'different manifest'
        with self.assertRaises(ValueError): self.send(create_alias=True)
        self.assertEqual(self.registry.writes, [])

    def test_identical_rerun_and_resume_after_version_commit_do_not_republish_version(self):
        self.send(); self.send(create_alias=True); self.send(create_alias=True)
        self.assertEqual(self.registry.writes, [IMAGE + ':v0.2.0-beta.7', IMAGE + ':beta'])
        self.assertEqual(self.registry.raw(IMAGE + ':beta'), self.raw)

    def test_lost_version_response_recovers_by_observation_without_overwriting(self):
        copy = self.registry.copy
        def lost(source, destination):
            copy(source, destination)
            raise RuntimeError('Synthetic response lost after registry commit')
        self.registry.copy = lost
        with self.assertRaises(RuntimeError): self.send(create_alias=True)
        self.registry.copy = copy
        self.send(create_alias=True)
        self.assertEqual(self.registry.writes, [IMAGE + ':v0.2.0-beta.7', IMAGE + ':beta'])

    def test_beta_never_creates_latest_and_stable_never_creates_beta(self):
        self.send(create_alias=True)
        self.assertNotIn(IMAGE + ':latest', self.registry.refs)
        _, archive, raw = fixture(self.temp.name, '1.0.0')
        registry=FakeRegistry(raw, '1.0.0')
        publish(archive, SHA, '1.0.0', 'v1.0.0', create_alias=True, registry=registry)
        self.assertEqual(set(registry.refs), {IMAGE + ':v1.0.0', IMAGE + ':latest'})

    def test_alias_not_created_for_old_version_and_existing_alias_never_moves_backwards(self):
        future = b'newer reviewed manifest'
        self.registry.refs[IMAGE + ':v0.2.0-beta.8'] = future
        with self.assertRaises(ValueError): self.send(create_alias=True)
        self.assertEqual(self.registry.writes, [])
        self.registry.refs[IMAGE + ':beta'] = future
        self.registry.versions[IMAGE + ':beta'] = '0.2.0-beta.8'
        self.send()
        self.assertEqual(self.registry.raw(IMAGE + ':beta'), future)
        self.assertEqual(self.registry.writes, [IMAGE + ':v0.2.0-beta.7'])

    def test_existing_alias_advances_even_if_creation_was_not_requested(self):
        self.registry.refs[IMAGE + ':v0.2.0-beta.6'] = b'old'
        self.registry.refs[IMAGE + ':beta'] = b'old'
        self.registry.versions[IMAGE + ':beta'] = '0.2.0-beta.6'
        self.send()
        self.assertEqual(self.registry.writes[-1], IMAGE + ':beta')

    def test_unknown_registry_reads_and_racing_tags_fail_closed(self):
        def unavailable(_): raise RuntimeError('Unknown registry response')
        self.registry.raw = unavailable
        with self.assertRaises(RuntimeError): self.send()
        self.assertFalse(self.registry.writes)
        self.registry=FakeRegistry(self.raw, '0.2.0-beta.7'); calls=0
        def changing(_):
            nonlocal calls
            calls+=1
            return None if calls==1 else b'concurrent'
        self.registry.raw = changing
        with self.assertRaises(ValueError): self.send(tag='dev-'+SHA)
        self.assertFalse(self.registry.writes)

    def test_transport_does_not_treat_auth_network_or_timeout_as_absence(self):
        class Failed(Registry):
            def __init__(self, message): self.message=message
            def command(self, *args): raise subprocess.CalledProcessError(1,args,stderr=self.message)
        for message in (b'401 Unauthorized', b'TLS certificate error', b'connection timeout', b'503 unavailable',
                        b'401 Unauthorized: manifest unknown'):
            with self.assertRaises(RuntimeError): Failed(message).raw('synthetic')
        self.assertIsNone(Failed(b'MANIFEST_UNKNOWN: manifest unknown').raw('synthetic'))

    def test_hash_lock_preserves_all_pins_and_binary_only_installation(self):
        root=Path(__file__).resolve().parents[1]
        pins=[s for s in (root/'requirements.txt').read_text().splitlines() if s and not s.startswith('#')]
        locked=[s.removesuffix(' \\') for s in (root/'requirements.lock').read_text().splitlines() if '==' in s]
        self.assertEqual(pins, locked)
        docker=(root/'Dockerfile').read_text()
        for required in ('--require-hashes','--only-binary=:all:','COPY docs/third-party/', 'org.opencontainers.image.revision'):
            self.assertIn(required,docker)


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
        env.pop('IMAGE_TAG')
        rejected=subprocess.run(['docker','compose','--env-file','.env.example','config','--quiet'],cwd=root,env=env,capture_output=True)
        self.assertNotEqual(rejected.returncode,0)
        self.assertIn(b'Choose a published IMAGE_TAG',rejected.stderr)
