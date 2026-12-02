"""Presentation only: templates, localized labels and safely escaped list names."""
import time
from collections import Counter
from aiohttp import web
from .i18n import translate
from .setup import SETUP_LIFETIME_SECONDS, credential_sources
from .views import Markup, join, render
from .sources import SourceSelection, selection_for
from .mapping_review import affected
from .reactivation import has_warning, suppressed
from .connections import pause_reason
from .version import VERSION
from .diagnostics import recent, utc

STEPS = ("welcome", "tandoor", "bring", "lists", "scope", "preview")


def activity_history(language, document):
    rows = recent(document.get('activity', []))
    return render('activity', language, count=len(rows),
        empty=Markup('') if rows else render('notice', language, kind='info',
            title=translate(language, 'activity_title'), message=translate(language, 'activity_empty')),
        items=join(render('activity-item', language, at=utc(row['at']),
            label=translate(language, 'activity_' + row['event']),
            reason=translate(language, 'activity_reason_' + row['reason']),
            subject=(translate(language, 'activity_subject', name=row['name'], id=row.get('entry_id', ''))
                     if 'name' in row else translate(language, 'activity_entry', id=row['entry_id']) if 'entry_id' in row else ''),
            timer=render('activity-timer', language, since=utc(row['since'])) if 'since' in row else Markup(''))
            for row in reversed(rows)))


def support_url(language, *, apple=False):
    if apple:
        suffix = "weitere-gerate" if language == "de" else "further-devices"
    else:
        suffix = "profil-und-einstellungen" if language == "de" else "profile-settings"
    return "https://www.getbring.com/help-center-main-categories/" + suffix


def credential_controls(request, origin, language, values, service):
    """Only display metadata reaches templates; secrets stay in the vault/draft."""
    uid = request.get('owner_id')
    choices = credential_sources(request.app['vault'], uid, origin, service) if uid and hasattr(request, 'app') else []
    if not choices:
        return {'reuse': Markup(''), 'manual_start': Markup(''), 'manual_end': Markup('')}
    options = [] if len(choices) == 1 else [render('option', language, value='',
        label=translate(language, 'credential_choose'), selected='selected disabled')]
    options += [render('option', language, value=choice['id'],
        label=translate(language, 'credential_source_label', account=choice['account'],
                        source=choice['source'], id=choice['id']),
        selected='selected' if len(choices) == 1 else '') for choice in choices]
    return {'reuse': render('credential-reuse', language, **values, service=service,
                heading=translate(language, 'credential_reuse_' + service), options=join(options)),
            'manual_start': render('credential-manual', language,
                label=translate(language, 'credential_manual_' + service)),
            'manual_end': Markup('</details>')}


def options(language, rows, id_key, selected=None):
    counts = Counter(row["name"] for row in rows)
    occurrences = Counter()
    result = [render("option", language, value="", label=translate(language, "choose_list"), selected="selected disabled")]
    for row in rows:
        name = row["name"]
        occurrences[name] += 1
        label = translate(language, "list_duplicate", name=name, index=occurrences[name], count=counts[name]) if counts[name] > 1 else name
        result.append(render("option", language, value=row[id_key], label=label,
                             selected='selected' if row[id_key] == selected else ''))
    return join(result)


def source_summary(document, t, *, reveal_ids=True):
    selection = selection_for(document)
    names = document.get('source_names', {})
    result = [names.get(str(value)) or (document.get('tandoor_list_name') if value == document.get('list_id') else None)
              or (t('legacy_source', id=value) if reveal_ids else t('connection_source_unknown')) for value in selection.list_ids]
    if selection.include_unassigned:
        result.append(t('source_unassigned'))
    return ', '.join(result)


def source_checkboxes(language, rows, selected):
    counts, occurrences = Counter(row['name'] for row in rows), Counter()
    result = []
    for row in rows:
        occurrences[row['name']] += 1
        label = (translate(language, 'list_duplicate', name=row['name'], index=occurrences[row['name']],
                           count=counts[row['name']]) if counts[row['name']] > 1 else row['name'])
        result.append(render('source-option', language, value=row['id'], label=label,
                             checked='checked' if row['id'] in selected else ''))
    return join(result)


def source_review(language, rows):
    items = join(render('source-review-item', language, name=row['name'],
                        reason=translate(language, 'source_state_' + row['state'])) for row in rows)
    return render('source-review', language, items=items, count=len(rows)) if rows else Markup('')


def mapping_observation(language, value, *, tandoor):
    if value is None:
        return render('mapping-unobserved-item', language)
    closed = value['checked'] if tandoor else value['status'] == 'recently'
    return render('mapping-observed-item', language, name=value['name'], spec=value['spec'],
                  state=translate(language, 'reconciliation_closed' if closed else 'reconciliation_open'))


