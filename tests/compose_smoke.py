"""Pull an image into an otherwise empty two-file installation; disposable only.

A loopback registry substitutes for GHCR, so CI publishes no project packages and
needs no production credentials. Application configuration/hardening is unchanged.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tarfile
import time
import uuid


def main():
    image = sys.argv[1]
    archive = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
    project = 'bridge-install-' + uuid.uuid4().hex[:12]
    registry = project + '-registry'
    env = os.environ.copy()
    for key in ('DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_TLS', 'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH',
                'TANDOOR_URL', 'TANDOOR_INSTANCE_ID', 'IMAGE_TAG', 'PUBLIC_PATH', 'TANDOOR_SESSION_COOKIE', 'BRIDGE_PORT', 'COMPOSE_FILE'):
        env.pop(key, None)
    base = ['docker', '--host=unix:///var/run/docker.sock']

    def run(*args, cwd=None):
        return subprocess.check_output([*base, *args], env=env, cwd=cwd, text=True, timeout=120).strip()

    remote = None
    with tempfile.TemporaryDirectory() as directory:
        def compose(*args):
            return run('compose', '--project-name', project, *args, cwd=directory)

        try:
            run('run', '-d', '--name', registry, '-p', '127.0.0.1::5000', 'registry:2.8.3')
            for _ in range(50):
                logs = subprocess.check_output([*base, 'logs', registry], env=env,
                    stderr=subprocess.STDOUT, text=True, timeout=10)
                if 'listening on' in logs:
                    break
                time.sleep(0.1)
            else:
                raise AssertionError('Disposable registry did not start')
            port = json.loads(run('inspect', registry))[0]['NetworkSettings']['Ports']['5000/tcp'][0]['HostPort']
            prefix = '127.0.0.1:' + port + '/disposable/bridge'
            remote = prefix + ':tested'
            if archive is not None:
                # Exercise the publication transport on loopback only: preserve
                # the exact tested OCI index, not a Docker reserialization.
                oci_target = remote
                sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
                from image_bundle import materialize
                with tempfile.TemporaryDirectory(prefix='tested-layout-') as layout:
                    materialize(archive, layout)
                    subprocess.run(['skopeo', 'copy', '--all', '--preserve-digests', '--dest-tls-verify=false',
                        'oci:' + layout + ':tested', 'docker://' + oci_target], check=True, timeout=120)
                raw = subprocess.check_output(['skopeo', 'inspect', '--tls-verify=false', '--raw',
                    'docker://' + oci_target], timeout=30)
                with tarfile.open(archive) as stream:
                    expected = json.load(stream.extractfile('index.json'))['manifests'][0]['digest']
                assert 'sha256:' + hashlib.sha256(raw).hexdigest() == expected
            else:
                run('tag', image, remote)
                run('push', remote)
                run('image', 'rm', remote)
            # Two files only: no checkout, Dockerfile, Python sources or build context.
            source = Path(__file__).resolve().parents[1] / 'docker-compose.yml'
            Path(directory, 'docker-compose.yml').write_text(source.read_text().replace(
                'ghcr.io/mrhydesevilbrother/tandoor-bring-sync', prefix))
            Path(directory, '.env').write_text('TANDOOR_URL=https://tandoor.example.invalid\nTANDOOR_INSTANCE_ID=00000000-0000-4000-8000-000000000001\nIMAGE_TAG=tested\nBRIDGE_PORT=0\n')
            assert sorted(p.name for p in Path(directory).iterdir()) == ['.env', 'docker-compose.yml']
            config = json.loads(compose('config', '--format', 'json'))
            service = config['services']['tandoor_bring']
            assert service['image'] == remote and 'build' not in service
            assert service['read_only'] and service['user'] == '10001:10001'
            assert service['cap_drop'] == ['ALL'] and service['security_opt'] == ['no-new-privileges:true']
            assert service['ports'][0]['host_ip'] == '127.0.0.1'
            assert service['volumes'][0]['source'] == 'bridge_data'
            compose('pull')
            compose('up', '-d', '--no-build', '--wait', '--wait-timeout', '60')
            container = compose('ps', '-q', 'tandoor_bring')
            actual = json.loads(run('inspect', container))[0]
            assert actual['State']['Health']['Status'] == 'healthy'
            assert actual['NetworkSettings']['Ports']['8080/tcp'][0]['HostIp'] == '127.0.0.1'
            assert next(m['Name'] for m in actual['Mounts'] if m['Destination'] == '/data') == project + '_bridge_data'
            label = run('exec', container, 'python', '-c',
                "from selfservice.version import VERSION; print(VERSION)")
            labels = json.loads(run('image', 'inspect', image))[0]['Config']['Labels']
            assert labels['org.opencontainers.image.version'] == label
            assert labels['org.opencontainers.image.source'] == 'https://github.com/MrHydesEvilBrother/tandoor-bring-sync'
            # Inactive source selection prevents even synthetic external API reads.
            original = run('exec', container, 'python', '-c', '''
import hashlib
from selfservice.vault import Vault
v=Vault('/data')
p=v.create_connection(1,{'schema':2,'user_id':1,'tandoor_url':'https://tandoor.example.invalid',
 'tandoor_token':'disposable-token','bring_email':'disposable@example.invalid','bring_password':'disposable-password',
 'bring_list_uuid':'disposable-list','mode':'own','source_selection':{'list_ids':[7],'include_unassigned':False},'links':{}})
print(p['connection_id']+':'+hashlib.sha256(v.key_bytes).hexdigest())
v.close()
''')
            for action in (('restart',), ('up', '-d', '--no-build', '--force-recreate')):
                compose(*action)
                container = compose('ps', '-q', 'tandoor_bring')
                for _ in range(30):
                    try:
                        retained = run('exec', container, 'python', '-c', '''
import hashlib,os
from selfservice.vault import Vault
assert os.getuid()==10001
v=Vault('/data');p=v.list_connections(1)[0]
assert p['tandoor_token']=='disposable-token' and p['bring_password']=='disposable-password'
print(p['connection_id']+':'+hashlib.sha256(v.key_bytes).hexdigest());v.close()
''')
                        break
                    except subprocess.CalledProcessError:
                        time.sleep(0.2)
                else:
                    raise AssertionError('Restart did not preserve the installation')
                assert retained == original
            print('PASS: pull-only two-file Compose install, OCI version, loopback, hardening, health, stable service/volume, restart and recreation')
        finally:
            subprocess.run([*base, 'compose', '--project-name', project, 'down', '--volumes'], cwd=directory,
                           env=env, capture_output=True, timeout=60)
            subprocess.run([*base, 'rm', '-f', registry], env=env, capture_output=True, timeout=30)
            if remote:
                subprocess.run([*base, 'image', 'rm', remote], env=env, capture_output=True, timeout=30)


if __name__ == '__main__':
    main()
