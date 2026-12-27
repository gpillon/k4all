# A bad minor is given up, and the next minor number takes its place

A minor release is a mandatory stop
([ADR-0001](0001-minor-releases-are-mandatory-stops.md)), so a bad one cannot
be passed. Every published tool counts a blocked minor as a stop: with v2.9.0
blocked, no node of the 2.8 stream gets past it. A v2.9.1 that accepts nodes of
the 2.8 stream makes the whole graph invalid for every published tool. And the
2.8 stream itself is closed as soon as v2.9.0 is tagged, because releases come
from main in version order
([ADR-0010](0010-releases-come-from-main-in-version-order.md)). So one bad minor
stopped everything: the nodes, the fix of the minor, and an urgent fix for the
stream before it.

The way out is that the minor leaves the graph. A **given-up release** is an
entry that a person moved out of `releases` for good, into the list `givenUp` of
`releases.yaml`. Its number is never used again. The release that takes its
place is the next minor number: v2.10.0 after v2.9.0, never v2.9.1, because a
patch cannot change the Kubernetes minor.

An entry of `givenUp` has the version, the date, the reason in one sentence,
`wasLatest`, and `replacedBy` once there is a replacement. One more field,
`kubernetesGoesBack: true`, is only for a replacement with an older Kubernetes
minor (see "A node that runs the given-up minor"). `build-graph.py` copies the
list into the published graph. Published tools do not read it, and later tools can
use it for a better message.

## When a minor may be given up

| The minor | At once | It leaves `releases` |
|---|---|---|
| was never Latest | nothing: no node sees it, because nodes read the graph of the Latest release | at once, with no replacement |
| was Latest, even for an hour | the promotion is taken back, and the entry gets `blocked: true` | only in the pull request of its replacement |

- **Why a minor that was Latest waits for its replacement.** A node can have a
  saved plan that names it. A tool older than v2.8.3 does not judge a saved hop to
  a release that the graph does not list, so that node would still go to the bad
  release, and so would a node of any version that cannot read the published graph.
  While the entry is there and blocked, the tool does not start that hop.
- **When it is not sure, it was Latest.** A minor counts as never Latest only
  if it has no `promotion.json`, it is not Latest now, and the person who gives
  it up writes `wasLatest: false`. The record alone is not enough: a promotion
  by hand can be without it.
- **A good minor can be given up too,** when it still waits for its promotion and
  the stream before it needs an urgent fix that cannot wait. That costs its
  number and nothing else.
- **A person writes the entry.** The bot never gives up a minor. It says that
  one failed or waits, and what a person can do.
- The patches and cluster patches of the minor leave with it, in the same way.
- **A node patch can be given up too, but only when it was never Latest.** It is
  needed when the patch raised the Kubernetes version and the repair goes back:
  v2.8.5 brings 1.36.9 and fails, v2.8.6 wants 1.36.8 again. Published tools from
  v2.7.2 on compare each release with the one before it in the list, blocked or
  not, and refuse the whole graph. A node patch that was Latest stays listed and
  blocked, and its replacement keeps its Kubernetes version or a newer one.

## The older stream opens again

A minor closes the stream before it as soon as it has its tag, because only one
release at a time waits for its promotion. When it is given up, the stream is open
again: a v2.8.4 can follow the tag v2.9.0. A minor that was Latest and was taken back
keeps the stream closed until its replacement: some clusters have it already, and it
stays listed.

v2.8.4 is then built from a branch, like an exit patch (ADR-0010). The branch starts
at the tag of the Latest release and has the fix picked from main. Four rules hold for
it:

- **The fix is on main first.** The replacement is built from main later, so it
  has the fix too.
- **No pin of it is newer than main's.** The replacement syncs main's pins, and
  they must not go down. The operator has one line of releases of its own: if
  v2.8.4 needs a new one, it takes one of that line, which must then also support
  the Kubernetes minor of the 2.8 stream.
- **Its own `releases.yaml` has the minor in `givenUp`,** as main has
  it. A release publishes the graph of its own commit. Main lists v2.8.4 before
  the replacement is tagged.
- **It ships no change of `class: minor`.** Nobody can pick one from main, whether
  it changes the host or a component. The tag that the branch starts at can have
  some of the host too: when the Latest release is a cluster patch, its tag is on
  main, and its tree can have changes of the host that no image has shipped. An
  exit patch starts at the image release for that reason. v2.8.4 starts at the
  cluster patch all the same, because a branch is judged with the code of its own
  tree, and an old image release can lack these rules. So the check reads what came
  to main between the image release and the cluster patch, and refuses a change of
  the host with `class: minor` that nobody took back.

