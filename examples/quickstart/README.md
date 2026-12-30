# Offline quickstart

[العربية](README.ar.md)

Use Python 3.10+ and the standard library. Open a terminal at the root of this clone (the directory containing src and examples). No installation, extra archive or account is needed. Substitute python3 or py -3 for python if necessary.

    python -B examples/quickstart/run_demo.py . sample

The dot selects this checkout. Use a new folder name instead of sample if it already exists, even after an interrupted run. The program refuses to overwrite existing output.

Open sample/en.html or sample/ar.html locally. Both are static snapshots of LIB-01, a fictional library notice. The script simulates creation, submission, three passing reviews, owner approval and completion. All roles are scripted labels. No human approved anything and no identity was verified.

The database is sample/sample.sqlite3. Expect sample/verify.json and the terminal to show one task and seven events with ok set to true.

## Optional self-test

    python -B examples/quickstart/test_demo.py .

Expect two PASS lines and two intentional “Output already exists” errors. Each run uses a fresh temporary directory and checks that a repeat leaves the files unchanged. A Python audit hook rejects socket events during the test. This does not isolate the operating system or test a browser.
