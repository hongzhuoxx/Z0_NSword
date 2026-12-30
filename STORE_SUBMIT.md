# Z0_NetSword（网剑）上架 Cardputer Zero 商店说明

## 商店表单文案

**一句话简介（Summary）：**
```text
网剑：局域网设备识别、Wi-Fi 分析与非root网络工具箱，支持手机网页端
```

**详细描述（Description）：**
```text
Z0_NetSword（网剑）是专为 M5Stack Cardputer Zero 打造的纯非 root 局域网设备探测与网络工具箱。

- 原生 320×170 中文界面，沿用顺手实体键盘操作（1-4 或 Z/C 切页，F/X 上下，Enter 确认，Esc 返回/退出）
- 局域网设备探测与分类：支持有线/Wi-Fi 网卡切换，结合并发 Ping/TCP 探活、内核 ARP 表、mDNS/Bonjour、SSDP/UPnP、NetBIOS 与离线 MAC 厂商库，自动识别路由器/网关、电脑、手机/平板、IoT、摄像头、NAS/服务器、打印机等类型，并高亮新增/陌生设备
- 设备详情一键联动：选中任意设备按 P/O/H 即可带入 IP 直接进入 Ping、端口扫描或 HTTP 测试
- 内置 7 合 1 网络工具箱：Ping（含实时延迟曲线与 TCP-Ping）、端口测试（预设与 Banner 抓取）、TCP/UDP 客户端与监听（≥1024）、HTTP 请求工具（耗时拆分、JSON 排版与 TLS 证书有效期）、DNS 查询、无 root 路由追踪
- Wi-Fi 分析仪：列出附近 2.4/5 GHz 热点的 SSID、BSSID、厂商、信道、信号和加密方式，支持按信号或信道排序并高亮当前连接；显示 2.4/5 GHz 信道拥挤度和推荐信道，实时显示已连接热点的信号曲线，帮助寻找信号盲区；手机网页端也可使用。扫描不会断开当前 Wi-Fi。
- 历史记录对比与导出：自动对比上次扫描的新增/离线设备，支持导出 JSON 与 CSV
- 临时手机网页端：仅在应用打开时运行于 http://<设备IP>:8089，方便大屏查看表格、打备注及输入长网址，退出应用即停

本应用完全以普通桌面用户运行，无需 root、无 sudoers、无后台常驻服务。
```

## 商店元数据核对

- **Package**: `netsword` (`0.1.2`, `arm64`)
- **分类（Category）**: `System Tools`
- **许可证（License）**: `GPL-3.0-only`
- **权限（Permissions）**: 仅 `network: true`，其余（含 `background_service`）全部为 `false`
- **图标**: `assets/store_icon_256.png`（256×256 红橙银雷达利剑配色，与 Z0_ClashAP 区分明显）
- **截图**: `store-screenshots/` 目录内的界面截图（320×170，示例数据），商店上传其中 `app-builder.json` 列出的 6 张，包括 Wi-Fi 分析仪

## 提交步骤

1. 将代码推送到 `https://github.com/hongzhuoxx/Z0_NetSword`。
2. 打开 https://dev.cardputer.cc/ 登录 GitHub，上传 `netsword_0.1.2_arm64.deb`、图标与截图。
3. 首次上架在 PR 评论区附上十几秒真机运行小视频即可。
