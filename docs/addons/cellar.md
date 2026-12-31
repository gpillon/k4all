# Cellar, the console for backups

Cellar is the console of [Velero](velero.md) in Headlamp. It answers one question: can I get it back? Every backup is a
mark on a time line, for each schedule or each namespace, together with the runs that a schedule missed. It says where a
backup lies, and whether it survives the loss of the cluster.

## What you can do

| Area | What it has |
|---|---|
| Overview | the time line, a verdict in one sentence, and what needs attention, each with its repair |
| Back up now | choose namespaces, apps or the whole cluster, how the data of the volumes is saved, where, and for how long |
| Schedules | ready-made plans or your own times; pause, resume, and back up at once |
| Restores | a wizard: into which namespace, what is there already, which storage; then what came back and what did not |
| Locations | the S3 buckets where backups go: on another machine, at a cloud, or in the cluster's own Ceph |
| Volumes | for each StorageClass which method works, and why another does not |
| Virtual machines | what protects each VM, with its disks; back up and restore one VM |
| Data movement, Repositories, Server | what is copied now, Velero's repositories, and its settings |

The pages of Headlamp for a namespace and for a volume claim also get a part **Backups**. Every change is shown as YAML
before it is made.

## Turn it on

Cellar comes with Velero: in Headlamp under **k4all → Backups**, or in the ClusterConfig:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"velero":{"enabled":true}}}}'
```

Headlamp restarts with the console, and **Cellar** is then in its sidebar.

**Then add a storage location**, in **Cellar → Locations**. k4all makes none, and without one there is no backup. Take a
bucket outside this cluster: one on the cluster's own Ceph is lost together with the cluster. See
[Where backups go](../velero.md#where-backups-go).

## What k4all owns, and what is Cellar's

k4all owns the installation of Velero: its version, its plugins, the node agent, and the defaults for the method and the
lifetime. They are on the page **k4all → Backups**, and Cellar shows them without a way to change them. Locations,
schedules, backups, restores and policies are made in Cellar.

## Roles

| Role | Bind it | Can |
|---|---|---|
| `cellar-viewer` | cluster-wide | see backups, schedules, restores and locations. Never a Secret |
| `cellar-viewer-velero-ns` | in the namespace `velero` | read Velero's settings there. For viewers and operators |
| `cellar-operator` | cluster-wide | also back up now. No restore, and no delete |
| `cellar-admin` | in the namespace `velero` only | also restore, read what is in a backup, delete backups, and manage locations, their credentials and schedules |
| `cellar-admin-cluster` | cluster-wide | also mark snapshot classes for Velero |

Who can restore can make any object in the cluster, and who can read a backup sees the Secrets in it. So `cellar-admin`
is a role for administrators of the cluster. Bind it together with `cellar-operator`:

```bash
kubectl create clusterrolebinding ann-backups --clusterrole=cellar-operator --user=ann@example.com
kubectl -n velero create rolebinding ann-backups --clusterrole=cellar-admin --user=ann@example.com
```

## Limits

- A schedule that was paused shows the pause as missed runs, because Velero does not write it down. A backup that
  somebody deleted looks like a missed run too.
- After a restore from a snapshot, a volume gets its data only when a pod uses it.
- Logs and contents of a backup need a location that your browser or Velero's pod can reach. Cellar says which way it
  takes.

## More

[Backups with Velero](../velero.md) is about backups on k4all: the methods, each storage, VMs, and what to look at after a
restore. [Cellar on GitHub](https://github.com/kalik1/cellar) has the details of the console.
