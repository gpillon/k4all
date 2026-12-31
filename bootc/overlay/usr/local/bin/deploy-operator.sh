#!/bin/bash
# K4All - Deploy Operator
# Applies the ClusterConfig CR, creates the ReleaseManifest CR,
# and deploys the k4all-operator from a GitHub release.
# A cluster that came back from a backup has all three: it keeps its
# ClusterConfig, and its release never goes back.
set -euo pipefail

source /usr/local/bin/k4all-utils

DONE_FILE="/opt/k4all/operator-deployed.done"
# shellcheck disable=SC2034 # unused, kept
DEFAULT_CONFIG="/usr/local/share/k4all-config.yaml.default"

if [ -f "$DONE_FILE" ]; then
    echo "Operator already deployed. Exiting."
    exit 0
fi

RELEASE_MANIFEST="/etc/k4all-release.yaml"
CONFIG_YAML="/etc/k4all-config.yaml"
OPERATOR_INSTALL_YAML="/tmp/k4all-operator-install.yaml"
KUBECONFIG="/var/roothome/.kube/config"
export KUBECONFIG

MAX_WAIT=300
INTERVAL=5

NOT_SET_UP="The k4all-operator is not set up, and without it nothing is installed in the cluster"
WHAT_FAILED="$NOT_SET_UP"
LAST_ERROR=""   # the last die()
REPORTED=""     # set when the login prompt already says why

die() {
    LAST_ERROR="$1"
    echo "ERROR: $1" >&2
    exit 1
}

# The end of the script. Without it the node has a cluster in which nothing
# is installed, and only the journal would know why. The unit has no retry of
# its own: it runs again at the next boot, until it succeeds.
finish() {
    local rc="$1" failed="$2"
    if [ "$rc" -eq 0 ]; then
        clear_first_boot_error
        return 0
    fi
    [ -z "$REPORTED" ] || return 0
    report_first_boot_error "$WHAT_FAILED: ${LAST_ERROR:-this command failed: $failed}
Fix the cause, then: systemctl restart fck8s-operator-deploy (a reboot tries again too).
The log: journalctl -u fck8s-operator-deploy"
}
trap 'finish "$?" "$BASH_COMMAND"' EXIT
# The unit's TimeoutStartSec: without this trap the exit status that finish
# sees is the one of the last command, often 0.
trap 'die "it was stopped before it was done (the unit has 10 minutes)"' TERM

# apply_file FILE [OPTION...]: kubectl apply, with the API server's own words
# in the error when it refuses the object.
apply_file() {
    local file="$1" out
    shift
    if ! out=$(kubectl apply "$@" -f "$file" 2>&1); then
        echo "$out" >&2
        die "the cluster did not accept $file: $(tail -n 10 <<<"$out")"
    fi
    echo "$out"
}

# =========================================================================
# Wait for the API server to become ready
# =========================================================================
wait_for_api_server() {
    echo "Waiting for Kubernetes API server..."
    local elapsed=0
    while ! kubectl get --raw="/readyz" &>/dev/null; do
        sleep "$INTERVAL"
        elapsed=$((elapsed + INTERVAL))
        if [ "$elapsed" -ge "$MAX_WAIT" ]; then
            die "the API server is not ready after ${MAX_WAIT}s"
        fi
    done
    echo "API server is ready."
}

# =========================================================================
# Apply the ClusterConfig CR directly from /etc/k4all-config.yaml
# =========================================================================
apply_cluster_config() {
    echo "Applying ClusterConfig CR from $CONFIG_YAML ..."
    if [ ! -f "$CONFIG_YAML" ]; then
        die "$CONFIG_YAML not found"
    fi
    apply_file "$CONFIG_YAML" --validate=ignore
    echo "ClusterConfig CR applied."
}

# =========================================================================
# Create the ReleaseManifest CR from /etc/k4all-release.yaml
# =========================================================================
RESTORED_FROM_FILE="${RESTORED_FROM_FILE:-/opt/k4all/restored-from-version}"

