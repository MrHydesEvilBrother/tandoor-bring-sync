"""Synthetic privacy boundaries, real encrypted state and the production worker."""
import html
import io
import json
import logging
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from bridge.config import BridgeError
from selfservice import diagnostics as diag
from selfservice.connections import validate_document, review_state
from selfservice.sources import SourceSelection
from selfservice.vault import Vault, STORAGE_VERSION
from test_service import profile
from test_sources import row
import test_sync_authority as worker_fixtures
import test_wizard as web_fixtures

PRIVATE_NAME = '<script>Private article & recipe</script>'
PRIVATE_QUANTITY = '987654.321'


class DiagnosticWorkerTests(unittest.IsolatedAsyncioTestCase):
    for method in ('asyncSetUp','asyncTearDown','create','current','cycle','intents','restart'):
        locals()[method] = getattr(worker_fixtures.AuthorityWorkerTests,method)

    async def prepared(self):
        self.vault.delete_connection(1,self.document['connection_id'])
        self.document=self.create(expanded=True,auto_delete=True,mode='own')
        self.document.update(source_names={'7':'Private Tandoor list'},bring_list_name='Private Bring list')
        self.vault.save_connection(1,self.document['connection_id'],self.document)
        r=row(1,[7]);r['food']['name']=PRIVATE_NAME;r['amount']=PRIVATE_QUANTITY
        self.rows[self.document['tandoor_token']]=[r]
        await self.cycle()
        self.secrets=[PRIVATE_NAME,PRIVATE_QUANTITY,self.document['tandoor_token'],
                      self.document['bring_password'],self.document['bring_email'],
                      self.document['connection_id'],self.document['bring_list_uuid'],
                      'Private Tandoor list','Private Bring list','sessionid=private-cookie']
        self.rows[self.document['tandoor_token']]=[]
        return time.time()

    def private_logs(self, capture):
        # Failure output itself must not echo the deliberately sensitive values.
        text='\n'.join(capture.output)
        self.assertTrue(all(value not in text for value in self.secrets),'Sensitive operator diagnostic')
        for record in capture.records:
            payload=json.loads(record.getMessage())
            self.assertEqual(set(payload),{'at','event','reason'})
            self.assertEqual(payload['at'][-1:],'Z')
            self.assertIn(payload['event'],diag.EVENTS);self.assertIn(payload['reason'],diag.REASONS)

    async def test_timer_restart_exact_wait_and_retained_removed_article(self):
        now=await self.prepared();count=len(self.deliveries)
        with self.assertLogs('selfservice',level='INFO') as logs:
            with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
            self.restart()
            with patch('selfservice.sync.time.time',return_value=now+599):await self.cycle()
            self.assertEqual(len(self.deliveries),count)
            with patch('selfservice.sync.time.time',return_value=now+600):await self.cycle()
        events=self.current()['activity']
        self.assertEqual([e['event'] for e in events],['candidate_started','removal_attempted','removal_verified'])
        self.assertEqual([e['at'] for e in events],[now,now+600,now+600])
        self.assertTrue(all(e.get('name')==PRIVATE_NAME and e.get('since')==now for e in events))
        self.assertNotIn('1',self.current()['links']);self.private_logs(logs)
        self.restart();self.assertEqual(self.current()['activity'],events)
        self.vault.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        raw=b''.join(p.read_bytes() for p in Path(self.temp.name).glob('profiles.sqlite3*'))
        self.assertTrue(all(value.encode() not in raw for value in self.secrets
                            if value!=self.document['connection_id']),'Plaintext diagnostic storage')
        self.assertEqual(self.vault.db.execute('PRAGMA user_version').fetchone()[0],STORAGE_VERSION)

    async def test_visible_scope_exit_and_disabling_cancel_timers_without_poll_chatter(self):
        now=await self.prepared()
        with self.assertLogs('selfservice',level='INFO') as logs:
            with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
            self.rows[self.document['tandoor_token']]=[row(1,[99])]
            await self.cycle()
            self.assertEqual(self.current()['activity'][-1]['reason'],'source_out_of_scope')
            self.rows[self.document['tandoor_token']]=[]
            await self.cycle()
            d=self.current()
            self.vault.configure_sources(1,d['connection_id'],d['revision'],SourceSelection((7,)),{},auto_delete=False)
        self.assertEqual(self.current()['activity'][-1]['reason'],'mode_disabled');self.private_logs(logs)
        count=len(self.current()['activity'])
        with self.assertNoLogs('selfservice',level='INFO'):
            for _ in range(3):await self.cycle()
        self.assertEqual(len(self.current()['activity']),count)

    async def test_failed_reads_cancel_and_log_one_coarse_failure_without_exception_text(self):
        now=await self.prepared()
        with self.assertLogs('selfservice',level='INFO') as logs:
            with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
            self.secrets.append('PrivateExceptionClass')
            error=type('PrivateExceptionClass',(BridgeError,),{})(
                ' '.join(self.secrets)+' https://private.invalid/?token=private\nprivate traceback')
            with patch('selfservice.sync.tandoor_detail',side_effect=error):
                await self.cycle();self.restart();await self.cycle()
        self.private_logs(logs)
        self.assertEqual([e['event'] for e in self.current()['activity']],
                         ['candidate_started','candidate_cancelled','sync_failed'])
        self.assertEqual(self.current()['activity'][-1]['reason'],'remote_read_error')
        self.assertNotIn('deletion_candidate',self.current()['links']['1'])

    async def test_uncertain_removal_never_claims_success_or_retries_after_restart(self):
        now=await self.prepared()
        with self.assertLogs('selfservice',level='INFO') as logs:
            with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
            self.failure='after'
            with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
            count=len(self.deliveries);self.restart();self.failure=None
            for _ in range(2):
                with patch('selfservice.sync.time.time',return_value=now+1202):await self.cycle()
        self.assertEqual(len(self.deliveries),count);self.assertIn('1',self.current()['links'])
        self.assertEqual([e['event'] for e in self.current()['activity']],
                         ['candidate_started','removal_attempted','removal_uncertain'])
        self.assertEqual(next(iter(self.intents().values()))['state'],'uncertain');self.private_logs(logs)

    async def test_broken_operator_sink_cannot_change_delivery_or_journal(self):
        now=await self.prepared()
        with patch.object(diag.LOG,'log',side_effect=RuntimeError(' '.join(self.secrets))):
            with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
            with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertNotIn('1',self.current()['links'])
        self.assertEqual(self.current()['activity'][-1]['event'],'removal_verified')
        self.assertEqual(next(iter(self.intents().values()))['state'],'completed')

    async def test_storage_unavailable_is_private_and_deduplicated(self):
        await self.prepared()
        with self.assertLogs('selfservice',level='WARNING') as logs:
            with patch.object(self.vault,'worker_documents',side_effect=RuntimeError(' '.join(self.secrets))):
                await self.cycle();await self.cycle()
        self.assertEqual(len(logs.records),1);self.private_logs(logs)

    async def test_uncertain_non_removal_write_is_recorded_without_disclosing_article(self):
        await self.prepared()
        self.rows[self.document['tandoor_token']]=[row(1,[7])]
        self.rows[self.document['tandoor_token']][0]['amount']='4'
        self.failure='before'
        with self.assertLogs('selfservice',level='WARNING') as logs:await self.cycle()
        self.private_logs(logs)
        self.assertEqual(self.current()['activity'][-1]['event'],'operation_uncertain')

    async def test_archiving_a_candidate_records_cancellation_without_discarding_protection(self):
        now=await self.prepared()
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        d=self.current();candidate=d['links']['1']['deletion_candidate'].copy()
        from selfservice.mapping_review import local_fingerprint
        self.vault.resolve_mapping(1,d['connection_id'],d['revision'],'1',local_fingerprint(d),
            {'eligible':True,'source_state':'unobserved','b':d['links']['1']['b']})
        self.assertEqual(self.current()['activity'][-1]['event'],'candidate_cancelled')
        self.assertEqual(self.current()['links']['1']['deletion_candidate'],candidate)
        with self.assertNoLogs('selfservice',level='INFO'):await self.cycle()

    async def test_foreign_adapter_cannot_record_another_owners_uncertainty(self):
        from selfservice.coordination import SynchronizationCoordinator
        from selfservice.ledger import LedgerError
        other=self.create(owner=2,source=8,destination='other',origin='https://other.invalid')
        t={'name':'Other private article','spec':'','checked':False}
        b={'name':t['name'],'spec':'','status':'purchase'}
        op=SynchronizationCoordinator(self.vault,2,other['connection_id']).begin(other,'2','bring_add',t,None,t,b)
        before=self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall()
        with self.assertRaises(LedgerError):
            SynchronizationCoordinator(self.vault,1,self.document['connection_id']).uncertain(other,op)
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall(),before)
        self.assertNotIn('activity',self.current())

    async def history_failure(self, phase):
        now=await self.prepared();count=len(self.deliveries);original=diag.update_history
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        def fail(before,after,extra=(),**kw):
            if any(code==phase for code,_,_ in extra):raise sqlite3.OperationalError('synthetic private disk failure')
            return original(before,after,extra,**kw)
        with patch.object(diag,'update_history',side_effect=fail):
            with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertFalse(any(e['event']=='removal_verified' for e in self.current()['activity']))
        self.assertEqual(len(self.deliveries),count+(phase=='removal_verified'))
        self.restart()
        with patch('selfservice.sync.time.time',return_value=now+1202):await self.cycle()
        self.assertEqual(len(self.deliveries),count+(phase=='removal_verified'))

    async def test_history_failure_before_attempt_cannot_authorize_removal(self):
        await self.history_failure('removal_attempted')

    async def test_history_failure_after_delivery_leaves_protected_uncertainty(self):
        await self.history_failure('removal_verified')
        self.assertEqual(next(iter(self.intents().values()))['state'],'uncertain')


