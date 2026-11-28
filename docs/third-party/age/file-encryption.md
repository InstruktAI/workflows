---
description: age file encryption (v1.3.2), native X25519 identities and recipients, authenticated ciphertext guarantees, and sender/freshness boundaries.
---

# age file encryption

`age` is a maintained file-encryption tool (current release line `v1.3.2`) with
native X25519 identities (`AGE-SECRET-KEY-1...`) and public recipients
(`age1...`).

## Verified CLI operations

- `age-keygen -y <identity-file>` derives the public `age1...` recipient from a
  private identity without exposing the secret key.
- `age --encrypt --recipient <recipient>` encrypts stdin to an authenticated
  `age` v1 ciphertext on stdout (X25519 key agreement, HKDF-SHA-256,
  HMAC-SHA-256 header MAC, ChaCha20-Poly1305 STREAM payload).
- `age --decrypt --identity <identity-file>` authenticates and decrypts
  ciphertext from stdin to stdout, failing closed on any header or payload
  tampering.
- Official prebuilt static binaries are published on `FiloSottile/age` GitHub
  Releases with verifiable checksums; callers use the binary directly rather
  than implementing cryptographic primitives.

## Security boundary

Successful decryption proves ciphertext integrity and confidentiality against
parties lacking the private identity. It does **not** authenticate who created
the ciphertext, when it was created, or whether it is the newest generation:
anyone holding the public recipient can encrypt an arbitrary valid ciphertext
for that recipient. Producer identity, freshness, and monotonic ordering must
be enforced by the surrounding storage and provenance protocol.

## Sources

- https://github.com/FiloSottile/age
- https://github.com/FiloSottile/age/releases
- https://age-encryption.org/v1
- https://github.com/FiloSottile/age/blob/main/SIGSUM.md