# A cluster of k4all 2.x that k4all-restore.sh put back brings its operator,
# its ClusterConfig and its ReleaseManifest in etcd. The files of this node are
# older: the backup has them as the installation wrote them, and the settings of
# a running cluster change in the ClusterConfig only. Applied, they would turn
# off what was turned on later and take a cluster patch back (#562).
#
# Both signs are needed. A ReleaseManifest alone is also there when the first
# boot of a new installation stopped just before its end, and a restored k4all
# 1.x cluster has none. The version in RESTORED_FROM_FILE says nothing: for a
# backup of 2.x it is mostly "unknown".
CLUSTER_RELEASE=""   # the restored cluster's release
restored_with_a_release_manifest() {
    local crd found
    [ -e "$RESTORED_FROM_FILE" ] || return 1
    WHAT_FAILED="The cluster is restored, but the last step after it failed"
    # An API server that does not answer is not "there is none".
    crd=$(kubectl get crd releasemanifests.k4all.magesgate.com --ignore-not-found -o name) \
        || die "cannot see whether the restored cluster has a ReleaseManifest"
    [ -n "$crd" ] || { WHAT_FAILED="$NOT_SET_UP"; return 1; }
    found=$(kubectl get releasemanifest k4all --ignore-not-found \
        -o jsonpath='{.metadata.name} {.spec.osImage.imageTag}') \
        || die "cannot read the ReleaseManifest of the restored cluster"
    [ -n "$found" ] || { WHAT_FAILED="$NOT_SET_UP"; return 1; }
    CLUSTER_RELEASE="${found#* }"
}

