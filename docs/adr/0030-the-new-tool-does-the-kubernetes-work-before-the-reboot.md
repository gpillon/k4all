# The tool of the release that a node enters does the work on Kubernetes, also before the reboot

> **Question to the maintainer** (this block goes with the answer). When the new tool has started its work and fails, the
> node stops in HOLD, also where its own, older tool could have gone on. A person can then choose the older one, with
> `k4all-upgrade resume --own-tool`. Advice: yes. The older tool takes over by itself only as long as nothing is changed.
> An automatic change of tools in the middle would run the fault that we want to get round on a cluster that is half way,
> and would hide that the new release has one.

[ADR-0004](0004-one-upgrade-tool-in-every-release.md) splits a hop at its reboot: up to there the tool of the release that
the node leaves, after it the one of the release that it enters. So a fault in the work before the reboot stays in every
hop that leaves a published release, and no new release helps. Most of that risk is in one step, the hooks for the
Kubernetes minor and `kubeadm upgrade`. This record moves that step, and only that one, to the new tool. The new image is
on the node by then.

- **Where it changes hands.** Inside the phase PRE_REBOOT. The old tool plans, checks, backs up, stages, pauses the
  k4all-operator, and finds that the hop changes Kubernetes. It notes `clusterChanged` in the state file, starts the new
  tool as a child, and waits. The new tool runs the hooks, loads the images of the control plane, runs `kubeadm upgrade
  apply` or `kubeadm upgrade node`, and waits for the API server of the node. Then the old tool goes on with the drain and
  the reboot. A hop that leaves Kubernetes as it is has no change of hands.
- **Where the new tool comes from.** From the ostree commit of the staged image, as `kubeadm` does, and only when that
  image is the one of the hop, compared by its digest. It is read again for each run and kept as
  `/var/lib/k4all/upgrade/bin/k4all-upgrade-<release>`. The image gets no power that it does not have anyway: minutes
  later the node boots it. The Python of the running tool reads the file, so nothing in `/var` has to be executable, and
  the process stays in the SELinux domain of the tool that started it.
- **How the old tool knows that the new one can.** It asks it: `k4all-upgrade capabilities` has to answer within a minute,
  with `kubernetes-work` in its list. That also shows that the new tool starts on this system, with this Python and this
  `/etc/k4all-upgrade.yaml`. No image of the hop, no tool in it, no answer, or a list without the word: the old tool says
  why in the log and does the work itself, as before. Nothing is changed at that point. A contract that changes gets
  another word, and a tool keeps the old word as long as a release that asks for it has a way to its own.
- **What the new tool may use.** It runs on the old system. That is the Python of the oldest release in the upgrade graph
  and its standard library, the commands of the old image with the options that they have there, and no file of
  `/usr/local/share` as if it were the one of the new release. The tool stays one file. A test runs the whole step with
  that oldest Python, as a process of its own.
- **The state file.** It stays the only place where the two meet, and ADR-0004 asks already that each reads what the other
  wrote. The old tool waits while the new one works, so there is one writer at a time. The new tool answers in
  `hop.kubernetesWork`: its release, and `done` or `failed` with the reason. The old tool takes over what the new one wrote
  into `hop`, after a look that it is the same hop. Phase, plan and HOLD stay its own.
- **One tool at a time.** The new tool takes no lock. It gets the open lock file of the old one, so the node stays locked
  as long as one of the two lives. When the old one is killed, `resume` waits for the new one and does not start a second
  `kubeadm` next to it.
- **Who did it** is in the log at both changes of hands, in `status` (`Kubernetes: 1.37.1, by the k4all-upgrade of
  v2.9.0`), in the history of the state file, and at the start of the reason of a HOLD. That reason is the
  `upgrade-message` of the Node, so the k4all-operator shows it without a change.

## When it stops in the middle

| What happens | What the node does |
|---|---|
| The new tool fails, also with an error of its own | HOLD in PRE_REBOOT, set by the old tool: the operator runs again, the annotation goes. As before |
| `clear-hold` and `resume` | the same step starts again with the new tool. The hooks look first whether there is something to do, and a `kubeadm upgrade apply` that ended well does not run twice |
| `clear-hold` and `resume --own-tool` | the old tool does the step, for the rest of this hop |
| `clear-hold --abandon` | the old tool forgets the hop. Kubernetes stays as far as it came, which the older kubelet supports |
| The node restarts | the staged image is gone. The old tool downloads it again, and the step starts again |
| The new tool is killed | the old one gets no answer: HOLD |
| Both are killed | `status` says `Stopped:`, and `resume` starts the step again |
| The node goes back after the reboot | as ADR-0004 says: the new tool decides it, the old one records the HOLD. The two new keys in `hop` change nothing for them |

## Considered options

- The drain and the reboot change hands too. Rejected. The old tool has to take back its cordon, its label and its image
  when a hop is given up, so both would have to know the same things about them. A drain that fails can be finished by
  hand, a `kubeadm` cannot.
- The new tool judges too whether there is work. Rejected: then it would run in every hop, also where nothing about
  Kubernetes changes.
- The old tool checks the result, such as the version of the API server. Rejected: a check like that was the fault of
  #535, and in the old tool nobody can repair it.
- A list of what the image can do, as a label or in the upgrade graph. Rejected: it says what was built, not whether the
  tool starts on this node.
- A result file of its own, or the result on the standard output. Rejected. The state file is there, is written whole, and
  both sides read it already. The output goes to the journal line by line, as the work takes minutes.
- A time limit for the new tool. Rejected: its steps have limits of their own, and a wrong one here could not be repaired.
- The new tool from a container of the new image, with its own Python. Rejected: the step works on the host's files,
  kubelet, CRI-O and ostree, and a container needs all of that from the old system anyway.

## Consequences

- It helps in hops that leave a release that has it. For older ones ADR-0004 holds as it was.
- **A release must not count on it.** The old tool may do the step itself, with its own hooks. So a hook that a new
  Kubernetes minor needs still ships in the release before it, and a change of the work before the reboot still sets
  `minFrom` ([ADR-0012](0012-patches-are-cluster-or-node-patches.md)). What changes hands is repairs.
- The change of hands itself is work before the reboot: a fault in it cannot be repaired from outside. It is small for
  that reason, a failure before the start leads to the old way, and `--own-tool` leads there afterwards.
- A fault of the new tool in this step can now stop a node that would have come through with the old one. The next release
  repairs it, for every node that is on its way.
- The name of the command, its argument, the word `kubernetes-work` and the keys in `hop` are a contract with published
  releases. A test holds them as they are, and runs each published tool that knows them against the one of the branch.