def mapping_details(language, draft):
    def t(key):
        return translate(language, key)

    observed = draft['evidence']
    return render('mapping-details', language,
        reasons=join(render('item', language, name=t('mapping_reason_' + reason)) for reason in observed['reasons']),
        source_state=t('source_state_' + observed['source_state']) if observed['source_state'] != 'selected' else t('mapping_selected'),
        snapshot_state=t('mapping_absent_snapshot') if observed['snapshot_state'] == 'unobserved' else t('mapping_in_snapshot'),
        detail_state=t('mapping_detail_' + observed['detail_state']),
        last_t=mapping_observation(language, draft['last_t'], tandoor=True),
        last_b=mapping_observation(language, draft['last_b'], tandoor=False),
        current_t=mapping_observation(language, observed['t'], tandoor=True),
        current_b=mapping_observation(language, observed['b'], tandoor=False))


def mapping_review_actions(language, values, draft, eligible, *, cancel_key='mapping_keep',
                           status_key='mapping_action_available'):
    status = translate(language, status_key if eligible else 'mapping_action_blocked')
    return dict(revision=draft['revision'], disabled='' if eligible else 'disabled', status=status,
                status_class='' if eligible else 'mapping-state-blocked',
                cancel=render('mapping-cancel', language, actions=values['actions'], csrf=values['csrf'],
                              revision=draft['revision'], label=translate(language, cancel_key)))


def proposed_mapping_states(language, tandoor, bring):
    return render('recovery-states', language,
                  tandoor=mapping_observation(language, tandoor, tandoor=True),
                  bring=mapping_observation(language, bring, tandoor=False))


def mapping_list(language, public, csrf, profile, draft, *, read_only=False):
    if 'source_selection' not in profile:
        return source_review(language, [{'name': link['t']['name'], 'state': 'conflict'}
                                       for link in profile['links'].values() if affected(link)])
    warnings, paused = [], []
    entries = (draft or {}).get('items', {})
    if read_only:
        entries = {key: key for key, link in profile['links'].items() if affected(link)}
    for token, key in entries.items():
        link = profile['links'][key]
        blocker = link.get('suppression', {}).get('blocked')
        reason = (translate(language, 'reactivation_' + blocker) if blocker else
                  translate(language, 'mapping_summary_' + (link.get('source_state') or
                            link.get('review_reason') or 'conflict')))
        item = render('mapping-item-readonly' if read_only else 'mapping-item', language,
                      public=public, actions=public, csrf=csrf, item=token,
                      revision=(draft or {}).get('revision', ''), name=link['t']['name'], reason=reason)
        (warnings if has_warning(link) else paused).append(item)
    warning_panel = (render('mapping-warnings', language, items=join(warnings),
                     heading=translate(language, 'mapping_warning_one' if len(warnings) == 1 else
                                       'mapping_warning_many', count=len(warnings))) if warnings else Markup(''))
    paused_panel = render('mapping-paused', language, items=join(paused)) if paused else Markup('')
    archive_tokens = {key: token for token, key in (draft or {}).get('archives', {}).items()} if not read_only else {}
    archives = []
    for key, link in profile['links'].items():
        if not link.get('resolved'):
            continue
        name = link['t']['name']
        blocker = link.get('suppression', {}).get('blocked')
        text_key = 'reactivation_' + blocker if blocker else (
            'mapping_archived_visible' if link.get('resolved_visible') else 'mapping_archived_unobserved')
        action = (render('mapping-archive-action', language, actions=public, csrf=csrf, item=archive_tokens[key],
                         revision=draft['revision'], name=name) if key in archive_tokens else Markup(''))
        archives.append(render('mapping-archive', language, name=name, visibility=translate(language, text_key),
                               action=action))
    visible = sum(bool(link.get('resolved_visible')) for link in profile['links'].values() if link.get('resolved'))
    archive_notice = (render('mapping-archive-notice', language,
                     message=translate(language, 'mapping_archive_notice', count=visible)) if visible else Markup(''))
    archive_panel = (render('mapping-list', language, count=len(archives), archives=join(archives))
                     if archives else Markup(''))
    bulk = (render('mapping-bulk-start', language, actions=public, csrf=csrf, revision=draft['revision'])
            if entries and not read_only and not profile.get('reconciliation') and
            profile.get('source_selection_active') is True and not profile.get('pause_reason') and
            profile.get('last_error') != 'reconciliation_required' and
            sum(bool(link.get('resolved')) for link in profile['links'].values()) < 10000 else Markup(''))
    return join((warning_panel, paused_panel, bulk, archive_notice, archive_panel))


def reconciliation_needs_review(profile):
    pending = profile.get('reconciliation') or {}
    return (profile.get('last_error') == 'reconciliation_required' or pending.get('invalidated') or
            any(decision.get('attempted') for decision in pending.get('items', {}).values()))


