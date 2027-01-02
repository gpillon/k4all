# Contributing

The parts of k4all, and the way of a change into a release, are in
[docs/how-k4all-is-built.md](docs/how-k4all-is-built.md). The words used here
are in [GLOSSARY.md](GLOSSARY.md). The tests and linters
that every pull request must pass are in
[`.github/workflows/checks.yaml`](.github/workflows/checks.yaml).

What is planned, and what somebody works on, is in the public
[GitHub Project](https://github.com/users/gpillon/projects/7).

## Change fragments

A change fragment is a small file that says which release a pull request can
ship in. Releases are cut from what is on `main`, so the author of a change
says it once, and nobody has to guess later.

Your pull request needs one when its diff touches:

- **the release manifest**, `bootc/overlay/usr/local/share/k4all-release.yaml`;
- **the host**: the OS image or the installer (`bootc/Containerfile`, the rest
  of `bootc/overlay/`, `bootc/systemd/`, `bootc/iso/`, the Anaconda addon).

The exact paths are in
[`bootc/upgrade/change-areas.yaml`](bootc/upgrade/change-areas.yaml). Any other
pull request needs no fragment.

Open the pull request first, then add `bootc/upgrade/changes/<number>.yaml`,
named after its number. Until the file is there, the check `change-fragment` is
red:

```yaml
class: node
preReboot: false
```

| `class` | Use it when |
|---|---|
| `cluster` | only the release manifest changes, and the change works on the OS image that nodes already run. It ships with the next cluster patch |
| `node` | the host changes, or the release manifest changes in a way that needs a host change. It ships with the next node patch, not with a cluster patch |
| `minor` | no node may skip the change, for example because it changes a contract that hops rely on ([ADR-0001](docs/adr/0001-minor-releases-are-mandatory-stops.md), [ADR-0012](docs/adr/0012-patches-are-cluster-or-node-patches.md)) |

`preReboot` is `true` when the change touches what the upgrade tool does before
the reboot: planning, the agent, and the steps from the preflight to the drain,
`k4all-backup.sh` included. The release after such a change accepts no older
release. Otherwise it is `false`.

Two more lines are optional. They are only for
[the status page](https://gpillon.github.io/k4all/releases.html), which shows
under "In preparation" the changes that wait for a release. They change no check
and no release:

```yaml
class: node
preReboot: false
summary: "The installer no longer takes a data partition that is not empty."
hideUntilRelease: true
```

- `summary` is one sentence for people who run a cluster, in plain text on one
  line, with 160 characters at most. Say what is different for a cluster, not
  what the code does, and use no "you" and no "we": the page speaks to nobody.
  Without it the page shows the title of the pull request.
- `hideUntilRelease: true` is for a security repair. Until its release is out the
  page says only that there is one more change. The pull request is public all the
  same. Leave the line out for any other change.

A pull request that fits two classes takes the later one in the table. To get
the release manifest part out sooner, split the pull request.

A change of Cilium's settings (`cilium-config`) without a new Cilium version is
`class: node`, also when it comes with a new k4all-operator. An agent reads its
settings only when it starts, and a cluster patch reboots no node. After the sync
`k4all-upgrade` restarts only the agent of the sync node, and not even that one
when the sync went on HOLD after it wrote the manifest and ended with `resume`.
The other agents keep the old settings
[until they restart](docs/networking.md#after-a-change-the-agents-must-restart).

A cluster patch ships the whole release manifest of `main`. So while a `node`
or `minor` change that touches the release manifest waits on `main`, no cluster
patch is cut: the next release is the node patch or the minor that ships it. A
`node` or `minor` change that touches only the host stops nothing.
`release-planner.py classify --track cluster` names the pull requests that the
cluster track waits for, and the weekly watch shows them. One more reason to
split a pull request that changes both.

For whoever cuts the releases:

- A pull request that collects others in its branch takes the latest class among
  them, and `classify` counts it with that one: `node` with a `minor` one inside
  makes the release a minor. It is red when the pull request says `cluster` and
  its diff has the fragment of a `node` or `minor` one, or when a fragment inside
  is not valid or was deleted later. To repair that, or when the change was
  reverted, correct the fragment that is wrong, or put it back, in a new pull
  request.
- Tag only the last commit of a merged pull request: a tag in the middle of a
  rebased one hides its earlier commits from the next check.
- The pull request that blocks a node patch or a minor puts back the fragments
  that its release commit deleted, because those changes wait again. Not when the
  same pull request adds the node patch or the minor that takes it over: that
  release ships them. The pull request that gives a release up does the same
  ([docs/releasing.md](docs/releasing.md#giving-up-a-minor)).
- A patch of the stream before a minor that was given up comes from a branch. The
  pull request that lists it on `main` deletes no fragments, because the content
  of `main` waits for the next minor.
- A script uses the exit code of `classify` (0: a cluster patch may be cut), not
  the file of `--verdict`: that looks green when the track only waits.

The `change-fragment` check fails when the fragment is missing, is not valid, or
does not match the diff: `class: cluster` with a host change, or `preReboot: true`
without one. The summary of its run says which, and has a file to copy.

No label turns the check off, because the release needs the same answer. When the
author cannot add the file, a maintainer does: in the branch of the pull request,
or in a separate pull request that brings the file with the first one's number to
`main`. After the second, close and reopen the pull request, and the check runs
again.

If a pull request was merged without a fragment, or with a wrong one, add or
fix the file with its number in a new pull request.

Do not delete fragments. The release commit of a node patch or a minor release
deletes those of the changes it ships, but not the one of its own pull request, in the
pull request that adds the release to `releases.yaml`; a cluster patch keeps them all,
because the next node patch still reads them. Until that release is the Latest one,
`classify` names those changes as part of it and asks for no file. No cluster patch is
cut from `main` in that time when one of them touches the release manifest.

## Run the tests on your machine

You need Linux, `git`, Python 3 and [uv](https://docs.astral.sh/uv/). The tests
build no image and start no cluster. Your clone needs the tags, because some
tests read the tools of older releases:

```bash
git fetch --tags
uvx --with pyyaml --with jsonschema --with pytest-xdist \
  --with-requirements bootc/upgrade/ai-requirements.txt \
  pytest -q -n auto bootc/tests/upgrade
```

That is the whole suite, and it takes long: GitHub splits it over four machines.
For one part of it name a file, for example `bootc/tests/upgrade/test_drain.py`.
To run it with the Python packages that you have installed:
`make -C bootc test-upgrade`.

Some tests need `yq` of mikefarah, version 4, in `PATH` or named by
`K4ALL_TEST_YQ`. Without it they are skipped. GitHub skips none: a skipped test
makes the checks red there.

The linters, the installer and the k4all addon:

```bash
uvx pre-commit run --all-files
(cd k4all-anaconda-addon && uvx --with pyyaml --from pytest python -m pytest -q tests)
(cd headlamp-plugin/plugin && npm ci && npm run lint && npm run tsc && npm test)
```

On GitHub a pull request also gets a cluster in containers, and the checks of
the versions, the charts and the change fragment. No image and no ISO is built
for it. `main` asks for four of these checks: they are in
[release-automation.md](docs/release-automation.md).

## Add a component

A component is something that the k4all-operator installs in the cluster, such
as Velero. Its version is written in one place, the release manifest, and a few
files say what the automation does with it.

1. **The release manifest**, `bootc/overlay/usr/local/share/k4all-release.yaml`:
   an entry with its `type`, `version`, `namespace`, and `dependsOn` when it
   needs another one first. Pin the versions of its images as well.
2. **Is it optional?** Then give it a `featureGate`. The k4all-operator has to
   know that gate: an operator that does not know it installs nothing. So the
   gate comes first, in a release of
   [k4all-operator](https://github.com/gpillon/k4all-operator), and with it the
   field in the ClusterConfig. The installer has a list of these fields of its
   own, `k4all-anaconda-addon/com_k4all_installer/constants.py`, and checks a
   kickstart with it. Its tests are red when the new ClusterConfig, in
   `k4all-anaconda-addon/tests/fixtures/`, has a field that the list has not.
3. **Where its updates come from**: an entry in
   [`bump-policy.yaml`](bootc/upgrade/bump-policy.yaml). The top of that file
   explains each field. A version for which nobody should look for updates goes
   under `notBumped`, with the reason.
4. **Its name on the status page**: a line in
   `bootc/upgrade/release_planner/status_texts.py`.
5. **A change fragment**: see [above](#change-fragments).
6. **A page in `docs/`**, when there is something to choose or to know, and a
   line in [docs/README.md](docs/README.md) and in
   [`docs-site/pages.yaml`](docs-site/pages.yaml), which says whether it is for
   the people who run k4all.

A test is red when 3, 4 or a line of 6 is missing, and it says what to add.

## The documentation

`docs/` on `main` is the text of the next release. The documentation site has a
copy for each release, made from its tag, so a change here never reaches a
release that is out. A correction for one is a small file in `docs/errata/`:
[docs/documentation-site.md](docs/documentation-site.md) has an example of each kind.

## CRD changes in a minor

The `chart-pins` check is red when a new version of a component changes a CRD
in a way that is not additive, for example when it removes a field. No patch
may ship that. A minor may, when somebody looked at each change and wrote it
down in [`bootc/upgrade/acceptances.yaml`](bootc/upgrade/acceptances.yaml).

In the pull request that moves the version:

1. Give it a change fragment with `class: minor`. With another class, or
   without a fragment, the entry is refused. Only in the pull request that adds
   the minor to `releases.yaml` the entry does not depend on it (see below).
2. Copy the entry that the red check prints in its summary into
   `acceptances.yaml`. It lists every such change of the move.
3. Look at each change: who uses the field, and what happens to objects that
   have it. Then write `reason` and `decidedBy`. The reason goes into the
   release notes, so write it for the people who run k4all. `public`, one plain
   sentence, is the reason on the public status page, which shows none without it.

The check is green only when the entry lists exactly the changes that the move
makes. It accepts CRD changes only: a value that the chart refuses, or a chart
that could not be fetched, stays red.

After the merge the entry waits on `main`. Do not remove it, and do not change
its list: only the wording and the release can still change. If the move is
taken back, the entry goes with it.

The release commit of the minor, the one that adds it to `releases.yaml`, does
this for the entries that wait on `main`:

1. runs `python3 bootc/upgrade/release-planner.py acceptances --notes vX.Y.0`
   and puts the output into `docs/release-notes/vX.Y.0.md`. When people have to
   do something before the upgrade, it also says so in the `notes` of the
   release in `releases.yaml`, which the Upgrades page shows;
2. removes those entries. The check is red while one is left, there and on
   every later pull request.

Add the minor to `releases.yaml` last, when every such move is merged: the
check takes the newest release in that file as released, so after that no move
can be accepted for it.

The pull request that gives a minor up puts its entries back, with the next minor
as their `release`: the reasons are in its release notes. The check is red while one
is missing.

A patch release cannot be listed on `main` while an entry waits, because `main`
has the change. A patch of the stream before a minor that was given up can: it does
not come from `main`. If one is really needed, build it from the tag of the patch
before it, with the fix picked from `main`, as an exit patch is
([ADR-0010](docs/adr/0010-releases-come-from-main-in-version-order.md)); the
release commit of the minor then lists both. To cut it from `main`, revert the
move and its entry first.

Move the version in a pull request of its own, before the release, when you
can. The version of k4all-operator can move before it too. The `notes` of the
next release that syncs the release manifest, in `releases.yaml`, then name that
version (`k4all-operator v0.8.2`): a unit test and the check `next-release` are
red without it. When the release pull request
moves a version itself, with the release commit or a branch that it collects,
do this, in this order:

1. In the release pull request, add the minor to `releases.yaml` with
   `kind: minor`. It must be the next one: after v2.8.x that is v2.9.0 or
   v3.0.0. That makes it the pull request of a minor, so the entries count
   without a change fragment of its own number.
2. In the same pull request, add an entry for each such move, as above, with
   `release:` set to that minor. An entry for another release is red.
3. Put the output of `acceptances --notes vX.Y.0` into its release notes, while
   the file still has the entries.
4. Remove the entries that were on `main` before, and keep the ones of the
   moves that this pull request makes: without them the check is red.
   `chart-pins` is now green. Merge it.
5. Right after that, open a pull request that only sets `acceptances: []`. It
   is green, and every other pull request is red until it is merged.
6. Then tag the release.

## Coupled pins

Some versions are written in more than one place, or belong together: KubeVirt
and virtctl, a console and its Headlamp plugin image, TopoLVM's chart and its
image, the Kubernetes minor with CRI-O and the package repository. [`bootc/upgrade/bump-policy.yaml`](bootc/upgrade/bump-policy.yaml) says
which. Move them in the same pull request.

The `coupled-pins` check fails when a version moved in one place only, and names
the places that did not move. It warns, and passes, when the diff cannot tell
whether the other part had to move, for example Cilium without cilium-cli:
check that there is nothing newer to take.

A new Kubernetes minor (`KUBERNETES_VERSION` in `bootc/Containerfile`) needs the
same minor in `CRIO_PACKAGE` and `CRIO_MINOR` there, and in every URL of
`bootc/overlay/etc/yum.repos.d/kubernetes.repo`. A Kubernetes patch moves alone.
Both also need their entry in `bootc/upgrade/releases.yaml`: the unit tests
check that, not `coupled-pins`.

The cluster track's bot moves versions in the release manifest, never the
comments. So a comment quotes an exact version that its component pins only in
a history entry, which starts with `X.Y.Z (k4all vA.B.C):`, `X.Y.Z:` or
`k4all vA.B.C:` and stands at the end of its comment block; everywhere else it
names the line only ("1.19", "chart 12"). A test checks this for the pinned
versions; follow it also for the application version of a chart, which the
test cannot know. A version of another component has that one's name right
before it, each time: `k4all-operator v0.7.3`. Without the name the test takes
it for one of the component that the comment is about, and is red on the day
when that one gets the same number.

## Workflows

What each workflow does, when it starts, and what it needs on GitHub:
[docs/release-automation.md](docs/release-automation.md).

A file in `.github/workflows/` says four things itself.
[`test_workflow_rights.py`](bootc/tests/upgrade/test_workflow_rights.py) reads all of these files
and is red for what it knows: these rules, and a table with each job that may write. It
has no network, and it does not know every way to download or to cache something: those
are for whoever reads the change.

- **What its token may do.** Each workflow has `permissions` at the top, nearly always
  `contents: read`. A job that needs more has its own `permissions`, and then it has only
  what stands there: name `contents: read` again. A job that calls another workflow gives
  it at least what the jobs there ask for, or GitHub does not start the run. So no
  workflow depends on the default that is set for the repository. A job that may write, and
  one of a release that reads more than the repository, is in the table `RIGHTS` of the test.
- **Which code it runs.** An action is named by its full commit, with its version beside it,
  because whoever controls an action can move its tag:

  ```yaml
  uses: docker/login-action@c94ce9fb468520275223c153574b00df6fe4bcc9  # v3.7.0
  ```

  `git ls-remote --tags https://github.com/docker/login-action` shows the commit of each
  version (the line with `^{}`, when there is one). Look there also when somebody else
  proposes a pin: GitHub runs a commit that only a fork of the action has, too. The two
  images that build our images, binfmt and buildkit, have their version and their digest,
  and a program that a step downloads has its version and its sha256. No tool looks for new
  versions of all these: a person moves a pin. Only yq follows `YQ_VERSION` of the node
  image, which the release watch looks at: a new one needs its sha256 in each workflow that
  has `YQ_SHA256`.
- **What a new run cancels.** Only the checks of a pull request: a push cancels those of
  the push before it, and `main` asks for the checks of the last commit alone. The build of
  a tag, the nightly build, and whatever publishes or merges are never cancelled while they
  run. One that still waits for the run before it, like a promotion, gives its place to the
  next one. The build of a branch is cancelled by the next push to that branch.
- **What it takes from GitHub's Actions cache.** Nothing, and `cache-mode: none` at the top
  takes the right to it away too, also for the workflows that it calls. Nobody checks who
  wrote what is in the cache, so no image of a release or of the Headlamp plugin has a part
  from there. Two jobs use it. The build of `main` or of a branch is minutes faster with
  it. The kind e2e is more than a minute faster, only on a pull request: GitHub gives what
  it leaves there to that pull request alone.

## When the release bot merges by itself

Every two weeks the cluster track moves the pins that have an in-line update,
in one pull request of the release bot from the branch `bot/cluster-track`. The
bot merges it without a person only when it is **bot-owned** (the bot wrote
every changed line, and would write the same today), its required checks are
green, and nobody stopped it.

That says who wrote the lines, not that the new versions are good. Nobody has
read upstream's change: what stands between a bad upstream release and `main` is
its age of 7 days and the required checks. The age is the youngest of upstream's
release, the chart, and the images that are pinned by digest; one of them
without a date is an error, and nothing of that component moves. The dates of a
Helm index and of ghcr.io are what the publisher wrote. For a component that is a
manifest or a program from GitHub only the release has a date: files that were
replaced under it, and the images that a manifest names, have none that we read.

A person can ask the bot for a younger version of a component by name. That comes in a pull
request of its own, which the bot never merges:
[docs/releasing.md](docs/releasing.md#take-a-version-before-it-is-7-days-old).

After the run wrote the pull request it waits for the checks of that commit, up
to 100 minutes. Then the release planner reads the pull request back from GitHub
and makes the bump again, from `main` and from upstream's versions. The bot
merges when all of this is true:

- the release manifest is the same, byte for byte, as the one the planner makes;
- the only other file is the bot's own change fragment;
- every commit is the bot's and has GitHub's signature, and the last one is of
  this run;
- `lint-and-test`, `chart-pins`, `coupled-pins` and `kind-e2e` are green, and
  `main` requires them;
- `main` did not change the release manifest, `bump-policy.yaml` or
  `releases.yaml` after the branch was made;
- no release is on its way: no version tag is newer than the Latest release,
  except one that is blocked or was given up in `releases.yaml`
  ([docs/releasing.md](docs/releasing.md#one-candidate-at-a-time));
- nobody stopped it, and the switch is on.

It looks at all but upstream's versions once more right before the merge, and
GitHub merges only the commit that was judged. GitHub's auto-merge is not used,
so there is no yes that stays behind. In every other case the pull request waits
for a human and one comment on it says why. The run is then red, with its issue,
unless a person stopped the merge or merged it first. A stop that is there for more than
two weeks (the label `hold`, a draft, or a review that asks for changes) makes it red
too: it may be forgotten, and all that comes later waits behind it. The issue says who
can end it. A new attempt of an old run
never merges: start the cluster track itself again, with `-f dry_run=false` (see below).

A release on its way always holds the merge, and that is red only when its tag is
older than 8 days: a promotion takes no longer when nothing is wrong. Nothing
starts the cluster track after the promotion. Start it by hand, or the pull
request waits for the next run, up to two weeks. A start by hand is a dry run, which
writes nothing and says what it would do. With `-f dry_run=false` it works as on a
Monday.

To stop a merge, do one of these on the pull request:

- add the label `hold` (only a label with exactly this name counts);
- make it a draft;
- ask for changes in a review, as somebody who can write to this repository.

The bot never takes that back, also when a later run updates the pull request. A
comment does not stop it, and closing it does not last: the next run opens a new
one. To keep a pin where it is, set `byHand` for it in
[`bootc/upgrade/bump-policy.yaml`](bootc/upgrade/bump-policy.yaml).

The switch for all of it is `autoMerge` in the same file. With `report-only` each
run prints the verdict and the bot merges nothing; only a required check that is
not green makes it red. With `bot-owned` it merges. The value on `main` at the
moment of the merge counts.

After the merge the same run can cut a cluster patch, with a second pull request of
the bot from the branch `bot/release`. That has a switch of its own, `autoCut`, and
the same ways to stop it:
[docs/releasing.md](docs/releasing.md#the-cluster-track-cuts-a-cluster-patch). The pull request
of a node patch, from the branch `bot/node-track`, is merged by the bot only with
`nodeTrack: node-patch`:
[docs/releasing.md](docs/releasing.md#the-bot-merges-and-tags-a-node-patch).

The bot has three more kinds of pull requests:

- `bot/take-now`: versions that a person asked for before they are 7 days old. The bot
  **never** merges it.
- `bot/update/<component>`: an update that needs the maintainer. The bot prepares it and
  **never** merges it.
- `bot/answers`: the maintainer's answers "Later" and "No" to those, in `holds.yaml`. The
  bot merges it when it is, byte for byte, what the answers say.

The last two have a switch of their own. How to answer, and how to stop them:
[docs/releasing.md](docs/releasing.md#updates-that-need-the-maintainer).

### Your commit on a branch of the bot

The bot never pushes over the commit of a person. This is true for all its branches.

- **The pull request is open.** The bot writes nothing there any more, and does not merge it. Merge
  it yourself, or close it.
- **The pull request is closed.** Its branch stays, with your commit. The next pull request comes
  from the next name, for example `bot/cluster-track.2`, and the run says which branch it left.
  Delete the old branch when nobody needs it.
- **You push while the bot works on the same branch.** Your commit stays, and the run is red. Start
  the workflow again.

A merge commit is always taken for the work of a person, because the bot cannot see whether
somebody changed a line in it. So do not use the buttons "Update branch" and "Resolve conflicts" on
a pull request of the bot, except when you want to take it over: after that it is yours, to merge or
to close, and the run of the bot says so. Nobody needs the buttons there: when a change on `main`
touches the same lines, the next run of the bot makes its commit again.

A branch that has only commits of the bot and no open pull request is used again. When somebody
else opens a pull request from a branch of the bot, the bot uses the next name too. Each run that
works on that kind of branch does its work, and is red until that pull request is closed.
