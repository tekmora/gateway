# cordana-litellmctl

`cordana-litellmctl` is the narrow, read-only management client behind the
`cordana-litellm-inspect` Agent Skill. It inspects an administrator-configured
trusted LiteLLM control plane without giving an agent arbitrary HTTP, an origin
override, or a write route.

The route contract is pinned to LiteLLM `v1.98.0` at commit
`d8f71d7bdbd7c9873d98293f83d64c6db72847e6`. Re-audit the route and response
contracts before changing that pin.

## Security boundary

- No origin is compiled into the binary and there is no default or fallback
  origin. Omitting the origin configuration fails closed before credential
  loading or network I/O.
- The production origin must be an explicit `https://host[:port]` URL with no
  userinfo, path, query, or fragment (for example,
  `https://litellm.example.com` or `https://litellm.example.com:8443`). There
  is no origin flag, raw-path argument, or `CORDANA_LITELLM_ORIGIN` URL
  environment variable.
- Only `GET` routes in the table below exist. Unknown verbs, targets, and query
  options fail before configuration loading or network I/O.
- TLS 1.2 or newer with certificate verification is required. Environment
  proxies and redirects are disabled.
- Connection, header, total-time, origin-size, credential-size, and
  response-size bounds are enforced.
- Origins are read from an owner-only, non-symlink regular file; credentials
  are read from an inherited file descriptor or an owner-only, non-symlink
  regular file. Neither value is accepted in `argv` or an environment value.
- Responses must be JSON. Secret-shaped fields and every occurrence of the
  active bearer token are redacted before stdout. HTTP error bodies are never
  returned, and invalid origin values are never echoed in errors.

The matching GitOps identity is a dedicated `proxy_admin_viewer` user with
`no-default-models`, bound to a pre-sealed key whose `allowed_routes` exactly
match this table. Never give this tool the proxy master key.

## Origin and credential setup

By default, an administrator provisions two owner-only (`0600`) regular files
under `$XDG_CONFIG_HOME/cordana/litellm` (falling back to
`~/.config/cordana/litellm`):

- `$XDG_CONFIG_HOME/cordana/litellm/origin` — single-line trusted HTTPS origin,
  such as `https://litellm.example.com`.
- `$XDG_CONFIG_HOME/cordana/litellm/read-token` — scoped read-only bearer
  credential.

Example workstation setup using an RFC 2606 reserved domain:

```sh
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/cordana/litellm"
install -d -m 0700 "$config_dir"
printf '%s\n' 'https://litellm.example.com' >"$config_dir/origin"
chmod 0600 "$config_dir/origin"
# Provision "$config_dir/read-token" through your secret workflow with mode 0600.
```

A trusted launcher can instead pair explicit origin and secret sources:

- `CORDANA_LITELLM_ORIGIN_FILE` — path to a non-symlink, owner-only (`0600` or
  `0400`) regular file containing the trusted HTTPS origin.
- Exactly one of:
  - `CORDANA_LITELLM_TOKEN_FILE` — path to a non-symlink, owner-only regular
    file.
  - `CORDANA_LITELLM_TOKEN_FD` — inherited descriptor number `3` through `1024`.

Launcher variables must be paired (`CORDANA_LITELLM_ORIGIN_FILE` together with
`CORDANA_LITELLM_TOKEN_FILE` or `CORDANA_LITELLM_TOKEN_FD`). Mixing a launcher
variable on one side with an `$XDG_CONFIG_HOME` default on the other is
refused so an untrusted caller cannot redirect the default credential to an
alternate origin file or redirect an inherited launcher credential via
`XDG_CONFIG_HOME`. If an explicit launcher path fails, `cordana-litellmctl`
never falls back to `$XDG_CONFIG_HOME`. The launcher, not an agent prompt, owns
these variables.

## Usage

From the repository root (after provisioning `origin` and `read-token`):

