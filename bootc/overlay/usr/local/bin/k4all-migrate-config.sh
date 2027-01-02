#!/bin/bash
# K4All - Configuration Migration
# Handles migration from legacy JSON (/etc/k4all-config.json) to the new
# ClusterConfig CR YAML (/etc/k4all-config.yaml), and future YAML-to-YAML
# schema upgrades.
set -euo pipefail

# K4ALL_ROOT: the tests run the script against a fake root.
ROOT="${K4ALL_ROOT:-}"

source "$ROOT/usr/local/bin/k4all-utils"
CNI_NET_DIR="$ROOT/etc/cni/net.d"
K4ALL_CNI_SHARE="$ROOT/usr/local/share/k4all-cni"

CONFIG_YAML="$ROOT/etc/k4all-config.yaml"
CONFIG_JSON="$ROOT/etc/k4all-config.json"
CONFIG_DEFAULT="$ROOT/usr/local/share/k4all-config.yaml.default"
RELEASE_MANIFEST="$ROOT/etc/k4all-release.yaml"
RELEASE_MANIFEST_DEFAULT="$ROOT/usr/local/share/k4all-release.yaml"

# =========================================================================
# The settings of k4all 1.x: /etc/k4all-config.json
# =========================================================================
LEGACY=""       # the JSON, without comments and with the names of 1.6.1 and later
NEW=""          # the YAML that is being made
TAKEN=()        # the jq filters of the settings that were read
PUT=()          # the settings that were written, as spec paths

read_legacy() {
    # As 1.x read it: the comment lines go. Up to 1.6.0 "cluster" was "node".
    LEGACY=$(sed '/^[[:space:]]*\/\//d' "$CONFIG_JSON" | jq '
        if type != "object" then error("not an object") else . end
        | if (.node | type) == "object" and (has("cluster") | not) then
            .cluster = (.node | .customApiEndPoint = .customHostname
                              | .apiEndPointUseHostName = .useHostname
                              | del(.customHostname, .useHostname))
            | del(.node)
          else . end') && [ -n "$LEGACY" ]
}

# put PATH VALUE [VALUES]: writes spec.PATH and says so, a boolean when VALUES
# is "true|false". A proxy can carry a password: its value is not for the log,
# and k4all-restore.sh says when the one of the installer wins.
put() {
    local path="$1" value="$2" had said was=""
    had=$(yq e ".spec.$path" "$NEW")
    if [ "${3:-}" = "true|false" ]; then
        VALUE="$value" yq e ".spec.$path = (strenv(VALUE) == \"true\")" -i "$NEW"
    else
        VALUE="$value" yq e ".spec.$path = strenv(VALUE)" -i "$NEW"
    fi
    PUT+=("$path")
    said="${value:-empty}"
    case "$had" in
        "$value"|null|"") ;;
        *) was=" (instead of $had)" ;;
    esac
    case "$path" in
        proxy.*) said="${value:+set}"; said="${said:-empty}"; was="" ;;
    esac
    echo "  $path: $said$was"
}

# take PATH FILTER DEFAULT [VALUES]: spec.PATH gets what the JSON has under
# FILTER, or DEFAULT, what 1.x did without it. VALUES are the ones that k4all
# 2.x knows ("true|false": a boolean). Another one is named and left out: the
# API server would refuse the whole ClusterConfig for it.
take() {
    local path="$1" filter="$2" default="$3" values="${4:-}" value
    value=$(jq -r "($filter)? | if . == null then \"\" else tostring end" <<<"$LEGACY")
    TAKEN+=("$filter")
    if [ -n "$value" ] && [ -n "$values" ] && [[ "|$values|" != *"|$value|"* ]]; then
        echo "  WARNING: ${filter#.} is '$value', which k4all 2.x does not know: left out"
        value=""
    fi
    put "$path" "${value:-$default}" "$values"
}