class DiagnosticStorageTests(unittest.TestCase):
    def test_rolled_back_state_emits_no_committed_event(self):
        with tempfile.TemporaryDirectory() as directory:
            v=Vault(directory)
            try:
                d=v.create_connection(1,{**profile(),'schema':2})
                with self.assertNoLogs('selfservice',level='INFO'):
                    with self.assertRaises(sqlite3.OperationalError),v._transaction():
                        v._save(1,d['connection_id'],d,diagnostics=[('sync_failed','internal_error',None)])
                        raise sqlite3.OperationalError('synthetic failed commit')
                self.assertEqual(v.get_connection(1,d['connection_id']),d)
            finally:v.close()

    def test_count_age_size_pruning_and_caller_cannot_clear_saved_history(self):
        with tempfile.TemporaryDirectory() as directory:
            v=Vault(directory)
            try:
                d=v.create_connection(1,{**profile(),'schema':2})
                before=v.db.execute('SELECT * FROM ownership_assignments').fetchall()
                now=time.time()
                with patch.object(diag.time,'time',return_value=now),v._transaction():
                    v._save(1,d['connection_id'],d,diagnostics=[('sync_failed','internal_error',None)]*350)
                d=v.get_connection(1,d['connection_id'])
                self.assertEqual(len(d['activity']),300);validate_document(d,schema=2)
                self.assertTrue(all(len(json.dumps(e).encode())<=diag.MAX_EVENT_BYTES for e in d['activity']))
                d['activity']=[];v.save_connection(1,d['connection_id'],d)
                d=v.get_connection(1,d['connection_id']);self.assertEqual(len(d['activity']),300)
                with patch.object(diag.time,'time',return_value=now+diag.MAX_AGE):v.save_connection(1,d['connection_id'],d)
                self.assertEqual(v.get_connection(1,d['connection_id'])['activity'],[])
                self.assertEqual(v.db.execute('SELECT * FROM ownership_assignments').fetchall(),before)
            finally:v.close()

    def test_strict_schema_and_history_is_excluded_only_from_review_metadata(self):
        valid=diag.observation({},'sync_failed','internal_error')
        d={**profile(),'activity':[valid]}
        for rows in ([valid]*301,[{**valid,'name':'x'*129}],[{**valid,'at':float('nan')}],
                     [{**valid,'event':'arbitrary'}],[{**valid,'reason':[]}],[{**valid,'credentials':'private'}]):
            with self.assertRaises(ValueError):validate_document({**d,'activity':rows},schema=1)
        validate_document(d,schema=1)
        self.assertEqual(review_state(d),review_state(profile()))

    def test_operator_filter_suppresses_libraries_payloads_tracebacks_and_unapproved_codes(self):
        root=logging.getLogger();handlers=root.handlers[:];level=root.level;raises=logging.raiseExceptions
        try:
            with patch('sys.stderr',new_callable=io.StringIO) as output:
                diag.configure_logging()
                logging.getLogger('bring_api').critical(PRIVATE_NAME,exc_info=ValueError('private token'))
                logging.getLogger('aiohttp.server').error(PRIVATE_QUANTITY)
                diag.LOG.error(PRIVATE_NAME)
                diag.operator_event('not_allowed',PRIVATE_NAME)
                diag.operator_event('sync_failed','remote_read_error',at=1700000000)
                value=output.getvalue()
            self.assertTrue(PRIVATE_NAME not in value and PRIVATE_QUANTITY not in value,'Unsafe log output')
            self.assertEqual(json.loads(value),{'at':'2023-11-14T22:13:20Z','event':'sync_failed','reason':'remote_read_error'})
        finally:root.handlers[:]=handlers;root.setLevel(level);logging.raiseExceptions=raises

    def test_rotation_remains_three_five_megabyte_files(self):
        for name in ('docker-compose.yml','compose-traefik.yaml','compose-build.yaml'):
            text=Path(name).read_text()
            self.assertIn('driver: json-file',text)
            self.assertIn('max-size: "5m", max-file: "3"',text)


