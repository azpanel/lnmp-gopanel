#!/usr/bin/env python3
"""Exercise the installer in disposable chroots; never change the host install."""

import fcntl
import hashlib
import io
import os
from pathlib import Path
import platform
import pty
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
ARCH = "arm64" if platform.machine() in ("aarch64", "arm64") else "amd64"
ASSET = f"lnmp-gopanel_linux_{ARCH}.tar.gz"
TARGETS = (
    "/usr/local/bin/lnmp-gopanel",
    "/usr/local/libexec/lnmp-gopanel-control",
    "/etc/systemd/system/lnmp-gopanel.service",
    "/etc/sudoers.d/lnmp-gopanel",
    "/etc/lnmp-gopanel/config.yaml",
    "/etc/lnmp-gopanel/services.yaml",
    "/etc/lnmp-gopanel/tls/panel.crt",
    "/etc/lnmp-gopanel/tls/panel.key",
    "/etc/cron.d/lnmp-gopanel-backups",
    "/usr/local/bin/lnmp-gopanel-password-check",
    "/usr/local/libexec/lnmp-gopanel-install.sh",
    "/etc/systemd/system/lnmp-gopanel-update.service",
    "/etc/systemd/system/lnmp-gopanel-update.timer",
)
VHOST_COMMANDS = tuple(f"vhosts {action}" for action in ("list", "config", "format", "usage", "toggle", "options", "create", "ssl-renew-preview", "ssl-renew", "basic-auth-get", "basic-auth-set", "basic-auth-disable"))
LNMP_INSTALL_COMMANDS = tuple(f"lnmp-install {action}" for action in ("inspect", "prepare", "start", "read"))
NGINX_REPAIR_COMMANDS = ("nginx repair-preview", "nginx repair")
BACKUP_POLICY_COMMANDS = tuple(f"backup-policies {action}" for action in ("list", "get", "save", "delete", "databases", "tables", "files", "paths", "run", "runs", "run-get", "runtime", "notification-test", "artifacts"))
BACKUP_COMPONENT_COMMANDS = ("backup-components inspect", "backup-components install")
LOGGING_COMMANDS = ("logging status", "logging enable-php", "logging enable-database")


