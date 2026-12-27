# GitHub has the only clock, and a weekly job has more than one time

The release automation has to work with nobody looking. Its clock is the `schedule` of
GitHub Actions, and GitHub promises little for it: a run starts late when GitHub has much
to do, and can be left out
([GitHub's docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)).
For this repository late is the rule: hours, and now and then a day. A job with one time a
week then does its work a week later, and the job that would tell it has the same clock.

So:

- **What would cost a week or more has more than one time on its day**: the promotion, the
  cluster track and the watch.
- **A later run of the promotion or the cluster track does nothing when the work is done.** It
  sees that in the facts, which each run fetches itself: the release is Latest, the release has
  the record of a promotion, a run of the same week ended well. No run counts on being the
  first or the only one. The watch looks again: that costs some minutes.
- **A run that promotes nothing looks at the upgrade graph that nodes download**, before it
  closes an issue. Only hours lie between two runs, so nobody may have read what the one
  before found. A run that cannot see the graph leaves the issue as it is.
- **The first time of the promotion is right after midnight UTC on Thursday.** A run that
  starts on Friday promotes nothing, because then too little time is left to take a release
  back. When GitHub is late by most of a day, only an early time is still on Thursday. More
  times in the afternoon do not help then.
- **A long test has one time**: a second one costs more than a week without it.
- The texts say from when on something runs, and never at what time.

## Considered options

- A clock outside of GitHub: the lab's cluster, or a service that starts workflows. Rejected:
  it needs a credential that can start the promotion, and one more thing that can stop with
  nobody seeing it.
- Promote on any day from Thursday on. Rejected: on Friday the first maintenance windows
  open, and nobody could take a bad release back in time.
- One long run that waits for its hour. Rejected: it has to start first, by the same clock,
  and holds a runner for hours.

## Consequences

- When a whole day passes without any run, the work waits for the next one, and the watch,
  the cluster track or the status page says so.
- A red candidate is looked at several times on a Thursday. Its issue stays one, and gets a
  comment only for new reasons.
- A person who cancels a run of the promotion or of the cluster track turns the workflow off
  first: another run of the same day would do the work. Then they cancel the run that waits
  before the one that runs, because it starts as soon as that one ends.
- A run of the cluster track after a red one writes the bot's open pull request new, on the same
  day: its checks start again, and an auto-merge that a person turned on is off.
