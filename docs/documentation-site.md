# The documentation site

The site of k4all has three parts, with one bar at the top of all of them:

| Address | It is | Made by |
|---|---|---|
| [`/k4all/`](https://gpillon.github.io/k4all/) | the home page | [`home_html.py`](../bootc/upgrade/release_planner/home_html.py), with the status page |
| [`/k4all/docs/`](https://gpillon.github.io/k4all/docs/) | the documentation of each release | what this page is about |
| [`/k4all/releases/`](https://gpillon.github.io/k4all/releases/) | the status of the releases | the status page: [release-automation.md](release-automation.md) |

[The documentation](https://gpillon.github.io/k4all/docs/) is for the people who run k4all. Each release has
a copy of its own, made from the text at its tag and from the corrections in [`errata/`](errata). This page
is for the people who change that text. Why it works this way:
[ADR-0027](adr/0027-the-documentation-of-a-release-is-its-tag-and-the-errata.md).

| To change | Change this, on `main` |
|---|---|
| what the next release says | its page in `docs/`. The site shows it when the release has a tag |
| what a release that is out says | a file in [`docs/errata/`](errata): [below](#correcting-a-release-that-is-out) |
| which pages the site has, their names and their order | [`docs-site/pages.yaml`](../docs-site/pages.yaml) |
| the words of the page "What is in this release" | [`docs-site/components.yaml`](../docs-site/components.yaml). The versions come from the manifest at the tag |
| how the site looks | [`docs-site/`](../docs-site), for every release at once |

A merge is all it takes. The workflow [`docs-site.yaml`](../.github/workflows/docs-site.yaml) builds the
releases that the change is for, and the status page's workflow publishes them.

## A new page

The site has nothing about how k4all is made. So each page of `docs/` is in one of two lists of
[`docs-site/pages.yaml`](../docs-site/pages.yaml):

- `users`, with its name in the menu and the question that it answers: it is on the site;
- `developers`: it stays on GitHub, and a link to it leads there, at the tag of the release.

A page can be in a folder: `docs/addons/<name>.md` is `addons/<name>` in the list, and `/docs/v2.8.1/addons/<name>/`
on the site. A group of the menu has `pages`, or `parts` with pages of their own.

A test is red for a page that is in none, and the publication of a release with such a page stops and names it.
`developerSections` has the parts for developers of a page for users.

In a release that has a folder `docs/user/`, the folder decides: all of it is on the site, and nothing else of
`docs/`. `users` then only gives a page its place in the menu. The address of a page is the same in both forms.

## Correcting a release that is out

A tag never changes, so a correction is a file in `docs/errata/`. Its name is free and says what it is about.
A mistake that is also on `main` needs two changes: the file for the releases that are out, and the page for the
next one.

```markdown
---
versions: ">=2.8.0 <=2.8.2"
page: networking
section: "Pods that start late after a boot, with Cilium"
action: notice
title: "A node with two network cards"
---
The text, in Markdown.
```

| Field | It says |
|---|---|
| `versions` | one release, `"2.8.1"`, or a range with `>=`, `>`, `<=` and `<`. A range without a last release is for each new release too: the run of a new one has a warning that asks whether it is still true |
| `page` | the page, without `.md`: `networking`, `install`, `release-notes/v2.8.1` |
| `section` | a heading as the page has it, or its anchor: `"#overview"`. Without this field it is the whole page |
| `action` | `notice`, `replace`, `add`, or `take`, which has other fields: [below](#take-pages-from-main-or-from-another-release) |
| `title` | the title of the notice or of the new part. The page "Known problems" and the start page list it |

A link in the text is written as in a page of `docs/`: `[NFS](nfs.md#mount-options)`.

### `notice`: a box under a heading

The text of the release stays, and the box is above it. The example above is one. Without `section` the box is
at the top of the page.

### `replace`: another text

The heading stays, so that links to it still work, and everything below it is new, with the smaller headings in
it. A line says that this part was corrected. Without `section` it is the whole page.

```markdown
---
versions: "2.8.2"
page: release-notes/v2.8.2
section: "Before the update"
action: replace
title: "What to look at before the update to v2.8.2"
---
Look at two things first.
```

### `add`: a new part, or a new page

The new part comes after `section` and what belongs to it, with a heading of the same size. Without `section`
it is a new page, which the release must not have. It is in the menu where `pages.yaml` has it, or else last.

```markdown
---
versions: ">=2.8.0 <=2.8.2"
page: networking
section: "Pods that start late after a boot, with Cilium"
action: add
title: "The DNS servers of the pods"
---
The kubelet gives CoreDNS the file `/run/systemd/resolve/resolv.conf`.
```

### `take`: pages from `main` or from another release

The pages come to the release as they are there, new or in the place of its own ones. It is the way to give a
page to a release that is out and does not have it.

```markdown
---
versions: ">=2.8.0 <=2.8.2"
action: take
from: main
pages: [topolvm, virtualization]
---
Compared with the manifest and the pages of the three tags. The page is true for all of them.
```

`from` is `main`, or a release such as `v2.8.3`. The text is for who reads the file, and says how it is known that
the pages are true there: the site does not show it. All other files come after it, so a `notice` can be on a page
that was taken. With `main`, each change of such a page builds these releases again.

A link of the page to another page has to work in the release too: when that page is missing there, the publication
stops and names it, and it has to be taken as well, if it is true. A link to a file that is no page for users leads
to `main`.

### Which one counts

For one place in one release one file counts: the one that names this release alone, then the one with a range,
then the text of the tag. So a single release can have an override of what a range says. Two files of the same
rank for the same place stop the publication, also when both are notices: put them into one file.

A file also stops it when its page or its section is not in one of its releases, and when a link in it is dead.
Then the site stays as it is. The error in the run names the file and the release.

## Looking at it before the merge

It needs the Node of [`docs-site/.node-version`](../docs-site/.node-version), and the tags.

```console
$ (cd docs-site && npm ci --ignore-scripts)
$ bash bootc/upgrade/docs-site-build.sh /tmp/site/k4all/docs v2.8.1
$ python3 -m http.server --directory /tmp/site
```

The page is then `http://localhost:8000/k4all/docs/v2.8.1/`. The list of the releases is missing there: it is
made for all of them together. A page that is taken from `main` is the file of this checkout, also before its commit.

A started run on another branch than `main` builds too, and writes nothing.

## Which releases it has

From v2.8.0 on: the Latest one, the next one while it is in test, the ones that were Latest before, and the ones
that were taken back, with a warning on each page. A candidate that another one took over leaves the site, because
no cluster has it. `/docs/latest/` and `/docs/next/` lead to the release that it is now, with the page and the
anchor that follow.

## How it gets to GitHub Pages

1. `docs-site.yaml` runs after the build of a tag, a promotion, an approval, and a change on `main` of what the
   site is made of. It looks which releases are missing, or were made of something else than what is there now.
   So a run that failed needs no repair: the next one finds the same work. **Run workflow** with a release, or with
   `all`, builds without that question.
2. It keeps the result on the branch `docs-site`: a folder for each release, `versions.json` with the list, and
   the small pages around. The branch has one commit, and each run replaces it. Nothing on it is written by hand.
3. `status-page.yaml` runs after it and publishes the branch as `docs/`, beside the home page and the status page. GitHub Pages
   takes the whole site each time. When the branch cannot be had, the status page is published all the same, the run
   has a warning, and `docs/` is one page that leads to the text on GitHub, until the next publication.

The program is [`bootc/upgrade/docs-site.py`](../bootc/upgrade/docs-site.py). The address of the site is in
[`docs_site/__init__.py`](../bootc/upgrade/docs_site/__init__.py) and nowhere else. The colours and the
font are those of the status page.

## The packages

The site is built with [Astro Starlight](https://starlight.astro.build). `docs-site/package.json` has three
packages with their exact versions, and the lock file has all the others with their sums. Nothing looks for new
ones. They run only in the job that builds, which has no secret and may write nothing.
