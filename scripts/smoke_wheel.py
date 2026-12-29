"""Smoke-test a built wheel outside the source tree using synthetic cache hits."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV = (
    "Product,Product Code,Reported Short Positions,Total Product in Issue\n"
    "Example company,XYZ,10,1000\n"
)

# Loaded only by processes in the disposable wheel environment. A cache miss
# must fail locally even if the machine running the test has internet access.
OFFLINE = """
import sys

def block_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("Unexpected network access during wheel smoke test")

sys.addaudithook(block_network)
"""

API_CHECK = """
from datetime import date
from pathlib import Path
import sys

import asxshorts
from asxshorts import ShortsClient

if not Path(asxshorts.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
    raise RuntimeError("Imported asxshorts from outside the wheel environment")
client = ShortsClient()
day = client.fetch_day(date(2024, 1, 15))
period = client.fetch_range(date(2024, 1, 15), date(2024, 1, 19))
if not day.from_cache or day.record_count != 1 or day.records[0].asx_code != "XYZ":
    raise RuntimeError("Expected one cached example record")
if (
    period.total_records != 5
    or period.failed_dates
    or len(period.successful_dates) != 5
    or not all(report.from_cache for report in period.results.values())
):
    raise RuntimeError("Expected a complete five-day range")
"""


def smoke(wheel: Path, work: Path) -> None:
    """Install only the wheel and its runtime dependencies in a fresh venv."""
    env = work / "venv"
    commands = env / ("Scripts" if os.name == "nt" else "bin")
    python = commands / ("python.exe" if os.name == "nt" else "python")
    cli = commands / ("asxshorts.exe" if os.name == "nt" else "asxshorts")
    subprocess.run(
        ["uv", "venv", "--python", sys.executable, env], cwd=work, check=True
    )
    subprocess.run(
        ["uv", "pip", "install", "--python", python, wheel], cwd=work, check=True
    )

    cache = work / "cache"
    cache.mkdir()
    dates = [f"2024-01-{d}" for d in range(15, 20)]
    for day in dates:
        (cache / f"{day}.csv").write_text(CSV, encoding="utf-8")
    (work / "sitecustomize.py").write_text(OFFLINE, encoding="utf-8")
    settings = {
        k: v for k, v in os.environ.items() if not k.upper().startswith("ASXSHORTS_")
    }
    settings.update(
        ASXSHORTS_CACHE_DIR=str(cache),
        PYTHONPATH=str(work),
        PYTHONUTF8="1",
        HOME=str(work),
        USERPROFILE=str(work),
        LOCALAPPDATA=str(work),
        XDG_CACHE_HOME=str(work),
    )

    def run(*args: str | Path) -> str:
        return subprocess.check_output(
            args, cwd=work, env=settings, encoding="utf-8", timeout=30
        )

    run(python, "-c", API_CHECK)
    run(cli, "--help")
    if run(cli, "version").strip() != f"asxshorts {wheel.name.split('-')[1]}":
        raise RuntimeError("Version does not match the installed wheel")
    run(cli, "fetch", dates[0], "--output", "day.json")
    day_data = json.loads((work / "day.json").read_text(encoding="utf-8"))
    if not day_data["from_cache"] or day_data["record_count"] != 1:
        raise RuntimeError("CLI did not read the cached report")
    run(cli, "range", dates[0], dates[-1], "--output", "data.json")
    period = json.loads((work / "data.json").read_text(encoding="utf-8"))
    if period["successful_dates"] != dates or period["total_records"] != len(dates):
        raise RuntimeError("CLI returned an incomplete range")

    if "Files: 5" not in run(cli, "cache", "stats"):
        raise RuntimeError("Expected five synthetic reports in cache stats")
    os.utime(cache / f"{dates[0]}.csv", (1, 1))
    run(cli, "cache", "cleanup", "--max-age", "30")
    if sorted(p.stem for p in cache.glob("*.csv")) != dates[1:]:
        raise RuntimeError("Cleanup should remove only the aged fixture")


if __name__ == "__main__":
    (artifact,) = (ROOT / "dist").glob("asxshorts-*.whl")
    with tempfile.TemporaryDirectory() as tmp:
        smoke(artifact, Path(tmp))
    print(f"{artifact.name} passed the offline Python and CLI checks")
