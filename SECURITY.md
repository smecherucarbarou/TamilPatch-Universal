# Security Policy

## Scope & Design Boundaries

TamilPatch Universal is an open-source localization platform built with strict safety and integrity guarantees:

- **No security circumvention:** We do not implement DRM bypasses, console signing bypasses, decryption key extraction, or unauthorized package tampering.
- **Non-destructive output:** Patch builds always write to a fresh external output directory and never mutate stock game installations in place.
- **Cryptographic verification:** Pinned downloads (models, `llama.cpp` runtimes) and external tool pins (such as user-supplied `MagicRDR_v1.3.10.zip`) are verified against SHA-256 checksums before use.
- **Private local inference:** The embedded `llama.cpp` server binds strictly to `127.0.0.1` on an ephemeral port with a per-session random bearer token and `--offline --no-webui`.
- **No telemetry or hidden network access:** Network requests occur only when the user explicitly consents to downloading a model or runtime.

## Reporting a Vulnerability

If you discover a security issue (such as path traversal, unsafe archive extraction, checksum bypass, or arbitrary command execution):

1. **Do not** open a public issue with exploit details.
2. Open a private GitHub Security Advisory on this repository, or contact the maintainers directly.
3. Include reproduction steps, affected version, and suggested remediation if available.

We aim to acknowledge reports within 72 hours and release a fix promptly.