**The schedule never promotes v2.8.4. A person does,** also when every check is
green. The checks refuse what is certain. They cannot know why v2.9.0 was given up,
and git has only what people wrote: a commit that says "This reverts commit" can
leave a part, and a change can have no class. So the check says what to look at, and
the person who cut the patch by hand gives one more yes. All other patches go out by
the schedule. It takes only a release that surely comes from main: the list of
given-up releases can lack an entry, so the promotion also asks git whether the commit
of the tag is on main's own line, the first parents of main. A merge of a release branch
does not put it there. When it is not on that line, or nobody can tell, a person decides
too.

Unlike an exit patch, it may carry any fix and may sync its manifest. It is always
a node patch: the build refuses a cluster patch that is not cut from main, and
that stays so. The older stream stays open until the next minor is tagged, and opens
again when that one is given up too.

## What the replacement must hold

- **Its pins are not older than those of the given-up minor, if that was
  Latest.** The check of ADR-0010 then reads the manifest of the given-up minor
  too, as a release a cluster can come from. The lab also tests the hop from it,
  and a person starts that run, because the graph does not list the minor any
  more.
- **If the minor was never Latest, a component may go back.** Without this, a
  v2.9.0 that failed because of a new Cilium could not be replaced by a v2.10.0
  with the older one. The operator's own pin does not go back in either case: an
  older operator that finds newer migrations reconciles nothing.
- **Its `minFrom` is a release of the stream before the given-up minor.** The
  nodes of that stream then hop to it, and so do the nodes on the given-up one.
- **It takes over what the given-up minor had taken over.** If v2.9.0 had taken
  over the cluster patch v2.8.2, then v2.8.2 names v2.10.0 from now on, in the
  same pull request, and v2.10.0 must sync its manifest. Its own tests are enough,
  as for every release that takes over another. A v2.8.4 that comes first takes it
  over instead.

## A node that runs the given-up minor

It got there by hand, from the ISO, or while the minor was Latest. It stays as it
is: no tool downgrades, and the tool says that there is nothing to do. It gets no
fixes until the replacement is Latest, and then it hops to it like any other
node. The hop is a minor, so with `autoAllow: patch` a person asks for it. The
release and its images are never deleted, because such a node may need its image
again.

If the minor was never Latest, somebody who installed it by hand can meet a
replacement with an older component. The operator does not move a component back by
itself: the component is `Failed`, the sync does not finish, and the message names
the annotation that allows the step. After a given-up node patch, the node can
also get an older Kubernetes patch version. The tool does not refuse that hop, and
with `autoAllow: patch` it starts it by itself. From reading the code, the first
control plane node then keeps the newer control plane and gets the older kubelet.
Nobody has run it.

