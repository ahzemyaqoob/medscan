"""MedScan installation check (plan step 7.5, D126).

Run it in the project folder, before and after every installation step:

    python install_check.py              # look at everything, change nothing
    python install_check.py --make-env   # first create the file .env (new secret key), then look

It uses only the Python standard library, so it also works BEFORE the packages are installed.
It never prints a secret (the secret key, the mail password) and never changes anything except
the one new file `.env` that --make-env creates (and never replaces an existing one).

Every line is [ OK ], [WARN] or [FAIL] with the command that fixes it. The exit code is 1 only if
there is a [FAIL].
"""
import argparse
import hashlib
import importlib
import importlib.metadata as metadata
import re
import secrets
import socket
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WANTED_PYTHON = (3, 11)
PLACEHOLDER = "paste-your-own-long-random-key-here"
SYNC_FOLDERS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud")
MIN_MODEL_BYTES = 1_000_000        # the real model is about 111 MB; a Git LFS pointer file is about 130 bytes


@dataclass
class Check:
    level: str     # "ok", "warn" or "fail"
    name: str
    detail: str


# ------------------------------------------------------------------ small helpers -------------------

def read_env(path):
    """The settings of a .env file as a dictionary. Lines starting with # are comments."""
    values = {}
    if not Path(path).is_file():
        return values
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("\"'")
    return values


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def pinned_requirements(path):
    """[(name, version, is_test_package)] for every `name==version` line of requirements.txt."""
    found, in_tests = [], False
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("# --- tests"):
            in_tests = True
        line = line.split("#", 1)[0].strip()
        match = re.fullmatch(r"([A-Za-z0-9_.\-]+)==([A-Za-z0-9_.\-+]+)", line)
        if match:
            found.append((match.group(1), match.group(2), in_tests))
    return found


def migration_head(folder):
    """The newest migration (the one no other migration builds on), read from the files."""
    revisions, parents = set(), set()
    for file in Path(folder).glob("*.py"):
        text = file.read_text(encoding="utf-8", errors="replace")
        rev = re.search(r"^revision\s*=\s*['\"](\w+)['\"]", text, re.M)
        down = re.search(r"^down_revision\s*=\s*['\"](\w+)['\"]", text, re.M)
        if rev:
            revisions.add(rev.group(1))
        if down:
            parents.add(down.group(1))
    heads = revisions - parents
    return heads.pop() if len(heads) == 1 else None


def model_state(root, env):
    """('missing' | 'pointer' | 'ok', path, digest-or-None) for ml/models/medscan_model.pt."""
    weights = Path(root) / "ml" / "models" / "medscan_model.pt"
    if not weights.is_file():
        return "missing", weights, None
    if weights.stat().st_size < MIN_MODEL_BYTES:
        return "pointer", weights, None
    return "ok", weights, sha256_of(weights)


# ------------------------------------------------------------------ the checks ----------------------

def check_python(version=None):
    version = version or sys.version_info
    text = f"{version[0]}.{version[1]}.{version[2] if len(version) > 2 else 0}"
    if tuple(version[:2]) == WANTED_PYTHON:
        return Check("ok", "Python", f"{text} (the version this project was built and tested with)")
    if tuple(version[:2]) < (3, 9):
        return Check("fail", "Python", f"{text} is too old. Install Python 3.11 from python.org (tick 'Add Python to PATH').")
    return Check("warn", "Python", f"{text}; the project was built and tested with Python 3.11. "
                                   "Create the virtual environment with: py -3.11 -m venv venv")


def check_venv(prefix=None, base_prefix=None):
    prefix = sys.prefix if prefix is None else prefix
    base_prefix = sys.base_prefix if base_prefix is None else base_prefix
    if prefix != base_prefix:
        return Check("ok", "Virtual env", "active (the prompt starts with '(venv)')")
    return Check("warn", "Virtual env", "not active. Run: venv\\Scripts\\activate   "
                                        "(first time: py -3.11 -m venv venv)")


