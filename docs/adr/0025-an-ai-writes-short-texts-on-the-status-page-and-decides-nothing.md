# An AI writes short texts on the status page and decides nothing

The status page says that an update waits for a decision, or that a run failed. Why is in
upstream's release notes, or in a log of thousands of lines. An AI model can say in two or
three sentences what is in there. It can also be wrong, and anybody can write a sentence into
release notes or a log that is meant to fool it.

So k4all lets a model write such texts, and gives them no weight
([status-page-ai-texts.md](../status-page-ai-texts.md)):

- **It only writes text.** Colours, merges and promotions come from the rules of the release
  planner ([ADR-0021](0021-the-release-rules-are-one-program-that-reads-facts.md)), and no
  rule reads a text. The page is complete before the model is asked.
- **A text stands beside a fact, never in the place of one.** It has a box of its own, after the
  state and the next step. The box says that an AI model wrote the text, that nobody checked it,
  and links what the model had read.
- **No answer means no text.** Without access, without money, after a refusal or an answer of the
  wrong form, the page is the same without the text, and nothing is red.
- **There is no key.** GitHub tells Anthropic which run is asking, and a rule at Anthropic says
  which ones it accepts. The access that a job gets is valid for minutes.
- **The job that asks can write nothing**, neither in the repository nor on the page. It hands
  over a small file, and a job without access to the model checks it.

## Considered options

- No AI: the page links the notes and the log, and no more. It costs nothing and is never wrong.
  Rejected: whoever has to decide about an update, or looks at a red run, would start with a long
  text each time. It is still what the page does whenever there is no text.
- A key of the AI service as a secret of the repository. Rejected: it is valid from anywhere until
  somebody withdraws it, and somebody has to keep and renew it.
- A text inside the verdict, or a model that may turn a colour to orange or red. Rejected: no
  check can tell whether a sentence is true, so a sentence in somebody's release notes could
  change what the page says about k4all.
- A second model that is asked when the first one refuses. Rejected: no text is needed so much.
  A second model has its own price, its own limits and its own way to be wrong.

## Consequences

- A wrong or misleading sentence can stand on a public page of the project. The check refuses
  markup, links, orders, verdicts and more, but most of its rules are lists of words, and lists
  have holes. The label, the link and the place of the box carry the rest.
- k4all pays an outside service for each question. The repository limits the questions of a run
  and of a month. When that count is wrong, only the limit in the Claude Console holds.
- Parts of release notes and of public logs go to Anthropic, and the model needs a data retention
  of 30 days there. A log is cleaned first of the addresses, names and secrets that a program can
  know. The logs of the lab never go there.
- The access works only on `main`. So nobody can try a change to it in a pull request, and another
  name of the repository or of the workflow's file needs another rule.
- One number switches the questions off, and the page is complete without them. Also while they are
  off a person can start a trial, whose answer never gets on the page.
