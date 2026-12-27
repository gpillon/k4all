# Short texts of an AI on the status page

At two places the status page can have a text of two or three sentences that an AI wrote:

- at an update with an open decision: what upstream's release notes mean for a cluster
- at a red run on GitHub's machines: a first guess at the cause, from its log

The AI only writes text. The colours, the merges and the promotions come from the rules of the
release planner, and a text is added to a page that is complete already. Without an answer the page
is the same, without the text. At each text the page says that an AI model wrote it, from what, and
that it is not checked. The text stands in a box of its own, after the state and the next step.
The reasons are in [ADR-0025](adr/0025-an-ai-writes-short-texts-on-the-status-page-and-decides-nothing.md).

`bootc/upgrade/ai-texts.yaml` has the model, its price and all limits. The rules are in
`bootc/upgrade/release_planner/ai_texts.py`, the program is `bootc/upgrade/ai-texts.py`, and the
jobs `ai` and `texts` of `.github/workflows/status-page.yaml` run it.

## On, off and trial

`perMonth` in `ai-texts.yaml` is the switch. It changes by pull request:

| `perMonth` | A run of the page | A run with `trial=true` |
|---|---|---|
| `0`: off | asks nothing | asks one invented question |
| `40`: on | asks for one text that is missing | asks for that text, and the invented question |

**A trial shows whether the access works and what the model writes.** Its answer is only in the
summary of the run, never on the page. The question is about release notes that do not exist.

    gh workflow run status-page.yaml --repo gpillon/k4all --ref main -f trial=true

It costs about one cent, and 10 cents at most. Only a person can start one. Before somebody
switches the texts on, a person reads the answer of a trial.

A text that is kept stays on the page as long as its update or its failed run is there, also after
the switch is off.

## Access

There is no key. GitHub tells Anthropic which job is asking, and a federation rule in the Claude
Console accepts the workflow of the status page on `main`. So a branch or a fork gets no text, and
the access can only be tried on `main`. The rule should have the audience
`https://api.anthropic.com`, the scope `workspace:inference`, a lifetime of 600 seconds, and this
condition:

    claims.repository == "gpillon/k4all" && claims.ref == "refs/heads/main"
    && claims.event_name in ["schedule", "workflow_run", "workflow_dispatch"]
    && claims.workflow_ref == "gpillon/k4all/.github/workflows/status-page.yaml@refs/heads/main"

Without its last line, every workflow on `main` that may ask GitHub for an identity (`id-token:
write`) could use the access.

Four secrets of the repository say which rule it is. They are no keys, only not for a public log:

    ANTHROPIC_FEDERATION_RULE_ID   ANTHROPIC_ORGANIZATION_ID
    ANTHROPIC_SERVICE_ACCOUNT_ID   ANTHROPIC_WORKSPACE_ID

When one is missing there is no text, and nothing is red. When the repository moves to another
owner, or the workflow gets another file name, the condition needs the new name.

The summary of a run that asked has the outcome, the use and the cost. A [trial](#on-off-and-trial)
is the way to see whether the access works:

| The summary says | Meaning |
|---|---|
| `answer` | The access works. The job `texts` says whether the text passed the check |
| `no access`, `not set: NAME` | The secret is missing or empty |
| `no access`, `the token exchange: HTTP 401` | The rule does not accept the job. The reason is only in the Claude Console: [Workload identity, History](https://platform.claude.com/keys/workload-identity?tab=history). No entry there: the ID of the rule is wrong |
| `no access`, `the token exchange: HTTP 400` | An ID has the wrong form |
| `no access`, `HTTP 403` | The exchange worked, but the scope of the rule does not allow messages |
| `not accepted`, `HTTP 400` or `404` | The organization cannot use the model: it needs a data retention of 30 days |
| `not now` | A rate limit, the monthly limit, or the service is down |

## What a text can cost

A run asks for one text at most, a month has 40 questions, and a text is asked for twice at most,
after a refusal of the model once. So a month costs less than 6 dollars. Each question counts before
it is asked, that of a trial too, and also when the job then fails before it could ask. The artifact
`ai-texts` of the run has the count and the texts, for 60 days. The next run takes the one that the
newest run left. So the question of an old run that a person starts again is not counted.

When a run of this month left a count and it cannot be read, nothing is asked, also no trial, until it
can be read or until the next month, and the summary of each run says so. The very first run finds no
count and no run before it, and starts at 0.

The limit of the Claude Console comes on top. It is the only one that holds when the count is wrong:
one question in each of 35 runs a day can cost 160 dollars a month.

## What is not trusted

Anybody may have written a part of the release notes or of a log, also an order for the model.

**The text.** The job `texts` checks it, and refuses what it does not like; it does not repair a
text. No markup, link or IP address gets through. For orders, commands, verdicts, words about risk,
words that the page has for a state, words in the name of the project, addresses in other words and
other languages it has lists of words, and a list has holes.
**The check cannot tell whether a text is true.** A wrong sentence in plain words, a blame with a
name or an insult can get through, when the model was fooled. That is why the page says that nobody
checked it, and links the source.

**The job that asks.** It can write nothing in the repository and nothing in the cache of GitHub
Actions, and one small file leaves it. It runs packages of others, each with its hash
(`bootc/upgrade/ai-requirements.txt`). The jobs hand on the pages by the number of their artifact,
so that this one cannot put other pages in their place. It has the access to the AI service, so a bad
package could spend up to the limit of the Claude Console.

**A log.** It is cleaned before it is sent: addresses, names of machines, user names, e-mail
addresses and secrets. The cleaning cannot know a name that is a plain word, or a secret in an
unknown form. Logs of the lab's machines are never read.

## Another service

`kind: openai-compatible` in `ai-texts.yaml` takes any service with `/chat/completions`. It needs
the address there, and its key as `AI_API_KEY` in the step "Ask the AI service". It is off, and no
such key exists.
