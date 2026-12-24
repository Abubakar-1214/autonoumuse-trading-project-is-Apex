---
title: Security Policy
type: policy
updated: 2026-12-12
---

# Security Policy

## Secrets

1. Credentials **sirf** secrets manager mein. Code, config, logs, event payloads, ya chat mein kabhi nahi.
2. Config mein sirf **reference**: `vault://apex/fred/api_key` ya `env:FRED_API_KEY`.
3. Rotation supported ho — rotation ke baad restart ke baghair reconnect.
4. Dev / test / prod ke credentials **alag**.

## Network

1. Egress allowlist — connector sirf approved hosts se baat kare.
2. TLS in transit; encryption at rest.
3. Webhook endpoints signature verify karen, publicly listed na hon.

## Access

1. Least privilege. Research access ≠ paper trading access ≠ live trading access.
2. Har connector action audit trail mein.
3. `10_ops_control_plane` ka RBAC: kaun pause/replay kar sakta hai.

## Logging

1. Structured logs.
2. **Scrubber**: log likhne se pehle secret patterns (api_key, token, password, Bearer) mask hon.
3. Payload logs mein na jayen — sirf hash aur metadata.
4. Raw payload `04_raw_landing` mein jata hai, logs mein nahi.

## Kill switch

Agar kuch bhi ghalat lage: **connector pause**. Data rukna better hai ghalat data se.
