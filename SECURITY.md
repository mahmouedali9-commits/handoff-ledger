# Security

This is an early local prototype, not a service or secure approval authority.
Actor labels and review decisions must be authenticated by any future adapter.
For suspected vulnerabilities, use the repository's private vulnerability
reporting feature if enabled, or report a minimal non-sensitive reproduction
through the maintainer's published contact route. Never post secrets or real
business data in a public issue.

Version 0.2 backups and restore copies are unencrypted and include event data.
A valid replay and local chain are not proof of identity or complete history. A trusted independently retained checkpoint can detect replacement or truncation of its exact snapshot; the program cannot authenticate its storage or secure it on the user's behalf. The explicit actor flag does not authenticate anyone.
Do not give agents write access unless you trust all writers.


Schema 3 rejects accidental writes by the old client and validates replay before
mutating a current ledger. These are integrity safeguards for trusted local
operators, not authentication or authorization. A database administrator with
direct write access can modify base tables, rebuild the chain and replace an
unprotected checkpoint.
