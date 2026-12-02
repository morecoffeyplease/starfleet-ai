#!/usr/bin/env bash
set -euo pipefail
umask 077

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TOOL="$APP_DIR/agent-notify"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/config/state"
chmod 700 "$TMP/config/state"
cat >"$TMP/config/env" <<'EOF'
DISCORD_WEBHOOK_URL=https://discord.test/webhook
DISCORD_BOT_TOKEN=fake-token
DISCORD_USER_ID=600000000000000001
EOF
cat >"$TMP/config/cache.json" <<'EOF'
{"channel":"800000000000000001","guild":"700000000000000001","user":"600000000000000001","tags":{"open":"1","closed":"2","urgent":"3","normal":"4","fyi":"5"}}
EOF
: >"$TMP/open.log"
: >"$TMP/thread.log"
: >"$TMP/api.log"
: >"$TMP/away.log"
: >"$TMP/gh.log"
: >"$TMP/multipart.log"

cat >"$TMP/bin/curl" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
method=GET
url=""
payload=""
form_strings=()
forms=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    -X) method="$2"; shift 2 ;;
    --data) payload="$2"; shift 2 ;;
    --form-string) form_strings+=("$2"); shift 2 ;;
    --form) forms+=("$2"); shift 2 ;;
    -H|-w) shift 2 ;;
    -sS) shift ;;
    *) url="$1"; shift ;;
  esac
done
printf '%s\t%s\n' "$method" "$url" >>"$CURL_LOG"
if [ "${#form_strings[@]}" -gt 0 ]; then
  payload=""
  strings_json='[]'
  forms_json='[]'
  for form_string in "${form_strings[@]}"; do
    strings_json="$(jq --arg value "$form_string" '. + [$value]' <<<"$strings_json")"
    case "$form_string" in payload_json=*) payload="${form_string#payload_json=}" ;; esac
  done
  for form in "${forms[@]}"; do
    forms_json="$(jq --arg value "$form" '. + [$value]' <<<"$forms_json")"
  done
  jq -cn --arg method "$method" --arg url "$url" --argjson strings "$strings_json" \
    --argjson forms "$forms_json" \
    '{method: $method, url: $url, form_strings: $strings, forms: $forms}' >>"$MULTIPART_LOG"
  case "$method:$url" in
    POST:*thread_id=*)
      jq -c . <<<"$payload" >>"$THREAD_LOG"
      if [ -n "${MULTIPART_HTTP_STATUS:-}" ]; then
        error_body="${MULTIPART_HTTP_BODY:-}"
        [ -n "$error_body" ] || error_body='{"message":"upload rejected"}'
        printf '%s\n%s' "$error_body" "$MULTIPART_HTTP_STATUS"
      else
        printf '{}\n200'
      fi
      exit 0
      ;;
    POST:*wait=true*)
      jq -c . <<<"$payload" >>"$OPEN_LOG"
      count="$(wc -l <"$OPEN_LOG" | tr -d ' ')"
      if [ -n "${MULTIPART_HTTP_STATUS:-}" ]; then
        error_body="${MULTIPART_HTTP_BODY:-}"
        [ -n "$error_body" ] || error_body='{"message":"upload rejected"}'
        printf '%s\n%s' "$error_body" "$MULTIPART_HTTP_STATUS"
      else
        printf '{"channel_id":"900000000000000%03d"}\n200' "$count"
      fi
      exit 0
      ;;
    *) printf '{}\n200'; exit 0 ;;
  esac
fi
case "$method:$url" in
  POST:*thread_id=*) jq -c . <<<"$payload" >>"$THREAD_LOG"; printf '{}\n200' ;;
  POST:*wait=true*)
    jq -c . <<<"$payload" >>"$OPEN_LOG"
    count="$(wc -l <"$OPEN_LOG" | tr -d ' ')"
    printf '{"channel_id":"900000000000000%03d"}\n200' "$count"
    ;;
  GET:*'/messages?'*)
    if [ -n "${WAIT_REPLY:-}" ]; then
      jq -n --arg content "$WAIT_REPLY" '[{id:"800000000000000002",author:{bot:false,username:"Configured User"},webhook_id:null,content:$content}]'
    else
      printf '[]'
    fi
    printf '\n200'
    ;;
  GET:*'/users/@me'*) printf '{"username":"Agent Notify test"}\n200' ;;
  GET:*'/users/600000000000000001'*) printf '{"username":"Configured User"}\n200' ;;
  GET:https://discord.test/webhook) printf '{"name":"Agent Notify test","channel_id":"800000000000000001","guild_id":"700000000000000001"}\n200' ;;
  GET:*'/channels/'*) printf '{"available_tags":[{"name":"Open","id":"1"},{"name":"Closed","id":"2"},{"name":"Urgent","id":"3"},{"name":"Normal","id":"4"},{"name":"FYI","id":"5"}],"applied_tags":[]}\n200' ;;
  PATCH:*) printf '{}\n200' ;;
  *) printf '{}\n200' ;;
