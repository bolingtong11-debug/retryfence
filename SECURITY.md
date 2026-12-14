# Trust and reporting

RetryFence assumes cooperating workers, an honest evidence adapter and a private local filesystem. Give only the service user write access to the ledger directory. SQLite files are unencrypted. Keep active ledgers, their journals and backups out of source control. The application identifier and schema version detect common setup mistakes. They are not authentication.

The ledger stores opaque labels, payload fingerprints, attempt IDs, timestamps and outcome references. A hash can reveal equality and may be guessable for low-entropy inputs. Do not put secrets or personal data in labels or references. Ticket contents can appear in CLI output and logs.

Restrict access to `resolve` as carefully as access to the underlying operation. A caller with ledger write access can falsely attest that the provider did nothing. Do not let untrusted text, model guesses or public webhook bodies set `prior_stopped` or mark a delivery as accepted. Validate the provider response before constructing evidence.

When reporting a suspected security issue, use the repository's private vulnerability reporting option if available. Otherwise ask a maintainer for a private channel without sharing sensitive details. Include the affected version, a synthetic demonstration and the expected safe outcome. Do not submit real database files, credentials or customer payloads.
