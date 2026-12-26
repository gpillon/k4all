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
export CVE_API

facts="$1"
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
  docker pull --quiet "${image}" >&2 || return 1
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
  code="$(curl -sSL --retry 3 --retry-max-time 180 --max-time 60 -o "$2/$1" -w '%{http_code}' "${CVE_API}/$1")"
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
xargs -r -P 8 -I '{}' bash -c 'record "$1" "$2"' _ '{}' "${work}/records" < "${work}/ids" || status=1
if find "${work}/records" -type f -exec cat '{}' + |
    jq -n 'reduce inputs as $r ({}; .[$r.cveMetadata.cveId] = $r)' > "${work}/records.json"; then
  keep records.json
else
  failed "the CVE records"
fi

exit "${status}"
