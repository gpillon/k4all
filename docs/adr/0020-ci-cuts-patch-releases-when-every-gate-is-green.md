# CI cuts patch releases when every gate is green

Until v2.8.1 a person made every release: the entry in `releases.yaml`, the notes, the
tag. The versions of our components get a fix nearly every week, so either somebody
spends days on small releases, or the fixes wait. The release automation
([#230](https://github.com/gpillon/k4all/issues/230)) already moves the pins that have an
in-line update, merges that pull request, tests a published release in the lab and
promotes it. The step in the middle was still a person's: to make the release.

From now on the release automation cuts patch releases by itself. The cluster track cuts
the cluster patches ([#257](https://github.com/gpillon/k4all/issues/257)), and the node
track will cut the node patches the same way. A minor stays a person's decision.

- **A release is cut only when every gate says yes.** Every change since the last release
  has a class, and none needs a node patch or a minor. No other release is on its way or
  being made. The required checks of `main` are green. A fact that cannot be read is a no.
- **A person's release goes first.** A tag, a rehearsal, a draft, an open release pull
  request, a release branch or an entry that is not the bot's holds the track. It never
  changes or closes any of them.
- **The files of the release go to `main` through a pull request.** The bot opens a second
  one, after the one with the pins. It has three files: the graph entry, the notes and the
  row in the table of releases. See below for the reason.
- **Nothing is remembered between two runs.** The three files are made from `main` and from
  upstream's facts, and the same facts give the same bytes. So one question is enough: does
  `main` have the files that the planner would write now? If not, the bot makes them. If yes,
  only the tag is missing. A run that stopped at any point is finished by the next one.
- **What is tagged is what the notes describe.** The tag goes on the merge of the release
  pull request, and only when that merge has exactly the content that was judged. When a
  change came to `main` in between, there is no tag, and the files are made again.
- **The job with the bot's key believes no other job.** It asks the same questions again,
  with the scripts of `main`, before the merge and before the tag. It never renders
  upstream's charts: the job that does has no key. For the notes it knows only the tree of
  the merge that the other job judged, and it wants that tree and no other one.
- **One switch, off by default.** `autoCut` in `bootc/upgrade/bump-policy.yaml` is
  `report-only`, and each run only says what it would cut. A change of it is a pull request
  that a person merges. A dispatch is a dry run unless somebody says otherwise, and a dry run
  writes nothing at all, the pull request with the pins included.
- **A cut is not a promotion.** The tag makes a prerelease. No cluster takes it by itself
  before it passes the lab and the other checks, and is promoted.

## Why a second pull request

The build of a tag reads `releases.yaml` and the notes from the commit of the tag. So they
must be on `main` before the tag. `main` takes changes only through pull requests with
green checks, and that rule holds for the bot too.

The files cannot be in the pull request with the pins either. That one waits for days when a
person stops it, and other changes come to `main` meanwhile. The notes would then miss them.
And a release often ships only what people merged, when there is no pin to move.

## Considered options

- The bot pushes the release commit to `main`, with an exception in the ruleset. Rejected.
  The exception would hold for everything that has the bot's key, and the required checks
  would not run on the commit that ships.
- The tag on a commit next to `main`, with the entry only there. Rejected. The build refuses
  a tag that is not on `main`, and the next release would not know the entry
  ([ADR-0010](0010-releases-come-from-main-in-version-order.md)).
- The release files in the pull request with the pins. Rejected for the reasons above.
- A file or a label that says how far a run came. Rejected. It can be wrong after a run that
  died, and somebody would have to repair it. `main` and the tags are the state.
- The tag from the run of the release pull request's merge, in a workflow of its own.
  Rejected. The reasons for a yes would be in one run and the tag in another one, and a
  merge by anybody could start it.

## Consequences

- Each automatic patch makes two pull requests, and the checks run twice. A run takes about
  an hour, most of it waiting.
- `main` can have the entry of a release that has no tag yet, after a run that stopped. The
  next run of the track makes the tag. Until then the run's issue says so.
- Whoever changes one of the three files, or puts a commit on `bot/release`, takes the
  release over from the bot, and tags it.
- `main` can pin an operator that no release has brought to the clusters yet. The release that
  ships it has to name it, and `next-release` checks that. Before, the pin and the release had
  to come in one pull request, so no release could be cut from it by itself.
- A release that failed and was given up holds the track until its entry says which release
  follows it. A person writes that, because only a person knows whether the failure is
  repaired.

This builds on [ADR-0012](0012-patches-are-cluster-or-node-patches.md), which says what a
patch is and what tests it, and on
[ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md).