# compare_releases A B: older, same, newer, or unknown for a release that is not
# a version (a development build). With "~" for "-", sort -V puts a release
# candidate before its release.
compare_releases() {
    local a b version='^v?[0-9]+\.[0-9]+\.[0-9]+(-.*)?$'
    if [ "$1" = "$2" ]; then
        echo same
    elif [[ ! "$1" =~ $version || ! "$2" =~ $version ]]; then
        echo unknown
    else
        a="$(tr - '~' <<<"${1#v}")"
        b="$(tr - '~' <<<"${2#v}")"
        [ "$(sort -V <<<"$a"$'\n'"$b")" = "$a"$'\n'"$b" ] && echo older || echo newer
    fi
}

# From this k4all-operator on the CRD of the ClusterConfig has no
# spec.ingress.nginx: once it is applied the API server drops that key.
# k4all-upgrade has the same number.
INGRESS_NGINX_GONE="v0.10.0"
# dedicatedIP and isDefault of the old key, from before the new CRD until they
# are in spec.ingress.traefik: a run after a stop in between finds them here.
OLD_INGRESS_FILE="${OLD_INGRESS_FILE:-/opt/k4all/old-ingress-settings}"

# The settings of the old key move to spec.ingress.traefik before the new CRD,
# as in an upgrade (k4all-operator#267). The CRD of a cluster from before v2.4.0
# has no spec.ingress.traefik that could take them: they wait in a file, and
# restore_ingress_settings writes them after the new CRD.
move_ingress_settings() {
    local operator settings
    if [ "$(compare_releases "$CLUSTER_RELEASE" v2.4.0)" != older ]; then
        /usr/local/bin/k4all-upgrade sync-manifest --settings-only \
            || die "the cluster did not go forward from $CLUSTER_RELEASE to $1: spec.ingress.nginx of its ClusterConfig did not move to spec.ingress.traefik"
        return 0
    fi
    # An older operator moves them itself. A prerelease counts as its release,
    # and a version that is no release as one without the key.
    operator="$(yq -r '.spec.components.k4all-operator.version // ""' "$RELEASE_MANIFEST")"
    [ "$(compare_releases "${operator%%-*}" "$INGRESS_NGINX_GONE")" != older ] || return 0
    settings=$(kubectl get clusterconfigs -o json) \
        || die "cannot read the ClusterConfig of the restored cluster"
    # isDefault left out: the controller is the default class.
    settings=$(jq -c '.items[0].spec.ingress // {} | select(has("nginx")) | .nginx |
        {dedicatedIP: (.dedicatedIP // ""), isDefault: (.isDefault != false)}' <<<"$settings")
    [ -n "$settings" ] || return 0
    echo "$settings" > "$OLD_INGRESS_FILE"
    sync "$OLD_INGRESS_FILE"
}

# Without spec.ingress.traefik Traefik is not the default class, has no ports on
# the node and no dedicated IP. For a moment the API server may still have the
# old CRD, which drops the new key without an error: so read it again.
restore_ingress_settings() {
    local settings config tries=0
    [ -s "$OLD_INGRESS_FILE" ] || return 0
    settings="$(cat "$OLD_INGRESS_FILE")"
    while true; do
        config=$(kubectl get clusterconfigs -o json) \
            || die "cannot read the ClusterConfig of the restored cluster"
        ! jq -e '.items[0].spec.ingress.traefik' <<<"$config" >/dev/null || break
        [ "$tries" -lt 12 ] \
            || die "the ClusterConfig does not keep spec.ingress.traefik, which takes the settings of spec.ingress.nginx: $settings"
        [ "$tries" -eq 0 ] || sleep "$INTERVAL"
        tries=$((tries + 1))
        kubectl patch clusterconfigs "$(jq -r '.items[0].metadata.name' <<<"$config")" \
            --type merge -p '{"spec":{"ingress":{"traefik":'"$settings"'}}}' \
            || die "cannot write spec.ingress.traefik of the ClusterConfig, which takes the settings of spec.ingress.nginx: $settings"
    done
    [ "$tries" -eq 0 ] \
        || echo "ClusterConfig: spec.ingress.traefik has the settings that spec.ingress.nginx had: $settings"
    rm -f "$OLD_INGRESS_FILE"
}

# The ClusterConfig stays in every case. A release that is older than this
# node's goes forward: first the operator with its CRDs, from this image, then
# the ReleaseManifest, by the tool that does it in an upgrade. It keeps what is
# Unmanaged in the cluster, and the custom values.
continue_restored_cluster() {
    local release
    release="$(yq -r '.spec.osImage.imageTag // ""' "$RELEASE_MANIFEST")"
    echo "The cluster came back from a backup with its own ClusterConfig: $CONFIG_YAML is not applied"
    case "$(compare_releases "$CLUSTER_RELEASE" "$release")" in
        older)
            echo "Its release goes forward: $CLUSTER_RELEASE -> $release"
            move_ingress_settings "$release"
            deploy_operator
            restore_ingress_settings
            update_topolvm_after_pool_rename
            /usr/local/bin/k4all-upgrade sync-manifest --no-wait \
                || die "the cluster did not go forward from $CLUSTER_RELEASE to $release"
            return ;;
        unknown)
            echo "WARNING: its release (${CLUSTER_RELEASE:-unknown}) and the one of this node (${release:-unknown}) cannot be compared. It stays; to take the one of this node: sudo k4all-upgrade sync-manifest" ;;
        *)
            echo "It keeps its release: $CLUSTER_RELEASE (this node: $release)" ;;
    esac
    update_topolvm_after_pool_rename
}

# component_present NAME TYPE NAMESPACE: is the component already running?
component_present() {
    local name="$1" type="$2" ns="$3"
    case "$type" in
        helm|helm-oci)
            helm status "$name" -n "$ns" >/dev/null 2>&1 ;;
        manifest)
            case "$name" in
                gateway-api) kubectl get crd gateways.gateway.networking.k8s.io >/dev/null 2>&1 ;;
                metrics-server) kubectl -n kube-system get deploy metrics-server >/dev/null 2>&1 ;;
                multus-cni) kubectl -n kube-system get ds kube-multus-ds >/dev/null 2>&1 ;;
                # The upstream manifest names the DaemonSet after the arch.
                # No pipe into grep -q: kubectl may still be writing when
                # grep ends, and dies of SIGPIPE (pipefail).
                ovs-cni) grep -q "^daemonset.apps/ovs-cni" \
                             <<<"$(kubectl -n kube-system get ds -o name 2>/dev/null)" ;;
                *)
                    [ -n "$ns" ] && [ "$ns" != "kube-system" ] &&
                        [ -n "$(kubectl -n "$ns" get deploy,ds,sts -o name 2>/dev/null)" ] ;;
            esac ;;
        *)
            return 1 ;;
    esac
}