class DiagnosticUITests(unittest.IsolatedAsyncioTestCase):
    for method in ('asyncSetUp','asyncTearDown','idle_worker','snapshot','headers'):
        locals()[method]=getattr(web_fixtures.WizardTests,method)

    async def test_owner_bound_history_is_escaped_localized_read_only_and_expired_names_hidden(self):
        now=time.time();records=[]
        for uid,name in ((1,PRIVATE_NAME),(2,'Other private article')):
            records.append(self.vault.create_connection(uid,{**profile(),'schema':2,'user_id':uid,
                'mode':'own','bring_list_uuid':'destination-'+str(uid),'list_id':uid+6,
                'activity':[diag.observation({},'removal_verified','verified',at=now),
                            {**diag.observation({},'candidate_started','source_not_visible',at=now),'name':name},
                            {**diag.observation({},'sync_failed','checks_failed',at=now-diag.MAX_AGE),'name':'Expired private article'}]}))
        for language,title in (('en','Recent synchronization activity'),('de','Letzte Abgleichaktivitäten')):
            response=await self.client.get('/connections/'+records[0]['connection_id'],headers={**self.headers(),'Accept-Language':language})
            body=await response.text();self.assertEqual(response.status,200)
            self.assertTrue(title in body and html.escape(PRIVATE_NAME) in body,'Missing authenticated history')
            self.assertTrue(PRIVATE_NAME not in body and 'Other private article' not in body and 'Expired private article' not in body,'Unsafe activity rendering')
            self.assertEqual(response.headers['Cache-Control'],'no-store')
            self.assertIn('<time datetime=',body)
        for headers in ({},self.headers('user-two')):
            response=await self.client.get('/connections/'+records[0]['connection_id'],headers=headers)
            self.assertIn(response.status,(401,404))
            self.assertTrue(html.escape(PRIVATE_NAME) not in await response.text(),'Foreign history disclosed')
