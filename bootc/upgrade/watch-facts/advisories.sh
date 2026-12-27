#!/bin/bash
# Facts of the watch: what the image of the Latest release ships (for a cluster
# patch, that of its image release), its own release manifest, and the security
# advisories about them, as advisories-*.json in the directory $1
# (release_planner/watch_checks/advisories.py; docs/security-advisories.md says
# why these feeds). A file is there only when its fetch succeeded.
#
# Every address can be replaced through the environment, to see what an
# unreachable feed does.
set -uo pipefail

REPOSITORY="${REPOSITORY:-gpillon/k4all}"
IMAGE="${IMAGE:-ghcr.io/gpillon/k4all-bootc}"
KUBERNETES_FEED="${KUBERNETES_FEED:-https://kubernetes.io/docs/reference/issues-security/official-cve-feed/index.json}"
# CISA's own mirror: cisa.gov may refuse the addresses of hosted runners
KEV_FEED="${KEV_FEED:-https://raw.githubusercontent.com/cisagov/kev-data/develop/known_exploited_vulnerabilities.json}"
CVE_API="${CVE_API:-https://cveawg.mitre.org/api/cve}"
BODHI_API="${BODHI_API:-https://bodhi.fedoraproject.org/updates/}"
BASE_IMAGE="${BASE_IMAGE:-quay.io/fedora/fedora-bootc}"
OSV_API="${OSV_API:-https://api.osv.dev/v1/query}"
OSV_SECONDS="${OSV_SECONDS:-360}"
# A source that hangs costs its own facts and not the ones after it: how long the pages
# of one source may take together, and how long one image. A run takes seconds and
# about a minute.
PAGES_SECONDS="${PAGES_SECONDS:-150}"
PULL_SECONDS="${PULL_SECONDS:-600}"
LAUNCHER="${LAUNCHER:-quay.io/kubevirt/virt-launcher}"
RED_HAT_API="${RED_HAT_API:-https://access.redhat.com/hydra/rest/securitydata}"
CENTOS_QEMU="${CENTOS_QEMU:-https://gitlab.com/redhat/centos-stream/rpms/qemu-kvm/-/raw}"
export CVE_API RED_HAT_API

facts="$1"
rm -f "${facts}"/advisories-*       # else a source that fails leaves its old answer
upgrade="$(cd "$(dirname "$0")/.." && pwd)"
api="${upgrade}/github_api.py"
work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
status=0

# keep NAME: work/NAME becomes a fact, if it is JSON
keep() {
  if jq -e . "${work}/$1" > /dev/null; then
    mv "${work}/$1" "${facts}/advisories-$1"
  else
    failed "$1"
  fi
}

failed() {
  echo "advisories: could not fetch $1" >&2
  status=1
}

# before the pages of one source: more_time then says until when a new one may start
pages_from_now() {
  PAGES_UNTIL="$(($(date +%s) + PAGES_SECONDS))"
  export PAGES_UNTIL
}
more_time() {
  [ "$(date +%s)" -lt "${PAGES_UNTIL}" ]
}
export -f more_time

pull() {        # in the foreground: whoever stops this script stops it too
  timeout --foreground "${PULL_SECONDS}" docker pull --quiet "$1" >&2
}

fetch() {
  curl -fsSL --retry 3 --retry-max-time 180 --max-time 60 -o "$1" "$2"
}

# latest= is that release, install= the one whose image its nodes run
releases="$(REPOSITORY="${REPOSITORY}" RATE_LIMIT_NOTE="${facts}/advisories-shipped.json.rate-limit" \
  "${upgrade}/latest-release.sh")" || releases=""

# The packages of the image that the nodes run on the Latest release: Fedora
# decides the versions of the kernel, runc, crun and CRI-O when the image is
# built, so no file of the repository has them. The fact names the release of
# that image.
shipped() {
  local release image
  release="$(sed -n 's/^install=//p' <<< "${releases}")"
  [ -n "${release}" ] || return 1
  image="${IMAGE}:${release}"
  pull "${image}" || return 1
  docker run --rm --network none --entrypoint rpm "${image}" \
    -qa --qf '%{NAME}\t%{VERSION}-%{RELEASE}\n' > "${work}/packages" || return 1
  docker image rm "${image}" > /dev/null
  jq -Rn --arg release "${release}" \
    '{release: $release, packages: ([inputs / "\t" | {(.[0]): .[1]}] | add)}' \
    "${work}/packages" > "${work}/shipped.json"
}
if shipped; then keep shipped.json; else failed "the packages of the Latest release"; fi

