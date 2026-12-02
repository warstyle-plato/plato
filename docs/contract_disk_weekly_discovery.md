# Weekly discovery of connected Disk folders

The Monitor can save one canonical public Yandex Disk folder per project and
check its catalog every seven days after enabling or the last successful check.
It discovers paths, names, SHA-256 values and sizes only. It never downloads,
checks, stages or imports documents, chooses financial sources, changes accepted
source pins, or confirms signatures, prices, terms or schedules.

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
