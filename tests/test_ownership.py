"""C1 diagnostics use synthetic services; no grant, release or shopping writes."""
import asyncio
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from bridge.config import BridgeError
from selfservice.identity import source_item_uuid
from selfservice.reconciliation import approval
from selfservice.sources import SourceSelection
from selfservice.vault import STORAGE_TABLES, STORAGE_VERSION, Vault
from selfservice.worker import run_cycle
from selfservice import ownership as own
from test_service import profile, entry, FakeSource, FakeTarget
from test_sources import row


class OwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.vault=Vault(self.temp.name)
        self.sources={};self.targets={};self.rows={};self.available={};self.details={};self.remote_items={}
        self.patches=[patch.object(own,'TandoorClient',side_effect=lambda _,cfg:self.sources[cfg.tandoor_token]),
                      patch.object(own,'BringClient',side_effect=lambda _,cfg:self.targets[cfg.tandoor_token]),
                      patch.object(own,'tandoor_lists',AsyncMock(side_effect=lambda _,cfg:self.available[cfg.tandoor_token])),
                      patch.object(own,'tandoor_detail',AsyncMock(side_effect=lambda _,cfg,key:self.details.get((cfg.tandoor_token,key))))]
        for item in self.patches:item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches):item.stop()
        self.vault.close();self.temp.cleanup()

    def create(self,index=1,*,owner=1,source=7,mode='own',origin='https://tandoor.invalid',expanded=False,restored=False,**updates):
        document=profile();document.update(schema=2,user_id=owner,mode=mode,list_id=source,tandoor_url=origin,
            bring_list_uuid='target-'+str(index),tandoor_token='private-token-'+str(index),
            bring_email='private-'+str(index)+'@example.invalid',bring_password='private-password-'+str(index))
        if expanded:document.update(source_selection=SourceSelection((source,),True).document(),source_selection_active=True,source_config_revision=1)
        document.update(updates)
        # Only synthetic restored collision fixtures bypass creation checks; C1
        # never bypasses these guards in product code or creates any records.
        from selfservice.ledger import project_connection
        with patch.object(self.vault,'check_candidate') if restored else nullcontext():
            with patch.object(self.vault, '_project', side_effect=lambda d: project_connection(self.vault, d, migrating=True)) if restored else nullcontext():
                document=self.vault.create_connection(owner,document)
        token=document['tandoor_token'];self.rows[token]=[row(1,[source],owner=owner)]
        self.available[token]=[{'id':i,'name':'Source '+str(i)} for i in (7,8,9)]
        self.remote_items[token]={}
        source_client=SimpleNamespace(current_user_id=AsyncMock(return_value=owner),entries=AsyncMock(side_effect=lambda:self.rows[token]))
        target=SimpleNamespace(lists=AsyncMock(return_value=[{'uuid':document['bring_list_uuid'],'name':'Target'}]),api=SimpleNamespace())
        async def get_list(identifier):
            return SimpleNamespace(uuid=identifier,items=SimpleNamespace(purchase=[SimpleNamespace(uuid=key,itemId='Milk',specification='')
                for key in self.remote_items[token]],recently=[]))
        target.api.get_list=AsyncMock(side_effect=get_list)
        target.api.batch_update_list=AsyncMock(side_effect=AssertionError('Ownership must never write'))
        async def call(method,*args):return await method(*args)
        target._call=call;self.sources[token]=source_client;self.targets[token]=target
        return document

    def current(self,document):
        return self.vault.get_connection(document['user_id'],document['connection_id'])

    def link(self,document,key='1',*,archived=False):
        current=self.current(document)
        current['links'][key]={'t':{'name':'Milk','spec':'','checked':False},'b':{'name':'Milk','spec':'','status':'purchase'},
                               'missing':2,'missing_since':123,'review_reason':'bring_missing'}
        self.vault.save_connection(current['user_id'],current['connection_id'],current)
        if archived:
            from selfservice.mapping_review import local_fingerprint
            self.vault.resolve_mapping(current['user_id'],current['connection_id'],current['revision'],key,local_fingerprint(current),
                                       {'eligible':True,'source_state':'unobserved','b':None})
        self.remote_items[current['tandoor_token']][source_item_uuid(current,key)]=True
        return self.current(document)

    def pending(self,document,*,attempted=False,expired=False,invalidated=False):
        current=self.current(document)
        current['reconciliation']=approval(current,{'conflicts':{'99':{'t':{'name':'Milk','spec':'','checked':False},
                                                       'b':{'name':'Older milk','spec':'','status':'purchase'}}}},300)
        current['reconciliation']['items']['99']['attempted']=attempted
        if expired:
            current['reconciliation']['created_at']-=400;current['reconciliation']['deadline']-=400
        if invalidated:current['reconciliation']['invalidated']=True
        self.vault.save_connection(current['user_id'],current['connection_id'],current)
        return current

    async def snapshot(self,document,selection=None):
        return await own.read_snapshot(self.vault,document['user_id'],document['connection_id'],None,selection=selection)

    def analyze(self,document,snapshots,selection=None):
        return own.evaluate_ownership(self.vault,document['user_id'],document['connection_id'],snapshots,selection=selection)

    def unchanged(self):
        return self.vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall(),self.vault.db.total_changes

    def assert_no_writes(self):
        for target in self.targets.values():target.api.batch_update_list.assert_not_awaited()

    async def test_one_entry_has_proposal_without_ownership_or_remote_authorization(self):
        first=self.create();before=self.unchanged()
        result=self.analyze(first,[await self.snapshot(first)])
        self.assertEqual(result.verdict,'clear');self.assertEqual(len(result.claims),1)
        self.assertEqual(result.claims[0].state,own.ClaimState.PROPOSED)
        self.assertEqual(result.claims[0].identity.entry_id,'1')
        self.assertFalse(result.authorizes_remote_writes)
        self.assertIn('ownership_activation_disabled',result.activation_blockers)
        self.assertEqual(self.unchanged(),before);self.assert_no_writes()

    async def test_multi_source_membership_and_same_names_keep_entry_identity(self):
        first=self.create(expanded=True,source_selection=SourceSelection((7,8),True).document())
        self.rows[first['tandoor_token']]=[row(1,[7,8]),row(2,[7]),row(3,[])]
        result=self.analyze(first,[await self.snapshot(first)])
        self.assertEqual([claim.identity.entry_id for claim in result.claims],['1','2','3'])
        self.assertEqual(len({claim.bring_uuid for claim in result.claims}),3)
        self.assert_no_writes()

    async def test_two_named_sources_can_overlap_on_underlying_entry(self):
        first=self.create(source=7);second=self.create(2,owner=2,source=8,mode='shared')
        for document in (first,second):self.rows[document['tandoor_token']]=[row(1,[7,8],owner=1)]
        result=self.analyze(first,[await self.snapshot(first),await self.snapshot(second)])
        self.assertEqual(result.verdict,'conflict');self.assertIn('observed_entry_claim_conflict',result.conflicts)
        self.assertFalse(result.authorizes_remote_writes);self.assert_no_writes()

    async def test_separate_own_scopes_use_creator_identity_but_do_not_authorize_writes(self):
        first=self.create(source=7);second=self.create(2,owner=2,source=8)
        for document in (first,second):self.rows[document['tandoor_token']]=[row(1,[7,8],owner=1),row(2,[7,8],owner=2)]
        result=self.analyze(first,[await self.snapshot(first),await self.snapshot(second)])
        self.assertEqual(result.verdict,'clear');self.assertEqual([claim.identity.entry_id for claim in result.claims],['1'])
        self.assertFalse(result.authorizes_remote_writes);self.assert_no_writes()

    async def test_global_destination_ownership_is_independent_of_origin_or_account(self):
        identifier='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
        first=self.create(bring_list_uuid=identifier)
        second=self.create(2,owner=2,origin='https://elsewhere.invalid',bring_list_uuid=identifier.upper(),restored=True)
        result=self.analyze(first,[await self.snapshot(first)])
        self.assertEqual(result.verdict,'conflict');self.assertIn('destination_claim_conflict',result.conflicts)
        self.assertNotEqual(first['bring_email'],second['bring_email']);self.assert_no_writes()

    async def test_different_origins_do_not_share_entry_identity(self):
        first=self.create();self.create(2,owner=2,origin='https://elsewhere.invalid')
        result=self.analyze(first,[await self.snapshot(first)])
        self.assertEqual(result.verdict,'clear');self.assert_no_writes()

    async def test_origin_case_and_default_port_are_canonical_without_uuid_migration(self):
        first=self.create(origin='https://TANDOOR.invalid:443');second=self.create(2,owner=2,source=8,mode='shared')
        self.rows[first['tandoor_token']]=self.rows[second['tandoor_token']]=[row(1,[7,8],owner=1)]
        result=self.analyze(first,[await self.snapshot(first),await self.snapshot(second)])
        self.assertIn('observed_entry_claim_conflict',result.conflicts)
        self.assertEqual(result.claims[0].bring_uuid,source_item_uuid(first,'1'))
        self.assertEqual(own.entry_identity(first,'1'),own.entry_identity(second,'1'));self.assert_no_writes()

    async def test_existing_mapping_and_archive_keep_claim_outside_sources(self):
        first=self.link(self.create(expanded=True),archived=True)
        second=self.create(2,owner=2,source=8,mode='shared',restored=True)
        self.rows[first['tandoor_token']]=[row(1,[9])];self.rows[second['tandoor_token']]=[row(1,[8])]
        before=self.unchanged();result=self.analyze(second,[await self.snapshot(first),await self.snapshot(second)])
        self.assertIn('retained_entry_claim_conflict',result.conflicts)
        claims=own.inspect_claims(self.vault,1,first['connection_id'])
        self.assertEqual(claims[0].state,own.ClaimState.RETAINED)
        self.assertEqual(claims[0].basis,'archive');self.assertEqual(self.unchanged(),before);self.assert_no_writes()

    async def test_active_mappings_cannot_be_reassigned_when_creator_changes(self):
        first=self.link(self.create())
        second=self.create(2,owner=2,source=8,restored=True)
        for document in (first,second):self.rows[document['tandoor_token']]=[row(1,[7,8],owner=2)]
        result=self.analyze(second,[await self.snapshot(first),await self.snapshot(second)])
        self.assertIn('retained_entry_claim_conflict',result.conflicts)
        previous=self.analyze(first,[await self.snapshot(first),await self.snapshot(second)])
        self.assertEqual(previous.claims[0].visibility,'owner_out_of_scope')
        self.assertEqual(previous.claims[0].state,own.ClaimState.OWNED);self.assert_no_writes()

    async def test_move_between_selected_sources_keeps_legacy_bring_uuid(self):
        first=self.link(self.create(expanded=True,source_selection=SourceSelection((7,8),True).document()))
        identifier=own.inspect_claims(self.vault,1,first['connection_id'])[0].bring_uuid
        for memberships in ([7],[8],[7,8],[]):
            self.rows[first['tandoor_token']]=[row(1,memberships)]
            result=self.analyze(first,[await self.snapshot(first)])
            self.assertEqual(result.verdict,'clear');self.assertEqual(result.claims[0].bring_uuid,identifier)
            self.assertEqual(result.claims[0].visibility,'selected')
        self.assert_no_writes()

    async def test_proposed_source_addition_finds_overlap_without_configuring(self):
        first=self.create(source=7);second=self.create(2,owner=2,source=8,mode='shared')
        for document in (first,second):self.rows[document['tandoor_token']]=[row(1,[8])]
        proposal=SourceSelection((7,8));before=self.unchanged()
        result=self.analyze(first,[await self.snapshot(first,proposal),await self.snapshot(second)],proposal)
        self.assertIn('observed_entry_claim_conflict',result.conflicts)
        self.assertEqual(self.unchanged(),before);self.assertNotIn('source_selection',self.current(first));self.assert_no_writes()

    async def test_source_removal_never_releases_mapping_or_archive(self):
        first=self.link(self.create(expanded=True))
        proposal=SourceSelection((8,));before=self.unchanged()
        result=self.analyze(first,[await self.snapshot(first,proposal)],proposal)
        self.assertIn('retained_identity_outside_scope',result.uncertainties)
        self.assertEqual(result.claims[0].state,own.ClaimState.OWNED)
        self.assertEqual(result.claims[0].visibility,'outside_sources');self.assertEqual(self.unchanged(),before)
        self.assert_no_writes()

    async def test_unassigned_membership_requires_explicit_selection(self):
        first=self.create(expanded=True)
        self.rows[first['tandoor_token']]=[row(1,[])]
        proposal=SourceSelection((7,),False)
        current=self.analyze(first,[await self.snapshot(first)])
        changed=self.analyze(first,[await self.snapshot(first,proposal)],proposal)
        self.assertEqual(len(current.claims),1);self.assertEqual(changed.claims,());self.assert_no_writes()

    async def test_absent_and_detail_404_retain_uncertain_ownership(self):
        first=self.link(self.create());self.rows[first['tandoor_token']]=[]
        result=self.analyze(first,[await self.snapshot(first)])
        self.assertEqual(result.verdict,'uncertain');self.assertIn('retained_identity_unobserved',result.uncertainties)
        self.assertEqual(result.claims[0].state,own.ClaimState.OWNED)
        self.assertEqual(result.claims[0].visibility,'unobserved');self.assert_no_writes()

    async def test_hidden_completed_detail_proves_visibility_not_released_identity(self):
        first=self.link(self.create());self.rows[first['tandoor_token']]=[]
        self.details[(first['tandoor_token'],'1')]={**row(1,[7]),'checked':True}
        snapshot=await self.snapshot(first);result=self.analyze(first,[snapshot])
        self.assertEqual(snapshot.observations[0].detail,'found')
        self.assertFalse(snapshot.observations[0].in_snapshot)
        self.assertEqual(result.claims[0].visibility,'selected');self.assertEqual(result.verdict,'clear');self.assert_no_writes()

    async def test_truncated_bring_history_is_uncertainty_not_release(self):
        first=self.link(self.create());self.remote_items[first['tandoor_token']].clear()
        result=self.analyze(first,[await self.snapshot(first)])
        self.assertIn('retained_bring_unobserved',result.uncertainties)
        self.assertEqual(len(result.claims),1);self.assertFalse(result.claims[0].bring_observed);self.assert_no_writes()

    async def test_other_scope_missing_or_stale_is_not_an_empty_source(self):
        first=self.create();second=self.create(2,owner=2,source=8)
        snapshot=await self.snapshot(first)
        result=self.analyze(first,[snapshot]);self.assertIn('other_scope_unverified',result.uncertainties)
        second_snapshot=await self.snapshot(second)
        current=self.current(second);current['last_success']=123;self.vault.save_connection(2,current['connection_id'],current)
        result=self.analyze(first,[snapshot,second_snapshot]);self.assertIn('other_scope_unverified',result.uncertainties)
        self.assert_no_writes()

    async def test_inconsistent_cross_user_remote_membership_fails_closed(self):
        first=self.create();second=self.create(2,owner=2,source=8)
        self.rows[second['tandoor_token']]=[row(1,[8],owner=3)]
        result=self.analyze(first,[await self.snapshot(first),await self.snapshot(second)])
        self.assertEqual(result.verdict,'uncertain');self.assertIn('remote_membership_changed',result.uncertainties)
        self.assert_no_writes()

    async def test_expired_and_restarted_snapshots_cannot_prove_ownership(self):
        first=self.create();snapshot=await self.snapshot(first)
        with patch.object(own,'_monotonic',return_value=snapshot.started+own.SNAPSHOT_LIFETIME+1):
            result=self.analyze(first,[snapshot]);self.assertEqual(result.verdict,'uncertain')
        with patch.object(own,'_PROCESS','different-process'):
            result=self.analyze(first,[snapshot]);self.assertEqual(result.verdict,'uncertain')
        self.assert_no_writes()

    async def test_snapshot_seal_rejects_forged_membership_owner_and_proposal(self):
        first=self.create();snapshot=await self.snapshot(first)
        for forged in (replace(snapshot,owner=2),replace(snapshot,observations=()),
                       replace(snapshot,selection=SourceSelection((8,))),replace(snapshot,seal='invalid')):
            result=self.analyze(first,[forged]);self.assertEqual(result.verdict,'uncertain')
        for values in ([snapshot,snapshot],[None]):
            with self.assertRaises(own.OwnershipError):self.analyze(first,values)
        self.assert_no_writes()

    async def test_stale_revision_or_changed_local_mapping_requires_new_snapshot(self):
        first=self.create();snapshot=await self.snapshot(first)
        first=self.link(first)
        result=self.analyze(first,[snapshot]);self.assertEqual(result.verdict,'uncertain')
        self.assertEqual(result.claims[0].visibility,'unknown');self.assert_no_writes()

    async def test_source_edit_during_snapshot_invalidates_it(self):
        first=self.create(expanded=True)
        def change():
            current=self.current(first)
            self.vault.configure_sources(1,current['connection_id'],current['revision'],SourceSelection((8,)),{'8':'Other'})
            return self.rows[first['tandoor_token']]
        self.sources[first['tandoor_token']].entries.side_effect=change
        with self.assertRaisesRegex(own.OwnershipError,'ownership_changed'):await self.snapshot(first)
        self.assertEqual(self.current(first)['source_selection']['list_ids'],[8]);self.assert_no_writes()

    async def test_disconnect_during_snapshot_does_not_recreate_connection(self):
        first=self.create()
        def remove():
            self.vault.delete_connection(1,first['connection_id']);return []
        self.sources[first['tandoor_token']].entries.side_effect=remove
        with self.assertRaisesRegex(own.OwnershipError,'ownership_unavailable'):await self.snapshot(first)
        self.assertIsNone(self.current(first));self.assert_no_writes()

    async def test_catalog_change_by_other_owner_during_preflight_is_uncertain(self):
        first=self.create();second=self.create(2,owner=2,source=8)
        second_snapshot=await self.snapshot(second)
        def change():
            current=self.current(second);current['last_success']=123
            self.vault.save_connection(2,current['connection_id'],current);return self.rows[first['tandoor_token']]
        self.sources[first['tandoor_token']].entries.side_effect=change
        result=await own.ownership_preflight(self.vault,1,first['connection_id'],None,observations=[second_snapshot])
        self.assertIn('local_catalog_changed',result.uncertainties);self.assertFalse(result.authorizes_remote_writes)
        self.assert_no_writes()

    async def test_preflight_is_read_only_and_has_no_remote_grant(self):
        first=self.create();before=self.unchanged()
        result=await own.ownership_preflight(self.vault,1,first['connection_id'],None)
        self.assertEqual(result.verdict,'clear');self.assertFalse(result.authorizes_remote_writes)
        self.assertEqual(self.unchanged(),before);self.assert_no_writes()

    async def test_unauthorized_owner_cannot_inspect_snapshot_or_global_claims(self):
        first=self.create();before=self.unchanged()
        with patch.object(self.vault,'worker_documents',side_effect=AssertionError('Check owner first')):
            for uid in (2,0,True,'1'):
                for operation in (own.inspect_claims,own.reserve_claims,own.release_claims):
                    with self.assertRaisesRegex(own.OwnershipError,'ownership_unavailable'):
                        operation(self.vault,uid,first['connection_id'])
                with self.assertRaises(own.OwnershipError):
                    await own.read_snapshot(self.vault,uid,first['connection_id'],None)
                with self.assertRaises(own.OwnershipError):
                    own.evaluate_ownership(self.vault,uid,first['connection_id'],[])
        self.assertEqual(self.unchanged(),before);self.assert_no_writes()

    async def test_report_and_errors_do_not_disclose_foreign_identity_or_credentials(self):
        first=self.create();second=self.create(2,owner=2,source=8)
        self.rows[second['tandoor_token']]=[row(99,[8],owner=2)]
        second_snapshot=await self.snapshot(second)
        result=self.analyze(first,[await self.snapshot(first),second_snapshot])
        text=repr(result)+repr(second_snapshot)+repr(result.claims)
        for secret in (first['tandoor_token'],second['tandoor_token'],second['connection_id'],second['bring_list_uuid'],'private-password','private-2@'):
            self.assertNotIn(secret,text)
        self.assertEqual([claim.identity.entry_id for claim in result.claims],['1'])
        self.sources[first['tandoor_token']].entries.side_effect=BridgeError('private secret upstream error')
        with self.assertRaises(own.OwnershipError) as error:await self.snapshot(first)
        self.assertNotIn('private secret',str(error.exception));self.assert_no_writes()

    async def test_protected_reconciliation_survives_expiry_attempt_and_restart(self):
        first=self.pending(self.create(),attempted=True)
        original=self.current(first);claims=own.inspect_claims(self.vault,1,first['connection_id'])
        self.assertEqual(claims[0].state,own.ClaimState.UNCERTAIN)
        self.vault.close();self.vault=Vault(self.temp.name)
        self.assertEqual(self.current(first),original)
        self.assertEqual(own.inspect_claims(self.vault,1,first['connection_id']),claims)
        for state in ('expired','invalidated'):
            current=self.current(first);current.pop('reconciliation');self.vault.save_connection(1,current['connection_id'],current)
            current=self.pending(current,**{state:True})
            claim=own.inspect_claims(self.vault,1,current['connection_id'])[0]
            self.assertEqual(claim.state,own.ClaimState.UNCERTAIN);self.assertEqual(claim.reconciliation,state)
        self.assert_no_writes()

    async def test_existing_approved_reconciliation_is_retained_not_a_c1_reservation(self):
        first=self.pending(self.create())
        claim=own.inspect_claims(self.vault,1,first['connection_id'])[0]
        self.assertEqual(claim.state,own.ClaimState.RETAINED);self.assertEqual(claim.reconciliation,'approved')
        self.assertNotEqual(claim.state,own.ClaimState.RESERVED)
        with self.assertRaises(own.OwnershipError):own.release_claims(self.vault,1,first['connection_id'])
        self.assert_no_writes()

    async def test_simultaneous_claim_attempts_both_fail_without_persistence(self):
        first=self.create();before=self.unchanged()
        async def attempt():
            await asyncio.sleep(0)
            with self.assertRaisesRegex(own.OwnershipError,'ownership_activation_disabled'):
                own.reserve_claims(self.vault,1,first['connection_id'],expected_revision=first['revision'])
        await asyncio.gather(attempt(),attempt())
        self.assertEqual(self.unchanged(),before)
        for operation in (own.reserve_claims,own.release_claims):
            with self.assertRaises(own.OwnershipError):operation(self.vault,1,first['connection_id'])
        self.assert_no_writes()

    async def test_partial_truncated_duplicate_or_malformed_rows_fail_closed(self):
        first=self.create();token=first['tandoor_token']
        cases=[None,{},[row(1,[7])]*1000,[row(1,[7]),row(1,[8])],
               [{**row(1,[7]),'created_by':None}],[{**row(1,[7]),'shopping_lists':None}],
               [{**row(1,[7]),'id':True}],[{**row(1,[7]),'food':None}]]
        for rows in cases:
            with self.subTest(rows_type=type(rows).__name__):
                self.rows[token]=rows
                with self.assertRaises(own.OwnershipError):await self.snapshot(first)
        self.assert_no_writes()

    async def test_changed_permissions_or_owner_identity_block_snapshot(self):
        first=self.create();token=first['tandoor_token']
        self.available[token]=[]
        with self.assertRaisesRegex(own.OwnershipError,'ownership_permission_unverified'):await self.snapshot(first)
        self.available[token]=[{'id':7,'name':'Source'}]
        self.sources[token].current_user_id.side_effect=[1,2]
        with self.assertRaisesRegex(own.OwnershipError,'ownership_permission_unverified'):await self.snapshot(first)
        self.assert_no_writes()

    async def test_remote_failures_and_invalid_bring_responses_never_become_empty_ownership(self):
        first=self.create();target=self.targets[first['tandoor_token']]
        for response in (None,SimpleNamespace(uuid='wrong',items=None),
                         SimpleNamespace(uuid=first['bring_list_uuid'],items=SimpleNamespace(purchase=None,recently=[]))):
            with patch.object(target.api,'get_list',AsyncMock(return_value=response)):
                with self.assertRaises(own.OwnershipError):await self.snapshot(first)
        with patch.object(target.api,'get_list',AsyncMock(side_effect=TimeoutError())):
            with self.assertRaises(own.OwnershipError):await self.snapshot(first)
        self.assert_no_writes()

    async def test_detail_identity_mismatch_and_detail_limit_fail_closed(self):
        first=self.link(self.create());token=first['tandoor_token'];self.rows[token]=[]
        self.details[(token,'1')]=row(2,[7])
        with self.assertRaisesRegex(own.OwnershipError,'ownership_snapshot_invalid'):await self.snapshot(first)
        with patch.object(own,'MAX_DETAIL_READS',0):
            with self.assertRaisesRegex(own.OwnershipError,'ownership_snapshot_too_large'):await self.snapshot(first)
        self.assert_no_writes()

    async def test_slow_snapshot_and_unknown_clock_values_fail_closed(self):
        first=self.create()
        with patch.object(own,'_monotonic',side_effect=[10,71]):
            with self.assertRaisesRegex(own.OwnershipError,'ownership_snapshot_expired'):await self.snapshot(first)
        for value in (float('nan'),float('inf'),-1,True):
            with self.assertRaises(own.OwnershipError):own.local_claims(first,now=value)
        self.assert_no_writes()

    async def test_corrupt_or_unavailable_catalog_is_sanitized(self):
        first=self.create();snapshot=await self.snapshot(first)
        for error in (RuntimeError('private corrupt state'),sqlite3.OperationalError('private storage error')):
            with patch.object(self.vault,'worker_documents',side_effect=error):
                with self.assertRaisesRegex(own.OwnershipError,'ownership_catalog_unavailable'):
                    self.analyze(first,[snapshot])
        self.assert_no_writes()

    async def test_all_existing_multi_record_and_expanded_overlap_gates_remain(self):
        first=self.create(expanded=True,source_selection=SourceSelection((7,)).document())
        second=self.create(2,source=8,expanded=True,source_selection=SourceSelection((8,)).document(),restored=True)
        self.rows[second['tandoor_token']]=[row(2,[8])]
        result=self.analyze(first,[await self.snapshot(first),await self.snapshot(second)])
        self.assertEqual(result.verdict,'clear');self.assertIn('phase_a_multiple',result.activation_blockers)
        self.assertIn('source_overlap_unverified',result.activation_blockers)
        app={'vault':self.vault,'locks':{},'connection_locks':{},'http':None}
        with patch('selfservice.worker.sync_profile',AsyncMock()) as sync:
            await run_cycle(app);sync.assert_not_awaited()
        self.assertEqual(self.current(first)['pause_reason'],'phase_a_multiple');self.assert_no_writes()

    async def test_current_connection_is_not_changed_or_paused_by_c1_diagnostics(self):
        first=self.link(self.create(expanded=True));before=self.current(first)
        result=await own.ownership_preflight(self.vault,1,first['connection_id'],None)
        self.assertEqual(result.verdict,'clear');self.assertEqual(self.current(first),before)
        self.assertNotIn('pause_reason',self.current(first));self.assert_no_writes()

    async def test_snapshot_and_diagnostic_reads_work_with_sql_writes_denied(self):
        first=self.create();before=self.unchanged()
        denied={sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE,sqlite3.SQLITE_DELETE,sqlite3.SQLITE_TRANSACTION}
        self.vault.db.set_authorizer(lambda action,*_:sqlite3.SQLITE_DENY if action in denied else sqlite3.SQLITE_OK)
        try:
            result=await own.ownership_preflight(self.vault,1,first['connection_id'],None)
            self.assertEqual(result.verdict,'clear')
        finally:self.vault.db.set_authorizer(None)
        self.assertEqual(self.unchanged(),before);self.assert_no_writes()

    async def test_ownership_identity_rejects_ambiguous_or_invalid_entry_keys(self):
        first=self.create()
        for key in ('0','01','-1','1.0',True,1,'9'*30,'9223372036854775808','１'):
            with self.assertRaises(own.OwnershipError):own.entry_identity(first,key)
        self.assert_no_writes()

    async def test_reconciliation_clock_rollback_stays_uncertain(self):
        first=self.pending(self.create())
        claim=own.local_claims(first,now=first['reconciliation']['created_at']-1)[0]
        self.assertEqual(claim.state,own.ClaimState.UNCERTAIN);self.assert_no_writes()

    async def test_malformed_or_oversized_snapshot_collection_never_grants_ownership(self):
        first=self.create();snapshot=await self.snapshot(first)
        for snapshots in (None,{},[None]):
            with self.assertRaises(own.OwnershipError):self.analyze(first,snapshots)
            with self.assertRaises(own.OwnershipError):
                await own.ownership_preflight(self.vault,1,first['connection_id'],None,observations=snapshots)
        with patch.object(own,'MAX_CATALOG',1):
            with self.assertRaises(own.OwnershipError):self.analyze(first,[snapshot,snapshot])
            with self.assertRaises(own.OwnershipError):
                await own.ownership_preflight(self.vault,1,first['connection_id'],None,observations=[snapshot])
        self.assert_no_writes()

    async def test_abrupt_process_exit_does_not_clear_persisted_uncertain_decisions(self):
        first=self.pending(self.create(),attempted=True);before=self.current(first)
        script='''
import os,sys
from selfservice.vault import Vault
from selfservice.ownership import inspect_claims,reserve_claims,OwnershipError,ClaimState
v=Vault(sys.argv[1]);claims=inspect_claims(v,1,sys.argv[2])
assert claims[0].state==ClaimState.UNCERTAIN
try: reserve_claims(v,1,sys.argv[2])
except OwnershipError: pass
else: raise AssertionError('Unexpected reservation')
os._exit(23)
'''
        result=await asyncio.to_thread(subprocess.run,[sys.executable,'-c',script,self.temp.name,first['connection_id']],
                                       capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,23,result.stderr)
        self.assertEqual(self.current(first),before)
        self.assertEqual(self.vault.db.execute('PRAGMA user_version').fetchone()[0],STORAGE_VERSION)
        self.assertEqual({row[0] for row in self.vault.db.execute("SELECT name FROM sqlite_master WHERE type='table'")},STORAGE_TABLES)
        self.assert_no_writes()

    async def test_real_bounded_pagination_and_detail_404_never_write(self):
        from bridge.tandoor import TandoorClient
        from selfservice.setup import tandoor_lists
        from selfservice.sync import tandoor_detail
        scenario={'mode':'complete'};requests=[]
        app=web.Application()
        async def preferences(request):
            requests.append((request.method,request.path));return web.json_response([{'user':{'id':1}}])
        async def lists(request):
            requests.append((request.method,request.path));return web.json_response([{'id':7,'name':'Synthetic'}])
        async def entries(request):
            requests.append((request.method,request.path))
            mode=scenario['mode']
            if mode=='missing':return web.json_response({'count':0,'next':None,'results':[]})
            if mode=='partial':return web.json_response({'count':2,'next':None,'results':[row(1,[7])]})
            if mode=='unsafe':return web.json_response({'count':2,'next':'https://attacker.invalid/api/shopping-list-entry/','results':[row(1,[7])]})
            second=request.query.get('page')=='2'
            return web.json_response({'count':2,'next':None if second else '/api/shopping-list-entry/?page=2',
                                      'results':[row(2 if second else 1,[7])]})
        async def detail(request):
            requests.append((request.method,request.path));raise web.HTTPNotFound()
        app.router.add_get('/api/user-preference/',preferences);app.router.add_get('/api/shopping-list/',lists)
        app.router.add_get('/api/shopping-list-entry/',entries);app.router.add_get('/api/shopping-list-entry/{id}/',detail)
        server=TestServer(app);await server.start_server()
        try:
            first=self.create(origin=str(server.make_url('/')).rstrip('/'))
            config=own.config_for
            def allow_test_http(document):
                result=config(document);result.allow_http=True;return result
            with patch.object(own,'TandoorClient',TandoorClient),patch.object(own,'tandoor_lists',tandoor_lists), \
                 patch.object(own,'tandoor_detail',tandoor_detail),patch.object(own,'config_for',side_effect=allow_test_http):
                async with ClientSession() as session:
                    snapshot=await own.read_snapshot(self.vault,1,first['connection_id'],session)
                    self.assertEqual([value.entry_id for value in snapshot.observations],['1','2'])
                    for mode in ('partial','unsafe'):
                        scenario['mode']=mode
                        with self.assertRaises(own.OwnershipError):await own.read_snapshot(self.vault,1,first['connection_id'],session)
                    first=self.link(first);scenario['mode']='missing'
                    snapshot=await own.read_snapshot(self.vault,1,first['connection_id'],session)
                    self.assertEqual(snapshot.observations[0].detail,'not_found')
                    report=self.analyze(first,[snapshot]);self.assertEqual(report.verdict,'uncertain')
            self.assertTrue(requests);self.assertTrue(all(method=='GET' for method,_ in requests))
            self.assertEqual(self.current(first)['links']['1']['missing'],2);self.assert_no_writes()
        finally:await server.close()

    async def test_existing_worker_continues_with_exact_identity_and_archive_after_preflight(self):
        from bring_api.types import BringItemOperation
        first=self.link(self.create(expanded=True,bring_list_uuid='bring-list'),archived=True)
        token=first['tandoor_token'];self.rows[token]=[row(1,[7]),row(2,[7])]
        original=self.current(first);archive=deepcopy(original['links']['1']['resolved'])
        result=await own.ownership_preflight(self.vault,1,first['connection_id'],None)
        self.assertEqual(result.verdict,'clear');self.assertEqual(self.current(first),original)
        FakeSource.rows=deepcopy(self.rows[token]);FakeTarget.items={source_item_uuid(first,'1'):deepcopy(original['links']['1']['b'])}
        FakeTarget.operations=[]
        app={'vault':self.vault,'locks':{},'connection_locks':{},'http':None}
        with patch('selfservice.sync.TandoorClient',FakeSource),patch('selfservice.sync.BringClient',FakeTarget), \
             patch('selfservice.sync.reconciliation_source_access',AsyncMock(return_value=True)), \
             patch('selfservice.sync.tandoor_write',AsyncMock(side_effect=AssertionError('No Tandoor writes'))) as remote:
            await run_cycle(app);remote.assert_not_awaited()
        current=self.current(first)
        self.assertEqual(FakeTarget.operations,[BringItemOperation.ADD])
        self.assertIn(source_item_uuid(first,'2'),FakeTarget.items)
        self.assertEqual(current['connection_id'],original['connection_id'])
        self.assertEqual(current['links']['1']['resolved'],archive)
        self.assertEqual(current['links']['1']['missing_since'],123)
        for field in ('bring_list_uuid','tandoor_token','bring_password','source_selection','source_config_revision'):
            self.assertEqual(current[field],original[field])
        self.assertNotIn('pause_reason',current);self.assert_no_writes()