# The components of the Latest release itself: a cluster patch has other ones
# than the release whose image it keeps. From its tag, as in status-facts.sh.
manifest() {
  local release
  release="$(sed -n 's/^latest=//p' <<< "${releases}")"
  [ -n "${release}" ] || return 1
  git -C "${upgrade}" show "${release}:bootc/overlay/usr/local/share/k4all-release.yaml" |
    python3 -c 'import json, sys, yaml
components = yaml.safe_load(sys.stdin)["spec"]["components"]
json.dump({"release": sys.argv[1], "components": components}, sys.stdout)' \
      "${release}" > "${work}/manifest.json"
}
if manifest; then keep manifest.json; else failed "the release manifest of the Latest release"; fi

for repo in opencontainers/runc containers/crun cri-o/cri-o; do
  name="${repo#*/}.json"
  if RATE_LIMIT_NOTE="${facts}/advisories-${name}.rate-limit" python3 "${api}" \
      "repos/${repo}/security-advisories?state=published&per_page=100" > "${work}/${name}"; then
    keep "${name}"
  else
    failed "the advisories of ${repo}"
  fi
done

# Fedora's security updates of the kernel, for the Fedora the image is built on
fedora="$(jq -r '.packages["kernel-core"] // "" | capture("\\.fc(?<major>[0-9]+)$").major' \
  "${facts}/advisories-shipped.json" 2> /dev/null)"
if [ -n "${fedora}" ] && fetch "${work}/bodhi-kernel.json" \
    "${BODHI_API}?releases=F${fedora}&type=security&packages=kernel&rows_per_page=100"; then
  keep bodhi-kernel.json
else
  failed "Fedora's security updates"
fi

# What k4all could take today: every kernel of that Fedora, not only the ones
# that Fedora calls security updates, and the one in the base image.
if [ -n "${fedora}" ] && fetch "${work}/bodhi-stable.json" \
    "${BODHI_API}?releases=F${fedora}&status=stable&packages=kernel&rows_per_page=20"; then
  keep bodhi-stable.json
else
  failed "the kernels of Fedora"
fi
base_kernel() {
  [ -n "${fedora}" ] || return 1
  skopeo --command-timeout 60s inspect --config --no-creds --retry-times 2 \
    --override-os linux --override-arch amd64 "docker://${BASE_IMAGE}:${fedora}" |
    jq -e --arg image "${BASE_IMAGE}:${fedora}" \
      '.config.Labels["ostree.linux"] // empty | {image: $image, kernel: .}' > "${work}/base-kernel.json"
}
if base_kernel; then keep base-kernel.json; else failed "the kernel of the base image"; fi

if fetch "${work}/kubernetes.json" "${KUBERNETES_FEED}"; then
  keep kubernetes.json
else
  failed "the Kubernetes CVE feed"
fi
if fetch "${work}/kev.json" "${KEV_FEED}"; then
  keep kev.json
else
  failed "the known exploited vulnerabilities"
fi

# The CVE record of each advisory of those two feeds: which product, which
# versions, what score. An identifier without a record (404: reserved, not
# published yet) gets the state NO RECORD; any other failure leaves it out.
record() {
  local code
  more_time || return 1
  code="$(curl -sSL --retry 2 --retry-max-time 60 --max-time 60 -o "$2/$1" -w '%{http_code}' "${CVE_API}/$1")"
  case "${code}" in
    200) ;;
    404) printf '{"cveMetadata": {"cveId": "%s", "state": "NO RECORD"}}' "$1" > "$2/$1" ;;
    *) rm -f "$2/$1"; echo "advisories: no answer about $1 (${code})" >&2; return 1 ;;
  esac
}
export -f record
mkdir "${work}/records"
{
  jq -r '.items[].id' "${facts}/advisories-kubernetes.json"
  jq -r '.vulnerabilities[] | select(.vendorProject == "Linux") | .cveID' "${facts}/advisories-kev.json"
} 2> /dev/null | grep -xE 'CVE-[0-9]{4}-[0-9]+' | sort -u > "${work}/ids"
pages_from_now
xargs -r -P 8 -I '{}' bash -c 'record "$1" "$2"' _ '{}' "${work}/records" < "${work}/ids" || status=1
if find "${work}/records" -type f -exec cat '{}' + |
    jq -n 'reduce inputs as $r ({}; .[$r.cveMetadata.cveId] = $r)' > "${work}/records.json"; then
  keep records.json