```sh
go -C tools/cordana-litellmctl run . inspect models
go -C tools/cordana-litellmctl run . inspect auto-router-benchmarks \
  --start-date 2026-08-01 --end-date 2026-09-01
go -C tools/cordana-litellmctl run . inspect health-latest
go -C tools/cordana-litellmctl run . inspect health-history --limit 50
go -C tools/cordana-litellmctl run . inspect usage-organizations \
  --start-date 2026-07-01 --end-date 2026-07-21
```

For repeated use, build into an ignored or external binary directory:

```sh
go -C tools/cordana-litellmctl build \
  -o "${XDG_BIN_HOME:-$HOME/.local/bin}/cordana-litellmctl" .
```

| Target | Fixed v1.98 route | Options |
|---|---|---|
| `auto-router-benchmarks` | `/auto_router/benchmarks` | date range |
| `models` | `/model/info` | none |
| `users` | `/user/list` | `--page`, `--page-size` (max 100) |
| `keys` | `/key/list` | `--page`, `--page-size` (max 100) |
| `organizations` | `/organization/list` | none |
| `route-inventory` | `/routes` | none; upstream deliberately classifies this route as public |
| `health-license` | `/health/license` | none; key material is not returned |
| `health-backlog` | `/health/backlog` | none; per-worker in-flight count |
| `health-shared-status` | `/health/shared-status` | none; read-only coordination/cache status |
| `health-history` | `/health/history` | `--limit` (max 100), `--offset` (max 1,000,000) |
| `health-latest` | `/health/latest` | none; fails closed if all-model output exceeds 1 MiB |
| `usage-organizations` | `/organization/daily/activity` | date range, page, page size |
| `usage-tags` | `/tag/daily/activity` | date range, page, page size |
| `usage-tag-spend` | `/global/spend/tags` | date range |

Date ranges use paired `--start-date` and `--end-date` values in exact
`YYYY-MM-DD` form.

This route contract deliberately omits four management targets. LiteLLM
v1.98 checks key routes without an HTTP method and treats every allowed root as
also allowing descendants. `/team/list` therefore collides with mutating
`PATCH /team/{team_id}` at the concrete request path; `/user/daily/activity`
also admits `/user/daily/activity/aggregated`; `/team/daily/activity` admits
`/team/daily/activity/aggregated` in v1.99.1; and `/global/activity` admits
four descendants, including `/global/activity/exceptions/deployment`, whose
response exposes backend `api_base` values. Reintroduce any of these only
behind a separately tested exact method-and-path enforcement boundary.

`/auto_router/benchmarks` is admitted because its complete pinned route closure
is one GET handler and the handler explicitly accepts `proxy_admin_viewer`.
The nearby `/auto_router/shadow_eval` read API remains excluded: granting that
root would also admit the mutating `/start` and `/{job_id}/stop` descendants
through LiteLLM's method-blind route matcher. Shadow jobs stay available to an
authorized human through LiteLLM's native dashboard.

The allowlist deliberately excludes `/health/services`, whose GET handler sends
test callback, webhook, Slack, and email events, and `/cache/ping`, whose GET
handler writes a test cache entry. `/cache/redis/info` is also excluded from
routine agent access because it returns raw, unbounded Redis client and topology
details even though its implementation uses read commands. This route contract
also excludes MCP and agent inventory: v1.98 route-prefix authorization admits
descendants of `/v1/mcp/server`, while `/v1/agents` belongs to LiteLLM's agent
surface. They require separate least-privilege contracts before admission.

## Validation

```sh
cd tools/cordana-litellmctl
go test ./...
go vet ./...
output="${TMPDIR:-/tmp}/cordana-litellmctl-validation"
go build -o "$output" .
rm "$output"
```

The tests cover the static verb/path boundary, safe default omission, explicit
HTTPS origin configuration and pairing, malformed and non-TLS origin rejection,
TLS 1.2+ certificate verification, redirect refusal, credential non-disclosure,
protected origin and credential file permissions, and response-body and
redaction bounds. They use loopback-only test servers and temporary directories
and never contact an external control plane.