esac
EOF
cat >"$TMP/bin/away-mode" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"$AWAY_LOG"
case "${AWAY_RESULT:-ok}" in
  fail) exit 1 ;;
  invalid) printf '{"mode":"home","workspace":"Work","window":"Agent","workspace_id":"%s","surface_id":"%s"}\n' "$CMUX_WORKSPACE_ID" "$CMUX_SURFACE_ID" ;;
  mismatch)
    workspace_id="$(printf '%s' "$CMUX_WORKSPACE_ID" | tr '[:upper:]' '[:lower:]')"
    surface_id="$(printf '%s' "$CMUX_SURFACE_ID" | tr '[:upper:]' '[:lower:]')"
    workspace_id="${workspace_id%?}f"
    printf '{"mode":"back","workspace":"Work","window":"Agent","workspace_id":"%s","surface_id":"%s"}\n' "$workspace_id" "$surface_id"
    ;;
  *)
    workspace_id="$CMUX_WORKSPACE_ID"
    surface_id="$CMUX_SURFACE_ID"
    if [ "${LOWERCASE_IDS:-0}" = 1 ]; then
      workspace_id="$(printf '%s' "$workspace_id" | tr '[:upper:]' '[:lower:]')"
      surface_id="$(printf '%s' "$surface_id" | tr '[:upper:]' '[:lower:]')"
    fi
    printf '{"mode":"%s","workspace":"Starfleet Dev","window":"Codex - agent-notify","workspace_id":"%s","surface_id":"%s"}\n' "${PRESENCE_MODE:-back}" "$workspace_id" "$surface_id"
    ;;
esac
EOF
cat >"$TMP/bin/gh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"$GH_LOG"
printf '%s\n' 'Restricted project information'
EOF
chmod +x "$TMP/bin/curl" "$TMP/bin/away-mode" "$TMP/bin/gh"

export PATH="$TMP/bin:$PATH"
export AGENT_NOTIFY_HOME="$TMP/config"
export AGENT_NOTIFY_DISCORD_WATCH_BIN="$TMP/bin/not-installed"
export CURL_LOG="$TMP/api.log"
export OPEN_LOG="$TMP/open.log"
export THREAD_LOG="$TMP/thread.log"
export AWAY_LOG="$TMP/away.log"
export GH_LOG="$TMP/gh.log"
export MULTIPART_LOG="$TMP/multipart.log"
export AWAY_MODE_BIN="$TMP/bin/away-mode"
export LOWERCASE_IDS=1
export CMUX_WORKSPACE_ID=AB12CD34-EF56-4789-ABCD-0123456789AB
export CMUX_SURFACE_ID=DEADBEEF-1234-4ABC-9DEF-000000000123

fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }
assert_eq() { [ "$1" = "$2" ] || fail "expected [$2], got [$1]"; }
assert_contains() { [[ "$1" == *"$2"* ]] || fail "expected output to contain [$2]"; }
assert_not_contains() { [[ "$1" != *"$2"* ]] || fail "unexpected sensitive text [$2]"; }
line_count() { wc -l <"$1" | tr -d ' '; }
mode_bits() { python3 -c 'import os, stat, sys; print(format(stat.S_IMODE(os.stat(sys.argv[1]).st_mode), "o"))' "$1"; }
command -v grep >/dev/null 2>&1 || fail 'grep is required for portable log assertions'
ATTACHMENT_CASES=0
case_start() {
  ATTACHMENT_CASES=$((ATTACHMENT_CASES + 1))
  printf 'case %s: %s\n' "$ATTACHMENT_CASES" "$1"
}

guide_home="$TMP/uninitialized-home"
AGENT_NOTIFY_HOME="$TMP/missing-config" HOME="$guide_home" "$TOOL" guide --print >"$TMP/guide.out"
cmp "$APP_DIR/agent-notify-guide.md" "$TMP/guide.out" >/dev/null || fail 'guide output does not match the maintained guide'
[ ! -e "$guide_home" ] || fail 'guide created a home directory'
[ ! -e "$TMP/missing-config" ] || fail 'guide created a configuration directory'