def recovery_controls(language, profile, draft, values):
    if not draft or draft.get('step')!='choices':return Markup('')
    rows=[render('recovery-action',language,**{**values,'revision':draft['revision']},action='resolve',item=token,
        name=profile['links'][key]['t']['name'],label=translate(language,'recovery_resolve'))
        for token,key in draft.get('items',{}).items() if profile['links'][key].get('notice') and not profile['links'][key].get('resolved')]
    rows += [render('recovery-action',language,**{**values,'revision':draft['revision']},action='verify',item=token,
        name=translate(language,'activity_entry',id=key),label=translate(language,'recovery_verify'))
        for token,key in draft.get('operations',{}).items()]
    if profile.get('reconciliation'):
        rows.append(render('recovery-action',language,**{**values,'revision':draft['revision']},action='renew',item='',
            name=translate(language,'connection_reconciliation'),label=translate(language,'recovery_renew')))
    return render('recovery-controls',language,items=join(rows)) if rows else Markup('')


def recovery_review(language, profile, draft, values):
    from .recovery import plans
    from .reconciliation import expected
    reactivating = draft['step'] == 'reactivate-review'
    actions = mapping_review_actions(
        language, values, draft, draft['eligible'], cancel_key='return_dashboard',
        status_key='mapping_archived_status' if reactivating else 'mapping_action_available')
    details=Markup('');options=Markup('');proposed=Markup('')
    if draft['step']=='renew-review':
        details=join(render('recovery-renew-item',language,
            name=translate(language,'activity_entry',id=key),
            details=mapping_details(language,{'last_t':draft['old_approval']['items'][key]['t'],
                'last_b':draft['old_approval']['items'][key]['b'],'evidence':fresh}),
            proposed=proposed_mapping_states(language, fresh['t'],
                expected(fresh['t']) if fresh['t'] is not None else None))
            for key,fresh in draft['evidence'].items())
        action='renew-confirm';note=translate(language,'recovery_renew_help')
    elif reactivating:
        fresh = draft['evidence']
        action = 'reactivate-confirm'
        note = translate(language, 'reactivation_help')
        details = mapping_details(language, draft)
        if draft['eligible']:
            tandoor = fresh['t']
            proposed = proposed_mapping_states(language, tandoor, expected(tandoor))
    else:
        details=mapping_details(language,draft)
        note=translate(language,'recovery_help')
        action='choose' if draft['step']=='resolution' else 'apply' if draft['step']=='resolution-preview' else 'verify-confirm'
        if action=='choose':
            available=plans(profile,draft['key'],draft['evidence']) if draft['eligible'] else {}
            options=join(render('recovery-choice',language,choice=choice,label=translate(language,'recovery_'+choice),
                disabled='' if choice in available else 'disabled') for choice in ('tandoor','bring'))
        else:
            plan=draft['plan'] if action=='apply' else {'t':draft['operation']['after_t'],'b':draft['operation']['after_b']}
            proposed = proposed_mapping_states(language, plan['t'], plan['b'])
            if action=='verify-confirm':note=translate(language,'recovery_verify_help')
    return render('recovery-review', language, **{**values, **actions}, details=details, proposed=proposed,
        title=translate(language, 'reactivation_title' if reactivating else 'recovery_title'),
        name=(draft.get('last_t') or {}).get('name', ''),
        submit_label=translate(language, 'reactivation_title' if reactivating else 'recovery_continue'),
        legend=translate(language, 'mapping_choose_action' if action == 'choose' else 'mapping_confirm_action'),
        note=note,action=action,options=options,
        confirmation=Markup('') if action=='choose' else render('recovery-confirm',language,disabled=actions['disabled']),
        blocked=Markup('') if draft['eligible'] else render('notice',language,kind='warning',title=translate(language,'attention'),
            message=translate(language,'recovery_blocked')))


def guidance_categories(profile, quarantined=()):
    """Presentation inventory only; saved observations do not authorize recovery."""
    kinds = []
    if quarantined or profile.get('last_error') == 'operation_uncertain':
        kinds.append('uncertain')
    pending = profile.get('reconciliation') or {}
    if pending:
        expired = pending.get('deadline') is not None and pending['deadline'] < time.time()
        kinds.append('approval_blocked' if expired or reconciliation_needs_review(profile) else 'approval_waiting')
    elif profile.get('last_error') == 'reconciliation_required':
        kinds.append('initial')
    if profile.get('pause_reason') == 'source_selection_pending' or (
            'source_selection' in profile and profile.get('source_selection_active') is not True):
        kinds.append('inactive')
    if profile.get('last_error') == 'ownership_conflict' or (
            profile.get('pause_reason') and profile['pause_reason'] != 'source_selection_pending'):
        kinds.append('ownership')
    links = [link for link in profile['links'].values() if not link.get('resolved')]
    notices = {link.get('notice') for link in links if link.get('notice')}
    if 'Simultaneous changes: review manually' in notices:
        kinds.append('changes')
    if 'Bring text changes cannot safely be applied to Tandoor' in notices:
        kinds.append('text')
    if any(link.get('suppression', {}).get('blocked') or
           (link.get('source_state') and not suppressed(link)) for link in profile['links'].values()):
        kinds.append('mapping')
    if profile.get('last_error') == 'sync_failed':
        kinds.append('failure')
    known_notices = {'Simultaneous changes: review manually', 'Bring text changes cannot safely be applied to Tandoor'}
    if profile.get('warnings') or notices - known_notices or (
            not kinds and dashboard_status(profile) == 'conflict'):
        kinds.append('other')
    return kinds


