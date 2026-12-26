# The history of the releases is a branch of its own that only grows

GitHub deletes the logs of a run after 90 days, and what is left afterwards does not say
which tests a release passed or who decided what. So k4all keeps a history of its releases,
updates and decisions in git ([release-history.md](../release-history.md)):

- It is one branch, `history`, for all releases, with no commit in common with `main`.
- Each event is a file of its own. Its name is made from what happened, not from when
  somebody looked. So the same event has the same file, and two runs that write at the same
  time lose nothing and need no lock.
- **A file is only ever added.** An event that turns out to be wrong stays, with the link to
  its proof, and what happened later is an event of its own.
- **The events are found, not sent.** One workflow looks at the releases, the runs, the merges
  and the tickets on GitHub, and writes down what the history does not have. No other workflow
  knows of it, and an event that one run missed is found by a later one.
- **The history is not the truth.** The tags and the releases on GitHub are. Where the two
  differ the status page says so, and no rule of the release automation reads the history.

## Considered options

- Files on `main`. Rejected: `main` takes pull requests only, so each event would need one, and
  its checks.
- Artifacts or logs of the runs. Rejected: GitHub deletes them.
- A branch for each release. Rejected: many events, such as an update that is put on hold,
  belong to no release.
- Each workflow sends its own events. Rejected: a run that stops halfway sends nothing, and
  that is an event that matters.

## Consequences

- The maintainer makes the branch once, by hand. Without it the workflow finds the events and
  writes nothing.
- A mistake in the format stays for ever: the pages must understand each format that
  was ever written, and show what they do not know as unknown.
- The program that writes the branch refuses to change a file, and GitHub can refuse a deleted
  or rewritten branch. Neither stops an ordinary commit by somebody who may write to the
  repository. Such a commit is visible in the branch.
- Everything in it is public and stays, so an event has no name of a person, and only those
  reasons that were written for everybody.
