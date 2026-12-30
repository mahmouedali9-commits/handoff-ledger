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

## Continuous integration

On pushes and pull requests, GitHub Actions runs the unit tests above on
Ubuntu with Python 3.10 through 3.13, followed by the offline quickstart.
Run the second check from the repository root with a fresh temporary workspace
provided by the script itself.

```sh
python -B examples/quickstart/test_demo.py .
```

Expect two PASS lines. The two existing-output errors test overwrite protection.
Report skipped tests separately.