# migrate_json_to_yaml BASE: the YAML is BASE with the settings of the JSON in
# it. What 1.x had no setting for stays as BASE has it.
migrate_json_to_yaml() {
    local base="$1" role left net key
    NEW="${CONFIG_YAML}.new"
    cp -p "$base" "$NEW"
    role=$(tr -d '[:space:]' < "$ROOT/etc/node-type" 2>/dev/null || true)
    if [ "$base" = "$CONFIG_DEFAULT" ]; then
        # What a new v2.7.0 install gets is not this cluster's: absent, k4all
        # owns none of it, and nothing changes on the running cluster.
        yq e 'del(.spec.nodes) | del(.spec.features.virt.metadata) | del(.spec.features.rook)' -i "$NEW"
        role=""
    fi

    echo "From k4all-config.json (k4all 1.x):"
    # A node that joins has no CNI in its file: it is the bootstrap node's
    # choice, and 1.x wrote its default there (#63).
    case "$role" in
        control|worker) ;;
        *) take networking.cni.type .networking.cni.type calico 'calico|cilium' ;;
    esac
    take networking.firewalld.enabled .networking.firewalld.enabled false 'true|false'
    take features.virt.enabled .features.virt.enabled false 'true|false'
    take features.virt.emulation .features.virt.emulation auto 'true|false|auto'
    take features.argocd.enabled .features.argocd.enabled false 'true|false'
    take cluster.ha.type .cluster.ha.type none 'none|kubevip'
    take cluster.ha.interface .cluster.ha.interface auto
    take cluster.ha.apiControlEndpoint .cluster.ha.apiControlEndpoint ""
    take cluster.ha.apiControlEndpointSubnetSize .cluster.ha.apiControlEndpointSubnetSize ""
    take cluster.customApiEndPoint .cluster.customApiEndPoint ""
    take cluster.apiEndPointUseHostName .cluster.apiEndPointUseHostName false 'true|false'
    take proxy.httpProxy .proxy.http_proxy ""
    take proxy.httpsProxy .proxy.https_proxy ""
    take proxy.noProxy .proxy.no_proxy ""

    # 1.x had the cluster's networks in the kubeadm configuration only.
    if [ -f "$ROOT/opt/k4all/k8s-config-restored" ]; then
        echo "From k8s-config.yaml, the kubeadm configuration of the backup:"
        for key in podNetwork:podSubnet serviceNetwork:serviceSubnet; do
            net=$(yq e "select(.kind == \"ClusterConfiguration\") | .networking.${key#*:} // \"\"" \
                "$ROOT/etc/k8s-config.yaml")
            [ -z "$net" ] || put "cluster.${key%%:*}" "$net"
        done
    fi

    # Names only: a join command among them carries its token.
    left=$(jq -r --arg taken "${TAKEN[*]}" '
        ($taken | split(" ")) as $taken
        | [paths(type != "object" and type != "array") | map(tostring) | join(".")
           | select(. != "version" and (("." + .) as $p | $taken | index([$p]) == null))]
        | join(", ")' <<<"$LEGACY")
    [ -z "$left" ] || echo "Left out, not settings of k4all 2.x: $left"
    if [ "$base" != "$CONFIG_DEFAULT" ]; then
        left=$(yq e '.spec | .. | select(tag != "!!map" and tag != "!!seq") | path | join(".")' "$NEW" \
            | sed 's/^spec\.//' | grep -vxF -f <(printf '%s\n' "${PUT[@]}") | paste -sd ' ' || true)
        [ -z "$left" ] || echo "From this installation, k4all 1.x had no setting for them: ${left// /, }"
    fi

    # The JSON last: a try that was cut short starts again from it.
    mv "$NEW" "$CONFIG_YAML"
    mv "$CONFIG_JSON" "${CONFIG_JSON}.migrated"
    echo "k4all-config.json is now in $CONFIG_YAML; the file itself is ${CONFIG_JSON}.migrated"
}

