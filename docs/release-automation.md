# How the release automation is built

Which workflow does what, what it may do, and what it needs on GitHub. For who administers the
repository, and for who changes a workflow. How to work with releases is in
[upgrades.md](upgrades.md#how-releases-are-cut).

## The parts

- **A workflow** in `.github/workflows/` starts by the clock, after a push or by hand.
- **A script** in `bootc/upgrade/` fetches the facts from GitHub, from the registries and from the lab. It
  knows no rule.
- **The release planner**, `bootc/upgrade/release-planner.py`, reads the facts and gives the verdict. It never
  reads the network. A fact that is missing is red
  ([ADR-0021](adr/0021-the-release-rules-are-one-program-that-reads-facts.md)).
- **Data that people change** by pull request says what is allowed:

  | File in `bootc/upgrade/` | It has |
  |---|---|
  | `releases.yaml` | the releases, and which are blocked or given up |
  | `bump-policy.yaml` | the components, where their versions come from, and the switches of the automation |
  | `holds.yaml` | the updates that somebody postponed or declined |
  | `acceptances.yaml`, `acknowledgements.yaml` | the CRD changes accepted for a minor; the advisories that somebody looked at |
  | `ai-texts.yaml` | the model, the limits and the switch of the AI texts |

Nothing else keeps a state, and no server of our own runs. What was tested and promoted is on the release
itself, as a file, and in [the history](release-history.md).

## The workflows

Times are UTC. A switch that says `report-only` means off: the workflow then says what it would do, and does
nothing. So does a dry run, which is what a start by hand gives where the table says so.

**On a pull request**

| Workflow | It checks | `main` requires it |
|---|---|---|
| `checks.yaml` | the unit tests and the linters. The job is `lint-and-test` | yes |
| `kind-e2e.yaml` | the operator's end-to-end test with the changed release manifest | yes |
| `chart-pins.yaml` | what a new chart changes in CRDs, values and images | yes |
| `coupled-pins.yaml` | that versions which belong together move together | yes |
| `next-release.yaml` | whether the release that it prepares may be tagged | no |
| `change-fragment.yaml` | the [change fragment](../CONTRIBUTING.md#change-fragments). It only warns | no |
| `release-pins.yaml` | that each pinned image, chart and URL exists. It only warns | no |

**For a release**

| Workflow | It does | When |
|---|---|---|
| `build.yaml` | builds the images and the ISOs, tests them in VMs, publishes the release as a candidate, and tests its published files | the push of a tag. For `main` only the unit tests and the image: each push, and every day 03:00 |
| `vm-test.yaml` | installs and upgrades one node in a VM | called by `build.yaml` and by the weekly test |
| `lab-candidate.yaml` | starts the lab test of a candidate that needs one | after each build, and every 3 hours at :23. By hand: a dry run |
| `lab.yaml` | tests on a cluster in [the lab](lab-runner.md) | started by the one above, or by hand |
| `promotion.yaml` | makes a patch with every check green the Latest release | Thursday 07:37. By hand: a dry run |
| `approval.yaml` | shows a minor with every check green to its reviewers, and promotes it after their yes | every day 15:47, or by hand |

**For the versions of the components**

| Workflow | It does | When | Switch in `bump-policy.yaml` |
|---|---|---|---|
| `cluster-track.yaml` | moves the versions with a small update, in one pull request, and merges it. Then it cuts a cluster patch | Monday 06:17, in even ISO weeks. By hand: a dry run | `autoMerge` for the merge, `autoCut` for the cut |
| `ready-updates.yaml` | keeps a pull request for each bigger update, and never merges one | every day 04:41 and 07:41, and when `main` changes a hold, a pin or the policy. By hand: a dry run | `readyUpdates` |
| `update-answers.yaml` | writes the answers "Later" and "No" into `holds.yaml` | when somebody answers, and every day 05:23. By hand: a dry run | `updateAnswers` |

**To look and to tell**

| Workflow | It does | When |
|---|---|---|
| `release-watch.yaml` | looks for new versions, security advisories, versions without support, and jobs that did not run | Sunday 05:43, or by hand |
| `vm-test-weekly.yaml` | tests the Latest release once more | Sunday 03:17, or by hand |
| `history.yaml` | writes the events of the releases to the branch `history` | after the runs of the others, and every day 03:53 and 15:53 |
| `status-page.yaml` | makes [the status page](https://gpillon.github.io/k4all/) | after the runs of the others, and every day 04:23 and 16:23 |

`headlamp-plugin.yaml` tests and builds the Headlamp plugin, and has no part in this.

A part that needs a person opens one issue with the label `ready-for-human`, and its next good run closes it.
These are the promotion with the approval, the cluster track, the ready updates, the answers and the watch.

A job cannot tell that it did not run. So the watch says it of the cluster track and of the promotion, and the
cluster track says it of the watch. No other job looks at the status page: the page itself says, after 26
hours, that it is out of date.

## Who may write

Every workflow begins with `contents: read` or less, and a job that needs more says so itself. The rules for a
workflow file are in [CONTRIBUTING.md](../CONTRIBUTING.md#workflows), and `test_workflow_rights.py` has a list of
each job that may write. In short:

| What | Which jobs | With |
|---|---|---|
| publish a release | `release` and `release-cluster-patch` of the build | the run's own token |
| make a release Latest | `promote` of the promotion and of the approval | the run's own token |
| push an image | the build, and the Headlamp plugin | the run's own token |
| push to `history` | `write` of the history | the run's own token |
| push a branch, open and merge a pull request, push a tag | the jobs of the cluster track, the ready updates and the answers that are in the environment `release-bot` | the key of the release bot |

The release bot is a GitHub App, because what a run does with its own token starts no other workflow: its pull
request would have no checks, and its tag no build.

Three lines hold everywhere:

- a job that renders upstream's charts has no key, and a job with a key takes none of its words as true: it asks
  again, with the code of `main`;
- nothing that a pull request starts can write to the repository;
- the lab has no credential that can write, and its word counts for the lab test only
  ([ADR-0023](adr/0023-the-lab-is-one-borrowed-vm-with-the-nodes-inside.md)).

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
| Ruleset for `main` | no deletion, no forced push, a pull request before each merge, and four required checks: `lint-and-test`, `chart-pins`, `coupled-pins`, `kind-e2e`. No bypass, also not for the bot | the bot merges nothing: it asks whether `main` requires them |
| Branch `history`, and its ruleset | [release-history.md](release-history.md#making-the-branch) | each run of `history.yaml` says that the branch is missing, and is green |
| Label `ready-for-human` | must exist | no issue can be opened |
| Label `hold` | must exist, to stop a pull request of the bot with it | the other two ways to stop still work: a draft, or a review that asks for changes |
| Actions > General, approval for workflows of a fork | "Require approval for all external contributors" | anybody can send a job to the lab: [lab-runner.md](lab-runner.md#pull-requests-stay-out) |
| A lab | [lab-runner.md](lab-runner.md) | releases wait: none is promoted without its lab test |
| Four secrets for the AI texts | [status-page-ai-texts.md](status-page-ai-texts.md#access) | the page has no such texts, and nothing is red |

To see what is there, in a checkout. It prints names, and never a value:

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
repository or a fork at the old place. Three things it does not redirect, or not alone:

- **The images stay with the old owner.** The packages on `ghcr.io` belong to the account and not to the
  repository. A node takes each release from `ghcr.io/gpillon/k4all-bootc`: the name is in the upgrade tool and
  in the state of each node, and the upgrade graph has only digests. But the build pushes to
  `ghcr.io/<owner of the repository>/k4all-bootc`. So after a move a release must be under the old name too, or no
  node can go there. The same goes for the images of k4all-operator, of the Headlamp plugin and of the tools.
- **The address of the status page changes.** GitHub does not redirect a page of GitHub Pages.
- **The old place must stay empty.** Every node and every operator reads the upgrade graph from
  `https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json`, and only the redirect brings them
  to the new place. The links that published tools print go there too.

In the repository the old name is in these places. `git grep -n gpillon` finds them all:

| Where | What |
|---|---|
| `bootc/overlay/usr/local/bin/k4all-upgrade`, `k4all-utils` | the address of the graph, the name of the image, the links that they print |
| `bootc/upgrade/` | the names that the scripts have when `GITHUB_REPOSITORY` is not set, and the links of the release texts and the status page |
| `bootc/overlay/usr/local/share/k4all-release.yaml`, `bump-policy.yaml`, `bootc/Containerfile` | the images and the releases of k4all-operator and of the Headlamp plugin |
| `bootc/tests/lab/runner/` | the repository that a lab registers with |
| the federation rule in the Claude Console | the condition names the repository: [status-page-ai-texts.md](status-page-ai-texts.md#access) |

On GitHub, look at each row of [What it needs on GitHub](#what-it-needs-on-github) again after the move.
