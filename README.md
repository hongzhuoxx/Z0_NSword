# Z0_NetSword（网络侦探）

专为 **M5Stack Cardputer Zero**（320×170 LCD + 实体小键盘，Debian 13 arm64）设计的**纯非 root** 局域网设备探测与全能网络工具箱。

A pure **non-root** LAN device detector & network toolbox built for **M5Stack Cardputer Zero** (320×170 framebuffer UI + hardware keyboard + ephemeral mobile Web UI).

## 核心特性 / Features

- **纯非 root 合规运行 / 100% Non-root**：无 `sudoers`、无 `systemd` 后台服务、无特殊 capability，以普通桌面用户运行，退出即停。
- **局域网设备探测与智能分类 / LAN Discovery & Classification**：
  - 支持有线网口 / Wi-Fi 网卡一键切换；
  - 并发 Ping + 轻量 TCP 探活 + 读取内核邻居表（`ip neigh` / `/proc/net/arp`）；
  - 并行发起 **mDNS/Bonjour**、**SSDP/UPnP**、**NetBIOS** 与反向 DNS 查询 + 内置离线 MAC 厂商库（OUI）+ 随机隐私 MAC 识别；
  - 自动分类：**路由器/网关、电脑、手机/平板、IoT、摄像头、NAS/服务器、打印机、未知**，并给出分类依据；
  - **新增/陌生设备高亮**（红色 `NEW` 标签），与上次扫描自动对比新增与离线设备。
- **6 合 1 网络工具箱 / 6-in-1 Network Toolbox**：
  1. **Ping**：ICMP / TCP-Ping 切换、实时延迟曲线（Sparkline）、丢包率、最小/平均/最大延迟与抖动、持续 Ping；
  2. **端口测试**：单端口、端口范围、预设组（常用/网页/远程/文件共享/摄像头/IoT），并发 TCP 探测 + 服务名 + Banner 抓取；
  3. **TCP / UDP 工具**：TCP 客户端、TCP 监听服务（端口 ≥1024）、UDP 收发与监听，支持文本/HEX 与 CRLF；
  4. **HTTP 工具**：GET/POST/HEAD、请求头与正文、耗时拆分（DNS / TCP连接 / TLS / TTFB / 总耗时）、JSON 自动排版、HTTPS 证书签发方与剩余天数、历史与收藏；
  5. **DNS 查询**：A / AAAA / CNAME / MX / TXT / PTR，支持切换系统/阿里/腾讯/Cloudflare/Google DNS；
  6. **路由追踪**：无 root 逐跳追踪（优先系统 `tracepath`/`traceroute`，内置纯 Python `IP_RECVERR` UDP 路由追踪回退）。
- **临时手机网页端（`:8089`）/ Ephemeral Mobile Web UI**：
  - 仅在应用打开时运行，退出自动关闭；
  - 无外部 CDN，手机/电脑浏览器访问 `http://<设备IP>:8089` 即可查看可排序设备大表、编辑设备备注、导出 CSV/JSON，以及填写长网址与 POST 正文并在 Zero 上执行。

## 键盘快捷键 / Keybindings

| 按键 / Key | 作用 / Action |
|---|---|
| `1`–`4` 或 `Z` / `C`（`←`/`→`） | 切换 4 个主页面（概览 / 设备 / 工具 / 记录） |
| `F` / `X`（`↑`/`↓`） | 上下选择列表项或滚动结果 |
| `Enter` | 确认 / 开扫 / 启动工具 / 查看设备详情 |
| `Esc` / `Ctrl+Q` | 返回上级视图；在顶层视图退出应用 |
| **概览页** `I` / `Space` | 切换有线/无线网卡 |
| **设备页** `S` / `Tab` | 切换分类筛选（全部 / 新增 / 各类设备） |
| **设备详情** `P` / `O` / `H` | 一键带入当前设备 IP 跳转到 Ping / 端口测试 / HTTP |
| **工具页** `E` / `M` / `S` | `E` 编辑目标/URL；`M` 切换模式/方法/类型；`S` 切换预设/收藏/DNS源 |
| **文本输入弹窗** `↑` / `↓` | 调出该工具的历史输入记录 |
| **记录页** `E` / `S` | `E` 导出 JSON；`S` 导出 CSV（保存至 `~/netsword-exports/`） |

## 数据目录与构建 / Persistence & Build

- 用户数据：`~/.local/share/netsword/`（历史扫描、已知设备、备注、输入历史、HTTP 收藏）
- 导出目录：`~/netsword-exports/`
- 打包 arm64 `.deb`：`./scripts/build-deb.sh`

## 许可证 / License

本项目代码采用 **GPL-3.0-only** 许可证开源，详见 [LICENSE](LICENSE)（含第三方字体与 OUI 数据许可说明）。