def conflict_guidance(language, origin, public, profile, quarantined, mapping_draft):
    kinds = guidance_categories(profile, quarantined)
    if not kinds:
        return Markup('')
    pending = profile.get('reconciliation') or {}
    blocked = (bool(profile.get('pause_reason')) or
               'source_selection' in profile and profile.get('source_selection_active') is not True)
    # The engine can continue independent items when every retained approval is
    # itself quarantined. A different blocked approval stops the processing pass.
    reconciliation_block = ('initial' in kinds or 'approval_blocked' in kinds and
                            bool(set(pending.get('items', {})) - set(quarantined)))
    impact = 'connection' if blocked or reconciliation_block else 'failed_pass' if 'failure' in kinds else 'items'
    can_edit = not pending and not quarantined and 'uncertain' not in kinds and profile['tandoor_url'] == origin
    inspected = (mapping_draft or {}).get('items', {})
    archived_blocked = any(link.get('resolved') and has_warning(link) for link in profile['links'].values())
    actions = [('activity', '#connection-activity')]
    if 'source_selection' in profile and (pending or quarantined or
            any(link.get('notice') for link in profile['links'].values() if not link.get('resolved'))):
        actions.insert(0,('recovery','#connection-recovery'))
    if profile['tandoor_url'] == origin and 'source_selection' in profile:
        if inspected:
            heading = ('#mapping-review-heading' if any(has_warning(profile['links'][key]) for key in inspected.values())
                       else '#mapping-paused-heading')
            actions.append(('mappings', heading))
        elif archived_blocked:
            actions.append(('mappings', '#archived-mappings'))
    if can_edit and any(kind in kinds for kind in ('initial', 'inactive', 'ownership', 'mapping', 'other')):
        actions.append(('sources', '#connection-source-edit'))
    if 'ownership' in kinds:
        actions.append(('connections', public + '/connections'))
    if 'uncertain' in kinds or 'approval_blocked' in kinds:
        actions.append(('management', '#connection-management-actions'))
    return render('conflict-guidance', language,
        impact=translate(language, 'guidance_impact_' + impact),
        items=join(render('guidance-item', language, kind=kind,
            title=translate(language, 'guidance_' + kind + '_title'),
            body=translate(language, 'guidance_' + kind + '_body')) for kind in kinds),
        actions=join(render('guidance-link', language, href=href,
                           label=translate(language, 'guidance_action_' + action)) for action, href in actions))


def dashboard_status(profile, quarantine_count=0):
    """Present active conditions without changing saved worker or archival state."""
    if ('source_selection' in profile and profile.get('source_selection_active') is not True or
            profile.get('pause_reason') or profile.get('last_error') == 'sync_failed'):
        return 'failed'
    if quarantine_count or profile.get('last_error') == 'operation_uncertain':
        return 'partial'
    links = profile['links'].values()
    status_error = profile.get('last_error')
    if status_error == 'sync_warning' and any(suppressed(link) for link in links) and not any(
            has_warning(link) for link in links):
        # A confirmed archive can precede the worker's next status update.
        status_error = ''
    if status_error or profile.get('warnings') or reconciliation_needs_review(profile) or any(
            has_warning(link) for link in links):
        return 'conflict'
    if profile.get('source_sync_pending') or profile.get('reconciliation') or not profile.get('last_success'):
        return 'waiting'
    return 'success'


def connection_scope(profile, t):
    key = 'own' if profile['mode'] == 'own' else 'shared'
    return t(key + '_sources' if 'source_selection' in profile else key)


PAUSE_MESSAGES = {
    'replacement_superseded': 'replacement_superseded',
    'phase_a_multiple': 'connections_multiple_paused',
    'source_selection_pending': 'source_activation_required',
    'source_overlap_unverified': 'source_overlap_unverified',
    'duplicate_source': 'connection_pause_duplicate_source', 'destination_in_use': 'destination_in_use',
    'list_in_use': 'list_in_use', 'entry_in_use': 'connection_pause_entry_in_use',
}


