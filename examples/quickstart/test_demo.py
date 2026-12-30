import runpy
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def offline(event, args):
    if event.startswith("socket."):
        raise RuntimeError(event)


if __name__ == "__main__":
    sys.addaudithook(offline)
    script = Path(__file__).with_name("run_demo.py")
    project = sys.argv[1]
    for _ in range(2):
        with TemporaryDirectory() as root:
            target = Path(root) / "demo"
            sys.argv = [str(script), project, str(target)]
            runpy.run_path(str(script), run_name="__main__")
    
            def snapshot():
                return {p.name: p.read_bytes() for p in target.iterdir()}
    
            before = snapshot()
            try:
                runpy.run_path(str(script), run_name="__main__")
            except SystemExit as exc:
                if exc.code != 2 or before != snapshot():
                    raise
            else:
                raise RuntimeError("Existing output accepted")
            print("PASS", target)