doctor_output="$("$TOOL" doctor)"
assert_contains "$doctor_output" 'webhook: ok (Agent Notify test)'
assert_contains "$doctor_output" 'bot: ok (Agent Notify test)'
assert_contains "$doctor_output" 'tag open: ok'
assert_contains "$doctor_output" 'tag closed: ok'
assert_contains "$doctor_output" 'tag urgent: ok'
assert_contains "$doctor_output" 'tag normal: ok'
assert_contains "$doctor_output" 'tag fyi: ok'
assert_contains "$doctor_output" 'configured user: Configured User'
assert_not_contains "$doctor_output" 'fake-token'
assert_eq "$(mode_bits "$TMP/config/env")" 600
assert_eq "$(mode_bits "$TMP/config/cache.json")" 600

SECRET_TITLE='Confidential change approval?'
SECRET_ISSUE='Restricted project information'
SECRET_BODY='Review the confidential change and approve the requested update.'
LONG_BODY="$(printf '%2200s' '' | tr ' ' 'x')"

back_id="$("$TOOL" open --kind Agent --title "$SECRET_TITLE" --issue 842 --issue-title "$SECRET_ISSUE" --body "$LONG_BODY$SECRET_BODY" 2>"$TMP/back.err")"
assert_eq "$back_id" 900000000000000001
assert_eq "$(line_count "$OPEN_LOG")" 1
back_payload="$(sed -n '1p' "$OPEN_LOG")"
assert_not_contains "$back_payload" "$SECRET_TITLE"
assert_not_contains "$back_payload" "$SECRET_ISSUE"
assert_not_contains "$back_payload" "$SECRET_BODY"
assert_not_contains "$back_payload" "$(printf '%100s' '' | tr ' ' 'x')"
assert_not_contains "$back_payload" '#842'
assert_contains "$back_payload" 'Your attention is needed in CMUX.'
assert_contains "$back_payload" 'Please open that chat.'
assert_not_contains "$back_payload" 'full request'
assert_contains "$back_payload" 'Starfleet Dev'
assert_contains "$back_payload" 'Codex - agent-notify'
assert_contains "$(cat "$TMP/back.err")" "$SECRET_TITLE"
assert_contains "$(cat "$TMP/back.err")" "$SECRET_ISSUE"
assert_contains "$(cat "$TMP/back.err")" "$SECRET_BODY"
assert_contains "$(cat "$TMP/back.err")" 'paste the context below there'
assert_contains "$(cat "$TMP/back.err")" 'ab12cd34-ef56-4789-abcd-0123456789ab'
assert_contains "$(cat "$TMP/back.err")" 'deadbeef-1234-4abc-9def-000000000123'
assert_eq "$(jq -r '.body' "$TMP/config/state/$back_id.post.json")" "$LONG_BODY$SECRET_BODY"
assert_eq "$(line_count "$GH_LOG")" 0
assert_eq "$(mode_bits "$TMP/config/state")" 700
assert_eq "$(mode_bits "$TMP/config/state/$back_id.post.json")" 600
assert_eq "$(jq -r '.delivery' "$TMP/config/state/$back_id.post.json")" attention
assert_eq "$(jq -r '.location.workspace_id' "$TMP/config/state/$back_id.post.json")" 'ab12cd34-ef56-4789-abcd-0123456789ab'
assert_eq "$(jq -r '.location.surface_id' "$TMP/config/state/$back_id.post.json")" 'deadbeef-1234-4abc-9def-000000000123'

titleless_id="$("$TOOL" open --kind Agent --title "$SECRET_TITLE" --issue 842 --body "$SECRET_BODY" 2>"$TMP/titleless.err")"
assert_eq "$titleless_id" 900000000000000002
assert_eq "$(line_count "$GH_LOG")" 0
assert_not_contains "$(sed -n '2p' "$OPEN_LOG")" "$SECRET_ISSUE"

export WAIT_REPLY='Please continue in this CMUX conversation.'
wait_reply="$("$TOOL" wait "$back_id" --timeout 1)"
assert_contains "$wait_reply" '[discord:'
assert_contains "$wait_reply" "$WAIT_REPLY"
unset WAIT_REPLY

export PRESENCE_MODE=away
reply_err="$TMP/back-reply.err"
"$TOOL" reply "$back_id" --body 'The operator has returned.' 2>"$reply_err"
assert_eq "$(line_count "$THREAD_LOG")" 0
assert_contains "$(cat "$reply_err")" 'do not send this reply to Discord'
assert_contains "$(cat "$reply_err")" 'The operator has returned.'
"$TOOL" close "$back_id" --body 'Resolved in the owning CMUX chat.' 2>"$TMP/close.err"
assert_eq "$(line_count "$THREAD_LOG")" 0
[ ! -f "$TMP/config/state/$back_id.post.json" ] || fail 'closed attention metadata was not removed'

