#!/usr/bin/env bash
# Make an environment's Kubernetes Secrets from the env files kept on this
# machine, so nothing secret is committed.
#
#   deploy/k3s/secrets.sh prod|staging|dev
#   deploy/k3s/secrets.sh dev N        and dev slot N's own, below
#
#   source dir           namespace        secrets
#   ~/cylist-prod        cylist-prod      cylist-app, cylist-postgres, cylist-fcm
#   ~/cylist-staging     cylist-staging   cylist-app, cylist-postgres
#   ~/cylist-dev-shared  cylist-dev       cylist-app, cylist-postgres
#
# The keys that switch voice on have a file and a Secret of their own, in the
# same directory: voice-slot-N.env makes cylist-slot-N-voice for a dev slot,
# and voice.env makes cylist-voice for production and for staging. No file, no
# voice: the Secret is deleted if there was one. The keys are refused in
# an app.env, of any environment: all five slots share dev's, and an agent at
# Voqalize has one brain, so slots sharing it would answer each other's calls;
# and the worker is only deployed where the voice Secret is.
#
# The directories can be moved with CYLIST_PROD_DIR, CYLIST_STAGING_DIR and
# CYLIST_DEV_DIR. Re-running replaces the Secrets with what the files hold
# now; running pods pick changes up on their next restart.
#
# Two values are changed on the way in:
#   - CYLIST_DATABASE_URL's host becomes the data release's Postgres service,
#     whatever host the file names.
#   - CYLIST_FCM_SERVICE_ACCOUNT_FILE is dropped: the chart mounts cylist-fcm
#     and sets the path itself.
set -euo pipefail

# The chart's dataRelease, and so its Postgres service, in every namespace.
POSTGRES_HOST="cylist-data-postgres:5432"

case "${1:-}" in
  prod) dir="${CYLIST_PROD_DIR:-$HOME/cylist-prod}" ns=cylist-prod ;;
  staging) dir="${CYLIST_STAGING_DIR:-$HOME/cylist-staging}" ns=cylist-staging ;;
  dev) dir="${CYLIST_DEV_DIR:-$HOME/cylist-dev-shared}" ns=cylist-dev ;;
  *)
    echo "usage: ${0##*/} prod|staging|dev [slot 1-5]" >&2
    exit 2
    ;;
esac
slot="${2:-}"
if [[ -n "$slot" && ( "$ns" != cylist-dev || ! "$slot" =~ ^[1-5]$ ) ]]; then
  echo "usage: ${0##*/} prod|staging|dev [slot 1-5]" >&2
  exit 2
fi

for f in app.env postgres.env; do
  [[ -f "$dir/$f" ]] || { echo "missing $dir/$f" >&2; exit 1; }
done
grep -q '^CYLIST_DATABASE_URL=.' "$dir/app.env" ||
  { echo "no CYLIST_DATABASE_URL in $dir/app.env" >&2; exit 1; }

VOICE_REQUIRED=(CYLIST_VOQALIZE_API_KEY CYLIST_VOQALIZE_AGENT_ID CYLIST_VOQALIZE_CORTEX_URL CYLIST_GEMINI_API_KEY)
VOICE_OPTIONAL=(CYLIST_VOICE_MODEL CYLIST_VOICE_BACKUP_MODEL CYLIST_VOICE_MEETING_MODEL)
voice_names="$(IFS='|'; echo "${VOICE_REQUIRED[*]}|${VOICE_OPTIONAL[*]}")"
if grep -qE "^($voice_names)=" "$dir/app.env"; then
  echo "$dir/app.env has voice keys; a dev slot's belong in voice-slot-N.env, production's and staging's in voice.env" >&2
  exit 1
fi

