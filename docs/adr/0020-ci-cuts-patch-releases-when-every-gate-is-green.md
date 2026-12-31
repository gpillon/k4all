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
  changes or closes any of them. But nothing holds it in silence for ever: after 8 days, or
  after four weeks for a branch or a draft, the run is red. So it is after two weeks when a
  person stopped the bot's own pull request. Only who can write to the repository can hold
  it: a pull request from a fork never does.
- **The files of the release go to `main` through a pull request.** The bot opens a second
  one, after the one with the pins. It has three files: the graph entry, the notes and the
  row in the table of releases. See below for the reason.
- **Nothing is remembered between two runs.** The three files are made from `main` and from
  upstream's facts, and the same facts give the same bytes. So one question is enough: does
  `main` have the files that the planner would write now? If not, the bot makes them. If yes,
  only the tag is missing. A run that stopped at any point is finished by the next one.
- **What is tagged is what the notes describe.** The tag goes on the merge of the release
  pull request, and only when the entry and the notes there are the ones of all that `main`
  ships at that moment. When a change that ships came to `main` in between, there is no tag,
  and the files are made again. A change that ships nothing does not stop the release: `main`
  moves many times a day.
- **The jobs with the bot's key run only `main`'s scripts, and believe no other job.** The job
  that writes the notes renders upstream's charts, so it has no key, and what it says may be
  wrong. The first job with a key asks GitHub, before it makes a token and before it has any
  file of the repository, whether the switch is on and whether the commit of the files is on
  `main`. The last one asks all the questions again before the merge and before the tag, and
  makes the files again. One thing it cannot make: the two sections of the notes on versions
  and images, which need the charts. It knows only their sha256, from the job that made them
  a second time. So a bad chart that takes over both jobs can put a wrong text into these two
  sections of a release. With one of them it can make the run red, or put wrong files into a
  pull request that the bot then does not merge. It can also upload a verdict in the name of
  another job. The issue of the track then misses a reason, but the run is red all the same.
- **"Only `main`'s scripts" depends on how an artifact is unpacked.** Two jobs with the key unpack an
  artifact of a job that rendered charts. `actions/download-artifact` before v7.0.0 let such an
  archive write outside of its folder, over the scripts of `main`. So the action is pinned by
  its commit to a version that does not, the archive goes to a folder outside of the checkout,
  and a unit test (`test_artifact_pins.py`) refuses another version or a tag.
- **One switch, off by default.** `autoCut` in `bootc/upgrade/bump-policy.yaml` is
  `report-only`, and each run only says what it would cut. A change of it is a pull request
  that a person merges. The bot reads it on `main` each time before it writes. A dispatch is
  a dry run unless somebody says otherwise, and a dry run writes nothing at all, the pull
  request with the pins included.
- **A cut is not a promotion.** The tag makes a prerelease. No cluster takes it by itself
  before it passes the lab and the other checks, and is promoted.

## What is different for a node patch

The node track ([#263](https://github.com/gpillon/k4all/issues/263)) uses the same steps and the same code. Three things
differ, each because of what a node patch is:

- **The tag is judged against `main` right before the merge, not against `main` of today.** The pull request takes out
  the change fragments of what it ships, so after the merge nobody can make its files again. The merge is what the tag
  ships, so what came to `main` later is no reason against it.
- **Its own build has to be green too.** The required checks install no image. The build of the branch does, and the
  bot reads its result and its VM tests by the commit of the pull request.
- **The list of Fedora's packages is not made again.** It is of the newest image of `main`, which another build can
  replace at any time, and the image of the release is built later still. The bot looks only at its form.

With `nodeTrack: pull-request` a person merges and tags, as for a minor.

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
- `main` can have the entry of a release that has no tag yet: after a run that stopped, after
  a person merged the bot's pull request, or when the switch went off after the merge. The
  next run of the track makes the tag. Until then the track is red and its issue says so,
  with the command that starts it. That is also so when the person merges while the run looks.
  There is one exception: a person who merges the pull request after the run has ended gets no
  message. The next run then makes the tag, or says why not.
- Whoever changes the entry or the notes, or puts a commit on the open release pull request,
  takes the release over from the bot, and tags it. The track is red until then, because that person may
  not know it. A squash that names a co-author counts as that person's. The row in the table of
  `docs/upgrades.md` is always the bot's: a release that it cuts has the row as the planner
  writes it.
- `main` can pin an operator that no release has brought to the clusters yet. The release that
  ships it has to name it, and `next-release` checks that. Before, the pin and the release had
  to come in one pull request, so no release could be cut from it by itself.
- A release that failed and is blocked holds the track until its entry says which release
  follows it. A person writes that, because only a person knows whether the failure is
  repaired.
- A patch that was Latest and was taken back holds the track until a newer release is Latest.
  A person makes that one, and so says that `main` has the repair. `fixedBy` cannot say it:
  it also says that no cluster has the release, and then a component may go back. And the
  notes of the bot compare with the Latest release, so they say nothing to a cluster that runs
  the one that was taken back. A Latest release that `main` blocks holds the track too: nobody
  took it back, and the next number would have the same content.

This builds on [ADR-0012](0012-patches-are-cluster-or-node-patches.md), which says what a
patch is and what tests it, and on
[ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md).