# A cluster restored from a k4all 1.x backup was not made by this release:
# what it already runs keeps running as it is (management: Unmanaged), and
# the user hands each component to the operator when its values are in the
# ClusterConfig. Components with a management in the manifest (the operator,
# kube-vip) keep it; missing ones are installed as usual.
mark_restored_components_unmanaged() {
    local from name type ns management
    from="$(cat "$RESTORED_FROM_FILE" 2>/dev/null || true)"
    case "$from" in
        1.*) ;;
        *) return 0 ;;
    esac
    echo "Cluster restored from a k4all ${from} backup: components already there stay Unmanaged"
    while IFS=$'\t' read -r name type ns management; do
        [ -n "$management" ] && continue
        if component_present "$name" "$type" "$ns"; then
            NAME="$name" yq -i '.spec.components[strenv(NAME)].management = "Unmanaged"' "$RELEASE_MANIFEST"
            echo "  ${name}: already in the cluster, management Unmanaged"
        fi
    done < <(yq -r '.spec.components | to_entries | .[] |
        [.key, .value.type, (.value.namespace // ""), (.value.management // "")] | @tsv' "$RELEASE_MANIFEST")
}

# The IngressClass nginx of k4all 1.x's ingress-nginx is also one of Traefik's,
# and Helm does not take it over. k4all does not uninstall ingress-nginx by
# itself: the cluster's Ingresses are served by it (#581). `k4all-upgrade status`
# says this too, as long as it is so.
say_what_keeps_traefik_away() {
    local from
    from="$(cat "$RESTORED_FROM_FILE" 2>/dev/null || true)"
    [[ "$from" == 1.* ]] || return 0
    component_present ingress-nginx helm ingress-nginx || return 0
    echo "WARNING: the ingress-nginx of k4all 1.x still has the IngressClass nginx. It goes on serving, and Traefik will be Failed: it cannot be installed next to it. Cluster patches wait for Traefik."
    echo "  To change over: sudo KUBECONFIG=/etc/kubernetes/admin.conf helm -n ingress-nginx uninstall ingress-nginx"
    echo "  Then no Ingress answers until Traefik is Installed, some minutes later."
}

# The installer writes the ClusterConfig of a new install, with the
# settings k4all v2.7.0 gives new clusters (spec §3): maxPods 250, the
# metadata service. A cluster restored from a 1.x backup was not made by
# this release: maxPods would roll its nodes' kubelets, the metadata
# service would come with virt. While they are still the installer's
# defaults they go (absent, k4all owns neither); a value the kickstart
# chose stays. A new cluster or a 2.x restore (whose backup has its own
# ClusterConfig) keeps them.
drop_new_install_defaults() {
    local from
    from="$(cat "$RESTORED_FROM_FILE" 2>/dev/null || true)"
    case "$from" in
        1.*) ;;
        *) return 0 ;;
    esac
    yq -i 'del(.spec.nodes.kubelet.maxPods | select(. == 250)) |
        del(.spec.nodes.kubelet | select(length == 0)) |
        del(.spec.nodes | select(length == 0)) |
        del(.spec.features.virt.metadata |
            select(.enabled == true and .scope == "Labelled" and length == 2))' "$CONFIG_YAML"
    echo "Cluster restored from a k4all ${from} backup: the new-install defaults (maxPods, metadata) left out"
}

POOL_RENAMED_FILE="${POOL_RENAMED_FILE:-/opt/k4all/thin-pool-renamed-from}"

# setup-lvm.sh renamed a thin pool to vg_data/thin-pool (a kept vg_data from a
# v1.x node). An lvmd already in the cluster still names the old pool and
# could not find it: point its ConfigMaps at the new name and restart
# TopoLVM's node pods. The rest of TopoLVM is left as it is.
update_topolvm_after_pool_rename() {
    local old cm ns yaml changed=0
    old="$(cat "$POOL_RENAMED_FILE" 2>/dev/null || true)"
    [ -n "$old" ] || return 0
    while read -r ns cm; do
        [ -n "$cm" ] || continue
        yaml="$(kubectl -n "$ns" get cm "$cm" -o jsonpath='{.data.lvmd\.yaml}' 2>/dev/null || true)"
        grep -Eq "name: (vg_data/)?${old}\$" <<<"$yaml" || continue
        sed -E "s#name: (vg_data/)?${old}\$#name: thin-pool#" <<<"$yaml" > /tmp/k4all-lvmd.yaml
        kubectl -n "$ns" create cm "$cm" --from-file=lvmd.yaml=/tmp/k4all-lvmd.yaml \
            --dry-run=client -o yaml | kubectl apply -f -
        echo "  ${ns}/${cm}: thin pool ${old} -> thin-pool"
        changed=1
    done < <(kubectl get cm -A -o jsonpath='{range .items[?(@.data.lvmd\.yaml)]}{.metadata.namespace} {.metadata.name}{"\n"}{end}' 2>/dev/null)
    rm -f /tmp/k4all-lvmd.yaml
    if [ "$changed" = 1 ]; then
        kubectl get pods -A -l app.kubernetes.io/name=topolvm --no-headers \
            -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name 2>/dev/null \
            | while read -r ns pod; do
                case "$pod" in *lvmd*|*node*) kubectl -n "$ns" delete pod "$pod" --wait=false ;; esac
            done
    fi
    mv -f "$POOL_RENAMED_FILE" "${POOL_RENAMED_FILE}.done"
}

