"""Build from a fixed file list. Never sweep a working directory into a release."""

import argparse
import hashlib
import io
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = "codex-session-picker"
RUNTIME = "python-3.14.11-embed-amd64.zip"
URL = "https://www.python.org/ftp/python/3.14.11/" + RUNTIME
SHA = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
COMMON = [
    "app.py",
    "web/app.js",
    "web/index.html",
    "web/style.css",
    "README.md",
    "SECURITY.md",
    "Start.cmd",
]
SOURCE = COMMON + [
    "start.command",
    ".gitignore",
    ".gitattributes",
    ".github/workflows/check.yml",
    "tests/test_app.py",
    "tools/build.py",
]
if (ROOT / "LICENSE").is_file():
    SOURCE.append("LICENSE")
    COMMON.append("LICENSE")


def add(z, name, data):
    info = zipfile.ZipInfo(APP + "/" + name)
    info.create_system = 3
    info.external_attr = (0o100755 if name == "start.command" else 0o100644) << 16
    z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=7)


def build(out, runtime):
    suffix = "windows-x64" if runtime else "source"
    target = out / f"{APP}-{suffix}.zip"
    with zipfile.ZipFile(target, "w") as z:
        for name in COMMON if runtime else SOURCE:
            path = ROOT / name
            if path.resolve() != path:
                raise ValueError("Refusing a linked source")
            data = path.read_bytes().replace(b"\r\n", b"\n")
            if name.endswith(".cmd"):
                data = data.replace(b"\n", b"\r\n")
            add(z, name, data)
        if runtime:
            with zipfile.ZipFile(io.BytesIO(runtime)) as py:
                for name in sorted(py.namelist()):
                    add(z, "runtime/" + name, py.read(name))
    with zipfile.ZipFile(target) as z:
        if z.testzip():
            raise ValueError("Archive failed CRC check")
    return hashlib.sha256(target.read_bytes()).hexdigest() + "  " + target.name


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--runtime", type=Path, help="Path to " + RUNTIME + " for offline builds"
    )
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    opts = parser.parse_args()
    if opts.runtime:
        runtime = opts.runtime.read_bytes()
    else:
        with urllib.request.urlopen(URL, timeout=90) as response:
            runtime = response.read()
    if hashlib.sha256(runtime).hexdigest() != SHA:
        raise ValueError("Python runtime SHA-256 mismatch")
    opts.dist.mkdir(parents=True, exist_ok=True)
    results = [build(opts.dist, None), build(opts.dist, runtime)]
    (opts.dist / "SHA256SUMS.txt").write_bytes(
        ("\n".join(results) + "\n").encode("ascii")
    )
    print(*results, sep="\n")


if __name__ == "__main__":
    main()
