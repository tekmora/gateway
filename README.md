# Cordana Gateway

Inspect a [LiteLLM](https://github.com/BerriAI/litellm) proxy without handing an agent a general-purpose HTTP client.

[![Verification](https://github.com/tekmora/gateway/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/tekmora/gateway/actions/workflows/ci.yml)
[![REUSE](https://github.com/tekmora/gateway/actions/workflows/reuse.yml/badge.svg?branch=main)](https://github.com/tekmora/gateway/actions/workflows/reuse.yml)
[![EUPL 1.2](https://img.shields.io/badge/license-EUPL--1.2-2854A1)](LICENSE)

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/readme-phone.png">
  <img src="docs/assets/readme.png" width="100%" alt="gateway — model gateway and inspector. A pulse of light passes through an inspection lens in a copper gateway.">
</picture>

[Quickstart](https://tekmora.github.io/gateway/) · [Client reference](tools/cordana-litellmctl/README.md) · [Proxy patches](apps/ai/litellm/) · [Security](SECURITY.md)

## Try the inspection client

With [Go](https://go.dev/) 1.26 or newer, list the supported queries without connecting to a server.

```sh
go -C tools/cordana-litellmctl run . --help
```

[Configure the HTTPS origin and credentials](tools/cordana-litellmctl/README.md) before querying a proxy you administer. The client accepts named read operations. It refuses arbitrary paths, redirects and credentials supplied on the command line.

```sh
go -C tools/cordana-litellmctl run . inspect models
go -C tools/cordana-litellmctl run . inspect health-history --limit 5
```

## Build the patched proxy

The [Dockerfile](apps/ai/litellm/Dockerfile) pins the upstream non-root image for LiteLLM v1.115.1. The standard image now [runs as a non-root user](https://docs.litellm.ai/docs/proxy/docker_quick_start). The patches keep database credentials out of Prisma arguments, invalidate cached permissions across workers and filter routing candidates by token limits. The build checks the patched code inside the image.

```sh
docker build --network=none -t gateway-local apps/ai/litellm
```

The client targets the [LiteLLM v1.115.1 management API](tools/cordana-litellmctl/README.md). You can use the client independently of the patched proxy. This repository includes no cluster configuration, access keys or preconfigured endpoints.

## Verify and contribute

Run `make verify-all` to check the repository, run the Go race detector and exercise the [Python](https://www.python.org/) patch tests. See [Contributing](CONTRIBUTING.md) and [Security](SECURITY.md).

Original work is licensed under the [EUPL 1.2](LICENSE). LiteLLM excerpts retain [Berri AI’s MIT notice](NOTICE.litellm). No enterprise source is included.

<!-- praetor:readme-governance:start -->
![HISS Adopted][praetor-hiss-badge]

Praetor manages this repository's declared governance policy. This managed
block records adoption state; it is not a verification certificate.

**Verification**: `make verify-all` runs the repository's configured
verification cascade.

**HISS Audit**: `praetorctl audit` enforces policy, generated-surface
integrity, and the debt ratchet.

**Context Sync**: `praetorctl compile-context --verify` verifies every
generated agent context against `AGENTS.md`.

**Debt Baseline**: `.standards-baseline.json` anchors the debt ratchet at
0 recorded infractions; audit forbids growth.

[praetor-hiss-badge]: https://img.shields.io/badge/Standards-HISS%20Adopted-blue
<!-- praetor:readme-governance:end -->
