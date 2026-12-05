"""Build the NSIS installer and its optional offline Windows runtime."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from urllib.request import urlopen
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DIST = HERE / "dist"
PYTHON_VERSION = "3.13.17"
PYTHON_ARCHIVE = f"python-{PYTHON_VERSION}-embed-amd64.zip"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
WINSW_RELEASE = "https://github.com/winsw/winsw/releases/download/v2.12.0/"
WINSW_SHA256 = "b5066b7bbdfba1293e5d15cda3caaea88fbeab35bd5b38c41c913d492aadfc4f"


def fetch(url: str, target: Path, sha256: str | None = None) -> Path:
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(target.suffix + ".part")
        print(f"Downloading {target.name}", flush=True)
        with urlopen(url, timeout=60) as response, partial.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        partial.replace(target)
    if sha256:
        with target.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
                raise ValueError(f"Checksum mismatch: {target}")
    return target


def make_payload(payload: Path, cache: Path) -> None:
    runtime = payload / "python"
    archive = fetch(
        f"https://www.python.org/ftp/python/{PYTHON_VERSION}/{PYTHON_ARCHIVE}",
        cache / PYTHON_ARCHIVE,
        PYTHON_SHA256,
    )
    with ZipFile(archive) as source:
        source.extractall(runtime)
    (runtime / "python313._pth").write_text(
        "python313.zip\n.\nsite-packages\n../app\nimport site\n", encoding="ascii"
    )

    project = tomllib.loads((ROOT / "worker" / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    dependencies = project["dependencies"] + project["optional-dependencies"]["geometry"]
    subprocess.run(
        [
            sys.executable, "-m", "pip", "--disable-pip-version-check", "install",
            "--no-compile", "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.13",
            "--implementation", "cp", "--target", str(runtime / "site-packages"),
            "-r", str(ROOT / "api" / "requirements.txt"), *dependencies,
        ],
        check=True,
    )

    app = payload / "app"
    ignored = shutil.ignore_patterns("__pycache__", "test_*.py", "Dockerfile")
    shutil.copytree(ROOT / "api", app / "api", ignore=ignored)
    shutil.copytree(ROOT / "worker" / "cnc_team", app / "cnc_team", ignore=ignored)
    shutil.copytree(ROOT / "worker" / "examples" / "np04-route", app / "fixture")
    shutil.copytree(ROOT / "frontend" / "dist", app / "static")
    winsw = fetch(WINSW_RELEASE + "WinSW.NET461.exe", cache / "WinSW.NET461.exe", WINSW_SHA256)
    for service in ("cnc-api", "cnc-pipeline"):
        shutil.copy2(winsw, payload / (service + ".exe"))
        shutil.copy2(HERE / (service + ".xml"), payload)
    shutil.copy2(HERE / "services.ps1", payload)
    license_path = fetch(
        "https://raw.githubusercontent.com/winsw/winsw/v2.12.0/LICENSE.txt",
        cache / "WinSW-LICENSE.txt",
    )
    shutil.copy2(license_path, payload)

    subprocess.run(
        [
            str(runtime / "python.exe"), "-c",
            "import uvicorn, OCP; from cnc_team.agents.forecast import _load_model; "
            "from api.main import app; print('Local runtime:', app.title, _load_model()[1])",
        ],
        cwd=app,
        check=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--makensis", default="makensis.exe", help="Path to the NSIS compiler")
    parser.add_argument("--cache", type=Path, default=DIST / "cache", help="Build download cache")
    parser.add_argument("--thin-only", action="store_true", help="Build a server-only installer")
    parser.add_argument("--reuse-web-build", action="store_true", help="Use the current frontend/dist")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Build this installer on Windows x64.")
    compiler = shutil.which(args.makensis)
    if not compiler:
        parser.error("makensis.exe is required. Install NSIS or pass --makensis.")
    DIST.mkdir(parents=True, exist_ok=True)

    output = DIST / ("CNC-Assistant-Thin-Setup.exe" if args.thin_only else "CNC-Assistant-Setup.exe")
    with tempfile.TemporaryDirectory(prefix="stage-", dir=DIST) as directory:
        stage = Path(directory)
        arguments = [compiler, "/INPUTCHARSET", "UTF8", f"/DOUTPUT_FILE={stage / output.name}"]
        if not args.thin_only:
            if not args.reuse_web_build:
                subprocess.run(["npm.cmd", "ci"], cwd=ROOT / "frontend", check=True)
                subprocess.run(["npm.cmd", "run", "build"], cwd=ROOT / "frontend", check=True)
            if not (ROOT / "frontend" / "dist" / "index.html").is_file():
                parser.error("Build the frontend before using --reuse-web-build.")
            payload = stage / "payload"
            make_payload(payload, args.cache.resolve())
            arguments.append(f"/DNATIVE_PAYLOAD={payload}")
        subprocess.run([*arguments, str(HERE / "setup.nsi")], check=True)
        (stage / output.name).replace(output)
    print(output)


if __name__ == "__main__":
    main()