def copy_executable(root, command):
    program = shutil.which(command)
    if program is None:
        raise RuntimeError(f"Missing test dependency: {command}")
    destination = root / program.lstrip("/")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(program, destination, follow_symlinks=True)
    result = subprocess.run(["ldd", program], capture_output=True, text=True)
    for library in set(re.findall(r"(/[^\s()]+)", result.stdout)):
        source = Path(library)
        if source.is_file():
            target = root / source.relative_to("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=True)


def write(root, name, content, mode=0o644):
    target = root / name.lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    target.chmod(mode)
    return target


SYSTEMCTL = """#!/bin/bash
printf '%s\\n' "$*" >> /run/systemctl.log
if [[ "$*" == *lnmp-gopanel-update* ]]; then
  case "$1" in
    is-enabled) [[ -f /run/update.enabled ]]; exit ;;
    enable)
      [[ ! -f /run/fail-auto-update ]] || exit 1
      touch /run/update.enabled /run/update.active; exit ;;
    disable) [[ ! -f /run/fail-auto-update ]] || exit 1; rm -f /run/update.enabled /run/update.active; exit ;;
    stop) rm -f /run/update.active; exit ;;
    show)
      unit="$2"
      if [[ -f "/etc/systemd/system/$unit" ]]; then printf 'loaded\\n'; else printf 'not-found\\n'; fi
      exit ;;
    *) exit 1 ;;
  esac
fi
case "$1" in
  enable) if [[ "$*" == "enable --now vnstat.service" ]]; then [[ ! -f /run/fail-vnstat-service ]]; exit; fi; touch /run/panel.enabled ;;
  is-active) if [[ -f /run/panel.active ]]; then exit 0; else exit 3; fi ;;
  is-enabled)
    if [[ ! -f /etc/systemd/system/lnmp-gopanel.service ]]; then
      printf 'Failed to get unit file state for lnmp-gopanel.service: No such file or directory\\n' >&2
      exit 4
    fi
    [[ -f /run/panel.enabled ]] ;;
  disable) rm -f /run/panel.enabled ;;
  restart) [[ ! -f /run/fail-restart ]] || exit 1; touch /run/panel.active ;;
  stop) [[ ! -f /run/fail-stop ]] || exit 1; rm -f /run/panel.active ;;
  daemon-reload) exit 0 ;;
  list-units) exit 0 ;;
  # A stopped unit may be unloaded by the reload performed during disable.
  reset-failed) [[ -f /run/panel.active ]] ;;
  show)
    if [[ "$*" == *--property=LoadState,ControlGroup,MainPID* ]]; then
      [[ ! -f /run/fail-cgroup-check ]] || exit 1
      if [[ -f /run/panel.cgroup ]]; then
        printf 'LoadState=loaded\\nControlGroup=%s\\nMainPID=4242\\n' "$(cat /run/panel.cgroup)"
      elif [[ -e /etc/systemd/system/lnmp-gopanel.service || -f /run/panel.active ]]; then
        printf 'LoadState=loaded\\nControlGroup=\\nMainPID=0\\n'
      else
        printf 'LoadState=not-found\\nControlGroup=\\nMainPID=0\\n'
      fi
    elif [[ "$*" == *--property=LoadState* ]]; then
      if [[ -e /etc/systemd/system/lnmp-gopanel.service || -f /run/panel.active ]]; then
        printf 'loaded\\n'
      else
        printf 'not-found\\n'
      fi
    else
      cat /run/panel.pid
    fi ;;
  *) exit 1 ;;
esac
"""
SUDO = """#!/bin/bash
# Model sudo argument handling and failures; no host privilege changes occur.
printf '%s\\n' "$*" >> /run/sudo.log
if [[ "$1" == -n && "$2" == -u && "$3" == lnmp-panel && "$4" == -- ]]; then
  shift 4
  exec "$@"
fi
[[ "$1" == -n ]] || exit 64
shift
if [[ "$1" == -l && "$2" == -- ]]; then
  shift 2
  if [[ -f /run/deny-helper-command && "$*" == "$(cat /run/deny-helper-command)" ]]; then
    printf 'sudo: command not allowed\\n' >&2
    exit 1
  fi
  [[ "$1" == /usr/local/libexec/lnmp-gopanel-control ]] || exit 64
  exit 0
fi
[[ "$1" == -- ]] || exit 64
shift
exec "$@"
"""
HELPER = """#!/bin/bash
printf '%s\\n' "$*" >> /run/helper.log
[[ $# == 2 && "$2" == snapshot && ( "$1" == docker || "$1" == components ) ]] || exit 64
if [[ "$1" == components ]]; then
  if [[ -f /run/fail-components-helper ]]; then
    printf 'components helper execution failed\\n' >&2
    exit 1
  fi
  printf '{"status":"ready","items":[{"name":"python3","status":"missing"},{"name":"go","status":"missing"},{"name":"node","status":"missing"},{"name":"codex","status":"missing"},{"name":"composer","status":"missing"}]}\\n'
  exit 0
fi
if [[ -f /run/fail-helper ]]; then
  printf '{"state":"unknown","message":"helper self-check failed"}\\n'
  printf 'helper execution failed\\n' >&2
  exit 1
fi
printf '{"status":"unavailable","message":"Docker not installed"}\\n'
"""
PANEL = """#!/bin/bash
if [[ "$1" == --version ]]; then printf 'v0.1.0\\n'; exit 0; fi
if [[ "$1" == metrics && "$2" == configure ]]; then
  if [[ "$3" == --help ]]; then
    printf 'Usage of metrics configure:\\n  -config string\\n' >&2
    exit 1
  fi
  printf '%s\\n' "$*" >> /run/metrics.log
  [[ ! -f /run/fail-metrics ]] || exit 1
  printf '监控配置向导完成。\\n'
  exit 0
fi
if [[ "$1" == auth && "$2" == reset-password ]]; then
  if [[ "$3" == --help ]]; then
    printf 'Usage of auth reset-password:\\n  -password-stdin\\n' >&2
    exit 1
  fi
  printf '%s\\n' "$*" >> /run/auth.log
  [[ ! -f /run/fail-password-reset ]] || exit 1
  IFS= read -r password
  [[ ${#password} -ge 15 && ${#password} -le 72 ]] || exit 65
  mkdir -p /var/lib/lnmp-gopanel
  printf 'reset-password-and-clear-totp\\n' > /var/lib/lnmp-gopanel/auth-state.json
  printf '管理员密码已重置，TOTP 及恢复码已清除。\\n'
  exit 0
fi
if [[ "$1" == init && "$2" == --help ]]; then
  printf 'Usage of init:\\n  -tls-dir string\\n  -certificate-dir string\\n' >&2
  exit 1
fi
if [[ "$1" == https ]]; then
  shift
  config=/etc/lnmp-gopanel/config.yaml
  check=false
  while (($#)); do
    case "$1" in
      --check) check=true; shift ;;
      --list-certificates)
        for dir in /usr/local/nginx/conf/ssl/*; do
          [[ -f "$dir/fullchain.pem" && -f "$dir/privkey.pem" ]] && printf '%s\\n' "$dir"
        done
        exit 0 ;;
      --config) config="$2"; shift 2 ;;
      --tls-dir) tls_dir="$2"; shift 2 ;;
      --certificate-dir) certificate_dir="$2"; shift 2 ;;
      *) exit 64 ;;
    esac
  done
  if "$check"; then
    [[ -f "$config" ]] || exit 1
    awk '/^tls:/ { found=1 } END { exit !found }' "$config" || exit 1
    [[ ! -f /run/fail-tls-check ]] || exit 1
    printf '0.0.0.0:39481\\n'
    exit 0
  fi
  config_dir="${config%/*}"
  mkdir -p "$config_dir/tls"
  printf 'tls:\\n  cert_file: %s/panel.crt\\n  key_file: %s/panel.key\\nlisten: 0.0.0.0:39481\\nsecure_cookie: true\\n' "$tls_dir" "$tls_dir" >> "$config"
  printf 'test cert\\n' > "$config_dir/tls/panel.crt"
  printf 'test key\\n' > "$config_dir/tls/panel.key"
  exit 0
fi
if [[ "$1" == check-screenshots ]]; then
  printf '%s\\n' "$*" >> /run/screenshot-check.log
  [[ -x /usr/bin/chromium && ! -f /run/fail-screenshot-check ]] || exit 1
  exit 0
fi
[[ "$1" == init ]] || exit 64
shift
while (($#)); do
  case "$1" in
    --dir) config_dir="$2"; shift 2 ;;
    --username) username="$2"; shift 2 ;;
    --password-stdin) shift ;;
    --listen) shift 2 ;;
    --tls-dir) tls_dir="$2"; shift 2 ;;
    --certificate-dir) certificate_dir="$2"; shift 2 ;;
    *) exit 64 ;;
  esac
done
IFS= read -r password
[[ ${#password} -ge 12 ]] || exit 65
mkdir -p "$config_dir"
printf 'username: %s\\npassword_hash: test-only-placeholder\\n' "$username" > "$config_dir/config.yaml"
printf 'services: []\\n' > "$config_dir/services.yaml"
"$0" https --config "$config_dir/config.yaml" --tls-dir "$tls_dir"
if [[ -n "$certificate_dir" ]]; then
  cp "$certificate_dir/fullchain.pem" "$config_dir/tls/panel.crt"
  cp "$certificate_dir/privkey.pem" "$config_dir/tls/panel.key"
fi
"""


class InstallerVersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script = (PROJECT / "install.sh").read_text()
        cls.functions = script.split("# Compare SemVer", 1)[1].split("installed_panel_version()", 1)[0]
        cls.functions = "# Compare SemVer" + cls.functions

    def test_semver_ordering_and_overflow(self):
        cases = [
            ("v0.1.9", "v0.1.10", -1), ("v0.9.99", "v0.10.0", -1),
            ("v1.0.0", "v0.99.99", 1), ("v1.2.3", "1.2.3", 0),
            ("v1.2.3+build.2", "v1.2.3", 0), ("v1.2.3-rc.1", "v1.2.3", -1),
            ("v1.2.4-rc.1", "v1.2.3", 1), ("v1.0.0-alpha", "v1.0.0-alpha.1", -1),
            ("v1.0.0-alpha.1", "v1.0.0-alpha.beta", -1), ("v1.0.0-beta.2", "v1.0.0-beta.11", -1),
            ("v1.0.0-beta.11", "v1.0.0-rc.1", -1), ("v1.0.0-rc.1", "v1.0.0-rc.1", 0),
            ("v99999999999999999999.0.0", "v100000000000000000000.0.0", -1),
        ]
        for current, target, expected in cases:
            with self.subTest(current=current, target=target):
                code = self.functions + '\nvalid_panel_version "$1" && valid_panel_version "$2" || exit 1\ncompare_panel_versions "$1" "$2"\nprintf "%s" "$comparison"'
                result = subprocess.run(["bash", "-Eeuo", "pipefail", "-c", code, "test", current, target],
                                        capture_output=True, text=True, check=True)
                self.assertEqual(int(result.stdout), expected)

    def test_invalid_versions_are_not_compared(self):
        for value in ("dev", "dev-abc123", "v01.2.3", "v1.2.3-01", "v1.2.3-a..1", "v1.2", "v1.2.3\nextra", "v1.2.3/"):
            with self.subTest(value=value):
                result = subprocess.run(["bash", "-c", self.functions + '\nvalid_panel_version "$1"', "test", value],
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)


class InstallerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() != 0:
            raise unittest.SkipTest("Run with sudo to test inside isolated chroots")
        cls.template_dir = tempfile.TemporaryDirectory(prefix="gopanel-installer-base-")
        cls.template = Path(cls.template_dir.name)
        for command in (
            "bash", "uname", "tar", "gzip", "sha256sum", "awk", "install", "stat",
            "cp", "mv", "mkdir", "rm", "mktemp", "cat", "chmod", "chown", "id",
            "date", "sleep", "getent", "groupadd", "useradd", "userdel", "groupdel", "flock", "nologin",
            "touch", "visudo", "grep", "sync", "readlink",
        ):
            copy_executable(cls.template, command)
        # The installer intentionally uses /bin/bash and /usr/bin/sudo.
        if not (cls.template / "bin/bash").exists():
            (cls.template / "bin").mkdir(exist_ok=True)
            shutil.copy2(shutil.which("bash"), cls.template / "bin/bash")
        for directory in ("run/systemd/system", "tmp", "dev", "etc/sudoers.d"):
            (cls.template / directory).mkdir(parents=True, exist_ok=True)
        write(cls.template, "/dev/null", "", 0o666)
        write(cls.template, "/etc/passwd", "root:x:0:0:root:/root:/bin/bash\n")
        write(cls.template, "/etc/group", "root:x:0:\n")
        write(cls.template, "/etc/shadow", "root:!:20000:0:99999:7:::\n", 0o600)
        write(cls.template, "/etc/gshadow", "root:!::\n", 0o600)
        write(cls.template, "/etc/nsswitch.conf", "passwd: files\ngroup: files\nshadow: files\n")
        write(cls.template, "/etc/sudoers", "root ALL=(ALL:ALL) ALL\n@includedir /etc/sudoers.d\n", 0o440)
        write(cls.template, "/usr/bin/sudo", SUDO, 0o755)
        write(cls.template, "/usr/bin/systemctl", SYSTEMCTL, 0o755)
        write(cls.template, "/usr/bin/vnstat", '#!/bin/bash\nprintf "vnStat 2.13\\n"\n', 0o755)
        write(cls.template, "/usr/bin/curl", """#!/bin/bash
while (($#)); do
  case "$1" in
    https://*) url="$1"; shift ;;
    -o) output="$2"; shift 2 ;;
    *) shift ;;
  esac
done
printf '%s\\n' "$url" >> /run/downloads.log
[[ ! -f /run/fail-download ]] || exit 22
if [[ "$url" == https://github.com/azpanel/lnmp-gopanel/releases/latest ]]; then
  if [[ -f /run/latest-url ]]; then cat /run/latest-url
  else printf 'https://github.com/azpanel/lnmp-gopanel/releases/tag/v0.1.0'; fi
  exit 0
fi
if [[ "$url" == https://keyserver.ubuntu.com/* ]]; then
  printf '%s\\n' 'test PPA signing key' > "$output"
  exit 0
fi
cp "/tmp/${url##*/}" "$output"
""", 0o755)
        write(cls.template, "/etc/os-release", 'ID=debian\nVERSION_ID="12"\n')
        write(cls.template, "/usr/bin/apt-get", """#!/bin/bash
printf '%s\\n' "$*" >> /run/apt.log
[[ ! -f /run/fail-apt ]] || exit 1
if [[ "$1" == install && " $* " == *' vnstat '* ]]; then
  printf '#!/bin/bash\\nprintf "vnStat 2.13\\\\n"\\n' > /usr/bin/vnstat
  chmod 0755 /usr/bin/vnstat
fi
if [[ "$1" == install && " $* " == *' chromium '* ]]; then
  printf '#!/bin/bash\\nexit 0\\n' > /usr/bin/chromium
  chmod 0755 /usr/bin/chromium
  mkdir -p /usr/lib/chromium
  cp /usr/bin/chromium /usr/lib/chromium/chromium
fi
""", 0o755)
        write(cls.template, "/usr/sbin/apparmor_parser", """#!/bin/bash
printf '%s\\n' "$*" >> /run/apparmor.log
[[ ! -f /run/fail-apparmor ]]
""", 0o755)
        write(cls.template, "/run/panel.pid", "4242\n")
        write(cls.template, "/proc/4242/status", "Uid:\t999\t999\t999\t999\nNoNewPrivs:\t0\nSeccomp:\t2\n")
        write(cls.template, "/proc/self/cgroup", "0::/test-installer.scope\n")
        write(cls.template, "/proc/4242/cgroup", "0::/system.slice/lnmp-gopanel.service\n")
        write(cls.template, "/proc/4242/comm", "lnmp-gopanel\n")
        shutil.copy2(PROJECT / "install.sh", cls.template / "install.sh")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "template_dir"):
            cls.template_dir.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="gopanel-installer-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "root"
        shutil.copytree(self.template, self.root)
        self.archive = self.root / "tmp" / ASSET
        self.package()

    def package(self, extra=None, omit=None, panel=PANEL, version="v0.1.0"):
        panel = panel.replace("v0.1.0", version)
        files = {
            "bin/lnmp-gopanel": panel,
            "bin/lnmp-gopanel-control": HELPER,
            "bin/lnmp-gopanel-password-check": "#!/bin/sh\nexit 0\n",
            "deploy/lnmp-gopanel.service": (PROJECT / "deploy/lnmp-gopanel.service").read_text(),
            "deploy/lnmp-gopanel.sudoers": (PROJECT / "deploy/lnmp-gopanel.sudoers").read_text(),
            "deploy/lnmp-gopanel-backups.cron": (PROJECT / "deploy/lnmp-gopanel-backups.cron").read_text(),
            "install.sh": (PROJECT / "install.sh").read_text(),
            "VERSION": version + "\n",
        }
        if omit:
            del files[omit]
        with tarfile.open(self.archive, "w:gz") as archive:
            for name, content in files.items():
                entry = tarfile.TarInfo("lnmp-gopanel/" + name)
                data = content.encode()
                entry.size = len(data)
                entry.mode = 0o755 if name.startswith("bin/") else 0o644
                archive.addfile(entry, io.BytesIO(data))
            if extra:
                archive.addfile(extra, io.BytesIO(b""))
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.archive.with_suffix(self.archive.suffix + ".sha256").write_text(f"{digest}  {ASSET}\n")

    def run_installer(self, *options, success=True, automatic_tls=True):
        if automatic_tls and "--tls-mode" not in options and "--certificate-dir" not in options:
            options = (*options, "--tls-mode", "self-signed")
        result = subprocess.run(
            ["chroot", str(self.root), "/bin/bash", "/install.sh", "--archive", f"/tmp/{ASSET}", *options],
            input="installer-test-password\n", text=True, capture_output=True, timeout=20,
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def run_script(self, *options, input_text="", success=True, terminal=False):
        command = ["chroot", str(self.root), "/bin/bash", "/install.sh", *options]
        if terminal:
            master, slave = pty.openpty()
            try:
                process = subprocess.Popen(command, stdin=slave, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
                os.close(slave)
                slave = None
                os.write(master, input_text.encode())
                stdout, stderr = process.communicate(timeout=20)
                result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            finally:
                os.close(master)
                if slave is not None:
                    os.close(slave)
        else:
            result = subprocess.run(command, input=input_text, text=True,
                                    capture_output=True, timeout=20)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_management_menu_install_update_and_exit(self):
        result = self.run_script(input_text="9\n0\n", terminal=True)
        self.assertIn("从 GitHub Release 更新", result.stdout)
        self.assertFalse((self.root / "run/downloads.log").exists())
        self.run_script(input_text="1\n1\ninstaller-test-password\nn\n", terminal=True)
        self.assertTrue((self.root / "etc/lnmp-gopanel/config.yaml").exists())
        self.run_script(input_text="2\nn\n", terminal=True)
        self.assertIn("/releases/latest", (self.root / "run/downloads.log").read_text())

    def test_update_downloads_release_and_preserves_data(self):
        previous = self.old_installation(https=True)
        state = write(self.root, "/var/lib/lnmp-gopanel/screenshot-settings.json", "saved state", 0o600)
        for options, suffix, version in (((), "download/v0.1.0", "v0.1.0"), (("--version", "v1.2.3"), "download/v1.2.3", "v1.2.3")):
            with self.subTest(options=options):
                self.package(version=version)
                self.run_script("--update", *options)
                for target in TARGETS[4:8]:
                    self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
                self.assertEqual(state.read_text(), "saved state")
                downloads = (self.root / "run/downloads.log").read_text().splitlines()
                base = f"https://github.com/azpanel/lnmp-gopanel/releases/{suffix}/{ASSET}"
                self.assertEqual(downloads[-2:], [base, base + ".sha256"])

    def set_installed_version(self, version):
        write(self.root, TARGETS[0], PANEL.replace("v0.1.0", version), 0o755)

    def test_same_version_skips_assets_backups_files_and_restarts(self):
        previous = self.old_installation(https=True)
        self.set_installed_version("v0.1.0")
        previous[TARGETS[0]] = (self.root / TARGETS[0].lstrip("/")).read_bytes()
        result = self.run_script("--update")
        self.assertIn("当前已是目标版本", result.stdout)
        self.assert_previous_files(previous)
        self.assertEqual((self.root / "run/downloads.log").read_text().splitlines(),
                         ["https://github.com/azpanel/lnmp-gopanel/releases/latest"])
        self.assertFalse((self.root / "var/backups/lnmp-gopanel").exists())
        self.assert_no_panel_stop()
        self.assertFalse((self.root / "run/helper.log").exists())

    def test_downgrade_requires_force_and_force_reinstalls_identical_version(self):
        self.old_installation(https=True)
        for current in ("v0.2.0", "v0.1.0"):
            with self.subTest(current=current):
                self.set_installed_version(current)
                if current == "v0.2.0":
                    result = self.run_script("--update", success=False)
                    self.assertIn("拒绝降级", result.stderr)
                    self.assert_no_panel_stop()
                result = self.run_script("--update", "--force")
                self.assertIn("Installation complete", result.stdout)

    def test_unknown_version_requires_confirmation_or_explicit_force(self):
        self.old_installation(https=True)
        legacy = PANEL.replace('if [[ "$1" == --version ]];', 'if [[ "$1" == --unsupported-version ]];')
        for version in (None, "dev-123abc", "v01.2.3", "invalid"):
            with self.subTest(version=version):
                write(self.root, TARGETS[0], legacy if version is None else PANEL.replace("v0.1.0", version), 0o755)
                before = (self.root / TARGETS[0].lstrip("/")).read_bytes()
                result = self.run_script("--update", success=False)
                self.assertIn("无终端更新需显式使用 --force", result.stderr)
                result = self.run_script("--update", input_text="n\n", terminal=True)
                self.assertIn("已取消更新", result.stdout)
                self.assertEqual((self.root / TARGETS[0].lstrip("/")).read_bytes(), before)
                self.assertFalse((self.root / "var/backups/lnmp-gopanel").exists())
                self.assert_no_panel_stop()
        result = self.run_script("--update", input_text="y\nn\n", terminal=True)
        self.assertIn("Installation complete", result.stdout)
        write(self.root, TARGETS[0], legacy, 0o755)
        self.run_script("--update", "--force", "--auto-update", "keep")

    def test_latest_url_and_package_version_must_match_target(self):
        previous = self.old_installation(https=True)
        for url in ("https://example.com/tag/v0.1.0", "https://github.com/azpanel/lnmp-gopanel/releases/tag/v0.1.0-rc.1",
                    "https://github.com/azpanel/lnmp-gopanel/releases/tag/v01.2.3"):
            write(self.root, "/run/latest-url", url)
            self.run_script("--update", success=False)
            self.assert_previous_files(previous)
        (self.root / "run/latest-url").unlink()
        result = self.run_script("--update", "--version", "v0.2.0", success=False)
        self.assertIn("Package version does not match release tag", result.stderr)
        self.assert_previous_files(previous)
        self.assert_no_panel_stop()

    def test_check_validates_same_version_without_installation_or_prompt(self):
        previous = self.old_installation(https=True)
        self.set_installed_version("v0.1.0")
        previous[TARGETS[0]] = (self.root / TARGETS[0].lstrip("/")).read_bytes()
        result = self.run_script("--update", "--check", "--auto-update", "enable", terminal=True)
        self.assertIn("Validated package", result.stdout)
        self.assertNotIn("是否启用", result.stderr)
        self.assert_previous_files(previous)
        self.assertFalse((self.root / "run/update.enabled").exists())
        self.assert_no_panel_stop()
        self.assertEqual(len((self.root / "run/downloads.log").read_text().splitlines()), 3)

    def test_auto_update_prompt_defaults_off_and_same_version_can_enable(self):
        self.run_installer("--password-stdin")
        result = self.run_script("--update", input_text="\n", terminal=True)
        self.assertIn("是否启用自动更新", result.stderr)
        self.assertFalse((self.root / "run/update.enabled").exists())
        result = self.run_script("--update", input_text="y\n", terminal=True)
        self.assertIn("03:00", result.stdout)
        self.assertTrue((self.root / "run/update.enabled").exists())
        result = self.run_script("--update", terminal=True)
        self.assertIn("自动更新已启用", result.stdout)
        self.assertNotIn("是否启用", result.stderr)

    def test_auto_update_noninteractive_configuration_is_independent(self):
        self.run_installer("--password-stdin")
        (self.root / "run/systemctl.log").write_text("")
        self.run_script("--configure-auto-update", "--auto-update", "enable")
        self.assertTrue((self.root / "run/update.enabled").exists())
        self.run_script("--configure-auto-update", "--auto-update", "keep")
        self.assertTrue((self.root / "run/update.enabled").exists())
        self.run_script("--configure-auto-update", "--auto-update", "disable")
        self.assertFalse((self.root / "run/update.enabled").exists())
        self.assertFalse((self.root / "run/downloads.log").exists())
        log = (self.root / "run/systemctl.log").read_text()
        self.assertNotIn("restart lnmp-gopanel\n", log)
        self.assertNotIn("stop lnmp-gopanel\n", log)
        self.assertIn("enable --now lnmp-gopanel-update.timer", log)

    def test_auto_update_no_start_and_keep_never_prompt_or_enable(self):
        self.run_installer("--password-stdin")
        for options in (("--no-start",), ("--auto-update", "keep"), ()):
            result = self.run_script("--update", *options, terminal=bool(options))
            self.assertNotIn("是否启用自动更新", result.stderr)
            self.assertFalse((self.root / "run/update.enabled").exists())

    def test_auto_update_failure_does_not_roll_back_successful_upgrade(self):
        self.old_installation(https=True)
        write(self.root, "/run/fail-auto-update", "")
        result = self.run_script("--update", "--auto-update", "enable", success=False)
        self.assertIn("面板已安装成功", result.stderr)
        self.assertEqual((self.root / TARGETS[0].lstrip("/")).read_text(), PANEL)
        self.assertFalse((self.root / "var/backups/lnmp-gopanel/pending").exists())
        self.assertTrue((self.root / "run/panel.active").exists())

    def test_timer_uses_guarded_noninteractive_update_and_newer_release_only(self):
        self.run_installer("--password-stdin", "--auto-update", "enable")
        timer = (self.root / TARGETS[12].lstrip("/")).read_text()
        service = (self.root / TARGETS[11].lstrip("/")).read_text()
        self.assertIn("OnCalendar=*-*-* 03:00:00", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("User=root", service)
        self.assertIn("StandardInput=null", service)
        self.assertIn("--update --auto-update keep", service)
        self.assertNotIn("--force", service)
        command = ["chroot", str(self.root), "/bin/bash", TARGETS[10], "--update", "--auto-update", "keep"]
        result = subprocess.run(command, input="", text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("当前已是目标版本", result.stdout)
        self.package(version="v0.1.1")
        write(self.root, "/run/latest-url", "https://github.com/azpanel/lnmp-gopanel/releases/tag/v0.1.1")
        result = subprocess.run(command, input="", text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Installation complete", result.stdout)
        self.assertTrue((self.root / "run/update.enabled").exists())
        self.assertNotIn("是否", result.stderr)
        self.assertEqual((self.root / TARGETS[0].lstrip("/")).read_text(), PANEL.replace("v0.1.0", "v0.1.1"))
        write(self.root, "/run/fail-download", "")
        before = (self.root / TARGETS[0].lstrip("/")).read_bytes()
        result = subprocess.run(command, input="", text=True, capture_output=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / TARGETS[0].lstrip("/")).read_bytes(), before)
        self.assertTrue((self.root / "run/update.enabled").exists())

    def test_scheduled_update_rejects_unknown_versions_and_existing_lock(self):
        self.run_installer("--password-stdin", "--auto-update", "enable")
        self.set_installed_version("dev-unknown")
        before = (self.root / TARGETS[0].lstrip("/")).read_bytes()
        result = self.run_script("--update", "--auto-update", "keep", success=False)
        self.assertIn("无终端更新需显式使用 --force", result.stderr)
        self.assertEqual((self.root / TARGETS[0].lstrip("/")).read_bytes(), before)
        log = self.root / "run/downloads.log"
        log.unlink()
        with (self.root / "run/lnmp-gopanel-install.lock").open("w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.run_script("--update", "--auto-update", "keep", success=False)
        self.assertFalse(log.exists())
        self.assertEqual((self.root / TARGETS[0].lstrip("/")).read_bytes(), before)
        self.assertTrue((self.root / "run/update.enabled").exists())

    def test_auto_update_configuration_menu_can_disable_without_reinstalling(self):
        self.run_installer("--password-stdin", "--auto-update", "enable")
        result = self.run_script(input_text="6\ny\n", terminal=True)
        self.assertIn("是否关闭自动更新", result.stderr)
        self.assertFalse((self.root / "run/update.enabled").exists())
        self.assertFalse((self.root / "run/downloads.log").exists())

    def test_package_version_query_must_match_manifest_and_include_installer(self):
        self.package(panel=PANEL.replace("v0.1.0", "v9.9.9"))
        result = self.run_installer("--check", success=False)
        self.assertIn("Package VERSION does not match the panel binary", result.stderr)
        self.package(omit="install.sh")
        result = self.run_installer("--check", success=False)
        self.assertIn("Package is missing install.sh", result.stderr)
        self.assertFalse((self.root / "run/systemctl.log").exists())

    def test_uninstall_stops_auto_updates_and_removes_timer_state(self):
        self.run_installer("--password-stdin", "--auto-update", "enable")
        extra = ("/etc/systemd/system/lnmp-gopanel-update.service.d/override.conf",
                 "/etc/systemd/system/lnmp-gopanel-update.timer.d/override.conf",
                 "/var/lib/systemd/timers/stamp-lnmp-gopanel-update.timer")
        for path in extra:
            write(self.root, path, "managed update state")
        self.run_script("--uninstall", "--yes")
        for path in TARGETS[10:] + extra:
            self.assertFalse((self.root / path.lstrip("/")).exists(), path)
        self.assertFalse((self.root / "run/update.enabled").exists())
        log = (self.root / "run/systemctl.log").read_text()
        self.assertIn("disable --now lnmp-gopanel-update.timer", log)
        self.assertIn("stop lnmp-gopanel-update.service", log)

    def test_legacy_downgrade_disables_auto_update(self):
        self.run_installer("--password-stdin", "--auto-update", "enable")
        legacy = PANEL.replace('if [[ "$1" == --version ]];', 'if [[ "$1" == --unsupported-version ]];')
        self.package(panel=legacy)
        result = self.run_script("--update", "--force")
        self.assertIn("已关闭自动更新", result.stdout)
        self.assertFalse((self.root / "run/update.enabled").exists())
        self.run_script("--configure-auto-update", "--auto-update", "enable", success=False)

    def test_new_update_files_are_restored_after_interrupted_installation(self):
        previous = self.old_installation(https=True)
        for target in TARGETS[10:]:
            with self.subTest(target=target):
                self.arm_interruption(target)
                self.assertEqual(self.run_installer(success=False).returncode, -9)
                self.run_script("--recover")
                self.assert_previous_files(previous)

    def test_legacy_ten_file_transaction_preserves_unrecorded_update_files(self):
        self.old_installation(https=True)
        self.arm_interruption(TARGETS[0])
        self.run_installer(success=False)
        transaction = self.pending_transaction()
        record = transaction / "transaction"
        legacy = record.read_text().splitlines()[:13]
        legacy[0] = "lnmp-gopanel-transaction-v3"
        record.write_text("\n".join(legacy) + "\n")
        for index in range(10, 13):
            (transaction / str(index)).unlink()
        files = [write(self.root, target, "unrecorded\n") for target in TARGETS[10:]]
        self.run_script("--recover")
        for path in files:
            self.assertEqual(path.read_text(), "unrecorded\n")

    def test_update_requires_complete_installation(self):
        result = self.run_script("--update", success=False)
        self.assertIn("No complete panel installation", result.stderr)
        self.assertFalse((self.root / "run/downloads.log").exists())
        write(self.root, "/etc/lnmp-gopanel/config.yaml", "incomplete")
        self.run_script("--update", success=False)
        self.assertFalse((self.root / "run/downloads.log").exists())

    def panel_cgroup_process(self, name, group=None, executable=None):
        panel_group = "/system.slice/lnmp-gopanel.service"
        write(self.root, "/run/panel.cgroup", panel_group + "\n")
        write(self.root, "/proc/4343/cgroup", group or "0::" + panel_group + "\n")
        write(self.root, "/proc/4343/comm", name + "\n")
        link = self.root / "proc/4343/exe"
        link.unlink(missing_ok=True)
        if executable:
            link.symlink_to(executable)

    def assert_no_panel_stop(self):
        log = self.root / "run/systemctl.log"
        operations = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(line.startswith(("stop ", "restart ")) for line in operations), operations)
        self.assertTrue((self.root / "run/panel.active").exists())

    def test_legacy_service_cgroup_blocks_upgrade_before_any_replacement(self):
        previous = self.old_installation(https=True)
        for name, group, executable in (
            ("php-fpm", None, None),
            ("nginx", "0::/system.slice/lnmp-gopanel.service/children\n", None),
            ("mariadbd", "9:memory:/unrelated\n1:name=systemd:/system.slice/lnmp-gopanel.service\n", None),
            ("mysqld_safe", None, None),
            ("redis-server", None, None),
            ("renamed-master", None, "/usr/local/php/sbin/php-fpm (deleted)"),
        ):
            with self.subTest(name=name):
                self.panel_cgroup_process(name, group, executable)
                result = self.run_script("--update", success=False)
                self.assertIn("发现业务进程仍属于面板控制组", result.stderr)
                self.assertIn("PID=4343", result.stderr)
                self.assertIn("仅 reload 不会迁移", result.stderr)
                self.assert_previous_files(previous)
                self.assertFalse((self.root / "var/backups/lnmp-gopanel/pending").exists())
                self.assertFalse((self.root / "run/helper.log").exists())
                self.assert_no_panel_stop()
        self.run_installer("--no-start", automatic_tls=False, success=False)
        self.assert_previous_files(previous)
        self.assert_no_panel_stop()

    def test_independent_services_and_normal_panel_children_allow_upgrade(self):
        self.old_installation(https=True)
        for pid, name, group in (
            (4343, "php-fpm", "/system.slice/lnmp-gopanel-managed-php-fpm-test.scope"),
            (4344, "nginx", "/system.slice/nginx.service"),
            (4345, "mariadbd", "/system.slice/lnmp-gopanel.service-other"),
            (4346, "chromium", "/system.slice/lnmp-gopanel.service/browser"),
            (4347, "lnmp-gopanel-co", "/system.slice/lnmp-gopanel.service"),
        ):
            write(self.root, f"/proc/{pid}/cgroup", "0::" + group + "\n")
            write(self.root, f"/proc/{pid}/comm", name + "\n")
        write(self.root, "/run/panel.cgroup", "/system.slice/lnmp-gopanel.service\n")
        self.run_installer(automatic_tls=False)
        self.assertIn("restart lnmp-gopanel", (self.root / "run/systemctl.log").read_text())

    def test_unverifiable_cgroup_blocks_upgrade_without_rollback(self):
        previous = self.old_installation(https=True)
        write(self.root, "/run/fail-cgroup-check", "")
        result = self.run_script("--update", success=False)
        self.assertIn("无法检查面板控制组", result.stderr)
        (self.root / "run/fail-cgroup-check").unlink()
        self.panel_cgroup_process("php-fpm")
        (self.root / "proc/4343/cgroup").unlink()
        result = self.run_script("--update", success=False)
        self.assertIn("无法读取进程控制组", result.stderr)
        (self.root / "proc/4343").rename(self.root / "proc/exited-process")
        write(self.root, "/proc/4242/cgroup", "0::/different-namespace\n")
        result = self.run_script("--update", success=False)
        self.assertIn("面板主进程与 systemd 控制组记录不一致", result.stderr)
        self.assert_previous_files(previous)
        self.assert_no_panel_stop()
        self.assertFalse((self.root / "var/backups/lnmp-gopanel/pending").exists())

    def test_legacy_service_blocks_recovery_and_preserves_retry_state(self):
        previous = self.old_installation(https=True)
        self.arm_interruption(TARGETS[1])
        self.assertEqual(self.run_installer(automatic_tls=False, success=False).returncode, -9)
        transaction = self.pending_transaction()
        interrupted = {p: (self.root / p.lstrip("/")).read_bytes() for p in TARGETS}
        self.panel_cgroup_process("php-fpm")
        result = self.run_script("--recover", success=False)
        self.assertIn("发现业务进程仍属于面板控制组", result.stderr)
        self.assert_previous_files(interrupted)
        self.assertEqual((transaction / "status").read_text(), "pending\n")
        self.assertTrue((transaction.parent / "pending").exists())
        self.assert_no_panel_stop()
        self.panel_cgroup_process("php-fpm", "0::/system.slice/independent.scope\n")
        self.run_script("--recover")
        self.assert_previous_files(previous)
        self.assertFalse((transaction.parent / "pending").exists())

    def test_service_appearing_during_upgrade_blocks_restart_and_rollback_stop(self):
        self.old_installation(https=True)
        self.hook_command("mv", r'''
if [[ "${@: -1}" == /usr/local/libexec/lnmp-gopanel-control ]]; then
  printf '/system.slice/lnmp-gopanel.service\n' > /run/panel.cgroup
  mkdir -p /proc/4343
  printf '0::/system.slice/lnmp-gopanel.service\n' > /proc/4343/cgroup
  printf 'php-fpm\n' > /proc/4343/comm
fi
''')
        result = self.run_installer(automatic_tls=False, success=False)
        self.assertIn("面板重启已中止", result.stderr)
        self.assertIn("恢复未完成", result.stderr)
        self.assertEqual(self.pending_transaction().joinpath("status").read_text(), "pending\n")
        self.assert_no_panel_stop()

    def test_legacy_service_blocks_other_installer_stop_paths(self):
        previous = self.old_installation(https=True)
        write(self.root, "/usr/local/bin/lnmp-gopanel", PANEL, 0o755)
        previous[TARGETS[0]] = PANEL.encode()
        self.panel_cgroup_process("php-fpm")
        for args, terminal in (
            (("--uninstall", "--yes"), False),
            (("--reset-password", "--password-stdin"), False),
            (("--configure-metrics",), True),
        ):
            with self.subTest(args=args):
                result = self.run_script(*args, terminal=terminal, success=False)
                self.assertIn("发现业务进程仍属于面板控制组", result.stderr)
                self.assert_previous_files(previous)
                self.assert_no_panel_stop()

    def test_update_failures_preserve_installation(self):
        previous = self.old_installation(https=True)
        for failure in ("download", "checksum", "restart"):
            with self.subTest(failure=failure):
                if failure == "checksum":
                    self.archive.with_suffix(self.archive.suffix + ".sha256").write_text(f"{'0' * 64}  {ASSET}\n")
                else:
                    write(self.root, f"/run/fail-{failure}", "")
                self.run_script("--update", success=False)
                for target, content in previous.items():
                    self.assertEqual((self.root / target.lstrip("/")).read_bytes(), content)
                if failure == "checksum":
                    self.package()
                else:
                    (self.root / f"run/fail-{failure}").unlink()

    def test_uninstall_cleans_panel_only_and_is_repeatable(self):
        self.old_installation(https=True)
        for path in ("/etc/systemd/system/lnmp-gopanel.service.d/override.conf",
                     "/var/lib/lnmp-gopanel/screenshots.key", "/var/backups/lnmp-gopanel/old/manifest"):
            write(self.root, path, "panel data")
        preserved = [write(self.root, path, "keep") for path in (
            "/home/wwwroot/site/index.html", "/var/lib/mysql/database", "/usr/local/nginx/conf/ssl/site/privkey.pem",
            "/usr/local/nginx/conf/vhost/site.conf", "/usr/local/nginx/conf/gopanel-sites/site.conf.json",
            "/usr/local/nginx/conf/gopanel-auth/site.htpasswd",
            "/usr/local/nginx/conf/ssl/gopanel/site/privkey.pem", "/usr/local/nginx/conf/gopanel-acme/.well-known/acme-challenge/token",
            "/root/.acme.sh/gopanel-certs/site_ecc/site.key", "/etc/cron.d/lnmp-gopanel-acme",
            "/usr/local/acme.sh/acme.sh", "/usr/local/acme.sh/account.conf", "/usr/local/acme.sh/gopanel-certs/site_ecc/site.key",
            "/etc/systemd/system/nginx.service", "/usr/bin/chromium", "/custom/screenshots/state")]
        # Neither sudo nor tar/curl is required for uninstall.
        for path in ("usr/bin/sudo", "usr/bin/curl"):
            (self.root / path).unlink()
        self.run_script("--uninstall", "--yes")
        for path in TARGETS + ("/etc/lnmp-gopanel", "/var/lib/lnmp-gopanel",
                               "/var/backups/lnmp-gopanel", "/etc/systemd/system/lnmp-gopanel.service.d"):
            self.assertFalse((self.root / path.lstrip("/")).exists(), path)
        for path in preserved:
            self.assertEqual(path.read_text(), "keep")
        self.assertNotIn("lnmp-panel:", (self.root / "etc/passwd").read_text())
        self.assertNotIn("lnmp-panel:", (self.root / "etc/group").read_text())
        self.assertFalse((self.root / "run/panel.active").exists())
        self.assertFalse((self.root / "run/panel.enabled").exists())
        self.run_script("--uninstall", "--yes")

    def test_uninstall_confirmation_and_cancel(self):
        previous = self.old_installation(https=True)
        self.run_script("--uninstall", success=False)
        result = self.run_script(input_text="3\nno\n", terminal=True)
        self.assertIn("已取消卸载", result.stdout)
        for path, content in previous.items():
            self.assertEqual((self.root / path.lstrip("/")).read_bytes(), content)
        self.run_script(input_text="3\nyes\n", terminal=True)
        self.assertFalse((self.root / "etc/lnmp-gopanel").exists())

    def test_uninstall_removes_leaf_symlinks_without_following_them(self):
        self.old_installation(https=True)
        preserved = write(self.root, "/external/state/keep", "keep")
        (self.root / "var/lib").mkdir(parents=True, exist_ok=True)
        (self.root / "var/lib/lnmp-gopanel").symlink_to("/external/state")
        (self.root / "etc/lnmp-gopanel/external").symlink_to("/external/state")
        self.run_script("--uninstall", "--yes")
        self.assertEqual(preserved.read_text(), "keep")
        self.assertFalse((self.root / "var/lib/lnmp-gopanel").is_symlink())

    def test_uninstall_rejects_symlink_parents_and_stop_failures(self):
        previous = self.old_installation(https=True)
        (self.root / "var").mkdir(exist_ok=True)
        (self.root / "var/lib").symlink_to("/external")
        result = self.run_script("--uninstall", "--yes", success=False)
        self.assertIn("Refusing a symlink parent", result.stderr)
        (self.root / "var/lib").unlink()
        write(self.root, "/run/fail-stop", "")
        result = self.run_script("--uninstall", "--yes", success=False)
        self.assertIn("Cannot stop panel", result.stderr)
        for path, content in previous.items():
            self.assertEqual((self.root / path.lstrip("/")).read_bytes(), content)

    def test_management_operations_share_a_lock(self):
        lock = self.root / "run/lnmp-gopanel-install.lock"
        with lock.open("w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for options in (("--install",), ("--update",), ("--recover",), ("--uninstall", "--yes"), ("--reset-password", "--password-stdin"), ("--configure-metrics",), ("--configure-auto-update",)):
                with self.subTest(options=options):
                    result = self.run_script(*options, success=False)
                    self.assertIn("Another panel installation, update, recovery, uninstall, password reset or metrics setup", result.stderr)
        self.assertFalse((self.root / "run/downloads.log").exists())
        self.assertFalse((self.root / "run/systemctl.log").exists())

    def test_uninstall_reports_account_cleanup_failure(self):
        self.old_installation(https=True)
        write(self.root, "/usr/sbin/userdel", "#!/bin/bash\nexit 1\n", 0o755)
        result = self.run_script("--uninstall", "--yes", success=False)
        self.assertIn("Cannot remove lnmp-panel account; uninstall is incomplete", result.stderr)
        self.assertNotIn("面板已完全卸载", result.stdout)

    def test_management_options_reject_conflicts(self):
        for options in (("--update", "--uninstall"), ("--uninstall", "--check"),
                        ("--uninstall", "--archive", "/tmp/test"), ("--yes",),
                        ("--update", "--archive", "/tmp/test")):
            with self.subTest(options=options):
                self.run_script(*options, success=False)
        self.assertFalse((self.root / "run/systemctl.log").exists())

    def hook_command(self, command, body):
        """Inject faults only in the disposable chroot, never in production code."""
        executable = self.root / shutil.which(command).lstrip("/")
        real = executable.with_name(executable.name + ".real")
        if not real.exists():
            executable.rename(real)
        program = "/" + str(real.relative_to(self.root))
        write(self.root, "/" + str(executable.relative_to(self.root)),
              '#!/bin/bash\nreal="' + program + '"\n' + body + '\nexec "$real" "$@"\n', 0o755)
        installer = self.root / "install.sh"
        content = installer.read_text()
        if "/run/test-installer.pid" not in content:
            installer.write_text(content.replace("set -Eeuo pipefail", "set -Eeuo pipefail\nprintf '%s\\n' \"$$\" > /run/test-installer.pid", 1))

    def arm_interruption(self, target):
        write(self.root, "/run/kill-after-move", target)
        self.hook_command("mv", r'''
"$real" "$@" || exit $?
if [[ -f /run/kill-after-move && "${@: -1}" == "$(cat /run/kill-after-move)" ]]; then
  rm /run/kill-after-move
  kill -KILL "$(cat /run/test-installer.pid)"
fi
exit 0
''')

    def pending_transaction(self):
        base = self.root / "var/backups/lnmp-gopanel"
        return base / (base / "pending").read_text().strip()

    def assert_previous_files(self, previous):
        for target, content in previous.items():
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), content, target)

    def old_installation(self, https=False):
        # Let real shadow utilities create the dedicated account inside chroot.
        subprocess.run(["chroot", str(self.root), "groupadd", "--system", "lnmp-panel"], check=True)
        subprocess.run(["chroot", str(self.root), "useradd", "--system", "--gid", "lnmp-panel", "--no-create-home", "lnmp-panel"], check=True)
        for target in TARGETS:
            if "sudoers" in target:
                content = "# previous permission configuration\n"
            else:
                content = "previous:" + target + "\n"
            write(self.root, target, content, 0o640 if target.endswith("config.yaml") else 0o644)
        write(self.root, TARGETS[0], "#!/bin/bash\nif [[ \"$1\" == --version ]]; then printf 'v0.0.0\\n'; exit 0; fi\nexit 64\n", 0o755)
        if https:
            write(self.root, "/etc/lnmp-gopanel/config.yaml", "username: previous-admin\npassword_hash: preserved-hash\ntls:\n  cert_file: /etc/lnmp-gopanel/tls/panel.crt\n  key_file: /etc/lnmp-gopanel/tls/panel.key\nlisten: 0.0.0.0:39481\n", 0o640)
        write(self.root, "/run/panel.active", "")
        write(self.root, "/run/panel.enabled", "")
        return {target: (self.root / target.lstrip("/")).read_bytes() for target in TARGETS}

    def test_fresh_install(self):
        result = self.run_installer("--password-stdin", "--username", "operator")
        self.assertNotIn("Failed to get unit file state", result.stderr)
        self.assertNotIn("Docker not installed", result.stdout)
        config = self.root / "etc/lnmp-gopanel/config.yaml"
        self.assertIn("username: operator", config.read_text())
        self.assertIn("secure_cookie: true", config.read_text())
        self.assertIn("HTTPS listener: 0.0.0.0:39481", result.stdout)
        self.assertNotIn("http://", result.stdout)
        for name in ("panel.crt", "panel.key"):
            self.assertEqual((self.root / "etc/lnmp-gopanel/tls" / name).stat().st_mode & 0o777, 0o640)
        self.assertEqual(config.stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.root / "etc/sudoers.d/lnmp-gopanel").stat().st_mode & 0o777, 0o440)
        self.assertIn(
            " /usr/local/libexec/lnmp-gopanel-control cron list, \\\n",
            (self.root / "etc/sudoers.d/lnmp-gopanel").read_text(),
        )
        for command in ("cron toggle", "logs list", "logs read", "components snapshot") + VHOST_COMMANDS + LOGGING_COMMANDS + BACKUP_COMPONENT_COMMANDS + BACKUP_POLICY_COMMANDS:
            self.assertIn(f"/usr/local/libexec/lnmp-gopanel-control {command}", (self.root / "etc/sudoers.d/lnmp-gopanel").read_text())
        self.assertTrue((self.root / "run/panel.active").exists())
        self.assertTrue((self.root / "run/panel.enabled").exists())
        self.assertTrue((self.root / "usr/local/bin/lnmp-gopanel").read_text().startswith("#!/bin/bash"))
        sudo_log = (self.root / "run/sudo.log").read_text()
        for command in ("nginx status", "docker snapshot", "components snapshot", "storage scan", "cron list", "cron toggle", "logs list", "logs read") + VHOST_COMMANDS + LOGGING_COMMANDS + BACKUP_COMPONENT_COMMANDS + BACKUP_POLICY_COMMANDS:
            self.assertIn(f"-n -u lnmp-panel -- /usr/bin/sudo -n -l -- /usr/local/libexec/lnmp-gopanel-control {command}\n", sudo_log)
        self.assertIn("-n -u lnmp-panel -- /usr/bin/sudo -n -- /usr/local/libexec/lnmp-gopanel-control docker snapshot\n", sudo_log)
        self.assertIn("-n -u lnmp-panel -- /usr/bin/sudo -n -- /usr/local/libexec/lnmp-gopanel-control components snapshot\n", sudo_log)
        self.assertNotIn('"name":"python3"', result.stdout)
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")
        self.assertIn("show lnmp-gopanel --property=MainPID --value\n", (self.root / "run/systemctl.log").read_text())

    def test_metrics_independent_command_and_menu_do_not_download_or_restart(self):
        self.run_installer("--password-stdin")
        (self.root / "run/downloads.log").unlink(missing_ok=True)
        (self.root / "run/systemctl.log").write_text("")
        before = (self.root / "etc/lnmp-gopanel/config.yaml").read_bytes()
        self.run_script("--configure-metrics", terminal=True)
        self.run_script(input_text="5\n", terminal=True)
        log = (self.root / "run/metrics.log").read_text()
        self.assertEqual(log.count("metrics configure --config /etc/lnmp-gopanel/config.yaml"), 2)
        self.assertFalse((self.root / "run/downloads.log").exists())
        self.assertNotIn("restart", (self.root / "run/systemctl.log").read_text())
        self.assertEqual((self.root / "etc/lnmp-gopanel/config.yaml").read_bytes(), before)

    def test_metrics_rejects_noninteractive_missing_old_panel_and_conflicting_flags(self):
        self.run_script("--configure-metrics", success=False)
        for options in (("--configure-metrics", "--install"), ("--configure-metrics", "--yes"),
                        ("--configure-metrics", "--password-stdin"), ("--configure-metrics", "--check"),
                        ("--configure-metrics", "--no-start"), ("--configure-metrics", "--archive", "/tmp/package")):
            self.run_script(*options, success=False)
        self.run_installer("--password-stdin")
        result = self.run_script("--configure-metrics", success=False)
        self.assertIn("交互终端", result.stderr)
        write(self.root, "/usr/local/bin/lnmp-gopanel", "#!/bin/bash\nprintf 'old panel\\n' >&2\nexit 1\n", 0o755)
        result = self.run_script("--configure-metrics", terminal=True, success=False)
        self.assertIn("请先升级面板", result.stderr)
        self.assertFalse((self.root / "run/metrics.log").exists())

    def test_metrics_optional_after_fresh_install_and_failure_does_not_undo_install(self):
        write(self.root, "/run/fail-metrics", "")
        result = self.run_script(input_text="1\n1\ninstaller-test-password\ny\n", terminal=True, success=False)
        self.assertIn("面板已安装成功，服务监控配置未完成", result.stderr)
        self.assertTrue((self.root / "usr/local/bin/lnmp-gopanel").exists())
        self.assertTrue((self.root / "etc/lnmp-gopanel/config.yaml").exists())
        self.assertTrue((self.root / "run/panel.active").exists())
        self.assertEqual((self.root / "run/metrics.log").read_text().count("metrics configure"), 1)
        (self.root / "run/fail-metrics").unlink()
        result = self.run_script(input_text="2\nn\n", terminal=True)
        self.assertNotIn("是否现在配置", result.stdout)
        self.assertEqual((self.root / "run/metrics.log").read_text().count("metrics configure"), 1)

    def test_metrics_noninteractive_and_no_start_install_do_not_prompt(self):
        result = self.run_installer("--password-stdin", "--no-start")
        self.assertNotIn("是否现在配置", result.stdout)
        self.assertFalse((self.root / "run/metrics.log").exists())

    def test_reset_password_stdin_preserves_config_and_restores_service(self):
        self.run_installer("--password-stdin")
        config = (self.root / "etc/lnmp-gopanel/config.yaml").read_bytes()
        services = (self.root / "etc/lnmp-gopanel/services.yaml").read_bytes()
        (self.root / "run/systemctl.log").write_text("")
        result = self.run_script("--reset-password", "--password-stdin", input_text="new-random-admin-password!42\n")
        self.assertIn("TOTP", result.stdout)
        self.assertEqual((self.root / "etc/lnmp-gopanel/config.yaml").read_bytes(), config)
        self.assertEqual((self.root / "etc/lnmp-gopanel/services.yaml").read_bytes(), services)
        self.assertTrue((self.root / "run/panel.active").exists())
        self.assertEqual((self.root / "var/lib/lnmp-gopanel/auth-state.json").read_text(), "reset-password-and-clear-totp\n")
        self.assertIn("stop lnmp-gopanel", (self.root / "run/systemctl.log").read_text())
        self.assertIn("restart lnmp-gopanel", (self.root / "run/systemctl.log").read_text())
        self.assertNotIn("new-random-admin-password", (self.root / "run/sudo.log").read_text())
        self.assertIn("-n -u lnmp-panel -- /usr/local/bin/lnmp-gopanel auth reset-password --config", (self.root / "run/sudo.log").read_text())
        self.assertFalse((self.root / "run/downloads.log").exists())

    def test_reset_password_keeps_stopped_service_stopped_and_menu_works(self):
        self.run_installer("--password-stdin", "--no-start")
        (self.root / "run/systemctl.log").write_text("")
        self.run_script(input_text="4\nnew-random-admin-password!42\n", terminal=True)
        self.assertFalse((self.root / "run/panel.active").exists())
        self.assertNotIn("restart", (self.root / "run/systemctl.log").read_text())

    def test_reset_password_failure_restores_running_service(self):
        self.run_installer("--password-stdin")
        state = write(self.root, "/var/lib/lnmp-gopanel/auth-state.json", "previous-state\n", 0o600)
        write(self.root, "/run/fail-password-reset", "")
        self.run_script("--reset-password", "--password-stdin", input_text="new-random-admin-password!42\n", success=False)
        self.assertTrue((self.root / "run/panel.active").exists())
        self.assertEqual(state.read_text(), "previous-state\n")
        (self.root / "run/fail-password-reset").unlink()
        self.run_script("--reset-password", "--password-stdin", input_text="weak\n", success=False)
        self.assertTrue((self.root / "run/panel.active").exists())
        self.assertEqual(state.read_text(), "previous-state\n")

    def test_reset_password_reports_saved_password_when_restart_fails(self):
        self.run_installer("--password-stdin")
        write(self.root, "/run/fail-restart", "")
        result = self.run_script("--reset-password", "--password-stdin", input_text="new-random-admin-password!42\n", success=False)
        self.assertIn("密码已重置且二步验证已清除，但面板启动失败", result.stderr)
        self.assertEqual((self.root / "var/lib/lnmp-gopanel/auth-state.json").read_text(), "reset-password-and-clear-totp\n")

    def test_reset_password_rejects_missing_old_panel_and_conflicting_flags(self):
        self.run_script("--reset-password", "--password-stdin", input_text="new-random-admin-password!42\n", success=False)
        for options in (("--reset-password", "--install"), ("--reset-password", "--yes"), ("--reset-password", "--archive", "/tmp/archive"), ("--reset-password", "--no-start")):
            self.run_script(*options, success=False)
        self.run_installer("--password-stdin")
        write(self.root, "/usr/local/bin/lnmp-gopanel", "#!/bin/bash\nprintf 'unknown auth command\\n' >&2\nexit 1\n", 0o755)
        (self.root / "run/systemctl.log").write_text("")
        result = self.run_script("--reset-password", "--password-stdin", input_text="new-random-admin-password!42\n", success=False)
        self.assertIn("update the panel first", result.stderr)
        self.assertNotIn("stop", (self.root / "run/systemctl.log").read_text())
        self.assertTrue((self.root / "run/panel.active").exists())

    def test_upgrade_preserves_credentials_and_no_start(self):
        previous = self.old_installation(https=True)
        self.run_installer("--no-start", automatic_tls=False)
        for target in TARGETS[4:8]:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        log = (self.root / "run/systemctl.log").read_text()
        self.assertNotIn("restart lnmp-gopanel", log)
        self.assertNotIn("enable lnmp-gopanel", log)
        self.assertEqual(log.count("show lnmp-gopanel.service --property=LoadState,ControlGroup,MainPID\n"), 1)
        self.assertNotIn("--property=MainPID --value", log)
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")
        self.assertTrue(list((self.root / "var/backups/lnmp-gopanel").glob("*/manifest")))

    def test_https_upgrade_adds_log_permissions_without_reading_logs(self):
        previous = self.old_installation(https=True)
        self.run_installer(automatic_tls=False)
        for target in TARGETS[4:8]:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        sudoers = (self.root / "etc/sudoers.d/lnmp-gopanel").read_text()
        sudo_log = (self.root / "run/sudo.log").read_text()
        for command in ("logs list", "logs read", "components snapshot", "backup-policies artifacts"):
            self.assertIn(f"/usr/local/libexec/lnmp-gopanel-control {command},", sudoers)
            self.assertIn(f"-n -l -- /usr/local/libexec/lnmp-gopanel-control {command}\n", sudo_log)
        # Log files are absent in this chroot. The installer must only check
        # sudo authorization, never invoke a log read or copy its output.
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")
        self.assertEqual((self.root / "usr/local/libexec/lnmp-gopanel-control").read_text(), HELPER)

    def test_php_config_upgrade_checks_permissions_without_changing_php(self):
        self.old_installation(https=True)
        self.run_installer(automatic_tls=False)
        sudoers = (self.root / "etc/sudoers.d/lnmp-gopanel").read_text()
        sudo_log = (self.root / "run/sudo.log").read_text()
        for command in ("php-config get", "php-config update"):
            self.assertIn(f"/usr/local/libexec/lnmp-gopanel-control {command},", sudoers)
            self.assertIn(f"-n -l -- /usr/local/libexec/lnmp-gopanel-control {command}\n", sudo_log)
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")

    def test_vhost_upgrade_checks_all_permissions_without_touching_sites(self):
        previous = self.old_installation(https=True)
        preserved = [write(self.root, path, "keep") for path in (
            "/usr/local/nginx/conf/vhost/site.conf", "/home/wwwroot/site/index.html",
            "/root/.acme.sh/account.conf", "/etc/cron.d/lnmp-gopanel-acme",
            "/usr/local/acme.sh/acme.sh", "/usr/local/acme.sh/account.conf", "/usr/local/acme.sh/gopanel-certs/site_ecc/site.key",
            "/usr/local/nginx/conf/ssl/gopanel/site/fullchain.pem")]
        self.run_installer(automatic_tls=False)
        for target in TARGETS[4:8]:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        sudoers = (self.root / "etc/sudoers.d/lnmp-gopanel").read_text()
        sudo_log = (self.root / "run/sudo.log").read_text()
        for command in VHOST_COMMANDS:
            self.assertIn(f"/usr/local/libexec/lnmp-gopanel-control {command}", sudoers)
            self.assertIn(f"-n -l -- /usr/local/libexec/lnmp-gopanel-control {command}\n", sudo_log)
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")
        for path in preserved:
            self.assertEqual(path.read_text(), "keep")

    def test_lnmp_install_permissions_do_not_start_an_installation(self):
        self.old_installation(https=True)
        self.run_installer(automatic_tls=False)
        sudoers = (self.root / "etc/sudoers.d/lnmp-gopanel").read_text()
        sudo_log = (self.root / "run/sudo.log").read_text()
        for command in LNMP_INSTALL_COMMANDS:
            self.assertIn(f"/usr/local/libexec/lnmp-gopanel-control {command},", sudoers)
            self.assertIn(f"-n -l -- /usr/local/libexec/lnmp-gopanel-control {command}\n", sudo_log)
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")
        self.assertFalse((self.root / "var/lib/lnmp-gopanel-install").exists())

    def test_nginx_repair_permissions_do_not_modify_nginx(self):
        previous = self.old_installation(https=True)
        pid = write(self.root, "/usr/local/nginx/logs/nginx.pid", "123\n", 0o600)
        self.run_installer(automatic_tls=False)
        sudoers = (self.root / "etc/sudoers.d/lnmp-gopanel").read_text()
        sudo_log = (self.root / "run/sudo.log").read_text()
        for command in NGINX_REPAIR_COMMANDS:
            self.assertIn(f"/usr/local/libexec/lnmp-gopanel-control {command},", sudoers)
            self.assertIn(f"-n -l -- /usr/local/libexec/lnmp-gopanel-control {command}\n", sudo_log)
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")
        self.assertEqual(pid.read_text(), "123\n")
        self.assertEqual((self.root / "etc/lnmp-gopanel/services.yaml").read_bytes(), previous["/etc/lnmp-gopanel/services.yaml"])

    def test_http_upgrade_migrates_and_preserves_credentials_and_services(self):
        previous = self.old_installation()
        self.run_installer()
        config = (self.root / "etc/lnmp-gopanel/config.yaml").read_bytes()
        self.assertIn(previous[TARGETS[4]], config)
        self.assertIn(b"tls:", config)
        self.assertIn(b"listen: 0.0.0.0:39481", config)
        self.assertEqual((self.root / TARGETS[5].lstrip("/")).read_bytes(), previous[TARGETS[5]])

    def test_existing_certificate_selection(self):
        directory = "/usr/local/nginx/conf/ssl/example.com"
        write(self.root, directory + "/fullchain.pem", "existing cert\n")
        key = write(self.root, directory + "/privkey.pem", "existing key\n", 0o600)
        self.run_installer("--password-stdin", "--certificate-dir", directory)
        self.assertEqual((self.root / "etc/lnmp-gopanel/tls/panel.crt").read_text(), "existing cert\n")
        self.assertEqual((self.root / "etc/lnmp-gopanel/tls/panel.key").read_text(), "existing key\n")
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)

    def test_interactive_certificate_menu(self):
        directory = "/usr/local/nginx/conf/ssl/example.com"
        write(self.root, directory + "/fullchain.pem", "existing cert\n")
        write(self.root, directory + "/privkey.pem", "existing key\n")
        master, slave = pty.openpty()
        try:
            process = subprocess.Popen(
                ["chroot", str(self.root), "/bin/bash", "/install.sh", "--archive", f"/tmp/{ASSET}", "--password-stdin"],
                stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            os.close(slave)
            slave = None
            os.write(master, b"2\n1\ninstaller-test-password\nn\n")
            stdout, stderr = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, stdout + stderr)
            self.assertIn("自动生成自签名证书", stdout)
            self.assertIn(directory, stdout)
            self.assertEqual((self.root / "etc/lnmp-gopanel/tls/panel.crt").read_text(), "existing cert\n")
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)

    def test_noninteractive_certificate_choice_is_required(self):
        result = self.run_installer("--password-stdin", success=False, automatic_tls=False)
        self.assertIn("Certificate selection needs a terminal", result.stderr)
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())

    def test_no_usable_existing_certificate_fails_before_mutation(self):
        result = self.run_installer("--password-stdin", "--tls-mode", "existing", success=False)
        self.assertIn("No valid certificate/key pairs", result.stderr)
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())

    def test_certificate_outside_scanned_directories_is_rejected(self):
        directory = "/usr/local/nginx/conf/ssl/example.com"
        write(self.root, directory + "/fullchain.pem", "existing cert\n")
        write(self.root, directory + "/privkey.pem", "existing key\n")
        result = self.run_installer("--password-stdin", "--certificate-dir", "/other/cert", success=False)
        self.assertIn("not a usable scanned directory", result.stderr)
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())

    def test_tls_readability_failure_restores_previous_files(self):
        previous = self.old_installation()
        write(self.root, "/run/fail-tls-check", "")
        result = self.run_installer(success=False)
        self.assertIn("Panel account cannot read a valid HTTPS certificate", result.stderr)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])

    def test_missing_helper_permissions_rolls_back(self):
        previous = self.old_installation()
        for command in ("nginx status", "docker snapshot", "components snapshot", "storage scan", "cron list", "cron toggle", "logs list", "logs read") + VHOST_COMMANDS + LNMP_INSTALL_COMMANDS + NGINX_REPAIR_COMMANDS + LOGGING_COMMANDS + BACKUP_COMPONENT_COMMANDS + BACKUP_POLICY_COMMANDS:
            with self.subTest(command=command):
                write(self.root, "/run/deny-helper-command", f"/usr/local/libexec/lnmp-gopanel-control {command}\n")
                result = self.run_installer(success=False)
                self.assertIn(f"Panel account cannot use helper: {command}", result.stderr)
                self.assertIn("sudo: command not allowed", result.stderr)
                for target in TARGETS:
                    self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
                self.assertFalse((self.root / "run/helper.log").exists())

    def test_backup_policy_paths_permission_failure_rolls_back(self):
        previous = self.old_installation(https=True)
        write(self.root, "/run/deny-helper-command", "/usr/local/libexec/lnmp-gopanel-control backup-policies paths\n")
        result = self.run_installer(success=False)
        self.assertIn("Panel account cannot use helper: backup-policies paths", result.stderr)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        self.assertFalse((self.root / "run/helper.log").exists())

    def test_backup_notification_permission_failure_rolls_back(self):
        previous = self.old_installation(https=True)
        write(self.root, "/run/deny-helper-command", "/usr/local/libexec/lnmp-gopanel-control backup-policies notification-test\n")
        result = self.run_installer(success=False)
        self.assertIn("Panel account cannot use helper: backup-policies notification-test", result.stderr)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        self.assertFalse((self.root / "run/helper.log").exists())

    def test_backup_artifacts_permission_failure_rolls_back(self):
        previous = self.old_installation(https=True)
        write(self.root, "/run/deny-helper-command", "/usr/local/libexec/lnmp-gopanel-control backup-policies artifacts\n")
        result = self.run_installer(success=False)
        self.assertIn("Panel account cannot use helper: backup-policies artifacts", result.stderr)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        self.assertFalse((self.root / "run/helper.log").exists())

    def test_helper_execution_failure_rolls_back(self):
        previous = self.old_installation()
        write(self.root, "/run/fail-helper", "")
        result = self.run_installer(success=False)
        self.assertIn("helper execution failed", result.stderr)
        self.assertIn("helper self-check failed", result.stderr)
        self.assertIn("Panel account cannot execute the helper", result.stderr)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])

    def test_components_helper_execution_failure_rolls_back(self):
        previous = self.old_installation(https=True)
        write(self.root, "/run/fail-components-helper", "")
        result = self.run_installer(success=False, automatic_tls=False)
        self.assertIn("components helper execution failed", result.stderr)
        self.assertIn("Panel account cannot execute the helper: components snapshot", result.stderr)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        self.assertTrue((self.root / "run/panel.active").exists())
        self.assertTrue((self.root / "run/panel.enabled").exists())

    def test_no_new_privileges_rolls_back_despite_successful_shell_helper(self):
        previous = self.old_installation()
        write(self.root, "/proc/4242/status", "NoNewPrivs:\t1\n")
        result = self.run_installer(success=False)
        self.assertIn("Panel process has NoNewPrivs=1", result.stderr)
        self.assertIn("implicit NoNewPrivileges", result.stderr)
        self.assertEqual((self.root / "run/helper.log").read_text(), "docker snapshot\ncomponents snapshot\n")
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        self.assertTrue((self.root / "run/panel.active").exists())

    def test_unreadable_process_status_rolls_back(self):
        (self.root / "proc/4242/status").unlink()
        result = self.run_installer("--password-stdin", success=False)
        self.assertIn("Cannot read panel process status", result.stderr)
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())
        self.assertFalse((self.root / "run/panel.active").exists())

    def test_invalid_main_pid_rolls_back(self):
        write(self.root, "/run/panel.pid", "0\n")
        result = self.run_installer("--password-stdin", success=False)
        self.assertIn("Cannot determine panel MainPID", result.stderr)
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())

    def test_no_start_skips_running_process_check(self):
        write(self.root, "/proc/4242/status", "NoNewPrivs:\t1\n")
        result = self.run_installer("--password-stdin", "--no-start")
        self.assertIn("Helper permissions checked", result.stdout)
        self.assertNotIn("--property=MainPID --value", (self.root / "run/systemctl.log").read_text())
        self.assertFalse((self.root / "run/panel.active").exists())

    def test_failed_restart_restores_previous_files(self):
        previous = self.old_installation()
        write(self.root, "/run/fail-restart", "")
        self.run_installer(success=False)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])

    def test_interrupted_upgrade_recovers_files_metadata_and_service_states(self):
        previous = self.old_installation(https=True)
        config = self.root / "etc/lnmp-gopanel/config.yaml"
        config.chmod(0o600)
        os.chown(config, 0, 1234)
        metadata = {p: ((self.root / p.lstrip("/")).stat().st_mode & 0o7777,
                        (self.root / p.lstrip("/")).stat().st_uid,
                        (self.root / p.lstrip("/")).stat().st_gid) for p in TARGETS}
        for active, enabled in ((True, True), (False, True), (True, False), (False, False)):
            for path, value in (("/run/panel.active", active), ("/run/panel.enabled", enabled)):
                marker = self.root / path.lstrip("/")
                if value: write(self.root, path, "")
                else: marker.unlink(missing_ok=True)
            self.arm_interruption(TARGETS[0])
            result = self.run_installer("--no-start", automatic_tls=False, success=False)
            self.assertEqual(result.returncode, -9)
            self.assertNotEqual((self.root / TARGETS[0].lstrip("/")).read_bytes(), previous[TARGETS[0]])
            transaction = self.pending_transaction()
            self.assertEqual((transaction / "status").read_text(), "pending\n")
            self.run_script("--recover")
            self.assert_previous_files(previous)
            for p, expected in metadata.items():
                info = (self.root / p.lstrip("/")).stat()
                self.assertEqual((info.st_mode & 0o7777, info.st_uid, info.st_gid), expected)
            self.assertEqual((self.root / "run/panel.active").exists(), active)
            self.assertEqual((self.root / "run/panel.enabled").exists(), enabled)
            self.assertFalse((transaction.parent / "pending").exists())
            self.assertEqual((transaction / "status").read_text(), "rolled-back\n")
            self.assertIn("恢复成功", (transaction / "recovery-report.txt").read_text())

    def test_update_recovers_before_downloading_and_recovery_can_be_interrupted(self):
        previous = self.old_installation(https=True)
        for target in (TARGETS[1], TARGETS[4]):
            self.arm_interruption(target)
            self.assertEqual(self.run_installer(success=False).returncode, -9)
            transaction = self.pending_transaction()
            self.arm_interruption(TARGETS[0])
            self.assertEqual(self.run_script("--recover", success=False).returncode, -9)
            self.assertTrue((transaction.parent / "pending").exists())
            write(self.root, "/run/fail-download", "")
            result = self.run_script("--update", success=False)
            self.assertIn("恢复成功", result.stderr)
            self.assert_previous_files(previous)
            self.assertFalse((transaction.parent / "pending").exists())
            (self.root / "run/fail-download").unlink()

    def test_recovery_removes_only_explicitly_absent_targets(self):
        self.arm_interruption(TARGETS[4])
        self.assertEqual(self.run_installer("--password-stdin", success=False).returncode, -9)
        transaction = self.pending_transaction()
        self.run_script("--recover")
        for target in TARGETS:
            self.assertFalse((self.root / target.lstrip("/")).exists(), target)
        self.assertEqual((transaction / "status").read_text(), "rolled-back\n")
        self.assertFalse((self.root / "run/panel.active").exists())
        self.assertFalse((self.root / "run/panel.enabled").exists())

    def test_legacy_eight_file_transaction_preserves_unrecorded_cron(self):
        previous = self.old_installation(https=True)
        self.arm_interruption(TARGETS[0])
        self.run_installer(success=False)
        transaction = self.pending_transaction()
        record = transaction / "transaction"
        legacy = record.read_text().splitlines()[:11]
        legacy[0] = "lnmp-gopanel-transaction-v1"
        record.write_text("\n".join(legacy) + "\n")
        for index in (8, 9):
            (transaction / str(index)).unlink()
        cron = write(self.root, "/etc/cron.d/lnmp-gopanel-backups", "# unrecorded administrator file\n")
        self.run_script("--recover")
        self.assert_previous_files({path: data for path, data in previous.items() if path not in TARGETS[8:]})
        self.assertEqual(cron.read_text(), "# unrecorded administrator file\n")

    def test_legacy_nine_file_transaction_preserves_unrecorded_password_checker(self):
        previous = self.old_installation(https=True)
        self.arm_interruption(TARGETS[0])
        self.run_installer(success=False)
        transaction = self.pending_transaction()
        record = transaction / "transaction"
        legacy = record.read_text().splitlines()[:12]
        legacy[0] = "lnmp-gopanel-transaction-v2"
        record.write_text("\n".join(legacy) + "\n")
        (transaction / "9").unlink()
        checker = write(self.root, TARGETS[9], "# unrecorded password checker\n", 0o755)
        self.run_script("--recover")
        self.assert_previous_files({path: data for path, data in previous.items() if path != TARGETS[9]})
        self.assertEqual(checker.read_text(), "# unrecorded password checker\n")

    def test_truncated_ten_file_transaction_is_not_treated_as_legacy(self):
        self.old_installation(https=True)
        self.arm_interruption(TARGETS[0])
        self.run_installer(success=False)
        transaction = self.pending_transaction()
        record = transaction / "transaction"
        record.write_text("\n".join(record.read_text().splitlines()[:12]) + "\n")
        before = {p: (self.root / p.lstrip("/")).read_bytes() for p in TARGETS}
        self.run_script("--recover", success=False)
        self.assert_previous_files(before)
        self.assertTrue((transaction.parent / "pending").exists())

    def test_recovery_rejects_missing_corrupt_or_unsafe_records_without_mutation(self):
        self.old_installation(https=True)
        self.arm_interruption(TARGETS[1])
        self.run_installer(success=False)
        transaction = self.pending_transaction()
        snapshot = {p: (self.root / p.lstrip("/")).read_bytes() for p in TARGETS}
        backup = transaction / "0"
        original = backup.read_bytes()
        for fault in ("missing", "digest", "link", "hardlink", "fifo", "owner", "permissions", "record", "pointer", "target-link"):
            with self.subTest(fault=fault):
                record = (transaction / "transaction").read_bytes()
                pointer = (transaction.parent / "pending").read_bytes()
                if fault == "missing": backup.unlink()
                elif fault == "digest": backup.write_bytes(b"corrupt backup")
                elif fault == "link":
                    backup.unlink(); backup.symlink_to("/etc/passwd")
                elif fault == "hardlink": os.link(backup, transaction / "extra-link")
                elif fault == "fifo":
                    backup.unlink(); os.mkfifo(backup)
                elif fault == "owner": os.chown(backup, 1234, 0)
                elif fault == "permissions": backup.chmod(0o666)
                elif fault == "record": (transaction / "transaction").write_text("broken\n")
                elif fault == "pointer": (transaction.parent / "pending").write_text("../../etc\n")
                else:
                    target = self.root / TARGETS[0].lstrip("/")
                    target.unlink(); target.symlink_to("/etc/passwd")
                before = (self.root / "run/systemctl.log").read_text()
                result = self.run_script("--recover", success=False)
                self.assertIn("恢复未完成", result.stderr)
                self.assertEqual((self.root / "run/systemctl.log").read_text(), before)
                self.assertTrue((transaction.parent / "pending").exists())
                if fault == "target-link":
                    target.unlink(); target.write_bytes(snapshot[TARGETS[0]])
                self.assert_previous_files(snapshot)
                if backup.is_symlink() or fault == "fifo": backup.unlink()
                if fault == "hardlink": (transaction / "extra-link").unlink()
                if backup.exists(): os.chown(backup, 0, 0)
                backup.write_bytes(original); backup.chmod(0o600)
                (transaction / "transaction").write_bytes(record)
                (transaction.parent / "pending").write_bytes(pointer)
        self.run_script("--recover")

    def test_pending_blocks_other_mutations_but_check_and_help_do_not_recover(self):
        self.old_installation(https=True)
        self.arm_interruption(TARGETS[0]); self.run_installer(success=False)
        transaction = self.pending_transaction()
        for args in (("--uninstall", "--yes"), ("--reset-password", "--password-stdin"), ("--configure-metrics",)):
            result = self.run_script(*args, success=False)
            self.assertIn("--recover first", result.stderr)
        before = (self.root / "run/systemctl.log").read_text()
        self.run_installer("--check")
        self.run_script("--help")
        self.assertEqual((self.root / "run/systemctl.log").read_text(), before)
        self.assertTrue((transaction.parent / "pending").exists())
        for args in (("--recover", "--update"), ("--recover", "--no-start"), ("--recover", "--password-stdin"), ("--recover", "--yes")):
            self.run_script(*args, success=False)
        for name in ("sudo", "curl", "tar"):
            (self.root / shutil.which(name).lstrip("/")).unlink(missing_ok=True)
        self.run_script("--recover")
        self.assertFalse((transaction.parent / "pending").exists())
        self.run_script("--recover")

    def test_recovery_aggregates_file_failures_and_does_not_start_mixed_files(self):
        previous = self.old_installation(https=True)
        self.arm_interruption(TARGETS[1]); self.run_installer(success=False)
        transaction = self.pending_transaction()
        self.hook_command("cp", r'''
if [[ -f /run/fail-restore && "${@: -1}" == *.restore.* ]]; then
  printf 'injected copy failure\n' >&2; exit 74
fi
''')
        write(self.root, "/run/fail-restore", "")
        result = self.run_script("--recover", success=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("文件恢复：失败", result.stderr)
        self.assertIn(TARGETS[0], result.stderr)
        self.assertIn(TARGETS[1], result.stderr)
        self.assertIn("injected copy failure", result.stderr)
        self.assertFalse((self.root / "run/panel.active").exists())
        self.assertTrue((transaction.parent / "pending").exists())
        (self.root / "run/fail-restore").unlink()
        self.run_script("--recover")
        self.assert_previous_files(previous)

    def test_recovery_reports_stop_and_service_failures_and_can_retry(self):
        previous = self.old_installation(https=True)
        self.arm_interruption(TARGETS[0]); self.run_installer(success=False)
        transaction = self.pending_transaction()
        for failure, message in (("stop", "停止当前面板"), ("restart", "重新启动旧面板")):
            write(self.root, f"/run/fail-{failure}", "")
            before = (self.root / TARGETS[0].lstrip("/")).read_bytes()
            result = self.run_script("--recover", success=False)
            self.assertIn(message, result.stderr)
            self.assertTrue((transaction.parent / "pending").exists())
            if failure == "stop":
                self.assertEqual((self.root / TARGETS[0].lstrip("/")).read_bytes(), before)
            else:
                self.assert_previous_files(previous)
            (self.root / f"run/fail-{failure}").unlink()
        self.run_script("--recover")

    def test_committed_upgrade_with_interrupted_cleanup_is_never_rolled_back(self):
        self.old_installation(https=True)
        self.hook_command("rm", r'''
if [[ "${@: -1}" == /var/backups/lnmp-gopanel/pending ]]; then
  kill -KILL "$(cat /run/test-installer.pid)"
  exit 0
fi
''')
        self.assertEqual(self.run_installer("--no-start", automatic_tls=False, success=False).returncode, -9)
        transaction = self.pending_transaction()
        self.assertEqual((transaction / "status").read_text(), "committed\n")
        current = {p: (self.root / p.lstrip("/")).read_bytes() for p in TARGETS}
        self.hook_command("rm", "")
        result = self.run_script("--recover")
        self.assertIn("未回滚新版", result.stdout)
        self.assert_previous_files(current)
        self.assertFalse((transaction.parent / "pending").exists())

    def test_rollback_command_and_sync_failures_are_reported_and_retryable(self):
        previous = self.old_installation(https=True)
        for command, condition in (
            ("mv", '[[ "${@: -2:1}" == *.restore.* ]]'),
            ("rm", '[[ "${@: -1}" == /var/backups/lnmp-gopanel/pending ]]'),
            ("sync", '[[ "${@: -1}" == *.restore.* ]]'),
            ("systemctl", '[[ "$1" == daemon-reload ]]'),
        ):
            with self.subTest(command=command):
                self.arm_interruption(TARGETS[0]); self.run_installer(success=False)
                transaction = self.pending_transaction()
                self.hook_command(command, 'if [[ -f /run/fail-recovery-command ]] && ' + condition + '; then printf "injected ' + command + ' failure\\n" >&2; exit 74; fi')
                write(self.root, "/run/fail-recovery-command", "")
                result = self.run_script("--recover", success=False)
                self.assertIn("injected " + command + " failure", result.stderr)
                self.assertTrue((transaction.parent / "pending").exists())
                self.assertIn("--recover", (transaction / "recovery-report.txt").read_text())
                (self.root / "run/fail-recovery-command").unlink()
                self.hook_command(command, "")
                self.run_script("--recover")
                self.assert_previous_files(previous)

    def test_installation_sync_failure_rolls_back_with_original_exit_code(self):
        previous = self.old_installation(https=True)
        self.hook_command("sync", r'''
if [[ "${@: -1}" == /usr/local/bin/lnmp-gopanel.new.* ]]; then
  printf 'injected install sync failure\n' >&2; exit 74
fi
''')
        result = self.run_installer(automatic_tls=False, success=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("恢复成功", result.stderr)
        self.assert_previous_files(previous)
        self.assertFalse((self.root / "var/backups/lnmp-gopanel/pending").exists())

    def test_pending_published_before_any_file_change_can_recover_fresh_install(self):
        self.arm_interruption("/var/backups/lnmp-gopanel/pending")
        self.assertEqual(self.run_installer("--password-stdin", success=False).returncode, -9)
        transaction = self.pending_transaction()
        self.run_script("--recover")
        for target in TARGETS:
            self.assertFalse((self.root / target.lstrip("/")).exists(), target)
        self.assertEqual((transaction / "status").read_text(), "rolled-back\n")

    def test_signal_exit_status_survives_successful_rollback(self):
        previous = self.old_installation(https=True)
        self.hook_command("mv", r'''
"$real" "$@" || exit $?
if [[ "${@: -1}" == /usr/local/bin/lnmp-gopanel && ! -f /run/signalled ]]; then
  touch /run/signalled
  kill -TERM "$(cat /run/test-installer.pid)"
fi
exit 0
''')
        result = self.run_installer(automatic_tls=False, success=False)
        self.assertEqual(result.returncode, 143)
        self.assertIn("恢复成功", result.stderr)
        self.assert_previous_files(previous)

    def test_commit_write_and_cleanup_failures_keep_the_correct_version(self):
        previous = self.old_installation(https=True)
        faults = (
            ("mv", r'''[[ "${@: -1}" == /var/backups/lnmp-gopanel/*/status && "$(cat "${@: -2:1}")" == committed ]]''', False),
            ("sync", r'''[[ -d "${@: -1}" && -f "${@: -1}/status" && "$(cat "${@: -1}/status")" == committed ]]''', True),
            ("rm", r'''[[ "${@: -1}" == /var/backups/lnmp-gopanel/pending ]]''', True),
        )
        for command, condition, committed in faults:
            with self.subTest(command=command):
                self.hook_command(command, 'if ' + condition + '; then printf "injected commit failure\\n" >&2; exit 74; fi')
                result = self.run_installer("--no-start", automatic_tls=False, success=False)
                self.hook_command(command, "")
                self.assertIn("injected commit failure", result.stderr)
                if committed:
                    self.assertIn("升级已完成", result.stderr)
                    transaction = self.pending_transaction()
                    self.assertEqual((transaction / "status").read_text(), "committed\n")
                    current = {p: (self.root / p.lstrip("/")).read_bytes() for p in TARGETS}
                    self.run_script("--recover")
                    self.assert_previous_files(current)
                else:
                    self.assert_previous_files(previous)
                    self.assertFalse((self.root / "var/backups/lnmp-gopanel/pending").exists())
                previous = {p: (self.root / p.lstrip("/")).read_bytes() for p in TARGETS}

    def test_failed_removal_of_new_file_is_reported_and_can_retry(self):
        self.arm_interruption(TARGETS[4])
        self.run_installer("--password-stdin", success=False)
        transaction = self.pending_transaction()
        self.hook_command("rm", r'''
if [[ "${@: -1}" == /usr/local/bin/lnmp-gopanel ]]; then
  printf 'injected removal failure\n' >&2; exit 74
fi
''')
        result = self.run_script("--recover", success=False)
        self.assertIn("injected removal failure", result.stderr)
        self.assertTrue((transaction.parent / "pending").exists())
        self.assertFalse((self.root / "run/panel.active").exists())
        self.hook_command("rm", "")
        self.run_script("--recover")
        for target in TARGETS:
            self.assertFalse((self.root / target.lstrip("/")).exists(), target)

    def test_recovery_completion_record_failure_is_retryable(self):
        previous = self.old_installation(https=True)
        self.arm_interruption(TARGETS[0]); self.run_installer(success=False)
        transaction = self.pending_transaction()
        self.hook_command("mv", r'''
if [[ "${@: -1}" == /var/backups/lnmp-gopanel/*/status && "$(cat "${@: -2:1}")" == rolled-back ]]; then
  printf 'injected recovery commit failure\n' >&2; exit 74
fi
''')
        result = self.run_script("--recover", success=False)
        self.assertIn("持久化恢复完成状态", result.stderr)
        self.assert_previous_files(previous)
        self.assertEqual((transaction / "status").read_text(), "pending\n")
        self.hook_command("mv", "")
        self.run_script("--recover")
        self.assert_previous_files(previous)

    def test_check_only_does_not_install(self):
        self.run_installer("--check")
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())
        self.assertFalse((self.root / "etc/lnmp-gopanel").exists())
        self.assertFalse((self.root / "run/systemctl.log").exists())
        self.assertFalse((self.root / "run/sudo.log").exists())
        self.assertFalse((self.root / "run/apt.log").exists())

    def test_vnstat_is_installed_on_fresh_install(self):
        (self.root / "usr/bin/vnstat").unlink()
        self.run_installer("--password-stdin", "--no-start")
        self.assertEqual((self.root / "run/apt.log").read_text(), "update\ninstall -y --no-install-recommends vnstat\n")
        self.assertTrue((self.root / "usr/bin/vnstat").exists())
        self.assertIn("enable --now vnstat.service\n", (self.root / "run/systemctl.log").read_text())
        self.assertNotIn("restart lnmp-gopanel\n", (self.root / "run/systemctl.log").read_text())

    def test_vnstat_is_installed_on_upgrade(self):
        self.old_installation(https=True)
        (self.root / "usr/bin/vnstat").unlink()
        self.run_script("--update", "--no-start")
        self.assertEqual((self.root / "run/apt.log").read_text(), "update\ninstall -y --no-install-recommends vnstat\n")
        self.assertTrue((self.root / "usr/bin/vnstat").exists())
        self.assertIn("enable --now vnstat.service\n", (self.root / "run/systemctl.log").read_text())
        self.assertNotIn("restart lnmp-gopanel\n", (self.root / "run/systemctl.log").read_text())

    def test_existing_vnstat_is_reused_and_data_preserved(self):
        database = write(self.root, "/var/lib/vnstat/vnstat.db", "existing traffic")
        config = write(self.root, "/etc/vnstat.conf", "custom config")
        self.run_installer("--password-stdin")
        self.assertFalse((self.root / "run/apt.log").exists())
        self.assertEqual(database.read_text(), "existing traffic")
        self.assertEqual(config.read_text(), "custom config")
        self.assertIn("enable --now vnstat.service\n", (self.root / "run/systemctl.log").read_text())

    def test_vnstat_install_and_start_failures_do_not_block_panel(self):
        (self.root / "usr/bin/vnstat").unlink()
        write(self.root, "/run/fail-apt", "")
        result = self.run_installer("--password-stdin")
        self.assertIn("vnstat 安装失败", result.stderr)
        self.assertTrue((self.root / "usr/local/bin/lnmp-gopanel").exists())
        (self.root / "run/fail-apt").unlink()
        write(self.root, "/usr/bin/vnstat", '#!/bin/bash\nprintf "vnStat 2.13\\n"\n', 0o755)
        write(self.root, "/run/fail-vnstat-service", "")
        result = self.run_installer(automatic_tls=False)
        self.assertIn("vnstat 服务启用或启动失败", result.stderr)
        write(self.root, "/usr/bin/vnstat", '#!/bin/bash\nprintf "vnStat 1.18\\n"\n', 0o755)
        result = self.run_installer(automatic_tls=False)
        self.assertIn("vnstat 版本不兼容", result.stderr)

    def test_vnstat_check_only_never_installs_missing_package(self):
        (self.root / "usr/bin/vnstat").unlink()
        self.run_installer("--check")
        self.assertFalse((self.root / "run/apt.log").exists())
        self.assertFalse((self.root / "run/systemctl.log").exists())

    def test_vnstat_dnf_yum_and_unsupported_package_manager(self):
        (self.root / "usr/bin/apt-get").unlink()
        (self.root / "usr/bin/vnstat").unlink()
        for manager in ("dnf", "yum"):
            write(self.root, f"/usr/bin/{manager}", '''#!/bin/bash
printf '%s\\n' "$*" >> /run/package-manager.log
printf '#!/bin/bash\\nprintf "vnStat 2.13\\\\n"\\n' > /usr/bin/vnstat
chmod 0755 /usr/bin/vnstat
''', 0o755)
            self.run_installer("--password-stdin", "--no-start")
            self.assertTrue((self.root / "usr/bin/vnstat").exists())
            self.assertIn("install -y vnstat\n", (self.root / "run/package-manager.log").read_text())
            (self.root / f"usr/bin/{manager}").unlink()
            (self.root / "usr/bin/vnstat").unlink()
        result = self.run_installer("--no-start", automatic_tls=False)
        self.assertIn("未找到支持的包管理器", result.stderr)

    def test_legacy_package_is_rejected_before_prompts_or_changes(self):
        previous = self.old_installation(https=True)
        self.package(panel='''#!/bin/bash
if [[ "$1" == init && "$2" == --help ]]; then
  printf 'Usage of init:\\n  -dir string\\n  -listen string\\n' >&2
  exit 1
fi
printf 'run as a dedicated unprivileged user' >&2
exit 1
''')
        for options in ((), ("--check",)):
            with self.subTest(options=options):
                result = self.run_installer(*options, success=False, automatic_tls=False)
                self.assertIn("does not support HTTPS initialization", result.stderr)
                self.assertIn("--archive", result.stderr)
                self.assertNotIn("dedicated unprivileged user", result.stderr)
                self.assertNotIn("Certificate selection", result.stderr)
                self.assertNotIn("管理员密码", result.stderr)
                self.assertNotIn("Validated package", result.stdout)
                for target, content in previous.items():
                    self.assertEqual((self.root / target.lstrip("/")).read_bytes(), content)
                self.assertFalse((self.root / "run/systemctl.log").exists())
                self.assertFalse((self.root / "var/backups/lnmp-gopanel").exists())

    def test_screenshot_dependencies_and_smoke_check(self):
        self.run_installer("--password-stdin", "--with-screenshots")
        self.assertEqual((self.root / "run/apt.log").read_text(), "update\ninstall -y --no-install-recommends chromium chromium-sandbox fonts-noto-cjk ca-certificates\n")
        self.assertEqual((self.root / "run/screenshot-check.log").read_text(), "check-screenshots\n")
        self.assertEqual((self.root / "var/lib/lnmp-gopanel").stat().st_mode & 0o777, 0o700)

    def test_existing_screenshot_browser_is_reused(self):
        write(self.root, "/usr/bin/chromium", "#!/bin/bash\nexit 0\n", 0o755)
        self.run_installer("--password-stdin", "--with-screenshots")
        self.assertFalse((self.root / "run/apt.log").exists())
        self.assertTrue((self.root / "run/screenshot-check.log").exists())

    def test_screenshot_check_only_never_installs_dependencies(self):
        for distro, version in (("debian", "12"), ("ubuntu", "24.04")):
            with self.subTest(distro=distro):
                write(self.root, "/etc/os-release", f'ID={distro}\nVERSION_ID="{version}"\n')
                self.run_installer("--with-screenshots", "--check")
                self.assertFalse((self.root / "run/apt.log").exists())
                self.assertFalse((self.root / "var/lib/lnmp-gopanel").exists())
                self.assertFalse((self.root / "etc/apt/sources.list.d/lnmp-gopanel-chromium.sources").exists())
                self.assertFalse((self.root / "run/downloads.log").exists())

    def test_ubuntu_screenshot_dependencies_and_smoke_check(self):
        for version, codename in (("22.04", "jammy"), ("24.04", "noble"), ("26.04", "resolute")):
            with self.subTest(version=version):
                write(self.root, "/etc/os-release", f'ID=ubuntu\nVERSION_ID="{version}"\n')
                self.run_installer("--password-stdin", "--with-screenshots")
                self.assertEqual((self.root / "run/apt.log").read_text(), "update\ninstall -y --no-install-recommends ca-certificates\nupdate\ninstall -y --no-install-recommends chromium chromium-sandbox fonts-noto-cjk ca-certificates\n")
                source = self.root / "etc/apt/sources.list.d/lnmp-gopanel-chromium.sources"
                self.assertEqual(source.read_text(), f"Types: deb\nURIs: https://ppa.launchpadcontent.net/xtradeb/apps/ubuntu\nSuites: {codename}\nComponents: main\nArchitectures: {ARCH}\nSigned-By: /etc/apt/keyrings/lnmp-gopanel-chromium.asc 5301FA4FD93244FBC6F6149982BB6851C64F6880\n")
                preferences = self.root / "etc/apt/preferences.d/lnmp-gopanel-chromium"
                self.assertEqual(preferences.read_text(), "Package: chromium*\nPin: release o=LP-PPA-xtradeb-apps\nPin-Priority: 700\n\nPackage: *\nPin: release o=LP-PPA-xtradeb-apps\nPin-Priority: -1\n")
                keyring = self.root / "etc/apt/keyrings/lnmp-gopanel-chromium.asc"
                self.assertEqual(keyring.read_text(), "test PPA signing key\n")
                for path in (source, preferences, keyring):
                    self.assertEqual(path.stat().st_mode & 0o777, 0o644)
                    self.assertEqual(path.parent.stat().st_mode & 0o777, 0o755)
                self.assertEqual((self.root / "run/downloads.log").read_text(), "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x5301FA4FD93244FBC6F6149982BB6851C64F6880\n")
                self.assertTrue((self.root / "run/screenshot-check.log").exists())
                # Exercise the next release as a new browser installation.
                (self.root / "usr/bin/chromium").unlink()
                (self.root / "run/apt.log").unlink()
                (self.root / "run/downloads.log").unlink()

    def test_ubuntu_existing_native_browser_is_reused_without_adding_repository(self):
        write(self.root, "/etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\n')
        write(self.root, "/usr/bin/chromium", "#!/bin/bash\nexit 0\n", 0o755)
        self.run_installer("--password-stdin", "--with-screenshots")
        self.assertFalse((self.root / "run/apt.log").exists())
        self.assertFalse((self.root / "run/downloads.log").exists())
        self.assertFalse((self.root / "etc/apt/sources.list.d/lnmp-gopanel-chromium.sources").exists())
        self.assertTrue((self.root / "run/screenshot-check.log").exists())

    def test_ubuntu_snap_wrapper_is_replaced_with_native_chromium(self):
        write(self.root, "/etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\n')
        write(self.root, "/usr/bin/chromium-browser", '#!/bin/bash\nexec /snap/bin/chromium "$@"\n', 0o755)
        result = self.run_installer("--password-stdin", "--with-screenshots")
        self.assertIn("Skipping Snap screenshot browser", result.stdout)
        self.assertTrue((self.root / "run/apt.log").exists())
        self.assertTrue((self.root / "run/screenshot-check.log").exists())

    def test_ubuntu_repository_key_download_failure_leaves_sources_untouched(self):
        write(self.root, "/etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\n')
        write(self.root, "/run/fail-download", "")
        self.run_installer("--password-stdin", "--with-screenshots", success=False)
        self.assertFalse((self.root / "etc/apt/sources.list.d/lnmp-gopanel-chromium.sources").exists())
        self.assertFalse((self.root / "etc/apt/keyrings/lnmp-gopanel-chromium.asc").exists())
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())

    def test_ubuntu_repository_rejects_symlinks(self):
        write(self.root, "/etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\n')
        original = write(self.root, "/tmp/existing-source", "existing source\n")
        source = self.root / "etc/apt/sources.list.d/lnmp-gopanel-chromium.sources"
        source.parent.mkdir(parents=True)
        source.symlink_to("/tmp/existing-source")
        result = self.run_installer("--password-stdin", "--with-screenshots", success=False)
        self.assertIn("Refusing a symlink Chromium repository destination", result.stderr)
        self.assertEqual(original.read_text(), "existing source\n")
        self.assertFalse((self.root / "run/apt.log").exists())

    def test_ubuntu_restricted_userns_allows_only_native_chromium(self):
        write(self.root, "/etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\n')
        write(self.root, "/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1\n")
        self.run_installer("--password-stdin", "--with-screenshots")
        profile = self.root / "etc/apparmor.d/lnmp-gopanel-chromium"
        self.assertIn("/usr/lib/chromium/chromium flags=(unconfined)", profile.read_text())
        self.assertIn("  userns,", profile.read_text())
        self.assertEqual(profile.stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.root / "run/apparmor.log").read_text(), "-r /etc/apparmor.d/lnmp-gopanel-chromium\n")
        self.assertEqual((self.root / "proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text(), "1\n")
        self.assertTrue((self.root / "run/screenshot-check.log").exists())

    def test_ubuntu_reuses_system_chromium_apparmor_profile(self):
        write(self.root, "/etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\n')
        write(self.root, "/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1\n")
        profile = write(self.root, "/etc/apparmor.d/chromium", "system profile\n")
        self.run_installer("--password-stdin", "--with-screenshots")
        self.assertEqual(profile.read_text(), "system profile\n")
        self.assertEqual((self.root / "run/apparmor.log").read_text(), "-r /etc/apparmor.d/chromium\n")
        self.assertFalse((self.root / "etc/apparmor.d/lnmp-gopanel-chromium").exists())

    def test_ubuntu_apparmor_failure_stops_before_panel_installation(self):
        write(self.root, "/etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\n')
        write(self.root, "/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1\n")
        write(self.root, "/run/fail-apparmor", "")
        self.run_installer("--password-stdin", "--with-screenshots", success=False)
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())
        self.assertFalse((self.root / "run/screenshot-check.log").exists())

    def test_screenshot_unsupported_distribution_and_package_failure(self):
        write(self.root, "/etc/os-release", 'ID=fedora\nVERSION_ID="43"\n')
        result = self.run_installer("--password-stdin", "--with-screenshots", success=False)
        self.assertIn("supports Debian 12/13", result.stderr)
        self.assertFalse((self.root / "run/apt.log").exists())
        write(self.root, "/etc/os-release", 'ID=debian\nVERSION_ID="12"\n')
        write(self.root, "/run/fail-apt", "")
        self.run_installer("--password-stdin", "--with-screenshots", success=False)
        self.assertFalse((self.root / "usr/local/bin/lnmp-gopanel").exists())

    def test_screenshot_smoke_failure_rolls_back_and_preserves_state(self):
        previous = self.old_installation()
        write(self.root, "/usr/bin/chromium", "#!/bin/bash\nexit 0\n", 0o755)
        write(self.root, "/run/fail-screenshot-check", "")
        for name in ("screenshots.key", "screenshot-settings.json", "saved.jpg"):
            write(self.root, f"/var/lib/lnmp-gopanel/{name}", "existing screenshot state", 0o600)
        result = self.run_installer("--with-screenshots", success=False)
        self.assertIn("Screenshot component check failed", result.stderr)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])
        for name in ("screenshots.key", "screenshot-settings.json", "saved.jpg"):
            self.assertEqual((self.root / f"var/lib/lnmp-gopanel/{name}").read_text(), "existing screenshot state")

    def test_checksum_failure_leaves_installation_untouched(self):
        previous = self.old_installation()
        with self.archive.open("ab") as output:
            output.write(b"corrupt")
        self.run_installer(success=False)
        for target in TARGETS:
            self.assertEqual((self.root / target.lstrip("/")).read_bytes(), previous[target])

    def test_rejects_traversal_and_links(self):
        for name, kind in (("lnmp-gopanel/../../outside", tarfile.REGTYPE), ("lnmp-gopanel/evil", tarfile.SYMTYPE)):
            with self.subTest(name=name):
                extra = tarfile.TarInfo(name)
                extra.type = kind
                extra.linkname = "/etc/passwd" if kind == tarfile.SYMTYPE else ""
                self.package(extra=extra)
                self.run_installer("--check", success=False)
                self.assertFalse((self.root / "outside").exists())

    def test_missing_payload_and_incomplete_existing_config(self):
        for missing in ("bin/lnmp-gopanel-control", "bin/lnmp-gopanel-password-check"):
            self.package(omit=missing)
            self.run_installer("--check", success=False)
        self.package()
        write(self.root, "/etc/lnmp-gopanel/config.yaml", "existing credentials\n")
        self.run_installer("--password-stdin", success=False)
        self.assertEqual((self.root / "etc/lnmp-gopanel/config.yaml").read_text(), "existing credentials\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
