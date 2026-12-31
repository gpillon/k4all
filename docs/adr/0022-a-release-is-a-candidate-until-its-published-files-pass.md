# A release is a candidate until its published files pass, and then a patch is promoted by itself

Nodes and operators read the upgrade graph of the Latest release, and a node in auto mode
takes a patch from it with nobody watching. So a release reaches clusters when it becomes
Latest, and it cannot be taken back from those that already have it. The tests before a tag
do not test the files that clusters download.

So publishing a release and giving it to clusters are two steps:

- The build publishes every release under its final name as a prerelease: a **candidate**.
  No node and no operator reads its graph by itself.
- Its published files are tested again: on kind, on one node in a VM, and on several nodes
  in the lab. Each result names the check, the release, the run and the sha256 of the files
  that it tested. Only the result `passed`, for the files that the release has at that
  moment, is green. A result that is missing, cannot be read or is for other files is not.
- The **promotion** makes it Latest. It publishes nothing new and builds nothing: the files
  are the ones that were tested.

**A patch is promoted by itself**, on Thursday, when all is green and it is at least 24
hours old. The first default maintenance window anywhere opens on Friday at 12:30 UTC, at
least twelve hours later. That is the time in which a person can still take a release back
before a node takes it.

**A patch that does not come from main waits for a person,** such as one of the stream
before a given-up minor
([ADR-0019](0019-a-bad-minor-is-given-up-and-the-next-number-takes-its-place.md)). It comes
from main when the commit of its tag is on main's own line. A merge of a release branch into
main does not count.

**The first release after one that was taken back waits for a person.** It can be older than
the repair: prepared before the bad release was blocked, and tagged after that. Then it has
the block and not the repair, and its tests are as green as the ones of the bad release were.
A person makes that release anyway, so one more command costs little. After it the
promotion goes on by itself.

**A minor waits for a person.** No path skips a minor
([ADR-0001](0001-minor-releases-are-mandatory-stops.md)), so a bad one cannot be blocked
like a patch, and it can change what no rollback undoes. The yes is given in a GitHub
environment with required reviewers, and stands for what the page showed: this release,
these files, these results. After it every question is asked again. The yes makes no check
green.

**One candidate waits at a time.** The graph of a second one would offer the first one,
which is not Latest, to every node. A release that cannot wait takes the candidate over: the
candidate is blocked, and its content goes out in the new release.

**A person has the last word over the schedule.** The promotion leaves a record on the
release, as a file of that release, because it then lasts as long as the release and
everybody can read it. A release that has one is never promoted again by the schedule, so
what a person takes back stays back.

## Considered options

- Latest at once, and withdraw a bad release by hand. Rejected: by then nodes can have it.
- Promote as soon as all is green, on any day. Rejected: a release that turns green on a
  Friday would reach the first nodes with no time in between.
- A person promotes every release. Rejected: Fedora and Kubernetes security patches would
  wait for that person.
- Test only before the tag. Rejected: the ISOs, the graph and the manifest that a cluster
  downloads are made after it.

## Consequences

- A patch reaches clusters up to a week after it is ready. For an urgent one the maintainer
  starts the promotion by hand. The checks are the same, and only the wait of 24 hours and
  the day do not count.
- A release that no lab has tested waits, however long that takes
  ([ADR-0012](0012-patches-are-cluster-or-node-patches.md)). While it waits, no other
  release goes out, unless it takes the candidate over.
- A minor that waits for its yes, or got a no, stops the patches behind it.
- The build never writes to a release that is published. A file that somebody replaces by
  hand is not the one that was tested, so the promotion is red: a repair is another release.
- A release is never deleted by the automation. One that failed stays a prerelease, and the
  next release blocks it.
