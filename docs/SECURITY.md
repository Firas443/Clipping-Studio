# Security and Reliability Notes

## Implemented controls

- OAuth sign-in uses official provider pages and CSRF state validation.
- TikTok desktop authorization uses PKCE.
- OAuth tokens are stored in the operating-system credential vault; account JSON contains no tokens.
- Logs redact common OAuth token forms, and normal HTTP client request logging is suppressed because URLs may contain credentials.
- The local UI binds to loopback and disables public sharing by default.
- Publication and scheduling require explicit approval.
- Atomic replacement is used for transcripts, manifests, account metadata, publication history, and schedule state.
- Partial media outputs are removed after interrupted FFmpeg operations.
- Scheduled retries use bounded exponential backoff and check the publication ledger for an existing content hash before re-uploading.
- Cache deletion is restricted to the configured cache root and requires an explicit confirmation flag.
- Docker runs as a non-root user and disables social features when no secure vault is configured.

## Remaining risks

- The web UI has no authentication and is intended for a single local user.
- JSON persistence is not a transactional multi-process database.
- The project has not received an independent security audit or penetration test.
- Uploaded source media, generated clips, transcripts, and metadata may contain sensitive content and are stored unencrypted on disk.
- Platform responses and policy changes can invalidate assumptions despite mocked API coverage.
- Only YouTube private publishing has been live-tested in this installation; TikTok and Instagram require eligible reviewed apps/accounts.
- A local operator with access to the Windows session can access generated media and may be able to use stored credentials through the application.
- Model-generated selections and metadata can be wrong, biased, or misleading and require human review.

## Reporting and response

Do not include secrets, access tokens, private video URLs, or personal media in bug reports. If a client secret or token is exposed, revoke or rotate it at the provider immediately, disconnect the affected account, and reconnect after rotation.

