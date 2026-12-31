#!/bin/bash
# Adds the documentation to the site that status-page.yaml publishes (k4all#542):
#   docs-site-add.sh SITE
# SITE is the folder with the status page. It gets docs/, which is the content of the branch
# docs-site, and 404.html. GitHub Pages publishes the whole site each time, so what is not in
# this folder is gone from the site.
#
# The status page does not depend on it: this never fails, ends within four minutes, and
# writes nothing but these two names. When the branch is not there, cannot be fetched or is
# broken, docs/ is one page that says so and leads to the text on GitHub, and the run has a
# warning. The next publication brings the documentation back.
set -uo pipefail

site="$(cd "$1" && pwd)" || exit 0
here="$(cd "$(dirname "$0")" && pwd)"
url="${DOCS_SITE_REMOTE:-${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-gpillon/k4all}.git}"
wait="${DOCS_SITE_WAIT:-80}"      # seconds for one try, of two
work="$(mktemp -d "${site}.docs.XXXXXX")" || exit 0      # beside it, so that "mv" is at once
trap 'rm -rf "${work}"' EXIT
export GIT_TERMINAL_PROMPT=0

fetched=no
for _ in 1 2; do
  rm -rf "${work}/docs"
  if timeout --kill-after=5 "${wait}" git clone --quiet --depth 1 --single-branch \
      --branch docs-site "${url}" "${work}/docs"; then
    fetched=yes
    break
  fi
done
rm -rf "${work}/docs/.git" "${site}/docs"

if [ "${fetched}" = yes ] && timeout 40 python3 "${here}/docs-site.py" ready "${work}/docs"; then
  mv "${work}/docs/404.html" "${site}/404.html"
  mv "${work}/docs" "${site}/docs"
  echo "The documentation is in docs/."
else
  echo "::warning title=Documentation site::the documentation could not be added, so docs/ is one page that says so until the next publication. The status page is published as always."
  timeout 20 python3 "${here}/docs-site.py" not-here "${site}"
fi
exit 0
