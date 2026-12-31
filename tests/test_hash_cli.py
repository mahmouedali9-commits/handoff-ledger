import contextlib
import errno
import json
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from handoff_ledger.__main__ import main
from handoff_ledger.storage import HASH_CHUNK_SIZE, artifact_digest


class HashCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "artifact.bin"

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *options):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = main([*options, "hash", str(self.path)])
        return result, stdout.getvalue(), stderr.getvalue()

    def test_hash_empty_file(self):
        self.path.write_bytes(b"")

        result, stdout, stderr = self.run_main()

        self.assertEqual(result, 0)
        self.assertEqual(stdout, hashlib.sha256(b"").hexdigest() + "\n")
        self.assertEqual(stderr, "")

    def test_hash_small_file_through_module_entry_point(self):
        contents = b"small artifact\n"
        self.path.write_bytes(contents)
        root = Path(__file__).resolve().parents[1]
        env = os.environ | {"PYTHONPATH": str(root / "src")}

        result = subprocess.run(
            [sys.executable, "-m", "handoff_ledger", "hash", str(self.path)],
            text=True,
            capture_output=True,
            env=env,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, hashlib.sha256(contents).hexdigest() + "\n")
        self.assertEqual(result.stderr, "")

    def test_hash_large_file_uses_fixed_size_reads(self):
        block = b"x" * HASH_CHUNK_SIZE
        tail = b"final bytes"
        expected = hashlib.sha256()
        with self.path.open("wb") as artifact:
            for _ in range(2):
                artifact.write(block)
                expected.update(block)
            artifact.write(tail)
            expected.update(tail)

        real_open = Path.open
        read_sizes = []

        class TrackingFile:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                self.stream.__enter__()
                return self

            def __exit__(self, *exc_info):
                return self.stream.__exit__(*exc_info)

            def fileno(self):
                return self.stream.fileno()

            def read(self, size=-1):
                read_sizes.append(size)
                return self.stream.read(size)

        def tracked_open(path, *args, **kwargs):
            return TrackingFile(real_open(path, *args, **kwargs))

        with patch.object(Path, "open", tracked_open):
            result, stdout, stderr = self.run_main()

        self.assertEqual(result, 0)
        self.assertEqual(stdout, expected.hexdigest() + "\n")
        self.assertEqual(stderr, "")
        self.assertGreater(len(read_sizes), 1)
        self.assertTrue(all(size == HASH_CHUNK_SIZE for size in read_sizes))

    def test_read_error_returns_cli_error_without_partial_digest(self):
        self.path.write_bytes(b"data")
        with self.path.open("rb") as stream, patch.object(Path, "open", return_value=stream), \
                patch.object(stream, "read", side_effect=[b"part", OSError(errno.EIO, "read failed")]):
            result, stdout, stderr = self.run_main()
        self.assertEqual((result, stdout), (2, ""))
        self.assertIn("read failed", stderr)

    def test_mutations_after_first_chunk(self):
        for change in ("rewrite", "truncate", "append", "replace"):
            with self.subTest(change=change):
                if os.name == "nt" and change == "replace":
                    continue  # Windows can deny replacement of an open file.
                self.path.write_bytes(b"x" * (HASH_CHUNK_SIZE + 8))
                with self.path.open("rb") as stream:
                    read = stream.read

                    def mutate(size):
                        data = read(size)
                        if stream.tell() == HASH_CHUNK_SIZE and data:
                            if change == "replace":
                                other = self.path.with_suffix(".new")
                                with open(other, "wb") as f:
                                    f.write(b"y" * (HASH_CHUNK_SIZE + 8))
                                other.replace(self.path)
                            elif change == "rewrite":
                                old = self.path.stat().st_mtime_ns
                                with open(self.path, "r+b") as f:
                                    f.seek(size)
                                    f.write(b"changed!")
                                os.utime(self.path, ns=(old, old + 2000000000))
                            elif change == "truncate":
                                os.truncate(self.path, 1)
                            else:
                                with open(self.path, "ab") as f:
                                    f.write(b"more")
                        return data

                    with patch.object(Path, "open", return_value=stream), patch.object(stream, "read", mutate):
                        result, stdout, stderr = self.run_main("--json-errors")
                self.assertEqual((result, stdout), (2, ""))
                self.assertIn("changed", json.loads(stderr)["error"])

    def test_short_read_without_metadata_change(self):
        self.path.write_bytes(b"data")
        with self.path.open("rb") as stream, patch.object(Path, "open", return_value=stream), \
                patch.object(stream, "read", side_effect=[b"da", b""]):
            result, stdout, stderr = self.run_main()
        self.assertEqual((result, stdout), (2, ""))
        self.assertIn("changed", stderr)

    def test_boundaries_and_submission(self):
        self.path.touch()
        with self.assertRaisesRegex(ValueError, "nonempty"):
            artifact_digest(self.path, ValueError)
        for size in (HASH_CHUNK_SIZE - 1, HASH_CHUNK_SIZE, HASH_CHUNK_SIZE + 1):
            data = b"z" * size
            self.path.write_bytes(data)
            expected = hashlib.sha256(data).hexdigest()
            self.assertEqual(self.run_main(), (0, expected + "\n", ""))
            self.assertEqual(artifact_digest(self.path, ValueError), expected)

    def test_stable_symlink(self):
        target = self.path.with_suffix(".target")
        target.write_bytes(b"example")
        try:
            self.path.symlink_to(target)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertEqual(self.run_main(), (0, hashlib.sha256(b"example").hexdigest() + "\n", ""))


if __name__ == "__main__":
    unittest.main()
