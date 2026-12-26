# Short texts of an AI on the status page

At two places the status page can have a text of two or three sentences that an AI wrote:

- at an update with an open decision: what upstream's release notes mean for a cluster
- at a red run on GitHub's machines: a first guess at the cause, from its log

The AI only writes text. The colours, the merges and the promotions come from the rules of the
release planner, and a text is added to a page that is complete already. Without an answer the page
is the same, without the text. The page says at each text that an AI wrote it and that it can be
wrong.

`bootc/upgrade/ai-texts.yaml` has the model, its price and all limits. The rules are in
`bootc/upgrade/release_planner/ai_texts.py`, the program is `bootc/upgrade/ai-texts.py`, and the
jobs `ai` and `texts` of `.github/workflows/status-page.yaml` run it.

## Access

There is no key. GitHub tells Anthropic which job is asking, and a federation rule in the Claude
Console accepts that for the branch `main` of this repository and the events `schedule`,
`workflow_run` and `workflow_dispatch`. So a branch or a fork gets no text, and the access can only
be tried on `main`. Four secrets of the repository say which rule it is. They are no keys, only not
for a public log:

    ANTHROPIC_FEDERATION_RULE_ID   ANTHROPIC_ORGANIZATION_ID
    ANTHROPIC_SERVICE_ACCOUNT_ID   ANTHROPIC_WORKSPACE_ID

When one is missing there is no text, and nothing is red. When the repository moves to another
owner, the rule needs its new name.

To try the access:

    gh workflow run status-page.yaml --repo gpillon/k4all --ref main -f trial=true

This asks one small question, for one or two cents. The summary of the run has the outcome, the use
and the cost, and the answer when it passed the check. The answer is not on the page.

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

A run asks one question at most, a month has 40, and a text is asked for twice at most. So a month
costs less than 6 dollars. Each question counts before it is asked, in the artifact `ai-texts` of
the run, which also keeps the texts. When that artifact cannot be read, nothing is asked. The limit
of the Claude Console comes on top.

`perMonth: 0` in `ai-texts.yaml` switches the questions off. A kept text stays on the page as
long as its update or its failed run is there.

## What is not trusted

Anybody may have written a part of the release notes or of a log. The job that asks can write
nothing, and only a small file leaves it. The next job refuses a text with a link, markup, an
address, a command, a word to the reader or a verdict; it does not repair one. A log is cleaned
before it is sent: addresses, names of machines, user names, e-mail addresses and secrets. The
cleaning cannot know a name that is a plain word, or a secret in an unknown form. Logs of the lab's
machines are never read.

## Another service

`kind: openai-compatible` in `ai-texts.yaml` takes any service with `/chat/completions`. It needs
the address there, and its key as `AI_API_KEY` in the step "Ask the AI service". It is off, and no
such key exists.