else
  failed "the CVE records"
fi

# The vulnerabilities of one kernel in OSV, which has the ranges and the scores
# of the kernel's own CVE team. An answer has pages, also empty ones. Only what
# the planner reads is kept: a kernel of some months has thousands.
osv() { # VERSION [first]    first: stop at the first page with something in it
  local token='' page="${work}/osv-page"
  while :; do
    jq -n --arg version "$1" --arg token "${token}" \
      '{version: $version, package: {ecosystem: "Linux", name: "Kernel"}}
       + if $token == "" then {} else {page_token: $token} end' |
      curl -fsS --retry 2 --retry-max-time 100 --max-time 90 -o "${page}" \
        -H 'Content-Type: application/json' -d @- "${OSV_API}" || return 1
    jq -c '.vulns[]? | {id, summary, published, withdrawn, severity, affected: [.affected[]
      | select(.package.ecosystem == "Linux" and .package.name == "Kernel")
      | {ranges: [.ranges[] | select(.type == "ECOSYSTEM") | {events}]}]}' "${page}" || return 1
    token="$(jq -r '.next_page_token // ""' "${page}")" || return 1
    [ -n "${token}" ] || return 0
    if [ "${2:-}" = first ] && jq -e '.vulns // [] | length > 0' "${page}" > /dev/null; then
      return 0
    fi
    if [ "${SECONDS}" -ge "$((osv_since + OSV_SECONDS))" ]; then
      echo "advisories: OSV did not end its answer in ${OSV_SECONDS} seconds" >&2
      return 1
    fi
  done
}
# control: how many it names for a kernel of 2022, and how many of those have a score.
# With none, an empty answer about ours, or one without a score, would say nothing.
osv_kernel() {
  local version
  version="$(jq -r '.packages["kernel-core"] // "" | split("-")[0] // ""' \
    "${facts}/advisories-shipped.json" 2> /dev/null)"
  [ -n "${version}" ] || return 1
  osv 6.1.1 first > "${work}/osv-control" && osv "${version}" > "${work}/osv" || return 1
  jq -s --arg version "${version}" --slurpfile control "${work}/osv-control" \
    '{version: $version, control: ($control | length),
      control_scored: ($control | map(select(any(.severity[]?; .type == "CVSS_V3"))) | length),
      holes: .}' "${work}/osv" > "${work}/osv-kernel.json"
}
osv_since="${SECONDS}"
if osv_kernel; then keep osv-kernel.json; else failed "the vulnerabilities of the kernel in OSV"; fi

