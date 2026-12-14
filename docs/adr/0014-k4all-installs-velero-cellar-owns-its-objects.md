# k4all installs Velero; Cellar owns every Velero object

With `features.velero`, k4all installs Velero from its Helm chart, and the
k4all-operator sets what depends on the ClusterConfig: the node agent, the
plugins, and the server's flags (the default volume method, the backup
lifetime). Cellar, Velero's console in Headlamp, owns everything that is a
Velero object or that Velero reads at run time:

- the BackupStorageLocations and VolumeSnapshotLocations, with their
  credential Secrets;
- Schedules, Backups, Restores and the requests Velero acts on
  (DeleteBackupRequest, DownloadRequest, ServerStatusRequest);
- the ConfigMaps Velero reads: the node agent's, repository maintenance's,
  resource policies, resource modifiers;
- Velero's label on VolumeSnapshotClasses.

So the chart's values create no location, no schedule, no credentials
Secret and none of those ConfigMaps. Helm owns what a chart renders and puts
it back at every upgrade, and the operator applies the chart again whenever
the ClusterConfig or the release changes: a location or a schedule that
Cellar edited would go back to the chart's version.

Where Velero needs a ConfigMap from its first start, the operator names it
in the server's flags and creates it once, if it is missing, with k4all's
starting values. From then on it is Cellar's. The VolumeSnapshotClasses
k4all makes are seeds of the same kind: created once, with Velero's label,
then left to the admins.

## Considered options

- k4all creates a first storage location, for example on the cluster's own
  Ceph object store. Rejected: a backup kept in the cluster it protects is
  lost with it, and a default would make that look safe. Where backups go is
  the admin's choice, made in Cellar, which says whether a location is
  inside the cluster or outside.
- The chart's `configMaps` and `schedules` values, edited through the
  ClusterConfig. Rejected: the ClusterConfig would have to mirror Velero's
  formats, which change between Velero minors, and Cellar would have to
  write the ClusterConfig. Cellar must work without k4all, and never writes
  the ClusterConfig.

## Consequences

- Turning Velero off uninstalls the chart only. The CRDs stay
  (`cleanUpCRDs: false`), and so does every object in Velero's namespace and
  every backup in the storage locations.
- What k4all owns, Cellar shows read-only on a k4all cluster, with a link to
  the k4all addon's Backups page; the rest has one writer.
- The names of the ConfigMaps the operator passes in the flags are a contract
  with Cellar, like the ingress fields of
  [ADR-0013](0013-consoles-name-routes-under-the-ingress-domain.md).
- The chart's default values render a location, a snapshot location and the
  repository maintenance ConfigMap. The release manifest turns each one off,
  and a chart bump must check that they stay off.
