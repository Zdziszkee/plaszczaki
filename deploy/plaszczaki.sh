#!/usr/bin/env bash
# Single deploy command: rebuild both images, then stop the running plaszczaki
# containers and start them again. Building first means a failed build leaves
# the previous deployment serving traffic. Also installs/enables the periodic
# postprocess, nightly non-incremental full pass, RCN, review and alert timers.
#
#   bun run deploy        # or: ./deploy/plaszczaki.sh

set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
WEB_IMAGE=localhost/plaszczaki-web:0.1.0
SCRAPER_IMAGE=localhost/plaszczaki-scraper:0.1.0
DATA_DIR="$ROOT/data"
ENV_DIR=${PLASZCZAKI_ENV_DIR:-$HOME/.config/plaszczaki}
QUADLET_DIR=${PLASZCZAKI_QUADLET_DIR:-$HOME/.config/containers/systemd}
UNIT_DIR=${PLASZCZAKI_UNIT_DIR:-$HOME/.config/systemd/user}
WEB_UNIT=plaszczaki-web.service
SCRAPER_UNIT=plaszczaki-scraper.service
SCRAPER_TIMER=plaszczaki-scraper.timer
FULL_UNIT=plaszczaki-full.service
FULL_TIMER=plaszczaki-full.timer
POSTPROCESS_UNIT=plaszczaki-postprocess.service
POSTPROCESS_TIMER=plaszczaki-postprocess.timer
RCN_UNIT=plaszczaki-rcn.service
RCN_TIMER=plaszczaki-rcn.timer
REVIEW_TIMER=plaszczaki-review.timer
ALERTS_UNIT=plaszczaki-alerts.service
ALERTS_TIMER=plaszczaki-alerts.timer
WIBOR_TIMER=plaszczaki-wibor.timer

log() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarn:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

# Read a value from web/.env.local without exporting anything.
env_local_value() {
	local key=$1 file="$ROOT/web/.env.local"
	[ -f "$file" ] || return 0
	sed -n -E "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" "$file" |
		tail -n1 |
		sed -E "s/^\"(.*)\"$/\1/; s/^'(.*)'$/\1/"
}

