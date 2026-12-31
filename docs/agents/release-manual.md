# Cutting a release by hand

How an agent makes a release of k4all itself: which kind, which steps in which order, what to look at after each, and where to stop and ask. [releasing.md](../releasing.md) has the details and the commands, and this page says where. What goes on by itself is in [release-automatic.md](release-automatic.md).

## Before you start

- **Have a maintainer's word for this release.** The tag is the last step that needs one for a patch: its build publishes the release, the lab tests it, and a green patch becomes Latest on the next Thursday, with nobody asked.
- **GitHub does not tell you from the maintainer.** With that person's login, `gh` lets you do everything below. So the limits here are yours to keep.
- **Work in a checkout of `main` as it is on GitHub**, with the whole history and all tags: `git fetch origin --tags && git switch --detach origin/main`. The answers below are about the commit that is checked out.

## What only the maintainer decides

Prepare it, say what you found, and wait for the answer:

- **Latest on another day than the clock's**: `promotion.yaml` with `-f dry_run=false`. A dry run is always free.
- **A minor**: whether there is one, its tag, and its approval. No agent ever answers [the request for the approval](../releasing.md#approving-a-minor), whatever it may do elsewhere.
- **The yes for a patch that waits for a person**: the first one after a release that was taken back, and one of an older stream.
- **[Taking a release back](../releasing.md#taking-a-release-back)** and **[giving up a minor](../releasing.md#giving-up-a-minor)**. When a release that is Latest looks bad, say so at once, with the first command of that section ready.
- **The switches** in `bump-policy.yaml`, turning a workflow off or on, and [the settings on GitHub](../release-automation.md#what-it-needs-on-github): rules, environments and secrets.

## Which kind of release

What the three kinds are: [how-k4all-is-built.md](../how-k4all-is-built.md#how-a-change-gets-into-a-release). What `main` has decides which one is possible. These commands only read. They need `gh` and `jq`, and take some minutes:

```bash
FACTS="$(mktemp -d)"; NOW="$(date -u +%FT%TZ)"
bash bootc/upgrade/cut-facts.sh "$FACTS"
python3 bootc/upgrade/release-planner.py in-flight --facts "$FACTS" --now "$NOW"
python3 bootc/upgrade/release-planner.py classify --track cluster --facts "$FACTS" --today "${NOW%T*}"
python3 bootc/upgrade/release-planner.py classify --track node --facts "$FACTS" --today "${NOW%T*}"
```

1. **`in-flight`: is another release on its way?** Exit 0: no. Exit 3: yes, and it says what. Then the new one waits or takes that one over: [One candidate at a time](../releasing.md#one-candidate-at-a-time). Only an urgent release takes over. Exit 1: a person has to look first, or a fact is missing.
2. **`classify`: what would `main` ship?** Go by the exit code and the fields:

| Answer | What it means |
|---|---|
| cluster track, exit 0, `class` is `cluster` | A **cluster patch** can ship what is in `included`. What is in `later` stays behind, for a node patch or a minor |
| cluster track, exit 0, `class` is `null` | A cluster patch has nothing to ship |
| cluster track, exit 3 | No cluster patch: `waitsFor`, `onItsWay` or `gaveUp` says why |
| node track, `class` is `node` | A **node patch** ships all of `included`, also what earlier cluster patches brought |
| node track, `class` is `minor` | No node patch from `main`: the next release with an image is a **minor**. Ask |
| either, exit 1 | Red. Repair it first, mostly [a change fragment](../../CONTRIBUTING.md#change-fragments) that is missing or wrong |

When both patches are possible, take the cluster patch, unless something in `later` cannot wait: it reboots no node.

## The steps

**1. The pull request**, from a branch `release/vX.Y.Z`. From its first commit on, the automation cuts no release of its own. It can still merge its pull request with the small updates, and the label `hold` on that one stops it.

| It has | Cluster patch | Node patch, minor |
|---|---|---|
| the entry in `releases.yaml` | in `clusterPatches` | in `releases`. A minor has `kind: minor`. `minFrom` moves after a change with `preReboot: true`: [ADR-0012](../adr/0012-patches-are-cluster-or-node-patches.md) |
| [the notes](../release-notes/README.md), and the row in the table of [upgrades.md](../upgrades.md#versions-minor-and-patch) | yes | yes |
| the change fragments | all stay | those that it ships go: [CONTRIBUTING.md](../../CONTRIBUTING.md#change-fragments) |
| the accepted CRD changes | none | only for a minor: [CONTRIBUTING.md](../../CONTRIBUTING.md#crd-changes-in-a-minor) |
| a first version of all this | `release-planner.py entry`: [the commands](../releasing.md#the-cluster-track-cuts-a-cluster-patch) | a dry run of [the node track](../releasing.md#the-node-track-prepares-a-node-patch) or of [the minor release](../releasing.md#the-bot-prepares-a-minor) shows it, when nothing is in its way |

The `notes` of the entry name the k4all-operator that `main` pins. In the pull request say what was tested, and what nobody has seen yet. What only a VM or the lab can show goes through [a rehearsal](../releasing.md#rehearsing-a-release) first, and nothing of that may be left when you tag.

*Look at:* the required checks, and `next-release` and `change-fragment` too. `main` does not require these two, and the build of the tag stops for the first one.

**2. The tag**, on the merge of that pull request and not on a commit of its branch: else the promotion waits for a person. Tag soon after the merge.

```bash
V=vX.Y.Z; PR=123      # the release, and its pull request
git fetch origin main --tags
M="$(gh pr view "$PR" --json mergeCommit --jq .mergeCommit.oid)"
git log --first-parent --format=%H origin/main | grep -x "$M" \
  && git tag -a "$V" "$M" -m "$V" && git push origin "refs/tags/$V"
```

*Look at:* the run that the tag starts: `gh run list --workflow build.yaml --branch "$V"`. Its first job, `version`, says after some minutes whether this release may be built at all.

**3. The build.** What it does: [a cluster patch](../releasing.md#cutting-a-cluster-patch), from step 3; [a node patch or a minor](../releasing.md#cutting-a-node-patch-or-a-minor), from step 3.

*Look at:* the whole run is green, with the jobs `published-…` and `check-results`. `gh release view "$V" --json isDraft,isPrerelease` says `false` and `true`. That is a **candidate**, and no cluster takes it by itself.

**4. The lab.** It starts by itself after the build, and again when no lab was on. A release that changes something about Cilium gets two tests, a minor three. Start one by hand only with the inputs that releasing.md gives: no other run counts.

*Look at:* `gh run list --workflow lab.yaml`, for `Lab: sync of vX.Y.Z` or `Lab: hop of vX.Y.Z`. [What a WARN means](../lab-tests.md#what-a-warn-means-for-a-release), and what the lab does not have.

**5. The promotion.** Ask what is still missing: `gh workflow run promotion.yaml -f version="$V"`. It changes nothing. Read the lines of its summary, not its colour. When all is green, Thursday does the rest, or the maintainer says "now". Before that, look at [the hours in which clusters update](../releasing.md#cutting-a-cluster-patch), in step 7.

*Look at:* both commands of the same step 7, point 5: which release is Latest, and the graph that nodes download. Then the text of the release says "What was tested". In the [Project](https://github.com/users/gpillon/projects/7) what it shipped goes to `Done` by itself.

## When something is red

| What is red | First |
|---|---|
| the job `version` | Read its message: mostly another release waits, and nothing is wrong with this one |
| another job, and nothing is published | Read why. A flake: re-run the failed jobs. A fault: [When the build of a tag failed](../releasing.md#when-the-build-of-a-tag-failed). Delete a tag only with the commands there: they refuse when something was published |
| a test of the published files | `refused download` or a flake: re-run the failed jobs. A fault: the next release repairs it, with `fixedBy`: [One candidate at a time](../releasing.md#one-candidate-at-a-time). A minor is given up instead, and that is the maintainer's |
| the lab | Read the run: [when a test starts again](../lab-tests.md#the-lab-test-of-a-candidate), and when only a person can start it. A fault of the release: as in the row above |

Never delete a release that was published, or its tag, and never push an image or a file over one. Never start a job again in the run of a tag that was deleted. And no red check is made green by hand: when you think that a check is wrong, say so, and wait.