def connection_card(language, public, document, *, multiple, detail=False, quarantine_count=0, compact=False):
    def t(key, **values):
        return translate(language, key, **values)
    reason = 'phase_a_multiple' if multiple else document.get('pause_reason')
    state = dashboard_status(document, quarantine_count)
    if not reason and 'source_selection' in document and document.get('source_selection_active') is not True:
        reason = 'source_selection_pending'
    state_title = t('connection_paused') if reason else t('state_' + state)
    explanation = (t(PAUSE_MESSAGES.get(reason, 'connection_unknown_pause')) if reason else
                   t(document['last_error']) if document.get('last_error') in ('operation_uncertain', 'ownership_conflict') else
                   t('reconciliation_required') if state == 'conflict' and reconciliation_needs_review(document)
                   else t('state_' + state + '_body'))
    if reason == 'phase_a_multiple' and not multiple:
        explanation = t('connection_pause_revalidation')
    target = document.get('bring_list_name') or t('connection_target_unknown')
    recorded = {key: value for key, value in document.items() if key != 'pause_reason'}
    saved_issue = (document.get('last_error') == 'sync_failed' or dashboard_status(recorded) == 'conflict')
    return render('connection-card-expandable' if compact else 'connection-card', language,
        deletion_status=t('deletion_enabled' if document.get('auto_tandoor_delete') else 'deletion_disabled'), public=public, title=t('connection_title', target=target),
        state_title=state_title, state_kind='warning' if reason or state in ('failed', 'conflict', 'partial') else 'good',
        quarantine_notice=quarantine_notice(language, quarantine_count),
        summary_quarantine=t('quarantine_count', count=quarantine_count) if quarantine_count else '',
        summary_previous=t('connection_summary_failure' if document.get('last_error') == 'sync_failed' else
                           'connection_summary_review') if multiple and saved_issue else '',
        summary_note=(t('connection_summary_paused') if reason == 'phase_a_multiple' else t('source_sync_pending') if document.get('source_sync_pending') and state == 'waiting' else explanation
                      if reason or state in ('failed', 'conflict', 'partial') else ''),
        explanation=explanation, source_name=source_summary(document, t, reveal_ids=False), target_name=target,
        scope=connection_scope(document, t),
        last_success=(time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(document['last_success']))
                      if document.get('last_success') else t('never_synced')),
        saved_issue=(render('notice', language, kind='warning', title=t('connection_saved_status'),
                    message=t('connection_previous_failure' if document.get('last_error') == 'sync_failed' else
                              'connection_previous_review'))
                    if multiple and saved_issue else Markup('')),
        active_count=sum(affected(link) for link in document['links'].values()),
        archive_count=sum(bool(link.get('resolved')) for link in document['links'].values()),
        reconciliation_count=len((document.get('reconciliation') or {}).get('items', {})),
        mappings=mapping_list(language, public, '', document, None, read_only=True) if detail else Markup(''),
        detail_link=Markup('') if detail else render('connection-detail-link', language, public=public, cid=document['connection_id'],
                                                                   title=t('connection_title', target=target)))


def quarantine_notice(language, count):
    if not count:
        return Markup('')
    return render('notice', language, kind='warning', title=translate(language, 'state_partial'),
                  message=translate(language, 'quarantine_count', count=count))


def quarantine_count(request, document):
    return len(quarantined_entries(request, document))


def quarantined_entries(request, document):
    # Real pages derive warnings from durable state, not a cached last_error.
    # Plain dictionaries are used only by presentation-only unit fixtures.
    if not hasattr(request, 'app'):
        return frozenset()
    from .ledger import pending_intents
    vault = request.app['vault']
    return frozenset(op['entry_id'] for op in pending_intents(vault, document['user_id'], document['connection_id']))


