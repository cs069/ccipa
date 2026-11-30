"""Run CCIPA on this computer for local testing — one command, no terminal knowledge needed.

Windows: double-click run-local.bat (it calls this file).
macOS / Linux: python3 run_local.py

What it does, each step skipped when already done:
  1. checks Python is 3.12 or newer
  2. creates backend/.venv and installs the backend's requirements
  3. creates backend/.env with freshly generated secret keys (asks which database to use)
  4. checks the database connection (and creates the PostgreSQL database if it is missing)
  5. creates or updates the tables
  6. asks for the first administrator account if there is none
  7. offers to load demo data (one sample video taken through the whole pipeline)
  8. starts CCIPA and opens the dashboard at http://localhost:8000/app/

Only the Python standard library is used here, so it runs before anything is installed.
Local testing only: never use the generated .env on a server.
"""

from __future__ import annotations

import getpass
import hashlib
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
VENV = BACKEND / ".venv"
ENV_FILE = BACKEND / ".env"
REQUIREMENTS = BACKEND / "requirements.txt"
MARKER = VENV / ".ccipa-requirements.sha256"
HOST, PORT = "127.0.0.1", 8000
APP_URL = f"http://localhost:{PORT}/app/"
DOCS_URL = f"http://localhost:{PORT}/docs"

POSTGRES_HELP = """
PostgreSQL is not reachable with the details in backend/.env.

To use PostgreSQL on Windows:
  1. Download the installer from https://www.postgresql.org/download/windows/
  2. Run it. Keep port 5432. Remember the password you set for the "postgres" user.
  3. Delete backend/.env, then run this launcher again and choose option 2.

Or skip PostgreSQL entirely and use the quick-trial mode (a local file).
"""


def say(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"\nERROR: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def venv_python() -> Path:
    win = VENV / "Scripts" / "python.exe"
    return win if os.name == "nt" else VENV / "bin" / "python"


def run(*args: str, check: bool = True, quiet: bool = False) -> int:
    """Run a command inside backend/ with the venv's Python."""
    cmd = [str(venv_python()), *args]
    result = subprocess.run(
        cmd,
        cwd=BACKEND,
        stdout=subprocess.DEVNULL if quiet else None,
    )
    if check and result.returncode != 0:
        fail(f"Step failed: python {' '.join(args)}")
    return result.returncode


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except EOFError:  # no keyboard attached (e.g. input piped in): take the default
        print()
        answer = ""
    return answer or default


def step_python() -> None:
    if sys.version_info < (3, 12):
        fail(
            f"Python 3.12 or newer is needed (this is {sys.version.split()[0]}). "
            "Install it from https://www.python.org/downloads/ and tick 'Add python.exe to PATH'."
        )
    say(f"Python {sys.version.split()[0]} found")


def step_venv() -> None:
    if not venv_python().exists():
        say("Creating a private Python environment in backend/.venv (first run only)")
        import venv

        venv.EnvBuilder(with_pip=True).create(VENV)
    wanted = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if MARKER.exists() and MARKER.read_text().strip() == wanted:
        say("Dependencies already installed")
        return
    say("Installing dependencies (a few minutes the first time)")
    run("-m", "pip", "install", "--disable-pip-version-check", "-q", "--upgrade", "pip")
    run("-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt")
    MARKER.write_text(wanted)


def postgres_url_from_prompts() -> str:
    print("\nEnter your PostgreSQL details (press Enter to accept the value in brackets).")
    host = ask("Host", "localhost")
    port = ask("Port", "5432")
    user = ask("User", "postgres")
    password = getpass.getpass("Password (typing is hidden): ")
    db = ask("Database name", "ccipa")
    return (
        f"postgresql+psycopg://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{quote(db, safe='')}"
    )


def step_env() -> None:
    if ENV_FILE.exists():
        say("Using existing backend/.env")
        # .env files from earlier versions lack the offline demo settings; add only what is missing.
        code = (
            "import sys; from pathlib import Path; from app.devsetup import add_missing_trial_settings;"
            "added = add_missing_trial_settings(Path('.env'));"
            "print('    Added to backend/.env: ' + ', '.join(added)) if added else None"
        )
        run("-c", code, check=False)
        return
    say("First-time setup: where should CCIPA keep its data?")
    print("  [1] Quick trial - a local file, nothing else to install (recommended to try it)")
    print("  [2] PostgreSQL - already installed on this computer (the production database)")
    choice = ask("Choose 1 or 2", "1")
    if choice == "2":
        run("-m", "app.cli", "init-env", "--database-url", postgres_url_from_prompts())
    else:
        run("-m", "app.cli", "init-env", "--sqlite")


def step_database() -> None:
    say("Checking the database connection")
    if run("-m", "app.cli", "check-db", "--create", check=False) == 0:
        return
    print(POSTGRES_HELP)
    if ask("Switch to quick-trial mode now? (y/n)", "y").lower().startswith("y"):
        backup = ENV_FILE.with_name(".env.postgres.bak")
        ENV_FILE.replace(backup)
        print(f"Your previous settings were saved as {backup.name}.")
        run("-m", "app.cli", "init-env", "--sqlite")
        run("-m", "app.cli", "check-db")
    else:
        fail("Fix the database settings in backend/.env and run the launcher again.")


def step_tables_and_admin() -> None:
    say("Preparing the database tables")
    run("-m", "app.cli", "init-db")
    say("Checking for an administrator account")
    run("-m", "app.cli", "ensure-admin")


def demo_mode() -> bool:
    text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    values = dict(
        line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#")
    )
    return (
        values.get("AI_PROVIDER", "").strip() == "demo"
        and values.get("PUBLISHING_MODE", "").strip() == "sandbox"
    )


def step_demo_data() -> None:
    if not demo_mode():
        return
    check = "from app.demoseed import already_seeded; import sys; sys.exit(0 if already_seeded() else 1)"
    if run("-c", check, check=False) == 0:
        say("Demo data already loaded")
        return
    say("Demo data: one made-up video taken through every stage (offline, about a minute)")
    if ask("Load demo data now? (y/n)", "y").lower().startswith("y"):
        if run("-m", "app.cli", "demo-seed", check=False) != 0:
            print("    Demo data could not be loaded; CCIPA still starts. You can retry with:")
            print("    backend/.venv python -m app.cli demo-seed")


def step_start() -> None:
    say(f"Starting CCIPA. Open {APP_URL} (it should open by itself).")
    print("    Sign in with the administrator email and password you created.")
    print(f"    API documentation for developers: {DOCS_URL}")
    print("    Stop the server: press Ctrl+C in this window.\n", flush=True)
    threading.Timer(4.0, lambda: webbrowser.open(APP_URL)).start()
    try:
        code = run("-m", "uvicorn", "app.main:app", "--host", HOST, "--port", str(PORT),
                   check=False)
    except KeyboardInterrupt:
        code = 0
    if code not in (0, 1, -2, 3221225786):  # 3221225786 = Ctrl+C on Windows
        print(f"\nThe server stopped (code {code}). If it says the address is in use, "
              f"another program is using port {PORT}; close it and try again.")


def main() -> None:
    if not BACKEND.is_dir():
        fail("Run this from the ccipa folder (the one that contains 'backend').")
    step_python()
    step_venv()
    step_env()
    step_database()
    step_tables_and_admin()
    step_demo_data()
    step_start()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