def check_packages(root, installed=None):
    """installed(name) -> version or None. Defaults to the packages of the running Python."""
    def default_installed(name):
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return None
    installed = installed or default_installed
    requirements = Path(root) / "requirements.txt"
    if not requirements.is_file():
        return Check("fail", "Packages", "requirements.txt not found: you are not in the MedScan folder.")
    missing_run, missing_test, different = [], [], []
    pins = pinned_requirements(requirements)
    for name, wanted, is_test in pins:
        have = installed(name)
        if have is None:
            (missing_test if is_test else missing_run).append(name)
        elif have.split("+")[0] != wanted.split("+")[0]:
            different.append(f"{name} {have} (wanted {wanted})")
    if missing_run:
        shown = ", ".join(missing_run[:6]) + (f" and {len(missing_run) - 6} more" if len(missing_run) > 6 else "")
        return Check("fail", "Packages", f"{len(missing_run)} missing: {shown}. "
                                         "Run: pip install -r requirements.txt   (with the virtual environment active)")
    if missing_test or different:
        parts = []
        if missing_test:
            parts.append(f"test packages missing: {', '.join(missing_test[:4])}")
        if different:
            parts.append("other version: " + "; ".join(different[:3]))
        return Check("warn", "Packages", ". ".join(parts) + ". Run: pip install -r requirements.txt")
    return Check("ok", "Packages", f"all {len(pins)} pinned packages are installed with the right version")


def check_ai_libraries(import_module=importlib.import_module, installed=True):
    """Can PyTorch really be loaded? On a new Windows PC it fails when the Microsoft Visual C++ runtime is missing."""
    if not installed:
        return Check("warn", "PyTorch", "not installed yet (see Packages)")
    try:
        torch = import_module("torch")
        import_module("torchvision")
    except Exception as e:      # an OSError about a missing DLL is the usual case
        return Check("fail", "PyTorch", f"cannot be loaded ({type(e).__name__}). On Windows install the "
                                        "'Microsoft Visual C++ Redistributable 2015-2022 (x64)' from Microsoft "
                                        "(file vc_redist.x64.exe), restart PowerShell and run this check again.")
    return Check("ok", "PyTorch", f"loads correctly (version {getattr(torch, '__version__', '?')}, "
                                  "CPU is enough; no graphics card needed)")


def check_env(root):
    env_file = Path(root) / ".env"
    if not env_file.is_file():
        return Check("fail", "Settings", ".env does not exist. Run: python install_check.py --make-env")
    env = read_env(env_file)
    key = env.get("SECRET_KEY", "")
    if not key or key == PLACEHOLDER:
        return Check("fail", "Settings", "SECRET_KEY in .env is empty or still the example text. "
                                         "Delete .env and run: python install_check.py --make-env")
    if len(key) < 32:
        return Check("warn", "Settings", ".env found, but SECRET_KEY is short (under 32 characters). "
                                         "Delete .env and run: python install_check.py --make-env")
    mail = "e-mails go to a real mail server" if env.get("MAIL_SERVER") else "e-mails are only printed in the terminal (development mode)"
    return Check("ok", "Settings", f".env found, SECRET_KEY is set (never shown); {mail}")


def check_model(root):
    env = read_env(Path(root) / ".env")
    state, weights, digest = model_state(root, env)
    config_file = Path(root) / "ml" / "models" / "model_config.json"
    if state == "missing":
        return Check("fail", "AI model", "ml\\models\\medscan_model.pt is missing. Copy it from the first PC "
                                         "(see INSTALL_GUIDE section 1), together with model_config.json.")
    if state == "pointer":
        return Check("fail", "AI model", f"medscan_model.pt is only {weights.stat().st_size} bytes: a Git LFS pointer, "
                                         "not the model (it must be about 111 MB). Copy the real file from the first PC.")
    if not config_file.is_file():
        return Check("fail", "AI model", "ml\\models\\model_config.json is missing. Copy it from the first PC.")
    expected = env.get("MODEL_SHA256", "").strip().lower()
    if not expected:
        return Check("warn", "AI model", "file found, but MODEL_SHA256 is not set in .env, so the AI stays off. "
                                         f"Add this line to .env:  MODEL_SHA256={digest}")
    if expected != digest:
        return Check("fail", "AI model", "MODEL_SHA256 in .env is different from the model file: the AI would stay off. "
                                         f"If this is your own model file, put this line in .env:  MODEL_SHA256={digest}")
    return Check("ok", "AI model", f"medscan_model.pt found ({weights.stat().st_size / 1e6:.0f} MB), SHA-256 matches .env")


def check_database(root):
    db_file = Path(root) / "instance" / "medscan.db"
    head = migration_head(Path(root) / "migrations" / "versions")
    if not db_file.is_file():
        return Check("warn", "Database", "not created yet. Run: flask db upgrade")
    try:
        con = sqlite3.connect(f"file:{db_file.as_posix()}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT version_num FROM alembic_version").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return Check("warn", "Database", "instance\\medscan.db exists but has no version table. "
                                         "If it is new or broken: delete the folder instance, then run: flask db upgrade")
    current = row[0] if row else None
    if head and current == head:
        return Check("ok", "Database", f"up to date (version {current})")
    return Check("warn", "Database", f"is at version {current}, the program expects {head}. Run: flask db upgrade")


