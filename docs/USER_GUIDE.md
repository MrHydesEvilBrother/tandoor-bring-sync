# Tandoor ↔ Bring! user guide

**English** · [Deutsch](USER_GUIDE.de.md)

[Installation](INSTALL.md) · [Updates and backups](MAINTENANCE.md) · [Troubleshooting](TROUBLESHOOTING.md)

## Set up a connection

Sign in to Tandoor and open `/bring-sync/` on the same HTTPS site, for example `https://tandoor.example.invalid/bring-sync/`. Start with separate test lists. Each user sees only their own connections.

1. **Tandoor:** Create a personal API token with shopping-list `read write` permissions under `/settings/api`, or use the API settings link in the wizard. The wizard checks the account and reads the lists, but does not test write access.
2. **Bring!:** Enter the email shown in your Bring! profile and your Bring! password. If you sign in with Google, Apple or Facebook, follow the password setup instructions in the wizard. Your usual Bring! login remains unchanged. Use the exact profile email, including an Apple relay address if applicable. [Authentication details](AUTHENTICATION_RESEARCH.md)
3. **Lists and scope:** Choose one or more Tandoor lists, entries **Without list assignment**, or both. Decide whether to sync only your own items or all accessible items. Select one Bring! destination list. If duplicate list names are unclear, rename the list in Bring! and reload the selection.
4. **Preview and confirm:** Check the selected lists, scope and planned additions. Nothing is changed in either service during the preview. Confirm to save the connection. If anything has changed, review the updated preview.

Use the language selector to switch between English and German. An unfinished setup expires after 60 minutes or a bridge restart. Keep your Tandoor session active; if a newer tab has replaced the form, reload it. Changing credentials clears later selections.

### Multiple households in one Tandoor space