def page(request, origin, public, csrf="", *, draft=None, profile=None, disconnect_draft=None, mapping_draft=None,
         connections=None, selected_connection=None, legacy_disconnect=None, issue=None, status=200, error=None):
    language = request.get("language", "en")
    def t(key, **values):
        return translate(language, key, **values)
    values = {"version": VERSION, "public": public, "csrf": csrf, "revision": draft["revision"] if draft else "",
              'disconnect_revision': legacy_disconnect['revision'] if legacy_disconnect else '',
              'flow_note': t('source_edit_running' if draft and draft.get('editing') else 'no_sync_yet'),
              'deletion_option': render('deletion-option', language, checked='checked' if draft and draft.get('auto_tandoor_delete') else ''),
              'deletion_status': t('deletion_enabled' if (draft or profile or {}).get('auto_tandoor_delete') else 'deletion_disabled'),
              'activate_label': t('source_save' if draft and draft.get('editing') else 'activate'),
              'list_refresh_note': t('source_edit_help' if draft and draft.get('editing') else 'list_refresh_note'),
              "setup_lifetime": t("setup_lifetime", minutes=SETUP_LIFETIME_SECONDS // 60)}
    cid = getattr(request, 'match_info', {}).get('cid') or (draft or {}).get('management_cid')
    values['overview_label'] = t('connections_back' if cid else 'connections_heading')
    values['return_overview'] = 'yes' if getattr(request, 'path', '') == '/connections' else ''
    values['actions'] = public + '/connections/' + cid if cid else public
    review = disconnect_draft or legacy_disconnect or {}
    values['retirement_ack'] = (render('retirement-ack', language)
                                if review.get('quarantine_count') else Markup(''))
    values['disconnect_label'] = t('retire_connection' if review.get('quarantine_count') else 'disconnect')
    language_form = render("language", language, **values, options=join(
        render("option", language, value=code, label=label, selected="selected" if code == language else "")
        for code, label in (("en", "English"), ("de", "Deutsch")))) if csrf else Markup("")
    replacing = bool(draft and draft.get('replacing'))
    if replacing:
        values['actions'] += '/replacement'
        values['activate_label'] = t('replacement_activate')
        values['flow_note'] = t('source_edit_running')
    step = draft["step"] if draft else "welcome"
    connected = profile is not None or connections is not None
    index = len(STEPS) if connected else STEPS.index(step)
    steps = render("steps", language, items=join(render("step", language,
        number="✓" if i < index else i + 1, label=t("step_" + name), hint=t("hint_" + name),
        state="done" if i < index else ("active" if i == index else "pending"),
        current=Markup('aria-current="step"') if i == index else Markup("")) for i, name in enumerate(STEPS)))
    notice = render("notice", language, kind="warning", title=t("attention"), message=t(issue)) if issue else Markup("")
    if error:
        content = render("error", language, **values, message=t(error))
    elif connections is not None:
        shown = [document for document in connections if document['connection_id'] == selected_connection] if selected_connection else connections
        unreviewed = len(connections) > 1 and not all(d.get('independent_active') for d in connections)
        cards = join(connection_card(language, public, document, multiple=unreviewed,
                                     detail=selected_connection is not None, compact=len(shown) > 1,
                                     quarantine_count=quarantine_count(request, document)) for document in shown)
        content = render('connection-collection', language, public=public, csrf=csrf, cards=cards,
                         back=render('connection-back', language, public=public) if selected_connection else Markup(''))
    elif draft and draft.get('renewing') and profile:
        kind = 'renewal-review' if draft['step'] == 'renewal-review' else 'renewal-input'
        content = render(kind, language, **values, cancel=render('renewal-cancel', language, **values),
                         source_name=source_summary(profile, t),
                         target_name=profile.get('bring_list_name') or t('connection_target_unknown'))
    elif mapping_draft is not None and mapping_draft.get('step') in ('resolution','resolution-preview','renew-review','verify-review','reactivate-review') and profile:
        content=recovery_review(language,profile,mapping_draft,values)
    elif mapping_draft is not None and mapping_draft.get('step') == 'bulk-review' and profile:
        actions = mapping_review_actions(language, values, mapping_draft, mapping_draft['eligible'],
                                         cancel_key='bulk_cancel')
        content = render('mapping-bulk-confirm', language, **{**values, **actions},
            count=t('bulk_archive_count', count=len(mapping_draft['keys']), total=mapping_draft['total']),
            items=join(render('mapping-bulk-item', language, name=profile['links'][key]['t']['name'],
                              identifier=t('mapping_tandoor_id', id=key)) for key in mapping_draft['keys']),
            blocked=Markup('') if mapping_draft['eligible'] else render('notice', language, kind='warning', title=t('attention'), message=t(mapping_draft.get('blocked_reason') or 'mapping_blocked')))
    elif mapping_draft is not None and mapping_draft.get('step') == 'review' and profile:
        link = profile['links'].get(mapping_draft['key'], {})
        routine_pause = suppressed(link) and not link.get('resolved') and not has_warning(link)
        actions = mapping_review_actions(
            language, values, mapping_draft, mapping_draft['evidence']['eligible'],
            status_key='mapping_paused_status' if routine_pause else 'mapping_action_available')
        content = render('mapping-confirm', language, **{**values, **actions},
            name=mapping_draft['last_t']['name'], details=mapping_details(language, mapping_draft),
            blocked=Markup('') if mapping_draft['evidence']['eligible'] else
                render('notice', language, kind='warning', title=t('attention'), message=t('mapping_blocked')))
    elif disconnect_draft is not None and profile:
        content = render('disconnect-confirm', language,
            **{**values, 'revision': disconnect_draft['revision']},
            source_name=source_summary(profile, t),
            target_name=profile.get('bring_list_name') or t('legacy_target', id=profile['bring_list_uuid']),
            scope=connection_scope(profile, t))
    elif profile:
        if hasattr(request, 'app'):
            # Reuse existing checks over this owner's records only. A restored
            # multi-record pause can precede the worker's saved status; this is
            # a presentation copy, never a new stored pause or activation.
            known_pause = profile.get('pause_reason') or pause_reason(
                profile, request.app['vault'].list_connections(profile['user_id']))
            if known_pause and not profile.get('pause_reason'):
                profile = {**profile, 'pause_reason': known_pause}
        inactive = 'source_selection' in profile and profile.get('source_selection_active') is not True
        pending_sync = profile.get('source_sync_pending') is True
        quarantined = quarantined_entries(request, profile)
        count = len(quarantined)
        key = dashboard_status(profile, count)
        pause_message = PAUSE_MESSAGES.get(profile.get('pause_reason'), 'connection_unknown_pause')
        if profile.get('pause_reason') == 'phase_a_multiple' and (not hasattr(request, 'app') or len(request.app['vault'].list_connections(profile['user_id'])) == 1):
            pause_message = 'connection_pause_revalidation'
        content = render("dashboard", language, **values,
            guidance=Markup('') if profile.get('superseded_by') else conflict_guidance(language, origin, public, profile, quarantined, mapping_draft),
            recovery=recovery_controls(language,profile,mapping_draft,values),
            activity=activity_history(language, profile),
            status_title=t('state_' + key), status_body=t('source_activation_required' if inactive else
                'operation_uncertain' if count else
                pause_message if profile.get('pause_reason') else
                profile['last_error'] if profile.get('last_error') in ('operation_uncertain', 'ownership_conflict') else
                'reconciliation_required' if key == 'conflict' and reconciliation_needs_review(profile)
                else 'state_' + key + '_body'),
            status_kind="warning" if key in ("failed", "conflict", "partial") else "good",
            quarantine_notice=quarantine_notice(language, count),
            reconciliation_info=(render('reconciliation-summary', language,
                count=len(profile.get('reconciliation', {}).get('items', {}))) if profile.get('reconciliation') else Markup('')),
            source_name=source_summary(profile, t, reveal_ids=not bool(cid)),
            target_name=profile.get("bring_list_name") or (t("connection_target_unknown") if cid else t("legacy_target", id=profile["bring_list_uuid"])),
            scope=connection_scope(profile, t),
            labels_form=(render('labels', language, **values) if
                not profile.get('bring_list_name') or any(not (profile.get('source_names', {}).get(str(value)) or
                    (profile.get('tandoor_list_name') if value == profile.get('list_id') else None))
                    for value in selection_for(profile).list_ids) else Markup('')),
            direction_content=t('direction_expanded_content' if 'source_selection' in profile else 'direction_content'),
            direction_limit=t('direction_expanded_limit' if 'source_selection' in profile else 'direction_limit'),
            source_edit=(render('replacement-history', language, public=public, successor=profile['superseded_by'])
                         if profile.get('superseded_by') else
                         join((render('source-edit', language, **values),
                               render('replacement-origin', language, public=public,
                                   predecessor=profile['replacement']['predecessor']) if profile.get('replacement') else Markup(''),
                               render('renewal-start', language, public=public, csrf=csrf, cid=profile['connection_id']),
                               render('replacement-start', language, public=public, csrf=csrf, cid=profile['connection_id'])))),
            connection_detail=render('connection-detail-link', language, public=public, cid=profile['connection_id'],
                                     title=profile.get('bring_list_name') or t('connection_target_unknown')),
            pending_sync=(render('notice', language, kind='info', title=t('state_waiting'),
                                message=t('source_sync_pending')) if pending_sync else Markup('')),
            last_sync_label=t('quarantine_previous_success' if count else 'source_previous_success' if pending_sync else 'last_sync'),
            source_review=mapping_list(language, values['actions'], csrf, profile, mapping_draft, read_only=bool(profile.get('superseded_by'))),
            disconnect_control=(Markup('') if profile.get('superseded_by') else render('disconnect-start', language, **values) if 'source_selection' in profile or cid else
                render('disconnect', language, **values) if legacy_disconnect else render('connection-back', language, public=public)),
            last_success=(time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(profile["last_success"]))
                          if profile.get("last_success") else t("never_synced")))
    else:
        back = Markup("")
        cancel = render('source-cancel', language, **values) if draft and draft.get('editing') else Markup('')
        if index > 1:
            target = ('lists' if step == 'preview' else 'bring') if replacing else 'lists' if draft.get('editing') else STEPS[index - 1]
            if (not draft.get('editing') or step == 'preview') and not (replacing and step == 'bring'):
                back = render("back", language, **values, target=target, label=t("back_" + target))
        if step == "welcome":
            content = render("welcome", language, **values)
        elif step == "tandoor":
            content = render("tandoor", language, **values, token_url=origin + "/settings/api",
                             **credential_controls(request, origin, language, values, step))
        elif step == "bring":
            social = join(render("social", language, label=t("social_" + provider), initial=provider[0].upper(), intro=t("social_" + provider + "_intro"),
                instructions=t("social_password_steps"), extra=t("social_apple_extra" if provider == "apple" else "social_other_extra"),
                support=support_url(language, apple=provider == "apple")) for provider in ("google", "apple", "facebook"))
            content = render("bring", language, **values, back=back, social_help=social,
                             **credential_controls(request, origin, language, values, step))
        elif step == "lists":
            empty = not draft.get('targets')
            if empty and not issue:
                notice = render("notice", language, kind="info", title=t("attention"), message=t("empty_lists"))
            chosen = SourceSelection.parse(draft['source_selection']) if 'source_selection' in draft else None
            content = render('replacement-list' if replacing else 'lists', language, **{**values, 'deletion_option': values['deletion_option'] if draft.get('editing') else Markup('')}, back=back, cancel=cancel,
                source_name=source_summary(draft, t) if replacing else '',
                sources=source_checkboxes(language, draft.get('sources', []), chosen.list_ids if chosen else ()),
                unassigned_checked='checked' if chosen and chosen.include_unassigned else '',
                target_disabled='disabled' if draft.get('editing') else '',
                target_hidden=render('option-hidden', language, value=draft['bring_uuid']) if draft.get('editing') else Markup(''),
                targets=options(language, draft.get('targets', []), 'uuid', draft.get('bring_uuid')),
                disabled='disabled' if empty else '')
        elif step == "scope":
            content = render('scope', language, **values, back=back,
                source_name=source_summary(draft, t), target_name=draft['target_name'],
                own_checked='checked' if draft.get('mode', 'own') == 'own' else '',
                shared_checked='checked' if draft.get('mode') == 'shared' else '')
        else:
            preview = draft["preview"]
            names = preview["names"] or [t("no_additions")]
            conflicts = preview.get('conflicts', {})
            differences = join(render('difference', language, name=x['t']['name'], source_name=x['t']['name'],
                source_spec=x['t']['spec'], source_status=t('reconciliation_closed' if x['t']['checked'] else 'reconciliation_open'),
                target_name=x['b']['name'], target_spec=x['b']['spec'],
                target_status=t('reconciliation_closed' if x['b']['status'] == 'recently' else 'reconciliation_open'))
                for x in conflicts.values())
            reconciliation = render('reconciliation', language, equivalent=preview.get('equivalent', 0), differences=differences) if conflicts else Markup('')
            changes = Markup('')
            if preview.get('previous_selection') is not None:
                previous = SourceSelection.parse(preview['previous_selection'])
                selected = SourceSelection.parse(preview['source_selection'])
                def change_text(ids, unassigned, names):
                    parts = [names.get(str(value)) or t('legacy_source', id=value) for value in sorted(ids)]
                    if unassigned:
                        parts.append(t('source_unassigned'))
                    return ', '.join(parts) or t('source_no_change')
                old_names = draft['connection'].get('source_names', {})
                if 'list_id' in draft['connection']:
                    old_names = {str(draft['connection']['list_id']): draft['connection'].get('tandoor_list_name', ''), **old_names}
                changes = render('source-changes', language,
                    added=change_text(set(selected.list_ids) - set(previous.list_ids),
                        selected.include_unassigned and not previous.include_unassigned, preview['source_names']),
                    removed=change_text(set(previous.list_ids) - set(selected.list_ids),
                        previous.include_unassigned and not selected.include_unassigned, old_names))
            content = render("preview", language, **values, back=back,
                replacement_review=(render('replacement-review', language,
                    old_account=draft['connection']['bring_email'], new_account=draft['email'],
                    old_destination=draft['connection']['bring_list_uuid'], new_destination=draft['bring_uuid'],
                    old_name=draft['connection'].get('bring_list_name') or draft['connection']['bring_list_uuid'],
                    mappings=len(draft['connection']['links']), archives=len(draft['excluded_entry_ids'])) if replacing else Markup('')),
                replacement_ack=render('replacement-ack', language) if replacing else Markup(''),
                cancel=cancel, source_changes=changes, equivalent=preview.get('equivalent', 0),
                source_review=source_review(language, list(preview.get('outside', {}).values()) +
                                           list(preview.get('tracked_reviews', {}).values())),
                source_name=source_summary(preview, t), target_name=preview['bring_name'],
                ownership_review=(render('notice', language, kind='warning', title=t('attention'), message=t(preview['ownership_issue'])) if preview.get('ownership_issue') else Markup('')),
                activation_disabled='disabled' if preview.get('ownership_issue') else '',
                reconciliation=reconciliation, reconcile_approval=render("reconcile_approval", language) if conflicts else Markup(""),
                scope=t("own" if draft["mode"] == "own" else "shared"), eligible=preview["eligible"], additions=preview["additions"],
                items=join(render("item", language, name=name) for name in names),
                items_note=t("items_truncated" if preview["truncated"] else "items_snapshot_note"))
    if connected and not error:
        content = join([render('connection-management', language, **values), content])
    elif draft and not error and (not draft.get('editing') or
            hasattr(request, 'app') and request.get('owner_id') and request.app['vault'].list_connections(request['owner_id'])):
        content = join([render('wizard-navigation', language, **values), content])
    output = render("layout", language, **values, language=language, language_form=language_form,
        eyebrow=t("dashboard_eyebrow" if connected else "setup_eyebrow"),
        heading=t('connection_detail_heading' if selected_connection else 'connections_heading') if connections is not None else
                t('connection_detail_heading' if profile and cid else "dashboard_heading" if profile else "setup_heading"),
        subtitle=t('connection_readonly_help') if connections is not None else t("dashboard_subtitle" if profile else "setup_subtitle"),
        notice=notice, content=content, steps=Markup('') if connections is not None else steps,
        footer_credits=render("footer-credits", language, github_icon=Markup(render("github-icon", language).strip())),
        help=render("help", language, support=support_url(language), setup_lifetime=values["setup_lifetime"],
                    deletion_help=t('direction_expanded_limit' if profile and 'source_selection' in profile else 'help_delete')))
    return web.Response(text=output, content_type="text/html", status=status)