create_release_manifest_cr() {
    echo "Creating ReleaseManifest CR ..."
    if [ ! -f "$RELEASE_MANIFEST" ]; then
        die "$RELEASE_MANIFEST not found"
    fi
    apply_file "$RELEASE_MANIFEST"
    echo "ReleaseManifest CR applied."
}

# =========================================================================
# Deploy the k4all-operator from the release manifest
# =========================================================================
deploy_operator() {
    echo "Deploying k4all-operator..."

    # Read the operator source URL template from the release manifest
    local source_template version version_url
    source_template=$(yq e '.spec.components.k4all-operator.source' "$RELEASE_MANIFEST")
    version=$(yq e '.spec.components.k4all-operator.version' "$RELEASE_MANIFEST")

    if [ -z "$source_template" ] || [ "$source_template" = "null" ]; then
        echo "WARNING: k4all-operator source not found in release manifest"
        echo "Attempting to apply baked-in operator manifests..."
        if [ -f /usr/local/share/k4all-operator-install.yaml ]; then
            apply_file /usr/local/share/k4all-operator-install.yaml
            echo "Baked-in operator manifests applied."
            return
        fi
        die "no operator manifests available"
    fi

    # Resolve "latest" version from GitHub API
    if [ "$version" = "latest" ]; then
        version_url=$(yq e '.spec.components.k4all-operator.versionUrl' "$RELEASE_MANIFEST")
        if [ -n "$version_url" ] && [ "$version_url" != "null" ]; then
            echo "Resolving latest version from $version_url ..."
            # Same rule as the operator's resolver: newest stable release
            version=$(curl -sL "$version_url" \
                | jq -r '[.[] | select(.prerelease == false and .draft == false)][0].tag_name // empty')
            if [ -z "$version" ] || [ "$version" = "null" ]; then
                echo "WARNING: Could not resolve latest version, using 'latest' tag"
                version="latest"
            else
                echo "Resolved version: $version"
            fi
        fi
    fi

    # Replace {{ version }} placeholder in source URL
    local source_url="${source_template//\{\{ version \}\}/$version}"
    source_url="${source_url//\{\{version\}\}/$version}"

    echo "Downloading operator manifest from: $source_url"
    if curl -sfL "$source_url" -o "$OPERATOR_INSTALL_YAML"; then
        apply_file "$OPERATOR_INSTALL_YAML"
        rm -f "$OPERATOR_INSTALL_YAML"
        echo "k4all-operator deployed successfully."
    else
        echo "WARNING: Failed to download operator manifest from release"
        echo "Attempting to apply baked-in operator manifests..."
        if [ -f /usr/local/share/k4all-operator-install.yaml ]; then
            apply_file /usr/local/share/k4all-operator-install.yaml
            echo "Baked-in operator manifests applied as fallback."
        else
            die "no operator manifests available"
        fi
    fi
}

# =========================================================================
# Main
# =========================================================================
echo "=== K4All Operator Deployment ==="

# From k4all-operator v0.8.0 the API server refuses a new ClusterConfig with
# keepalived. The restore and phase 3 stop before this step, but phase 3 runs
# once: a file changed after it, on a node whose operator is not deployed
# yet, is caught here, before anything is applied.
refuse_keepalived "$CONFIG_YAML" \
    "Set spec.cluster.ha.type in $CONFIG_YAML to kubevip or none, then: systemctl restart fck8s-operator-deploy (a reboot tries again too)." \
    || { REPORTED=1; exit 1; }

wait_for_api_server

if restored_with_a_release_manifest; then
    continue_restored_cluster
else
    # Apply CRDs first (needed before the CRs can be created)
    deploy_operator

    # Now apply the CRs
    drop_new_install_defaults
    apply_cluster_config
    mark_restored_components_unmanaged
    update_topolvm_after_pool_rename
    create_release_manifest_cr
    say_what_keeps_traefik_away
fi

echo "=== K4All Operator Deployment Complete ==="
touch "$DONE_FILE"

# Pods that started on CRI-O's bridge, lent to this node until the operator
# installs the cluster's CNI, hold addresses no other node can route
# (coredns among them). Once the CNI is there, start them again on it and
# drop the bridge. In the background: this unit must not wait for Calico.
# k4all-crio-bridge-handover.service retries what failed, and runs again at
# boot until no pod is left on the bridge.
if [ -e "$K4ALL_CNI_MARKER" ]; then
    systemctl start --no-block k4all-crio-bridge-handover.service \
        || echo "WARNING: could not start the CNI handover; the next boot and generate_join.sh do it"
fi