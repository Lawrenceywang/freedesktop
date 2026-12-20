# freedesktop 0.1.3 快连

用 Windows 的 Chrome 或 Edge 控制 Ubuntu 22.04 x86_64 的 Xorg 桌面。仅在已获准的设备和网络上启动。运行期间，持有匹配的专属网页及密码的人可以查看并控制整个桌面。按 Ctrl+C 停止共享。

[下载 Ubuntu 快连版](https://github.com/Lawrenceywang/freedesktop/raw/refs/heads/main/freedesktop-quick.pyz) · [网页控制端](https://lawrenceywang.github.io/freedesktop/?v=013)

## 已有 PIN 的用户

在 Ubuntu 按 Ctrl+C 退出旧程序。将上面的下载文件放在原来的 `freedesktop-ubuntu.pyz` 旁边，在该目录打开终端运行一次。

```sh
/usr/bin/python3 freedesktop-quick.pyz --install
```

出现「0.1.3 快连」和「正在等待 Windows 连接」后，在 Windows 打开原来的专属网页。使用新网页并已记住设备时，填完六位数字自动连接。旧网页需要点连接按钮。以后在 Ubuntu 应用菜单点 **freedesktop 快连**。旧的 PIN 图标仍使用旧程序。

- 快连会复用当前包旁、`~/private-pair` 或 `~/.local/share/freedesktop` 下的专属文件，也支持已安装的旧快连包。若放在其他目录，用 `--pair /path/to/freedesktop-ubuntu.pyz` 指定文件。仅使用自己保存的文件。
- 首次下载约 50 MB 运行库并核对 SHA-256。也能将 [0.1.2 Ubuntu 运行库压缩包](https://github.com/Lawrenceywang/freedesktop/releases/download/v0.1.2/freedesktop-0.1.2-ubuntu22.04-x86_64.tar.gz) 放在快连包旁。程序只提取其中的 lib。旧 Release 的启动程序仍会要求确认。
- 该操作添加用户菜单项，保留旧图标，不设置开机自启。快连在 `~/.local/share/freedesktop-quick` 保存程序、运行库和设备密钥。不要上传该目录或专属文件。
- 在 Ubuntu 命令行加 `--direct` 可让本次会话仅尝试直连。默认直连失败时允许加密中继。Ubuntu 只接受前台终端启动。

## 首次使用

无旧设备时，运行 `/usr/bin/python3 freedesktop-quick.pyz --install --new`，自定六位密码。仅首次需要把生成的 `freedesktop-windows.html` 私下复制到自己的 Windows 电脑。可直接打开它，或在网页控制端导入一次并记住设备。以后输入密码即可，已连接且页面处于前台时可直接操作。切换标签页会暂停控制。

公开下载包不含任何设备密钥。六位密码仅用于本机解锁，不能作为设备标识。请妥善保存私有文件。关闭 Ubuntu 程序停止本次共享。若文件外泄，先停止所有旧程序，弃用旧设备密钥，并在新的私有目录重新生成一组文件。

## 传输与延迟

先尝试 WebRTC 直连，换端口和 STUN 服务重试。仍未成功时，若允许中继，将使用 ppng.io 加密转发。应急中继可能有数百毫秒延迟，需要新版 Chrome 或 Edge、WebCodecs 和 HTTPS 流式上传。连接失败或掉线后可以再次发起连接。仅使用临时连接码时可在网页配置经批准的 TURN 节点。

## 限制与隐私

- 被控端使用系统自带的 /usr/bin/python3 3.10、X11、XTEST 和系统证书，快连会在首次使用时安装其余依赖。没有系统服务、开机启动、登录前控制或自动解锁。请勿为此关闭锁屏、公司安全策略或防火墙。关机、休眠、注销或退出程序会影响可用性。临时模式重启时会更换连接码，快连会保留设备。
- 直连通过 WebRTC ICE 尝试 IPv4、IPv6 和 UDP 穿透，使用 DTLS 数据通道和 SRTP。可选的 TURN 中继仍由 WebRTC 加密。ppng.io 应急中继为独立的 HTTPS 流式通道，使用 [Piping Server](https://github.com/nwtgck/piping-server) 的公共实例 ppng.io。画面和控制各用独立的一次性 AES-GCM 会话密钥和递增序号。接收端验证每帧；验证失败或心跳超时会停止会话。
- 两种方式都使用 ppng.io 传递 AES-GCM 加密的配对信息，第一次通过 Cloudflare STUN 探测地址，重试时改用 Google STUN。第三方服务可见 IP、时间、流量等元数据。请核对网页地址，妥善保管连接码，勿将其放进 URL 或截图。网络策略和 VPN 可能改变实际路径。
- 使用所有显示器的合并桌面。最高 1280×720、目标 30 fps。NVENC 初始化失败会回退到 CPU x264。顶部显示实际连接方式。WebRTC 下“网络”是候选地址对的当前往返时间，“键鼠往返”是控制通道心跳，缓冲与解码为相邻采样间隔内的均值。采集编码来自主机。应急中继显示心跳发出到收到包含回应的压缩帧的用时。各指标有重叠，不能直接相加，也不能等同于操作到屏幕显示的总延迟。
- 预览版未做独立安全审计，先用无敏感内容的会话测试。公司设备请遵守单位远程访问规定。

## 排查

- 收不到主机响应时先检查 Ubuntu 终端是否显示“正在等待 Windows 连接”或“等待网页连接”、连接码是否仍有效、双方时钟是否同步以及能否访问 https://ppng.io 。Windows 浏览器的 HTTPS 配对请求可能经过 Clash。
- 已配对但无法直连时检查两端网络和公司允许的 UDP、IPv6 策略。“无公网映射候选”本身不能证明哪端阻断。可以请管理员提供获准的访问路径。不要开放公网桌面端口。
- 黑屏时在本机核实当前登录的 Xorg 会话、XTEST 及终端错误。首次测试保留原本可用的远程工具。结束会话后主机可能要等心跳超时才能接受下一次连接。
- 已在 Windows 使用合成图像和模拟输入测试 H.264、数据通道、密钥校验、中继完整性、CPU 回退和 Chrome 页面互通。浏览器测试覆盖模拟配对和真实 ppng.io 加密配对，强制直连失败测试通过真实加密中继传输了合成画面和模拟键鼠。已验证首次直连失败后换端口再次直连。未在 Ubuntu 真机验证 X11、NVIDIA 驱动、指定 TURN 节点、两台异地机器之间的连接和时延。

## 源码构建与测试

在仓库目录运行 `python3 build_quick.py` 生成公开包 `dist/freedesktop-quick.pyz`。构建仅打包列出的源码和未绑定设备的网页，已有输出不会被覆盖。发布时只复制该构建产物。修改网页后同步更新 `docs/index.html`，由 GitHub Pages 从 main 的 docs 目录发布。

部署开发依赖后运行 `python3 test_quick.py` 和 `python3 test_direct.py`。浏览器互通测试 `python3 test_pair.py` 及 `python3 test_browser.py` 还需要 Playwright 和 Chrome。默认使用模拟画面、模拟输入和本机信令。

原始源码启动仍支持临时连接码。运行 `python3 host.py` 共享或用 `python3 host.py --direct` 禁用中继。原版构建脚本 build.py 为旧格式预览包保留。
