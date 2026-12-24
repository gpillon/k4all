# Contributing

The words used here are in [GLOSSARY.md](GLOSSARY.md). The tests and linters
that every pull request must pass are in
[`.github/workflows/checks.yaml`](.github/workflows/checks.yaml).

## Change fragments

A change fragment is a small file that says which release a pull request can
ship in. Releases are cut from what is on `main`, so the author of a change
says it once, and nobody has to guess later.

Your pull request needs one when its diff touches:

- **the release manifest**, `bootc/overlay/usr/local/share/k4all-release.yaml`;
- **the host**: the OS image or the installer (`bootc/Containerfile`, the rest
  of `bootc/overlay/`, `bootc/systemd/`, `bootc/iso/`, the Anaconda addon).

The exact paths are in
[`bootc/upgrade/change-areas.yaml`](bootc/upgrade/change-areas.yaml). Any other
pull request needs no fragment.

Open the pull request first, then add `bootc/upgrade/changes/<number>.yaml`,
named after its number:

```yaml
class: node
preReboot: false
```

| `class` | Use it when |
|---|---|
| `cluster` | only the release manifest changes, and the change works on the OS image that nodes already run. It ships with the next cluster patch |
| `node` | the host changes, or the release manifest changes in a way that needs a host change. It ships with the next node patch, not with a cluster patch |
| `minor` | no node may skip the change, for example because it changes a contract that hops rely on ([ADR-0001](docs/adr/0001-minor-releases-are-mandatory-stops.md), [ADR-0012](docs/adr/0012-patches-are-cluster-or-node-patches.md)) |

`preReboot` is `true` when the change touches what the upgrade tool does before
the reboot: planning, the agent, and the steps from the preflight to the drain,
`k4all-backup.sh` included. The release after such a change accepts no older
release. Otherwise it is `false`.

A pull request that fits two classes takes the later one in the table. To get
the release manifest part out sooner, split the pull request.

A cluster patch ships the whole release manifest of `main`. So while a `node`
or `minor` change that touches the release manifest waits on `main`, no cluster
patch is cut: the next release is the node patch or the minor that ships it. A
`node` or `minor` change that touches only the host stops nothing.
`release-planner.py classify --track cluster` names the pull requests that the
cluster track waits for, and the weekly watch shows them. One more reason to
split a pull request that changes both.

The `change-fragment` check says what is missing or does not match the diff:
`class: cluster` with a host change, or `preReboot: true` without one. For now
it only warns.

If a pull request was merged without a fragment, or with a wrong one, add or
fix the file with its number in a new pull request.

Do not delete fragments. The release commit of a node patch or a minor release
deletes those of the changes it ships; a cluster patch keeps them, because the
next node patch still reads them.

## Coupled pins

Some versions are written in more than one place, or belong together: KubeVirt
and virtctl, a console and its Headlamp plugin image, TopoLVM's chart and its
image. [`bootc/upgrade/bump-policy.yaml`](bootc/upgrade/bump-policy.yaml) says
which. Move them in the same pull request.

The `coupled-pins` check fails when a version moved in one place only, and names
the places that did not move. It warns, and passes, when the diff cannot tell
whether the other part had to move, for example Cilium without cilium-cli:
check that there is nothing newer to take.

The cluster track's bot moves versions in the release manifest, never the
comments. So a comment quotes an exact version that its component pins only in
a history entry, which starts with `X.Y.Z (k4all vA.B.C):`, `X.Y.Z:` or
`k4all vA.B.C:` and stands at the end of its comment block; everywhere else it
names the line only ("1.19", "chart 12"). A test checks this for the pinned
versions; follow it also for the application version of a chart, which the
test cannot know.
