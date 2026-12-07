"""Where Phaethon Code's commands run. It uses the safest box this computer allows:

    bwrap   a bubblewrap box (Linux, if `bwrap` works here): no internet, the whole computer read-only except
            the work folder, and your home folder and /workspace hidden
    user    a separate user with no password, made the first time (when Phaethon Code runs as root, as it
            does on a RunPod pod): commands can only change the work folder and /tmp, and can't read root's
            files, which is where your Hugging Face and GitHub logins live. They can still use the internet.
    plain   no box: commands run as you, so Phaethon Code asks you before each one

Every command also gets a time limit (its whole process group is stopped when it runs out), a size limit on
files it writes, a cleaned-out environment (no tokens or keys from yours), and a home folder of its own.
"""
import os
import pwd
import shutil
import signal
import subprocess
import sys
import threading
import time

MODES = ('bwrap', 'user', 'plain')
USER = 'phaethon-run'
KEEP_ENV = ('PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TERM', 'TZ')
HIDE = ('/workspace',)                   # hidden from a bwrap box as well as your home (the work folder still shows)
MOST_OUTPUT = 20000                      # characters of a command's output kept (the start and the end)
FILE_LIMIT_MB = 1024


def _bwrap_works():
    if not sys.platform.startswith('linux') or not shutil.which('bwrap'):
        return False
    try:
        return subprocess.run(['bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--unshare-all',
                               '--die-with-parent', 'true'], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _can_be_user():
    return sys.platform.startswith('linux') and hasattr(os, 'geteuid') and os.geteuid() == 0 and (
        _user_exists() or shutil.which('useradd') is not None)


def _user_exists():
    try:
        pwd.getpwnam(USER)
        return True
    except KeyError:
        return False


def detect():
    """The safest mode that works here."""
    if _bwrap_works():
        return 'bwrap'
    if _can_be_user():
        return 'user'
    return 'plain'


ABOUT = {'bwrap': 'a bubblewrap box: no internet, only the work folder can change, your logins hidden',
         'user': 'a separate user (%s): only the work folder and /tmp can change, your logins can\'t be read; '
                 'it can use the internet' % USER,
         'plain': 'no box: commands run as you'}


def clip(text, most=MOST_OUTPUT):
    if len(text) <= most:
        return text
    head = most // 5
    return text[:head] + '\n... (%d characters left out) ...\n' % (len(text) - most) + text[-(most - head):]


class Sandbox:
    """run(command, cwd, home, timeout) -> (exit code, output, seconds). Exit code 124 means it ran out of time,
    and -1 that it wasn't run (you said no)."""

    def __init__(self, mode='auto', ask=None, approve=None):
        self.mode = detect() if mode == 'auto' else mode
        if self.mode not in MODES:
            raise ValueError('the box can be %s, not %s' % (', '.join(MODES), mode))
        if self.mode == 'user':
            self._make_user()
        self.ask = (self.mode == 'plain') if ask is None else ask
        self.approve = approve or _ask_on_terminal
        self.always = False
        self._lock = threading.Lock()

    # ── the separate user ───────────────────────────────────────────────────────────────────────────────
    def _make_user(self):
        if not (hasattr(os, 'geteuid') and os.geteuid() == 0):
            raise ValueError('the "user" box needs Phaethon Code to run as root (as it does on a RunPod pod)')
        if not _user_exists():
            subprocess.run(['useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin', USER],
                           check=True, capture_output=True)
        p = pwd.getpwnam(USER)
        self.uid, self.gid = p.pw_uid, p.pw_gid

    def give(self, path):
        """Let the box change path (everything under it): only matters for the "user" box."""
        if self.mode != 'user':
            return
        os.chown(path, self.uid, self.gid)
        for root, dirs, files in os.walk(path):
            for n in dirs + files:
                try:
                    os.chown(os.path.join(root, n), self.uid, self.gid, follow_symlinks=False)
                except OSError:
                    pass

    def reachable(self, path):
        """Can the box's user get into path? (Every folder above it has to let others pass through.)"""
        if self.mode != 'user':
            return True
        p = os.path.dirname(os.path.realpath(path))
        while True:
            st = os.stat(p)
            if not (st.st_mode & 0o001 or st.st_uid == self.uid):
                return False
            if p == os.path.dirname(p):
                return True
            p = os.path.dirname(p)

    # ── running ─────────────────────────────────────────────────────────────────────────────────────────
    def env(self, home):
        e = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
        e.setdefault('PATH', '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin')
        e.update(HOME=home, TMPDIR='/tmp', CI='1', PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1',
                 PIP_NO_INPUT='1', GIT_TERMINAL_PROMPT='0', NO_COLOR='1')
        return e

    def command(self, cmd, cwd, home):
        limits = 'ulimit -f %d 2>/dev/null; ' % (FILE_LIMIT_MB * 2048)     # (in 512-byte blocks)
        if self.mode == 'user':
            limits += 'ulimit -u 512 2>/dev/null; '
        inner = ['/bin/sh', '-c', limits + 'exec /bin/sh -c "$1"', 'sh', cmd]
        if self.mode != 'bwrap':
            return inner
        out = ['bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp']
        for hide in (os.path.expanduser('~'),) + HIDE:
            if os.path.isdir(hide):
                out += ['--tmpfs', hide]
        for keep in (cwd, home):
            out += ['--bind', keep, keep]
        return out + ['--unshare-all', '--die-with-parent', '--new-session', '--chdir', cwd] + inner

    def run(self, cmd, cwd, home=None, timeout=120):
        home = home or cwd
        if self.ask and not self.always:
            with self._lock:
                said = 'y' if self.always else self.approve(cmd, cwd)
                if said == 'a':
                    self.always = True
                elif said != 'y':
                    return -1, 'not run: the user said no to running this command', 0.0
        kw = dict(cwd=cwd, env=self.env(home), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                  stderr=subprocess.STDOUT, start_new_session=True)
        if self.mode == 'user':
            kw.update(user=self.uid, group=self.gid, extra_groups=[])
        start = time.time()
        try:
            p = subprocess.Popen(self.command(cmd, cwd, home), **kw)
        except OSError as e:
            return 127, 'could not start it: %s' % e, 0.0
        try:
            out, _ = p.communicate(timeout=timeout)
            code = p.returncode
        except subprocess.TimeoutExpired:
            _stop(p)
            out, _ = p.communicate()
            code = 124
            out = (out or b'') + b'\n(stopped: it ran for more than %d seconds)' % timeout
        return code, clip((out or b'').decode('utf-8', 'replace')), time.time() - start


def _stop(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        p.kill()


def _ask_on_terminal(cmd, cwd):
    if not sys.stdin or not sys.stdin.isatty():
        return 'n'
    print('\n  Phaethon Code wants to run, in %s:\n    %s' % (cwd, cmd.replace('\n', '\n    ')))
    try:
        said = input('  Run it? y = yes, n = no, a = yes to everything this time: ').strip().lower()[:1]
    except EOFError:
        return 'n'
    return said if said in ('y', 'a') else 'n'
