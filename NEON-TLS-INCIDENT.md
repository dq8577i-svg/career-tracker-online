# Neon TLS incident

## Owner-observed evidence

Windows PowerShell 5.1, psycopg 3.3.2 binary, libpq 16.9. The prior
`sslrootcert=system` connection failed certificate verification. A minimal Neon
Direct connection using `sslmode=verify-full` and `sslrootcert=certifi.where()`
returned `SELECT 1`, emitted `NEON_TLS_CONNECTION_OK`, and exited 0.

The experiment isolates the CA source as the decisive difference for that
connection. The precise discrepancy between trust stores was not established.
Hostname verification, channel binding and credentials were not relaxed.

## Implementation

The online adapter uses the pinned certifi bundle on Windows and Linux.
The existing lock already pins certifi; the Vercel dependency manifest now
also declares it directly. Direct and pooled URLs retain channel binding,
8-second connect timeout, and disabled prepared statements. Engine-controlled
TLS settings take precedence over URL values. Invalid URL diagnostics suppress
the parser exception, and the provisioning command uses a fixed database error
message.

## Automated and runtime evidence

- Windows backend regression: 82 passed, 2 skipped, 1 failed. The failure was
  the existing restart test's taskkill cleanup. The Neon integration test was
  skipped without a dedicated empty test database.
- The Direct and pooled configuration tests captured actual driver arguments
  before making a network connection. The malformed URL test checked redaction.
- A Windows loopback PostgreSQL TLS handshake with a fresh self-signed
  certificate was rejected by libpq with a certificate verification error.
  The synthetic password was absent from the diagnostic.
- Real Neon provisioning and Vercel deployment remain pending. The owner's
  SELECT 1 proves connectivity for the isolated probe only.
