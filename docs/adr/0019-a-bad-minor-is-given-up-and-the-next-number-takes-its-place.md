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
`wasLatest`, and `replacedBy` once there is a replacement. `build-graph.py`
copies the list into the published graph. Published tools do not read it, and
later tools can use it for a better message.

## When a minor may be given up

| The minor | At once | It leaves `releases` |
|---|---|---|
| was never Latest | nothing: no node sees it, because nodes read the graph of the Latest release | at once, with no replacement |
| was Latest, even for an hour | the promotion is taken back, and the entry gets `blocked: true` | only in the pull request of its replacement |

- **Why a minor that was Latest waits for its replacement.** A node can have a
  saved plan that names it. The tool does not judge a saved hop to a release
  that the graph does not list, so that node would still go to the bad release.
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

## The older stream opens again

A minor closes the stream before it when it is Latest and not blocked, not when
its tag exists. So a v2.8.4 can follow the tag v2.9.0 when v2.9.0 is given up, or
is blocked after its promotion was taken back.

v2.8.4 still comes from main. The pull request that opens the stream again
reverts on main what made v2.9.0 a minor, for example the Kubernetes minor. The
replacement brings it back. When no release of the 2.8 stream is needed,
nothing is reverted, and v2.10.0 follows directly.

The operator has one line of releases of its own, and that line is not
reverted. If v2.8.4 needs a new operator, it takes the newest one, which must
then also support the Kubernetes minor of the 2.8 stream.

## What the replacement must hold

- **Its pins are not older than those of the given-up minor,** whether that was
  Latest or not: somebody can have installed it by hand or from its ISO. The
  check of ADR-0010 reads the manifests of `givenUp` too, as releases a cluster
  can come from.
- **Its `minFrom` is a release of the stream before the given-up minor.** The
  nodes of that stream then hop to it, and so do the nodes on the given-up one.
- **It takes over what the given-up minor had taken over.** If v2.9.0 had taken
  over the cluster patch v2.8.2, then v2.8.2 names v2.10.0 from now on, in the
  same pull request, and the sync of v2.8.2 stays a test that v2.10.0 must pass.
  A v2.8.4 that comes first takes it over instead.

## A node that runs the given-up minor

It got there by hand, from the ISO, or while the minor was Latest. It stays as it
is: no tool downgrades, and the tool says that there is nothing to do. It gets no
fixes until the replacement is Latest, and then it hops to it like any other
node. The hop is a minor, so with `autoAllow: patch` a person asks for it. The
notes of the given-up release say this in their first lines, and name the
replacement once it is out. The release and its images are never deleted, because
such a node may need its image again.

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
| v2.9.0 blocked and still listed, and v2.8.4 | goes to v2.8.4, also by itself | nothing to do |
| the same, and v2.10.0 | the tools refuse the graph, the readers find no path | the tools refuse the graph, the readers go to v2.10.0 |
| v2.9.0 given up, then v2.9.1 | the tools refuse the graph, the readers go to v2.9.1 | the same |

Not tried: a real node, the release job, and the release bot.

## Considered options

- **Keep the minor listed and blocked, and add a field that lets a release pass
  it.** Rejected: published tools do not know the field and refuse the graph or
  find no path. It would help only nodes that already run a newer tool.
- **v2.9.1 as the replacement.** Rejected: every published tool refuses it as a
  patch, because it changes the Kubernetes minor, and as a minor, because its
  number is not X.Y.0.
- **Delete the tag and the release, and use the number again.** Rejected: a node
  that already runs the first v2.9.0 would count as up to date.
- **Build v2.8.4 from a branch at the tag of the last 2.8 release.** Rejected as
  the normal way, for the reason of ADR-0010: a fix that is not on main is
  missing from the next release. The exit patch stays what it is there.
- **Let a minor that was Latest leave without a replacement.** Rejected for the
  saved plans above.

## Consequences

- `build-graph.py` and the release planner read `givenUp`. They refuse:
  - a number that is in both lists, or used again;
  - an entry with `wasLatest: true` and no `replacedBy`;
  - an entry with `wasLatest: false` for a release that has a `promotion.json`
    or is Latest;
  - a `minFrom`, an `imageRelease` or a `takenOverBy` that names a given-up
    release.
- The rules "no release below the highest tag" and "Latest goes to the highest
  tag" do not count the tags of given-up releases. The first does not count a
  minor that is blocked after its promotion was taken back, either.
- A given-up minor costs a number and, for the 2.8 stream, a revert on main. It
  costs the nodes no extra reboot.
- Entering a stream at its latest patch, without the stop at X.Y.0
  ([#47](https://github.com/gpillon/k4all/issues/47)), is not part of this. It
  needs a field that the tools read.
- The list and its checks come with
  [#413](https://github.com/gpillon/k4all/issues/413), the part for a minor that
  was Latest with [#75](https://github.com/gpillon/k4all/issues/75). Both are
  needed before v2.9.0 is tagged.
