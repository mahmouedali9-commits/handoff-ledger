# Contributing

Use fictional data in examples and issue reports. Do not include credentials,
private chat transcripts, customer records, production databases or personal details.
Before proposing changes, run this command from the repository root:

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
```

Include a failing test for a bug and explain the expected state transition.
Keep the core dependency-free and network-free; integration adapters should
have their own authentication and authorization boundaries. Do not add automated
external actions to the core ledger.