# Checked here, before anything is applied, and by name only: a value never
# reaches the output. A file with some of the keys would deploy a worker that
# cannot start; one with a setting that is not voice's could quietly move the
# environment to another database. Quotes would arrive as part of the value, and the
# worker be turned away for a key that looks right to whoever reads the file.
voice_env="" voice_secret=""
if [[ -n "$slot" ]]; then
  voice_env="$dir/voice-slot-$slot.env" voice_secret="cylist-slot-$slot-voice"
elif [[ "$ns" != cylist-dev ]]; then
  voice_env="$dir/voice.env" voice_secret=cylist-voice
fi
if [[ -n "$voice_env" && -f "$voice_env" ]]; then
  for name in "${VOICE_REQUIRED[@]}"; do
    grep -qE "^$name=[^[:space:]]" "$voice_env" || { echo "no $name in $voice_env" >&2; exit 1; }
  done
  for name in "${VOICE_REQUIRED[@]}" "${VOICE_OPTIONAL[@]}"; do
    if grep -qE "^$name=.*[\"']" "$voice_env"; then
      echo "$name in $voice_env has quotes; write the value without them" >&2
      exit 1
    fi
  done
  if ! grep -qE '^CYLIST_VOQALIZE_CORTEX_URL=wss?://[^[:space:]/]' "$voice_env"; then
    echo "CYLIST_VOQALIZE_CORTEX_URL in $voice_env is not a ws:// or wss:// address" >&2
    exit 1
  fi
  if grep -qvE "^(($voice_names)=.*|[[:space:]]*(#.*)?)$" "$voice_env"; then
    echo "$voice_env has a line that is not one of the voice settings" >&2
    exit 1
  fi
fi

# Applied rather than created, so a re-run updates. The values only ever pass
# through pipes and process substitution, never a file or an argument list.
apply() { kubectl -n "$ns" apply -f - > /dev/null; echo "   $ns/$1"; }

# Everything after the last `@` up to the next `/` is host[:port]; a password
# may hold `@` but the host never does.
app_env() {
  grep -v '^CYLIST_FCM_SERVICE_ACCOUNT_FILE=' "$dir/app.env" |
    sed -E "s#^(CYLIST_DATABASE_URL=.*@)[^@/]*/#\1$POSTGRES_HOST/#" |
    if [[ "$ns" == cylist-dev ]]; then dev_jev_key; else cat; fi
}

# Dev asks jev with production's key rather than one of its own: jev is a paid
# API, not per-environment state, and a key that exists once is rotated once.
# Dev keeps its own if production has none.
dev_jev_key() {
  local prod="${CYLIST_PROD_DIR:-$HOME/cylist-prod}/app.env" line='^(CYLIST_)?JEV_API_KEY=.'
  if grep -qE "$line" "$prod" 2> /dev/null; then
    grep -vE '^(CYLIST_)?JEV_API_KEY=' || true
    grep -m1 -E "$line" "$prod"
  else
    cat
  fi
}

echo "Secrets for $ns from $dir:"
kubectl -n "$ns" create secret generic cylist-app \
  --from-env-file=<(app_env) --dry-run=client -o yaml | apply cylist-app
kubectl -n "$ns" create secret generic cylist-postgres \
  --from-env-file="$dir/postgres.env" --dry-run=client -o yaml | apply cylist-postgres

if [[ "$ns" == cylist-prod ]]; then
  [[ -f "$dir/fcm-service-account.json" ]] ||
    { echo "missing $dir/fcm-service-account.json" >&2; exit 1; }
  kubectl -n "$ns" create secret generic cylist-fcm \
    --from-file=fcm-service-account.json="$dir/fcm-service-account.json" \
    --dry-run=client -o yaml | apply cylist-fcm
fi

if [[ -n "$voice_secret" ]]; then
  if [[ -f "$voice_env" ]]; then
    kubectl -n "$ns" create secret generic "$voice_secret" \
      --from-env-file="$voice_env" --dry-run=client -o yaml | apply "$voice_secret"
  else
    kubectl -n "$ns" delete secret "$voice_secret" --ignore-not-found > /dev/null
  fi
fi
