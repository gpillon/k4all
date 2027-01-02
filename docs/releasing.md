# Releasing k4all

For who makes releases of k4all. Who runs a cluster reads [upgrades.md](upgrades.md). The words are in
[GLOSSARY.md](../GLOSSARY.md).

Releases make themselves, as far as the switches allow it. You look at one page, the
[status page](https://gpillon.github.io/k4all/releases/). When it is green, there is nothing to do.

| I want to | Read |
|---|---|
| know what happens this week | [A normal week](#a-normal-week) |
| answer something that waits for me | [What waits for you](#what-waits-for-you) |
| stop something | [How to stop it](#how-to-stop-it) |
| get a bad release away from the clusters | [Taking a release back](#taking-a-release-back) |
| ship an urgent fix while another release waits | [One candidate at a time](#one-candidate-at-a-time) |
| ship an urgent fix while v2.9.0 waits for its click | Approve v2.9.0 and ship the fix as v2.9.1, or [give v2.9.0 up](#giving-up-a-minor) and ship it as v2.8.4 |
| ship an urgent fix for v2.8 when v2.9.0 is bad | [Giving up a minor](#giving-up-a-minor) |
| go on after the build of a tag failed | [When the build of a tag failed](#when-the-build-of-a-tag-failed) |
| cut a release | [Cutting a cluster patch](#cutting-a-cluster-patch), [Cutting a node patch or a minor](#cutting-a-node-patch-or-a-minor), [the pull request of a node patch from the bot](#the-node-track-prepares-a-node-patch), [the one of a minor](#the-bot-prepares-a-minor) |
| make a release Latest | [Promoting a candidate](#promoting-a-candidate), [Approving a minor](#approving-a-minor) |
| say yes or no to a bigger update of a component | [Updates that need the maintainer](#updates-that-need-the-maintainer) |
| go on holiday | [When the maintainer is away](#when-the-maintainer-is-away) |

Run the commands in a checkout of the repository, so that `gh` knows which one it is. Times are UTC,
unless the text says something else.

## A normal week

| When | What happens by itself | Where you see it |
|---|---|---|
| Monday, from 06:17, in even ISO weeks | The cluster track moves the versions of the components that have a small update, in one pull request, and merges it. Then it cuts a cluster patch of what is on `main` | the pull requests of the release bot, the run of "Cluster track" |
| Monday, from 04:47, in January, April, July and October | The node track prepares the node patch of the quarter: one pull request, and the tests of its image in VMs. With `node-patch` the bot merges it some hours later and tags the merge; else a person does | the pull request from `bot/node-track`, the run of "Node track" |
| the second day of each month, from 05:17 | When Kubernetes or Fedora, as `main` pins them, reaches its end of life within four months, the bot prepares the next minor: one pull request and all its tests. A person merges it and tags the merge | the pull request from `bot/minor-release`, the run of "Minor release" |
| after the push of a tag | The build publishes the release as a candidate and tests the published files. The lab then tests them on several nodes | the run of the tag, the runs of "Lab" |
| several times a day | A candidate that still needs a lab test gets one | the run of "Lab test of the candidate" |
| Thursday, from 00:37 | The promotion: a patch that is a day old and has every check green becomes the Latest release | the release says "What was tested" |
| Friday 12:30 to Saturday 16:30 | Clusters with the default settings take it, from 02:30 to 04:30 on Saturday in the time of each node | `k4all-upgrade status` on a node |
| every day, from 15:47 | A minor that has every check green is shown to its reviewers | "Review deployments" on the run of "Approval" |
| every day, from 04:41 | Bigger updates of components get a pull request each, and your answers to them are written down | the pull requests of the release bot |
| Sunday, from 03:17 | The Latest release is installed and upgraded once more in VMs. Red means that something outside of k4all changed, or the test | the run of "VM test (weekly)" |
| Sunday, from 05:43 | The watch looks for new versions, security advisories, versions that get no more support, and jobs that did not run | the issue of the watch, when it is red |
| every day, from 03:00 | A build of `main`, with the unit tests. It publishes no release | the run of "Build K4All", and the status page when it is red |
| after most of the runs above, and twice a day | The history and the status page are written | the status page |

**"From" is the earliest time.** GitHub starts a job of the clock hours later as a rule, now and then only on the
next day, and from time to time not at all. That is no fault. So the promotion, the cluster track and the watch
have more than one time on their day. The first run that finds its work does it. A later one of the promotion or
the cluster track then has nothing to do, and the watch looks again. What you start by hand begins at once.

**Most jobs that did not run are found**: the watch looks at the cluster track, the node track and the promotion, the cluster track
looks at the watch, and the status page says after 26 hours that it is out of date. Nothing says it of the approval,
the lab test of a candidate, the history, the preparation of a minor (`minor-release.yaml`) and the
[GitHub Project](https://github.com/users/gpillon/projects/7) (`project.yaml`).
[GitHub's clock](release-automation.md#githubs-clock) says for each job what a run that is left out costs.

**Some of it has a switch**, a line in
[`bump-policy.yaml`](../bootc/upgrade/bump-policy.yaml). `report-only` means off: each run then says
what it would do, and does nothing.

| Switch | On | What it turns on |
|---|---|---|
| `autoMerge` | `bot-owned` | the merge of the pull request with the small updates: [CONTRIBUTING.md](../CONTRIBUTING.md#when-the-release-bot-merges-by-itself) |
| `autoCut` | `cluster-patch` | the cut of a cluster patch: [below](#the-cluster-track-cuts-a-cluster-patch) |
| `nodeTrack` | `pull-request`, `node-patch` | the pull request of a node patch, and with `node-patch` also its merge and the tag: [below](#the-node-track-prepares-a-node-patch) |
| `minorRelease` | `pull-request` | the pull request of a minor, its build and its lab tests, and never its merge, its tag or its promotion: [below](#the-bot-prepares-a-minor) |
| `criticalAdvisories` | `node-track` | the start of the node track for a critical security advisory: [below](#a-critical-advisory-starts-the-node-track) |
| `readyUpdates` | `pull-requests` | a pull request for each bigger update: [below](#updates-that-need-the-maintainer) |
| `updateAnswers` | `merge` | your answers "Later" and "No" are written by the bot |

A person cuts a minor: merges the pull request with the entry and the notes, and pushes the tag. For a node patch the
node track writes that pull request, and with `nodeTrack: node-patch` it does the rest too. With `minorRelease: pull-request`
the bot writes the one of a minor, and no more than that.

More about the parts:

| Page | It has |
|---|---|
| [release-automation.md](release-automation.md) | each workflow, what it may do, and what it needs on GitHub |
| [lab-tests.md](lab-tests.md) | what a release is tested on, and how to read a red lab test |
| [security-advisories.md](security-advisories.md) | what the watch does with an advisory. It turns red for a critical one, and for one that leads out of a virtual machine or a container and has a repair. Another one of the rating "high" in Kubernetes or in the kernel does not make it red: the status page shows it, next to the updates that the next system release brings. A red watch never holds a release that is on its way |
| [release-history.md](release-history.md) | what the history keeps |
| [status-page-ai-texts.md](status-page-ai-texts.md) | the short texts of an AI on the status page |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | change fragments, and what the release bot merges by itself |

### What waits for you

| It waits | You answer | Until then |
|---|---|---|
| A red run of the automation | in its open issue with the label `ready-for-human`. There is one issue at most for each part, and its next good run closes it | see the issue |
| A red build of `main`, on the status page | start the failed jobs again once. What is red again needs a fix | the build of a release runs the same tests, and can be red too |
| A candidate with a red test | with the next release: ["One candidate at a time"](#one-candidate-at-a-time) | nothing else is promoted |
| A minor of k4all | on the page of the run: ["Approving a minor"](#approving-a-minor) | **no patch is promoted either, also not an urgent one** |
| A patch of the stream before a given-up minor | look at the points in the issue of the promotion, then start it: ["Giving up a minor"](#giving-up-a-minor) | nothing else is promoted |
| The first patch after a release that was taken back | look whether it has the repair, then start it with the command in the issue of the promotion: ["Taking a release back"](#taking-a-release-back) | nothing else is promoted |
| The pull request with the small updates, when the bot does not merge it | with a merge, or with one of the stops below | its next run updates it |
| The pull request of a node patch, unless `nodeTrack` is `node-patch` | read the notes, wait for the build of its branch, merge it, and tag the merge: ["The node track prepares a node patch"](#the-node-track-prepares-a-node-patch) | the node patch does not ship. The cluster track waits too |
| A new minor or major version of a component | with a merge, "Later" or "No": ["Updates that need the maintainer"](#updates-that-need-the-maintainer) | it does not ship |

## How to stop it

**The promotion is the only step that clusters see.** A candidate, a pull request and a lab test change
nothing for anybody. So when you are not sure, stop the promotion first, and then take your time. It has four
times on a Thursday, so a run that you cancel is not the last one of that day. Turn the workflow off first, and then
look whether one runs or waits:

```bash
gh workflow disable promotion.yaml                 # no new run starts
gh workflow list --all | grep Promotion            # it worked: disabled_manually
gh run list --workflow promotion.yaml --limit 5    # does one run, or wait? See "A promotion that runs"
```

| To stop | Do this | It counts |
|---|---|---|
| **Every promotion** | `gh workflow disable promotion.yaml` | at once for new runs. **A run that goes on, or that waits for it, is not stopped.** A minor can still be approved |
| **One release** that waits for Thursday | `blocked: true` on its entry in `releases.yaml`, on `main`. Not for a minor | after the merge, so after the required checks. Its content is still on `main`: take it out, or the next release ships it. The cluster track is red until the entry names the next release. Then turn the promotion on again. `gh workflow run promotion.yaml -f version=vX.Y.Z` is only a dry run, and must say "is blocked: it is never promoted" |
| **A minor** | Do not approve it. Without that it never becomes Latest | always. But as long as it waits it holds every patch: ["Approving a minor"](#approving-a-minor) |
| **A promotion that runs** | First the row "Every promotion": on a Thursday the next run comes some hours later, and promotes what this one did not. Then `gh run list --workflow promotion.yaml --limit 5`, for a minor `--workflow approval.yaml`, and `gh run cancel <the number of the run>`. **First the one that is `pending`: it starts as soon as the other one ends.** Look [how far it came](#after-a-promotion-was-cancelled) | only before the change, and that comes about a minute after the start. Later a cancel stops only the look at the result |
| **One pull request** that the bot would merge | the label `hold`, or make it a draft, or ask for changes in a review | at once. The bot never takes that back. After two weeks the run of the cluster track is red |
| **The small updates of one component** | `byHand` for it in `bump-policy.yaml` | after the merge. The track is red as long as such an update waits for a person |
| **A bigger update of one component** | the answer "Later" or "No" | it never ships by itself, with or without the answer |
| **What a switch turns on** | `report-only` for that switch in `bump-policy.yaml` | after the merge. The bot reads the switch again before it writes |
| **The whole cluster track** | `gh workflow disable cluster-track.yaml`, and cancel its runs, the one that waits first | at once: ["Stop the track at once"](#stop-the-track-at-once) says what to do with what it left |
| **The whole node track** | `gh workflow disable node-track.yaml`, and cancel its runs, the one that waits first. What it left is one pull request at most, or a merge without a tag: the cluster track then waits, and says so | at once |
| **The lab tests** | `gh workflow disable lab-candidate.yaml`. Then cancel its run: it waits for the end of the test, and starts the next one. Then cancel the run of `lab.yaml`. In another order one more test can start. To keep the lab itself free, [pause it](lab-runner.md#keep-it-going) | at once for new tests |

`gh workflow enable <the same file>` turns a workflow on again. `gh workflow list --all` shows those that
are off.

While `promotion.yaml` is off:

- **nothing is lost.** A candidate keeps its results and waits. After "enable" the next run on a Thursday
  promotes it, or you do it on any day: `gh workflow run promotion.yaml -f version=vX.Y.Z -f dry_run=false`;
- **a start by hand does not work either.** GitHub refuses it: "Cannot trigger a 'workflow_dispatch' on a
  disabled workflow". For an urgent release turn it on, start it, and turn it off again;
- **the watch turns red** on a Sunday, because the promotion did not run. That is right.

The status page, the history and the watch change no release. There is no reason to stop them.

None of this reaches a cluster. A release that is Latest is on its way to the nodes, and only
["Taking a release back"](#taking-a-release-back) stops that.

### After a promotion was cancelled

The release changes with one command, so that is done or not done. Look:

```bash
V=vX.Y.Z      # the release that the promotion was for
gh api repos/gpillon/k4all/releases/latest --jq .tag_name
gh release view "$V" --repo gpillon/k4all --json isPrerelease,assets \
  --jq '"prerelease: \(.isPrerelease)", (.assets[].name | select(startswith("promotion")))'
```

| Latest is | The release has a file `promotion-TIME.json` | What that means |
|---|---|---|
| this release | yes | Clusters read its graph. [Take it back](#taking-a-release-back), or leave it |
| the one before | no | Nothing happened. **The next run promotes it, and on a Thursday that is some hours later.** For a minor the next run of "Approval" asks again. To keep it from that, block it, or leave `promotion.yaml` off |
| the one before | yes | It stopped between the record and the change. No cluster sees it. The schedule never promotes it, and is red each Thursday until a person decides, see below |

In the last case leave the record where it is, and choose:

- **promote it**, with all checks again: `gh workflow run promotion.yaml -f version=vX.Y.Z -f dry_run=false`;
- **or keep it away**: `blocked: true` on its entry on `main`. A minor is not blocked but
  [given up](#giving-up-a-minor). A blocked patch that has a record counts as one that was
  [taken back](#taking-a-release-back): a person makes the next release and promotes it.

Not tried on a real release. The three cases are from the order of the steps in `promote-release.sh` and from
the rules of the release planner.

## Taking a release back

A release is bad, and it is Latest already. **Step 1 is the one that counts: do it first, and think
afterwards.** The first cluster takes the release by itself on Friday at 12:30. The promotion of a Thursday comes
at least twelve hours before that, and mostly more than a day. No other run of that Thursday takes the release
again, because of its record: see step 2.

1. Make the release that was Latest before it Latest again. From then on nodes and operators read an upgrade
   graph that does not list the bad release. The first command shows it: the highest one below the bad
   release. Never take a release from outside of this list: one with the mark "Pre-release" can have failed
   its tests.

   ```bash
   gh release list --exclude-drafts --exclude-pre-releases --limit 5
   gh release edit <the release before> --latest
   ```

   It worked when this prints the release before, after a minute:

   ```bash
   gh api repos/gpillon/k4all/releases/latest --jq .tag_name
   ```

2. Look whether the bad one has the record of its promotion, a file `promotion.json` or
   `promotion-TIME.json`. Without it the next run on a Thursday can promote the release again, and that can be
   some hours later. When there is none,
   leave one:

   ```bash
   V=vX.Y.Z      # the bad release
   gh release view "$V" --json assets --jq '.assets[].name | select(startswith("promotion"))'
   echo '{"run": "by hand"}' > promotion.json && gh release upload "$V" promotion.json    # only when there is none
   ```

3. Mark the bad one as a prerelease. Not before step 1: GitHub would choose the next Latest itself. Without
   the mark, the kind e2e of every pull request starts from the bad release, also the one of the fix:

   ```bash
   V=vX.Y.Z      # the bad release
   gh release edit "$V" --prerelease
   gh release list --limit 5      # it worked: "Pre-release" for the bad one, "Latest" for the one before
   ```

4. Set `blocked: true` on its entry in `releases.yaml`, on `main`, without `takenOverBy` and `fixedBy`: those
   are only for a release that was never Latest. For a node patch or a minor the same pull request puts back
   the [change fragments](../CONTRIBUTING.md#change-fragments) that its release commit deleted. This does not
   wait for the fix. Until the block is on `main`, the promotion is red every Thursday and promotes nothing
   else.
5. Say it in the first lines of the release: that it was taken back, why, and what somebody who runs it
   should do.
6. Repair it on `main`, and cut the next release yourself:
   ["Cutting a cluster patch"](#cutting-a-cluster-patch) or
   ["Cutting a node patch or a minor"](#cutting-a-node-patch-or-a-minor). No component of it may be older
   than in the bad one, because clusters run that. Its upgrade graph brings the block to the nodes. The
   cluster track cuts nothing from step 1 until this release is Latest, because `main` can still have what
   was wrong. What a run of it left behind has that too: see
   ["Stop the track at once"](#stop-the-track-at-once).
7. Promote it yourself. The promotion of a Thursday does not take it, because no check can tell whether it
   has the repair: a release that was prepared before the block and tagged after it has only the block, and
   its tests are as green as the ones of the bad release were. So look at what it has. When its results are
   there, this is your yes:

   ```bash
   V=vX.Y.Z      # the release with the repair
   gh workflow run promotion.yaml -f version="$V" -f dry_run=false
   ```

   The issue of the promotion and the status page show the same command, and no red check passes with it. A
   minor has its click in the place of this. After this one release all goes by itself again, also when two
   were taken back one after the other.

**What cannot be undone:**

- a cluster that runs the bad release stays on it until the next one is Latest. No tool goes back;
- the number is used. The repair has the next one;
- never delete the release, its tag, its images or its record: a node that runs it may need its image again.

These steps were not tried as a whole on a real release. What a node does then is covered by the tests of the
upgrade tool.

**A minor**, such as v2.9.0, takes the same steps. But no node can go past a blocked minor, so the block is
only for the time until the next release, and that has to be the next minor, v2.10.0. Its pull request moves
the entry of v2.9.0, and the entries of its patches, to `givenUp`, with `wasLatest: true` and
`replacedBy: v2.10.0`: see ["Giving up a minor"](#giving-up-a-minor). Nodes on v2.8.z and on v2.9.0 both go
to v2.10.0. Some clusters can have v2.9.0 already, so nothing in v2.10.0 may be older than in v2.9.0: no
component of the release manifest, no Kubernetes, CRI-O or Fedora. For the same reason the stream before it
stays closed: until v2.10.0 no patch goes out, neither a v2.9.1 nor a v2.8.4.

### What a taken-back release does to a cluster

| A cluster | What happens |
|---|---|
| has not started | It does not take the release. It takes the next good one |
| runs the bad release | It stays on it. No tool goes back to an older release. It goes on to the release with the fix, like every other node |
| has some nodes on the bad release, and some on the one before | They stay like that until the next release. When the two differ in the patch version of Kubernetes, that is a mix which Kubernetes supports, also between control planes |
| has a node with a [saved plan](upgrade-settings.md#saved-plans) for it | From v2.8.3 the node drops the plan by itself, also when it has only downloaded the image. **A node on an older release still goes there.** Run `sudo k4all-upgrade clear-hold --abandon` on it before the hop starts |
| is in the middle of an upgrade with Headlamp or a ClusterUpgrade | No further node starts. The upgrade stops with the reason `NoPath`, and the nodes that are done stay on the bad release |

These nodes still go to the bad release, with every version of the tool:

- a node whose hop prepares or runs `kubeadm`, drains the node, or is past that;
- a node whose hop the k4all-operator asked for, once that hop has started;
- a node with a saved plan that cannot read the published graph;
- for some minutes, a node that still gets the graph from before step 1: not every address of GitHub gives
  the new Latest release at once.

So taking a release back is complete only when the fix is Latest. The clusters that have the bad release
wait for it.

### Blocking a cluster patch

Taking it back stops it at once, and the block keeps it away for good. A candidate, which no cluster takes
by itself, can be blocked too, to keep it from its promotion. The pull request of the next release then adds
to its entry which release follows it: see ["One candidate at a time"](#one-candidate-at-a-time).

Never delete the entry of a cluster patch that was Latest: the next release's build fails when a cluster
patch of the graph before is gone or changed.

The block reaches the nodes with the graph of the next Latest release, so it is as fast as that release. A
cluster that has not synced the blocked cluster patch never will; it takes the next one that is not blocked.
A cluster that already runs it stays on it. The fix ships as the next cluster patch, which needs no image
and no ISO.

A release that was already built when you set the block does not have it in its graph. If one waits for its
promotion, it stays a prerelease: let the next release take it over.

## Giving up a minor

A minor that failed, or that an urgent fix cannot wait for, can be given up. Its number is never used
again, there is no v2.9.1, and the next minor takes the place of v2.9.0: that is v2.10.0. What the stream
before it can do depends on one thing:

| v2.9.0 | The stream before it |
|---|---|
| was never Latest | is open again at once: v2.8.4 can go out |
| was Latest, even for an hour | stays closed, because some clusters can have v2.9.0. First [take it back](#taking-a-release-back). Then a higher version replaces it: the pull request of v2.10.0 moves it to `givenUp`, with `wasLatest: true` |

This needs no new node image and no new operator: the published tools and operators, from v2.2.4 on,
understand the upgrade graph with a given-up minor.
[ADR-0019](adr/0019-a-bad-minor-is-given-up-and-the-next-number-takes-its-place.md) has the reasons.
What it means for a cluster is in [upgrade-settings.md](upgrade-settings.md#a-minor-that-was-given-up).

**Before you start:**

- the Latest release needs the rules for a patch of an older stream, because such a patch is built with the
  code of its branch. The check `next-release` refuses a new minor, and its rehearsals, as long as that is
  not so. A minor that has a tag passed it;
- a minor of which nothing was published is not given up: its tag is deleted, see
  ["When the build of a tag failed"](#when-the-build-of-a-tag-failed);
- it cannot be undone. The entry in `givenUp` and the tag stay for good;
- it was not tried on a real release. Tests cover the rules.

### Give up a minor that was never Latest

Only a person gives a release up. The steps:

1. In a pull request on main, move its entry in `releases.yaml` from `releases` to
   `givenUp`, and the entries of its patches too:

   ```yaml
   givenUp:
     - version: v2.9.0
       date: 2027-01-08
       reason: Cilium 1.21 loses the routes of a node that restarts.
       wasLatest: false
   ```

   The published graph has this list, so the `reason` is a sentence for everybody. The file
   in `docs/release-notes/` stays.
   The pull request also puts back what the build of v2.9.0 took out of `main`: its change
   fragments, so that the notes of v2.10.0 have these changes, and in `acceptances.yaml` the
   CRD changes that it had accepted, with `release: v2.10.0`. The check `chart-pins` names the
   CRD changes that are missing.
2. When it is merged, say it in the text of the GitHub release of v2.9.0. This command puts a
   warning after the title, with the `reason`, what a cluster on v2.9.0 does, and what takes its
   place. Run it again when `replacedBy` names a release:

   ```bash
   V=vX.Y.Z      # the minor
   gh release view "$V" --repo gpillon/k4all --json body,isPrerelease \
       --jq 'select(.isPrerelease) | .body' \
     | python3 bootc/upgrade/release-planner.py release-text given-up --version "$V" > notes.md \
     && gh release edit "$V" --repo gpillon/k4all --notes-file notes.md
   ```

3. The next release says what became of the releases that v2.9.0 had taken over: their
   entries name v2.8.4 or v2.10.0, the one that comes first. The check `next-release` asks for it.

### An urgent patch of the stream before it

v2.8.4 brings an urgent fix while v2.10.0 is not there yet. main has the content of v2.9.0, so v2.8.4 comes from a branch:

1. Merge the fix into main. v2.10.0 has it from there.
2. Make a branch from the tag of the Latest release, v2.8.3, and pick the fix with
   `git cherry-pick -x`. After a conflict, git leaves out the line that names the commit of
   main: write it in the message, `(cherry picked from commit SHA)`, with the full SHA.

   When the Latest release is a cluster patch, its tag is on main, and its tree can have changes
   of the host that no image has shipped. v2.8.4 has an image of its own, so it ships them. Take
   each one with `class: minor` back on the branch: use `git revert` (a merge needs `-m 1`), or
   pick the commit of main that reverted it, if that one is not of `class: minor` itself. Keep the
   line `This reverts commit SHA`. The other ones may stay. What main reverted itself before the
   tag v2.8.3 needs nothing.
3. On the branch, move the entry of v2.9.0 to `givenUp` as on main, and add v2.8.4 to
   `releases`. It is a patch with an image of its own. It may sync its manifest.
4. Tag v2.8.4 on the branch. Then add the same entry to `releases.yaml` on main: the promotion
   reads it there. It is a candidate like every other one, with the same tests.
5. When all is green, a person looks at it and promotes it: see below.

The check `next-release` of a pull request into the branch, the first job of the build, and the
promotion ask the same questions. They are red when v2.8.4:

- does not contain the Latest release, or has another commit of main that the Latest release
  does not have: it would bring the content of v2.9.0 to the nodes;
- would ship a change of `class: minor` that the Latest release, a cluster patch, has in its tree,
  and no commit says that it was taken back;
- picks a change with `class: minor` from main, of the host or of the release manifest, such as a
  new major version of a component. The class is the one that the change fragment has on main, or
  the last one that it had there, also when the fragment came in a later pull request: it has the
  number of the pull request of the change. A title on main that ends with `(#450)` counts as the
  squash of #450. A pull request without its number in the title on main, for example after a
  rebase, has only the fragments that it brought itself;
- has a commit that names no source on main, and no such change that it takes back. A commit that
  changes only `docs/`, the change fragments, `releases.yaml` or `acceptances.yaml` needs none;
- pins a component newer than main does, because v2.10.0 would take it back;
- is a cluster patch. Only main builds one.

**A person promotes it, always.** No check knows why v2.9.0 was given up, or whether a revert took
back all of a change. So the promotion on Thursday never takes v2.8.4. When all is green, its run
is green too, and the issue of the promotion has the points to look at. The check `next-release`
shows them before that:

- each component that v2.8.4 moves, and whether v2.9.0 moved it too;
- each change that it picks from main, with its class, or "no class known". The point also says
  when the commit is only a part of a pull request of another class, and when it is not the same
  change as on main, or stands between other lines there;
- each commit that takes a change of v2.8.3 back, and whether it is the exact opposite;
- when v2.8.3 is a cluster patch, each change of `class: minor` of the host in its tree, also one
  that was taken back, with the files that are not as in the last image. The other changes of the
  host that no image has are one point together;
- each release that v2.8.4 takes over.

A point is not a fault. Look at the pull request of a change with no class known, and ask whether
it needs a minor. For a file that is not as in the last image, `git diff v2.8.2 v2.8.4 -- FILE`
shows what is left: a change of another class can have moved it too. When something is wrong, the
next patch has the repair, and v2.8.4 gets `fixedBy`. When all of it is right, this command is the
yes:

```bash
gh workflow run promotion.yaml -f version=vX.Y.Z -f dry_run=false      # here v2.8.4
```

It means that a person read the points, and that each node of the 2.8 stream gets v2.8.4. It makes
no red check green: the promotion asks all its questions again.

The stream is closed again when v2.10.0 has a tag. Until v2.10.0 is listed, no patch is cut from
main, because it would bring the content of v2.9.0 along.

**When v2.10.0 is bad too**, before it is Latest, it is given up with the same steps, and the
stream is open once more. The next patch, v2.8.5, starts at the tag of v2.8.4 when that is Latest.
The pull request that gives v2.10.0 up takes `replacedBy: v2.10.0` out of the entry of v2.9.0, and
v2.11.0 takes the place of both. Only when v2.9.0 was Latest, v2.10.0 stays in `releases` until the
pull request of v2.11.0 gives it up.

### The next minor

v2.10.0 has a `minFrom` in the stream before v2.9.0, and the entry of v2.9.0 gets
`replacedBy: v2.10.0` in the same pull request. When v2.9.0 was Latest, nothing in v2.10.0 may be older
than in v2.9.0. When it never was, v2.10.0 may have an older version of a component, which can be the
repair. Two things are different:

- **k4all-operator never goes back.** main keeps the one of v2.9.0 or a newer one;
- **an older Kubernetes minor** than the one of v2.9.0 has to be accepted by a person, with
  `kubernetesGoesBack: true` on the entry of v2.9.0. Only a minor that was never Latest can have
  that. A cluster that somebody installed from v2.9.0 has to be installed again then. The text of
  the release says it: the command above writes it.

## When the maintainer is away

**Clusters need nobody.** They keep the release that they have, and nothing in them depends on this
automation.

**Good patches go on by themselves**, with `autoMerge` and `autoCut` on. What is not green waits for a
person, and nothing is lost:

| What happens | What it stops |
|---|---|
| A candidate fails a test | every later release. A person writes which release follows it |
| No lab is on | the candidate, and with it every later one. It goes on when a lab is back |
| The pull request of a minor is open, the bot's too | every new patch: none is cut |
| A minor waits for its approval | every patch, also an urgent one. A request ends after 30 days, and the next daily run asks again |
| A release was taken back | every later one, until a person has made and promoted [the next one](#taking-a-release-back) |
| The pull request with the small updates has a red check | these updates |
| There is a new minor or major version of a component | only this update |
| A security advisory makes the watch red | nothing. A red watch never holds a release that is on its way. With `criticalAdvisories: node-track` it [starts the node track](#a-critical-advisory-starts-the-node-track), whose node patch can take a waiting cluster patch over |

**Nobody takes a bad release back.** The automation says that something is wrong. It never takes a release
back by itself.

Before you go:

- **Tag no minor.** Approve the one that waits, or give it up. A minor is the only thing that can hold a
  repair that is ready.
- Leave no pull request of a minor open, and set `minorRelease` to `report-only`: else the bot can open one, and no
  patch is cut while it is there.
- Look at the status page, and answer what is open.
- Look that a lab is on.
- When nobody is there who could take a release back, decide whether patches go on. If not:
  `gh workflow disable promotion.yaml`. Candidates then wait until you are back.
- Somebody who can act in your place needs write access to the repository: that is enough to stop a
  workflow, to block a release and to take one back. To approve a minor, that person has to be a reviewer of
  the environment `release-approval` too.

## How releases are cut

Every fix lands on main first, and releases are cut from main in version
order. A release therefore carries the fixes, the pinned component versions
and the operator migrations of every release before it, and no manifest sync
moves a component back to an older version. CI checks this on every path the
upgrade graph allows, target releases included. Once v2.(Y+1).0 ships, the
v2.Y stream is frozen. The only release it can still get is an [exit patch](#an-exit-patch).
While v2.(Y+1).0 is not Latest, there is one more way: a minor that was given up lets
[a patch of the older stream](#giving-up-a-minor) out.

The release commit adds the release's notes as
`docs/release-notes/<version>.md` (see the README there): the release job
publishes them as the end of the GitHub release body. The release commit of a
minor also puts the CRD changes accepted for it into those notes and removes
their entries: see "CRD changes in a minor" in
[CONTRIBUTING.md](../CONTRIBUTING.md).

A minor syncs the ReleaseManifest only when the sync is what makes it a
minor. The decision and the check are in
[ADR-0010](adr/0010-releases-come-from-main-in-version-order.md).

Which change ships in which class of release: the change fragments in
[CONTRIBUTING.md](../CONTRIBUTING.md#change-fragments). What a minor and a patch are for a cluster:
[upgrades.md](upgrades.md#versions-minor-and-patch).

## Cutting a node patch or a minor

With v2.8.2 as the example. The build of the tag never makes a release Latest: it
publishes a [candidate](#promoting-a-candidate), and tests its files.

1. On main, in one pull request: the entry in `releases` of `releases.yaml`, and
   `docs/release-notes/v2.8.2.md`. For a node patch
   [the node track](#the-node-track-prepares-a-node-patch) writes it, and for a minor
   [the bot](#the-bot-prepares-a-minor) does. When another candidate waits, the same pull
   request takes it over: see
   ["One candidate at a time"](#one-candidate-at-a-time). The pages in `docs/` say "from vX.Y.Z"
   for what comes with a release. Look whether that number is the one of this release:
   `git grep -n -i "from v2.8.2" docs`. Who writes the pull request by hand also does this:
   - `minFrom` of the entry. For a node patch it is the one of the node patch before, or that
     release itself when it changed the work before the reboot. After a minor it is the minor.
     For a minor it is the last node patch of the stream before;
   - the row of the release in the table of [upgrades.md](upgrades.md#versions-minor-and-patch);
   - the [change fragments](../CONTRIBUTING.md#change-fragments): delete
     `bootc/upgrade/changes/<number>.yaml` of each change that the release ships. The one of
     this pull request stays, and so does one of a pull request that is still open.
2. Tag the merge of that pull request, `v2.8.2`, and push the tag. On a commit of its branch
   the release [waits for a person](#promoting-a-candidate), also after the merge.
3. The first job of the build looks for another candidate. Then the build checks the
   pins and the graph, builds the image and the ISOs, and tests them on nodes in
   VMs: a fresh install, and the hops from the release before and from `minFrom`. A
   red test stops here, with nothing published:
   ["When the build of a tag failed"](#when-the-build-of-a-tag-failed) says how to go on.
4. The job `release` makes a draft with all the files, compares their sha256 with
   the ones of the build, and publishes it as a prerelease, not as Latest. The
   text of the release says that clusters do not take it yet. The summary of the
   run prints the commands of steps 6 and 7.
5. The same run then tests the published files, about 15 minutes. Each check
   downloads them from the release and compares their sha256:

   | Job | Check | What it takes |
   |---|---|---|
   | `published-kind-e2e` | `kind-e2e` | the release manifest of the tag, which the image has |
   | `published-vm-test` | `vm-test` | the published ISO and the published `upgrade-graph.json`: a fresh install and the hops |

   The job `check-results` leaves one result for each check, as the artifact
   `check-result-CHECK` of the run, also for a check that failed or did not run.
   A red check changes nothing on the release. If it was a flake, choose "Re-run
   failed jobs": the new result replaces the old one. A result with
   `refused download: ADDRESS (ANSWER)` says nothing about the release: the test
   stopped there. Re-run the failed jobs. The same is true when the job of the VM
   test says `the installer stood still`: what is known of that installer is in
   `evidence/install-stall` of the job's artifact. Any other red result needs a look. GitHub
   runs a job again for 30 days only, so a minor that waits longer keeps the
   results that it has.
6. The lab tests the published files, at the same time as step 5
   ([the hop scenario](lab-tests.md#the-hop-scenario)). `lab-candidate.yaml` starts
   that run by itself when the build has ended, and keeps trying while no lab is on
   ([the lab test of a candidate](lab-tests.md#the-lab-test-of-a-candidate)). To
   start it at once, use these inputs and no other ones:

   ```bash
   V=vX.Y.Z
   gh workflow run lab.yaml --repo gpillon/k4all --ref main \
     -f scenario=hop -f size=lab-3node -f workloads=ceph-vm -f start=both \
     -f version="$V"
   ```

   [The restore test](lab-tests.md#the-restore-test) starts by itself at the same moment, for a release from
   v2.8.5 on: `restore-test.yaml`.
7. When the lab run, the restore test and the whole run of the tag are green, the promotion makes it
   Latest on Thursday. A minor waits for a click: see
   ["Approving a minor"](#approving-a-minor). A release that changes something about Cilium gets
   [a second lab run](lab-tests.md#a-release-that-moves-cilium-is-tested-twice) by itself, with
   `-f cni=cilium`, and needs both. A minor needs [three](lab-tests.md#what-a-minor-needs). The summary of the run has the commands ready to copy.

**When a test of the published files or the lab is red**, and it is no flake, never
make v2.8.2 Latest. Say on its release that it failed, and ship the fix as v2.8.3,
which blocks it (["One candidate at a time"](#one-candidate-at-a-time) has both). A minor is
never blocked: [give it up](#giving-up-a-minor).

"Re-run all jobs" for a published release does not build its image again, because
nodes follow the tag and the graph has the digest. It only tests the published
files again. No re-run uploads a file to a published release. "Re-run" of the single
job `build-image` or `push-manifest` stops before it pushes: the image of a release
that is out never changes.

A cluster patch on v2.8.2 can be cut only after v2.8.2 is promoted.

## The node track prepares a node patch

A node patch brings a new OS image: Fedora's updates, the newest patch of Kubernetes and of CRI-O, and what people
changed on the nodes since the last image. Once in a quarter the node track (`.github/workflows/node-track.yaml`)
prepares one in a pull request.

**The switch** is `nodeTrack` in `bootc/upgrade/bump-policy.yaml`. A run reads it on `main` again right before it merges
and before it tags.

| Value | What the bot does |
|---|---|
| `report-only` | each run only shows the version, the entry and the notes in its summary |
| `pull-request` | it opens the pull request, and starts the build of its image. **A person merges it and tags the merge** |
| `node-patch` | it also merges the pull request, when the required checks and that build are green, and tags the merge: [below](#the-bot-merges-and-tags-a-node-patch) |

A dry run does as with `report-only`, and a start by hand is one:

```bash
gh workflow run node-track.yaml --repo gpillon/k4all                      # a dry run
gh workflow run node-track.yaml --repo gpillon/k4all -f dry_run=false     # on any day, for real
```

It runs on the Mondays of January, April, July and October. The first one does the work. The later ones go on when
something was in the way, and write the open pull request new, from `main` as it is then. By itself it makes one node
patch in a quarter, because each one restarts every node. A person can
[ask for one more](#one-more-node-patch-in-a-quarter).

What the pull request, from `bot/node-track`, changes:

| It changes | How |
|---|---|
| `bootc/Containerfile` | Kubernetes and Helm to the newest patch of the same line that is seven days old |
| the entry in `releases` | `minFrom` is the one of the node patch before, or that release itself when it changed the work before the reboot (the detector or a fragment says it). After a minor it is the minor. `syncManifest` is `true`, unless every release that a node can come from has the same release manifest |
| `docs/release-notes/<version>.md` | what the nodes and the cluster get, with every pull request since the last image by the class of its fragment, and Fedora's packages, old and new |
| the shared row of the automatic patches in [upgrades.md](upgrades.md#versions-minor-and-patch) | the version |
| the [change fragments](../CONTRIBUTING.md#change-fragments) | those that this release ships go. One of an open pull request stays, and so does one that no merged pull request explains: the text of the pull request names it |

Fedora's packages, the kernel, the patch of CRI-O and the base image have no line in the repository: each build takes
the newest ones. The list in the notes compares the image of the last release with the newest one of `main`, so the
build of the tag can have a newer package still.

**What it never changes**: the minor of Kubernetes or of CRI-O, and the major of Fedora: these make a minor release.
Nor yq, which needs a new sha256 in the workflows too, nor a pin of the release manifest, which the cluster track moves.

**What you do with it**, with `pull-request`:

1. Read the notes. You may change the text on the branch: with a commit of a person on it, the bot does not write it
   again, and its next run is red with that reason.
2. Wait for the build of the branch. The track starts it, as [a rehearsal](#rehearsing-a-release): it builds the image
   and the ISOs, and tests a fresh install and the hops in VMs. Its jobs are among the checks of the pull request.
3. Look at what came to `main` after the bot wrote it. The tag ships that too, and with a change of the nodes or of
   the release manifest the notes are not complete, and `syncManifest` can be wrong. Then start the track again, with
   `dry_run=false`, and go back to step 1.
4. Merge it, and go on with step 2 of ["Cutting a node patch or a minor"](#cutting-a-node-patch-or-a-minor).

**When it opens none.** The summary of the run has the reason, and the status page shows the run:

| Reason | What then |
|---|---|
| The quarter has a new OS image already, a minor too | nothing to do until the next quarter. An open pull request of the bot that is older than that image is closed. This does not count for [a critical advisory](#a-critical-advisory-starts-the-node-track), nor when a person [asks for one more](#one-more-node-patch-in-a-quarter) |
| A release is on its way: a candidate, a rehearsal, a draft, an entry without a tag, a release pull request, or a branch `release/…` | it waits: [one candidate at a time](#one-candidate-at-a-time) |
| The newest build of `main` that passed or failed is one that failed | it waits for a green one |
| A version that would move is held in `holds.yaml` | it waits for the end of the hold, or for a newer patch. The pull request and the summary have only the `public` sentence of a hold, never its reason |
| `main` has a change of class `minor` | it waits: [the bot prepares the minor](#the-bot-prepares-a-minor) or a person does, and a person releases it |
| A fact cannot be read, a change of a person has no fragment, `main` has another minor of Kubernetes, or another major of Fedora | **red**. What it cannot read never counts as "nothing new" |
| It still waits on the last Monday of the month | **red**, because no later run of the quarter comes by itself. Start it by hand when the way is free |

A pull request with the label `hold`, a draft, and one with "changes requested" stay as they are. A red run opens the
one issue of the track. The watch is red when the track did not run in its quarter.

### One more node patch in a quarter

When something should not wait for the next quarter, for example a feature that is ready, ask for one more node patch
with `one_more`. The form on GitHub has it as "One more node patch, also when this quarter has a new OS image already":

```bash
gh workflow run node-track.yaml --repo gpillon/k4all -f one_more=true                      # a dry run
gh workflow run node-track.yaml --repo gpillon/k4all -f dry_run=false -f one_more=true     # for real
```

In the list of runs its name is `Node track, one more node patch`. Only the rule of one new OS image in a quarter does
not count for it. All the rest does: the switch, what can be in the way, the checks, the lab test and the promotion. It
takes over no release that waits.

When something is in the way, it prepares nothing, and no later run knows that you asked. Start it again with the same
command when the way is free.

Once its pull request is open, it is like any other one, and no run needs `one_more` for it again:

| What | Then |
|---|---|
| A later run, by the clock or by hand | it writes the pull request new, from `main` as it is then. With `node-patch` it also merges it and tags the merge |
| The next quarter begins, and the pull request is still open | the first run of that quarter writes it new. It is then the node patch of that quarter |
| Another release with a new OS image is tagged first | the next run closes it |
| You close it | no later run opens it again in this quarter |

The release counts for the quarter in which it is tagged. When that is a new quarter, the clock makes no other one
in it.

### The bot merges and tags a node patch

With `nodeTrack: node-patch` one run does all of it, in this order:

1. `plan` and `pull request`: the pull request, as above.
2. `candidate`: the build of its branch.
3. `node-owned` waits for the required checks, and for that build. It makes the files again from `main` as it is then:
   the version, `minFrom`, `syncManifest`, the notes, and the fragments that go. The bot may merge only when the merge
   gives `main` exactly these. The build has to be green with a fresh install and a hop in a VM, and the merge commit has
   its link.
4. `cut` asks all of it again and merges. Then it looks at `main` right before that merge, makes the files once more,
   and tags the merge. It is the only job of the four that can merge and tag, and it does not believe the others. The
   cluster track's `cut` never runs at the same time.

The tag starts what every node patch gets: the build publishes it as a prerelease and tests the published files,
the lab always tests it, from the release before it and from `minFrom`, and
[the promotion](#promoting-a-candidate) makes it Latest. Without a green lab test of that release it never does.

The notes have two parts that `cut` does not make again: the ones about the versions and the images of the cluster's
components, which have to be the ones that `node-owned` made; and Fedora's packages, which only have to be a list of
names and versions without a link, because `main` can have a newer image by then.

**What it does when something comes in between:**

| What | Then |
|---|---|
| A change that ships comes to `main` before the merge | red, and nothing is merged. The next run writes the pull request new |
| The same in the seconds before the merge | red, and no tag: the issue says how to go on by hand |
| A change comes to `main` after the merge | the tag is on the merge, so the change is for the next release |
| A release of a person or of the cluster track is on its way, also one with the same number | it waits. After the merge that is red |
| The label `hold`, a draft, "changes requested", or another value of the switch | nothing is merged |
| The run ends between the merge and the tag, or a person merges the pull request | red. The next run finds the entry, and only tags that merge. Start it with `-f dry_run=false` |
| Somebody starts an old run again | it merges and tags nothing |

An entry or notes that a person changed on `main` are not the bot's any more: tag that release by hand.

### A critical advisory starts the node track

The watch looks every Sunday for [security advisories](security-advisories.md) about the Latest release. With
`criticalAdvisories: node-track` in `bootc/upgrade/bump-policy.yaml` it starts the node track at once for the ones that

- make the watch red, by its own rule, and have no [acknowledgement](security-advisories.md#acknowledgements);
- are about the system image: the kernel, crun, runc, CRI-O or Kubernetes. A component of the cluster is not in it;
- a node patch repairs: the newest image of `main` is not affected any more. For Kubernetes the patch that the track may
  take counts too, and that one has to be seven days old, as always. Until then the advisory waits, and the next watch
  looks again.

With `report-only` the job `node patch` of the watch says which run it would start, and the command for it. That run does
what `nodeTrack` says, with the same checks, the same lab test and the same promotion on a Thursday. With
`nodeTrack: report-only` nothing is started.

**Once for each advisory.** The name of the run, `Node track for CVE-…`, is what the watch looks for before it starts
one. So a start that failed is tried again by the next watch, and a run that ended red is not: its issue asks for a person.

| You want | Then |
|---|---|
| to see for what the track was started | `gh run list --repo gpillon/k4all --workflow node-track.yaml`, or the summary of the watch |
| to take a start back, so that the next watch may start it again | cancel that run, or delete it when it has ended |
| no start for an advisory at all | [acknowledge it](security-advisories.md#acknowledgements) |
| to start it by hand | the command below |

```bash
gh workflow run node-track.yaml --repo gpillon/k4all -f dry_run=false -f advisories="CVE-2026-1234, CVE-2026-5678"
```

**When the track cannot take it**, nothing is started and the advisory stays for the next watch: a run of the node track
that works or waits, its open pull request, or a release with a new system image on its way.

**What such a run does differently:**

- it makes a node patch also when the quarter has a new OS image already. For the quarter this one counts too;
- it [takes over](#one-candidate-at-a-time) a cluster patch that waits for its promotion. The pull request blocks that
  one with `takenOverBy`, says so, and the new release syncs its manifest. Its tests are the ones of a node patch, and
  the lab's second one with Cilium when the cluster patch moved that;
- what else is in the way is red at once, because no later run comes by itself. The reason has the command to start it
  again. That goes for a cluster patch that waits for more than 8 days: first say whether it failed.

## The bot prepares a minor

A minor is a mandatory stop, so a person decides about it. The bot does the work before that: `minor-release.yaml`
opens the pull request of the next minor and starts all its tests. **It never merges, tags or publishes one**, and no
switch gives that to it.

**The switch** is `minorRelease` in `bootc/upgrade/bump-policy.yaml`.

| Value | What the bot does |
|---|---|
| `report-only` | each run only shows the version, the entry and the notes in its summary |
| `pull-request` | it opens the pull request, starts the build of its image, and after a green build the lab |

A start by hand is a dry run, unless you turn that off:

```bash
gh workflow run minor-release.yaml --repo gpillon/k4all                      # a dry run
gh workflow run minor-release.yaml --repo gpillon/k4all -f dry_run=false     # for real, on any day
```

By itself it runs on the second day of each month, and does something only when Kubernetes or Fedora, as `main` pins
them, reach their end of life within four months. That is when the watch is red for the same reason. It then opens a pull
request, and never writes an open one new, because each new one starts a build and three lab runs. Nor does it open another
one after you closed it, as long as the branch `bot/minor-release` is there. A start by hand does both.

What the pull request, from `bot/minor-release`, changes:

| It changes | How |
|---|---|
| `bootc/Containerfile` and `kubernetes.repo` | the next minor of Kubernetes with CRI-O, **or** the next major of Fedora: the one whose pinned line ends first. Never both, and never two minors of Kubernetes ([ADR-0001](adr/0001-minor-releases-are-mandatory-stops.md)). The new version is seven days old |
| the entry in `releases` | `kind: minor`, and `minFrom` and `syncManifest` as for a node patch. It has no `automatic` |
| `docs/release-notes/<version>.md` | what the nodes and the cluster get, and that the stream before gets no more automatic patches. The short notes of the entry, which the page Upgrades of Headlamp shows, and the table in [upgrades.md](upgrades.md#versions-minor-and-patch) say that too |
| `acceptances.yaml` | [the CRD changes accepted for this minor](../CONTRIBUTING.md#crd-changes-in-a-minor) go from there into the notes |
| the [change fragments](../CONTRIBUTING.md#change-fragments) | those that this release ships go |

**What it did not make** is a list in the pull request: the other one of the two moves, each update of a component outside
its line that nobody decided about, what could not be read, and the pins in workflows, which the bot may not
change. A decision about an update is its own merged pull request. What is on `main` is in the release.

**What you do:**

1. Read the notes and that list. Correct the text on the branch: with a commit of a person on it, the bot does not write it
   again.
2. Wait for the checks, the build and the lab. All are among the checks of the last commit. The lab makes a hop with Calico,
   one with Cilium, and [one on three control planes](lab-tests.md#what-a-minor-needs). To start one again, use the branch:
   `gh workflow run build.yaml --ref bot/minor-release -f version=v2.9.0 -f build_iso=true`, and for the lab `lab.yaml` with
   `--ref bot/minor-release` and the inputs in the summary of the job `lab`.
3. Merge it, tag the merge, and go on with step 2 of ["Cutting a node patch or a minor"](#cutting-a-node-patch-or-a-minor).
   The lab then tests the published files, and [the promotion waits for your yes](#approving-a-minor).

The lab runs of the pull request do not count for the promotion. A minor becomes Latest only after
[three green lab tests](lab-tests.md#what-a-minor-needs) of its published files, also when you start `promotion.yaml` by hand.

While the pull request is open, no cluster patch and no node patch is cut, as with
[any release pull request](#one-candidate-at-a-time), and after eight days the tracks are red for that. Close it when the
minor has to wait, and leave its branch: then only a start by hand opens the next one. It is not opened when a release is on its way or `main` is red: the summary says "Waits", with the
reason. It is **red** when a fact cannot be read, a change of a person has no fragment, `main` moves more than one of the
two at once, or a minor was given up and [the next one](#the-next-minor) has to take its place: a person prepares that one.

## Cutting a cluster patch

This is how a person cuts one. The release automation can do steps 1 and 2 by itself:
see ["The cluster track cuts a cluster patch"](#the-cluster-track-cuts-a-cluster-patch).

A cluster patch has no OS image and no ISO. `releases.yaml` decides what a
build does: a version listed in `clusterPatches` is a cluster patch, and its
build makes no image. The shape of the tag decides nothing. A version in both
lists stops the build.

The release of a cluster patch has three assets:

- `k4all-release.yaml`, the release manifest of the tag, stamped with the
  version. The upgrade graph pins it by its sha256;
- `upgrade-graph.json`, with the new entry of `clusterPatches`;
- `k4all-bridge.sh`, as in every release.

The steps, with v2.8.1 on the image release v2.8.0 as the example:

1. On main, in one pull request: add the entry to `clusterPatches` in
   `releases.yaml` (`version: v2.8.1`, `imageRelease: v2.8.0`, `notes`), and
   add `docs/release-notes/v2.8.1.md`. The release manifest of main at the
   tag is what ships, all of it. When another candidate waits, the same pull
   request takes it over: see
   ["One candidate at a time"](#one-candidate-at-a-time). When a page in `docs/` says "from v2.8.1"
   for a change of the node's tool, that comes with the next node patch: change the number there.
2. Tag the merge of that pull request, `v2.8.1`, and push the tag. On a commit of its branch
   the release [waits for a person](#promoting-a-candidate), also after the merge.
3. The build (`.github/workflows/build.yaml`, section 5) looks for another
   candidate first. Then it checks the cut, and each check stops it with a message:
   - the tag is on main;
   - the version is not in `releases` too, and its entry is not blocked;
   - the image release is in `releases`, is not blocked, and is a published
     GitHub release;
   - no change of the release manifest whose fragment says `class: node` or
     `class: minor` waits on main. The release planner answers this
     (`release-planner.py classify --track cluster`). When one waits, the
     next release must be a node patch or the minor. When the planner is
     red or a fact is missing, repair that and re-run the job;
   - every older cluster patch of the graph before (the Latest release's)
     is still in the new graph, with the same `imageRelease`, `manifest` and
     `manifestSha256`.
4. The VM test `vm-sync / sync from v2.8.0` installs v2.8.0 from its ISO,
   gives the node the new graph and syncs. It passes when the node did not
   reboot, the cluster's ReleaseManifest says `v2.8.1`, the components are at
   the versions of the new manifest, and `k4all-upgrade status` says the
   cluster runs v2.8.1.
5. The job `release-cluster-patch` then makes a draft with the three assets
   and publishes it, marked as a prerelease and not as Latest. No cluster takes
   v2.8.1 by itself yet, and none finds it by its name (`--to v2.8.1`,
   `spec.targetRelease`): clusters read the graph of the Latest release, and that
   graph does not list it. The text of the release says so. The summary of the
   run prints the commands of the next two steps.

   The same run then tests the published files, about 12 minutes. Each check
   downloads them from the release and compares their sha256:

   | Job | Check | What it takes |
   |---|---|---|
   | `published-kind-e2e` | `kind-e2e` | the published `k4all-release.yaml` |
   | `published-vm-sync` | `vm-sync` | the published graph and manifest, which the node reads at their URLs |

   The results, a red check and a re-run are as in step 5 of the section before.
6. The lab tests the published files. `lab-candidate.yaml` starts that run by
   itself when the build has ended, and keeps trying while no lab is on
   ([the lab test of a candidate](lab-tests.md#the-lab-test-of-a-candidate)).
   To start it at once, use these inputs and no other ones: the promotion counts
   no other run. Leave its input `graph` empty: the lab then takes the graph of
   this release, and the manifest that the graph names
   ([the sync scenario](lab-tests.md#the-sync-scenario)):

   ```bash
   V=vX.Y.Z
   gh workflow run lab.yaml --repo gpillon/k4all --ref main \
     -f scenario=sync -f size=lab-3node -f workloads=ceph-vm -f via=operator \
     -f version="$V"
   ```

7. When the lab run and the whole run of the tag are green, `promotion.yaml` makes
   the release Latest on Thursday. A minor waits for a click:
   ["Approving a minor"](#approving-a-minor). A release
   that changes something about Cilium, also with a new k4all-operator or image only, gets
   [a second lab run](lab-tests.md#a-release-that-moves-cilium-is-tested-twice) by
   itself, with `-f cni=cilium`, and needs both. The
   next command says what it would do, and changes nothing. With `-f dry_run=false`
   it promotes the release now, with the same checks: for a minor, or for one
   that cannot wait.

   ```bash
   V=vX.Y.Z
   gh workflow run promotion.yaml --repo gpillon/k4all -f version="$V"
   ```

   Open the run at
   https://github.com/gpillon/k4all/actions/workflows/promotion.yaml and read
   the lines of its summary, not its colour. Every red line comes first: do what it
   says. "is waiting for a lab" means that the lab run did not end, or does not
   count, and says why.

   **First look at the clock.** Do not promote a release now, that way or by hand,
   while clusters sync by themselves, or in the hours before: people need time to
   read the notes first. By default that is on Saturday, 02:30 to 04:30 in the
   local time of each node, and nodes installed from the ISOs of k4all have UTC. Around the
   world that is from Friday 12:30 UTC to Saturday 16:30 UTC: on a Saturday it is
   safe for all only after that.

   **By hand, only when that workflow cannot do it.** Look at the dry run all the
   same: it finds what the steps below do not look for, a bad release that was
   blocked after v2.8.1 was built.

   The steps, in this order, in a checkout of main:
   1. Look at `releases.yaml` on main: if that blocks v2.8.1, stop: a newer release
      takes it over. Then check that it is still the highest tag. This must print
      `true`:

      ```bash
      V=vX.Y.Z
      git ls-remote --tags --refs https://github.com/gpillon/k4all \
        | python3 bootc/upgrade/release-checks.py latest "$V"
      ```

      `false` means that a higher tag exists. If its release is published, stop:
      v2.8.1 is never made Latest. If it has none, go on: its build does not go on
      while v2.8.1 waits. Re-run its failed jobs after step 5.

   2. Check that the lab used the graph of this release. The lab run keeps it
      as its artifact `lab-graph`. Both commands must print the same sha256:

      ```bash
      V=vX.Y.Z
      gh run download LAB_RUN_ID --repo gpillon/k4all --name lab-graph --dir lab-graph \
        && sha256sum lab-graph/upgrade-graph.json
      gh release view "$V" --repo gpillon/k4all --json assets \
        --jq '.assets[] | select(.name == "upgrade-graph.json").digest'
      ```

      The graph has the sha256 of `k4all-release.yaml`, and the lab checks it.
      The lab does not use `k4all-bridge.sh`. The summary of the release's run
      has the sha256 of all three.
   3. Leave the record of the promotion on the release. With it, a release that
      somebody takes back later is never promoted again by the schedule
      ("Promoting a candidate"). Only the name of the file counts:

      ```bash
      V=vX.Y.Z
      echo '{"run": "by hand"}' > promotion.json \
        && gh release upload "$V" promotion.json --repo gpillon/k4all
      ```

      If GitHub says that the file exists, go on. After any other error stop:
      without the record, do not go on.

   4. Take the prerelease mark off and make it Latest, in one command. Not in
      the hours above. The first line takes the notice "In test" out of the text
      of the release. It needs PyYAML; when it fails, nothing changes.

      ```bash
      V=vX.Y.Z
      gh release view "$V" --repo gpillon/k4all --json body --jq .body \
        | python3 bootc/upgrade/release-planner.py release-text promoted > notes.md \
        && gh release edit "$V" --repo gpillon/k4all --prerelease=false --latest \
          --notes-file notes.md
      ```

   5. Check that it worked, after a minute. This must print `v2.8.1` and the
      sha256 of the graph. If not, run the command before it again: a release
      without the mark that is not Latest reaches no cluster, but the kind e2e
      of every pull request starts from it.

      ```bash
      gh api repos/gpillon/k4all/releases/latest --jq .tag_name
      curl -fsSL https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json \
        | sha256sum
      ```

   To take it back: ["Taking a release back"](#taking-a-release-back).

**When the lab run is red**, never make v2.8.1 Latest. The same holds for a test of
the published files that is red and is no flake. Say on its release that it failed.
Ship the fix as v2.8.2, added after it as in step 1, and block v2.8.1 in the same
pull request, with `fixedBy: v2.8.2`. Both are in
["One candidate at a time"](#one-candidate-at-a-time). The
block alone can go to main before the fix is ready: `blocked: true`, and the
other line when the number of the fix is known. The `notes` of v2.8.2 name the
operator that main pins (`k4all-operator v0.8.2`): the check `next-release` and the
build of the tag ask that of each new release. `main` never pins an operator that is
older than the one that the newest release names. Only while that release is blocked,
and nothing has followed it, the pin may be the one that the blocked release names.

Only the run that the push of the tag starts publishes the release. A
dispatch of the workflow with the version of a cluster patch stops in the
first step of `release-cluster-patch`, before anything is created, and the
step that publishes asks GitHub for the tag (`--tag` with `--verify-tag`).

A published `k4all-release.yaml` is never uploaded again, by the job or by
hand: its sha256 is in the graph, and in the graph of every later release. A
rerun of the job for a published release changes nothing on it. It does not
make it Latest, and after step 7 it leaves it Latest and does not mark it as a
prerelease again.

`release-cluster-patch` publishes the graph that `cluster-patch` built and
that the VM test synced. "Re-run failed jobs" keeps that graph, for as long
as the run has its artifact (14 days). So the job first checks that the
graph is still the one to publish: the graph of the Latest release is the
one it was built on, and each digest and each manifest sha256 still matches.
When another release went out in between, the job stops and says so. Then
choose "Re-run all jobs": the graph is built again and the VM test syncs it.

## The cluster track cuts a cluster patch

Every two weeks, on a Monday, the cluster track (`.github/workflows/cluster-track.yaml`)
moves the pins that have an in-line update. After that it cuts a cluster patch of all
that `main` has then: its own updates, and the merged pull requests of people. The
decision is in [ADR-0020](adr/0020-ci-cuts-patch-releases-when-every-gate-is-green.md).

**The switch** is `autoCut` in `bootc/upgrade/bump-policy.yaml`. With `cluster-patch` the track cuts.
With `report-only` it changes nothing: each run says which release it would cut, and its summary
shows the entry and the notes. The maintainer turns it on.

What happens, in one run:

1. The release planner looks at `main`. Is there a change that a cluster patch ships?
   Is something in the way? If all is well, it writes three files:
   - the entry in `clusterPatches` of `releases.yaml`, with `automatic: true`;
   - the notes, `docs/release-notes/<version>.md`;
   - the shared row of the automatic patches in the table of [upgrades.md](upgrades.md#versions-minor-and-patch).
2. The release bot opens a **release pull request** with these three files, from the
   branch `bot/release`. `main` takes no change in another way, also not from the bot.
3. When the required checks are green, the planner makes the files again, from `main` as it
   is then. The bot merges the pull request only when the merge gives `main` the same three
   files, byte for byte, and nothing else.
4. The planner asks all its questions once more, on `main` after the merge. Then the bot
   tags the merge. If a change that ships came to `main` in the meantime, there is no tag,
   and the next run makes the files again. A change that ships nothing, for example in the
   docs, stops nothing. The build of the tag is the one of every cluster patch: see steps 3 to 7
   of ["Cutting a cluster patch"](#cutting-a-cluster-patch).

**What was tested when the tag is made.** Not the tagged commit as a whole:

- A change that ships nothing can come to `main` while the checks of the release pull request
  run. The tag has it, and those checks did not see it. It can also be a change of `build.yaml`
  or of a script of the build.
- `kind-e2e` is green on a release pull request without a test, because the release manifest
  does not change there. So at that moment nothing has tested all the updates together.

The tests come after the tag. Its build runs `lint-and-test` and the sync in VMs
(`vm-sync`) before it publishes anything. `kind-e2e` and the lab test the published files
before the promotion. So a bad commit costs a version number, and no cluster gets it. When
the build of a tag fails, no issue says so at once: the track is red in its next run on a
Monday, up to two weeks later, because the tag is in the way.

**The version** is the next patch number of the stream of the Latest release. Cluster
patches and node patches share the numbers. A number with a tag, a release or an entry
is never used again.

**What holds the cut.** These need nobody at first, and the run stays green. When one is
there for too long, the run is red, and the issue of the track says what waits, since when,
and what a person can do:

| What waits | Red after |
|---|---|
| a release on its way: a tag newer than the Latest release. Also one that was taken back, until `main` blocks it | 8 days |
| the tag of a rehearsal (`v2.8.3-rc.1`) that no final release has followed; only the last one counts | 8 days |
| an open pull request that adds a version to `releases.yaml`, or one from a branch `release/v2.8.3` or `release-v2.8.3` | 8 days |
| an entry on `main` that a person wrote and that has no tag | 8 days |
| the label `hold` on the release pull request of the bot, a review that asks for changes, or when somebody made it a draft | 2 weeks |
| an open pull request of the bot with [versions that a person asked for](#take-a-version-before-it-is-7-days-old) | 2 weeks |
| a branch `release/v2.8.3` or `release-v2.8.3` with no pull request that counts, since its first own commit | 4 weeks |
| a change of the release manifest that needs a node patch or a minor, since its merge | 4 weeks |
| a [given-up minor](#giving-up-a-minor), until the next minor is Latest, since the `date` of its entry | 4 weeks |
| a draft release on GitHub without a tag, since somebody changed it last. A cancelled build can leave one | 4 weeks |

A branch without a version in its name, like `release-notes-typo`, does not count.

Anybody can open a pull request, so only one of somebody who can write to this repository
counts. One from a fork never does. One from a branch of this repository does not when GitHub
says that its author cannot write here: the summary of the run names it, with `Left out`.
When GitHub does not say what the author may do, it counts, and the reason says so. GitHub never
says it of an App. Close such a pull request when it is not for a release.

A release that a person makes always goes first, and the track touches nothing of it. Its
own open release pull request is then an old one, and the bot closes it with a comment. It
does the same while versions that a person asked for wait, and when nothing is left to ship. The
summary of each run says what it waits for and since when. The same is in `decision.json` of the
run's artifact `release`, as `waits`.

**What makes the run red**, with the issue of the track:

- a change of the release manifest that has no class;
- a fact that cannot be read. That is never the same as "nothing is in the way";
- a blocked release, when its entry does not say which release follows it
  (["One candidate at a time"](#one-candidate-at-a-time)): a person writes that;
- a patch that was Latest, was [taken back](#taking-a-release-back) and is blocked: `main` can
  still have what was wrong with it. The track cuts nothing until a newer release is Latest,
  and a person makes that one, with the repair;
- the Latest release, when `main` blocks it. Clusters still take it. The track cuts nothing
  until a newer release is Latest, or a person takes it back or takes `blocked` off it. The
  schedule promotes the next patch by itself, and no check knows whether it has the repair:
  the check `next-release` and the build of its tag say that a person looks for it;
- a release pull request that waits for a human;
- an entry of the bot on `main` with no tag, when this run will not make the tag. For
  example a person merged the release pull request, or turned the switch off after the
  merge. The run says what to do. It is red at once, also when a person changed the entry
  or the notes since;
- a switch that is not exactly one line, `autoCut: cluster-patch` or
  `autoCut: report-only`, without quotes and with one space. Change that line: with a
  second one the bot writes nothing;
- something that holds the cut for too long, as above.

**To hold one release**, add the label `hold` to the release pull request, make it a draft,
or ask for changes in a review. The run stays green for two weeks. Then it is red, because a
forgotten stop also holds all that comes later, and the issue says who can end it.

**With the commit of a person on its branch** the release pull request is not the bot's any more.
The run is red and says so. Then that person merges it and tags the version on `main`, or
closes it. The branch of a closed one stays, and the next release pull request comes from
`bot/release.2`: the bot
[never pushes over the commit of a person](../CONTRIBUTING.md#your-commit-on-a-branch-of-the-bot).

**A person's change of the entry or of the notes on `main`** makes the run red too, also when
it was squashed into the bot's commit, until that person tags the version, or takes the entry
and the notes out. The row in the table of upgrades.md is always the bot's: it writes it again.

**To stop the track for longer**, set `autoCut` to `report-only` on `main`. That is a pull
request with the required checks, so it takes about half an hour. The bot reads the switch
again before each thing that it writes. When there is no time for that, see
["Stop the track at once"](#stop-the-track-at-once).

**When a run stops half-way**, start the track again. On its Monday a later run of the clock
does that too, when none of that week ended well. It writes the open pull request with the
small updates new, so the required checks start again, and an auto-merge that a person
turned on is off. "Re-run failed jobs" does not help: a
new attempt of an old run writes nothing for the release. The new run asks the same
question: does `main` have the files of today? If not, it makes them. If a change that ships
came to `main` in between, it makes them again, with the same version. If `main` has them,
only the tag is missing, and the run makes only that. GitHub refuses a second tag with the
same name, so two runs never make two.

To see what the track would do now, start a dry run. It writes nothing: no pull request, no
comment, no tag and no issue. Its summary says which pins would move, what would happen to
the bot's pull request, and which release it would cut from `main` as it is now. The pins
that would move first are not in that release yet:

```bash
gh workflow run cluster-track.yaml --repo gpillon/k4all --ref main
```

This one works as on a Monday. It moves the pins, and with the switch `autoCut` on it also
cuts. With the switch off you get only the pins:

```bash
gh workflow run cluster-track.yaml --repo gpillon/k4all --ref main -f dry_run=false
```

The messages of the track that say "start the cluster track again" name the second one. A
dry run does not count as a run of the track: when only dry runs happen, the watch still says that
the track is late.

A person can use the same writer in a checkout of `main`. `cut-facts.sh` needs `gh`,
`helm`, `skopeo` and `jq`:

```bash
bash bootc/upgrade/cut-facts.sh facts notes
python3 bootc/upgrade/release-planner.py in-flight --facts facts --now "$(date -u +%FT%TZ)"
python3 bootc/upgrade/release-planner.py entry --facts facts --now "$(date -u +%FT%TZ)" --write
```

The operator that `main` pins may be newer than the one that the clusters have. It then
waits for the next release, whoever cuts it, and the entry of that release names it. The
check `next-release` refuses a release that does not.

### Take a version before it is 7 days old

The track takes a version only when it is at least 7 days old. That protects the clusters from
a version that upstream takes back, and from one that somebody else put there. When you want a
version now, ask for its component by name. First look what would happen:

```bash
gh workflow run cluster-track.yaml --repo gpillon/k4all --ref main -f take_now="hangar, cellar"
```

That is a dry run. This one opens the pull request:

```bash
gh workflow run cluster-track.yaml --repo gpillon/k4all --ref main -f take_now="hangar, cellar" -f dry_run=false
```

The names are the ones of `bootc/upgrade/bump-policy.yaml`. A wrong name makes the run red, and
nothing is written. A component that comes with the system image has a wrong name here too: the
node track moves it.

**Only the age does not count.** All the other rules do: how far a version may move, the digests,
the check of the charts, and the required checks. A component with a hold in `holds.yaml` for that
line is not taken. Components that move only together have to be named together. For each name that
is not taken, the run says why.

**The pull request** comes from the branch `bot/take-now`, and has only the components that you
named. It says that a person asked, and how many days old each version is. The bot never merges
it, whatever `autoMerge` says. Read upstream's changes, wait for the required checks, and merge it
yourself.

**The other runs of the track leave it alone.** They do not update it or close it. Their own pull
request leaves its components out, and says so. To update it, ask again and name all its
components. When you do not want it any more, close it: the track then takes the versions when they
are 7 days old.

**While it is open, the track cuts no release.** Else that release would come without what you
asked for. After two weeks the track is red. A run with `take_now` cuts nothing either. After your
merge start the track as on a Monday, with `-f dry_run=false` alone, or wait for the next one. With
the switch `autoCut` on, it cuts one release with all that `main` has. That release goes through the
lab and the promotion as every other one.

### Stop the track at once

1. Turn the workflow off, so that no other run starts: it has more than one time on a Monday.
   `enable` turns it on again:

   ```bash
   gh workflow disable cluster-track.yaml --repo gpillon/k4all
   ```

   The watch says after some time that the cluster track did not run. That is right.

2. Cancel the run that waits (`pending`) first, and then the one that runs: the waiting one
   starts as soon as the other one ends, also with the workflow off. What a run did until then
   stays:

   ```bash
   gh run list --repo gpillon/k4all --workflow cluster-track.yaml --limit 5
   gh run cancel <the number of the run> --repo gpillon/k4all
   ```

3. Look how far it came, with `V` as the version of the release pull request:

   ```bash
   V=vX.Y.Z
   gh pr list --repo gpillon/k4all --state all --limit 100 --json number,state,headRefName,url \
     --jq 'map(select(.headRefName | startswith("bot/release")))[0]'
   git ls-remote https://github.com/gpillon/k4all "refs/tags/$V"
   gh release view "$V" --repo gpillon/k4all --json isDraft,isPrerelease,url
   ```

   - **The release pull request is open, and there is no tag.** Nothing happened. Close
     the pull request, or leave it.
   - **It is merged, and there is no tag.** `main` has the entry and the notes, and nobody
     gets anything from them. Take both out with a pull request, or leave them there: with
     the track on again, its next run makes the tag.
   - **The tag is there, and no release, or only a draft** (`isDraft: true`). Nothing was
     published. Delete the draft and the tag as in
     ["When the build of a tag failed"](#when-the-build-of-a-tag-failed), and take the entry and
     the notes out.
   - **The release is there, as a prerelease** (`isDraft: false`). Never delete it, or its tag. No cluster takes
     it by itself. Only the promotion makes it Latest. To keep it from that, set
     `blocked: true` on its entry on `main`. Then the next release repairs it or takes it
     over (["One candidate at a time"](#one-candidate-at-a-time)).
   - **It is Latest.** Go on with ["Taking a release back"](#taking-a-release-back).

## One candidate at a time

Only one release at a time waits for its promotion. The graph of a second one
would offer the first one to the nodes, before its tests are done. So a new release
has two ways:

- **It waits.** Merge its pull request when the other one is Latest. If its tag
  exists already, its build stopped in the first job, with nothing built: re-run the
  failed jobs of that run after the promotion.
- **It takes the other one over.** An urgent release does this. The other one never
  becomes Latest, and its content goes out in the new release.

A release that is listed and has no tag is not on its way: nobody ever had it. Take
its entry out in the pull request of the new one, with its file in
`docs/release-notes/`. That goes for a higher one too, whose build failed: the graph
of the new release would offer it to the nodes.

A takeover is two lines on the entry of the *old* release in `releases.yaml`, in the
same pull request that adds the new one. With v2.8.2, which waits, and v2.8.3:

```yaml
  - version: v2.8.2
    blocked: true
    takenOverBy: v2.8.3
```

When v2.8.2 failed its tests, or its build failed before it was published, write
`fixedBy: v2.8.3` in place of `takenOverBy`. It says that v2.8.3 does not have the
content of v2.8.2 as it was, but a repair of it.

This command writes the lines, after the entry of v2.8.3 is there. With `--failed
v2.8.2` it writes `fixedBy`, and also for a release that somebody blocked already
without the second line. It changes nothing when it cannot take everything over, and
it never blocks a release that was Latest before: only a person does that.

```bash
V=vX.Y.Z      # the new release
facts="$(mktemp -d)"
bootc/upgrade/promote-facts.sh "$facts" next \
  && python3 bootc/upgrade/release-planner.py take-over "$V" --facts "$facts"
```

The check `next-release` of the pull request says in one sentence what is missing.
It is red too when v2.8.3 has to wait: re-run it after the promotion of v2.8.2. The
first job of the build of the tag asks the same questions again. No release and no
tag with a release is ever deleted: v2.8.2 stays a prerelease.

No cluster takes a candidate by itself, but somebody can have installed v2.8.2 by
hand: from its ISO, or with `graphUrl`. On such a cluster the operator does not take
a component back when the repair does: the update stops on HOLD, and the message names
the annotation that allows it ([No component goes back](upgrade-internals.md#the-components-what-a-sync-keeps-and-what-it-refuses)). So say on the
release that it failed. Its text still says that it is in test, and this command puts
the warning in the place of that. It changes only a prerelease:

```bash
V=vX.Y.Z      # the release that failed
gh release view "$V" --repo gpillon/k4all --json body,isPrerelease \
    --jq 'select(.isPrerelease) | .body' \
  | python3 bootc/upgrade/release-planner.py release-text failed > notes.md \
  && gh release edit "$V" --repo gpillon/k4all --notes-file notes.md
```

To take the warning out again, run it with `release-text promoted` in the place of
`release-text failed`. The notice "In test" does not come back. A promotion by the
workflow takes the warning out by itself.

**The tests of a takeover** are the ones of the new release's own class. No test syncs
v2.8.2 alone, because no cluster does. When v2.8.3 is a node patch,
its hop ends with the sync of its own manifest, which has the pins of both. Three
rules make that enough, and tests hold them:

- v2.8.3 syncs its manifest when v2.8.2 does;
- no pin of v2.8.3 is older than in v2.8.2. That is not for `fixedBy`: the repair of a
  release that failed may take a component back. When the release that failed had
  taken another one over, that goes for the pins of both, and the check asks for a look
  by hand, so that no fix of the first one is lost;
- the hop tests start from a release before v2.8.2, so they really move those pins.

What v2.8.3 moves is always counted from the Latest release. So when v2.8.2 moves
Cilium, v2.8.3 does too, and
[is tested twice](lab-tests.md#a-release-that-moves-cilium-is-tested-twice).

What a new release cannot do:

- **have a lower number than one that is published.** While v2.9.0 waits, or after it
  failed, there is no v2.8.3: it would never become Latest. Its changes need a number
  above v2.9.0, or v2.9.0 is [given up](#giving-up-a-minor) first. When the higher tag
  has no release, only one of the two can be built.
  To build the lower one, delete the higher tag, which published nothing, and tag it again
  later: see ["When the build of a tag failed"](#when-the-build-of-a-tag-failed);
- **take over a release with an image, as a cluster patch.** It has no image to carry
  the changes. Make it a node patch;
- **have an older Kubernetes or CRI-O than the release before it in the list**, also as
  the repair of one that failed. The tools of the nodes compare the neighbours in the
  list, blocked or not, and refuse the whole graph. When the new Kubernetes of a node
  patch is what failed, that patch leaves the list: it moves to `givenUp`, as a minor
  does ([below](#giving-up-a-minor)). Only when it was never Latest;
- **take over a release that syncs its manifest, without a sync of its own**, as a
  minor with `syncManifest: false`: a cluster that hops to it would not get the
  changes. Wait, or cut a node patch. When a minor that was given up closes both ways,
  the next minor syncs.

**A minor that waits closes the stream before it.** Once v2.9.0 is published, no v2.8.4
can go out, also not an urgent one. So tag a minor only when nothing urgent is open, and
promote it or [give it up](#giving-up-a-minor) soon: a minor that was never Latest and is given up
opens the stream again, for [v2.8.4](#giving-up-a-minor). A minor is not blocked: a node
cannot go past a blocked minor, so nobody could reach the release after it.

## When the build of a tag failed

**Read first what the red job says.** When the first job, `version`, stopped the build because another release
waits, nothing is wrong with this one: do what its message says (["One candidate at a
time"](#one-candidate-at-a-time)).

Then look whether the build published something:

```bash
V=vX.Y.Z
gh run list --repo gpillon/k4all --workflow build.yaml --branch "$V"
gh release view "$V" --repo gpillon/k4all --json isDraft,isPrerelease,url
```

| The second command says | What that means | Go on |
|---|---|---|
| `release not found`, or `"isDraft":true` | Nothing was published | as below |
| `"isDraft":false` | The release is published, and a test of its files is red | A flake, or `refused download`: re-run the failed jobs, and the new result replaces the red one. Only when the release itself is at fault: never delete it, or its tag. A patch: ["One candidate at a time"](#one-candidate-at-a-time). A minor: [give it up](#giving-up-a-minor) |

**When nothing was published:**

- **It was a flake.** Re-run the failed jobs of the run.
- **A patch or a minor has a fault.** Delete its tag, merge the repair, and tag the repaired commit with the
  same number. Nobody had the old one.
- **A patch can also take the next number**, with `fixedBy` on this one: see
  ["One candidate at a time"](#one-candidate-at-a-time). Not when it is a node patch without an image, so when
  the job `push-manifest` of its build is not green: the graph of the next release needs that image, also for
  a blocked release, and the build stops at its end with "no digest for vX.Y.Z". A minor is never blocked.
- **An urgent patch for v2.8 cannot wait for the repair of v2.9.0.** Delete the tag v2.9.0, and take its
  entry out of `releases.yaml`. Main has the changes of v2.9.0 by then, so v2.8.4 comes from a branch that
  starts at the tag of v2.8.3, as an exit patch does (["An exit patch"](#an-exit-patch)). When v2.8.3 is a
  cluster patch, that tag can have a change of `class: minor` too, which no image has: revert it on the
  branch, and put its fragment back with `class: node`. After the tag, list v2.8.4 on main too, in a pull
  request of its own and not with a merge of that branch: the promotion reads `releases.yaml` there. Before
  the tag, the check `next-release` refuses that pull request. v2.8.4 waits for a person, like every release
  whose tag is not on main's own line. No check says what to look at: that needs a given-up minor. A build
  asks with the code of its own commit. A branch that started before v2.8.3 does not ask for `class: minor`,
  so look for such changes yourself.

**A patch from main never has the content of a minor.** Nodes that allow only patches would take it. So the
check `next-release` and the build of the tag refuse a patch that ships a change of `class: minor`, also when
the release commit of v2.9.0 deleted its fragment. When a class is wrong, put the fragment back with the right
one, and after a revert with `class: node` ([CONTRIBUTING.md](../CONTRIBUTING.md#change-fragments)).

**Delete a draft in each case but the flake**, also when the tag stays: then only with the first command
below. A draft without a tag holds the cluster track until somebody deletes it. After 4 weeks the run of the
track is red for that: see "What holds the cut" in
["The cluster track cuts a cluster patch"](#the-cluster-track-cuts-a-cluster-patch).

**To delete the tag**, first cancel the build if it still runs, and wait until the second command says that it
is `completed`:

```bash
gh run cancel <the number of the run> --repo gpillon/k4all
gh run view <the number of the run> --repo gpillon/k4all --json status --jq .status
```

Then this looks by itself whether something was published, and deletes nothing when it was, or when GitHub
does not answer:

```bash
V=vX.Y.Z
# the draft, and only a draft
[ "$(gh release view "$V" --repo gpillon/k4all --json isDraft --jq .isDraft)" = true ] \
  && gh release delete "$V" --repo gpillon/k4all --yes
# the tag, and only when no release is left
[ "$(gh release view "$V" --repo gpillon/k4all 2>&1)" = "release not found" ] \
  && git push https://github.com/gpillon/k4all ":refs/tags/$V"
```

It worked when `git ls-remote https://github.com/gpillon/k4all "refs/tags/$V"` prints nothing. Delete it in
your own clone too, `git tag -d "$V"`: with the old one there, the next push sends the old commit.

**Never start a job of this run again.** It pushes the image of the old commit under the name `vX.Y.Z`, and
when the tag is there again, that image can get into the new release. No check sees it. So delete the run, once
you know why it failed and before you tag again: `gh run delete <the number of the run> --repo gpillon/k4all`.

## Promoting a candidate

A **candidate** is a release that is published with its final name, but that
GitHub shows as a prerelease. Nodes and operators read the upgrade graph of the
Latest release, so none of them sees it yet. Its text says so: "In test: clusters
do not take it yet". The **promotion** makes it Latest. Do not confuse it with a
rehearsal (`vX.Y.Z-rc.N`), which is never promoted.

| What happens by itself | Where |
|---|---|
| Every final release is published as a candidate | the build of its tag |
| The published files are tested again on GitHub's runners, and leave results | the same run |
| A lab tests them on three nodes, and leaves a result. A release that changes something about Cilium is tested once more, on a cluster with Cilium | `lab.yaml`, which `lab-candidate.yaml` starts |
| A backup of a node is restored with the published ISO, for a node patch and a minor from v2.8.5 on, and leaves a result | `restore-test.yaml` |
| The candidate becomes Latest on Thursday | `promotion.yaml` |
| A minor is shown to its reviewers, and becomes Latest when one of them approves it | `approval.yaml` |

**Nobody has to do anything for a release that is green.** Only a minor waits for a
click: ["Approving a minor"](#approving-a-minor). And two kinds of patches wait for a person who
looks at them: one of an older stream (["Giving up a minor"](#giving-up-a-minor)), and the first one after
a release that was taken back (["Taking a release back"](#taking-a-release-back)). When the promotion is
red, or waits for that person, it opens its `ready-for-human` issue. The first run with nothing to say
closes it.

The steps by hand are only for when the workflow cannot do it. They are in step 7 of
["Cutting a cluster patch"](#cutting-a-cluster-patch), for every candidate, and the
summary of the release's run prints them.

**The workflow** (`.github/workflows/promotion.yaml`) has four times on a Thursday, from
00:37 UTC on, and GitHub starts each run
[hours after its time](release-automation.md#githubs-clock). The first default
maintenance window anywhere opens on Friday at 12:30 UTC. The first run that finds all
green promotes the candidate, and the later ones have nothing to do. As long as it is
red, each run looks again, and only new words get a comment on the issue. A run
promotes the candidate when all of this holds, and otherwise it says why not:

- it is the only candidate, and no newer final release is published. A newer tag
  without a release does not count: its build stopped
  (["One candidate at a time"](#one-candidate-at-a-time));
- `releases.yaml` on main says of every older release that never became Latest which
  release followed it;
- `releases.yaml` on main lists it, and does not block it;
- its own upgrade graph has every block of main. A candidate that was built
  before a bad release was blocked has the content of that release, and offers
  it to the nodes;
- each check of its class is green, on the assets that are published now:
  `kind-e2e`, `vm-sync` and `lab` for a cluster patch, `kind-e2e`, `vm-test`
  and `lab` for a node patch or a minor. A result that is missing or cannot be
  read is not green. A node patch or a minor from v2.8.5 on needs `restore` too:
  ["The restore test"](lab-tests.md#the-restore-test). The result of `lab` comes from the lab's own run and from no
  other place: ["The lab test of a candidate"](lab-tests.md#the-lab-test-of-a-candidate).
  A release that changes something about Cilium, its version or its values in the release
  manifest, or a k4all-operator or an image with changes about it, needs `lab-cilium` too,
  [the same test on a cluster with Cilium](lab-tests.md#a-release-that-moves-cilium-is-tested-twice).
  A minor needs `lab-three-control` too, a hop [on three control planes](lab-tests.md#three-control-planes). For any other
  release a green one is told and not needed;
- it was published at least 24 hours ago. Before that nobody has to act: the run
  is not red, also when a check did not end yet;
- it is not a minor. A minor waits for the maintainer, and the run is not red
  for that, also when the minor was rejected. It is red when nobody can be asked:
  ["Approving a minor"](#approving-a-minor);
- it comes from `main`. A patch of the stream before a given-up minor always waits for a person
  (["Giving up a minor"](#giving-up-a-minor)), and so does every other patch whose tag is not on
  main's own line, `git log --first-parent main`, or when git cannot tell. The run is not red for
  that. So tag the merge of a release pull request, and not a commit of its branch: that one stays
  off the line, also after the merge. Not for a patch of an older stream: main has the changes of
  the minor, so its tag stays on its branch, and a person promotes it;
- no release between the Latest one and this one was taken back from Latest. Otherwise a person
  looks whether this one has the repair, and starts the promotion
  (["Taking a release back"](#taking-a-release-back)). The run is not red for that;
- it was not promoted before: it has no asset `promotion.json` or
  `promotion-TIME.json`;
- it is Thursday in UTC. "Re-run" on another day promotes nothing.

"vX.Y.Z is waiting for a lab since DATE" is red, and is no fault of the release: no
lab has tested it yet, and DATE is the day of its publication. The text says what
the last lab run did. "The check lab is not green" is a test that failed: see
[what to do with it](#cutting-a-node-patch-or-a-minor), under "When a test of the published files
or the lab is red".

It then adds the record of the promotion, the asset `promotion-TIME.json`
(version, time, run, the sha256 of what was tested), and promotes the release. The
same command changes its text: the notice "In test" goes away, and "What was tested"
says which tests ran, with their runs, and which did not. All other text stays as
it is, also what somebody changed by hand. If the comments that mark the place are
gone, "What was tested" comes at the end. A promotion by hand does not write it.

Then the workflow compares the Latest release, and the graph that nodes download,
with what was tested. GitHub gets ten minutes to show the new release everywhere. A
Latest release that does not have the files of its newest record is red in every run,
also when another candidate is red, until somebody takes it back or, when
the change is right, leaves a new `promotion.json` on it
(`gh release upload vX.Y.Z promotion.json --clobber`). And each run that promotes nothing
downloads the upgrade graph from the address that nodes use. When it is not the one of the
Latest release, the run is red until it is, so the issue of a promotion that ended red stays
open. When GitHub gives no graph at all, the run says so and is not red: an open issue stays
as it is, and no new one opens.

The rules are in `release-planner.py promote`; the format of a result is in
`bootc/upgrade/release_planner/promotion.py`, and what counts as a lab test in
`lab_gate.py` next to it. The weekly watch is red when the
promotion stops running.

A dispatch by a person promotes one release on any day: an urgent one, a minor, or one
that was promoted before. The last six rules do not hold for it, and all the others
do, so it cannot promote a release without results either. It is also the way to
finish a promotion that stopped after its record. Without `dry_run=false` it
only says what it would do, and there the 24 hours count:

```bash
# by a robot (a workflow, an app) it is always a dry run
gh workflow run promotion.yaml -f version=vX.Y.Z                      # dry run
gh workflow run promotion.yaml -f version=vX.Y.Z -f dry_run=false
```

To take a promotion back: ["Taking a release back"](#taking-a-release-back).

## Approving a minor

A green minor waits for a yes. `approval.yaml` asks for it every day, from 15:47 UTC on, once
for each candidate, when every check is green and the release is a day old. GitHub tells
the reviewers, and the status page leads to the run.

The numbers decide what a minor is, as they do for the nodes: each release of a newer stream
than the one of the Latest release waits here, also when `kind` in `releases.yaml` says
`patch`. A stream begins with vX.Y.0: without a v2.9.0, the check of the pull request and the
build of the tag refuse v2.9.1. When the build of v2.9.0 failed, and its tag and its entry are
gone, the next try is v2.9.0 again.

The page of the run shows what the release is, what was tested and in which run, what was
not tested, the text of the release, and its files with their sha256. Then: **Review
deployments**, tick `release-approval`, and one of the two:

| Button | What happens |
|---|---|
| **Approve and deploy** | The run asks every question of the promotion again, with facts fetched now. When all is green and nothing changed, the minor becomes Latest, on any day. Anything else stops it, and the issue of the promotion says why |
| **Reject** | The minor stays a prerelease, and nobody is asked again for the same files. No patch is promoted either: see below |

One click of one reviewer is enough. Do not approve from Friday 12:30 to Saturday 16:30
UTC: somewhere clusters update by themselves then. Nothing checks that.

The click is for what the page shows: the version, the commit of its tag, the sha256 of its
files, the results of its tests, what was not tested, and the Latest release that it
follows. When one of them changed, the click does nothing, and the next run asks again. The
text of the release can change without that. The protection of the environment is asked for
again too, and only the approval of a person counts: GitHub lets an app approve as well. When
the click was lost, as when the job after it was cancelled, the issue says so, and the next run
asks again.

**While a minor waits, and after a rejection, no patch is promoted**, an urgent one included.
Only one candidate may wait, and with two the promotion is red for both. So answer soon, and
tag a minor only when nothing urgent is open. There are two ways on:

- **approve the minor.** After a rejection, ask once more, `gh workflow run approval.yaml`, and
  approve it then. An urgent patch can go out after it, as v2.9.1;
- **give the minor up**: ["Giving up a minor"](#giving-up-a-minor) has the steps. An urgent
  patch of the stream before it can go out then, as v2.8.4. The next minor, v2.10.0, takes the
  place of v2.9.0, and waits for its own approval.

Do not block the minor: no node can go past a blocked minor, so nobody could reach the release
after it.

**After a rejection** nothing is broken, so the promotion of each Thursday is green and says
"v2.9.0 was rejected on DATE, and stays a prerelease". Only GitHub shows the run with
the request as failed: it ends every rejected review that way. The issue of the promotion stays
open with what can be done, and the status page shows an open action. A check that turns red
after the rejection is a fault as ever: the run is red, and the issue has both. When the files of
the minor change, that is a new question, and the next daily run asks it.

**A rejection counts for 90 days** from its request, as long as GitHub keeps that. Then the
planner does not know of it any more, and the issue is closed, although the minor still keeps
every patch from its promotion. The minor would be asked for again, but as a rule its
test results are older and gone too, and then nobody is asked and it cannot become Latest.

More about the requests:

- **To ask now:** `gh workflow run approval.yaml`.
- **To see a request that can change nothing:** `gh workflow run approval.yaml -f trial=true`.
  It asks for the release that is Latest already. The next daily run closes it.
- **A request that nobody answers** ends after 30 days, GitHub's limit. The next daily run
  asks again. The same goes for a run that somebody cancels: that is no rejection.
- **"Re-run"** asks nobody and promotes nothing.
- **A request that can promote nothing any more** is cancelled by the next daily run: the
  minor has another result, is Latest or was given up, or a second candidate was published.
  One that somebody answered is never cancelled.
- **By hand**, without a click: a dispatch of `promotion.yaml` with the name of the minor, as
  above.

The run that waits has no runner and holds no lab, no build and no other run up. Only the minor
does, as above.

**The answer to a real request is always a person's own click.** GitHub knows only which
login answered. An agent or a script that has the login of a reviewer could answer through
the API, and the environment cannot tell it from the person. So no agent and no script
answers a real request, whatever it may do elsewhere. A trial can be answered that way:
it changes nothing.

**The setup**, once for a repository, is in
[release-automation.md](release-automation.md#the-environment-for-the-approval): the environment
`release-approval` with its reviewers. While it is not right, the run asks nobody, and the issue of the
promotion says so.

## Updates that need the maintainer

A new minor or major version of a component never ships by itself. The release bot prepares
each one as a pull request, and you give one of three answers. All of it is on GitHub. The
status page shows the same updates, with the same three links.

| Your answer | What you do | What the bot does then |
|---|---|---|
| **Accept** | Merge the pull request, when its checks are green | Nothing. The change is on `main` and ships with the next release that fits |
| **Later** | Open the link "Later", and create the issue. The form is filled in; you can change the day | Writes a hold until that day, and closes the pull request and the issue |
| **No** | Open the link "No", and create the issue | Writes a hold of one year for this line of versions (`17.4`), and closes the pull request and the issue. A newer line is a new question |

**No hides repairs too.** While a hold lasts, nobody asks about the later versions of its line,
also not about one with a security repair, and nothing here tells you about those. So for a
component of which every update waits for you (`line: none` in `bump-policy.yaml`), where the line
is the one that clusters run, a "No" ends after 90 days. "Later" does the same until its day.

A newer line of a component with upgrade steps, such as Cilium, gets no pull request while an
older line is on hold: a cluster takes one step at a time. Only the watch asks about it.

The bot **never merges** such a pull request, with no switch and with no label. Two pull
requests are open at a time, at most: the tests of each take up to an hour and a half, and
each merge starts the tests of the other one again. The text of the open ones, and the summary of
each run, name the updates that wait for a place.

**To take an answer back**, close its issue before the bot has merged it. Later, delete the entry
in `bootc/upgrade/holds.yaml`, and the update is asked again. To change the day or the words,
edit the entry, there or in the pull request of the bot. What you write by hand counts, and not
the form, as long as the number of the issue stays at the beginning of the reason, `No (#512)`.
To say something that a form cannot say, for example about a group of updates, write the entry
by hand, with a pull request.

**Who may answer.** Everybody can open an issue. The bot asks GitHub what the person who sent
it may do here, and only "write" or "admin" counts. An issue of anybody else changes nothing
and gets no comment. Do not edit your issue after you sent it: a text that was changed does
not count. Close it and send a new one. An old answer that you open again counts again.

**How an answer gets to `main`.** `main` takes only pull requests, also from the bot. So the
bot (`.github/workflows/update-answers.yaml`) writes all open answers into `holds.yaml`, in
one pull request from the branch `bot/answers`, and waits for the required checks. Then it
makes the file again from the issues, and merges only when it is the same, byte for byte,
and nothing else changed. That takes about as long as the tests. You have nothing more to do.

**What the pull request says.** What changes for a cluster, what was tested, what is not
known, and what happens after the merge: also which release brings it. When a change on `main`
waits for a node patch or a minor already, that one does. "Not ready yet" means that a person has
to add something first, for example an entry in `acceptances.yaml`. It was **not** tested in the
lab. Its release is, before users get it, and one that moves Cilium
[two times](lab-tests.md#a-release-that-moves-cilium-is-tested-twice).

A newer version of the same line updates the same pull request. When you push a commit to it,
the bot leaves it to you: it writes nothing there any more, and does not close it, also not
after an answer. When you close it, its branch stays with your commit, and the next pull request
comes from another one, for example `bot/update/metallb.2`. Delete the branch when nobody needs
it. [All branches of the bot](../CONTRIBUTING.md#your-commit-on-a-branch-of-the-bot) work like
that.

**A pull request that a stranger opened** from a branch of the bot takes no place and stops
nothing. The run is red after its work, and says which one to close, as long as it is open. The
status page never shows it as "Accept".

**What the bot does not prepare**, and only names in the summary of its run: Kubernetes, Helm
and the other programs of the system image, and components that `bump-policy.yaml` marks with
`byHand`. The watch asks about them.

**Without an answer** nothing ships and nothing is lost. After 14 days the watch turns red, as
for every update that nobody decided. To close the pull request is no answer: the bot
opens it again.

**The switches** are in `bootc/upgrade/bump-policy.yaml`. The two forms are there also while a
switch is off. An answer from before the switch goes on gets no word, stays open, and is
written on that day: close old ones first
(["Before a switch is turned on"](#before-a-switch-is-turned-on)). The switches:

- `updateAnswers: merge` lets the bot write the answers;
- `readyUpdates: pull-requests` lets it open the pull requests. It needs the other one.

To see what the bot would do, with the whole texts, start a dry run. It writes nothing:

```bash
gh workflow run ready-updates.yaml --repo gpillon/k4all --ref main
gh workflow run update-answers.yaml --repo gpillon/k4all --ref main
```

With `-f dry_run=false` each of them works as on its own days: every morning.

**To stop it at once**, disable the workflow, and cancel its run when one is going on:

```bash
gh workflow disable update-answers.yaml --repo gpillon/k4all
```

To stop only one pull request with answers, add the label `hold` to it, make it a draft, or
ask for changes in a review. A switch that you turn off on `main` counts at once, also in a run
that already waits for the tests: it merges nothing, and says so in one last comment on the pull
request.

### When a run is red

Each of the two workflows has one issue of its own with the label `ready-for-human`, "Release
automation: the workflow "Update answers" is red". The first red run opens it, the next one
updates it, and a green run closes it. It names each reason, and the run. The status page shows
the open issue. Of both workflows it shows the last run that the schedule or a person started: a
run after an answer shows only through the issue.

- A dry run does not touch the issue, and neither does a run with the switch off. When you turn a
  switch off while its issue is open, close the issue yourself.
- An answer that only waits for its tests is not red for a day: a run each morning tries again.
  After that it is. While an answer waits, an open issue stays open.
- A commit of a person in the pull request with the answers is red only while an answer waits
  for it.
- A new attempt of an old run writes nothing, and says so only in the run. Start the workflow
  itself again.

### Before a switch is turned on

A switch is a line in a pull request of yours. Each of these things can be seen only on GitHub,
and no test in this repository shows it.

For `nodeTrack: node-patch`:

1. With `pull-request`, one node patch went the whole way: the bot opened its pull request with the
   second commit, the build started by itself, its VM tests are among the checks, and a person
   merged and tagged it.
2. `autoCut` cut a cluster patch by itself: the merge, the tag and the build of the tag are the same
   steps.
3. A dry run of "Node track" on `main` is green, and shows the version, the entry and the notes.
4. A lab is on, or will be before the Thursday after: a node patch is not promoted without it.
5. The first run with the switch on, in the first week of a quarter, is watched to its end. Its job
   `node-owned` names the build that it waited for, and the tag is on the merge.

For `criticalAdvisories: node-track`:

1. `nodeTrack` is `node-patch`, or `pull-request` when a person is there to merge and tag.
2. With the switch still off, the job `node patch` of a watch named an advisory, and one started by hand with
   `advisories` made the right node patch: a dry run is enough. Without a red advisory the watch has no such job.
3. After the first start: the name of the run has all its advisories, and the second watch of that Sunday
   says that the track was started for them.

For `updateAnswers: merge`:

1. A dry run of "Update answers" on `main` is green, and only its job `read` ran.
2. With the switch still off, one real "Later" was sent from a phone: the form was filled in, a
   run started by itself, its summary has the right line, and nothing was written. This answer is
   the first one that the switch writes.
3. No other issue of the two forms is open. Everything that is open is written when the switch
   goes on, and `gh issue list` shows it.
4. The first run after it, started with `-f dry_run=false`, is watched to its end: the required
   checks start on `bot/answers`, GitHub lets the bot merge, only `holds.yaml` changed on `main`,
   and the issue has its comment and is closed. Look at the job `report` of this run too, because
   no dry run starts it: it is green, its log ends with "Issue of the track update-answers: none",
   and there is no new issue with the label `ready-for-human`. The rules of `main` ask for no
   review. When GitHub refuses the merge all the same, the run is red and the comment on the pull
   request has GitHub's words; you can then merge it yourself.

For `readyUpdates: pull-requests`:

1. `updateAnswers` is on, and one answer went the whole way.
2. There is an update to open. One that is on hold gets no pull request, so with a hold on each
   of them neither a dry run nor the switch shows anything: do this on the day when the first
   hold ends, or take one out of `holds.yaml` for it.
3. A dry run of "Ready updates" on `main` is green and shows the whole text of that update. It has
   no warning `classify.sh failed`, and the text does not say "this run could not check that".
4. The merge of the switch starts "Ready updates" by itself, so the first pull request can come
   some minutes later. Its job `report` ends as the one above, with `ready-updates`.
5. On the first pull request: its checks start, its text can be read on a phone, the next run
   writes the results of the checks into it, and a "Later" closes it by itself.

## An exit patch

An exit patch is the only release that a frozen stream can still get, for a node that cannot leave it:

- it fixes only the hop to v2.(Y+1).0 and changes nothing in the cluster;
- v2.(Y+1).0's `minFrom` moves up to it when the hop needs the fix;
- it shows up in the upgrade graph with the next release cut from main.

The steps, with v2.6.9 after v2.7.x as the example. The order matters. Nodes read the upgrade graph of the Latest GitHub release, which is
the highest tag (except while a candidate waits for its
[promotion](#promoting-a-candidate)), and a published release keeps its graph. So
the exit patch reaches nodes only through the next release from main.

1. Fix the hop on main first, and merge it.
2. Branch from the tag of the stream's latest patch (`v2.6.8`) and
   cherry-pick the fix (`git cherry-pick -x`). Leave
   `k4all-release.yaml` as it is. Add v2.6.9 to `releases.yaml` with
   `syncManifest: false` and `minFrom` set to the patch before it. If no
   patch of the stream syncs, `minFrom` can be the stream's X.Y.0.
3. Tag `v2.6.9` on that branch and push the tag. The tag runs the branch's
   own release workflow, which publishes the image and the GitHub release.
   That release does not become Latest, so no node sees it yet. Only tags
   from v2.6.2 on have a safe workflow, one that gives Latest only to the
   highest tag and writes `indexDigest` (ADR-0009). So streams before 2.6
   cannot get an exit patch this way
   ([#79](https://github.com/gpillon/k4all/issues/79)). A branch that has the
   tests of the published files ("Cutting a node patch or a minor") publishes it
   as a prerelease, and runs them. The promotion never takes it: it is older than
   the Latest release.
4. On main, in the next release's PR, add the same v2.6.9 entry to
   `releases.yaml`. If the hop needs the fix, raise v2.7.0's `minFrom` to
   `v2.6.9`. CI reads v2.6.9's manifest from its tag, so the tag has to
   exist first.
5. Publish that release, and promote it. Its `upgrade-graph.json` is the first
   one that gives nodes v2.6.9. If v2.6.9 is a prerelease, take the mark and the
   notice "In test" off then, and do not make it Latest:

   ```bash
   V=vX.Y.Z      # the exit patch
   gh release view "$V" --json body --jq .body \
     | python3 bootc/upgrade/release-planner.py release-text promoted > notes.md \
     && gh release edit "$V" --prerelease=false --latest=false --notes-file notes.md
   ```

**When the last patch of the stream is a cluster patch**, step 2 is different
([ADR-0010](adr/0010-releases-come-from-main-in-version-order.md#cluster-patches)). With v2.8.4, a
cluster patch on the image of v2.8.3:

- Branch from the tag of the image release, `v2.8.3`, and not from `v2.8.4`. The tag of a cluster
  patch is on main, and has host changes that were never released.
- Take the release manifest of the cluster patch, and change nothing in it:
  `git checkout v2.8.4 -- bootc/overlay/usr/local/share/k4all-release.yaml`.
- The entry has `syncManifest: true`. Without that a cluster that skipped the cluster patch would not get
  its versions. `minFrom` is the image release, `v2.8.3`: it never names a cluster patch.

## Rehearsing a release

A rehearsal runs a release's build without a release that clusters read.
The convention:

- The rehearsal build of a release with an image, `vX.Y.Z`, is a dispatch
  on the branch `test/vX.Y.Z`:
  `gh workflow run build.yaml --ref test/vX.Y.Z -f version=vX.Y.Z -f build_iso=true`.
  It pushes the image `rehearsal-vX.Y.Z`, keeps the ISOs as artifacts of the run for 3
  days, and publishes no GitHub release. Its ISOs are as the release's: a node that is
  installed with one says that it runs the image `vX.Y.Z`. That name in the registry is
  only for the build of the tag, so the jobs of a rehearsal can be started again at any
  time, also when the release is out. A branch that starts at an old tag, as v2.8.3 or before
  it, can have a build without this: see
  ["A branch with an older build"](#a-branch-with-an-older-build).
- The rehearsal of a cluster patch is a prerelease tag, `vX.Y.Z-rc.N`, on a
  `test/` branch. Its entry of `clusterPatches` lives only on that branch,
  never on main. A prerelease is a version with the suffix `-alpha`, `-beta`
  or `-rc`: the build has one rule for it. A tag with any other suffix
  (`v2.9.1-hotfix`) is not a rehearsal, and its build stops when the tag is
  not on main.

### A rehearsal with a test build

A rehearsal can pin a test build of a component, for example k4all-operator `v0.8.3-alpha.1`. The lab
then shows that it works with the new k4all before the component is released. The version of a test build
ends with `-alpha.N`, `-beta.N` or `-rc.N`. N can have more parts, as in `v0.8.2-alpha.217.2`.

What it consists of has to be published under that version first. For k4all-operator that is a GitHub
prerelease with `install.yaml`, and its images: a tag there makes them. For the k4all plugin of the console it is
one image, see "Release flow" in [DISTRIBUTION.md](../headlamp-plugin/DISTRIBUTION.md#release-flow).

The tests refuse a pin that is not final. A file on the branch of the rehearsal names the one that is meant,
`bootc/upgrade/test-pins.yaml`:

```yaml
test-pins:
  - component: k4all-operator
    version: v0.8.3-alpha.1
    reason: the lab tries the wait for Rook before a drain
```

`component` is the name of the entry in `bootc/upgrade/bump-policy.yaml`. The k4all plugin of the console is
`k4all-addon` there. `version` is the version that the release manifest pins. All three fields are required.

1. On the branch `test/vX.Y.Z`, move each pin of the component in
   `bootc/overlay/usr/local/share/k4all-release.yaml`. The field `pins` of its entry names them: k4all-operator
   has two, its own and the one of `k4all-metadata`.
2. For k4all-operator, copy the ClusterConfig CRD of the test build to
   `k4all-anaconda-addon/tests/fixtures/k4all.magesgate.com_clusterconfigs.yaml`. The top of that file says
   how. The installer is tested against it.
3. Add `test-pins.yaml`, and ask whether it is right. The build asks the same:

   ```bash
   python3 bootc/upgrade/release-planner.py rehearsal-pins \
     --event workflow_dispatch --ref "refs/heads/$(git branch --show-current)"
   ```

4. Push the branch and start the rehearsal build, as above.

No test changes for this, and none is left out: `v0.8.3-alpha.1` counts as `v0.8.3` in them. A pin that is
not final and that the file does not name is refused, and so is a file that names another version than the
manifest. Two things can wait for the release, which pins the published version: the images that the
operator starts by itself (`moreImages` in `bump-policy.yaml`), because they can still change, and the name of
the new operator in the notes of `releases.yaml`.

Only a rehearsal can have the file: a build of a branch `test/...`. With it these are red, and say why:

- `lint-and-test` of a pull request, whatever branch it comes from and goes to;
- the first job of the build of a tag, before anything is built. That includes the tag of a rehearsal
  (`v2.9.1-rc.1`): a cluster patch with a test build is rehearsed without a release, up to step 3 of the
  [next list](#the-rehearsal-of-a-cluster-patch);
- the first job of the build of `main`.

A pull request for the release can start from that branch when the file is deleted and the published version is
pinned.

### The rehearsal of a cluster patch

To rehearse the cluster patch v2.9.1 on v2.9.0, before v2.9.0 is tagged:

1. Make `test/v2.9.0`: the commit of the newest candidate, `v2.9.0-rc.N`,
   plus the v2.9.0 entry of `releases.yaml`. The node of the VM test runs
   the upgrade tool of that commit, so the candidate must have a tool that
   syncs a cluster patch asked for by name (`k4all-upgrade run --to`). Run
   the rehearsal build on it and wait for a green run: the ISO of a red run
   is not installed.

   ```bash
   V=vX.Y.Z      # the image release, here v2.9.0
   gh workflow run build.yaml --ref "test/$V" -f version="$V" -f build_iso=true
   ```

2. Branch `test/v2.9.1` from `test/v2.9.0`. On it, move one component in
   `bootc/overlay/usr/local/share/k4all-release.yaml`, and add the entry
   `version: v2.9.1-rc.1`, `imageRelease: v2.9.0`, `notes` to
   `clusterPatches` in `releases.yaml`. Push the branch. A release notes
   file is not needed: the build says that there is none and goes on.
3. Run the build once without a release. `cluster-patch` and `vm-sync` run,
   `release-cluster-patch` is skipped, and nothing is published:

   ```bash
   V=vX.Y.Z      # the cluster patch, here v2.9.1
   gh workflow run build.yaml --ref "test/$V" -f version="$V-rc.1"
   ```

4. When that run is green, tag the branch and push the tag:

   ```bash
   V=vX.Y.Z
   git tag "$V-rc.1" "origin/test/$V" && git push origin "$V-rc.1"
   ```

5. The build takes the path of a cluster patch, with four differences. The
   image release needs no GitHub release: it has then the image of its
   rehearsal build, `rehearsal-v2.9.0`. Its ISO is the newest one that a
   dispatch on `test/v2.9.0` kept and that ended green: when there is none,
   or it is older than 3 days, the build says which dispatch to run again.
   The VM test stops when that ISO is not the ISO of v2.9.0 (a dispatch with
   another `version`). The check of the changes that wait on main does not
   run, because the manifest is the branch's. And the VM test asks the tool
   for the cluster patch by name (`--to v2.9.1-rc.1`): no cluster takes a
   prerelease cluster patch by itself. For a final cluster patch the VM
   test names nothing, as a real cluster.
6. The release is a prerelease, and never Latest. No cluster reads its
   graph by itself. A test cluster can, when its nodes run the image release
   that the entry names (here the image `rehearsal-v2.9.0` of the rehearsal build):
   set the tag's URL,
   `https://github.com/gpillon/k4all/releases/download/v2.9.1-rc.1/upgrade-graph.json`,
   in both places, `graphUrl` in `/etc/k4all-upgrade.yaml` on the nodes and
   `spec.graphUrl` of the ClusterUpgrade, and run
   `k4all-upgrade run --to v2.9.1-rc.1` on the sync node. The body of the
   release says the same: a prerelease gets its own text, with the URL of
   the graph and the commands that name it. A cluster on a candidate
   (`v2.9.0-rc.N`) is not served by this graph: it does not list that
   release.

7. The run then tests the published files and leaves the results, as for a final
   release. This is the only way to rehearse those jobs: they run for a tag. A
   rehearsal is never promoted, whatever its results say.

A second rehearsal, `v2.9.1-rc.2`, replaces the entry of the first one, or
gives it `blocked: true`. The graph before is the Latest release's, which
never lists a rehearsal, so the build has no manifest for `v2.9.1-rc.1`.

A rehearsal leaves on GitHub: the tag, the prerelease with its three assets,
the branch, and its runs (the dispatch and the tag's), each with its artifact
`cluster-patch` (kept 14 days). It pushes no image. Remove it before the real release is tagged: a leftover rc
tag that is newer than the latest final release makes the release automation
wait for ever.

```bash
V=vX.Y.Z      # the cluster patch that was rehearsed
gh release delete "$V-rc.1" --cleanup-tag --yes
git push origin --delete "test/$V"

# The runs of the rehearsal: each keeps its artifact and its logs.
gh run list --workflow build.yaml --limit 200 --json databaseId,headBranch,event \
  > /dev/shm/runs.json
gh run delete <id>      # each run that the check below names
```

A run that failed before it made a release leaves no release, so `gh release
delete` fails and the tag stays. Delete the tag by itself:

```bash
V=vX.Y.Z
git push origin --delete "$V-rc.1"
```

Then check. Nothing is left when this ends with 0. It names each tag,
release, branch and run that is still there:

```bash
V=vX.Y.Z
gh release list --limit 1000 --json tagName,isDraft,isPrerelease > /dev/shm/releases.json
git ls-remote origin \
  | python3 bootc/upgrade/release-path.py leftovers "$V-rc" \
      --github-releases /dev/shm/releases.json \
      --runs /dev/shm/runs.json --branch "test/$V"
```

The rehearsal build of the image release is another rehearsal, with its own
leftovers: the branch `test/v2.9.0`, its runs, and the image tags `rehearsal-v2.9.0`,
`rehearsal-v2.9.0-amd64` and `rehearsal-v2.9.0-arm64`, which the next rehearsal of v2.9.0 writes
over.

### When the registry has both images

The registry can have an image `vX.Y.Z` and another one `rehearsal-vX.Y.Z`. The VM test in a build takes the image
that this build pushed. The lab, a VM test that a person starts, and the rehearsal of a cluster patch on
`vX.Y.Z` ask GitHub:

| On GitHub | The image that they take |
|---|---|
| the release is out | `vX.Y.Z` |
| no tag `vX.Y.Z` | `rehearsal-vX.Y.Z`. The other one is left from a build whose tag was deleted |
| the tag, and no release that is out | none: they stop. The build still runs, or it failed, and nobody can say which image is meant |

In the last case wait for the release, or delete the tag
(["When the build of a tag failed"](#when-the-build-of-a-tag-failed)). To test the image of that build all the same,
give `vm-test.yaml` its digest as `candidate_digest`, or give `lab.yaml` a graph that has it as `graph`.

### A branch with an older build

A branch that starts at a tag, as the one of [an urgent patch](#an-urgent-patch-of-the-stream-before-it) or of
[an exit patch](#an-exit-patch), has the build of that tag. When it has no `bootc/upgrade/not-released.sh`, a rehearsal
on it pushes `vX.Y.Z`, the name of the release, and no job asks whether the release is out. So pick the merge
that brought this file, before the rehearsal:

```bash
git fetch origin
git log --merges --first-parent --format='%H %s' origin/main -- bootc/upgrade/not-released.sh | tail -1
git cherry-pick -x -m 1 <that commit>
```

When it does not apply, as on an old stream, never start a job of any run of that branch or of its tag again
by itself, and delete the runs of the rehearsal before you push the tag.

## When the upload of a release stalls

The step that uploads the assets of a release can stall in the middle. The steps that
write to a GitHub release have a timeout of 30 minutes, so the job fails and does not
wait for hours.

Nothing was published: every release, a rehearsal too, is a draft until all its
files are there with the right sha256. Re-run the failed jobs of the run. The re-run
first deletes from the draft the assets that did not finish uploading (GitHub keeps
them in the state `starter`, and refuses a new upload with the same name) and those
that are not the file of this build. Then it uploads what is missing.
`bootc/upgrade/clear-stale-assets.sh <version>` is that first step, and it can be
run by hand. It never touches a published release.

The run keeps the ISOs for 3 days. After that choose "Re-run all jobs": it builds the
image and the ISOs again, which is allowed as long as nothing was published.

GitHub makes the sha256 of a file after its upload. The job waits 12 minutes for it.
When it stops with "GitHub has no sha256 yet", the files are there: do not delete the
draft, and re-run the failed jobs later.

## An older release has another image

The image of a release never changes once nodes can get it. The upgrade graph has its digest, and the
build of each release, with an image or without, checks this before it publishes anything:

- An older release has the image that the graph of the Latest release gives it. If not, the build is red:
  `v2.9.0: its image is sha256:..., and the graph of the release before gave nodes sha256:...`.
  A release that never was Latest is not in that graph, so nothing compares its image.
- The tag of the release that is built names the image that its own run pushed and tested. If not:
  `v2.9.1: indexDigest is sha256:..., the registry has sha256:... for ghcr.io/gpillon/k4all-bootc:v2.9.1`.

In both cases somebody pushed over the tag. Only the build of the tag `vX.Y.Z` pushes under that name, and
only before the release is out. So look for a push by hand, and for a job that was started again in one of
these two:

- the run of a tag that was deleted (["When the build of a tag failed"](#when-the-build-of-a-tag-failed));
- a run of ["a branch with an older build"](#a-branch-with-an-older-build).

Then put the right image back, with a token that may write the package, and re-run the failed jobs:

```bash
V=vX.Y.Z             # the release that the error names
OLD=sha256:...       # the right image: the digest after "gave nodes", or after "indexDigest is"
IMAGE=ghcr.io/gpillon/k4all-bootc
skopeo copy --all --preserve-digests "docker://$IMAGE@$OLD" "docker://$IMAGE:$V"
```

When the new image is meant, say so in the entry of that release in `bootc/upgrade/releases.yaml`:

```yaml
  - version: v2.9.0
    indexDigest: sha256:...      # the new image
```

The build of a tag reads this file of its own commit, so to start its jobs again changes nothing. Merge the
entry first. Then delete the tag of the red build, and tag the new commit: see
["When the build of a tag failed"](#when-the-build-of-a-tag-failed).

Nodes that go to v2.9.0 from then on get the new one. A node that runs v2.9.0 keeps the image that it has,
and nothing tells it that there is another.
