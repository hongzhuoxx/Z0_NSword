# Z0_NSword（网剑）v0.2.3 上架 Cardputer Zero 商店说明

## 商店元数据核对

- **Package**: `netsword` (`0.2.3`, `arm64`)
- **分类（Category）**: `System Tools`
- **许可证（License）**: `GPL-3.0-only`
- **权限（Permissions）**: 仅 `network: true`，其余（含 `background_service`）全部为 `false`
- **图标**: `assets/store_icon_256.png`
- **截图**: `store-screenshots/` 内 18 张 320×170 界面截图，`app-builder.json` 引用其中 6 张核心截图（主菜单、局域网设备、Wi-Fi 分析仪、串口通讯、Modbus TCP、西门子 S7）。

本应用完全以普通桌面用户运行，无需 root、无 sudoers、无后台常驻服务。

v0.2.1 起新增「网络配置」：安装脚本 `DEBIAN/postinst` 写入 `/etc/polkit-1/rules.d/49-netsword.rules`（仅允许 netdev/sudo 组成员使用 NetworkManager 的 network-control、settings.modify.system、settings.modify.own、settings.modify.global-dns 四项授权），`DEBIAN/postrm` 在卸载时删除该规则；与已上架的 Z0_ClashAP 非 root 版做法一致，deb 包内不含 /etc/polkit-1 文件。

## v0.2.3 变更

- 英文显示名由 Z0_NetSword 改为 **Z0_NSword**（包名 `netsword` 不变）。
- 主菜单改为 CD 架式布局：左侧展开当前卡片，右侧 5 张等高斜排；第 1 张为动态 Logo 卡片，`Enter` 切换中英文。
- 新增 `store-screenshots/01b_main_menu_en.png`（英文 Logo 卡片）。
