# SPDX-License-Identifier: GPL-3.0-or-later
"""Every sentence of the status site (k4all#394). Another language is another
dictionary with the same keys; nothing else has a sentence.

The page is a public window on the state of k4all. It states facts and speaks to
nobody:

- No reader and no writer: no "you", "we" or "our", no "a person", no question.
  What the project has to do is a fact too: "Next step", as a noun phrase.
- A title is a noun phrase or a state. A sentence only for a cause, an effect or a
  next step, short and in the present tense.
- A state is one of the words of STATES, and the same word everywhere. A date or a
  condition can follow it: "On hold until 31 March 2027".
- A title and a state say what the thing means for the releases, and the label of a
  date what happens on that day.
- The usual words of the trade (release, chart, node, cluster), never the internal
  ones of GLOSSARY.md, and in a title, a state or a label none of the repository
  (merge, pin, main branch). What is not known is "Not available".

Tests refuse a word of address, a question mark, an internal word and a state that
is not in STATES. The reason of a hold is its field "public" in holds.yaml, as it is there.

{name} is a fact. A sentence with a fact that is not known, or does not apply, is
left out, so a sentence needs no "if". A pair is (for one, for {count}).
"""

from release_planner import history_texts

STATES = (
    # the condition of k4all, and of each thing on the page: the four colours
    "Problem", "Action pending", "Notice", "Normal",
    # a test, a step of a release, a run
    "Passed", "Failed", "Running", "Queued", "Pending", "Scheduled", "Overdue", "Blocked",
    "No result", "Not run", "Not required", "Not available",
    # a release
    "Withdrawn",
    # an update of a component
    "Decision open", "On hold", "Too new", "Ready", "Manual",
    # a job
    "Ticket open", "Resolved", "Disabled",
)