subject_repo="$TMP/subject-budget-fixture-repository"
subject_worktree="$TMP/trip-planner-1"
mkdir -p "$subject_repo"
git -C "$subject_repo" init -q
git -C "$subject_repo" config user.name 'Agent Notify Fixture'
git -C "$subject_repo" config user.email 'agent-notify-fixture@example.invalid'
git -C "$subject_repo" commit --allow-empty -q -m 'Subject budget fixture'
git -C "$subject_repo" worktree add --detach -q "$subject_worktree" HEAD
subject_where="$(basename "$subject_repo")/$(basename "$subject_worktree")"

away_id="$(cd "$subject_worktree" && "$TOOL" open --kind Agent --title "$SECRET_TITLE" --issue 842 --body "$SECRET_BODY" 2>"$TMP/away.err")"
assert_eq "$away_id" 900000000000000003
assert_eq "$(line_count "$OPEN_LOG")" 3
away_payload="$(sed -n '3p' "$OPEN_LOG")"
away_subject="$(jq -r .thread_name <<<"$away_payload")"
assert_eq "$away_subject" "trip-planner-1: $SECRET_TITLE"
assert_contains "$(jq -r .content <<<"$away_payload")" '<@600000000000000001>'
assert_contains "$away_payload" "$SECRET_ISSUE"
assert_contains "$away_payload" "$SECRET_BODY"
assert_contains "$away_payload" '#842'
assert_contains "$(jq -r .content <<<"$away_payload")" "$subject_where"
assert_eq "$(line_count "$GH_LOG")" 1

export PRESENCE_MODE=back
"$TOOL" reply "$away_id" --body 'Keep this in its original Discord thread.'
assert_eq "$(line_count "$THREAD_LOG")" 1
assert_contains "$(sed -n '1p' "$THREAD_LOG")" 'Keep this in its original Discord thread.'
assert_not_contains "$(sed -n '1p' "$THREAD_LOG")" '<@600000000000000001>'

away_calls_before="$(line_count "$AWAY_LOG")"
explicit_id="$("$TOOL" open --delivery discord --urgency fyi --kind Agent --title "$SECRET_TITLE" --body "$SECRET_BODY" 2>"$TMP/explicit.err")"
assert_eq "$explicit_id" 900000000000000004
assert_eq "$(line_count "$AWAY_LOG")" "$away_calls_before"
assert_contains "$(sed -n '4p' "$OPEN_LOG")" "$SECRET_BODY"
if ! sed -n '4p' "$OPEN_LOG" | jq -e '
  .flags == 0 and
  (.content | contains("<@600000000000000001>")) and
  .allowed_mentions.users == ["600000000000000001"] and
  .applied_tags == ["1", "5"]' >/dev/null; then
  fail 'expected an FYI thread to ping the configured user with its FYI tag'
fi

export AWAY_RESULT=fail
long_title="$(printf '%.0sX' {1..110})"
fallback_id="$(cd "$subject_worktree" && "$TOOL" open --kind Agent --title "$long_title" --body "$SECRET_BODY" 2>"$TMP/fallback.err")"
assert_eq "$fallback_id" 900000000000000005
assert_contains "$(cat "$TMP/fallback.err")" 'presence context unavailable'
assert_contains "$(sed -n '5p' "$OPEN_LOG")" "$SECRET_BODY"
fallback_subject="$(sed -n '5p' "$OPEN_LOG" | jq -r .thread_name)"
assert_eq "$fallback_subject" "trip-planner-1: ${long_title:0:81}..."
assert_eq "$(jq -r '.delivery' "$TMP/config/state/$fallback_id.post.json")" discord

export AWAY_RESULT=mismatch
mismatch_id="$("$TOOL" open --kind Agent --title "$SECRET_TITLE" --body "$SECRET_BODY" 2>"$TMP/mismatch.err")"
assert_eq "$mismatch_id" 900000000000000006
assert_contains "$(cat "$TMP/mismatch.err")" 'incomplete or mismatched CMUX context'
assert_contains "$(sed -n '6p' "$OPEN_LOG")" "$SECRET_BODY"

export AWAY_RESULT=ok
unset CMUX_SURFACE_ID
missing_identity_id="$("$TOOL" open --kind Agent --title "$SECRET_TITLE" --body "$SECRET_BODY" 2>"$TMP/missing-identity.err")"
assert_eq "$missing_identity_id" 900000000000000007
assert_contains "$(cat "$TMP/missing-identity.err")" 'CMUX workspace or surface identity is missing'
assert_contains "$(sed -n '7p' "$OPEN_LOG")" "$SECRET_BODY"

"$TOOL" reply 900000000000000999 --body 'Legacy threads remain full Discord conversations.'
assert_eq "$(line_count "$THREAD_LOG")" 2
assert_contains "$(sed -n '2p' "$THREAD_LOG")" 'Legacy threads remain full Discord conversations.'