def check_demo_images(root):
    folder = Path(root) / "ml" / "data" / "demo_images"
    listing = folder / "demo_images.csv"
    if listing.is_file():
        pictures = [p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
        return Check("ok", "Demo images", f"{len(pictures)} sample X-rays found (needed for the 14 sample cases)")
    return Check("warn", "Demo images", "ml\\data\\demo_images is missing. Only needed for the sample cases of "
                                        "'flask seed-demo'; copy the folder from the first PC.")


def check_location(root):
    lowered = str(Path(root)).lower()
    for name in SYNC_FOLDERS:
        if name in lowered:
            return Check("warn", "Folder", f"the project is inside a synchronised folder ({name}). Syncing can lock the "
                                           "database file. Move the project to a plain folder such as C:\\medscan.")
    return Check("ok", "Folder", "not inside a synchronised cloud folder")


def check_port(port=5000):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return Check("warn", "Port", f"port {port} is already used by another program. Close it, or start MedScan with: "
                                         f"flask run --port {port + 1}  (and set PUBLIC_URL=http://127.0.0.1:{port + 1} in .env)")
    return Check("ok", "Port", f"port {port} is free")


def run_checks(root=ROOT, port=5000):
    packages = check_packages(root)
    return [check_python(), check_venv(), check_location(root), packages,
            check_ai_libraries(installed=packages.level != "fail"),
            check_env(root), check_model(root), check_database(root), check_demo_images(root), check_port(port)]


# ------------------------------------------------------------------ creating .env -------------------

def make_env(root=ROOT):
    """Create .env from .env.example with a new random SECRET_KEY, and the MODEL_SHA256 if the model is there.
    Returns (created, [messages]). An existing .env is never changed."""
    root = Path(root)
    target, example = root / ".env", root / ".env.example"
    if target.exists():
        return False, [".env already exists: left as it is (delete it first if you really want a new one)."]
    if not example.is_file():
        return False, [".env.example not found: you are not in the MedScan folder."]
    text = example.read_text(encoding="utf-8")
    messages = []
    key = secrets.token_hex(32)
    text, n = re.subn(r"^SECRET_KEY=.*$", lambda m: f"SECRET_KEY={key}", text, count=1, flags=re.M)
    if n == 0:
        text = f"SECRET_KEY={key}\n" + text
    state, weights, digest = model_state(root, {})
    if digest:
        text, n = re.subn(r"^#\s*MODEL_SHA256=.*$", lambda m: f"MODEL_SHA256={digest}", text, count=1, flags=re.M)
        if n == 0:
            text += f"\nMODEL_SHA256={digest}\n"
        messages.append("MODEL_SHA256 was filled in from ml\\models\\medscan_model.pt.")
    else:
        messages.append("The model file is not in place yet; add the line MODEL_SHA256=... to .env later "
                        "(this check prints it when the file is there).")
    try:
        with open(target, "x", encoding="utf-8", newline="\n") as f:     # "x": never replace an existing file
            f.write(text)
    except FileExistsError:
        return False, [".env already exists: left as it is."]
    return True, [".env created with a new random SECRET_KEY (it is not shown)."] + messages


# ------------------------------------------------------------------ command line -------------------

def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description="Check the MedScan installation (changes nothing).")
    parser.add_argument("--make-env", action="store_true", help="first create .env with a new secret key")
    parser.add_argument("--port", type=int, default=5000, help="port that 'flask run' will use (default 5000)")
    args = parser.parse_args(argv)
    if args.make_env:
        created, messages = make_env(root)
        for line in messages:
            print(("[ OK ] " if created else "[WARN] ") + line)
        print()
    tag = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
    checks = run_checks(root, args.port)
    for check in checks:
        print(f"{tag[check.level]} {check.name:<12} {check.detail}")
    failed = sum(1 for c in checks if c.level == "fail")
    warned = sum(1 for c in checks if c.level == "warn")
    if failed:
        print(f"\nNOT READY: {failed} problem(s) above. Fix the first [FAIL], then run this command again.")
        return 1
    if warned:
        print(f"\nREADY, with {warned} warning(s). Read them: each one says what to do and when it matters.")
    else:
        print("\nEverything is in place. Start MedScan with:  flask run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
