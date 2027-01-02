# The settings of an upgrade

The policy is `/etc/k4all-upgrade.yaml` on each node. What you leave out has its default, and so has everything when there
is no such file. An unknown `mode`, `autoAllow` or day stops every command until it is right. A mistake in the name of a
setting does not: the default counts then. `k4all-upgrade status` shows the mode and the window that count, and says in
its line `Updates:` what they mean.

| Setting | Default | What it does |
|---|---|---|
| `mode` | `manual` | `manual`: a person starts each release, with a [ClusterUpgrade](upgrade-several-nodes.md#with-a-clusterupgrade) or with `k4all-upgrade run`. `auto`: a timer looks every 15 minutes, and inside the window it runs what `autoAllow` permits. `managed`: as `manual`, and the k4all-operator goes on running while a hop brings a new Kubernetes |
| `autoAllow` | `patch` | what the timer may run. `patch`: hops to a patch, and cluster patches. `minor`: everything |
| `window` | `days: [Sat]`, `start: "02:30"`, `durationMinutes: 120` | when the timer may start a hop, in the node's own time. It may cross midnight. A hop that has started goes on after its end |
| `podStopMaxSeconds` | 300 | how long a pod may take to stop before the reboot. See [step 5 of a hop](upgrade-internals.md#what-a-hop-does) |
| `maxThinPoolPercent` | 90 | how full the thin pool under `/sysroot` or `/var` may be. 100 turns the check off |
| `minFreeSysrootGiB`, `minFreeVarGiB` | 3, 2 | the free space that a hop needs |
| `apiserverReadyTimeoutMinutes` | 5 | how long a control plane waits before a hop until the API server and all nodes are Ready, and from v2.8.5 after `kubeadm`, until its own API server is back |
| `drainTimeoutMinutes` | 15 | how long a node that drains itself waits for its pods |
| `postBootTimeoutMinutes` | 20 | how long a node may take to get healthy after the reboot, before it goes back |
| `componentsTimeoutMinutes` | 45 | how long the sync waits for the new k4all-operator, and then for the components. From v2.8.6 it waits longer for an operator that [tries its new version again](upgrade-stopped.md#k4all-operator--not-running) |
| `graphUrl`, `image` | the ones of k4all on GitHub | where the [upgrade graph](../GLOSSARY.md) and the images come from. For [your own copies](#clusters-without-internet) |

**A file with `window` or `autoAllow` and no `mode` means `mode: auto`**, because only the timer uses these two. Before
v2.8.6 `auto` was the default, for a node without the file too: see [How an upgrade
starts](upgrades.md#how-an-upgrade-starts).

For example, every release by itself, on Sunday night. Write the file on each node: with `auto` only on some, the nodes
of the cluster end up on different releases.

```yaml
mode: auto
autoAllow: minor
window:
  days: [Sun]
  start: "23:00"
  durationMinutes: 240
```

**In every mode a node follows a [ClusterUpgrade](upgrade-several-nodes.md#with-a-clusterupgrade).** So `mode: manual` does not stop a ClusterUpgrade.

**Do not unmask `bootc-fetch-apply-updates.timer`**, the updater of bootc itself. It would boot a new Kubernetes without
`kubeadm`. k4all masks it.

A value that is not a number, or is out of its range, stops every command until it is right.

## To hold a release back

- **No release by itself:** that is the default, `mode: manual`. A hop of the timer that waits when you write this mode is
  dropped. One that has started goes to its end.
- **Patches by themselves, and no minor:** `mode: auto`. `autoAllow: patch` is the default.
- **Not further than one release:** `sudo k4all-upgrade run --to <release>`, or that release as the target in Headlamp.
- **A pause in a ClusterUpgrade:** **Pause** in Headlamp, or `spec.paused: true`. The node in work ends its hop.
- **A release that turned out to be bad** is taken back or blocked for everybody: see [Saved plans](#saved-plans).

## Saved plans

The timer and `run` save their plan, because a hop of it can wait for the next window. Before each hop the tool looks at the
published upgrade graph again:

| The graph says | What the tool does |
|---|---|
| nothing new | it goes on |
| the next release is blocked, a new patch ends the stream, or a `minFrom` is higher | it makes the plan again, to the same target. The timer goes to the newest release when that target is gone. The log says `plan changed:` and why |
| from v2.8.3: the next release is not there, because it was [taken back](releasing.md#taking-a-release-back) | the same. It first reads the graph again after 2 minutes: for some minutes after a promotion GitHub can still give the graph from before it |
| nothing is left of a plan of the timer, or, from v2.8.3, the target of `run` was taken back | it drops the plan. The log says `plan dropped:` and why, and from v2.8.3 `status` has the line `Dropped:`. The timer plans again in its next window |
| the target of `run` is blocked, or no path reaches it | HOLD: a person chose that target |

**From v2.8.3 it looks once more when the image is downloaded**, and when a hop goes on after a HOLD in its drain. When the
release is blocked or gone, the tool gives the hop up: it removes the image, uncordons the node if it had cordoned it, lets
the k4all-operator run again, and makes or drops the plan as above. `run` ends with exit code 3. Two things can go wrong:

- The pause of the operator (the annotation `k4all.magesgate.com/upgrade-in-progress`) or the cordon cannot be taken away. Then
  the hop is on HOLD, and `clear-hold` and `resume` give it up again.
- The image cannot be removed. The log has a `WARNING:`, and the next hop stops in its preflight until you reboot the node.
  A downloaded image does not survive a reboot.

**After that the hop goes to its end.** With a new Kubernetes that is from the moment when the tool prepares `kubeadm`, else
from the drain.

**A node that cannot read the published graph goes on with its plan.** The graph in its image has no later release, so it
does not show that one was taken back. A node with a mirror of the images and no way to GitHub needs its upgrades too.

A release that is not Latest, such as a candidate, is not in the published graph. Set `graphUrl` to its own graph.

## A minor that was given up

A minor that turns out to be bad can leave the upgrade graph for good. Its number is not used again: v2.10.0
takes the place of v2.9.0. The first lines of the release v2.9.0 on GitHub then say so, and why.

- **Your cluster runs v2.8.** It goes from v2.8 to v2.10.0. If v2.9.0 was never the Latest release, v2.8 can
  still get an urgent patch before that. You need nothing for it, no newer image and no newer operator. If
  v2.9.0 was the Latest release for some time, there is no such patch: v2.10.0 is the next release for v2.8.
- **Your cluster runs v2.9.0.** It stays as it is, and gets no repair: neither the node's tool nor the
  k4all-operator does anything. When v2.10.0 is Latest, its nodes go there like the ones on v2.8. If v2.10.0
  has an older version of a component, the update stops on HOLD, and the message names the annotation that
  allows it ([No component goes back](upgrade-internals.md#the-components-what-a-sync-keeps-and-what-it-refuses)).

**When v2.10.0 has an older Kubernetes minor than v2.9.0** the text of the release v2.9.0 says it. That is
possible only when v2.9.0 was never Latest, so only for a cluster that somebody installed from v2.9.0 by
hand. A control plane never goes back a minor, and the way to every later release goes through v2.10.0. **So
that cluster has to be installed again.** From v2.8.3 the tool refuses the hop in its preflight: the hop is
on HOLD with this reason, and nothing was downloaded, drained or changed. In the mode `managed`, on a
cluster with several nodes, the k4all-operator has drained the first node by then, and that node stays
cordoned. The ClusterUpgrade is `Failed` with the reason, and no other node is touched.

The tool refuses one more hop, with the reason "this node cannot go to ...": a node whose image went back after its
control plane had got the newer Kubernetes. That cluster does not have to be installed again. The node needs
a release with the Kubernetes minor of its control plane, or a newer one.

## Clusters without internet

The nodes get the manifest of a cluster patch from the address in the upgrade graph. To serve it yourself:

1. Keep a copy of the upgrade graph, with your own addresses of the manifests in it. Leave each `manifestSha256` as it
   is: it ties your copy to the graph.
2. Serve the manifests over `https`. Plain `http` works only when `graphUrl` in `/etc/k4all-upgrade.yaml` is plain
   `http` too.
3. Set `graphUrl` to your graph in `/etc/k4all-upgrade.yaml` on each node, and, for a ClusterUpgrade, also in its
   `spec.graphUrl`.

This is only the manifest. The nodes need a way to the images of the components too.

Turn off the timer that removes old images too: see [Disk space](upgrade-internals.md#disk-space-and-old-images).

## A look at old images every day

The timer `k4all-image-prune` looks for [old images](upgrade-internals.md#disk-space-and-old-images) only after a hop. `--always` does not wait for a hop: it looks every day for ever, and removes an
image as soon as 3 looks in a row found it unused, while the filesystem is at
least 60 % used. It helps on a node where other things than hops leave images. It
costs pulls: on a node that is always above 60 %, for its data for example, every
image without a pod at noon goes after 3 days, again and again.

```bash
sudo systemctl edit k4all-image-prune.service
# [Service]
# ExecStart=
# ExecStart=/usr/local/bin/k4all-image-prune --always
```

`--days` and `--used-percent` change the 3 days and the 60 % there, with
`--always` or without it.