# Quadlet passes EnvironmentFile= to `podman --env-file`, which keeps quote
# characters literally, unlike systemd's own EnvironmentFile parser. Strip one
# layer of matching surrounding quotes so a hand-edited `KEY="value"` does not
# reach the app as `"value"` (which breaks BETTER_AUTH_URL).
normalize_env_file() {
	local file=$1 line key value first last tmp changed=0
	[ -f "$file" ] || return 0
	tmp=$(mktemp)
	while IFS= read -r line || [ -n "$line" ]; do
		if [[ $line =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
			key=${BASH_REMATCH[1]}
			value=${BASH_REMATCH[2]}
			first=${value:0:1}
			last=${value: -1}
			if [ "${#value}" -ge 2 ]; then
				if { [ "$first" = '"' ] && [ "$last" = '"' ]; } ||
					{ [ "$first" = "'" ] && [ "$last" = "'" ]; }; then
					value=${value:1:${#value}-2}
					changed=1
				fi
			fi
			printf '%s=%s\n' "$key" "$value"
		else
			printf '%s\n' "$line"
		fi
	done <"$file" >"$tmp"
	if cmp -s "$tmp" "$file"; then
		rm -f "$tmp"
		return 0
	fi
	if [ "$changed" -eq 1 ]; then
		log "removing shell quoting from values in $file"
	fi
	# Rewrite in place so the file keeps its mode and owner.
	cat "$tmp" >"$file"
	rm -f "$tmp"
}

ensure_env() {
	mkdir -p "$ENV_DIR"
	chmod 700 "$ENV_DIR"

	if [ ! -f "$ENV_DIR/web.env" ]; then
		local secret url
		secret=$(env_local_value BETTER_AUTH_SECRET)
		url=$(env_local_value BETTER_AUTH_URL)
		[ -n "$secret" ] || die "BETTER_AUTH_SECRET missing in web/.env.local; cannot create $ENV_DIR/web.env"
		log "creating $ENV_DIR/web.env"
		(
			umask 077
			cat >"$ENV_DIR/web.env" <<EOF
# Runtime env for the plaszczaki-web Quadlet.
DATABASE_URL=/data/plaszczaki.db
BETTER_AUTH_URL=${url:-http://localhost:3000}
BETTER_AUTH_SECRET=$secret
# Alert email delivery (optional; in-app alerts still work when unset).
# SMTP_HOST=smtp.example.com
# SMTP_PORT=587
# SMTP_SECURE=false
# SMTP_USER=
# SMTP_PASSWORD=
# SMTP_FROM=plaszczaki <alerts@example.com>
# APP_URL=${url:-http://localhost:3000}
# BETTER_AUTH_ALLOW_PUBLIC_SIGNUP=false
# BETTER_AUTH_ADMIN_USER_IDS=
EOF
		)
	fi

	if [ ! -f "$ENV_DIR/scraper.env" ]; then
		log "creating $ENV_DIR/scraper.env"
		(
			umask 077
			cat >"$ENV_DIR/scraper.env" <<'EOF'
# Runtime config for the plaszczaki-scraper Quadlet.
DATABASE_URL=/data/plaszczaki.db
PLASZCZAKI_CACHE_DIR=/data/cache
# SCRAPER_USER_AGENT=
# OPENCODE_API_KEY=
# LLM_MODEL_CHAIN=hy4-flash-free,deepseek-v4.1-flash-free,beam-free
# LLM_ALLOW_RETENTION_FREE_MODELS=false
# LLM_ALLOW_PAID_FALLBACK=false
EOF
		)
	fi

	normalize_env_file "$ENV_DIR/web.env"
	normalize_env_file "$ENV_DIR/scraper.env"

	mkdir -p "$DATA_DIR/out" "$DATA_DIR/cache"
}

stop_services() {
	log "stopping $WEB_UNIT and $SCRAPER_UNIT"
	systemctl --user stop \
		"$WEB_UNIT" "$SCRAPER_UNIT" "$SCRAPER_TIMER" "$FULL_UNIT" "$FULL_TIMER" \
		"$POSTPROCESS_UNIT" "$POSTPROCESS_TIMER" \
		"$RCN_UNIT" "$RCN_TIMER" "$REVIEW_TIMER" \
		"$ALERTS_UNIT" "$ALERTS_TIMER" "$WIBOR_TIMER" \
		2>/dev/null || true
}

build() {
	local token
	token=$(env_local_value VITE_MAPBOX_TOKEN)
	[ -n "$token" ] || warn "VITE_MAPBOX_TOKEN is empty in web/.env.local; maps will not render"

	log "building $WEB_IMAGE"
	podman build \
		--build-arg "VITE_MAPBOX_TOKEN=$token" \
		-f "$ROOT/deploy/containers/web.Containerfile" \
		-t "$WEB_IMAGE" "$ROOT"

	log "building $SCRAPER_IMAGE"
	podman build \
		-f "$ROOT/deploy/containers/scraper.Containerfile" \
		-t "$SCRAPER_IMAGE" "$ROOT/scraper"
}

install_quadlets() {
	mkdir -p "$QUADLET_DIR" "$UNIT_DIR"
	local f
	# Quadlet reads *.container from containers/systemd; plain .timer units are
	# loaded from the normal systemd user unit directory, not from that folder.
	for f in "$ROOT"/deploy/quadlet/*.container; do
		[ -e "$f" ] || continue
		install -Dm644 "$f" "$QUADLET_DIR/$(basename "$f")"
	done
	for f in "$ROOT"/deploy/quadlet/*.timer; do
		[ -e "$f" ] || continue
		install -Dm644 "$f" "$UNIT_DIR/$(basename "$f")"
	done
	# Older deploys copied timers into the Quadlet directory, where systemd
	# never looked for them; drop those stale copies.
	rm -f "$QUADLET_DIR"/plaszczaki-*.timer
	log "reloading systemd user units"
	systemctl --user daemon-reload
}

start_services() {
	log "starting $WEB_UNIT"
	systemctl --user start "$WEB_UNIT"

	log "starting $SCRAPER_UNIT and enabling $SCRAPER_TIMER"
	systemctl --user start "$SCRAPER_UNIT"
	systemctl --user enable --now "$SCRAPER_TIMER"

	log "enabling $FULL_TIMER (nightly non-incremental full pass)"
	systemctl --user enable --now "$FULL_TIMER"

	log "enabling $POSTPROCESS_TIMER (bounded geocode + facts)"
	systemctl --user enable --now "$POSTPROCESS_TIMER"

	log "enabling $RCN_TIMER (daily official RCN sync)"
	systemctl --user enable --now "$RCN_TIMER"

	log "enabling $REVIEW_TIMER (monthly parked-source review)"
	systemctl --user enable --now "$REVIEW_TIMER"

	log "enabling $ALERTS_TIMER (alert rules and email delivery)"
	systemctl --user enable --now "$ALERTS_TIMER"

	log "enabling $WIBOR_TIMER (market history: GPW WIBOR, NBP rates)"
	systemctl --user enable --now "$WIBOR_TIMER"
}

print_status() {
	echo
	systemctl --user show "$WEB_UNIT" -p ActiveState -p SubState --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1mweb:\033[0m %s\n", $0}'
	systemctl --user show "$SCRAPER_UNIT" -p ActiveState -p SubState --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1mscraper:\033[0m %s (one-shot)\n", $0}'
	systemctl --user show "$SCRAPER_TIMER" -p ActiveState -p SubState -p NextElapseUSecRealtime --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1mscraper timer:\033[0m %s\n", $0}'
	systemctl --user show "$FULL_TIMER" -p ActiveState -p SubState -p NextElapseUSecRealtime --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1mfull-pass timer:\033[0m %s\n", $0}'
	systemctl --user show "$POSTPROCESS_TIMER" -p ActiveState -p SubState -p NextElapseUSecRealtime --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1mpostprocess timer:\033[0m %s\n", $0}'
	systemctl --user show "$RCN_TIMER" -p ActiveState -p SubState -p NextElapseUSecRealtime --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1mRCN timer:\033[0m %s\n", $0}'
	systemctl --user show "$ALERTS_TIMER" -p ActiveState -p SubState -p NextElapseUSecRealtime --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1malerts timer:\033[0m %s\n", $0}'
	systemctl --user show "$WIBOR_TIMER" -p ActiveState -p SubState -p NextElapseUSecRealtime --value 2>/dev/null |
		paste -sd' ' - |
		awk '{printf "\033[1mwibor timer:\033[0m %s\n", $0}'
	podman ps -a --filter name=plaszczaki --format '  {{.Names}}  {{.Status}}  {{.Ports}}' || true
	local code
	code=$(curl -fsS -o /dev/null -w '%{http_code}' http://localhost:3000/ 2>/dev/null || true)
	[ -n "$code" ] && [ "$code" != 000 ] && printf '\033[1mhttp:\033[0m http://localhost:3000 -> %s\n' "$code"
	echo
}

ensure_env
build
stop_services
install_quadlets
start_services
print_status
