# Security

**English** · [Deutsch](SECURITY.de.md)

Report vulnerabilities using [GitHub Private Vulnerability Reporting](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/security/advisories/new). Include the affected version, impact and steps to reproduce with test data. Remove passwords, tokens, cookies and personal data from logs and screenshots.

## Access and credentials

The bridge verifies the signed-in Tandoor session and limits connection management to that account. It checks the browser's origin and a session-bound security token before accepting changes. Keep the bridge on the [same HTTPS origin](docs/REVERSE_PROXY.md) as Tandoor. Keep the backend port private and exclude cookies, credentials and request bodies from proxy logs.

Credentials and item mappings are encrypted on disk. A small amount of metadata, including numeric Tandoor owner IDs, remains visible in the database. The bridge decrypts credentials to contact Tandoor and Bring!. Anyone with control of the host or Docker/Portainer, or with both the database and its key, can access the stored data. Protect the volume and [full backups](docs/MAINTENANCE.md#backup-and-rollback) accordingly. Revoke exposed Tandoor tokens in Tandoor and change exposed Bring! passwords in Bring!.

## Remaining risks

- A volume belongs to one Tandoor installation. The bridge cannot reliably detect a different Tandoor database at the same origin. Reused user IDs can give access to old connections. Follow the [replacement procedure](docs/MAINTENANCE.md#domain-changes-and-tandoor-replacement).
- Synchronization depends on an unofficial Bring! API. Remote edits can race with synchronization. Loss of Tandoor access can resemble deletion and affect optional removal. Review conflicts and uncertain results before intervening. [Synchronization limits](docs/USER_GUIDE.md#what-synchronizes)
- Use one bridge instance per volume and avoid overlapping synchronizers on the same lists. A local restore leaves changes in both remote services in place.
