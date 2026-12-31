# The documentation of a release is its tag, with errata on top

A person who runs k4all needs the text for the release on their nodes, and not the one of `main`. That text is
at the tag of the release, and it is right for that release but for what nobody knew when it was made: a problem
that somebody found later, or a wrong step. A tag never changes, because nodes and people trust it.

So:

- **The site has one whole copy for each release**, made from `docs/` at its tag. Nobody writes or keeps a
  second text.
- **A correction is a file in `docs/errata/` on `main`**, which names the releases, the page and the section. It
  puts a notice there, a new part, or another text. One release goes before a range, so a fault of one release
  can have a text of its own. Two files that say the same place stop the publication, and so does a file whose
  section is not there: nothing is shown that nobody can explain.
- **A release can take a whole page from `main` or from another release**, by such a file too. Many pages are true
  for the releases before them, and a second copy in the errata would be a text to keep. The file names each page,
  so no page of `main` comes to a release by itself.
- **The errata are applied to the text, before anything makes HTML of it.** The search, the table of contents
  and the links then know them like any other text, and the tool that builds the site can be changed.
- **Each release is a site of its own, and is built only when what it is made of changes.** The list of the
  releases is one small file that the pages read. So a new release changes no page of an old one.
- **The site is for the people who run k4all.** How it is made stays on GitHub. A page that nobody put on one
  side stops the publication.
- **The built site is on a branch, `docs-site`, with one commit.** GitHub Pages has one site for a repository
  and takes the whole of it each time, and the status page is published many times a day. It takes the
  documentation from there, and is published without it when that fails.

## Considered options

- A branch for each release, with the text written on in it. Rejected: a correction for five releases is five
  changes, a branch can become different from what was released, and the promotion would have one more thing to
  make.
- A copy of the text for each release in one folder of `main`, as the version plugins of the site tools do it.
  Rejected: every search in the repository finds each sentence once for each release, a correction is again one
  change for each, and nobody can see what a release said at first.
- Layers: a base, and for each release what is different. Rejected: to know what a release says one has to read
  all layers, and the tag has that text already. The errata are this idea for the one part where it helps.
- The wiki. Rejected: it has one version, no review and no selector.
- One build with all releases together. Rejected: it takes longer with each release, a dead link in an old one
  stops the new one, and the search finds a sentence once for each release.
- The built site only as an artifact of a run. Rejected: GitHub deletes it after 90 days at the latest, and the
  status page then loses the documentation.

## Consequences

- An old release gets a new look with the others, because all are built again when the project changes. Its text
  stays.
- A page that was wrong for one day is not wrong for ever, but two places say so: the errata for the
  releases that are out, and `docs/` for the next one.
- A heading of `docs/` that changes in a new release makes an errata file with an open range stop. The file then
  needs a last release.
- The branch can be deleted at any time: the next run makes it again from the tags.
- The push replaces the branch, so a ruleset must not forbid that for `docs-site`.
- npm packages of others make the pages. The job that runs them has no rights, and the one that writes looks at
  every file: its kind, its size, its links, and that a page loads nothing from another host. It does not
  understand their scripts: a package with bad intent could still put a script of its own into the pages. The lock
  file and exact versions are what stands against that.
