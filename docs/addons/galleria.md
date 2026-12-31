# Galleria, the application store

Galleria finds applications and installs them from Headlamp. It searches [Artifact Hub](https://artifacthub.io), your own
chart repositories, and the catalogs of OLM, the Operator Lifecycle Manager. It installs with Helm, with
[Argo CD](argocd.md), or as a commit to a Git repository that Argo CD follows. What already runs can be saved to Git
too, so that the repository can make the cluster again.

## What you can do

| Area | What it has |
|---|---|
| Store | one search for charts and operators. The page of a package shows what it asks the cluster for, its settings, its versions and its security report |
| Install | name and namespace, who keeps it running (Helm, Argo CD or Git), its settings as a form or as YAML, and a web address under the cluster's domain |
| Installed | everything that Helm, Argo CD or OLM installed: its pods, its objects, its settings, its history and the way back |
| Updates | what has a newer version, how far the step is, and what it brings |
| Git | connect a repository, compare it with the cluster, save what runs, or deploy all of it to a new cluster |
| Argo CD | applications, projects and repositories |
| Operators | installed operators, their catalogs, and forms for the objects that they add |
| Sources | the repositories to search, your own with their credentials |

Every change is shown before it is made, and then runs as a task that waits for the answer of the cluster.

## Turn it on

In Headlamp under **k4all → Settings → Features**, turn on **Application store (Galleria)**, or in the ClusterConfig:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"galleria":{"enabled":true}}}}'
```

Headlamp restarts, and **Galleria** is then in its sidebar. The feature is only this console: nothing else is installed
yet. Open **Galleria → Setup** and add what you want:

| Part | What it adds |
|---|---|
| the hub, a small service in the namespace `galleria` | Helm, private repositories, and Git. Without it you can search Artifact Hub, and install with Argo CD and OLM |
| OLM | operators from its catalogs |
| Argo CD | applications that follow Git. It is a feature of k4all: turn it on in **Settings → Features** |

k4all does not update the hub or OLM: that is done in **Setup** too. An update of k4all can bring a new version of the
console. Then open **Setup** as an admin and update the hub as well: until then, what the hub does is still the old way.
If the pages look as before, reload them with an empty cache.

## A Git repository you have already

Galleria can work with a repository that Argo CD deploys today, also one that it did not write. Choose the folder of the
applications when you connect it: `apps`, another one, or the whole folder of the target. Every application that Argo CD
takes from there is listed and compared with the cluster, and the version and the values of a chart can be changed in its
own file, comments and order kept. What cannot be changed safely is shown read-only, with the reason.

## Roles

They come with the hub:

| Role | Can |
|---|---|
| `galleria-viewer` | see the store, what is installed, and the sources. Never a Secret |
| `galleria-installer` | also install with Helm |
| `galleria-admin` | also manage sources, Git repositories, Argo CD and OLM |
| `galleria-credentials` | write the credentials of sources and repositories, and never read them |

Helm runs with **your** rights. A user with `galleria-installer` for the whole cluster and `edit` in one namespace can
install in that namespace only. Someone who may commit to a repository that Argo CD deploys can do what Argo CD can.

## Limits

- Git keeps what is installed and how, not the data. Back the volumes up with [Cellar](cellar.md).
- A very large repository is slow to compare: the hub reads it into its memory each time.
- While the hub is down, Kubernetes cannot finish the deletion of a namespace. If you do not want the hub any more, remove
  it in **Setup**.
- Galleria leaves the components of k4all alone. They are changed in the pages of k4all.

Turning the feature off removes the console only. What was installed with it stays, and so do the hub and OLM: remove
them in **Setup** first if you want them gone.

## More

[Applications: Galleria](../headlamp-plugin.md#applications-galleria) in the page about k4all in Headlamp, and
[Galleria on GitHub](https://github.com/kalik1/galleria) with the layout of the Git repository.
