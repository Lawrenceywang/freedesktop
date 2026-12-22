# freedesktop · 网页 0.2.7

[打开手机和 Windows 控制网页](https://lawrenceywang.github.io/freedesktop/?v=0.2.7) · [下载 Ubuntu 快连包](https://github.com/Lawrenceywang/freedesktop/raw/refs/heads/main/freedesktop-quick.pyz)

Windows 和手机用浏览器控制已登录的 Linux Xorg 桌面。Linux 窗口显示本机 ID 和 6 位数字密码，网页上的**用户名就是本机 ID**。ID 和密码在重启后保留。一个 Linux 窗口同时接受一台控制端。

## 在个人设备上记住登录

在输入六位密码前勾选「记住账号和密码」。Linux 确认密码正确后，浏览器会记住最近一次选择保存的账号。即使随后直连失败，也能点击「连接桌面」重试。下次在同一浏览器打开该网站会显示用户名和「已记住密码」，点击连接才会使用保存的密码。换用户名需重新输入密码。Linux 改密码后，在密码框输入新密码，验证成功会更新保存的记录。

点击「清除已保存的登录」或取消勾选即可删除网页保存的记录。浏览器自带密码管理器中的记录需在浏览器里单独管理。无痕浏览、禁止网站存储或清理网站数据时，登录记录可能无法保留。

账号和密码经 Web Crypto 加密后保存在当前网站的 IndexedDB 中。浏览器也保存解密所需的密钥。使用同一浏览器配置的人和同源脚本可能使用这份登录，请勿在公用设备上勾选。

## 手机跨网络连接

通常请打开[优先直连入口](https://lawrenceywang.github.io/freedesktop/?v=0.2.7)。只有直连经常失败时才用[仅中继入口](https://lawrenceywang.github.io/freedesktop/?v=0.2.7&relay=1)。后者的网址带有 `relay=1`，即使两端能直连也会跳过探测。点“改为优先直连”即可切回。手机无需填写 TURN 地址或设置端口转发。

**网页 0.2.7 搭配 Linux 快连 0.2.6**。已在运行的 0.2.6 主机无需重启。登录后点桌面顶部的往返时间或波形按钮，查看实际选中的直连、TURN 或加密中继线路。浏览器提供地址族信息时，直连会标注 IPv4 或 IPv6。

公共网页首次直连失败时，两端会重新收集地址并再尝试一次，手机无需重新输入密码。第二轮使用新的 WebRTC 连接，调换 STUN 节点顺序，并给网络探测留出更长时间。未启用 H.264 或没有 WebRTC 候选时可直接走加密中继。专用站点继续使用站点配置的 ICE 服务。

只测试直连时，先关掉旧窗口，在 Linux 桌面终端运行以下命令，然后打开上面的优先直连入口。两次直连都失败时将停在登录页。重新从应用菜单启动可恢复默认的自动中继设置。仅直连模式仍使用 HTTPS 信令和 STUN 交换连接信息。

```sh
python3 ~/.local/share/freedesktop-quick/freedesktop-quick.pyz --direct
```

连接详情或失败提示会显示两端的地址映射情况。「映射随目标变化」表示同一个本地端口访问不同 STUN 节点时得到不同的映射。「多点映射一致」只适用于这次观测。浏览器隐藏本地端口或可比较的响应不足时，页面会标明未知。没有 STUN 映射仍可能通过局域网或 IPv6 直连。切换手机数据卡或 Wi-Fi 后，断开并重新登录即可重新探测。

默认模式下直连失败后，双方会切换到 [Piping Server](https://github.com/nwtgck/piping-server) 的 ppng.io 公共实例。页面显示「加密中继」。中继需要双方都能访问 ppng.io，依赖该公共服务的可用性，可能有数百毫秒甚至更长延迟。使用 `--direct` 可以拒绝中继。专用站点保留自己的 TURN 配置，不能自动转到公共服务。

## 开始使用

1. 在 Ubuntu 22.04 x86_64 的图形桌面运行下方命令。首次下载约 50 MB 运行库并校验 SHA-256。安装完成后可以从应用菜单打开 **freedesktop 快连**。也可以省略 `--install`，仅运行本次程序。
2. 打开应用会自动进入 **等待连接**，无需在 Linux 上点确认。首次启动会生成 9 位 ID 和 6 位密码。要查看或修改凭据，先点 **暂停共享**，点密码框右侧的眼睛即可查看。可直接修改两个字段，点 **恢复共享** 自动保存并重新等待连接。ID 支持中英文、数字、点、下划线和短横线，英文不区分大小写。前导零会保留。
3. 在 Windows 的 Chrome、Edge 或手机的新版浏览器打开固定网页，输入用户名和密码。输完第六位自动连接。单击 **断开** 后可以换设备登录。
4. 在 Linux 点 **暂停共享** 或关闭窗口可以立即停止远控。最小化不影响共享，手动暂停后最小化再还原仍会保持暂停。下次打开应用时自动等待登录。程序不会设置开机自启。

```sh
/usr/bin/python3 freedesktop-quick.pyz --install
```

需要 GTK 3、PyGObject、X11 和 XTEST。使用当前用户运行，不用 sudo。Wayland、登录前控制、解除锁屏和多用户并发均未实现。旧版配对文件与新版协议不通用。新程序不会读取或删除旧设备密钥。

## 选择固定网页

| 使用方式 | 网页 | 网络条件 |
| --- | --- | --- |
| 专用公网服务，推荐 | 下方部署的 HTTPS 域名 | 两端主动向外建立连接。可通过 TURN 中继跨运营商、移动网络和部分受限网络 |
| 公共信令 | [GitHub Pages 控制网页](https://lawrenceywang.github.io/freedesktop/?v=0.2.7)，也可在电脑本地打开下载的 `freedesktop.html` | WebRTC 优先，直连失败时通过 ppng.io 加密中继。手机不需流式上传或 WebCodecs |

没有配置专用服务时，Linux 窗口显示 GitHub Pages 地址。手机打开后应看到「连接 Linux 桌面 0.2.7」和用户名、密码两个输入框。如果仍看到旧版配对文件入口，请使用上方带版本号的链接。配置了专用服务后，改用 Linux 窗口显示的专用域名，公共网页无法连接专用服务上的设备。

## 部署公网服务

准备一台到两端往返时间都低的 Linux 公网服务器，安装 Docker Compose v2。将域名的 A 记录直接指向服务器。使用项目根目录或解压构建生成的 `freedesktop-server.zip`。下列域名和 IP 是示例。

```sh
cd deploy
python3 init.py desk.example.com 203.0.113.10
docker compose up -d
```

- 如果云主机网卡只有内网地址，初始化时附加 `--local-ip 10.0.0.8`，替换为实际地址。公网 IP 要正确映射到该网卡。
- 服务器需要 TCP 80、443 供 Caddy 签发证书和提供网页，TCP/UDP 3478 和 UDP 49160–49259 供 TURN 使用。信令进程只在 127.0.0.1:8080 监听。被控电脑无需开放入站端口。TURN 端口配置参见 [coturn 容器说明](https://github.com/coturn/coturn/blob/master/docker/coturn/README.md)。
- `init.py` 生成 `.env` 和 `host.local.json`，不会覆盖现有文件。`.env` 仅留在服务器。将 `host.local.json` 通过可信方式放在被控 Linux 的 `~/.config/freedesktop/config.json`，权限设为 600，重新打开 Linux 应用。该文件只用于主机注册，控制端始终只输入用户名和密码。
- 使用 `--config 文件路径` 可临时指定配置。也可用 `FD_SITE` 和 `FD_HOST_TOKEN` 设置站点根地址和主机注册令牌。使用 `--direct` 禁用中继。应用菜单默认读取上述标准路径。
- 生产环境使用自己控制的站点和信令服务。网页代码和信令服务属于信任边界。六位数字的组合有限，请勿复用其他密码。个人设置以可读取的形式保存在仅本人可读写的 `~/.config/freedesktop/profile.json`，不要公开、同步或提交此文件和服务配置。

## 代理与直连

公共模式会向 Cloudflare（`stun.cloudflare.com:3478`）和 Google（`stun.l.google.com:19302`）发送 STUN 地址探测。这些服务能看到请求的来源 IP 和端口，探测不传输密码、桌面或控制操作。主机会优先使用有默认路由的网卡，交错尝试 IPv6 和 IPv4。存在常规网络时，不使用已识别的 Clash 虚拟地址和容器网桥。保留普通 VPN 网卡候选。快连不会修改系统路由、防火墙或代理规则。

系统代理和 TUN 影响本机的出站路径。即便进程已经走 DIRECT，运营商或路由器的 NAT 仍可能使对端无法连接。两端都要能访问公共信令服务。浏览器把公网地址误判为局域网时，可检查本机 DNS 是否将 ppng.io 解析为代理软件的虚拟 IP。

快连默认使用系统 Python 3.10。若需要用程序路径单独分流，支持在快连安装目录放置名为 `freedesktop-linux` 的系统解释器副本。仅在副本与系统解释器逐字节匹配、由当前用户拥有且其他用户不可写时使用。更新系统 Python 后请同步副本。快连本身不修改代理设置。

## 显示器与清晰度

- 网页顶部并排显示 **屏幕 1**、**屏幕 2** 和 **全部屏幕**。按屏幕位置从左至右编号，星号标注主屏，高亮表示当前画面。点按钮切换，鼠标坐标跟随切换。Xorg 如果只报告一个宽高比达到 3:1 的超宽桌面，会额外提供左右半屏。改变显示器布局后重新连接即可刷新。
- 文字太小时选 **清晰** 或 **原生**，再点 **1:1** 按视频像素显示。在小屏幕上点 **平移**，拖到要操作的位置后点 **结束平移**。点 **适配** 回到全景。手机横屏能显示更多内容。
- 异地默认显示主屏。在被控 Linux 本机打开控制网页时，网页标题会带临时窗口标记。X11 识别到标记后，按钮会标注 **本机窗口**，优先显示另一屏。主动切回或选择全部屏幕时，视频中会遮住控制窗口所在区域，移开窗口即可查看。只在本机匹配标题，不传输窗口标题。
- 某些内嵌浏览器不会将网页标题同步到 X11 窗口，无法自动识别时，直接点另一屏的按钮。窗口遮挡只用于减少画面嵌套，不能用来隐藏敏感内容。
- 自动档默认按单屏最高 1920×1080 传输，持续拥塞时逐级降低，稳定后再提升。真实分辨率和帧率取决于屏幕、[浏览器提供的 H.264 接收能力](https://www.rfc-editor.org/rfc/rfc6184.html#section-8.1)与网络。不会放大原本较小的桌面。点连接详情查看实际视频尺寸。

| 档位 | 横屏最大画面 | 目标帧率上限 | 编码码率上限 |
| --- | --- | --- | --- |
| 原生 | 2560×1440 | 30 fps | 18 Mbps |
| 清晰 | 1920×1080 | 60 fps | 12 Mbps |
| 流畅 | 1280×720 | 60 fps | 6 Mbps |
| 省流 | 960×540 | 45 fps | 2.8 Mbps |

上表为 WebRTC 上限。加密 HTTPS 中继使用 JPEG 局部更新，首帧和切屏先发完整画面。画面超过 144 KiB 时先发预览，再按最新桌面分块恢复细节。画布和操作坐标保持不变。省流和流畅最高 18 fps，清晰与原生最高 1080p、15 fps。网页会显示控制往返，中继不提供 WebRTC 视频标记测量。浏览器长时间挂起或解码确认超时，中继会停止并释放输入。

## 操作与延迟

- 电脑支持鼠标、滚轮、拖动和物理键盘。手机支持点按左键、长按右键、单指拖动、双指滚动。底部工具栏可以横向滚动。点 **键盘** 使用系统输入法，点 **发送** 提交文字。中文依赖 Linux 应用支持 GTK / IBus Unicode 输入，英文符号按 US 键盘布局处理。部分系统快捷键会被本地系统或浏览器拦截。
- 切到后台暂停控制并将画面降到 2 fps，回到网页点 **恢复控制**。失焦、掉线和停止共享时释放按键。主机在浏览器计时器受限时主动探测，前台和后台分别容忍 18 秒和 90 秒的完全失联。浏览器被系统回收后需要重新登录。
- 控制与鼠标移动两条通道都能回传最近一次控制心跳的确认。前台超过 3 秒没有确认会暂停输入，Linux 在 4 秒收不到有序心跳时释放按键。恢复后会保留手动暂停状态。WebRTC 超过 12 秒仍无确认或连接已断开时，网页会在 55 秒内最多重连 5 次。可随时取消。
- 加密中继收到首帧并确认操作通道后才进入桌面。掉线时会显示原因和重连进度，继续用中继尝试恢复。网页超过 4 秒没有新鲜心跳先暂停输入，已认证的迟到回执仍可证明连接存活。屏幕静止时，主机会填充小包以促使移动网络及时转发。连续 18 秒没有任何控制确认时才触发超时重连。
- 自动重连使用只驻留在内存的临时凭据，经已建立的 WebRTC 或加密中继通道下发，掉线后 60 秒内有效。连接恢复时更换凭据。中继重连过程中，如果新凭据还没送达就再次断线，可在原有效期内重试。网页确认收到新凭据后，原凭据立即失效。手动断开、关闭网页、重新启动 Linux 共享或超时后需要重新登录。升级时请同时更新 Linux 端和网页。
- **50 ms 是控制消息到画面回显的目标**。点上方的往返时间打开连接详情。网络往返、控制往返、采集编码、接收缓冲和解码各自统计，有重叠。点 **测量画面回显** 时，主机在下一次采集时给视频左上角临时加标记。浏览器识别实际返回的视频帧，使用预计显示时间统计 20 次采样的中位数和 P95。不含应用处理、物理显示器响应或手指按下到浏览器收到事件的时间。浏览器不支持视频帧回调时无法测量。
- 主机固定使用 CPU x264 低延迟编码，跳过可能导致进程崩溃的 NVIDIA 驱动初始化。CPU 负载高时可选省流量档。尽量使用低往返的直连或就近的 TURN 节点。实际公网时延受距离、拥塞、设备性能和屏幕刷新率影响。

## 工程结构

- `desktop/window.py` 管理 GTK 主窗口和共享线程。`host.py` 负责登录、单个会话和清理。`desktop/access.py` 管理个人设置、一次性登录挑战和限速，连续五次密码错误暂停登录一分钟。
- `desktop/signaling.py` 和 `server/broker.mjs` 在 HTTPS 上交换登录与连接信息。浏览器用主机当次公钥封装挑战、密码和随机会话密钥，凭据及 SDP 使用 AES-GCM 传送。专用服务为两端签发[限时 TURN 凭据](https://github.com/coturn/coturn/blob/master/examples/etc/turnserver.conf)。公共模式的信令地址由 ID 和密码派生，服务方能观察连接元数据。公共模式不适合敏感桌面。
- `desktop/relay.py`、`desktop/relay_video.py` 和 `web/relay.js` 实现备用中继。每次登录使用独立的双向密钥，以 AES-GCM 和递增序号保护画面与控制批次，收到浏览器首帧确认后才允许控制。第三方可以观察 IP、时间、流量等元数据。信令服务和提供网页的站点仍须可信。
- `desktop/ice.py` 和 `desktop/interfaces.py` 管理 Linux 端网卡选择、同一 UDP 端口上的多点 STUN 探测和迟到的连接检查。适配的 aiortc 和 aioice 版本固定在 `requirements.txt`。更换版本后需验证 BUNDLE 候选地址和两轮重试。
- `desktop/peer.py` 建立 WebRTC，视频走 H.264/SRTP。控制消息走可靠有序数据通道，鼠标移动走无重传通道并丢弃迟到的位置。`desktop/video.py` 单线程采集编码，不排队补帧。`desktop/session.py` 和 `desktop/x11.py` 管理输入和按键释放。
- `web/` 是浏览器源码。构建脚本生成单文件网页和公开包，无需 npm 打包。部署后重启 broker 以载入新网页。

## 开发和构建

```sh
python3 build_quick.py
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 host.py
```

`build_quick.py` 会同步生成 `freedesktop.html`、`docs/index.html`、`freedesktop-quick.pyz` 和 `dist/` 下的交付包。离线版可用 `python3 build.py wheels dist` 从 `wheels.sha256` 指定的 Ubuntu wheel 构建。

```sh
python3 -m unittest -v test_access test_quick test_direct test_viewer test_relay test_relay_video test_ice test_interfaces
node test_ice.mjs
python3 -m pip install playwright
python3 test_browser.py
python3 test_remember.py
python3 test_relay_browser.py
python3 test_relay_browser.py --direct-failed
python3 test_relay_browser.py --retry-success
python3 test_relay_browser.py --no-ice
python3 test_relay_browser.py --no-h264
python3 test_relay_browser.py --buffered
python3 test_relay_browser.py --relay-only
python3 test_relay_browser.py --slow-control
python3 test_relay_browser.py --aborted
python3 test_relay_browser.py --large-first
python3 test_relay_browser.py --reconnect
python3 test_local_viewer.py
```

在已安装快连运行库和 Xvfb 的 Linux 上，可运行 `python3 test_linux_app.py`。测试使用临时用户目录和虚拟屏幕，检查打开应用自动注册、暂停和恢复、默认编码器、画质切换与退出。

浏览器互通测试使用本机 Chrome、Node.js 22 或更新版、回环网络和模拟输入，不访问真实桌面。`test_local_viewer.py` 额外需要 Xvfb，在同一虚拟桌面运行浏览器与采集端，检查本机窗口定位、遮挡及移动后切屏。测试覆盖公网服务的本机信令链路、模拟公共信令、双屏切换、1:1 平移、触摸输入、心跳丢失、后台计时器停顿、输入释放和 WebRTC 断线重连。跨公网、真实 TURN、Windows 和实体手机的表现需要在目标环境中测量。