# A managed thread remains deliverable without a legacy per-thread listener.
cat >"$TMP/bin/discord-watch" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"$MANAGED_LOG"
case "$1" in
  register) [ "${REGISTER_FAIL:-0}" = 0 ] ;;
  managed) [ "${MANAGED_ENABLED:-1}" = 1 ] ;;
  receive)
    if [ "${MANAGED_NO_REPLY:-0}" = 1 ]; then exit 3; fi
    printf '[discord:%s:800000000000000003] Configured User: managed reply\n' "$3"
    ;;
  close) exit 0 ;;
  *) exit 1 ;;
esac
EOF
chmod +x "$TMP/bin/discord-watch"
export AGENT_NOTIFY_DISCORD_WATCH_BIN="$TMP/bin/discord-watch"
export MANAGED_LOG="$TMP/managed.log"
: >"$MANAGED_LOG"
export CMUX_SURFACE_ID=DEADBEEF-1234-4ABC-9DEF-000000000123
managed_id="$("$TOOL" open --delivery discord --kind Agent --title 'Managed delivery' --body 'Canary' 2>"$TMP/managed-open.err")"
assert_contains "$(cat "$MANAGED_LOG")" "register $managed_id"
"$TOOL" listen "$managed_id" 2>"$TMP/managed-listen.err"
assert_contains "$(cat "$TMP/managed-listen.err")" 'no listener tab is needed'
"$TOOL" watch "$managed_id" 2>"$TMP/managed-watch.err"
assert_contains "$(cat "$TMP/managed-watch.err")" 'per-thread watch is unnecessary'
api_before="$(line_count "$CURL_LOG")"
assert_contains "$("$TOOL" wait "$managed_id" --timeout 0)" 'managed reply'
assert_eq "$(line_count "$CURL_LOG")" "$api_before"
export MANAGED_NO_REPLY=1
if "$TOOL" wait "$managed_id" --timeout 0; then fail 'empty managed inbox returned success'; else assert_eq "$?" 3; fi
unset MANAGED_NO_REPLY
"$TOOL" close "$managed_id" <<'EOF'
Pilot resolved through stdin.
EOF
assert_contains "$(cat "$MANAGED_LOG")" "close $managed_id"
assert_contains "$(tail -1 "$THREAD_LOG")" 'Pilot resolved through stdin.'
export MANAGED_ENABLED=0
"$TOOL" close 900000000000000999 <<'EOF'
Resolved legacy conversation.
EOF
if grep -Fqx 'close 900000000000000999' "$MANAGED_LOG"; then fail 'unmanaged thread attempted local ownership cleanup'; fi
unset MANAGED_ENABLED
export REGISTER_FAIL=1
failed_registration_id="$("$TOOL" open --delivery discord --kind Agent --title 'Registration failed' --body 'Keep ask visible' 2>"$TMP/managed-registration.err")"
assert_contains "$(cat "$TMP/managed-registration.err")" 'registration failed'
[ -n "$failed_registration_id" ] || fail 'registration failure hid the created thread id'

unset REGISTER_FAIL
export CMUX_AGENT_LAUNCH_KIND=opencode
export OPENCODE_SESSION_ID=ses_AgentNotifyFixture42
export CODEX_THREAD_ID=stale-codex-thread-id
export AGENT_NOTIFY_KIND=Codex
opencode_id="$("$TOOL" open --delivery discord --title 'OpenCode managed owner' --body 'Fixture only' 2>"$TMP/opencode-open.err")"
assert_eq "$opencode_id" 900000000000000010
assert_contains "$(sed -n '10p' "$OPEN_LOG" | jq -r .content)" '-# OpenCode |'
assert_contains "$(cat "$MANAGED_LOG")" "register $opencode_id --session $OPENCODE_SESSION_ID"
"$TOOL" watch "$opencode_id" 2>"$TMP/opencode-watch.err"
assert_contains "$(cat "$MANAGED_LOG")" "managed $opencode_id --session $OPENCODE_SESSION_ID"
assert_not_contains "$(cat "$TMP/opencode-watch.err")" 'Codex'
export MANAGED_ENABLED=0
if "$TOOL" listen "$opencode_id" 2>"$TMP/opencode-listen.err"; then fail 'OpenCode listen used a Codex queue'; else assert_eq "$?" 4; fi
assert_contains "$(cat "$TMP/opencode-listen.err")" 'only available to an exact Codex session'
if "$TOOL" watch "$opencode_id" --queue "$CODEX_THREAD_ID" 2>"$TMP/opencode-queue.err"; then
  fail 'OpenCode watch accepted an inherited Codex queue'
else
  assert_eq "$?" 1
fi
assert_contains "$(cat "$TMP/opencode-queue.err")" 'cannot use an OpenCode session'
export MANAGED_ENABLED=1
unset AGENT_NOTIFY_KIND

