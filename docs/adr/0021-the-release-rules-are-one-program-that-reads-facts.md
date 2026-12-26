# The rules of the release automation are one program that reads facts and gives a verdict

The release automation answers questions such as: which update may ship by itself,
does a release need the lab, may this candidate become the Latest release. All of
its answers come from one program of k4all's own, the release planner
(`bootc/upgrade/release-planner.py`). A workflow or a script fetches the facts, the
planner decides, and the workflow does what the verdict says.

- **The planner never reads the network.** It reads files, and a rule that depends on the
  time gets it as an argument. So each rule has unit tests with made-up facts, also for
  days and failures that nobody can cause on GitHub.
- **A script that fetches knows no rule**, and no workflow decides about a release in its YAML.
- **A fact that is missing is red**: "could not check", with the name of the fact. It is
  never "no update", "no advisory" or "nothing to promote".
- **What people decide is data in the repository**, and changes by pull request:
  `bump-policy.yaml` is the only place that names the source, the line and the group of a
  component, `holds.yaml` and its neighbours have the decisions about one update or one
  advisory, and `releases.yaml` has the releases.

## Considered options

- Renovate, for the updates of the components. It finds the pins and edits them well.
  Rejected after a trial
  ([the result](https://github.com/gpillon/k4all/issues/230#issuecomment-7936090342)):
  - A group is only a shared branch. It moved a chart without the image that belongs to
    it. k4all's groups move together or not at all.
  - It judges the version of a chart, not of the application in it. A new minor of the
    chart can be a patch of the application, and the other way round.
  - It reports the version it chose, not all versions with their dates. Then no rule of
    ours can say why an update waits.
  - It needs the sources and groups in its own configuration, a second bump policy.
- Rules in the workflows, as conditions and shell. Rejected: a unit test can hardly
  reach them, so such a rule runs for the first time on `main`, when it matters.

## Consequences

- k4all maintains the code that asks the registries and the chart repositories. They
  differ in what they tell: some give no date for an image.
- A rule can be read, changed and tested without a run on GitHub. What a test cannot show
  is that the facts look like the made-up ones, so the first real run of a workflow is
  still a test of its own.
- There are two planners. The one in the upgrade tool draws the path of a node
  ([ADR-0004](0004-one-upgrade-tool-in-every-release.md)). The release planner takes the
  order of versions from that tool and from nowhere else.