# =========================================================================
# YAML-to-YAML schema upgrades (future version bumps)
# =========================================================================
migrate_yaml_schema() {
    echo "Checking ClusterConfig YAML schema version..."

    local api_version
    api_version=$(yq e '.apiVersion' "$CONFIG_YAML" 2>/dev/null || echo "")

    if [ "$api_version" != "k4all.magesgate.com/v1alpha1" ]; then
        echo "WARNING: Unknown apiVersion '$api_version' — skipping YAML migration"
        return
    fi

    # Ensure ingress section exists, for the controller the image runs:
    # Traefik (spec.ingress.traefik) from v2.4.0, ingress-nginx
    # (spec.ingress.nginx) before. With Traefik, spec.ingress.nginx moves
    # there just below.
    if [ "$(yq e '.spec.ingress' "$CONFIG_YAML")" = "null" ]; then
        local ingress_key=nginx
        traefik_is_active "$RELEASE_MANIFEST_DEFAULT" && ingress_key=traefik
        yq e ".spec.ingress.${ingress_key}.isDefault = true" -i "$CONFIG_YAML"
        yq e ".spec.ingress.${ingress_key}.dedicatedIP = \"\"" -i "$CONFIG_YAML"
        yq e '.spec.ingress.cilium.dedicatedIP = ""' -i "$CONFIG_YAML"
        echo "  Added missing ingress section (spec.ingress.${ingress_key})"
    fi

    migrate_ingress_nginx_to_traefik

    # Ensure proxy section exists (added in operator v0.2.0)
    if [ "$(yq e '.spec.proxy' "$CONFIG_YAML")" = "null" ]; then
        yq e '.spec.proxy.httpProxy = ""' -i "$CONFIG_YAML"
        yq e '.spec.proxy.httpsProxy = ""' -i "$CONFIG_YAML"
        yq e '.spec.proxy.noProxy = ""' -i "$CONFIG_YAML"
        echo "  Added missing proxy section"
    fi

    echo "ClusterConfig YAML schema is up to date."
}

# =========================================================================
# spec.ingress.nginx -> spec.ingress.traefik (from v2.4.0)
# =========================================================================
# Traefik replaced ingress-nginx in v2.4.0. Configs written before only have
# spec.ingress.nginx, which Traefik followed while spec.ingress.traefik was
# missing. Once the image runs Traefik, the nginx settings (dedicatedIP,
# isDefault) become spec.ingress.traefik, in the same place, unless that key
# already exists; then spec.ingress.nginx goes away. k4all-operator v0.5.0
# (pinned from v2.4.0) moves the ClusterConfig in the cluster the same way,
# during the v2.4.0 sync. The script ships from the v2.2.4 bridge on; before
# v2.4.0 the image runs no Traefik and nothing moves. Runs at every boot:
# without spec.ingress.nginx there is nothing left to do.
# The ClusterConfig has no spec.ingress.nginx from v2.9.0. This stays: a backup
# of an old release can have the key. k4all-upgrade (move_ingress_settings)
# does the same in the cluster, before the CRD without the key is applied.
migrate_ingress_nginx_to_traefik() {
    traefik_is_active "$RELEASE_MANIFEST_DEFAULT" || return 0
    [ "$(yq e '(.spec.ingress // {}) | has("nginx")' "$CONFIG_YAML")" = "true" ] || return 0

    local backup="${CONFIG_YAML}.ingress-nginx.migrated"
    if [ ! -e "$backup" ]; then
        cp -p "$CONFIG_YAML" "$backup"
        echo "  Backup saved as $backup"
    fi

    if [ "$(yq e '.spec.ingress | has("traefik")' "$CONFIG_YAML")" = "true" ]; then
        yq e 'del(.spec.ingress.nginx)' -i "$CONFIG_YAML"
        echo "  Removed spec.ingress.nginx (spec.ingress.traefik already set)"
        return 0
    fi

    local dedicated_ip is_default
    dedicated_ip=$(yq e '.spec.ingress.nginx.dedicatedIP // ""' "$CONFIG_YAML")
    # Not `// true`: yq's // also replaces an explicit false. Left out, the
    # controller is the default class (as in the ClusterConfig CRD).
    is_default=$(yq e '.spec.ingress.nginx.isDefault' "$CONFIG_YAML")
    [ "$is_default" = "false" ] || is_default=true
    # Rename the key in place (order and comments stay), then write both
    # fields explicitly.
    INGRESS_IP="$dedicated_ip" yq e \
        '(.spec.ingress.nginx | key) = "traefik" |
         .spec.ingress.traefik.dedicatedIP = strenv(INGRESS_IP) |
         .spec.ingress.traefik.isDefault = '"$is_default" -i "$CONFIG_YAML"
    echo "  Moved spec.ingress.nginx to spec.ingress.traefik" \
         "(dedicatedIP '${dedicated_ip}', isDefault ${is_default})"
}