unset CMUX_SURFACE_ID
unscoped_opencode_id="$("$TOOL" open --delivery discord --title 'OpenCode unscoped' --body 'Fixture only' 2>"$TMP/opencode-unscoped.err")"
assert_eq "$unscoped_opencode_id" 900000000000000011
assert_contains "$(cat "$TMP/opencode-unscoped.err")" 'OpenCode managed-thread registration requires an exact ses_ identity and CMUX workspace/surface scope'
if grep -Eq "^register $unscoped_opencode_id([[:space:]]|$)" "$MANAGED_LOG"; then fail 'unscoped OpenCode owner attempted managed registration'; fi

# A plain reply can quote raw mention syntax without notifying the user.
"$TOOL" reply "$away_id" --body 'Quoted reference: <@600000000000000001>'
if ! tail -1 "$THREAD_LOG" | jq -e '
  .content == "Quoted reference: <@600000000000000001>" and
  .allowed_mentions == {parse: []}' >/dev/null; then
  fail 'plain replies must suppress quoted mentions'
fi
"$TOOL" reply "$away_id" --ping --body 'Please confirm.'
if ! tail -1 "$THREAD_LOG" | jq -e '
  .content == "<@600000000000000001> Please confirm." and
  .allowed_mentions == {users: ["600000000000000001"]}' >/dev/null; then
  fail 'pinged replies must allow only the configured user'
fi

case_start 'reply attachment sends the original payload and files[0]'
attachment_file="$TMP/reply document.pdf"
printf '%s' 'synthetic PDF bytes' >"$attachment_file"
"$TOOL" reply 900000000000000999 --body 'Same reply payload.' --agent 'Attachment Test'
plain_reply_payload="$(tail -1 "$THREAD_LOG")"
"$TOOL" reply 900000000000000999 --body 'Same reply payload.' --agent 'Attachment Test' --attach "$attachment_file"
multipart_record="$(tail -1 "$MULTIPART_LOG")"
assert_eq "$(jq '.forms | length' <<<"$multipart_record")" 1
assert_eq "$(jq -r '.forms[0]' <<<"$multipart_record")" "files[0]=@\"$attachment_file\";filename=\"reply document.pdf\""
multipart_payload="$(jq -r '.form_strings[] | select(startswith("payload_json=")) | .[13:]' <<<"$multipart_record")"
assert_eq "$(jq -c . <<<"$multipart_payload")" "$plain_reply_payload"
assert_eq "$(tail -1 "$THREAD_LOG")" "$plain_reply_payload"

case_start 'two reply attachments use files[0] and files[1] in order'
second_file="$TMP/second.txt"
printf '%s' 'second' >"$second_file"
"$TOOL" reply 900000000000000999 --body 'Two files.' --attach "$attachment_file" --attach "$second_file"
multipart_record="$(tail -1 "$MULTIPART_LOG")"
assert_eq "$(jq '.forms | length' <<<"$multipart_record")" 2
assert_eq "$(jq -r '.forms[0]' <<<"$multipart_record")" "files[0]=@\"$attachment_file\";filename=\"reply document.pdf\""
assert_eq "$(jq -r '.forms[1]' <<<"$multipart_record")" "files[1]=@\"$second_file\";filename=\"second.txt\""

case_start 'open includes an attachment with the first Discord post'
open_file="$TMP/roadmap.pdf"
printf '%s' 'synthetic roadmap' >"$open_file"
open_count_before="$(line_count "$OPEN_LOG")"
open_id="$("$TOOL" open --delivery discord --urgency fyi --title 'Roadmap update' --body 'Review the attached roadmap.' --attach "$open_file" 2>"$TMP/open-attach.err")"
assert_eq "$open_id" "$(printf '900000000000000%03d' "$((open_count_before + 1))")"
multipart_record="$(tail -1 "$MULTIPART_LOG")"
assert_contains "$(jq -r '.url' <<<"$multipart_record")" 'wait=true'
assert_eq "$(jq -r '.forms[0]' <<<"$multipart_record")" "files[0]=@\"$open_file\";filename=\"roadmap.pdf\""
open_payload="$(jq -r '.form_strings[] | select(startswith("payload_json=")) | .[13:]' <<<"$multipart_record")"
assert_eq "$(jq -c . <<<"$open_payload")" "$(tail -1 "$OPEN_LOG")"
assert_contains "$(jq -r '.content' <<<"$open_payload")" 'Review the attached roadmap.'