# Which files of the kernel each of them is in that crosses a border: its CVE record
# says so, and OSV does not. The log is public, so it names none of them.
kernel_files() {
  jq -r '.holes[] | select(any(.severity[]?; .score | contains("/S:C/"))) | .id' \
    "${facts}/advisories-osv-kernel.json" > "${work}/crossing" || return 1
  mkdir "${work}/kernel-records"
  grep -xE 'CVE-[0-9]{4}-[0-9]+' "${work}/crossing" | sort -u > "${work}/ids"
  pages_from_now
  xargs -r -P 8 -I '{}' bash -c 'record "$1" "$2" 2> /dev/null' _ '{}' "${work}/kernel-records" \
    < "${work}/ids" || failed "a CVE record of the kernel"
  find "${work}/kernel-records" -type f -exec cat '{}' + |
    jq -n 'reduce inputs as $one ({}; .[$one.cveMetadata.cveId] = (
      [$one.containers.cna.affected[]? | .programFiles // []]
      | if all(length > 0) then add // [] | unique else [] end))' > "${work}/kernel-files.json"
}
if kernel_files; then keep kernel-files.json; else failed "the files of the kernel's holes"; fi

# The QEMU that runs virtual machines: KubeVirt has its own, in the image of its
# launcher. That image has no list of its packages, but this QEMU says which one
# it is. For the KubeVirt of the Latest release, the newest one of the same minor
# and the newest of all.
launcher() {
  local shipped versions version image build
  shipped="$(jq -r '.components.kubevirt.version // ""' "${facts}/advisories-manifest.json")"
  [ -n "${shipped}" ] || return 1
  RATE_LIMIT_NOTE="${facts}/advisories-launcher.json.rate-limit" python3 "${api}" \
    "repos/kubevirt/kubevirt/releases?per_page=100" > "${work}/kubevirt" || return 1
  versions="$(jq -r --arg shipped "${shipped}" '
    def key: ltrimstr("v") | split(".") | map(tonumber);
    ($shipped | key) as $ours
    | [.[] | select(.draft or .prerelease | not) | .tag_name
       | select(test("^v[0-9]+[.][0-9]+[.][0-9]+$")) | select(key > $ours)]
    | [max_by(key), (map(select(key[:2] == $ours[:2])) | max_by(key))]
    | map(values) | unique[]' "${work}/kubevirt")" || return 1
  : > "${work}/launchers"
  for version in "${shipped}" ${versions}; do
    image="${LAUNCHER}:${version}"
    pull "${image}" || return 1
    build="$(docker run --rm --network none --entrypoint /usr/libexec/qemu-kvm "${image}" --version |
      sed -nE 's/^QEMU emulator version .*[(]qemu-kvm-([^)]+)[)]$/\1/p')"
    docker image rm "${image}" > /dev/null
    [ -n "${build}" ] || return 1
    jq -n --arg version "${version}" --arg build "${build}" '{($version): $build}' \
      >> "${work}/launchers"
  done
  jq -s add "${work}/launchers" > "${work}/launcher.json"
}
if launcher; then keep launcher.json; else failed "the QEMU of KubeVirt"; fi

# What Red Hat says of its qemu-kvm, which CentOS Stream builds and KubeVirt
# takes: the list has the scores, the page of each one what became of it.
detail() {
  { more_time &&
    curl -fsSL --retry 2 --retry-max-time 60 --max-time 60 -o "$2/$1" "${RED_HAT_API}/cve/$1.json"; } ||
    { rm -f "$2/$1"; echo "advisories: Red Hat has no answer about one of them" >&2; return 1; }
}
export -f detail
red_hat() {
  fetch "${work}/qemu-list" "${RED_HAT_API}/cve.json?package=qemu-kvm&after=2024-01-01&per_page=1000" ||
    return 1
  mkdir "${work}/details"
  pages_from_now
  jq -r '.[].CVE' "${work}/qemu-list" | grep -xE 'CVE-[0-9]{4}-[0-9]+' | sort -u |
    xargs -r -P 8 -I '{}' bash -c 'detail "$1" "$2"' _ '{}' "${work}/details" || status=1
  find "${work}/details" -type f -exec cat '{}' + |
    jq -n --slurpfile list "${work}/qemu-list" '{
      list: [$list[0][] | {CVE, bugzilla_description, cvss3_scoring_vector}],
      details: (reduce inputs as $one ({}; .[$one.name] = ($one | {package_state, affected_release})))
    }' > "${work}/qemu.json"
}
if red_hat; then keep qemu.json; else failed "Red Hat's list for QEMU"; fi

# Which build of CentOS Stream has which repair: the changelog of the package, for
# each major that one of those QEMUs is from.
qemu_changelog() {
  local stream
  : > "${work}/changelogs"
  for stream in $(jq -r '.[] | capture("[.]el(?<major>[0-9]+)").major' \
      "${facts}/advisories-launcher.json" | sort -u); do
    fetch "${work}/spec" "${CENTOS_QEMU}/c${stream}s/qemu-kvm.spec" || return 1
    jq -Rs --arg stream "${stream}" '{($stream): (split("\n%changelog\n")[1] // error("no changelog"))}' \
      "${work}/spec" >> "${work}/changelogs" || return 1
  done
  [ -s "${work}/changelogs" ] && jq -s add "${work}/changelogs" > "${work}/qemu-changelog.json"
}
if qemu_changelog; then keep qemu-changelog.json; else failed "the changelog of QEMU"; fi

exit "${status}"
