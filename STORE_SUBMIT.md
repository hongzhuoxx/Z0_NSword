# Z0_NSword（网剑）v0.2.10 上架 Cardputer Zero 商店说明

## 商店元数据核对

- **Package**: `netsword` (`0.2.10`, `arm64`)
- **分类（Category）**: `System Tools`
- **许可证（License）**: `GPL-3.0-only`
- **权限（Permissions）**: 仅 `network: true`，其余（含 `background_service`）全部为 `false`
- **图标**: `assets/store_icon_256.png`
- **截图**: `store-screenshots/` 内 18 张 320×170 界面截图，`app-builder.json` 引用其中 6 张核心截图（主菜单、局域网设备、Wi-Fi 分析仪、串口通讯、Modbus TCP、西门子 S7）。

本应用完全以普通桌面用户运行，无需 root、无 sudoers、无后台常驻服务。

v0.2.1 起新增「网络配置」：授权规则仅允许 netdev/sudo 组成员使用 NetworkManager 的 network-control、settings.modify.system、settings.modify.own、settings.modify.global-dns 四项授权。

## 商店预检与 polkit 安装说明

商店检测来自 CardputerZero/dev-portal 的 site/debparse.js，扫描 preinst、postinst、prerm、postrm。删除检查会把 rm 后直接写任何绝对路径的操作视为错误；权限检查也会把普通的 chmod 0644 标记为警告。此外还检测下载后直接执行、base64 解码、netcat、写入设备、磁盘格式化、认证文件、计划任务和服务启动。

商店的安装路径策略不允许 deb 直接安装到 usr/share/polkit-1/rules.d/ 或 etc/polkit-1/rules.d/。因此 v0.2.10 起：

- 规则保存在允许的 /usr/share/netsword/49-netsword.rules，随软件包更新和卸载。
- postinst 使用 umask 022 创建权限为 0644 的新文件，再原子替换 /etc/polkit-1/rules.d/49-netsword.rules，不执行 chmod。从 0.2.9 升级时替换原路径上的旧文件，只有一份生效的规则。
- 升级过程保留生效规则；卸载或清除软件包时，postrm 通过固定路径变量只删除该规则及可能残留的临时文件，撤销授权。
- 运行 python3 scripts/check-store.py --strict netsword_0.2.10_arm64.deb 可同时检查网页预检、CI 维护脚本规则、安装路径、文件权限和 root 服务。scripts/build-deb.sh 会自动运行此检查。

## v0.2.10 变更

- 修复商店预检中维护脚本的警告和错误，新增本地商店预检。

## v0.2.9 变更

- 修复 TCP 服务端无法回复客户端的问题，支持选择回复目标；UDP 默认回复最近来信地址，网页端同步支持。
- 退出应用时停止所有服务、连接、轮询和子进程，不在后台运行。
- 卡片首页图标改为与桌面图标一致的圆形网剑徽标，并添加轻量动效。

## v0.2.8 变更

- HTTP 服务端可监听所有地址或指定本机 IP，设置自动保存，机身与网页端均支持。

## v0.2.7 变更

- 修复内置键盘无法输入小数点及其他 Sym 符号的问题。
- TCP / UDP 默认监听所有地址（*），显示本机 IP；TCP、UDP、HTTP 测试服务支持双栈。

## v0.2.6 变更

- 商店图标和桌面图标改为竖直赛博剑居中，周围环绕 HUD 光环与青、洋红、绿色网络节点。

## v0.2.5 变更

- 图标与 Logo 卡片中的网络节点、连线和 Wi-Fi 信号图案更加醒目。

## v0.2.4 变更

- 修复 TCP / UDP 页面进入即闪退；修复 DNS 查询参数错误。
- 新增崩溃保护：出错写入 `~/.local/share/netsword/crash.log` 并返回主菜单。
- HTTP 工具分为客户端（自定义请求头与内容、常用请求头预设、内容模板）与服务端（可配置响应、回显模式、实时请求日志），`Tab` 切换；网页端同步支持。
- 图标与 Logo 卡片加入网络节点连线元素。

## v0.2.3 变更

- 英文显示名由 Z0_NetSword 改为 **Z0_NSword**（包名 `netsword` 不变）。
- 主菜单改为 CD 架式布局：左侧展开当前卡片，右侧 5 张等高斜排；第 1 张为动态 Logo 卡片，`Enter` 切换中英文。
- 新增 `store-screenshots/01b_main_menu_en.png`（英文 Logo 卡片）。
