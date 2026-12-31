# The history of the releases

What happened to the releases, the component updates and the decisions about them is kept in
git, one small file for each event, on the branch `history` of this repository. The
[status page](https://gpillon.github.io/k4all/releases/) shows it: the page "History" has all events, and
the page of a release has its own.

The tags and the releases on GitHub are the truth, and the history is not. Where the two do not
say the same, the page says so, and the data of GitHub counts.

## What an event is

A file `events/ID.json`. The ID is made from what happened (the release, the run, the commit, the
ticket), never from when somebody looked, so the same event has the same file whoever writes it.

```json
{
 "format": 1,
 "id": "updates/ceph/held-v21.2.2-eaf138ad8c",
 "kind": "update-held",
 "time": "2026-12-24T16:43:18Z",
 "release": null,
 "by": "maintainer",
 "proof": "https://github.com/gpillon/k4all/pull/358",
 "recorded": "2026-12-26T12:08:00Z",
 "later": true,
 "data": {
  "name": "ceph",
  "version": "v21.2.2",
  "package": false,
  "also": [],
  "until": "2027-03-31",
  "reason": "An update to a new major version of Ceph cannot be undone, and version 21 is not tested with k4all."
 },
 "ai": null
}
```

- `by` is `automation`, `maintainer`, or `null` when nobody decided or it is not known. There is no
  field for a name.
- `proof` is a page of k4all on GitHub: a release, a run, a pull request, a commit or a ticket.
- `later` is `true` when the file was made more than 24 hours after the event.
- `ai` is the place of the text of [#397](https://github.com/gpillon/k4all/issues/397). It is `null`
  until that has a format.
- `reason` is the field `public` of the entry in `holds.yaml`, `acceptances.yaml` or
  `acknowledgements.yaml`: one plain sentence for everybody. A check of every pull request refuses
  what a program can see: a question, an order, the name of a file, a word that speaks to somebody.
  The `reason` of the entry itself is a note among the people who work on k4all, and is never in an
  event. Without `public` it is `null`, and the page shows the link and no reason.
- `data` has what the kind needs. All kinds and their fields are in
  `bootc/upgrade/release_planner/history.py`, which also refuses everything else.

## How the page shows it

- A release and the tests that it passed within 24 hours of its publication are one entry. An
  attempt that failed has its own.
- The days before the last three releases are folded, by month. Everything is in the page: it opens
  without a script. After 400 entries a second page follows.
- The history began on one day, with events that were older. The page says that once, where they
  begin, and the page of a release says it above its events. An event that was recorded later on
  another day says so itself.

A file that the page cannot read, or a kind that it does not know, is shown as "Unknown event". So a
newer format never makes an older page fail, and never disappears from it.

## Who writes it

[`.github/workflows/history.yaml`](../.github/workflows/history.yaml), and nothing else. It runs on
main after the workflows of the release automation, and by the clock twice a day:

1. `history-facts.sh` reads GitHub: the releases and their records of promotion, the builds of the
   tags, the runs on main, the tickets of the tracks, and the merges that changed the pins,
   `releases.yaml`, `holds.yaml`, `acceptances.yaml` or `acknowledgements.yaml`.
2. `release-planner.py history-events` makes a file of each event that the branch does not have.
3. `history-write.sh`, in the only job with `contents: write`, adds them. It cannot change or delete
   a file, it names no other branch, and it never forces a push. When another run was faster it
   starts again from the new state.

An event says only what is known, for it is never changed:

- a release waits for the next run until its build, its tag and its type can be read;
- a ticket counts when a run of main opened it. What it was about comes from its first text, as
  later runs change it;
- a merge has all of its events, or none as long as one of them is not in the format;
- a test that was cancelled is "Not available", and not failed;
- a job that failed and passed when it was started again has an end like any other.

No other workflow has to send anything. An event that a run missed is found by a later one: all of
them while the branch has no event, then those of the last 45 days.

Two things leave no time behind on GitHub: that a release became the current one without a record of
its promotion, and that it is the current one no more. The time of these is when they were seen, and
the page says that.

An entry that got its `public` after its pull request still brings it into the event, as long as
the event is not recorded. After that it stays as it is.

A run of the lab counts for a release when its name says which one it tested. One of "the newest
release", one that was broken on purpose, and one with another upgrade graph are no events.

A pin that moves to another place with the same version is no update. Where it was before is in the
`bump-policy.yaml` of that time.

## Making the branch

Once, by the maintainer. The branch must have no commit in common with main, and
`history-write.sh` refuses it otherwise. The first files are in the artifact `history-events` of
any run of [History](https://github.com/gpillon/k4all/actions/workflows/history.yaml) that ran
while there was no branch; until then such a run says that the branch is missing, and is green.

```console
$ gh run download RUN --repo gpillon/k4all --name history-events --dir first
$ cd first
$ printf '# The history of k4all\n\nWritten by a workflow. docs/release-history.md on main describes it.\n' > README.md
$ git init --initial-branch history
$ git add README.md events
$ git commit --message 'history: the first events, put together from what GitHub has'
$ git push https://github.com/gpillon/k4all.git history
```

Then a ruleset for `refs/heads/history` with "Restrict deletions" and "Block force pushes", and
nothing else: a required check or a required pull request would stop the workflow. With it the
commits of the branch stay as they are. It does not stop an ordinary commit that changes or deletes
a file, by somebody or something else that may write to this repository: only `history-write.sh`
refuses that. Such a commit is visible in the branch, and the file is in the commit before it.

## A version that is published twice

The history has the first publication. When the tag was moved or the time of the release is another
one, the page says so under "Differences from GitHub". The builds are events of their own.

## An event that is wrong

It stays. The proof is next to it, and the page shows what GitHub says. When a kind is recorded in
a wrong way, correct `history_events.py`; the files that are there are not made again.
