# How k4all is built

For somebody who wants to work on k4all: the parts, where each one is, and the way of a change from a commit to a
node. How to run the tests and what a pull request needs is in [CONTRIBUTING.md](../CONTRIBUTING.md). What the words
mean is in [GLOSSARY.md](../GLOSSARY.md), and why something is as it is, in [adr/](adr).

k4all is two things that are released together:

- **an image of an operating system**, with Kubernetes, CRI-O and the scripts of k4all in it. A node boots from it;
- **a list of components with their versions**, the *release manifest*. The k4all-operator installs them in the cluster.

```mermaid
flowchart TD
  operator["k4all-operator"] -->|a version| manifest
  consoles["Hangar, Cairn, Cellar, Cloister, Galleria"] -->|a version| manifest
  upstream["Calico, KubeVirt, Rook and others"] -->|a version| manifest
  subgraph repo["the repository gpillon/k4all"]
    plugin["the k4all pages in Headlamp"] -->|a version| manifest["release manifest"]
    host["Containerfile, scripts, systemd units"]
    installer["installer addon, kickstarts"]
  end
  manifest --> image["node image"]
  host --> image
  image --> iso["ISOs"]
  installer --> iso
  iso -->|installs| node["node"]
  image -->|"a hop, with a reboot"| node
  manifest -->|"a cluster patch, no reboot"| cluster["components in the cluster"]
  node -->|"starts the k4all-operator"| cluster
```

## The parts of the repository

| Folder | It has |
|---|---|
| `bootc/Containerfile` | the node image, on top of Fedora bootc |
| `bootc/overlay/` | the files that go into the image as they are: the scripts, the settings, and the release manifest, `usr/local/share/k4all-release.yaml` |
| `bootc/systemd/` | the units that set up a node at its first boots, and those of the upgrade tool |
| `bootc/iso/`, `bootc/scripts/` | the settings and kickstarts of the ISOs, and the scripts that build the image and the ISOs |
| `k4all-anaconda-addon/` | the pages of k4all in the installer (Anaconda), and its part of a kickstart |
| `headlamp-plugin/` | the [k4all pages in Headlamp](headlamp-plugin.md). [`DESIGN.md`](../headlamp-plugin/DESIGN.md) and [`DISTRIBUTION.md`](../headlamp-plugin/DISTRIBUTION.md) are its notes for developers |
| `bootc/upgrade/` | the list of the releases, the policy for new versions, and the programs that make and check a release |
| `bootc/tests/` | the tests |
| `docs/`, `docs-site/` | these pages, and [the documentation site](documentation-site.md) |
| `.github/workflows/` | the automation: [release-automation.md](release-automation.md) says what each file does |

## Where the versions are

Each version is written in one place, or in a few that a check holds together.

| Version of | It is in |
|---|---|
| everything that k4all puts into the cluster, the k4all-operator and the consoles too | the release manifest |
| Fedora, Kubernetes, CRI-O, Helm, yq | the arguments at the top of `bootc/Containerfile`. The repository of the Kubernetes packages, `bootc/overlay/etc/yum.repos.d/kubernetes.repo`, has the minor too |
| the k4all pages in Headlamp | `headlamp-plugin/plugin/package.json`. The release manifest says which version a cluster gets |
| k4all | the tag. `bootc/upgrade/releases.yaml` lists each release, with its Kubernetes and from which releases a node can go to it |

