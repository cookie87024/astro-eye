# Security policy

Astro eye is a hobby project: a Raspberry Pi (or Windows PC) that downloads public NASA
Roman Space Telescope images from MAST, looks for odd things in them, shows them on a
small review web page and, if you set it up, backs your finds up to a private GitHub
repository. It is meant to run on a home network, not on the open internet.

## Supported versions

Only the latest release on the `main` branch gets security fixes. Please update before
reporting a problem.

| Version | Supported |
| ------- | --------- |
| 0.9.x (current `main`) | Yes |
| older than 0.9 | No, update with `git pull` |

## Reporting a vulnerability

Please report security problems **privately**, not in a public issue, pull request or
discussion.

1. Go to the repository's **Security** tab and click **Report a vulnerability**
   (GitHub private vulnerability reporting). Only the maintainer sees the report.
2. If that button is not there (for example while the repository is private, or the
   feature is turned off), contact the maintainer, [@cookie87024](https://github.com/cookie87024),
   through GitHub and ask for a private channel. Do not put details in a public place.

Helpful things to include: the Astro eye version (shown at the top of `astroeye/__init__.py`, or
`git log -1 --oneline`), Pi or Windows, what an attacker could do, and steps to reproduce.

What to expect: this is maintained in spare time, so a first answer may take up to a
week. Confirmed problems are fixed on `main`, and the fix is credited to you unless you
ask not to be named. Please give a reasonable chance to fix it before talking about it
publicly.

**In scope:** the code in this repository (the `astroeye` package, the review page, the
backup to GitHub, the `deploy/` service files and Windows scripts).
**Out of scope:** bugs in Python, numpy, astropy, sep and other dependencies (report those
upstream), MAST itself, and attacks that need someone to already be logged in to your Pi.

## Keeping your setup safe

These are the parts of Astro eye that touch security, and what to do about each one.

### 1. The GitHub backup token

`backup-setup` asks for a GitHub token so the Pi can push finds to your private
`astro-eye-finds` repository.

- Use a **fine-grained** token with **Only select repositories** set to the finds repository
  alone, and the single permission **Contents: Read and write**. Never use a classic token
  or one that can reach all your repositories, and never reuse a token from somewhere else.
- Give it an **expiry date** (for example 90 days) and make a new one when it runs out.
- The token is stored in `~/.config/astroeye/github-token` with permissions `600` (only the
  owner can read it). It is passed to git as an HTTP header for each push, so it is never
  written into a git URL, `.git/config` or the finds repository, and it is masked as `***` in
  error messages. Do not copy it into the repository, a service file or a shell script.
- Note that `~` means the user that ran `backup-setup`. If you run as `root`, the token is in
  `/root/.config/astroeye/`.
- If the Pi or its SD card is lost, sold or might be compromised, **revoke the token** at
  GitHub > Settings > Developer settings > Personal access tokens. Revoking it costs nothing:
  run `backup-setup` again with a new one.
- Before sharing logs, screenshots or a copy of the SD card, check that the token is not in it.

### 2. The review page (port 8765)

`python -m astroeye review` and `deploy/astroeye-review.service` start a web page on port
8765 that **listens on every network interface (`0.0.0.0`) by default** so you can open it
from a phone or laptop at home.

- It has **no password and no HTTPS**. Anyone who can reach the Pi on your network can see
  your candidates and change your Interesting/Boring labels. It cannot run commands or read
  files outside the results folder.
- **Never forward port 8765 on your router** or expose it to the internet. To see it while
  away from home, use a VPN into your home network (for example Tailscale or WireGuard)
  instead.
- On a shared network (a dorm, a café, guest Wi-Fi) or if you only look at it from the Pi
  itself, run it on the Pi only: `python -m astroeye review results --host 127.0.0.1`
  (and add `--host 127.0.0.1` to `ExecStart` in the service file).
- Known limit: the label endpoint has no protection against cross-site requests, so a
  malicious web page opened in a browser on the same network could change your labels. The
  worst case is wrong labels, which you can fix on the page. Stop the review service when
  you are not using it if this worries you.
- If you want a firewall, `ufw` works well: allow SSH and port 8765 only from your home
  network, for example `sudo ufw allow from 192.168.0.0/16 to any port 8765`.

### 3. Running as root

Some setups (and `deploy/astroeye-backup.service`) run Astro eye as `root` in
`/root/astro-eye`. It works, but it means any bug in Astro eye or in the libraries that read
downloaded image files runs with full control of the Pi.

- Better: run it as a normal user, such as the default `pi` user or a dedicated
  `astroeye` user (`sudo adduser --disabled-password astroeye`). The `astroeye-auto` and
  `astroeye-review` service files already use `User=pi`; change `User=` and the paths in
  `astroeye-backup.service` to match, and run `backup-setup` as that user so the token lives
  in its home folder.
- Astro eye never needs root itself. Only installing packages (`apt`) and the systemd
  service files needs `sudo`.
- If you keep running as root, at least keep the review page off the internet (see above)
  and keep the Pi updated.

### 4. The Raspberry Pi itself

- **Change the default password.** Older Raspberry Pi OS images came with user `pi` and
  password `raspberry`, which is the first thing attackers try. Run `passwd` (and
  `sudo passwd root` if you set a root password). Newer images ask you to choose one at
  setup: make sure it is not a simple one.
- If SSH is on, prefer **SSH keys** over passwords, and never allow root login with a
  password (`PermitRootLogin` should be `no` or `prohibit-password` in
  `/etc/ssh/sshd_config`). Do not forward port 22 on your router.
- Keep the system and Python packages up to date:
  `sudo apt update && sudo apt full-upgrade`, then in the Astro eye folder
  `git pull && pip install -r requirements.txt` (with the virtual environment active).
- Turn on automatic security updates if you leave the Pi running unattended:
  `sudo apt install unattended-upgrades`.

### 5. Downloaded data and dependencies

- Astro eye only downloads from MAST (`mast.stsci.edu`) over HTTPS. Do not point it at FITS
  or ASDF files from sources you do not trust: these files are parsed by astropy and the
  ASDF library, and a crafted file could trigger a bug in them.
- Install dependencies only from `requirements.txt` and PyPI, inside a virtual environment.
- Your finds are kept in a **private** repository. If you ever make it public, remember that
  your results include when your Pi was running.

### 6. Windows

The same advice applies on Windows: use a fine-grained token, do not run the scheduled tasks
as an administrator unless you have to, and when Windows Firewall asks about Python, allow
it on **Private** (home) networks only, never Public.