Kubernetes itself cannot go back a minor version. If v2.9.0 with 1.37 was never
Latest and v2.10.0 comes with 1.36 again, a cluster that somebody installed by hand
from v2.9.0 has to be installed again. To wait for a v2.11.0 with 1.37 does not
help, because v2.10.0 is a mandatory stop before it. The upgrade graph does not say
this. The tools of v2.8.2 and older plan the hop to v2.10.0 when a person asks for
it, and with `mode: auto` and `autoAllow: minor` they start it by themselves. The
tool of v2.8.3 and later refuses a hop to an older Kubernetes minor in its
preflight, before it drains the node, and every node that runs a given-up minor has
such a tool. In the mode `managed` the operator has drained the first node by then
([k4all-operator#227](https://github.com/gpillon/k4all-operator/issues/227)). The
text of the given-up release says it too. The person who makes such a replacement writes
`kubernetesGoesBack: true` into the entry of the given-up minor. Without it the
unit tests refuse a later release with an older Kubernetes minor. It goes only with
`wasLatest: false`: a minor that was Latest gets a replacement with its Kubernetes
minor or a newer one.

The person who gives the minor up also changes the text of its GitHub release, as
soon as the pull request is merged: the first lines say that it was given up, why,
and what a node on it does. They add the replacement to it when that is Latest.
The bot does not touch the text.

## Tried

On 2026-12-26, with the planners of all 23 published versions of `k4all-upgrade`
(v2.2.4 to v2.8.1) and with the three graph readers the operator has had (v0.5,
v0.7 and v0.8). All tools gave the same answer, and so did all readers, except
where the table says it:

| The graph | A node on v2.8.0 | A node on v2.9.0 |
|---|---|---|
| v2.9.0 given up | nothing to do | nothing to do |
| then v2.8.4 | goes to v2.8.4, also by itself | nothing to do |
| then v2.10.0 with `minFrom: v2.8.4` | v2.8.4, then v2.10.0 | goes to v2.10.0 |
| v2.9.0 blocked and still listed, and v2.8.4 (the tools could do it, the release planner does not build it) | goes to v2.8.4, also by itself | nothing to do |
| the same, and v2.10.0 | the tools refuse the graph, the readers find no path | the tools refuse the graph, the readers go to v2.10.0 |
| v2.9.0 given up, then v2.9.1 | the tools refuse the graph, the readers go to v2.9.1 | the same |
| v2.9.0 given up, then v2.8.4, v2.10.0 with 1.36 and v2.11.0 with 1.37 (the tools only) | v2.8.4, then v2.10.0, then v2.11.0 | goes to v2.10.0, which has the older Kubernetes, then to v2.11.0 |

A node patch that goes back to an older Kubernetes version, with the 23 tools only:

| The graph | A node on v2.8.0 |
|---|---|
| the bad patch blocked and still listed | 14 tools (v2.2.4 to v2.7.1) go to the new patch, 9 tools (v2.7.2 to v2.8.1) refuse the graph |
| the bad patch given up | all go to the new patch, also by themselves |

Not tried: a real node, the release job, the release bot, and a v2.8.4 built from a
branch.

## Considered options

- **Keep the minor listed and blocked, and add a field that lets a release pass
  it.** Rejected: published tools do not know the field and refuse the graph or
  find no path. It would help only nodes that already run a newer tool.
- **v2.9.1 as the replacement.** Rejected: every published tool refuses it as a
  patch, because it changes the Kubernetes minor, and as a minor, because its
  number is not X.Y.0.
- **Delete the tag and the release, and use the number again.** Rejected: a node
  that already runs the first v2.9.0 would count as up to date.
- **Build v2.8.4 from main, after a revert of what made v2.9.0 a minor.** It keeps
  the one line of releases, and every check of today works. Rejected: an urgent
  fix would carry everything else that went to main since v2.8.3, and somebody
  would revert a Kubernetes minor on main in a hurry, then bring it back. ADR-0010
  rejects branches for an older stream because the next stream's images lack the
  fixes and its pins can be older. Neither holds here: the next stream is not
  there yet. The build and the promotion accept a node release from a branch
  today, as they do for an exit patch.
- **Let the schedule promote v2.8.4 when nothing in it needs a look.** Rejected: to
  know that, the check has to read from the messages in git what people meant, and
  each such reading has a gap. A wrong one gives a change of a minor to every node of
  the stream, and nobody sees it. The case is rare, and one more yes costs little.
- **Let a minor that was Latest leave without a replacement.** Rejected for the
  saved plans above.

## Consequences

- `build-graph.py` has no network and refuses what the file alone shows: a number
  that is in both lists or used again, an entry with `wasLatest: true` and no
  `replacedBy`, and a `minFrom`, an `imageRelease` or a `takenOverBy` that names a
  given-up release.
- The unit tests refuse a release with an older Kubernetes minor than a given-up one had,
  unless that entry has `kubernetesGoesBack: true`, and they refuse this field
  together with `wasLatest: true`.
- The checks that read GitHub, before the build and in the pull request, refuse an
  entry with `wasLatest: false` for a release that has a `promotion.json` or is
  Latest.
- **A given-up release is never promoted and never tested again,** also when
  somebody runs the old build of its tag once more. That build has the
  `releases.yaml` of its own commit and does not know. So the promotion and the
  start of the lab, which run main's code, read main's `givenUp`.
- A check holds the rules for v2.8.4: its fix is on main, no pin is newer than
  main's, and no change that is known to be of `class: minor` goes out in it. The
  rest is for the person who promotes it.
- The pull request check that compares pins asks for the pins of a given-up
  release only with `wasLatest: true`, and always for the operator's.
- The rules "no release below the highest tag" and "Latest goes to the highest
  tag" do not count the tags of given-up releases.
- A given-up minor costs a number. It costs the nodes no extra reboot.
- Entering a stream at its latest patch, without the stop at X.Y.0
  ([#47](https://github.com/gpillon/k4all/issues/47)), is not part of this. It
  needs a field that the tools read.
- The list and its checks come with
  [#413](https://github.com/gpillon/k4all/issues/413), the part for a minor that
  was Latest with [#75](https://github.com/gpillon/k4all/issues/75). Both are
  needed before v2.9.0 is tagged.
