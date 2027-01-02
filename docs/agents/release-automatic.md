# Releases with nobody there

What happens by itself, what turns it on, what an agent leaves alone, how it is stopped, and how to see where it stands. The days and hours of every job are in [A normal week](../releasing.md#a-normal-week), and what each workflow may do is in [release-automation.md](../release-automation.md). Cutting a release yourself: [release-manual.md](release-manual.md).

## The chain

Each link starts the next one. Nothing in it looks at the hour, and all days are in UTC.

1. **A release begins** in one of three ways, and each has a switch. The [cluster track](../releasing.md#the-cluster-track-cuts-a-cluster-patch) cuts a cluster patch on a Monday, the [node track](../releasing.md#the-node-track-prepares-a-node-patch) prepares the node patch of the quarter on a Monday of its first month, and [the bot prepares a minor](../releasing.md#the-bot-prepares-a-minor) on the second of a month, when Kubernetes or Fedora is near its end of life. A person can begin one at any time, and that one goes first.
2. **The tag starts the build**, which publishes a candidate and tests its files.
3. **The end of that build starts the lab** (`lab-candidate.yaml`). It waits for the test, and starts the next one after a green end: a release that changes something about Cilium needs two, a minor three. When no lab was on, the clock tries again every three hours. After a test that failed it starts nothing.
4. **Thursday promotes** a patch that is a day old and has every check green. A minor waits for [a person's click](../releasing.md#approving-a-minor) instead.
5. **Clusters take it** in their own window, by default in the night to Saturday.

**The first link after a tag needs no switch.** With every switch on `report-only`, steps 2 to 5 still run for each tag that somebody pushes.

## The clock

- **GitHub is hours late.** A run comes some hours after the time in its workflow as a rule, sometimes on the next day, and now and then not at all. So a job that is not there at its time is no fault, and no reason to start it by hand. [GitHub's clock](../release-automation.md#githubs-clock) has a table: what a run that is left out costs, and what a second one does.
- **The cluster track works in even ISO weeks.** Its workflow starts each Monday, and a run in an odd week ends green and did nothing. `date -u +%V` prints the week. After a year with 53 weeks two odd weeks follow each other, so it then pauses for three weeks.
- **A run of the clock does nothing when its work is done.** Green says that nothing is wrong, not that something was released: read the summary.
- **"Re-run" of an old run merges, tags and promotes nothing.** Start the workflow again in its place.

## The switches

In [`bump-policy.yaml`](../../bootc/upgrade/bump-policy.yaml), with a comment at each. The value on `main` counts, and the bot reads it again right before it writes. To see all of them:

```bash
git fetch origin main && git show origin/main:bootc/upgrade/bump-policy.yaml | grep -E '^[a-zA-Z]+: [a-z-]+$'
```

`report-only` is off for each: the run says what it would do, and changes nothing.

| Switch | On | Then the bot | It needs | What is left for a person |
|---|---|---|---|---|
| `autoMerge` | `bot-owned` | merges its pull request with the small updates | | [one that it may not merge](../../CONTRIBUTING.md#when-the-release-bot-merges-by-itself) |
| `autoCut` | `cluster-patch` | opens the release pull request of a cluster patch, merges it and tags it | `autoMerge` on, else a test is red | nothing |
| `nodeTrack` | `pull-request` | opens the pull request of the node patch, and builds its branch | | the merge and the tag |
| | `node-patch` | also merges and tags it | | nothing |
| `criticalAdvisories` | `node-track` | starts the node track for a critical advisory | `nodeTrack` on, else nothing comes of it | what `nodeTrack` leaves |
| `minorRelease` | `pull-request` | opens the pull request of a minor, and tests it | | the merge, the tag and the approval |
| `updateAnswers` | `merge` | writes the answers "Later" and "No" into `holds.yaml` | | |
| `readyUpdates` | `pull-requests` | opens a pull request for each bigger update | `updateAnswers` on first | each answer |

A switch is the maintainer's. [Before a switch is turned on](../releasing.md#before-a-switch-is-turned-on) says what has to be seen first. An agent can collect that, and prepare the pull request.

## What an agent leaves alone

- **The branches of the bot** (`bot/…`) and their pull requests. One commit of yours, or the button "Update branch", takes the pull request away from the bot: [Your commit on a branch of the bot](../../CONTRIBUTING.md#your-commit-on-a-branch-of-the-bot). A merge of it is a decision, so ask.
- **A start with `-f dry_run=false`.** Without it, each workflow that has this input makes a dry run, which writes nothing and is free at any time. `release-watch.yaml` and `approval.yaml` have no such input: a start of them is a real one.
- **A request of `approval.yaml`.** It is answered by a person's own click.
- **`lab.yaml` for a candidate** that waits or is being tested. A second run counts in the place of the first one, and the lab does one job at a time. A run of your own, on a branch, takes that time too: look first whether a candidate needs the lab.
- **The branches `history` and `docs-site`**, the files `promotion-….json` and `check-result-…`, and the files of a release that is out.
- **The issues with the label `ready-for-human`.** Their next good run closes them. Repair the reason, in a pull request, and do not close the issue.

While a release is on its way, also mind what you merge: [future-releases.md](future-releases.md#what-may-not-be-on-main-yet).

## How to stop it

**The promotion is the only step that clusters see**, so that is the one to stop when something looks wrong. Tell the maintainer at once, with what you saw and the command. [How to stop it](../releasing.md#how-to-stop-it) has a row for each part. The three that matter most:

| To stop | The way |
|---|---|
| one pull request of the bot | the label `hold`. It costs nothing and is easy to take back, so an agent may do it when in doubt, and says so |
| every promotion | `gh workflow disable promotion.yaml`, then cancel the runs, the one that waits first. For the maintainer to decide, or to have allowed before |
| a release that is Latest | not here: [Taking a release back](../releasing.md#taking-a-release-back) |

To keep the tracks from cutting while you prepare a release, nothing has to be turned off: a branch `release/vX.Y.Z` with a commit of its own holds them. It does not hold the merge of the small updates.

## Where it stands

| You want to know | Look at |
|---|---|
| whether something needs a person | [the status page](https://gpillon.github.io/k4all/releases/), and `gh issue list --label ready-for-human` |
| which release waits, and for what | `gh release list --limit 5`: "Pre-release" with a final number is a candidate. Then a dry run of the promotion: `gh workflow run promotion.yaml -f version=vX.Y.Z` |
| what the next cluster patch would have, or why none is cut | the page "Releases" of the status page, "In preparation". Newer: a dry run, `gh workflow run cluster-track.yaml` |
| whether another release is in the way now | `in-flight`: [release-manual.md](release-manual.md#which-kind-of-release) |
| what a job did | `gh run list --workflow <file> --limit 5`, then the summary of the run on its page. "dry run" in the name of a track's run: it did nothing |
| what happened before | [the history](../release-history.md) |

The status page is made after most runs, and says itself when it is out of date. It tells of a job that did not run for most of them, [not for all](../release-automation.md#the-workflows).
