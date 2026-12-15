"""Back up results/finds/ to a PRIVATE GitHub repository.

One-time setup on the Pi (see README, "Backing up your finds"):
  python -m astroeye backup-setup https://github.com/<you>/astro-eye-finds.git
It asks for a fine-grained GitHub token that can only read/write that one
repository and stores it in ~/.config/astroeye/github-token (readable by you only).
The token is never written into the repository, its git config or a URL:
it is handed to git for each push as an HTTP header.

Then `python -m astroeye export results --push` exports and pushes.
"""
import base64
import getpass
import os
import stat
import subprocess
import time

TOKEN_FILE = os.path.expanduser("~/.config/astroeye/github-token")


def _git(finds, *args, token=None, check=True):
    cmd = ["git"]
    if token:
        auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cmd += ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {auth}"]
    cmd += ["-C", finds, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        if token:
            msg = msg.replace(token, "***")
        raise RuntimeError(f"git {args[0]} failed: {msg}")
    return r


def read_token():
    env = os.environ.get("ASTROEYE_GITHUB_TOKEN")
    if env:
        return env.strip()
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip()
    except OSError:
        return None


def save_token(token):
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token.strip() + "\n")
    os.chmod(TOKEN_FILE, stat.S_IRUSR | stat.S_IWUSR)


def setup(results, repo_url, token=None, log=print):
    finds = os.path.join(results, "finds")
    os.makedirs(finds, exist_ok=True)
    if not repo_url.startswith("https://github.com/"):
        raise SystemExit("give the repository's https://github.com/... address")
    if not os.path.isdir(os.path.join(finds, ".git")):
        _git(finds, "init", "-q", "-b", "main")
    _git(finds, "config", "user.name", "astro-eye (Raspberry Pi)")
    _git(finds, "config", "user.email", "astro-eye@localhost")
    if _git(finds, "remote", "get-url", "origin", check=False).returncode == 0:
        _git(finds, "remote", "set-url", "origin", repo_url)
    else:
        _git(finds, "remote", "add", "origin", repo_url)
    if token is None and not read_token():
        token = getpass.getpass("Paste the GitHub token (input is hidden): ")
    if token:
        save_token(token)
    tok = read_token()
    r = _git(finds, "ls-remote", "origin", token=tok, check=False)
    if r.returncode != 0:
        raise SystemExit("could not reach the repository with this token: "
                         + (r.stderr or "").replace(tok or "-", "***").strip())
    log(f"ok: {finds} will be backed up to {repo_url} (token in {TOKEN_FILE})")


def push(results, log=print):
    """Commit whatever export wrote and push it. Returns True if something was pushed."""
    finds = os.path.join(results, "finds")
    if not os.path.isdir(os.path.join(finds, ".git")):
        log("backup not set up: run  python -m astroeye backup-setup <private repo URL>  once")
        return False
    tok = read_token()
    if not tok:
        log(f"no GitHub token: run backup-setup again (looked in {TOKEN_FILE})")
        return False
    _git(finds, "add", "-A")
    if _git(finds, "diff", "--cached", "--quiet", check=False).returncode == 0:
        log("backup: nothing new to push")
        return False
    _git(finds, "commit", "-q", "-m", f"finds {time.strftime('%Y-%m-%d %H:%M')}")
    _git(finds, "push", "-q", "-u", "origin", "HEAD:main", token=tok)
    log("backup: pushed to " + _git(finds, "remote", "get-url", "origin").stdout.strip())
    return True