case_start 'reply without attachments remains a JSON request'
multipart_before="$(line_count "$MULTIPART_LOG")"
curl_before="$(line_count "$CURL_LOG")"
"$TOOL" reply 900000000000000999 --body 'Plain JSON reply.' --agent 'Attachment Test'
assert_eq "$(line_count "$MULTIPART_LOG")" "$multipart_before"
assert_eq "$(line_count "$CURL_LOG")" "$((curl_before + 1))"
if ! tail -1 "$THREAD_LOG" | jq -e '
  .content == "Plain JSON reply." and
  .username == "Attachment Test" and
  .allowed_mentions == {parse: []}' >/dev/null; then
  fail 'reply without attachments changed its JSON payload'
fi

case_start 'missing attachment fails before open network calls'
missing_file="$TMP/missing attachment.pdf"
gh_before="$(line_count "$GH_LOG")"
curl_before="$(line_count "$CURL_LOG")"
if output="$("$TOOL" open --delivery discord --urgency fyi --title 'Missing file' --issue 842 --attach "$missing_file" --body 'Check this.' 2>&1)"; then
  fail 'missing attachment was accepted'
else
  assert_eq "$?" 1
fi
assert_contains "$output" "$missing_file"
assert_contains "$output" 'does not exist'
assert_eq "$(line_count "$GH_LOG")" "$gh_before"
assert_eq "$(line_count "$CURL_LOG")" "$curl_before"

case_start 'directory attachment is refused without sending'
attachment_directory="$TMP/attachment directory"
mkdir -p "$attachment_directory"
curl_before="$(line_count "$CURL_LOG")"
if output="$("$TOOL" reply 900000000000000999 --body 'No directory.' --attach "$attachment_directory" 2>&1)"; then
  fail 'directory attachment was accepted'
else
  assert_eq "$?" 1
fi
assert_contains "$output" "$attachment_directory"
assert_contains "$output" 'not a regular file'
assert_eq "$(line_count "$CURL_LOG")" "$curl_before"

case_start 'a file over the per-file limit is refused without sending'
large_file="$TMP/over-per-file-limit.bin"
dd if=/dev/zero of="$large_file" bs=1048576 count=10 2>/dev/null
printf x >>"$large_file"
curl_before="$(line_count "$CURL_LOG")"
if output="$("$TOOL" reply 900000000000000999 --body 'Too large.' --attach "$large_file" 2>&1)"; then
  fail 'over-limit file was accepted'
else
  assert_eq "$?" 1
fi
assert_contains "$output" "$large_file"
assert_contains "$output" 'per-file limit of 10485760 bytes'
assert_eq "$(line_count "$CURL_LOG")" "$curl_before"

case_start 'attachments over the combined limit are refused without sending'
total_files=("$TMP/total-one.bin" "$TMP/total-two.bin" "$TMP/total-three.bin")
for file in "${total_files[@]}"; do dd if=/dev/zero of="$file" bs=1048576 count=9 2>/dev/null; done
curl_before="$(line_count "$CURL_LOG")"
if output="$("$TOOL" reply 900000000000000999 --body 'Too much total data.' \
  --attach "${total_files[0]}" --attach "${total_files[1]}" --attach "${total_files[2]}" 2>&1)"; then
  fail 'attachments over the combined limit were accepted'
else
  assert_eq "$?" 1
fi
assert_contains "$output" "${total_files[2]}"
assert_contains "$output" 'total limit of 26214400 bytes'
assert_eq "$(line_count "$CURL_LOG")" "$curl_before"

case_start 'AGENT_NOTIFY_MAX_ATTACH_BYTES changes the per-file limit'
small_file="$TMP/custom-limit.txt"
printf '12345' >"$small_file"
curl_before="$(line_count "$CURL_LOG")"
if output="$(AGENT_NOTIFY_MAX_ATTACH_BYTES=4 "$TOOL" reply 900000000000000999 \
  --body 'Custom limit.' --attach "$small_file" 2>&1)"; then
  fail 'custom per-file limit was ignored'
else
  assert_eq "$?" 1
fi
assert_contains "$output" 'per-file limit of 4 bytes'
AGENT_NOTIFY_MAX_ATTACH_BYTES=5 "$TOOL" reply 900000000000000999 --body 'Custom limit.' --attach "$small_file"
assert_eq "$(line_count "$CURL_LOG")" "$((curl_before + 1))"

case_start 'more than ten attachments are refused without sending'
many_files=()
for index in {1..11}; do
  file="$TMP/attachment-$index.txt"
  : >"$file"
  many_files+=(--attach "$file")
done
curl_before="$(line_count "$CURL_LOG")"
if output="$("$TOOL" reply 900000000000000999 --body 'Too many files.' "${many_files[@]}" 2>&1)"; then
  fail 'more than ten attachments were accepted'
else
  assert_eq "$?" 1