Some versions belong together, such as KubeVirt and virtctl: see
[Coupled pins](../CONTRIBUTING.md#coupled-pins). [`bump-policy.yaml`](../bootc/upgrade/bump-policy.yaml) says for each
version where its updates come from, and which of them the release bot may take by itself.

## From the files to the image and the ISOs

[`build.yaml`](../.github/workflows/build.yaml) does all of it. A pull request builds no image. A push to `main` builds
the image, and the push of a tag also the ISOs and the release. The tag of a cluster patch builds neither an image nor
ISOs: the release has only the manifest.

1. **The image.** It is built from the Containerfile for amd64 and arm64, and goes to `ghcr.io/gpillon/k4all-bootc`.
   The release manifest gets the version of the release, and the image has a copy of the manifest and of the list of
   releases.
2. **The ISOs.** [bootc-image-builder](https://github.com/osbuild/bootc-image-builder) makes an installer out of the
   image. `remaster-iso.sh` puts the installer addon into it. For each architecture there are four: one that asks, and
   three that ask nothing, for the first node, for a control plane and for a worker. [install.md](install.md) says what
   each one is for.
3. **The graph.** `build-graph.py` makes `upgrade-graph.json` from `releases.yaml` and the digests of the images. Nodes
   read this file from the Latest release to know where they can go
   ([ADR-0009](adr/0009-graph-pins-images-as-index-digest.md)).

`make -C bootc image` and `make -C bootc iso-attended` do the first two steps on your machine, with podman. It needs
much time and disk.

## On the node

- **The installer** writes two files: `/etc/k4all-config.yaml`, with the answers as a ClusterConfig, and
  `/etc/node-type`, with the role.
- **The first boot** runs the `fck8s-*` units. The *role dispatcher* takes the scripts of the role from
  `/usr/local/bin/overrides/`. The first node, called the bootstrap node, makes the cluster with kubeadm, and every
  other one joins it.
- **On the first node, `deploy-operator.sh`** writes the ClusterConfig and the release manifest into the cluster, as
  objects, and installs the k4all-operator of that manifest.
- **The k4all-operator** installs the components of the manifest, the optional ones only when their feature is on in the
  ClusterConfig, and keeps them so.
- **`k4all-upgrade`** brings the node to the next release. The operator and the node talk through annotations of the
  Node ([ADR-0006](adr/0006-operator-and-nodes-talk-through-node-annotations.md)). Each step is in
  [upgrade-internals.md](upgrade-internals.md).

## What comes from other repositories

| Part | Repository | What a release of it has, for k4all |
|---|---|---|
| k4all-operator | [gpillon/k4all-operator](https://github.com/gpillon/k4all-operator) | its images on `ghcr.io`, and `install.yaml` |
| the consoles [Hangar](addons/hangar.md), [Cairn](addons/cairn.md), [Cellar](addons/cellar.md), [Cloister](addons/cloister.md), [Galleria](addons/galleria.md) | [kalik1/hangar](https://github.com/kalik1/hangar), [cairn](https://github.com/kalik1/cairn), [cellar](https://github.com/kalik1/cellar), [cloister](https://github.com/kalik1/cloister), [galleria](https://github.com/kalik1/galleria) | an image with the Headlamp plugin. All but Galleria also a file `<name>-cluster.yaml`, with the roles and what else it needs in the cluster |
| all other components | their own projects | a Helm chart, or a manifest |

So a repair in one of them reaches nobody by itself. It is out when a release of k4all has the version.

**The operator holds the knowledge about components**: which feature turns one on, what has to be there before, and
what holds its removal. A new field of the ClusterConfig is made there. The installer and the k4all pages in Headlamp
then need it too, in this repository.

**The pages in Headlamp** are images that hold only files. The release manifest starts them as init containers of Headlamp,
and each copies its plugin into it. The one of k4all is built here, by the push of a tag
`headlamp-plugin-v<version>`.

## How a change gets into a release

| Your change | The way |
|---|---|
| **a new version of a component** | It has to be released in its own repository first. Then a pull request here moves the version in the release manifest, with a [change fragment](../CONTRIBUTING.md#change-fragments): a small file that says in which kind of release the change can go out. For small updates the release bot makes that pull request |
| **k4all itself**: the image, the installer, the upgrade tool | A pull request, with a change fragment when it changes the image or the installer |
| **a new component** | [Add a component](../CONTRIBUTING.md#add-a-component) has the list. It mostly begins in the k4all-operator, with the feature that turns it on |
| **the pages in Headlamp** | A pull request in `headlamp-plugin/`, with a new version in `package.json`. After its tag, a second one moves the version in the release manifest |
| **the documentation** | A pull request in `docs/`. It is the text of the next release. For one that is out: [documentation-site.md](documentation-site.md#correcting-a-release-that-is-out) |

There are three kinds of releases ([ADR-0012](adr/0012-patches-are-cluster-or-node-patches.md)):

| Kind | It changes | On a cluster |
|---|---|---|
| **cluster patch** | only the release manifest | one control plane applies it. No node reboots |
| **node patch** | the image too | each node reboots once. As a rule a node can also skip it, and go to a newer one |
| **minor** | what no node may skip | each node reboots once |

## How a release becomes official

1. **Prepared.** A pull request adds the release to `releases.yaml`, and its notes to `docs/release-notes/`.
2. **Built.** The push of the tag starts `build.yaml`. It tests an install and the hops in virtual machines, or the change
   of the components for a cluster patch, and publishes the release as a *candidate*. No cluster takes a candidate by itself.
3. **Tested.** The files that were published are tested again, in virtual machines and in the lab, on several nodes.
4. **Latest.** A patch with every check green is promoted by the clock. A minor also needs the yes of a maintainer. From
   then on clusters see it.

The release bot prepares and tags a cluster patch with small updates by itself, while its switches are on.
[releasing.md](releasing.md) is the guide for all of this, and the
[status page](https://gpillon.github.io/k4all/releases/) shows where each release is.

## The tests

| Test | It looks at | Where it runs |
|---|---|---|
| `bootc/tests/upgrade/` | the upgrade tool, the scripts, the release manifest, the image's files, the release programs, the links of these pages. Nothing is built | your machine, and each pull request |
| `k4all-anaconda-addon/tests/` | the installer addon, and the kickstarts of the ISOs | the same |
| the tests of `headlamp-plugin/plugin/` | the pages in Headlamp | your machine, and a pull request that changes them or the release manifest |
| `chart-pins`, `coupled-pins` | what a new version of a component changes, and whether what belongs together moved together | each pull request |
| `kind-e2e` | the operator installs the components in a cluster of containers, and upgrades them | a pull request that changes the release manifest or this test, and each release |
| VM test | one node: an install from the ISO, hops, and the sync of a cluster patch | each release, and every Sunday |
| lab | several nodes, with Ceph and a virtual machine | each release, on a machine that somebody lends: [lab-runner.md](lab-runner.md) |

[lab-tests.md](lab-tests.md#what-each-class-of-release-is-tested-on) says what each kind of release is tested on, and
what no program tests.

## What only the maintainers can do

Everybody can open an issue or a pull request. For these a maintainer is needed:

- let the checks of a pull request from a fork run;
- merge into `main`. It takes only pull requests, with four green checks;
- push a tag, here and in the repositories of the operator and the consoles;
- say yes to a minor, and to an update that the bot may not take by itself;
- the [settings on GitHub](release-automation.md#what-it-needs-on-github), the keys and the lab.