Tandoor shows shopping list names to members across the space. The items you can see depend on your household and other Tandoor access permissions. Use a separate named Tandoor source list and a separate Bring! destination for each household to avoid selection conflicts. The names remain visible across the space and Tandoor still controls access to the items. [TandoorRecipes/recipes#4986](https://github.com/TandoorRecipes/recipes/issues/4986)

The bridge blocks overlapping source selections if either connection syncs all visible items. Different users can select the same Tandoor list if both sync only their own items and use distinct Bring! destinations, subject to the existing item ownership checks. [Ownership reference](OWNERSHIP.md)

## What synchronizes

| Operation | Direction and limits |
| --- | --- |
| New open items and changes to name, amount or unit | Tandoor → Bring! |
| Completion and reopening | Both directions for linked items |
| New Bring! items and free-text edits | Stay in Bring! |
| Automatic removal | Off by default. Bring! → Tandoor removal is always disabled. |

Existing unrelated Bring! items remain untouched. A Tandoor entry on several selected lists is synced once. Different entries with the same name can appear separately.

Synchronization runs about once a minute. Do not run two synchronizers for the same lists. Incomplete list reads can pause synchronization.

Missing items are checked at increasing intervals for up to 24 hours. The normal list check continues, so items that become visible there again can be processed immediately. A missing item does not prove that it was deleted. If the result of a previous change is unclear, the affected item remains protected even after automatic verification stops. You can use **Verify original outcome** when available. [Technical limits and retry behavior](COMPATIBILITY.md#deletion-evidence-boundary)

### Optional automatic Tandoor → Bring! removal

Enable this only if you want items removed from Tandoor to be removed from Bring! as well.

1. Enable the option during setup or under **Edit Tandoor sources**. Accept the risk and confirm the preview. To disable it, clear the option and confirm again.
2. An item must be missing from Tandoor for at least ten minutes, with successful checks at both ends of that period. Restarting the bridge does not shorten the wait. If the item reappears, access fails or the source configuration changes, removal is stopped.
3. Only the linked, still open and unchanged Bring! item is eligible. Completed, edited, unrelated and archived items are preserved. Uncertain results remain blocked.

**Important:** Losing access to an item or recipe can look like deletion. Automatic removal cannot reliably distinguish these cases. Leave the option off if that risk is unacceptable.

Test first on separate lists: sync an open item, delete it in Tandoor and check Bring! before and after ten minutes. Repeat with removal disabled and with a completed or edited Bring! counterpart; those items should remain. [Deletion evidence and test coverage](COMPATIBILITY.md#deletion-evidence-boundary)

Older single-list connections do not support automatic removal. Use **Edit Tandoor sources** to upgrade the connection without losing its history, then explicitly enable removal if wanted.

## Manage connections

Open **My connections** to see each connection's lists, status and recent activity. With one connection, its dashboard opens directly; with several, the overview opens first.

- **Add another connection:** Set up separate lists using saved or new credentials. Canceling does not change existing connections.
- **Edit Tandoor sources:** Change the selected source lists while keeping credentials, item scope, destination and history. Previously linked items from deselected sources remain protected. Open conflicts or uncertain changes can block editing.
- **Load saved list names:** Replace list IDs displayed by older profiles with their current names.
- **Review disconnect:** Remove the local connection and its active credentials. Items in Tandoor and Bring! are not deleted. Uncertain changes require an additional confirmation, and a request already in progress may still finish. Revoke unused Tandoor tokens separately if appropriate.

A Bring! list can belong to only one active connection, even across users. Overlapping Tandoor sources may also cause a conflict. Resolve warnings before trying to connect the same items again. [Ownership reference](OWNERSHIP.md)

### Renew credentials for the same connection

1. Open the connection and choose **Renew credentials**. Enter a new Tandoor API token, Bring! password or both. Leave the Bring! email blank to use the stored login, or enter the current email for that same account with its password.
2. Review and confirm within five minutes. The bridge verifies the signed-in Tandoor user ID on its bound installation, the authenticated Bring! account ID and access to the configured lists. The preview checks read access. Synchronization still needs the relevant upstream write permissions.
3. The same connection keeps its item IDs, mappings, archives, and pending writes. Exact visible results can verify an existing write after renewal. Unclear outcomes stay protected from retry.

New connections record the Bring! account ID during setup. For an older connection that lacks this record, verify the working Bring! login before changing the password. You can use **Renew credentials** with the current Bring! password to record the ID. If the old password already stopped working and the account ID was never recorded, the bridge cannot confirm continuity. Access to the same shared list and a matching email are insufficient proof.

After renewal, replacement or disconnect, local credentials retired by that action are removed from the active connection records. History for ownership, item UUIDs, mappings, archives and uncertain writes is retained as needed. Other active connections may still use their own copies of the same credentials. Older backups and SQLite files may retain encrypted copies. Revoke a Tandoor token in Tandoor and change a Bring! password in Bring! when the old credential must stop working, including after suspected exposure. Check other connections that still use the credential before revoking it. [Backup and rollback](MAINTENANCE.md#backup-and-rollback)

### Replace a Bring! account or destination

1. Open the existing connection and select **Replace Bring! account or list**.
2. Select the account and destination, review the preview and confirm both acknowledgments and any offered initial reconciliation approval. Tandoor credentials, sources and scope stay the same.
3. The old connection becomes inactive. The new connection starts with new mappings and automatic removal disabled. The switch itself does not modify either shopping list. Matching names do not automatically link items, so duplicates are possible.

Conflicts, unresolved changes, reserved destinations or loss of access to the old account may prevent replacement. The old destination stays reserved. Disconnecting the new connection does not reactivate the old one. For rollback, contact the operator before making further changes. [Backup and rollback](MAINTENANCE.md#backup-and-rollback)

### Review and archive mappings

A mapping links a Tandoor item to its Bring! counterpart. If the counterpart
disappears, the bridge pauses that item and leaves it in Tandoor. The same
unchanged item stays paused across restarts. A quantity, unit or name change
in Tandoor can resume sync while the item is open. Checking it off creates
nothing in Bring!. Reopening it can resume sync once the bridge has observed
the completed state. These actions work without a visit to the bridge.

**Resolve mapping** keeps the original link in the encrypted archive and leaves
both shopping lists untouched. Archived items follow the same automatic rules.
To resume an unchanged archived item, open **Archived mappings**, choose
**Resume sync**, review the planned Bring! addition and confirm. The item must
be open in Tandoor. A visible previous item, a Bring! name collision, an
ownership conflict or an uncertain write can block the addition.

**Archive all** reviews up to 20 mappings together. If one is unsafe, none of the group is archived. You can review the items separately instead. Archived items are not errors on their own. [Ownership and limits](OWNERSHIP.md)

## Safe conflict and uncertainty guidance

Open **Safe next steps** in the affected connection and follow the offered review.

| What you see | What to do |
| --- | --- |
| Conflicting edits or Bring! free text | Open **Review resolution**. Choose Tandoor content and completion, or only Bring! completion. Bring! text edits may still be flagged. |
| Initial differences without approval | Review the preview in the source editor, if offered. Confirm before allowing an overwrite. |
| Expired or invalid unused approval | Use **Review unused approvals** if offered. Review all remaining eligible decisions again. |
| Uncertain result or quarantined item | Use **Verify original outcome**. This reads both services and can resolve a supported non-deletion operation only if the recorded result matches. It sends no new change. |
| Ownership conflict or overlapping sources | Check your connections and source selection. Ask the administrator for help if the affected link is protected or belongs to another user. |
| Paused or archived item | Edit or reopen it in Tandoor. For an archived item you can also review **Resume sync**. |
| Persistent error | Check access and recent activity; see [Troubleshooting](TROUBLESHOOTING.md). |

Reviews expire after five minutes and must be repeated if the underlying data changes. If approval or recovery is no longer available, contact your administrator. Disconnecting or creating a new connection does not resolve uncertain changes or undo changes already made. [Technical recovery reference](OWNERSHIP.md#recovery-and-uncertainty)

The bridge gives each connection a bounded turn. A slow service or a large
list can defer some work to later passes. A write interrupted by the time
limit is subject to the same recovery rules as a lost response. Its recorded
intent stays protected and the worker verifies any readable result before
considering that operation resolved. [Worker monitoring](MAINTENANCE.md#web-liveness-and-worker-progress)

### Synchronization activity and privacy

Open **Recent synchronization activity** for the latest results and warnings. Administrators can check container logs in Portainer or with `docker compose logs tandoor_bring`. Share only the time (UTC) and relevant error codes, not passwords, tokens or shopping-list contents. [Diagnostic details](CONNECTION_STORAGE.md#bounded-diagnostic-metadata)