fi
assert_contains "$output" 'attachment-11.txt'
assert_contains "$output" 'limit of 10 files'
assert_eq "$(line_count "$CURL_LOG")" "$curl_before"

case_start 'special filename characters add only the intended file field'
special_name='report, draft; "review".pdf'
special_file="$TMP/$special_name"
printf '%s' 'synthetic report' >"$special_file"
(cd "$TMP" && "$TOOL" reply 900000000000000999 --body 'Special name.' --attach "$special_name")
multipart_record="$(tail -1 "$MULTIPART_LOG")"
assert_eq "$(jq '.forms | length' <<<"$multipart_record")" 1
assert_eq "$(jq -r '.forms[0]' <<<"$multipart_record")" 'files[0]=@"report, draft; \"review\".pdf";filename="report, draft; \"review\".pdf"'
assert_eq "$(jq '.form_strings | length' <<<"$multipart_record")" 1
assert_contains "$(jq -r '.form_strings[0]' <<<"$multipart_record")" 'payload_json='

case_start 'paths beginning with at-sign and less-than remain file paths'
at_file="$TMP/@leading.txt"
less_file="$TMP/<leading.txt"
printf '%s' 'at file' >"$at_file"
printf '%s' 'less file' >"$less_file"
(cd "$TMP" && "$TOOL" reply 900000000000000999 --body 'Leading characters.' \
  --attach '@leading.txt' --attach '<leading.txt')
multipart_record="$(tail -1 "$MULTIPART_LOG")"
assert_eq "$(jq '.forms | length' <<<"$multipart_record")" 2
assert_eq "$(jq -r '.forms[0]' <<<"$multipart_record")" 'files[0]=@"@leading.txt";filename="@leading.txt"'
assert_eq "$(jq -r '.forms[1]' <<<"$multipart_record")" 'files[1]=@"<leading.txt";filename="<leading.txt"'

case_start 'attention replies print absolute attachment paths and send nothing'
unset PRESENCE_MODE
export AWAY_RESULT=ok
export CMUX_WORKSPACE_ID=AB12CD34-EF56-4789-ABCD-0123456789AB
export CMUX_SURFACE_ID=DEADBEEF-1234-4ABC-9DEF-000000000123
attention_id="$("$TOOL" open --kind Agent --title 'Local attachment route' --body 'Stay in the owning chat.' 2>"$TMP/local-open.err")"
curl_before="$(line_count "$CURL_LOG")"
multipart_before="$(line_count "$MULTIPART_LOG")"
attention_err="$TMP/local-reply.err"
"$TOOL" reply "$attention_id" --body 'Share this in the local chat.' --attach "$attachment_file" 2>"$attention_err"
assert_contains "$(cat "$attention_err")" "$(cd "$(dirname "$attachment_file")" && pwd)/$(basename "$attachment_file")"
assert_contains "$(cat "$attention_err")" 'Share this in the local chat.'
assert_eq "$(line_count "$CURL_LOG")" "$curl_before"
assert_eq "$(line_count "$MULTIPART_LOG")" "$multipart_before"

case_start 'open attention route prints paths and sends no file part'
open_multipart_before="$(line_count "$MULTIPART_LOG")"
attention_open_id="$("$TOOL" open --kind Agent --title 'Local attachment open' --body 'Continue in this chat.' \
  --attach "$open_file" 2>"$TMP/local-open-attach.err")"
assert_contains "$(cat "$TMP/local-open-attach.err")" "$open_file"
assert_eq "$(line_count "$MULTIPART_LOG")" "$open_multipart_before"
attention_open_payload="$(tail -1 "$OPEN_LOG")"
assert_contains "$(jq -r '.content' <<<"$attention_open_payload")" 'Your attention is needed in CMUX.'
assert_not_contains "$attention_open_payload" 'roadmap.pdf'
[ -f "$TMP/config/state/$attention_open_id.post.json" ] || fail 'attention open metadata was not saved'

case_start 'failed multipart upload output never exposes webhook or token'
export MULTIPART_HTTP_STATUS=400
export MULTIPART_HTTP_BODY='{"message":"upload failed for https://discord.test/webhook and fake-token"}'
if output="$("$TOOL" reply 900000000000000999 --body 'Upload fails.' --attach "$attachment_file" 2>&1)"; then
  fail 'failed multipart upload returned success'
else
  upload_status="$?"
  assert_eq "$upload_status" 1
fi
assert_contains "$output" 'Discord returned HTTP 400:'
assert_not_contains "$output" 'https://discord.test/webhook'
assert_not_contains "$output" 'fake-token'
unset MULTIPART_HTTP_STATUS MULTIPART_HTTP_BODY

printf 'agent-notify routing tests passed (%s named attachment cases)\n' "$ATTACHMENT_CASES"
