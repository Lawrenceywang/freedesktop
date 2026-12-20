# freedesktop 0.1.2 预览版 · 直连优先

用 Windows 控制 Ubuntu 22.04 x86_64 的当前 Xorg 桌面。此版聚焦这个方向，未包含 Android、反向控制、传文件、剪贴板、音频或远程开机。无需安装 Tailscale，无需注册账号或自备服务器。

## 在线控制

[打开 freedesktop 网页控制端](https://lawrenceywang.github.io/freedesktop/)

在新版 Chrome 或 Edge 中打开上面的链接。控制端无需下载文件，Ubuntu 被控端仍需先启动并保持运行。请核对网址后再输入连接码。

## 固定配对与 6 位 PIN（main 分支）

固定配对需要一对私有文件。原版 v0.1.2 下载包不会自动绑定设备。无论使用哪种方式，都必须先获得被控端和网络管理方的授权。

1. 在已装好依赖的源码目录运行 `python make_pair.py`，在本机设置 6 位 PIN。默认写入当前用户的 `private-pair` 目录，可传入新的输出目录。每次生成的设备密钥都不同。
2. 将专属的 `freedesktop-ubuntu.pyz` 私下传到 Ubuntu 原解压目录，与 lib 同级。按 Ctrl+C 停止旧程序，在该目录执行 `/usr/bin/python3 -I -u freedesktop-ubuntu.pyz`。输入 YES 允许备用中继，或输入 DIRECT 仅直连。请保持窗口打开。
3. Windows 用 Chrome 或 Edge 打开配套的 `freedesktop-windows.html`，输入 PIN。也可在网页点“选择配对文件”，选择该 HTML。网页只读取其中的加密配对数据，不执行选中文件的脚本。可选择在私人浏览器记住这份加密数据，点“移除配对”可删除本浏览器保存的副本。
4. PIN 只用于在本机解锁 Windows 配对数据。Ubuntu 文件含设备密钥，Windows 文件含受 PIN 保护的密钥。两份文件均须保密，不要发到公共仓库、网盘或群聊。简短 PIN 不能替代对文件和设备的保护。
5. Ctrl+C 停止当前共享。以后启动同一个专属包会使用原配对。若文件外泄或需重置 PIN，请先停止共享，重新生成整对文件，停用所有旧副本。浏览器“移除配对”不能撤销其他副本。

## 从 0.1.0 或 0.1.1 升级

要使用第二次直连和备用中继，网页和 Ubuntu 被控端都需要升级到 0.1.2。先在 Ubuntu 原终端按 Ctrl+C 停止旧进程。

- **小补丁**。将 [freedesktop-update.pyz](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/freedesktop-update.pyz) 保存到原解压目录，和 host.py、pairing.py、lib 放在一起。在这个目录的终端运行 `/usr/bin/python3 -I -u freedesktop-update.pyz`。补丁包含主机程序、采集、控制和配对模块，只复用原安装目录中的 lib 依赖，无需解压补丁。以后也用这条命令启动。旧命令可能仍会启动原版，请核对终端版本。
- **完整包**。在空目录解压以下 Ubuntu 压缩包，按首次启动步骤操作。
- 在网页按 Ctrl+F5 强制刷新，检查页面显示 0.1.2，粘贴以 FD1- 开头的完整新码。

## 连接方式

- 默认先尝试 WebRTC 直连。若约 5 秒仍未连通，双方更换端口，改用第二个 STUN 服务再试。两次尝试均需要网络允许，不能保证成功。
- Ubuntu 输入 DIRECT 或网页选择“仅直连”均可禁用所有中继。两端都允许中继时，第一次直连失败后，若网页配置了单位批准的 TURN，第二次会同时尝试这个节点。页面会标明实际使用的是直连还是 TURN。没有节点请将可选项留空。
- 在 Ubuntu 输入 YES 并且网页允许中继时，如果两轮 WebRTC 均失败，会尝试通过 ppng.io 应急转发加密画面和键鼠。公共线路实测可能有数百毫秒延迟，仅建议应急。已连接后掉线需重新发起连接。配对服务本身不可用时无法启动中继。
- 自选 TURN 只在 Windows 的浏览器端配置，Ubuntu 仍需能发出 UDP。展开“可选 · 就近 TURN 中继”，填写授权的 TURN 地址（如 \`turn:relay.example.org:3478\`）、用户名和临时密码。禁止填服务商 API 密钥。应用不会将凭据写入地址栏或本地存储。节点可见 IP、时间、流量，可能产生流量费用。没有内置商用节点，不会替用户购买服务。
- 公共服务没有延迟或可用性保证。中继会增加流量和延迟，建议从“流畅”开始。请确认工作单位允许使用该第三方服务。ppng.io 应急中继依赖 HTTPS 流式上传、WebCodecs 和网页 H.264 解码，请用新版 Chrome 或 Edge。网络缓冲或不支持流式上传时仍可能失败。

## 下载预览版

[Windows 启动器](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/freedesktop-0.1.2-windows.exe) · [浏览器版](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/freedesktop-0.1.2-windows.html) · [Ubuntu 22.04 x86_64](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/freedesktop-0.1.2-ubuntu22.04-x86_64.tar.gz) · [SHA-256 校验](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/SHA256SUMS.txt)

## 首次启动

1. 在 Ubuntu 登录桌面后打开终端，运行 `echo "$XDG_SESSION_TYPE"`。输出应为 `x11`。如果是 wayland，需在现场保存工作，注销并在登录界面选择齿轮中的 Ubuntu on Xorg。若当前仅能远程访问，先保留已有连接，避免把自己锁在外面。
2. 下载 Ubuntu 压缩包，在压缩包所在目录打开终端，以普通用户执行以下两行。

```sh
tar -xzf freedesktop-0.1.2-ubuntu22.04-x86_64.tar.gz
./freedesktop/freedesktop
```

3. 核实有权共享此电脑、桌面内容及使用下列第三方服务后输入 YES。如只允许直连，请改为输入 DIRECT。请私下保存以 FD1- 开头的完整连接码，等看到“等待网页连接”。仅在自己的控制端输入，切勿转发或截图。保持终端运行。只要本次程序仍在运行，持码者可多次连接并控制整个桌面。单次只支持一台控制端。按 Ctrl+C 停止共享并撤销连接码。
4. Windows 可直接[打开网页控制端](https://lawrenceywang.github.io/freedesktop/)。若要使用本地版，双击 freedesktop-0.1.2-windows.html，用新版 Chrome 或 Edge 打开。也可以双击未签名的 exe 启动器，它将同一页面写入当前用户的 %LOCALAPPDATA%\freedesktop 并用默认浏览器打开。两者任选其一。无需管理员权限。
5. 粘贴连接码，点“连接桌面”。默认仅观看，点“开始控制”才发送键鼠。切换标签页会暂停控制。部分浏览器或系统快捷键无法传递。若延迟或丢包高，先选“流畅”。点“断开”只结束本次连接。

## 限制与隐私

- 被控端使用系统自带的 /usr/bin/python3 3.10、X11、XTEST 和系统证书，其余 Python 依赖已随包附上。没有系统服务、开机启动、登录前控制或自动解锁。请勿为此关闭锁屏、公司安全策略或防火墙。关机、休眠、注销或退出程序会影响可用性。重启程序会更换连接码。
- 直连通过 WebRTC ICE 尝试 IPv4、IPv6 和 UDP 穿透，使用 DTLS 数据通道和 SRTP。可选的 TURN 中继仍由 WebRTC 加密。ppng.io 应急中继为独立的 HTTPS 流式通道，使用 [Piping Server](https://github.com/nwtgck/piping-server) 的公共实例 ppng.io。画面和控制各用独立的一次性 AES-GCM 会话密钥和递增序号。接收端验证每帧；验证失败或心跳超时会停止会话。
- 两种方式都使用 ppng.io 传递 AES-GCM 加密的配对信息，第一次通过 Cloudflare STUN 探测地址，重试时改用 Google STUN。第三方服务可见 IP、时间、流量等元数据。请核对网页地址，妥善保管连接码，勿将其放进 URL 或截图。网络策略和 VPN 可能改变实际路径。
- 使用所有显示器的合并桌面。最高 1280×720、目标 30 fps。NVENC 初始化失败会回退到 CPU x264。顶部显示实际连接方式。WebRTC 下“网络”是候选地址对的当前往返时间，“键鼠往返”是控制通道心跳，缓冲与解码为相邻采样间隔内的均值。采集编码来自主机。应急中继显示心跳发出到收到包含回应的压缩帧的用时。各指标有重叠，不能直接相加，也不能等同于操作到屏幕显示的总延迟。
- 预览版未做独立安全审计，先用无敏感内容的会话测试。公司设备请遵守单位远程访问规定。

## 排查

- 收不到主机响应时先检查 Ubuntu 终端是否显示“等待网页连接”、连接码是否仍有效、双方时钟是否同步以及能否访问 https://ppng.io 。Windows 浏览器的 HTTPS 配对请求可能经过 Clash。
- 已配对但无法直连时检查两端网络和公司允许的 UDP、IPv6 策略。“无公网映射候选”本身不能证明哪端阻断。可以请管理员提供获准的访问路径。不要开放公网桌面端口。
- 黑屏时在本机核实当前登录的 Xorg 会话、XTEST 及终端错误。首次测试保留原本可用的远程工具。结束会话后主机可能要等心跳超时才能接受下一次连接。
- 已在 Windows 使用合成图像和模拟输入测试 H.264、数据通道、密钥校验、中继完整性、CPU 回退和 Chrome 页面互通。浏览器测试覆盖模拟配对和真实 ppng.io 加密配对，强制直连失败测试通过真实加密中继传输了合成画面和模拟键鼠。已验证首次直连失败后换端口再次直连。未在 Ubuntu 真机验证 X11、NVIDIA 驱动、指定 TURN 节点、两台异地机器之间的连接和时延。

## 源码构建与测试

在源码目录构建。Linux 包在 Ubuntu 22.04 x86_64 上以 Python 3.10 获取二进制轮子，build.py 对照 wheels.sha256 校验文件名和 SHA-256，在其他平台交叉打包时需下载相同轮子。第三方许可证随依赖位于 lib 下的 dist-info 目录。重新分发时请检查依赖和多媒体库的许可要求。

```sh
python3 -m pip download --only-binary=:all: -r requirements.txt -d wheels
python3 build.py wheels dist
```

Windows 在有 .NET Framework 的 PowerShell 下编译启动器。

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /target:winexe /optimize+ /out:freedesktop-0.1.2-windows.exe /resource:freedesktop.html,freedesktop.html Launcher.cs
```

安装依赖的开发环境下执行 `python test_direct.py`。在 Ubuntu 包解压目录内可用 `PYTHONPATH=lib /usr/bin/python3 test_direct.py`。浏览器互通测试 `python test_browser.py` 另需 Playwright 和 Chrome，仅用模拟图像和模拟输入，不调用桌面采集或真实输入。默认模拟配对。环境变量 FD_PIPE_TEST=1 会通过 ppng.io 传输随机测试会话的加密连接描述。配合 FD_RETRY_TEST=1 可模拟第一次失败并验证第二次直连，或配合 FD_RELAY_TEST=1 模拟两次失败并验证真实应急中继。

## 网页部署

GitHub Pages 从 main 分支的 docs 目录发布。修改控制端后，将 freedesktop.html 同步为 docs/index.html，再验证网页版本与被控端的兼容性。
