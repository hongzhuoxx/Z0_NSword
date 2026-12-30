# Z0_NetSword（网剑）

专为 **M5Stack Cardputer Zero**（320×170 LCD + 实体小键盘，Debian 13 arm64）设计的**纯非 root** 局域网设备探测与全能网络工具箱。

A pure **non-root** LAN device detector & network toolbox built for **M5Stack Cardputer Zero** (320×170 framebuffer UI + hardware keyboard + ephemeral mobile Web UI).

## 核心特性 / Features

- **纯非 root 合规运行 / 100% Non-root**：无 `sudoers`、无 `systemd` 后台服务、无特殊 capability，以普通桌面用户运行，退出即停。
- **局域网设备探测与智能分类 / LAN Discovery & Classification**：
  - 支持有线网口 / Wi-Fi 网卡一键切换；
  - 并发 Ping + 轻量 TCP 探活 + 读取内核邻居表（`ip neigh` / `/proc/net/arp`）；
  - 并行发起 **mDNS/Bonjour**、**SSDP/UPnP**、**NetBIOS** 与反向 DNS 查询 + 内置离线 MAC 厂商库（OUI）+ 随机隐私 MAC 识别；
  - 扫描全程持续收集重复发送的 mDNS/SSDP 响应；缺少本次响应时沿用已保存的设备信息，并在分类依据中标注 **历史记录**；
  - 自动分类：**路由器/网关、电脑、手机/平板、IoT、摄像头、NAS/服务器、打印机、未知**，并给出分类依据；
  - **新增/陌生设备高亮**（红色 `NEW` 标签），与上次扫描自动对比新增与离线设备。
- **7 合 1 网络工具箱 / 7-in-1 Network Toolbox**：
  1. **Ping**：ICMP / TCP-Ping 切换、实时延迟曲线（Sparkline）、丢包率、最小/平均/最大延迟与抖动、持续 Ping；
  2. **端口测试**：单端口、端口范围、预设组（常用/网页/远程/文件共享/摄像头/IoT），并发 TCP 探测 + 服务名 + Banner 抓取；
  3. **TCP / UDP 工具**：TCP 客户端、TCP 监听服务（端口 ≥1024）、UDP 收发与监听，支持文本/HEX 与 CRLF；
  4. **HTTP 工具**：GET/POST/HEAD、请求头与正文、耗时拆分（DNS / TCP连接 / TLS / TTFB / 总耗时）、JSON 自动排版、HTTPS 证书签发方与剩余天数、历史与收藏；
  5. **DNS 查询**：A / AAAA / CNAME / MX / TXT / PTR，支持切换系统/阿里/腾讯/Cloudflare/Google DNS；
  6. **路由追踪**：无 root 逐跳追踪（优先系统 `tracepath`/`traceroute`，内置纯 Python `IP_RECVERR` UDP 路由追踪回退）。
  7. **Wi-Fi 分析仪 / Wi-Fi Analyzer**：列出附近 2.4/5 GHz 热点的 SSID、BSSID、厂商、信道、信号和加密方式，支持按信号或信道排序并高亮当前连接；显示 2.4/5 GHz 信道拥挤度和推荐信道，实时显示已连接热点的信号曲线，帮助寻找信号盲区；手机网页端也可使用。扫描不会断开当前 Wi-Fi。 通过 NetworkManager 扫描，无重新扫描权限时使用缓存；带 ≈ 的 dBm 为根据信号百分比的估算值。
- **临时手机网页端（`:8089`）/ Ephemeral Mobile Web UI**：
  - 仅在应用打开时运行，退出自动关闭；
  - 无外部 CDN，手机/电脑浏览器访问 `http://<设备IP>:8089` 即可查看可排序设备大表、编辑设备备注、导出 CSV/JSON，填写长网址与 POST 正文并在 Zero 上执行，以及使用 Wi-Fi 分析仪。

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
| **工具页** `7` | 打开 Wi-Fi 分析仪 |
| **Wi-Fi 分析仪** `Z`/`C`、`Tab`、`1`–`3` | 切换热点列表 / 信道分布 / 实时信号 |
| **Wi-Fi 分析仪** `S` / `R` / `M` / `Enter` | `S` 按信号或信道排序；`R` 重新扫描；`M` 切换 2.4/5 GHz；`Enter` 查看热点详情或重置实时曲线 |
| **文本输入弹窗** `↑` / `↓` | 调出该工具的历史输入记录 |
| **记录页** `E` / `S` | `E` 导出 JSON；`S` 导出 CSV（保存至 `~/netsword-exports/`） |

## 数据目录与构建 / Persistence & Build

- 用户数据：`~/.local/share/netsword/`（历史扫描、已知设备、备注、输入历史、HTTP 收藏）
- 导出目录：`~/netsword-exports/`
- 打包 arm64 `.deb`：`./scripts/build-deb.sh`

## 离线厂商库与设备分类 / Offline Vendor Database & Classification

- 内置 IEEE 官方完整 MA-L、MA-M、MA-S 数据（2026-12-30 下载），去重并精简厂商名后保存为 `assets/oui.bin`。首次查询时以只读方式映射文件并进行二分查找，优先匹配更具体的地址段。
- 本地管理地址（第二个十六进制字符为 2、6、A、E）显示为 **随机MAC（隐私地址）**，并作为手机/平板的判断线索。
- 仅当前网卡的默认网关、广播 InternetGatewayDevice/WANIPConnection 等网关服务的设备，或同时满足路由器厂商、DNS 和 Web 端口条件的设备，才会标记为路由器/网关；设备详情显示分类依据。
- 更新厂商库：`python3 scripts/build-oui.py`（下载官方 CSV；也可用 `--input-dir` 指定已下载文件所在目录）。

### IEEE 数据许可 / IEEE Data License

数据来源为 [IEEE Registration Authority](https://standards.ieee.org/products-programs/regauth/) 的公开注册表。IEEE 未为该数据指定单独的开源许可证；IEEE 不对 OUI 公开列表主张版权，也不限制其分发，并建议直接从 IEEE 获取并定期更新数据（参见 [Debian ieee-data 版权说明](https://sources.debian.org/src/ieee-data/20210605.1/debian/copyright/)）。厂商名称及商标归各自所有者所有。详见 [LICENSE](LICENSE) 和 [assets/OUI-NOTICE.txt](assets/OUI-NOTICE.txt)。

## 许可证 / License

本项目代码采用 **GPL-3.0-only** 许可证开源，详见 [LICENSE](LICENSE)（含第三方字体与 OUI 数据许可说明）。
