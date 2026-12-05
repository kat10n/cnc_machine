"""Build the Windows application and its two-mode NSIS installer."""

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
WEBVIEW_PACKAGE = "microsoft.web.webview2.1.0.4370.26.nupkg"
WEBVIEW_RELEASE = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/"
WEBVIEW_SHA256 = "1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4"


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


def build_client(payload: Path, cache: Path) -> None:
    payload.mkdir()
    package = fetch(WEBVIEW_RELEASE + WEBVIEW_PACKAGE, cache / WEBVIEW_PACKAGE, WEBVIEW_SHA256)
    libraries = ["Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll"]
    with ZipFile(package) as archive:
        for library in libraries:
            (payload / library).write_bytes(archive.read("lib/net462/" + library))
        (payload / "WebView2Loader.dll").write_bytes(archive.read("runtimes/win-x64/native/WebView2Loader.dll"))
        (payload / "WebView2-LICENSE.txt").write_bytes(archive.read("LICENSE.txt"))

    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    executable = payload / "CNC Assistant.exe"
    subprocess.run(
        [
            str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
            f"/win32manifest:{HERE / 'Client.manifest'}",
            f"/out:{executable}", *[f"/reference:{payload / library}" for library in libraries],
            "/reference:System.Net.Http.dll", "/reference:System.Web.Extensions.dll",
            "/reference:System.ServiceProcess.dll", str(HERE / "Client.cs"), str(HERE / "Connection.cs"),
        ],
        check=True,
    )
    shutil.copy2(HERE / "Client.config", payload / (executable.name + ".config"))
    subprocess.run([executable, "--validate-address", "http://127.0.0.1:8000/"], check=True)


def make_payload(payload: Path, cache: Path, web: Path) -> None:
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
    extras = project["optional-dependencies"]
    dependencies = project["dependencies"] + extras["sketch"] + extras["telemetry"]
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
    shutil.copytree(web, app / "static")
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
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Build this installer on Windows x64.")
    compiler = shutil.which(args.makensis)
    if not compiler:
        parser.error("makensis.exe is required. Install NSIS or pass --makensis.")
    DIST.mkdir(parents=True, exist_ok=True)

    output = DIST / "CNC-Assistant-Setup.exe"
    with tempfile.TemporaryDirectory(prefix="stage-", dir=DIST) as directory:
        stage = Path(directory)
        web = stage / "web"
        subprocess.run(["npm.cmd", "ci"], cwd=ROOT / "frontend", check=True)
        subprocess.run(
            ["npm.cmd", "run", "build", "--", "--mode", "desktop",
             "--base=/workplace-assets/", "--outDir", str(web)],
            cwd=ROOT / "frontend",
            check=True,
        )
        node = stage / "node"
        client = stage / "client"
        cache = args.cache.resolve()
        build_client(client, cache)
        make_payload(node, cache, web)
        subprocess.run(
            [
                compiler, "/INPUTCHARSET", "UTF8", f"/DOUTPUT_FILE={stage / output.name}",
                f"/DCLIENT_PAYLOAD={client}", f"/DNATIVE_PAYLOAD={node}", str(HERE / "setup.nsi"),
            ],
            check=True,
        )
        (stage / output.name).replace(output)
    print(output)


if __name__ == "__main__":
    main()
