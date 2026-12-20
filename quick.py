"""Public Ubuntu launcher. Keys are created or imported on the owner's PC only."""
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
import zipfile

RUNTIME = "freedesktop-0.1.2-ubuntu22.04-x86_64.tar.gz"
URL = "https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/" + RUNTIME
SHA256 = "8c05fe6e19457c6c8f1072535c470c03c0e04e01689fed489e56631d8e51d9df"
HOST_FILE = "freedesktop-ubuntu.pyz"
PROGRAM = "freedesktop-quick.pyz"


def read_device(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
        raise ValueError("请指定自己保存的 Ubuntu 专属文件。")
    with zipfile.ZipFile(path) as archive:
        if "device.key" not in archive.namelist() or archive.getinfo("device.key").file_size != 32:
            raise ValueError("这个文件不含有效的本机设备信息。请指定原 freedesktop-ubuntu.pyz。")
        return archive.read("device.key")


def find_device(app, folder, home, supplied=None):
    if supplied:
        return Path(supplied).expanduser().absolute()
    candidates = [app / "private-pair" / HOST_FILE, folder / HOST_FILE,
                  folder / "private-pair" / HOST_FILE, home / "private-pair" / HOST_FILE,
                  home / ".local/share/freedesktop" / HOST_FILE,
                  home / ".local/share/freedesktop/private-pair" / HOST_FILE]
    return next((p for p in candidates if p.is_file()), None)


def extract_runtime(archive, target):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError("运行库校验失败，已停止安装。")
    with tarfile.open(archive, "r:gz") as tar:
        for item in tar:
            if not item.isfile() or not item.name.startswith("freedesktop/lib/"):
                continue
            relative = Path(item.name[len("freedesktop/lib/"):])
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
                with urllib.request.urlopen(URL, timeout=90) as response, archive.open("xb") as out:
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
    if entry.exists() and "X-Freedesktop-Quick=true" not in entry.read_text(encoding="utf8").splitlines():
        raise ValueError("已有同名应用，未覆盖。")
    path = dest.as_posix()
    if any(ord(c)<32 or c in '"$\x60\\' for c in path):
        raise ValueError("用户目录包含不支持的字符。")
    path = path.replace("%", "%%")
    desktop = (
        "[Desktop Entry]\nType=Application\nName=freedesktop 快连\n"
        "Comment=共享当前桌面，按 Ctrl+C 停止\nIcon=preferences-desktop-remote-desktop\n"
        f'Exec=/usr/bin/python3.10 -I -u "{path}"\n'
        "Terminal=true\nCategories=Network;RemoteAccess;\n"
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


def device(app, origin, create):
    local = app / "device.key"
    if local.is_symlink():
        raise ValueError("不支持链接形式的设备文件。")
    if local.exists():
        current = local.read_bytes()
        if len(current) != 32 or (origin and read_device(origin) != current):
            raise ValueError("现有设备信息不一致，未覆盖。")
        return current
    if origin is None and create:
        from getpass import getpass
        from make_pair import build_pair
        pin = getpass("首次使用，请自定 6 位 Windows 密码 > ")
        if getpass("重复密码 > ") != pin:
            raise ValueError("两次输入不同。")
        origin, client = build_pair(app / "private-pair", pin)
        print("仅首次需把这个专属网页私下复制到自己的 Windows 电脑，勿公开。", client)
    if origin is None:
        raise ValueError("请把原 freedesktop-ubuntu.pyz 放在快连包旁，或用 --pair 路径 指定它。首次新建请加 --new。")
    key = read_device(origin)
    with local.open("xb") as f:
        f.write(key)
    local.chmod(0o600)
    return key


def main():
    parser = argparse.ArgumentParser(description="freedesktop 快连 · 共享当前 Ubuntu 桌面")
    parser.add_argument("--install", action="store_true", help="添加应用菜单快捷方式并启动")
    parser.add_argument("--direct", action="store_true", help="仅直连")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--pair", type=Path, help="指定原 freedesktop-ubuntu.pyz")
    choice.add_argument("--new", action="store_true", help="首次创建一组专属文件")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        sys.exit("请在 Ubuntu 22.04 x86_64 的桌面终端运行。")
    program = Path(sys.argv[0]).resolve()
    system = Path("/usr/bin/python3.10")
    if not system.is_file():
        sys.exit("需要 Ubuntu 22.04 自带的 Python 3.10。")
    if not sys.flags.isolated or Path(sys.executable).resolve()!=system.resolve():
        os.execv(str(system),[str(system),"-I","-u",str(program),*sys.argv[1:]])
    if os.geteuid()==0 or not sys.stdout.isatty() or not sys.stdin.isatty():
        sys.exit("请以桌面用户在终端中运行，无需 sudo。")
    if not os.getenv("DISPLAY") or os.getenv("XDG_SESSION_TYPE","x11")!="x11":
        sys.exit("请在 Ubuntu on Xorg 桌面终端启动。")
    home = Path.home()
    app = home / ".local/share/freedesktop-quick"
    if app.is_symlink():
        sys.exit("安装目录不能是链接。")
    app.mkdir(mode=0o700, parents=True, exist_ok=True)
    app.chmod(0o700)
    origin = args.pair
    if not (app / "device.key").exists():
        origin = find_device(app,program.parent,home,args.pair)
        previous = app / PROGRAM
        if not origin and previous.is_file():
            with zipfile.ZipFile(previous) as f:
                if "device.key" in f.namelist():
                    origin = previous
        if not origin and not args.new:
            device(app,None,False)
    if origin and origin.is_dir():
        origin = origin / HOST_FILE
    sys.path[:0] = [str(program),str(runtime(app,program.parent))]
    from host import run_host
    key = device(app,origin,args.new)
    if args.install:
        install_launcher(program,app,home)
    run_host(key,allow_relay=not args.direct)


if __name__=="__main__":
    try:
        main()
    except (ValueError, OSError, zipfile.BadZipFile, tarfile.TarError) as error:
        sys.exit("启动失败 · "+str(error))

