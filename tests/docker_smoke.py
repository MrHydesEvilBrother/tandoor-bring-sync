"""Smoke-test a local image without external accounts; use a disposable volume."""
import argparse
import os
import subprocess
import time
import uuid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", nargs="?", default="tandoor-bring-sync:local")
    parser.add_argument("previous_image", nargs="?")
    parser.add_argument("--check-runtime", action="store_true", help="Check a current image for worker health and the absence of pip")
    args = parser.parse_args()
    image, previous_image = args.image, args.previous_image
    health_paths = ('/health', '/health/worker') if args.check_runtime else ('/health',)
    name = "bridge-smoke-" + uuid.uuid4().hex[:12]
    volume = name + "-data"
    instance_id = str(uuid.uuid4())
    settings = ('-e', 'TANDOOR_URL=https://tandoor.example.invalid', '-e', f'TANDOOR_INSTANCE_ID={instance_id}')
    env = os.environ.copy()
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
        env.pop(key, None)
    command = ["docker", "--host=unix:///var/run/docker.sock"]

    def docker(*args):
        return subprocess.check_output(command + list(args), env=env, text=True, timeout=30).strip()

    def start():
        docker("run", "-d", "--name", name, "--read-only", "--cap-drop=ALL",
               "--security-opt=no-new-privileges:true",
               "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m,uid=10001,gid=10001",
               "--mount", f"type=volume,src={volume},dst=/data",
               *settings, "--network=none", image)
        for _ in range(30):
            probe = subprocess.run(command + ["exec", name, "python", "-c",
                "import urllib.request; "
                "assert all(urllib.request.urlopen('http://127.0.0.1:8080' + path, timeout=2).read()==b'ok' "
                f"for path in {health_paths!r})"],
                env=env, capture_output=True, timeout=10)
            if probe.returncode == 0:
                return
            time.sleep(0.2)
        raise RuntimeError("Container or worker health check failed")

    try:
        docker("volume", "create", volume)
        # Initialize the actual image's fresh vault as UID 10001 on a disposable volume.
        # This helper starts no application/worker and performs no network calls.
        original_id = docker("run", "--rm", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true", "--network=none",
            "--mount", f"type=volume,src={volume},dst=/data", "--entrypoint", "python", image, "-c", '''
import os
from unittest.mock import patch
from selfservice.vault import STORAGE_VERSION,Vault
os.umask(0o077)
original={'schema':1,'user_id':1,'tandoor_url':'https://tandoor.example.invalid',
          'tandoor_token':'synthetic-token','bring_email':'test@example.invalid',
          'bring_password':'synthetic-password','bring_list_uuid':'synthetic-list',
          'list_id':7,'mode':'own','links':{},'last_error':'sync_warning','last_success':1234,
          'warnings':['retained warning']}
vault=Vault('/data')
key=vault.key_bytes
vault.put(original)
assert vault.get(1)==original
assert vault.db.execute('PRAGMA user_version').fetchone()[0]==STORAGE_VERSION
print(vault.connection_refs()[0][1])
# Exercise C2a storage without touching the production worker or remote services.
# Synthetic evidence is sealed in this offline helper; it grants no write authority.
import time
from dataclasses import replace
from selfservice import ownership as facts
from selfservice.ledger import OwnershipLedger
from selfservice.coordination import ConnectionLedgerCoordinator
from selfservice.sources import SourceSelection
document=vault.list_connections(1)[0]
snapshot=facts.OwnershipSnapshot(document['connection_id'],1,facts._binding(key,document),
    SourceSelection((7,)),(facts.Observation('1',1,(7,),'selected',True),),frozenset(),time.monotonic(),facts._PROCESS)
snapshot=replace(snapshot,seal=facts._mac(key,'ownership.snapshot.v1',facts._payload(snapshot)))
ledger=OwnershipLedger(vault)
proposal=ledger.propose(1,document['connection_id'],['1'],[snapshot],connection_revision=0,generation=0)
transition=ConnectionLedgerCoordinator(vault).reserve_with_labels(1,document['connection_id'],proposal.operation_id,[snapshot],
    operation_revision=0,connection_revision=0,generation=0,labels={'bring_list_name':'Atomic synthetic label'})
reservation=transition.reservation
assert transition.connection['revision']==1 and not transition.authorizes_remote_writes
# Evidence for the old revision cannot authorize a subsequent local attempt.
document=transition.connection
snapshot=replace(snapshot,binding=facts._binding(key,document),seal='')
snapshot=replace(snapshot,seal=facts._mac(key,'ownership.snapshot.v1',facts._payload(snapshot)))
ledger.mark_attempted(1,document['connection_id'],reservation.operation_id,[snapshot],
    operation_revision=1,connection_revision=1,generation=0)
assert not reservation.authorizes_remote_writes
# Add one explicitly archived expanded mapping with synthetic evidence, offline.
from selfservice.mapping_review import local_fingerprint
p={**original,'schema':2,'user_id':2,
   'tandoor_token':'synthetic-archive-token','bring_list_uuid':'archive-destination','source_selection':{'list_ids':[90],'include_unassigned':True},
   'source_selection_active':True,'source_config_revision':1,
   'links':{'90':{'t':{'name':'Synthetic archived','spec':'','checked':False},
                  'b':{'name':'Synthetic archived','spec':'','status':'purchase'},
                  'review_reason':'bring_missing','missing':0}}}
# This archive is pre-existing compatibility state, independent of activation.
with patch.object(vault,'check_candidate'):
    p=vault.create_connection(2,p)
evidence={'eligible':True,'source_state':'unobserved','snapshot_state':'unobserved',
          'detail_state':'not_found','t':None,'b':None,'membership':None,
          'reasons':['unobserved','bring_missing']}
vault.resolve_mapping(2,p['connection_id'],p['revision'],'90',local_fingerprint(p),evidence)
assert vault.list_connections(2)[0]['links']['90']['resolved']['entry_id']=='90'
from selfservice.activation import mark_reviewed_owner
with vault._transaction():
    mark_reviewed_owner(vault,2)
# Persist a separate production intent, offline, with no delivery. Destination
# assignment is reusable ownership rather than a per-operation reservation.
from selfservice.coordination import SynchronizationCoordinator
production={**original,'schema':2,'user_id':3,
            'tandoor_token':'synthetic-intent-token','bring_list_uuid':'journal-destination','list_id':91,'links':{}}
with patch.object(vault,'check_candidate'):
    production=vault.create_connection(3,production)
coordinator=SynchronizationCoordinator(vault,3,production['connection_id'])
coordinator.observe_scope(production,'91',{'id':91,'created_by':{'id':3},'shopping_lists':[{'id':91}]})
t={'name':'Synthetic intent','spec':'','checked':False}
b={'name':'Synthetic intent','spec':'','status':'purchase'}
intent=coordinator.begin(production,'91','bring_add',t,None,t,b)
assert intent['state']=='attempted'
# Exercise B2 activation in the actual image with fully synthetic scope reads.
import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock
from selfservice.activation import read_activation
first={**original,'schema':2,'user_id':4,
       'tandoor_token':'synthetic-multi-token','bring_list_uuid':'multi-first','links':{},'source_selection':{'list_ids':[71],'include_unassigned':True},
       'source_selection_active':True,'source_config_revision':1}
with patch.object(vault,'check_candidate'):
    first=vault.create_connection(4,first)
second={**original,'schema':2,'user_id':4,
        'tandoor_token':'synthetic-multi-token','bring_list_uuid':'multi-second','list_id':72,'links':{},'connection_id':str(__import__('uuid').uuid4())}
class SyntheticSource:
    def __init__(self,session,cfg):
        self.owner={'synthetic-token':1,'synthetic-archive-token':2,'synthetic-intent-token':3,'synthetic-multi-token':4}[cfg.tandoor_token]
    async def current_user_id(self):return self.owner
    async def entries(self):
        if self.owner!=4:
            return []
        return [{'id':i,'food':{'name':'Synthetic multi '+str(i)},'unit':None,'amount':'1',
                 'checked':False,'created_by':{'id':4},'shopping_lists':[{'id':source}]}
                for i,source in [(71,71),(72,72)]]
with patch('selfservice.setup.TandoorClient',SyntheticSource),patch('selfservice.setup.tandoor_lists',
        AsyncMock(return_value=[{'id':i,'name':str(i)} for i in (7,90,91,71,72)])):
    evidence=asyncio.run(read_activation(vault,second,None))
vault.activate_connection(4,{k:value for k,value in second.items() if k!='connection_id'},cid=second['connection_id'],evidence=evidence)
assert all(d['independent_active'] for d in vault.list_connections(4))
assert len(vault.list_connections(4))==2
vault.close()
''')
        if previous_image:
            # Optional actual pre-C2a image regression; no worker/network starts.
            rejected = subprocess.run(command + ["run", "--rm", "--read-only", "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true", "--network=none", "--mount",
                f"type=volume,src={volume},dst=/data", "--entrypoint", "python", previous_image,
                "-c", "from selfservice.vault import Vault; Vault('/data')"],
                env=env, capture_output=True, text=True, timeout=30)
            assert rejected.returncode != 0 and "Unexpected or empty vault storage schema" in rejected.stderr, \
                "Previous image did not safely reject storage version 5"
        docker("run", "--rm", "--read-only", "--cap-drop=ALL", "--network=none",
               "--mount", f"type=volume,src={volume},dst=/data", *settings,
               "--entrypoint", "python", image, "-m", "selfservice", "--adopt-tandoor-instance")
        start()
        if args.check_runtime:
            docker("exec", name, "python", "-c", '''
from importlib import metadata, util
from shutil import which

assert util.find_spec('pip') is None and util.find_spec('ensurepip') is None
assert all(which(name) is None for name in ('pip', 'pip3', 'pip3.12'))
assert all(dist.metadata['Name'].lower() != 'pip' for dist in metadata.distributions())
''')
            print("PASS: worker health and no pip or ensurepip in the runtime")
        first = docker("exec", name, "python", "-c",
            "import os,stat,hashlib; from pathlib import Path; from selfservice.i18n import translate; "
            "assert os.getuid()==10001; assert translate('de','connect')=='Verbinden'; "
            "assert os.statvfs('/app').f_flag & os.ST_RDONLY; "
            "status=dict(line.split(':',1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line); "
            "assert int(status['CapEff'].strip(),16)==0; assert status['NoNewPrivs'].strip()=='1'; "
            "p=Path('/data/vault.key'); assert stat.S_IMODE(p.stat().st_mode)==0o600; "
            "print(hashlib.sha256(p.read_bytes()).hexdigest())")
        docker("stop", name)
        docker("rm", name)
        start()
        second = docker("exec", name, "python", "-c",
            "import hashlib; from pathlib import Path; print(hashlib.sha256(Path('/data/vault.key').read_bytes()).hexdigest())")
        assert first == second, "Vault key changed during container recreation"
        retained_id = docker("exec", name, "python", "-c",
            "from selfservice.vault import Vault; v=Vault('/data'); p=v.get(1); "
            "assert p['tandoor_token']=='synthetic-token' and p['bring_password']=='synthetic-password'; "
            "assert p['last_success']==1234 and p['warnings']==['retained warning']; "
            "print(v.connection_refs()[0][1]); v.close()")
        assert retained_id == original_id, "Original connection identity changed during recreation"
        docker("exec", name, "python", "-c",
            "from pathlib import Path; from selfservice.vault import Vault; "
            "v=Vault('/data'); p=v.list_connections(2)[0]; a=p['links']['90']['resolved']; "
            "assert a['entry_id']=='90' and a['owner']==2 and a['generation']==1; "
            "assert a['connection_id']==p['connection_id'] and a['evidence']['detail_state']=='not_found'; "
            "assert b'Synthetic archived' not in v.db.execute('SELECT ciphertext FROM connections WHERE uid=2').fetchone()[0]; v.close()")
        docker("exec", name, "python", "-c", '''
from selfservice.vault import Vault
from selfservice.ledger import OwnershipLedger,validate_storage
v=Vault('/data'); p=v.list_connections(1)[0]; ledger=OwnershipLedger(v)
operations,claims=validate_storage(v)
assert len(operations)==1 and len(claims)==2
operation=next(iter(operations.values()))
assert operation['state']=='attempted' and operation['attempt_id']
# The unchanged worker may have advanced bookkeeping/error row revisions after
# startup. The isolated attempted operation must retain its committed binding.
assert p['bring_list_name']=='Atomic synthetic label'
assert p['revision']>=operation['connection_revision']==1
view=ledger.inspect(1,p['connection_id'],operation['id'])
assert view.attempted and not view.authorizes_remote_writes
uncertain=ledger.mark_uncertain(1,p['connection_id'],operation['id'],operation_revision=2)
assert uncertain.state=='uncertain'
for table in ('ownership_operations','ownership_claims'):
    for record in v.db.execute('SELECT * FROM '+table):
        text=str(record)
        assert 'synthetic-token' not in text and 'synthetic-list' not in text and 'tandoor.example.invalid' not in text
from selfservice.ledger import validate_authority,pending_intents
from selfservice.coordination import SynchronizationCoordinator
assignments,intents=validate_authority(v)
multi=v.list_connections(4)
assert len(multi)==2 and all(d['independent_active'] and d.get('pause_reason')!='phase_a_multiple' for d in multi)
assert {d['bring_list_uuid'] for d in multi}=={'multi-first','multi-second'}
assert len([h for a in assignments.values() for h in a['holders'] if h['owner']==4])==4
assert len(intents)==1
operation=next(iter(intents.values()))
assert operation['state']=='attempted' and operation['kind']=='bring_add'
production=v.list_connections(3)[0]
coordinator=SynchronizationCoordinator(v,3,production['connection_id'])
coordinator.uncertain(production,operation)
assert pending_intents(v,3,production['connection_id'])[0]['state']=='uncertain'
# Reviewed retirement is local-only and must survive reopening without releasing
# the unresolved item/destination or rewriting the original encrypted intent.
from selfservice.ledger import retirement_review
original=v.db.execute('SELECT * FROM sync_intents').fetchall()
binding,count=retirement_review(v,3,production['connection_id'])
assert count==1
v.retire_connection(3,production['connection_id'],expected_revision=production['revision'],expected_retirement=binding)
v.close()
v=Vault('/data')
assert v.get_connection(3,production['connection_id']) is None
assert v.db.execute('SELECT * FROM sync_intents').fetchall()==original
assignments,intents=validate_authority(v)
assert len(pending_intents(v,3,production['connection_id']))==1
holders=[h for a in assignments.values() for h in a['holders'] if h['owner']==3]
assert len(holders)==2 and all(h['disconnected'] for h in holders)
try:v.create_connection(3,{k:value for k,value in production.items() if k not in ('connection_id','revision')})
except RuntimeError as error:assert str(error)=='ownership_conflict'
else:raise AssertionError('Retired uncertain destination was acquired')
v.close()
''')
        docker("exec", name, "python", "-c",
            "import urllib.request,urllib.error; "
            "req=urllib.request.Request('http://127.0.0.1:8080/',headers={'Accept-Language':'de'});\n"
            "try: urllib.request.urlopen(req,timeout=2)\n"
            "except urllib.error.HTTPError as e: assert e.code==401 and e.headers['Referrer-Policy']=='same-origin' and 'anmelden' in e.read().decode()\n"
            "else: raise AssertionError('Anonymous access was accepted')")
        print("PASS: offline fresh storage, two independently activated B2 connections and reserved claims across recreation, durable production intent and assignment recreation, preserved credentials/status/identity, encrypted archive and attempted ledger across recreation, persisted uncertainty, reviewed retirement with retained original intents and successor fences, hardened startup, read-only root, zero capabilities, no-new-privileges, health, UID, translations, key mode/persistence, security policy and anonymous denial")
    finally:
        subprocess.run(command + ["rm", "-f", name], env=env, capture_output=True, timeout=30)
        subprocess.run(command + ["volume", "rm", volume], env=env, capture_output=True, timeout=30)


if __name__ == "__main__":
    main()