EN = {
    "lang": "en",
    "site": "k4all release status",
    "name": ("k4all", "Release status"),
    "description": "Release status of k4all: the current and the upcoming release, component "
                   "updates, automation and release history. k4all installs a ready-to-use "
                   "Kubernetes node on home servers and virtual machines.",
    "weekdays": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "months": ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"),
    "and": "{first} and {last}",
    "none": "–",

    # --- the age, and the end of the page ---
    "made": "Updated {day}, {time} UTC",
    "ageNew": "(under 2 h ago)",
    "ageHours": "({n} h ago)",
    "ageDays": "({n} days ago)",
    "wrongClock": "(age not available: the clock of this device is behind)",
    "madeNote": "Updated several times a day. A page that is more than a day old is out of date.",
    "oldTitle": "This page is out of date.",
    "oldText": "{made}. Updates come several times a day, so the job that generates the page "
               "has stopped.",
    "oldLink": "Status page runs",
    "oldAnswer": "Status not available: page out of date",
    "source": "Generated from public data on GitHub.",
    "footer": {"repository": "Source code", "docs": "Documentation", "releases": "All releases",
               "wiki": "Wiki", "data": "Status as JSON", "runs": "Status page runs"},

    # --- the condition ---
    # the four colours: a word of STATES
    "colours": {"red": "Problem", "orange": "Action pending", "yellow": "Notice",
                "green": "Normal"},
    "status": "Status: {state}.",
    "conditions": {"nothing": "No open problems or actions", "look": "No open problems or actions",
                   "not-known": "Status incomplete: some data is not available"},
    "counts": {"red": ("1 problem", "{count} problems"),
               "orange": ("1 pending action", "{count} pending actions"),
               "yellow": ("1 notice", "{count} notices"),
               "updates": ("1 component update: {states}", "{count} component updates: {states}")},
    # how many of them have which state, by its word
    "countsByState": {"Decision open": ("1 decision open", "{count} decisions open"),
                      "Scheduled": "{count} scheduled", "Pending": "{count} pending",
                      "Too new": "{count} too new", "On hold": "{count} on hold",
                      "Ready": "{count} ready", "Manual": "{count} manual"},

    # --- the pages ---
    "pages": {"index.html": "Overview", "releases.html": "Releases",
              "components.html": "Components", "automation.html": "Automation",
              "history.html": history_texts.EN["page"]},
    "navigation": "Pages",
    "aboutPage": {"releases.html": "The upcoming release, the current one and the ones before it.",
                  "components.html": "Newer versions of the components of k4all, and when they "
                                     "enter a release.",
                  "automation.html": "The jobs that check, prepare, test and publish the releases.",
                  "history.html": history_texts.EN["about"]},
    "history": history_texts.EN,

    # --- the headings ---
    "headings": {"previous": "Previous releases", "current": "Current release",
                 "upcoming": "Upcoming release", "red": "Problems", "orange": "Pending actions",
                 "yellow": "Notices", "preparation": "In preparation"},
    "next": "Next step",
    "command": "Command",
    "validation": "Validation",
    # who wrote the text beside it (ai_texts.py) and from what, which is a link
    "ai": {"notes": ("Not checked. Written by an AI model from", "upstream's release notes"),
           "log": ("Not checked. First guess of an AI model at the cause, from", "the log of the run")},
    "notTested": "Not run. The tests run on the pull request of the update.",
    "choices": {"accept": "Accept the update", "later": "Postpone", "no": "Decline"},
    "buttons": "Each choice opens a prepared form or pull request on GitHub and takes effect after "
               "its confirmation there.",

    # --- the links, by what they open: the first part of an address that fits ---
    "links": (("/issues/", "Ticket"), ("/pull/", "Pull request"), ("/actions/runs/", "Run details"),
              ("/workflows/lab.yaml", "Lab runs"), ("/workflows/promotion.yaml", "Promotion runs"),
              ("/workflows/approval.yaml", "Approval runs"),
              ("/workflows/status-page.yaml", "Status page runs"),
              ("/workflows/build.yaml", "Build runs"), ("/workflows/", "Workflow"),
              ("/releases/tag/", "Release notes"), ("holds.yaml", "Updates on hold"),
              ("bump-policy.yaml", "Update policy"), ("#acknowledgements", "Exception procedure"),
              ("#promoting", "Promotion procedure"), ("#approving", "Approval procedure"),
              ("/docs/", "Release procedure")),
    "otherLink": "Details",
    "news": "Upstream release notes",
    "notes": "Release notes",

    # --- the type of an update ---
    "why": {"major": "major version", "feature": "new features",
            "package": "changes of the chart settings",
            "step": "additional upgrade step for older clusters",
            "always": "manual approval by policy"},

    # --- the things, by kind ---
    # title, text (sentences: cause and effect), facts ((label, value), ...) and next.
    # An update is a row of the table: state is a word of STATES and what follows it,
    # with the comma or the space between them, and the facts are the details.
    "kinds": {
        "stopped": {
            "title": "{stoppedTitle}",
            "text": ("{stoppedWhy}", "{current} remains the current release."),
            "next": "{stoppedDo}"},
        "security": {
            "title": ("1 security advisory affects the current release",
                      "{count} security advisories affect the current release"),
            "text": "The severity does not allow waiting for the next scheduled release.",
            "facts": (("Found by", "Weekly check"),),
            "next": ("A release with the fix, or a documented exception.", "{again}")},
        "lab-release": {
            "title": "{version}, the current release, failed a lab test",
            "facts": (("Test date", "{last}"), ("Environment", "Multi-node cluster")),
            "next": "One repeat of the test. After a second failure, a fix in the next release."},
        # the same, when the current release has the system image of that one
        "lab-release-image": {
            "title": "{version} failed a lab test",
            "text": "{newest}, the current release, has the system image of {version}.",
            "facts": (("Test date", "{last}"), ("Environment", "Multi-node cluster")),
            "next": "One repeat of the test. After a second failure, a fix in the next system "
                    "image."},
        "weekly-failed": {
            "title": "Weekly test of the current release failed",
            "text": "The release itself is unchanged, so the cause is outside, for example a "
                    "download. After a second failure, new installations are probably affected.",
            "facts": (("Test date", "{last}"),),
            "next": "A repeat of the test, and a repair of the failed step."},
        # the same, when it ran before the current release was there
        "weekly-before": {
            "title": "Weekly test of {last} failed",
            "text": "The run tested the release before {version}.",
            "next": "A repeat of the test with {version}."},
        "run-failed": {
            "title": "{machine} failed",
            "text": "{noTicket}",
            "facts": (("Last run", "{last}"),),
            "next": "A repeat of the run. After a second failure, a repair of the job."},
        "main-failed": {
            "title": "{machine} failed",
            "text": "The build of a release runs the same tests and can fail too.",
            "facts": (("Build date", "{last}"),),
            "next": "One repeat of the failed jobs. After a second failure, a fix."},
        "late": {
            "title": "{machine} overdue",
            "text": "Changes since the last run may be missing on this page.",
            "facts": (("Last run", "{last}"), ("Last run", "{never}")),
            "next": ("A manual start of the workflow.", "{form}")},
        # the same for the build of main, where only a run with a result counts
        "late-build": {
            "title": "{machine} overdue",
            "text": "No build has passed or failed for several days. Errors in the next release can "
                    "stay unnoticed.",
            "facts": (("Last result", "{last}"),),
            "next": "A manual start of the workflow."},
        "off": {
            "title": "{machine} disabled",
            "text": "GitHub disables a scheduled workflow after a long time without activity. It "
                    "can also be disabled by hand.",
            "next": "Activation of the workflow."},
        "end-of-life-over": {
            "title": "{product} {version} without support since {end}",
            "text": "k4all releases are based on it, and new security problems in it stay open.",
            "next": "A minor release with a newer {product}."},
        "changed-files": {
            "title": "Files of the current release differ from the tested files",
            "text": "They were changed after the tests, and installations use the changed files.",
            "next": "Withdrawal of the release, or documentation of an intended change."},
        "other-graph": {
            "title": "Clusters do not receive the upgrade data of the current release",
            "text": "The published upgrade data are out of date, changed or missing. Upgrades can be "
                    "missing or incorrect.",
            "next": "A new check at the next promotion run. Withdrawal of the release if the "
                    "difference stays."},
        "published-files": {
            "title": "Published file missing or incorrect",
            "text": "Clusters that need the file cannot upgrade.",
            "next": ("Restoration of the file that the ticket names.", "{again}")},
        "pull-failed": {
            "title": "Prepared component updates failed a test",
            "facts": (("Content", "{what}"),),
            "next": "A repair in the pull request, or closing it. The next update preparation "
                    "then creates a new one."},
        "own-work": {
            "title": "Prepared component updates changed by hand",
            "text": "Automatic updates are paused while the pull request is open.",
            "next": "Merge or closing of the pull request."},
        "refused": {
            "title": ("1 component update incompatible: {names}",
                      "{count} component updates incompatible: {names}"),
            "text": "The new chart rejects the k4all settings, or no longer has a required part.",
            "next": ("A correction of the incompatibility that the ticket names.", "{again}")},
        "unchecked": {
            "title": ("{machine} incomplete: 1 check without a result",
                      "{machine} incomplete: {count} checks without a result"),
            "text": "Unread data can hide a problem.",
            "next": ("A repeat of the run, which is often sufficient.", "{again}")},
        "not-known-long": {
            "title": "Status data not available since {since}",
            "facts": (("Not available", "{missing}"),),
            "next": "A repair of the job that generates this page."},
        "updates-not-known-long": {
            "title": "Versions of {names} not available since {since}",
            "text": "The upstream source does not respond. New versions and security fixes stay "
                    "undetected.",
            "next": "A correction of the source address in the update policy."},
        "asked": {
            "title": "{machine} opened a ticket",
            "text": "The subject of the ticket has no classification here.",
            "next": ("Processing of the ticket.", "{again}")},

        "withdrawn": {
            "title": "Current release {version} withdrawn",
            "text": "Clusters no longer upgrade to it. Clusters that already run it stay on it.",
            "next": "A new release."},
        "pull": {
            "title": "Prepared component updates await approval",
            "facts": (("Content", "{what}"),),
            "next": "Merge of the pull request, or closing it until the next update preparation."},
        "pull-held": {
            "title": "Prepared component updates paused",
            "facts": (("Content", "{what}"), ("Cause", "{stopped}")),
            "next": "End of the pause, or closing the pull request. The next update "
                    "preparation then creates a new one."},
        "pull-stuck": {
            "title": "Prepared component updates stalled",
            "facts": (("Content", "{what}"), ("Cause", "{stuck}")),
            "next": "Review of the pull request, or closing it. The next update preparation then "
                    "creates a new one."},
        "candidate-lab": {
            "title": "{version}: lab result not available",
            "text": "Published, not yet the current release. A lab run that names no release "
                    "cannot be assigned to this version.",
            "next": "Lab result, then approval. A passed lab run of the published files is "
                    "sufficient."},
        "candidate-no-lab": {
            "title": "{version} without a lab result",
            "text": ("Published, not yet the current release.", "{noResult}", "{runsNow}",
                     "{alsoManual}"),
            "facts": (("Published", "{since}"),),
            "next": "{labDo}"},
        "candidate-ready": {
            "title": "{version} awaits approval",
            "text": ("Published, not yet the current release.", "{labDone}"),
            "next": "Approval, which makes {version} the current release."},
        "candidate-person": {
            "title": "{version} awaits a manual test",
            "text": ("Published, not yet the current release.", "{untestedWhy}",
                     "Component updates are paused until the approval."),
            "facts": (("Published", "{since}"),),
            "next": ("{untestedDo}", "{thenDo}")},
        "candidate-look": {
            "title": "{version} awaits a manual check",
            "text": ("Published, not yet the current release.", "{lookWhy}",
                     "Component updates are paused until the approval."),
            "facts": (("Published", "{since}"),),
            "next": ("{lookDo}", "{thenDo}")},
        "candidate-big": {
            "title": "{version} awaits approval",
            "text": ("Published, not yet the current release. A minor release always has a manual "
                     "approval.", "Until the approval or the withdrawal of {version}, no component release "
                     "and no system image becomes the current release."),
            "facts": (("Approval request", "open since {since}"),),
            "next": "Approval or rejection of the request on GitHub."},
        "candidate-rejected": {
            "title": "{version} rejected",
            "text": ("Published, and not approved as the current release.",
                     "{current} remains the current release.",
                     "Until its approval or withdrawal, no component release and no system image becomes "
                     "the current release."),
            "facts": (("Rejected", "{since}"),),
            "next": "A new approval request, or the withdrawal of {version}. After a withdrawal, an "
                    "urgent update of the current release line is possible, and the next minor release "
                    "replaces {version}."},
        "candidate-no-review": {
            "title": "{version}: approval not possible",
            "text": "Published, not yet the current release. A minor release always has a manual "
                    "approval, and GitHub has no reviewer for it.",
            "next": "Setup of the reviewers in the repository settings."},
        "decision": {
            "title": "{short}: decision open",
            "state": ("Decision open", (", overdue since {overdueFrom}", ", due {askUntil}")),
            "facts": (("Current version", "{from}"), ("New version", "{to}"),
                      ("Released", "{released}"), ("First version of this line", "{first}"),
                      ("Also available", "{also}"), ("Type of change", "{whys}"),
                      ("Hold expired", "{ended}"), ("Decision due", "{askUntil}"),
                      ("Decision overdue", "since {overdueFrom}")),
            "next": "Approval with a pull request that changes the version, or an entry in the "
                    "list of updates on hold with a reason and an end date.",
            "nextChoices": "Approval, postponement or refusal of the update."},
        "by-hand": {
            "title": "{short}: manual update required",
            "text": "The update is more than a change of version, so automation does not prepare "
                    "it.",
            "state": ("Manual", (", not prepared yet",)),
            "facts": (("Current version", "{from}"), ("New version", "{to}"),
                      ("Released", "{released}")),
            "next": "A pull request with the new version. The entry {key} in the update policy "
                    "has the requirements."},
        "by-hands": {
            "title": ("1 component update requires manual preparation",
                      "{count} component updates require manual preparation"),
            "text": "Details are not available here: the upstream versions could not be read.",
            "next": "A pull request for each update that the ticket names."},
        "system-due": {
            "title": "Next system image overdue",
            "text": "{highs}",
            "facts": (("Updates available since", "{skipped}"), ("Ready since", "{sinceReady}"),
                      ("Content", "{brings}")),
            "next": "A system image release with all of these updates."},
        "merged-long": {
            "title": ("1 component update ready, next release overdue",
                      "{count} component updates ready, next release overdue"),
            "facts": (("Content", "{changes}"), ("Ready since", "{since}")),
            "next": "{mergedDo}"},
        "end-of-life": {
            "title": "{product} {version}: end of support on {end}",
            "text": "k4all releases are based on it.",
            "next": "A minor release with a newer {product}."},
        "lab-other": {
            "title": "{version} failed a lab test",
            "text": "This is not the current release.",
            "facts": (("Test date", "{last}"),),
            "next": "A fix, or a lab test of the newest release if {version} is no longer "
                    "relevant."},
        "decisions": {
            "title": ("1 decision about a component update open",
                      "{count} decisions about component updates open"),
            "text": "Details are not available here: the upstream versions could not be read.",
            "next": "A decision for each update that the ticket names."},

        "not-known": {
            "title": "Status data not available",
            "text": "The next update of this page repeats the query.",
            "facts": (("Not available", "{missing}"),)},
        "updates-not-known": {
            "title": "Versions of {names} not available",
            "text": "The upstream source did not respond. The next update of this page repeats the "
                    "query."},
        "candidate-not-known": {
            "title": "{version}: progress not available", "text": "{unsure}"},
        "candidate-lab-waits": {
            "title": "{stepNow}",
            "text": ("Published, not yet the current release.", "{noResult}", "{runsNow}",
                     "{alsoManual}"),
            "facts": (("Published", "{since}"),),
            "next": "Lab result. After three days without one, the release needs a manual check."},
        "candidate-lab-again": {
            "title": "{version}: second lab test pending",
            "text": ("The first lab test passed. A second one was started by hand, and the release "
                     "waits for its end. If no lab takes it within a day, the first result counts.",
                     "{alsoManual}")},
        "candidate-early": {
            "title": "{version} becomes the current release on {later}",
            "text": "All tests passed. The release is less than a day old at the next promotion, so "
                    "the following one includes it."},
        "candidate-overtaken": {
            "title": "{version} superseded by {newer}",
            "text": "Published, never the current release. {newer} takes its place."},
        "candidate-next": {
            "title": "{version} waits for {older}",
            "text": "Not published yet. Only one release is in progress at a time, so the build does "
                    "not go on while {older} is in progress.",
            "next": "{behindDo}"},
        "pull-waits": {
            "title": "Prepared component updates wait for {release}",
            "text": "All tests passed. No update is added while a release is in progress. The next "
                    "update preparation after {release} includes them.",
            "facts": (("Content", "{what}"),)},
        "system-soon": {
            "title": "{systemTitle}",
            "text": ("{highs}", "{starts}"),
            "facts": (("Expected in a release by", "{asks}"), ("Ready since", "{sinceReady}"),
                      ("Content", "{brings}"))},
        "merged": {
            "title": ("1 component update ready for the next release",
                      "{count} component updates ready for the next release"),
            "facts": (("Content", "{changes}"), ("Ready since", "{since}"),
                      ("Expected in a release by", "{asks}"))},
        "security-unsure": {
            "title": ("1 security advisory: affected versions not stated",
                      "{count} security advisories: affected versions not stated"),
            "text": "Rated \"high\" in the security list of {lists}. Found by the weekly check of "
                    "{checked}.",
            "next": "Manual assessment, then a documented exception. A new release does not close "
                    "this notice."},
        "security-part": {
            # not "affects": the notice stays while nobody can compare the versions
            "title": ("1 security advisory for {names}", "{count} security advisories for {names}"),
            "text": "Rated \"high\" in the security list of Kubernetes. Found by the weekly check of "
                    "{checked}.",
            "next": "A component release with the fixed version, or a documented exception."},
        "needs-lab": {
            "title": "{short}: scheduled, lab test required",
            "state": ("Scheduled", (", preparation on {next}", ", lab test required"))},
        "asks-soon": {
            "title": "{short}: decision open from {counts}",
            "state": ("Too new", (" until {counts}, then a decision",))},
        "hold-ends": {
            "title": "{short}: on hold until {until}",
            "state": ("On hold", (" until {until}",)),
            "facts": (("Reason", "{reason}"), ("First version of this line", "{first}"),
                      ("Also available", "{also}"))},
        "answered": {
            "title": ("{machine}: 1 finding resolved", "{machine}: {count} findings resolved"),
            "text": "The run on {next} closes the ticket if it has no new finding."},
        "no-result": {
            "title": "{machine} of {last} without a result",
            "text": ("The run was cancelled, or exceeded its time limit.", "{nextRun}")},
        # the same in the lab, where a run has no schedule
        "no-result-lab": {
            "title": "Lab test of {last} without a result",
            "text": "The run was cancelled, exceeded its time limit, found no lab or had invalid "
                    "input. It says nothing about a release."},
        "lab-extra": {
            "title": "Additional lab test of {version} failed",
            "text": "The approval of the release does not depend on this test.",
            "facts": (("Test date", "{last}"),)},
        "lab-failed": {
            "title": "Lab test of {last} failed",
            "text": "The run was started by hand and names no release. A deliberate failure is "
                    "possible."},

        "candidate-runs": {"title": "{stepNow}", "text": ("{dayNote}",)},
        "pull-runs": {
            "title": "Prepared component updates in validation",
            "text": ("{merges}", "{testing}"),
            "facts": (("Content", "{what}"),)},
        "next-update": {
            "title": "{short}", "state": ("Scheduled", (", preparation on {next}",))},
        "security-later": {
            "title": "Security check of the current system image pending",
            # only when the current release has the system image of another one
            "text": "{current}, the current release, has the system image of {imageOf}.",
            "facts": (("Next check", "{next}"),)},
        "system": {
            "title": "Next system image",
            "text": "{starts}",
            "facts": (("Content", "{brings}"), ("Expected in a release by", "{asks}"))},
        "together": {
            "title": "{short}", "state": ("Pending", (", together with {with}",))},
        "too-new": {
            "title": "{short}", "state": ("Too new", (" until {counts}",)),
            "facts": (("Reason", "Normally, a new version waits 7 days before it can enter a k4all release."),)},
        "on-hold": {
            "title": "{short}",
            "state": ("On hold", (" until {until}",)),
            "facts": (("Reason", "{reason}"), ("First version of this line", "{first}"),
                      ("Also available", "{also}"))},
    },
    # an update that is a part of a thing with more of them
    "parts": {"system": ("Pending", (" until the next system image",)),
              "ready": ("Ready", (" for the next system image",)),
              "merged": ("Ready", (" for the next release",)),
              "merged-minor": ("Ready", (" for the next minor release",))},
    # main has the content of a minor that was given up, so no patch brings them
    "mergedDo": {"component": "A component release with all of these updates.",
                 "minor": "The next minor release, {minor}. It includes all of these updates."},

    "never": "Never",
    "noTicket": "The run left no ticket, so the job itself is defective.",
    "nextRun": "The next one is on {next}.",
    # why the progress of the upcoming release is not known
    "unsure": {"tests": "The results of its tests could not be read.",
               "promotion": "Its tests passed. The decision of the next promotion could not be "
                            "read."},
    # a correction is only seen by the next run of the same job
    "again": {"watch": "A new run of the weekly check then closes the ticket.",
              "cluster": "A new run of the update preparation then closes the ticket.",
              "ready-updates": "A new run of the decision preparation then closes the ticket.",
              "update-answers": "A new run of the decision processing then closes the ticket.",
              "node": "A new run of the system image release then closes the ticket.",
              "promotion": "The next promotion run without a finding closes the ticket."},
    # the forms on GitHub that ask for something
    "form": {"promotion": "It requires a version, and a dry run is sufficient."},
    # why the pull request with the updates is paused, and why it does not move
    "held": {"label": "Label \"hold\"", "draft": "Draft",
             "changes": "Changes requested in the review"},
    "stuck": {"conflict": "Conflict with another change", "tests": "Incomplete test results",
              "open": "Still open, although all tests passed"},
    "stepNow": {"building": "{version}: build running", "testing": "{version}: tests running",
                "lab": "{version}: lab test running", "lab-waits": "{version} waits for a lab",
                "waiting": "{version} becomes the current release on {next}"},
    # GitHub starts a run of the clock hours after its time
    "dayNote": "The time of day varies.",
    "clockNote": "GitHub starts a scheduled run hours after its time, sometimes on the following "
                 "day, and omits some. The next run is not earlier than the date given.",
    # of a release that waits for the lab
    "noResult": {"waits": "The lab test starts automatically when a lab is available.",
                 "stuck": "The last lab run had no result, and no further one starts "
                          "automatically."},
    "runsNow": "One run is in progress.",
    # a release with a new version of something that no automatic test runs
    "untested": {"why": "It may change something in {names}, which the automatic tests do not "
                        "cover.",
                 "do": "Manual test on a cluster with {names}.",
                 "whyNot": "The automatic tests do not cover all of its changes.",
                 "doNot": "Manual test as described in the latest promotion run.",
                 "command": "Then approval with the command:",
                 "form": "Then approval in the promotion workflow, with version {version} and "
                         "without dry run.",
                 "alsoManual": "It may also change something in {names}, which the automatic tests "
                               "do not cover. A manual test on a cluster with {names} is required "
                               "too, and can take place now."},
    # why a release that passed its tests has a manual check first: (the reason, the next step)
    "look": {"branch": ("Only a release from the main line becomes current by itself. An urgent update of the "
                        "release line before a withdrawn release always has a manual check, which confirms "
                        "that it has nothing of the cause of the withdrawal.",
                        "The check of the changes that the issue of the promotion names, then approval."),
             "withdrawn": ("The first release since the withdrawal of {withdrawn}. No automatic test confirms that "
                           "the cause is gone.",
                           "Manual check that {version} has the correction.")},
    # what these are tested with: the operator sets the values of Cilium, and the system
    # image opens the firewall for it
    "testedAs": {"cilium-cli": "Cilium", "k4all-operator": "Cilium", "image": "Cilium"},
    "labDo": {"now": "Result of the current run.",
              "waits": "Activation of a lab. The test then starts automatically.",
              "stuck": "A repeat of the lab test with an available lab. The last run has the cause of "
                       "the missing result."},
    # what a tag waits for, by the state of the release before it
    "behindDo": {"waits": "After the promotion of {older}, a repeat of the stopped build.",
                 "stopped": "The next step of {older} first. If {older} stays unused, {version} "
                            "replaces it and needs a new tag.",
                 # only the next minor can follow a minor that was given up
                 "minor": "The next step of {older} first. If {older} is withdrawn, the next "
                          "release is {minor}, not {version}."},
    "labDone": {"passed": "The lab test passed.", "not-needed": "No lab test is required."},
    # the updates of the system image, and its advisories that do not make a check red
    "systemTitle": {"soon": "Next system image expected soon",
                    "ready": ("1 system update ready for the next system image",
                              "{count} system updates ready for the next system image"),
                    "high": ("1 security advisory for the current system image",
                             "{count} security advisories for the current system image")},
    "starts": {"person": "The next system image is started by hand.",
               "itself": "The next system image starts automatically."},
    "highs": ("The weekly check of {checked} found 1 security advisory rated \"high\" {found}. The "
              "next system image includes the fix.",
              "The weekly check of {checked} found {count} security advisories rated \"high\": "
              "{found}. The next system image includes the fixes."),
    "listOf": {"Kubernetes": "Kubernetes", "the kernel": "the Linux kernel"},
    "highIn": {"Kubernetes": ("in Kubernetes", "{count} in Kubernetes"),
               "the kernel": ("in the Linux kernel", "{count} in the Linux kernel")},
    "advisory": ("Advisory", "Advisories"),
    "affected": ("{name} {version}", ", fixed in {fixed}"),
    "merges": "All tests passed. The updates are being added to the next release.",
    "testing": "The tests are running. After them, the updates are added to the next release.",
    # why a release is stopped: (title, cause, next step)
    "stopped": {
        "build": ("{version}: build failed", "The build did not finish.",
                  "One repeat of the failed jobs. After a second failure, a fix in the next "
                  "release; {version} then stays unused."),
        "tests": ("{version}: tests failed", "The build is complete, but a test failed.",
                  "One repeat of the failed test. After a second failure, a fix in the next "
                  "release."),
        "lab": ("{version}: lab test failed", "The test on a multi-node cluster failed.",
                "One repeat of the lab test. After a second failure, a fix in the next release."),
        "held": ("{version}: promotion blocked",
                 "Published, but a required check is missing or failed.",
                 "A repair of the check, or a new release."),
        "restore-missing": ("{version}: backup test missing",
                            "No result of the test that restores a backup on a new installation.",
                            "A start of the test by hand."),
        "restore-failed": ("{version}: backup test failed",
                           "The test that restores a backup on a new installation failed.",
                           "One repeat of the failed test. After a second failure, a fix in the "
                           "next release."),
        "slow": ("{version}: build overdue", "The build has been running for more than 6 hours.",
                 "A restart of the job that does not end."),
        "published-tests": ("{version}: published files failed a test",
                            "A test of the files as published failed.",
                            "One repeat of the failed test. After a second failure, a fix in the "
                            "next release."),
        "refused-download": ("{version}: download refused during a test",
                             "The only cause of the failure is a refused download: {refused}.",
                             "A repeat of the failed jobs."),
        "no-lab": ("{version}: no lab available",
                   "The release requires a lab test, and no lab is online.",
                   "Activation of a lab, and a repeat of the lab test."),
        "publish": ("{version}: publication failed",
                    "Build and tests passed, but the publication failed.",
                    "A repeat of the failed job."),
        "unknown": ("{version}: release blocked", "The cause is not available.",
                    "An evaluation of the run."),
    },

    # --- the release line ---
    "published": "Published {date}",
    "noCandidate": "None in progress",
    "notKnown": "Not available",
    "steps": {"built": "Build", "tested": "Tests", "lab": "Lab test", "thursday": "Promotion",
              "yes": "Approval", "out": "Current release"},
    # (its sign, a word of STATES)
    "marks": {"done": ("check", "Passed"), "now": ("running", "Running"),
              "next": ("ring", "Pending"), "stopped": ("cross", "Failed"),
              "waits": ("dash", "No result"), "waits-by-itself": ("clock", "Queued"),
              "not-needed": ("dash", "Not required"), "not-known": ("unknown", "Not available"),
              # of the last steps, where nothing runs, and of a release that did not fail
              "scheduled": ("clock", "Scheduled"), "approval": ("hold", "Action pending"),
              "blocked": ("cross", "Blocked"), "overdue": ("clock", "Overdue")},

    # --- the tables ---
    "columns": {"component": "Component", "from": "From", "to": "To", "released": "Released",
                "state": "State", "machine": "Job", "last": "Last run", "result": "Result",
                "next": "Next run", "kind": "Type", "by": "Process",
                "part": "Component", "old": "From", "new": "To"},
    "holdNote": "An update on hold comes up for decision again on the date given.",
    "noUpdates": "No newer versions.",
    "updatesNotKnown": "Newer versions: not available.",
    "upcomingNotKnown": "Upcoming release: not available.",

    # --- the jobs: (name, what it does) ---
    "machines": {
        "watch": ("Weekly check", "Updates, security advisories, end of support"),
        "cluster": ("Update preparation", "Component updates, every two weeks"),
        "ready-updates": ("Decision preparation", "Updates that need a decision, daily"),
        "update-answers": ("Decision processing", "Postponed and declined updates, daily"),
        "node": ("System image release", "System updates, every three months"),
        "promotion": ("Release promotion", "Validated release becomes current, Thursdays"),
        "vm-weekly": ("Weekly test", "Installation and upgrade of the current release"),
        "lab": ("Lab test", "Upgrades on a multi-node cluster"),
        "build": ("Development build", "Tests and system image, daily and after each change"),
    },
    # (a word of STATES, what follows it), as above
    "results": {"fine": ("Passed", None), "asked": ("Ticket open", None),
                "answered": ("Resolved", None),
                "failed": ("Failed", None), "late": ("Overdue", None),
                "on-purpose": ("Passed", ", deliberate failure detected"),
                "off": ("Disabled", None), "never": ("Pending", ", first run"),
                "not-built": ("Manual", ", not automated"),
                "not-known": ("Not available", None)},
    # its last run is fine, and something else about it is not
    "lastRunFine": ", last run passed",
    "runningNow": ", running now",
    "unfinished": ", run of {unfinished} without a result",
    "byHand": "Started by hand",
    "onRelease": "With the next release, or by hand",

    # --- what is on the main branch and in no release yet ---
    "preparation": {
        "note": "The content and the dates can still change.",
        "cluster": "Next component release", "node": "Next system image",
        "minor": "Next minor release",
        "changes": "Changes", "components": "Components",
        "none": "No change ready yet.",
        "further": ("1 further change", "{count} further changes"),
        "more": ("1 more change is not listed.", "{count} more changes are not listed."),
        "merged": "Ready",          # a word of STATES
        "mergedNotKnown": "Ready versions: not available.",
        "next": "Next preparation",
        # what the last run of the update preparation waited for
        "waits": "Waits for", "asOf": "{what} As of {day}.",
        "waitsFor": {
            "nothing": "Nothing.",
            "finding": "The problem that the last update preparation found.",
            "release": "A release that is not the current one yet.",
            "taken-back": "The decision on a release that is no longer the current one.",
            "rehearsal": "The rehearsal of a release.",
            "draft": "A release that is still a draft.",
            "tag": "A release whose build has not started yet.",
            "pull-request": "A prepared release that is not approved yet.",
            "asked-for": "A component update that is not approved yet.",
            "branch": "A release that is being prepared.",
            "node-change": "A change that needs a new system image or a minor release.",
            "next-minor": "The next minor release."},
    },

    # --- the releases ---
    # (type, what it means for a cluster)
    "releaseKinds": {
        "minor": ("Minor release", "restart required, mandatory step"),
        "node": ("System image", "restart required"),
        "cluster": ("Component release", "no restart"),
    },
    # what a release brings: the points of its notes, and its components
    "groups": {"new": "New", "fixed": "Fixed", "changed": "Changed"},
    "changes": ("1 component change", "{count} component changes"),
    # no number: the notes have more than the state does
    "points": "further points",
    "selection": "Selection from the release notes",
    "noChanges": "No component changes.",
    "changesNotKnown": "Component changes: not available.",
    "by": {"bot": "Automatic", "hand": "Manual"},
    "withdrawn": "Withdrawn",
    "labNote": "A lab test is \"Not available\" when no test run names the release.",
    "otherIssues": ("1 further ticket on GitHub is reserved for manual work.",
                    "{count} further tickets on GitHub are reserved for manual work."),
    "otherTickets": "Tickets",

    # --- the tests: those of a release, and the checks of a pull request ---
    "tests": {
        "code": "Unit tests", "install": "Installation",
        "upgrade": ("Upgrade from {from}", "Upgrade"),
        "sync": ("Cluster update from {from}", "Cluster update"),
        "lab": "Lab test", "lint-and-test": "Unit tests",
        "chart-pins": "Chart compatibility",
        "coupled-pins": "Consistency of coupled versions",
        "kind-e2e": "End-to-end test",
        "change-fragment": "Entry for the release notes",
        "next-release": "Order of the releases",
        "release pins (report only)": "Availability of the referenced files",
        "published-kind-e2e": "End-to-end test of the published files",
        "published-vm-sync": "Cluster update with the published files",
        "published-vm-test": "Installation and upgrade with the published files",
        "tests 1": "Unit tests, part 1", "tests 2": "Unit tests, part 2",
        "tests 3": "Unit tests, part 3", "tests 4": "Unit tests, part 4",
        "lint": "Linters, and the unit tests of the installer",
        "test": "Unit tests of the web console", "helm-template": "Chart of the web console",
        "image": "Container image of the web console",
        "version": "Version number", "release-pins": "Availability of the referenced files",
        "build-image (amd64)": "System image for amd64",
        "build-image (arm64)": "System image for arm64",
        "push-manifest": "Publication of the system image",
    },
    # (its sign, a word of STATES), the worst first
    "testResults": {"failed": ("red", "Failed"), "not-known": ("unknown", "Not available"),
                    "not-run": ("ring", "Not run"), "running": ("running", "Running"),
                    "not-needed": ("dash", "Not required"), "passed": ("green", "Passed")},

    # --- facts that can be missing ---
    "facts": {
        "releases": "release list", "tags": "version tags", "graph": "release types",
        "candidate": "progress of the upcoming release", "issues": "open tickets",
        "pulls": "pull request with the prepared updates", "upstream": "upstream versions",
        "holds": "updates on hold", "workflows": "state of the workflows",
        "runs-watch": "runs of the weekly check", "runs-cluster": "runs of the update preparation",
        "runs-node": "runs of the system image release",
        "runs-promotion": "runs of the release promotion",
        "promotion": "decision of the next promotion",
        "runs-vm-weekly": "runs of the weekly test", "runs-lab": "runs of the lab test",
        "merged": "updates ready for the next release", "previous": "status data of the last update",
        "advisories": "security advisories of the system image",
        "runs-ready-updates": "runs of the decision preparation",
        "runs-update-answers": "runs of the decision processing",
        "runs-build": "development builds",
        "other": "other data",      # one that has no name here
    },

    # a version, where a chart has numbers of its own
    "versions": {"plain": "{version}", "package": "chart {version}",
                 "both": "{app} (chart {version})"},

    # --- the parts of k4all: (name, what it is for) ---
    # One line for each entry of bump-policy.yaml.
    "components": {
        "calico": ("Calico", "Cluster network"),
        "cilium": ("Cilium", "Cluster network"),
        "cilium-cli": ("Cilium CLI", "Installation of Cilium"),
        "metallb": ("MetalLB", "Load balancer"),
        "gateway-api": ("Gateway API", "Routing API"),
        "nmstate": ("nmstate", "Node network settings"),
        "kube-vip": ("kube-vip", "Control plane address"),
        "traefik": ("Traefik", "Ingress controller"),
        "multus-cni": ("Multus", "Additional networks"),
        "ovs-cni": ("OVS CNI", "Network bridges"),
        "topolvm": ("TopoLVM", "Local storage"),
        "snapshot-controller": ("Snapshot controller", "Volume snapshots"),
        "rook-ceph": ("Rook", "Operator for Ceph"),
        "ceph": ("Ceph", "Distributed storage"),
        "ceph-csi-drivers": ("Ceph CSI drivers", "Volumes on Ceph"),
        "cephcsi": ("Ceph CSI image", "Volumes on Ceph"),
        "csi-driver-nfs": ("NFS CSI driver", "Volumes on NFS"),
        "velero": ("Velero", "Backup"),
        "velero-server": ("Velero", "Backup"),
        "velero-plugin-for-aws": ("Velero plugin for S3", "Backup to S3"),
        "kubevirt-velero-plugin": ("Velero plugin for KubeVirt", "Backup of virtual machines"),
        "cert-manager": ("cert-manager", "TLS certificates"),
        "headlamp": ("Headlamp", "Web console"),
        "metrics-server": ("metrics-server", "Resource metrics"),
        "argocd": ("Argo CD", "Applications from Git"),
        "kubevirt": ("KubeVirt", "Virtual machines"),
        "cdi": ("CDI", "Disk images of virtual machines"),
        "k4all-operator": ("k4all operator", "Component management"),
        "k4all-addon": ("k4all plugin for Headlamp", "k4all in the web console"),
        "hangar": ("Hangar", "Virtual machine console"),
        "cairn": ("Cairn", "Storage console"),
        "cellar": ("Cellar", "Backup console"),
        "cloister": ("Cloister", "Hosted clusters"),
        "galleria": ("Galleria", "Application store"),
        "kubernetes": ("Kubernetes", "Container orchestration"),
        "yq": ("yq", "YAML processor"),
        "helm": ("Helm", "Package manager"),
    },
}

LANGUAGES = {"en": EN}
