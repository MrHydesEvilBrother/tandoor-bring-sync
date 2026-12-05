# User guide

**English** · [Deutsch](USER_GUIDE.de.md)

## Set up a connection

Sign in to Tandoor and open `/bring-sync/` on the same HTTPS site. Start with disposable lists.

1. In Tandoor's API settings, create a personal token with shopping-list read and write permissions. The wizard checks the account and list access. Write permissions are first used during synchronization.
2. Enter the email from your Bring! profile and your Bring! password. If you use Google, Apple or Facebook to sign in, follow the wizard to set a Bring! password for the same account. Use the exact profile email, including an Apple relay address if applicable.
3. Choose one or more Tandoor lists, items **Without list assignment**, or both. Choose your own items or all items you can see. Select one Bring! destination.
4. Review the read-only preview and confirm. If the lists change before confirmation, review the new preview. An unfinished setup expires after 60 minutes or a bridge restart.

### Multiple households in one Tandoor space

Each Tandoor user manages their own connections. Tandoor shows list names across the space and controls item visibility through household and other access rules. Give each household its own Tandoor list and Bring! destination to avoid overlapping selections. [Tandoor list visibility](https://github.com/TandoorRecipes/recipes/issues/4986)

A Bring! destination can belong to only one active connection across all users, including shared destinations. On the Tandoor side, a selection that includes all visible items blocks overlapping selections. Different users can select the same source while syncing only their own items if they use separate Bring! destinations and there are no existing item conflicts.

## What synchronizes

| Operation | Direction |
| --- | --- |
| New open items and edits to name, amount or unit | Tandoor → Bring! |
| Completion and reopening of linked items | Both directions |
| New items or text edits in Bring! | Stay in Bring! |
| Automatic removal | Off by default. Available only from Tandoor to Bring!. |

The bridge leaves unrelated Bring! items alone. An entry on multiple selected Tandoor lists syncs once. Distinct entries can have the same name. The bridge checks for changes in the background, usually about once a minute. Large lists, slow services and incomplete reads can delay or pause work. Avoid other synchronizers on the same lists.

### Optional removal

Enable Tandoor → Bring! removal only if you accept that losing access to a Tandoor item can look like deletion. Use setup or **Edit Tandoor sources** to enable or disable it and confirm the preview.

The bridge waits at least ten minutes and requires successful checks at both ends of that interval, even across a restart. A reappearing item, access errors or a change to the selected sources stops pending removal. Only the linked, still-open, unchanged Bring! item can be removed. Completed, edited, archived and unrelated items stay in Bring!. Uncertain results require review. Try this with disposable lists before enabling it for everyday use.

## Manage connections

Open **My connections** to see statuses, lists and recent activity.

- **Add another connection** to link separate lists with saved or new credentials.
- **Edit Tandoor sources** to change the selection while keeping the destination and connection history. Previous links from deselected sources stay protected. Unresolved changes can block editing.
- **Renew credentials** to update the token, password or both for the same accounts. Review and confirm within five minutes. List access is checked before saving. Existing links and unresolved changes stay with the connection.
- **Replace Bring! account or list** to review and confirm a switch. It takes the old connection out of service and starts a new one with removal off. The old destination stays reserved. Matching names alone cannot restore links, so check for duplicates.
- **Review disconnect** to stop synchronization and remove the active local credentials. The lists stay as they are, but a change already in flight can finish. Revoke unused Tandoor tokens in Tandoor.

## Conflicts and uncertain results

Open **Safe next steps** on the affected connection and follow the available review.

| Situation | What to do |
| --- | --- |
| Conflicting edits or new differences during setup or reconnection | Review the actual items and confirm only the change you want. Conflict resolution can use Tandoor content and completion or apply Bring! completion alone. Bring! text changes stay in Bring!. |
| A previous change may have reached a service | Use **Verify original outcome** if offered. It reads both services and can confirm a matching result for a supported non-deletion operation. A missing item cannot confirm a removal. Avoid repeating a change while its result is unknown. |
| Another connection protects the item or list | Check your list selection and ask the administrator if it belongs to another user. |
| The linked Bring! item disappears | The Tandoor item stays in place and syncing for that link pauses. Changing its name, quantity or unit while open, or reopening after the bridge sees it completed, can resume sync. |
| An item is archived | Archiving a link leaves both lists unchanged. An open Tandoor item can resume under the same rules as a paused item, or after you review **Resume sync** under **Archived mappings**. A visible old item, name collision or unresolved change can block the addition. |

Confirm a review before it expires and repeat it if the data changes. Remote edits may occur while the bridge is writing. Check both lists and contact your administrator if the review cannot resolve the result. Disconnecting or reconnecting cannot undo remote changes or clear uncertain operations.

See [troubleshooting](TROUBLESHOOTING.md) for access and sync errors.
