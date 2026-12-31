# Work for a later release

How a change is prepared while other releases go out before it: where it waits, what may be on `main` before which tag, and what goes into which text. The way of a change into a release is in [how-k4all-is-built.md](../how-k4all-is-built.md#how-a-change-gets-into-a-release), and the rules for a pull request are in [CONTRIBUTING.md](../../CONTRIBUTING.md).

**The one rule behind all of this:** a release is cut from `main`, and ships what `main` has at its tag. So a change that is not for the next release is not on `main` yet. It waits as a draft.

## From the idea to the draft

1. **The issue** says what is wrong and for whom: [issue-tracker.md](issue-tracker.md), with a [triage label](triage-labels.md).
2. **Its card in the [GitHub Project](https://github.com/users/gpillon/projects/7)** says when. This is the one place for plans, so read it before you begin, and change the card when the plan changes. New issues and pull requests come in by themselves within some hours, as `Inbox`. [What the sync writes](../release-automation.md#the-workflows) is little, and the rest is yours:

   | Field | It says |
   |---|---|
   | `Release` | the release that ships it. "Ready to ship" and "Done" come from this field, so it has to be right |
   | `Status` | `Ready`, `In progress`, `Waiting` for something else, or `Waiting on owner` for an answer |
   | `Waits for` | that something: a tag, a pull request, a question |
   | `Area`, `Followed by`, the dates | where it belongs, who looks after it, when |

   `gh project field-list 7 --owner gpillon` shows the values. The Project is public, and so is every issue: nothing about somebody's cluster, and no security hole that is not public.
3. **The branch** starts at `origin/main`, and the pull request goes to `main`, as a **draft**. Its first line says for which release it is and after which tag it may be merged. The checks run on a draft too.
4. **The [change fragment](../../CONTRIBUTING.md#change-fragments)** comes right after, because its name is the number of the pull request. `class` and `preReboot` decide what the change holds up: [below](#what-may-not-be-on-main-yet). When the class is not clear, take the later one. A security repair has `hideUntilRelease: true`.
5. **The tests**: [those of your machine](../../CONTRIBUTING.md#run-the-tests-on-your-machine), with none skipped. What only a node or several nodes show goes through [a rehearsal](../releasing.md#rehearsing-a-release), on a branch `test/vX.Y.Z`. In the pull request, say what was seen and what was not.

## What may not be on main yet

| On `main`, and in no release | What it holds up | Merge it |
|---|---|---|
| `class: cluster` | nothing | at any time |
| `class: node`, only the host | nothing. The next node patch ships it, whichever that is | when the next node patch may have it |
| `class: node`, with a change of the release manifest | **every cluster patch**, a person's too | after the tag of the last cluster patch before that node patch. Better after its tests: while it waits here, a repair of that release cannot be a cluster patch |
| `class: minor`, only the host | every node patch from `main` | after the tag of the last node patch of the stream |
| `class: minor`, with a change of the release manifest | every patch from `main` | after the tag of the last patch of the stream |

- **While a release pull request is open**, merge nothing that ships: its notes would not have it.
- **Split a pull request** that changes the release manifest and the host, when the first part can go out alone.
- **Collect the changes with `preReboot: true` in one node patch.** The release after such a node patch accepts no older one, so each of them is a stop for every node.
- **An urgent patch after a `class: minor` came in** has to come from a branch, with a lot of work by hand: [When the build of a tag failed](../releasing.md#when-the-build-of-a-tag-failed), under "An urgent patch".
- `classify` says what `main` holds up now: [release-manual.md](release-manual.md#which-kind-of-release).

**Names that stop the automation.** These hold every automatic cut, and turn it red after some time:

- a branch `release/vX.Y.Z` or `release-vX.Y.Z` with a commit of its own;
- a pull request into `main` that adds a version to `releases.yaml`, a draft too;
- the tag of a rehearsal, `vX.Y.Z-rc.N`.

So make them only for the release that is next, and add the entry last. A branch `next/…` or `test/…` holds nothing.

**The order**, when several releases are planned: the cluster patches first, then the node patch with the changes of class `node`, then the next cluster patches, and the minor after the last patch. A repair goes into the nearest release that can have it.

## A joined branch

When many drafts wait for the same release, they are joined in one branch, `next/vX.Y.Z`. Each draft is green alone, and two of them can still break each other without a conflict in git. In the joined branch each conflict is solved once, the whole test suite and the rehearsal see the sum, and `main` stays free for the releases before.

1. **Start it at `origin/main`**, and open one draft from it into `main`. Its text has the number of each pull request inside, and a line `Closes #…` for each issue.
2. **Join with a merge commit**, not with a squash and not with a rebase:

   ```bash
   git fetch origin && git switch next/vX.Y.Z
   git merge --no-ff -m "Merge #123 (what it is) into next/vX.Y.Z" origin/its-branch
   ```

   What is pushed to that branch later comes in with a second merge, and the solved conflicts stay solved. Take `origin/main` in the same way, often.
3. **A repair of one change goes into its own branch**, and is joined again. Only what the sum needs is a commit of the joined branch.
4. **The fragments of all of them stay.** The joined pull request has one of its own, with the latest class of those inside: `classify` counts it like that, and is red when it says `cluster` and one inside does not.
5. **A change for a still later release stays out**, also when it is written on top of this branch.
6. **Merge it when the table above allows it**, so after the tag of the release before, and with a merge commit. First give each pull request inside that is still open and has another base the base `main`: `gh pr edit 123 --base main`. GitHub then shows each as merged by itself, because `main` has its commits. Look that it did, and close the issues that stayed open.

## The operator, the consoles and the Headlamp pages

They have versions of their own, and [a repair there reaches nobody by itself](../how-k4all-is-built.md#what-comes-from-other-repositories). The order is always: its own release first, then the pull request here that moves the version, then the release of k4all.

- **A final tag of [k4all-operator](https://github.com/gpillon/k4all-operator) is a release for everybody**, and is cut from its `main`. So what needs a later k4all waits there as a draft too, or in a joined branch of that repository. A test build has the tag `vX.Y.Z-alpha.N`, and only [a rehearsal](../releasing.md#a-rehearsal-with-a-test-build) may pin it.
- **The pull request with a new operator** moves its two pins, `k4all-operator` and `k4all-metadata`, and takes the new ClusterConfig CRD for the tests of the installer. The [steps for a test build](../releasing.md#a-rehearsal-with-a-test-build) say where. When its `install.yaml` does not name the images that it starts by itself, `moreImages` in `bump-policy.yaml` has to.
- **Its class** is `cluster`, unless it needs a new node image or changes [the settings of Cilium](../../CONTRIBUTING.md#change-fragments): then it is `node`.
- **It may wait on `main`** for the next release, which then names it in its `notes`. But while `releases.yaml` lists a release without a tag, `main` pins the operator that this one names, and no other.
- **No version ever goes back**, also not after a failed release: [ADR-0010](../adr/0010-releases-come-from-main-in-version-order.md).
- **The k4all pages in Headlamp** have the tag `headlamp-plugin-vX.Y.Z` here: [Release flow](../../headlamp-plugin/DISTRIBUTION.md#release-flow). A page that needs a new field of the operator ships with that operator.

## Which text goes where

| You want to say | Write it |
|---|---|
| how k4all works from this change on | in its page in `docs/`, in the same pull request. `docs/` on `main` is the text of the next release, so a page about a later one waits with its change. "From vX.Y.Z" is right only while the plan is: look again when the release is cut |
| the same for a release that is out | in `docs/errata/`: [documentation-site.md](../documentation-site.md#correcting-a-release-that-is-out) |
| what is new, in one sentence | in `summary` of the change fragment |
| what people have to do before or after the update | in [the release notes](../release-notes/README.md), with the release. Until then in the text of the pull request, where whoever cuts the release finds it |
| a new page | in `docs/`, with its line in [`docs-site/pages.yaml`](../../docs-site/pages.yaml) and in [docs/README.md](../README.md) |
| a new word | in [GLOSSARY.md](../../GLOSSARY.md) |
| what was tried, and what came out | in the pull request. A page says how it is, and never how it came to be |

**A decision gets an [ADR](../adr)** when it is hard to take back, looks strange without its reason, and had a real other way. It goes in with the change, or before it. Take the next free number, and look into the open pull requests too, because a draft can have it already: `gh pr list --search "adr in:title"` finds most. A decision that changes gets an amendment in its own file. What an ADR says already is not decided again in a pull request: [domain.md](domain.md#flag-adr-conflicts).
