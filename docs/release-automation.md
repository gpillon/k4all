# How the release automation is built

Which workflow does what, what it may do, and what it needs on GitHub. For who administers the
repository, and for who changes a workflow. How to work with releases is in
[releasing.md](releasing.md).

## The parts

- **A workflow** in `.github/workflows/` starts by the clock, after a push or by hand.
- **A script** in `bootc/upgrade/` fetches the facts from GitHub and from the registries. It knows no rule.
- **The release planner**, `bootc/upgrade/release-planner.py`, reads the facts and gives the verdict. It never
  reads the network. A fact that is missing is red
  ([ADR-0021](adr/0021-the-release-rules-are-one-program-that-reads-facts.md)).
- **Data that people change** by pull request says what is allowed. The
  [change fragments](../CONTRIBUTING.md#change-fragments) in `changes/` belong to it, and:

  | File in `bootc/upgrade/` | It has |
  |---|---|
  | `releases.yaml` | the releases, and which are blocked or given up |
  | `bump-policy.yaml` | the components, where their versions come from, and the switches of the automation |
  | `holds.yaml` | the updates that somebody postponed or declined |
  | `acceptances.yaml`, `acknowledgements.yaml` | the CRD changes accepted for a minor; the advisories that somebody looked at |
  | `change-areas.yaml` | which files belong to what: what a change needs to be tested on, and in which kind of release it ships |
  | `ai-texts.yaml` | the model, the limits and the switch of the AI texts |
  | `test-pins.yaml` | the test build of a component that a rehearsal pins. Only [the branch of a rehearsal](releasing.md#a-rehearsal-with-a-test-build) has it |

There is no database, and no server of our own. What was tested and promoted is on the release itself, as a file, and
in [the history](release-history.md). The results of the checks are files of their runs, and GitHub deletes them after
90 days at most.

## The workflows

Times are UTC, and each is the earliest one: [GitHub's clock](#githubs-clock) is hours late. A switch that says `report-only` means off: the workflow then says what it would do, and leaves that
step to a person. A dry run changes nothing either. It is what a start by hand gives where the table says so.

**On a pull request**

| Workflow | It checks | `main` requires it |
|---|---|---|
| `checks.yaml` | the unit tests and the linters, and that no test build of a rehearsal comes in. The job is `lint-and-test` | yes |
| `kind-e2e.yaml` | the operator's end-to-end test with the changed release manifest | yes |
| `chart-pins.yaml` | what a new chart changes in CRDs, values and images | yes |
| `coupled-pins.yaml` | that versions which belong together move together | yes |
| `next-release.yaml` | whether the release that it prepares may be tagged | no |
| `change-fragment.yaml` | the [change fragment](../CONTRIBUTING.md#change-fragments) | no |
| `release-pins.yaml` | that each pinned image, chart and URL exists. It only warns | no |

**For a release**

| Workflow | It does | When |
|---|---|---|
| `build.yaml` | builds the images and the ISOs, tests them in VMs, publishes the release as a candidate, and tests its published files | the push of a tag. For `main` only the unit tests and the image: each push, every day 03:00, or by hand (it pushes an image) |
| `vm-test.yaml` | installs, upgrades and restores one node in a VM | called by `build.yaml`, by the restore test and by the weekly test, or by hand |
| `lab-candidate.yaml` | starts the lab test of a candidate that needs one | after each build of a tag, after a test that it started and that is green, and every 3 hours at :23. By hand: a dry run |
| `restore-test.yaml` | restores a backup of a node with the published ISO of a node patch or a minor, from v2.8.5 on: [the restore test](lab-tests.md#the-restore-test) | after each build of a tag, or by hand |
| `lab.yaml` | tests on a cluster in [the lab](lab-runner.md) | started by the one above, or by hand |
| `promotion.yaml` | makes a patch with every check green the Latest release | Thursday 00:37, 04:37, 08:37 and 12:37. By hand: a dry run |
| `approval.yaml` | shows a minor with every check green to its reviewers, and promotes it after their yes | every day 15:47, or by hand |

**For the versions of the components**

| Workflow | It does | When | Switch in `bump-policy.yaml` |
|---|---|---|---|
| `cluster-track.yaml` | moves the versions with a small update, in one pull request, and merges it. Then it cuts a cluster patch | Monday 06:17, 12:17 and 18:17, in even ISO weeks. By hand: a dry run | `autoMerge` for the merge, `autoCut` for the cut |
| `node-track.yaml` | writes the pull request of the quarter's node patch, and starts the build of its branch. With `nodeTrack: node-patch` it waits for that build, merges the pull request and tags the merge: [releasing.md](releasing.md#the-node-track-prepares-a-node-patch) | Monday 04:47, 10:47 and 16:47, in January, April, July and October, and when the watch starts it. By hand: a dry run | `nodeTrack`, and `criticalAdvisories` for the start by the watch |
| `minor-release.yaml` | writes the pull request of the next minor, and starts the build of its branch and then the lab. A person merges it, tags it and promotes it: [releasing.md](releasing.md#the-bot-prepares-a-minor) | the 2nd of each month 05:17, 11:17 and 17:17, when Kubernetes or Fedora is near its end of life. By hand: a dry run | `minorRelease` |
| `ready-updates.yaml` | keeps a pull request for each bigger update, and never merges one | every day 04:41 and 07:41, and when `main` changes a hold, a pin or the policy. By hand: a dry run | `readyUpdates` |
| `update-answers.yaml` | writes the answers "Later" and "No" into `holds.yaml` | when somebody answers, and every day 05:23. By hand: a dry run | `updateAnswers` |

**To look and to tell**

| Workflow | It does | When |
|---|---|---|
| `release-watch.yaml` | looks for new versions of what k4all ships and of [the tools of the workflows](releasing.md#the-code-that-the-workflows-run), security advisories, versions without support, and jobs that did not run. It also tells [which updates take known faults out of the images](security-advisories.md#faults-inside-the-images-of-the-components). With `criticalAdvisories: node-track` it [starts the node track](releasing.md#a-critical-advisory-starts-the-node-track) for a critical advisory of the nodes | Sunday 05:43 and 17:43, or by hand |
| `vm-test-weekly.yaml` | tests the Latest release once more | Sunday 03:17, or by hand |
| `history.yaml` | writes the events of the releases to the branch `history` | after the runs of the others, and every day 03:53 and 15:53 |
| `status-page.yaml` | makes [the status page](https://gpillon.github.io/k4all/releases/) and [the home page](https://gpillon.github.io/k4all/), and publishes the whole site | after the runs of the others, and every day 04:23 and 16:23 |
| `docs-site.yaml` | builds [the documentation](https://gpillon.github.io/k4all/docs/) of each release, on the branch `docs-site`: [documentation-site.md](documentation-site.md) | after the build of a tag, a promotion and an approval, and when `main` changes an errata file or the site. By hand: one release again, or `all` |
| `project.yaml` | keeps the public [GitHub Project](https://github.com/users/gpillon/projects/7) up to date | after each run of the promotion and of the approval, and every 6 hours at :41. By hand: a dry run |

"The others" are the two weekly ones above and those for a release and for the versions, but not `vm-test.yaml` and
`update-answers.yaml`. A run that failed counts too, and one that was skipped does not. GitHub starts nothing at the
end of a lab test that `lab-candidate.yaml` started, so the end of `lab-candidate.yaml` itself counts: it waits for
the first test of a release. Nothing waits for the second one, with Cilium. The status page also runs after
`docs-site.yaml`, and publishes the documentation. The page can say that it is running until the next of all these
runs ends.

The Project has the work on k4all, on its operator and on five add-ons, from the first idea to the release. `project.yaml`
does the part of it that needs no decision: a new issue or pull request comes in as `Inbox`, a finished one is
`Ready to ship` until the release in its field `Release` is Latest, and every other closed one is `Done`. People choose
all the rest. One that is deleted from the Project comes back while it is open, and one that is archived stays out.

`headlamp-plugin.yaml` tests and builds the Headlamp plugin, and has no part in this.

A part that needs a person opens one issue with the label `ready-for-human`, and its next good run closes it.
These are the promotion with the approval, the cluster track, the node track, the ready updates, the answers and the watch.

The build of `main` opens no issue. The status page shows it, as "Development build": it is red while the newest build
that passed or failed is one that failed, and names the jobs that failed. A build that still runs or was cancelled
does not count: each push to `main` cancels the build before it. Neither does the build of a tag or of another branch.
When no build passed or failed for three days, the page says that in red. The history has nothing of these builds.

The page "Releases" also shows what is on `main` and in no release yet, as "In preparation": the pull requests with a
change fragment, each by its `summary` or else its title, that the newest published release does not have, and for the
next cluster patch the new versions that need no decision. It also says what the last run of the cluster track waited
for, for example an open release pull request, and the day of that run. It is a preview: it makes nothing red or yellow,
and what could not be read is "Not available" there.

A job cannot tell that it did not run. So the watch says it of the cluster track, of the node track and of the promotion, and
the cluster track says it of the watch. The status page shows it of these four too, and of the weekly test, the ready
updates, the answers and the build of `main`. Nothing says it of `approval.yaml`, `lab-candidate.yaml`, `minor-release.yaml`,
`history.yaml` and `project.yaml`. When `restore-test.yaml` did not run, the promotion is red a day after the
release and names the missing result. The status page says of itself, after 26 hours, that it is out of date.

## GitHub's clock

A time in a workflow is the earliest one. GitHub starts the run hours later as a rule, now and then on the next day,
and from time to time not at all. So nothing here depends on the hour, and a run looks at the day on which it starts,
in UTC. What would cost a week or more has more than one time on its day, and a run that finds the work done does
nothing ([ADR-0026](adr/0026-github-has-the-only-clock-and-a-weekly-job-has-more-than-one-time.md)).

| Workflow | When a run is left out | When it runs twice |
|---|---|---|
| `promotion.yaml` | The next time of the same Thursday does it. Without any, a green release waits for a week. A run that starts on Friday promotes nothing, and is red when a green release waits | The later run has nothing to do: the release is Latest. It takes none that a person took back, because of the record on it. While the candidate is red, the one issue gets a comment only for new words. When nodes do not download the graph of the Latest release, the issue stays open |
| `cluster-track.yaml` | The next time of the same Monday does it. Without any, the updates and the cluster patch wait for two weeks | The later run does nothing when one of the same week ended well. After a red one, or when nobody can tell, it works again. That makes no second pull request and no second tag. But it writes the open pull request with the small updates new: its checks start again, and an auto-merge that a person turned on is off |
| `node-track.yaml` | The next time of the same Monday does it, and then the next Monday of the month. Without any in the whole month, the node patch waits for a quarter, or for a start by hand, and the watch is red | The later run does nothing when one of the same week ended well. Another one writes the open pull request new, and its image is built and tested again |
| `minor-release.yaml` | The next time of the same day does it, and then the next month. The watch is red from four months before an end of life, so nobody forgets it | The later run leaves an open pull request as it is |
| `release-watch.yaml` | The second time of the same Sunday does it. Without any, a security advisory is told a week later | It looks again |
| `vm-test-weekly.yaml` | A week without this test. It has one time only, because it takes several runners for half an hour | It tests again |
| `lab-candidate.yaml` | The next time of the same day does it. The tests of a candidate do not wait for the clock: the end of the build starts the first, and its green end the second, with Cilium. A retry does | It finds the test that is there |
| `approval.yaml` | A minor is asked for on the next day | It asks once for the same files |
| `ready-updates.yaml`, `update-answers.yaml` | The next run does it. A change on `main`, or an answer, starts one too | It finds its pull request |
| `build.yaml` | A day without the build of `main`. Each push has one | It builds again |
| `history.yaml`, `status-page.yaml` | The run after any other job does it | It adds only what is not there yet; it makes the page again |
| `docs-site.yaml` | It has no time. The run after any other build of a tag, promotion or approval finds what is missing | It finds nothing to do |
| `project.yaml` | The next run does it | It changes only what is not right yet |

## Who may write

Every workflow but `release-watch.yaml` begins with `contents: read`, and a job that needs more says so itself. The rules for a
workflow file are in [CONTRIBUTING.md](../CONTRIBUTING.md#workflows), and `test_workflow_rights.py` has a list of
each job that may write. In short:

| What | Which jobs | With |
|---|---|---|
| publish a release | `build.yaml`: `release`, `release-cluster-patch` | the run's own token |
| make a release Latest | `promotion.yaml`: `promote`; `approval.yaml`: `promote` | the run's own token |
| push an image | `build.yaml`: `build-image`, `push-manifest`; `headlamp-plugin.yaml`: `image` | the run's own token |
| push to `history` | `history.yaml`: `write` | the run's own token |
| replace the branch `docs-site` | `docs-site.yaml`: `write`. Its job `build`, which runs npm, may write nothing | the run's own token |
| open an issue, comment on it and close it | `promotion.yaml`, `approval.yaml`, `cluster-track.yaml`, `node-track.yaml`, `minor-release.yaml`, `ready-updates.yaml`: `report`; `update-answers.yaml`: `report`, `reply`; `release-watch.yaml`: `watch` | the run's own token |
| start or cancel a run | `lab-candidate.yaml`: `start`, `next`; `node-track.yaml`: `candidate`; `minor-release.yaml`: `candidate`, `lab`; `release-watch.yaml`: `node-patch`; `approval.yaml`: `close` | the run's own token |
| publish the status page | `status-page.yaml`: `publish`. Its job `ai` may only say who it is | the run's own token |
| push a branch, open and merge a pull request, push a tag | the jobs of the cluster track, the node track, the minor release, the ready updates and the answers that are in the environment `release-bot`. The one of the minor release only pushes its branch and opens the pull request | the key of the release bot |
| write the GitHub Project | `project.yaml`: `sync` | a token of the owner |

The release bot is a GitHub App, because a push, a tag or a pull request that a run makes with its own token
starts no checks and no build.

Three lines hold everywhere:

- a job that renders upstream's charts, or runs an image, has no key, and a job with a key runs only code of `main`, and asks again for
  everything that decides a merge or a tag. What it takes over is text for people;
- nothing that a pull request starts can write to the repository;
- a job in the lab has no credential that can write, and its word counts for the lab test only
  ([ADR-0023](adr/0023-the-lab-is-one-borrowed-vm-with-the-nodes-inside.md)). What registers the lab's machines can be a
  key that administers the repository. It stays outside of the VM that runs the job:
  [lab-runner.md](lab-runner.md#on-kubernetes).

## What it needs on GitHub

Settings of the repository, which no file in it can make. This is the list for a new repository, and what to look
at after somebody changed the settings.

| Setting | What it has to be | Without it |
|---|---|---|
| **The release bot** | A GitHub App with the repository permissions Contents and Pull requests, both "Read and write", installed on this repository only. Its login is in the code: `RELEASE_BOT` in `classifier.py`, and its number in `bot_owned.py` | the jobs with the key are red |
| Variable `K4ALL_BOT_CLIENT_ID` | the client ID of the App | the same |
| Environment `release-bot` | the secret `K4ALL_BOT_PRIVATE_KEY`, a private key of the App; the deployment branch `main` and no other | the same. With another branch in the list, that branch could use the key |
| Environment `release-approval` | reviewers, `main` only: [below](#the-environment-for-the-approval) | no minor is ever asked for |
| Environment `github-pages`, and Pages | Settings > Pages > Source: "GitHub Actions"; `main` only | the page is only an artifact of its run |
| Ruleset for `main` | no deletion, no forced push, a pull request before each merge, and four required checks: `lint-and-test`, `chart-pins`, `coupled-pins`, `kind-e2e`. No bypass, also not for the bot. It asks for no approval: GitHub would refuse each merge of the bot | without the required checks the bot merges nothing: it asks whether `main` requires them |
| General > Pull Requests | "Allow merge commits" is on, and in the ruleset too | the bot cannot merge |
| The packages on `ghcr.io` | public, and this repository may write to them | no node can take a release, or the build is red |
| Branch `history`, and its ruleset | [release-history.md](release-history.md#making-the-branch) | each run of `history.yaml` says that the branch is missing, and is green |
| Branch `docs-site` | nothing: `docs-site.yaml` makes it. No ruleset may forbid a forced push to it | the documentation stays as it is, and its runs are red |
| Label `ready-for-human` | must exist | no issue can be opened |
| Label `hold` | must exist, to stop a pull request of the bot with it | the other two ways to stop still work: a draft, or a review that asks for changes |
| Actions > General, approval for workflows of a fork | "Require approval for all external contributors" | anybody can send a job to the lab: [lab-runner.md](lab-runner.md#pull-requests-stay-out) |
| A lab | [lab-runner.md](lab-runner.md) | releases wait: none is promoted without its lab test |
| Four secrets for the AI texts | [status-page-ai-texts.md](status-page-ai-texts.md#access) | the page has no such texts, and nothing is red |
| Secret `K4ALL_PROJECT_TOKEN` | a classic token of the owner of the Project with the scope `project` and no other. GitHub has nothing smaller for the Project of a user, so it can write each Project of the owner | the Project stays as it is, and only a run by hand is red. When the token has expired, each run is red |

To see what is there, in a checkout. It prints names, and never a value. A workflow that is not in the tables above comes
from another branch:

```bash
gh workflow list --all
gh variable list; gh secret list; gh secret list --env release-bot
gh api 'repos/{owner}/{repo}/environments' --jq '.environments[].name'
gh api 'repos/{owner}/{repo}/rules/branches/main' \
  --jq '.[] | select(.type == "required_status_checks") | .parameters.required_status_checks[].context'
gh api 'repos/{owner}/{repo}/actions/permissions/fork-pr-contributor-approval'
```

### The environment for the approval

The run of `approval.yaml` asks nobody while the environment
`release-approval` is not there, has no required reviewer, or lets an administrator go on
without a review: a job in it would run without a yes. The issue of the promotion then says
so. GitHub takes up to six reviewers, users or teams. Each needs read access to the
repository. An administrator makes it, with the ids that `gh api users/NAME --jq .id` gives:

```bash
gh api --method PUT repos/OWNER/REPOSITORY/environments/release-approval --input - <<'EOF'
{"wait_timer": 0, "prevent_self_review": false, "can_admins_bypass": false,
 "reviewers": [{"type": "User", "id": 1}, {"type": "User", "id": 2}],
 "deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
EOF
gh api --method POST repos/OWNER/REPOSITORY/environments/release-approval/deployment-branch-policies \
  -f name=main -f type=branch
gh api repos/OWNER/REPOSITORY/environments/release-approval     # read it back
```

`prevent_self_review` stays off: GitHub counts who last changed the schedule as the one who
started a daily run, and that person could not approve it.

## When the repository gets another owner

GitHub redirects the links and the `git` addresses of a repository that moves, for as long as nobody makes a new
repository or a fork at the old place. What it does not take along, or not alone:

- **The images stay with the old owner.** The packages on `ghcr.io` belong to the account and not to the
  repository. A node takes each release from `ghcr.io/gpillon/k4all-bootc`: that is the default in the upgrade tool, which
  `image` in `/etc/k4all-upgrade.yaml` can change, and from the upgrade graph a node takes only the digest. But the build
  pushes to `ghcr.io/<owner of the repository>/k4all-bootc`. So after a move a release must be under the old name too, or
  no node can go there. That needs a credential of the old account and a step that no workflow has: GitHub removes the
  link between a package and a repository that moves. The same goes for the images of k4all-operator, of the Headlamp
  plugin, for `k4all-metadata` and for the tools.
- **The next build refuses the graph.** It has the full address of the manifest of each cluster patch, with the old name,
  and `build-graph.py` takes only addresses of its own repository. This needs a change in the code before the first
  release at the new place.
- **The release bot stays with the old owner.** A private GitHub App can be installed only on the account that owns it.
  Transfer the App to the new owner too, and install it there. A new App needs its login and its number in the code. The
  same goes for the App of a lab.
- **The address of the status page changes.** GitHub does not redirect a page of GitHub Pages.
- **The old place must stay empty.** Every node and every operator reads the upgrade graph from
  `https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json`, and only the redirect brings them
  to the new place. The links that published tools print go there too.

In the repository `git grep -n gpillon` finds each place with the old name. The ones that change what a program does:

| Where | What |
|---|---|
| `bootc/overlay/usr/local/bin/k4all-upgrade`, `k4all-utils`, `bootc/scripts/k4all-bridge.sh` | the address of the graph, the name of the image, the links that they print |
| `bootc/upgrade/` | the names that the scripts have when `GITHUB_REPOSITORY` is not set, and the links of the release texts and the status page. Do not only replace the name in `release_planner/site.py`: the events on the branch `history` have links with the old one, and the page takes one name only. It has to know both |
| `bootc/overlay/usr/local/share/k4all-release.yaml`, `bump-policy.yaml`, `bootc/Containerfile`, `.github/workflows/kind-e2e.yaml` | the images, the releases and the repository of k4all-operator, and the images of the Headlamp plugin |
| `headlamp-plugin/` | the address of the graph, and the links |
| `bootc/scripts/`, `bootc/Makefile` | the image that a build by hand makes, and puts into an ISO |
| `k4all-anaconda-addon/` | a link that the installer prints |
| `bootc/tests/lab/runner/` | the repository that a lab registers with. A lab has the name in its own settings too |
| the federation rule in the Claude Console | the condition names the repository: [status-page-ai-texts.md](status-page-ai-texts.md#access) |

On GitHub, look at each row of [What it needs on GitHub](#what-it-needs-on-github) again after the move.