# =========================================================================
# Release manifest migration
# =========================================================================
migrate_release_manifest() {
    if [ ! -f "$RELEASE_MANIFEST" ]; then
        if [ -f "$RELEASE_MANIFEST_DEFAULT" ]; then
            cp "$RELEASE_MANIFEST_DEFAULT" "$RELEASE_MANIFEST"
            echo "Installed default release manifest"
        fi
        return
    fi

    if [ -f "$RELEASE_MANIFEST_DEFAULT" ]; then
        yq eval-all 'select(fileIndex == 0) * select(fileIndex == 1)' \
            "$RELEASE_MANIFEST" "$RELEASE_MANIFEST_DEFAULT" > "${RELEASE_MANIFEST}.merged"
        mv "${RELEASE_MANIFEST}.merged" "$RELEASE_MANIFEST"
        echo "Release manifest merged with defaults"
    fi
}

# =========================================================================
# Backups: readable by root only
# =========================================================================
# As k4all-backup.sh and the installer make them from v2.8.5. This is for the
# older ones, in the folders that k4all puts them into. No link is followed, and
# nothing here stops the boot. A folder of the admin's own: k4all-backup.sh.
close_backups() {
    local dir
    for dir in "$ROOT/var/opt/k4all/backups" "$ROOT/var/opt/k4all/restore" \
               "$ROOT/var/lib/k4all/upgrade/backup"; do
        [ -d "$dir" ] || continue
        find "$dir" -maxdepth 3 -type f -name 'k4all-backup-*.tar.gz' \
            \( ! -uid 0 -o ! -gid 0 -o -perm /7177 \) \
            \( -exec chown -h root:root {} \; -o -true \) \
            -exec chmod 0600 {} \; -printf 'Readable by root only: %p\n' || true
    done
}

# =========================================================================
# Main
# =========================================================================

# k4all-restore.sh, with a backup of k4all 1.x: there the settings are in the
# JSON alone, and the YAML is the one that the installer wrote for this node. The
# JSON wins (#452). Everywhere else the YAML does, below. The rest of the
# migration comes with fck8s-migrate, after the restore.
if [ "${1:-}" = "--restored" ]; then
    if read_legacy; then
        [ -f "$CONFIG_YAML" ] || CONFIG_BASE="$CONFIG_DEFAULT"
        migrate_json_to_yaml "${CONFIG_BASE:-$CONFIG_YAML}"
    else
        echo "WARNING: the k4all-config.json of the backup cannot be read: the settings are the ones chosen in the installer"
        mv "$CONFIG_JSON" "${CONFIG_JSON}.migrated"
    fi
    exit 0
fi

# First: a configuration that cannot be read ends the script.
close_backups

echo "K4All configuration migration starting..."

# Step 1: Migrate from legacy JSON if it exists
if [ -f "$CONFIG_JSON" ] && [ ! -f "$CONFIG_YAML" ]; then
    read_legacy
    migrate_json_to_yaml "$CONFIG_DEFAULT"
elif [ -f "$CONFIG_JSON" ] && [ -f "$CONFIG_YAML" ]; then
    echo "Both JSON and YAML configs exist — using YAML, archiving JSON"
    mv "$CONFIG_JSON" "${CONFIG_JSON}.migrated"
fi

# Step 2: Schema upgrades on existing YAML
if [ -f "$CONFIG_YAML" ]; then
    migrate_yaml_schema
fi

# Step 3: Release manifest
migrate_release_manifest

# Step 4: CRI-O's example CNI networks, which the image no longer installs,
# go once the cluster's CNI is there (a new bootstrap node borrowed the
# bridge; ostree keeps an /etc file that was changed by hand). Before the
# kubelet starts, so that no pod starts on the bridge again. A handover
# that a reboot cut short keeps its marker: k4all-crio-bridge-handover
# finishes it after the boot.
drop_crio_cni

echo "K4All configuration migration complete."
