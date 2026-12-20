# freedesktop 0.1.1 直连预览版

用 Windows 控制 Ubuntu 22.04 x86_64 的当前 Xorg 桌面。此版聚焦这个方向，未包含 Android、反向控制、传文件、剪贴板、音频或远程开机。无需安装 Tailscale，无需注册账号或自备服务器。

## 在线控制

[打开 freedesktop 网页控制端](https://lawrenceywang.github.io/freedesktop/)

在新版 Chrome 或 Edge 中打开上面的链接。控制端无需下载文件，Ubuntu 被控端仍需先启动并保持运行。请核对网址后再输入连接码。

## 从 0.1.0 升级

旧版 ntfy.sh 拒绝浏览器发起的配对请求。网页和被控端都需要更新，旧连接码无法沿用。先在 Ubuntu 原终端按 Ctrl+C 停止旧进程。

- **小补丁**。将 [freedesktop-web.py](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.1/freedesktop-web.py) 保存到原解压目录，和 host.py、pairing.py、lib 放在一起。在这个目录的终端运行 `/usr/bin/python3 -I -u freedesktop-web.py`。补丁与新版本 host.py 内容相同，复用已有的依赖。以后也用这条命令启动。旧命令仍指向 0.1.0。
- **完整包**。在空目录解压以下 Ubuntu 压缩包，按首次启动步骤操作。
- 在网页按 Ctrl+F5 强制刷新，检查页面显示 0.1.1，粘贴以 FD1- 开头的完整新码。

## 下载预览版

[Windows 启动器](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.1/freedesktop-0.1.1-windows.exe) · [浏览器版](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.1/freedesktop-0.1.1-windows.html) · [Ubuntu 22.04 x86_64](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.1/freedesktop-0.1.1-ubuntu22.04-x86_64.tar.gz) · [SHA-256 校验](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.1/SHA256SUMS.txt)

## 首次启动

1. 在 Ubuntu 登录桌面后打开终端，运行 `echo "$XDG_SESSION_TYPE"`。输出应为 `x11`。如果是 wayland，需在现场保存工作，注销并在登录界面选择齿轮中的 Ubuntu on Xorg。若当前仅能远程访问，先保留已有连接，避免把自己锁在外面。
2. 下载 Ubuntu 压缩包，在压缩包所在目录打开终端，以普通用户执行以下两行。

```sh
tar -xzf freedesktop-0.1.1-ubuntu22.04-x86_64.tar.gz
./freedesktop/freedesktop
```

3. 核实有权共享此电脑、桌面内容及使用下列第三方服务后输入 YES。请私下保存 以 FD1- 开头的完整连接码，等看到“等待网页连接”。仅在自己的控制端输入，切勿转发或截图。保持终端运行。只要本次程序仍在运行，持码者可多次连接并控制整个桌面。单次只支持一台控制端。按 Ctrl+C 停止共享并撤销连接码。
4. Windows 可直接[打开网页控制端](https://lawrenceywang.github.io/freedesktop/)。若要使用本地版，双击 freedesktop-0.1.1-windows.html，用新版 Chrome 或 Edge 打开。也可以双击未签名的 exe 启动器，它将同一页面写入当前用户的 %LOCALAPPDATA%\freedesktop 并用默认浏览器打开。两者任选其一。无需管理员权限。
5. 粘贴连接码，点“连接桌面”。默认仅观看，点“开始控制”才发送键鼠。切换标签页会暂停控制。部分浏览器或系统快捷键无法传递。若延迟或丢包高，先选“流畅”。点“断开”只结束本次连接。

## 限制与隐私

- 被控端使用系统自带的 /usr/bin/python3 3.10、X11、XTEST 和系统证书，其余 Python 依赖已随包附上。没有系统服务、开机启动、登录前控制或自动解锁。请勿为此关闭锁屏、公司安全策略或防火墙。关机、休眠、注销或退出程序会影响可用性。重启程序会更换连接码。
- 使用 WebRTC ICE 尝试 IPv4、IPv6 和 UDP 穿透。只接受非 relay 候选，无 TURN 回退。ICE 无法建立通路则停止。操作系统代理、VPN 和底层路由仍可能改变实际路径。直连无法保证延迟或连通性。
- 两端使用 [Piping Server](https://github.com/nwtgck/piping-server) 的公共实例 ppng.io 在 HTTPS 上传递经 AES-GCM 加密的连接描述。使用 stun.cloudflare.com UDP 3478 探测公网地址。第三方服务可能看到 IP、请求时间、长度及主题等元数据，也可能限流或不可用。连接码只在两端使用。桌面画面和键鼠数据走 WebRTC 的 SRTP 和 DTLS 数据通道。
- 使用所有显示器的合并桌面。最高 1280×720、目标 30 fps。NVENC 初始化失败会回退到 CPU x264。顶部显示编码方式、连接候选类型、键鼠通道往返时间、帧率、累计丢包和主机采集编码用时。往返时间不等于操作到显示的总延迟。
- 预览版未做独立安全审计，先用无敏感内容的会话测试。公司设备请遵守单位远程访问规定。

## 排查

- 收不到主机响应时先检查 Ubuntu 终端是否显示“等待网页连接”、连接码是否仍有效、双方时钟是否同步以及能否访问 https://ppng.io 。Windows 浏览器的 HTTPS 配对请求可能经过 Clash。
- 已配对但无法直连时检查两端网络和公司允许的 UDP、IPv6 策略。“无公网映射候选”本身不能证明哪端阻断。可以请管理员提供获准的访问路径。不要开放公网桌面端口。
- 黑屏时在本机核实当前登录的 Xorg 会话、XTEST 及终端错误。首次测试保留原本可用的远程工具。结束会话后主机可能要等心跳超时才能接受下一次连接。
- 已在 Windows 使用合成图像和模拟输入测试 H.264、数据通道、密钥校验、拒绝中继、CPU 回退和 Chrome 页面互通。浏览器测试覆盖模拟配对和真实 ppng.io 加密配对，视频与控制均在本机回环完成。未在 Ubuntu 真机验证 X11、NVIDIA 驱动、跨公网连接和时延。

## 源码构建与测试

在源码目录构建。Linux 包在 Ubuntu 22.04 x86_64 上以 Python 3.10 获取二进制轮子，build.py 对照 wheels.sha256 校验文件名和 SHA-256，在其他平台交叉打包时需下载相同轮子。第三方许可证随依赖位于 lib 下的 dist-info 目录。重新分发时请检查依赖和多媒体库的许可要求。

```sh
python3 -m pip download --only-binary=:all: -r requirements.txt -d wheels
python3 build.py wheels dist
```

Windows 在有 .NET Framework 的 PowerShell 下编译启动器。

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /target:winexe /optimize+ /out:freedesktop-0.1.1-windows.exe /resource:freedesktop.html,freedesktop.html Launcher.cs
```

安装依赖的开发环境下执行 `python test_direct.py`。在 Ubuntu 包解压目录内可用 `PYTHONPATH=lib /usr/bin/python3 test_direct.py`。浏览器互通测试 `python test_browser.py` 另需 Playwright 和 Chrome，仅用模拟图像和模拟输入，不调用桌面采集或真实输入。默认模拟配对。环境变量 FD_PIPE_TEST=1 会通过 ppng.io 传输随机测试会话的加密连接描述。

## 网页部署

GitHub Pages 从 main 分支的 docs 目录发布。修改控制端后，将 freedesktop.html 同步为 docs/index.html，再验证网页版本与被控端的兼容性。
