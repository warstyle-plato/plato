# Weekly discovery of connected Disk folders

The Monitor can save one canonical public Yandex Disk folder per project and
check its catalog every seven days after enabling or the last successful check.
A successful manual scan of the enabled URI also requests an early worker pass.
The metadata child has no download capability. After publication a separate
native step checks newly discovered and changed content in the same scope.
The first catalog defaults to inventory only. A settings save by the current
administrator may include existing legal PDFs and KS-6a XLSX (include_existing)
and, separately, existing act folders (include_acts also requires include_existing).
The authorization epoch covers both grants. Existing connections gain neither
permission on upgrade. A coverage change is never itself an intake trigger.
The status distinguishes excluded inventory from a completed review. Current,
unacknowledged changes predating the queue use the regular classifier. A previous
manual-date-only KS-6a result may retry once for the same source, path and digest.
The worker checks PDF ownership and visible EDO approval marks before using
the normal document upload path. Visible marks do not verify a certificate.
Act workbooks, scans without verified requisites, unsigned documents and ambiguous
matches need review. The card retains its existing source and schedule guards.
Automatic additions are visible from the worker's UTC processing date.
Unfinished downloads remain due for an hourly retry. Rechecking uses the
current catalog and native hashes. Acknowledgement cannot authorize intake.

The settings and metadata observations are private project data under
`.contract_disk_sources/weekly/`, with directories 0700 and files 0600. A single
atomic `connection.json` holds settings and observation state. Immutable metadata
manifests have their own bounded namespace. Existing native catalogs, `latest`,
stages, result tickets and financial decision files remain separate.

A first observation is explicitly a baseline. Later comparable observations
identify discovered, modified and absent paths. A changed coverage or connected
folder starts another baseline and retains unreviewed earlier observations.
Absence from a remote folder never deletes an accepted document. Missing hashes,
invalid sizes, pagination changes, provider errors or capacity failures preserve
the last complete catalog. No unavailable value is interpreted as unchanged.

The interface distinguishes these observations from checked documents. Marking
observations as reviewed acknowledges only their displayed IDs, guarded by both
settings and pending revisions. It does not import them. “Check discovered files”
starts the existing manual native scan for the saved URI and current project/date;
all source freshness, selection, owner, stage expiry, seal and application checks
still apply. Weekly cached observations carry no native revision, eligible IDs,
selection, stage token or row authority.

## Authorization and execution

All three private routes require the current Monitor administrator key:

- `POST /monitor/contracts/disk/weekly`: read status.
- `POST /monitor/contracts/disk/weekly/settings`: explicit opt-in/off with settings CAS.
- `POST /monitor/contracts/disk/weekly/reviewed`: acknowledge selected metadata observations with pending CAS.

Only an HMAC authorization epoch is persisted, bound to purpose, resolved project
storage, canonical URI and configuration generation. No key or session is saved
or sent to Disk. Observed rotation/revocation latches a pause until settings are
explicitly saved with current access, even if an old key later reappears.

`DEVELOPAID_DISK_WEEKLY_WORKER=1` is an explicit native-image capability. Docker's
default is 0; both native production image builders (`build-yandex` and
`guide-hotfix-yandex`) opt in. Startup also requires a local authoritative core
(no `_projects_remote_url` forwarding). Front/proxy/default/preview images do not
start the worker. Host deployment behavior is unchanged.

Staging and active native containers can share this capability and the same data
volume. Nonblocking global and per-connection flocks coordinate all workers on
that shared filesystem. This does not claim coordination across independent
disks. Alias/storage bindings and schema versions are checked before requests
and publication. No namespace/config lock is held over network calls. Shutdown
signals and joins the owned thread with a bounded timeout.

One bounded traversal is attempted per pass, one at a time across the shared
store. Public metadata calls retain the native 150-second / 400-call, depth and
500-file limits. Before every request and publication, existing manual run locks
are probed read-only: manual jobs defer discovery and keep both native job slots.
The worker never admits jobs into, sweeps or purges the native Store.

Provider failures retry after one hour; manual contention defers for two minutes.
Effective next check is the later of normal due time and retry time. Last good
catalog and pending observations survive failures and restarts. Publication
merges the current pending state under its short lock, so concurrent review
acknowledgments are not lost. Caps are 128 unique manifests, 2000 pending
observations, 2 MiB per JSON record and 256 saved project connections. Capacity
failure is explicit and retains evidence; no automatic evidence purge occurs.

Tests use fake clocks and local fixtures only, including concurrent processes,
manual priority, rotation, stop/config races, restart, failed and malformed
metadata, private storage, strict request fields and native-image wiring.

The weekly provider transport is isolated in one stdlib-only RPC child per
traversal. The existing metadata query builder and catalog policy run in the
parent. The child receives only bounded public-metadata URLs and response caps;
its environment is an explicit PATH/LANG allowlist, Python runs isolated without
site startup hooks, and it imports no application/configuration/financial modules.
It accepts only the exact HTTPS public metadata API; downloads and redirects are
refused. No lock descriptors or administrator/session/provider credentials are
inherited. Requests and replies are strict bounded JSON through private pipes.

The parent enforces an absolute 20-second request and 150-second traversal budget
across DNS, connection, headers and body. It checks stop, role/configuration,
authorization and manual activity throughout waiting, then terminates and reaps
the child on completion or cancellation. A Linux parent-death signal and separate
155-second alarm bound child lifetime if its parent disappears. The native manual
Client/transport is unchanged. Socket inactivity timeouts alone are not treated
as total-read deadlines.
