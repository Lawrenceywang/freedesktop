"""Ubuntu launcher. Password settings are local to the Linux user."""

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request

RUNTIME = "freedesktop-0.1.2-ubuntu22.04-x86_64.tar.gz"
URL = "https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/" + RUNTIME
SHA256 = "8c05fe6e19457c6c8f1072535c470c03c0e04e01689fed489e56631d8e51d9df"
PROGRAM = "freedesktop-quick.pyz"


def extract_runtime(archive, target):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError("运行库校验失败，已停止安装。")
    with tarfile.open(archive, "r:gz") as tar:
        for item in tar:
            if not item.isfile() or not item.name.startswith("freedesktop/lib/"):
                continue
            relative = Path(item.name[len("freedesktop/lib/") :])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("运行库路径无效")
            dest = target / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(item) as source, dest.open("xb") as f:
                shutil.copyfileobj(source, f)
    if not (target / "aiortc/__init__.py").is_file():
        raise ValueError("运行库不完整。")


def runtime(app, folder):
    lib = app / "lib"
    if not lib.is_dir():
        with tempfile.TemporaryDirectory(dir=app) as tmp:
            tmp = Path(tmp)
            archive = folder / RUNTIME
            if not archive.is_file():
                print("首次启动，正在从 GitHub 下载 50 MB 运行库…", flush=True)
                archive = tmp / RUNTIME
                with (
                    urllib.request.urlopen(URL, timeout=90) as response,
                    archive.open("xb") as out,
                ):
                    shutil.copyfileobj(response, out)
            extract_runtime(archive, tmp / "lib")
            (tmp / "lib").rename(lib)
    return lib


def install_launcher(program, app, home):
    menu = home / ".local/share/applications"
    menu.mkdir(parents=True, exist_ok=True)
    entry = menu / "freedesktop-quick.desktop"
    dest = app / PROGRAM
    if entry.is_symlink() or dest.is_symlink():
        raise ValueError("菜单路径不能使用符号链接。")
    if (
        entry.exists()
        and "X-Freedesktop-Quick=true"
        not in entry.read_text(encoding="utf8").splitlines()
    ):
        raise ValueError("已有同名应用，未覆盖。")
    path = dest.as_posix()
    if any(ord(c) < 32 or c in '"$\x60\\' for c in path):
        raise ValueError("用户目录包含不支持的字符。")
    path = path.replace("%", "%%")
    desktop = (
        "[Desktop Entry]\nType=Application\nName=freedesktop 快连\n"
        "Comment=查看本机 ID、修改密码或共享桌面\nIcon=preferences-desktop-remote-desktop\n"
        f'Exec=/usr/bin/python3.10 -I -u "{path}"\n'
        "Terminal=false\nCategories=Network;RemoteAccess;\n"
        "StartupNotify=false\nX-Freedesktop-Quick=true\n"
    )
    with tempfile.TemporaryDirectory(dir=app) as tmp:
        stage = Path(tmp) / PROGRAM
        shutil.copyfile(program, stage)
        stage.chmod(0o600)
        stage.replace(dest)
    with tempfile.TemporaryDirectory(dir=menu) as tmp:
        stage = Path(tmp) / entry.name
        stage.write_text(desktop, encoding="utf8", newline="\n")
        stage.replace(entry)
    print("应用菜单已添加「freedesktop 快连」。以后点它即可启动。", flush=True)


def interpreter(app, system):
    """An optional per-app interpreter lets desktop routers match this program only."""
    local = app / "freedesktop-linux"
    if not local.exists() or local.is_symlink() or not local.is_file():
        return system
    if local.stat().st_uid != os.getuid() or local.stat().st_mode & 0o022:
        return system
    # Never launch an unrelated executable. After OS upgrades, use the system
    # interpreter until the user refreshes their dedicated copy.
    if not os.access(local, os.X_OK) or local.stat().st_size != system.stat().st_size:
        return system
    if (
        hashlib.sha256(local.read_bytes()).digest()
        != hashlib.sha256(system.read_bytes()).digest()
    ):
        return system
    return local


def main():
    parser = argparse.ArgumentParser(
        description="freedesktop 快连 · 共享当前 Ubuntu 桌面"
    )
    parser.add_argument(
        "--install", action="store_true", help="添加应用菜单快捷方式并启动"
    )
    parser.add_argument("--direct", action="store_true", help="仅直连")
    parser.add_argument("--config", type=Path, help="公网服务配置文件")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        sys.exit("请在 Ubuntu 22.04 x86_64 的桌面终端运行。")
    program = Path(sys.argv[0]).resolve()
    system = Path("/usr/bin/python3.10")
    if not system.is_file():
        sys.exit("需要 Ubuntu 22.04 自带的 Python 3.10。")
    if os.geteuid() == 0:
        sys.exit("请以桌面用户运行，无需 sudo。")
    if not os.getenv("DISPLAY") or os.getenv("XDG_SESSION_TYPE", "x11") != "x11":
        sys.exit("请登录 Ubuntu on Xorg 桌面。")
    home = Path.home()
    app = home / ".local/share/freedesktop-quick"
    if app.is_symlink():
        sys.exit("安装目录不能是链接。")
    executable = interpreter(app, system)
    if not sys.flags.isolated or Path(sys.executable).resolve() != executable.resolve():
        os.execv(
            str(executable), [str(executable), "-I", "-u", str(program), *sys.argv[1:]]
        )
    app.mkdir(mode=0o700, parents=True, exist_ok=True)
    app.chmod(0o700)
    sys.path[:0] = [str(program), str(runtime(app, program.parent))]
    from host import run_host
    from desktop.signaling import Settings

    settings = Settings.load(args.config, args.direct)
    if args.install:
        install_launcher(program, app, home)
    run_host(settings)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, tarfile.TarError) as error:
        sys.exit("启动失败 · " + str(error))
