# Z0_NetSword（网剑）v0.2.1

专为 **M5Stack Cardputer Zero** 打造的纯非 root **网络侦测 + 网络诊断 + 协议调试 + 工业 PLC 调试**口袋工具箱，原生 320×170 中文界面 + 临时手机网页端（`:8089`）。

## v0.2.1 核心更新

- **网络配置**（主菜单 → 网络侦测 → 网络配置）：通过 NetworkManager（`nmcli`）查看并设置指定网卡（`wlan0`、`eth0`、USB 网卡等）或任意已保存的 Wi-Fi / 有线网络的 IPv4 配置。
  - 模式：自动获取 (DHCP) / 手动静态 (Static)；静态模式可设置 IP 地址、子网掩码（支持 `255.255.255.0` 或 `24`，拒绝不连续掩码并同时显示两种写法）、默认网关（可留空，适合直连 PLC）、DNS（可多个，逗号分隔；DHCP 模式也可指定自定义 DNS）。
  - 有线网卡尚无保存的配置时，保存时自动创建 `netsword-<网卡>` 配置。
  - 常用方案：内置「自动 DHCP」「PLC 常用 192.168.0.200/24」「工控常用 192.168.1.200/24」，可把当前设置保存为自定义方案（`~/.local/share/netsword/ip_presets.json`，机身与网页端共用）。
  - 应用前弹出确认窗口；支持一键恢复 DHCP；权限或状态错误会显示中文提示。
  - 权限：安装时由 `postinst` 写入 `/etc/polkit-1/rules.d/49-netsword.rules`，仅允许 `netdev` / `sudo` 组成员执行 NetworkManager 的 4 项网络配置授权；卸载时由 `postrm` 删除。应用本身仍以普通用户运行，无 sudoers、无后台服务。
- 手机网页端新增「网络配置」页签。

## v0.2.0 核心更新

- **分层功能菜单与独立全屏界面**：启动即进入 4 大分类菜单（网络侦测 / 网络诊断 / 协议调试 / 工业协议），每个功能拥有独立 320×170 全屏工作区与专属按键提示。
- **短按 Esc 返回 / 长按 Esc 退出**：
  - 短按 `Esc`：逐级返回上一步（关闭弹窗 → 返回上级页面 → 返回主菜单；在主菜单短按提示「长按 Esc 退出」）。
  - 长按 `Esc`（≥ 0.75 秒）：屏幕底部显示退出进度条，从任意界面干净退出并停止临时网页端（同时保留 `Ctrl+Q` 快捷退出）。
- **Modbus TCP 点位读写**：纯 Python 实现，支持 FC01–06 / 15 / 16，支持 `BOOL` / `INT16` / `UINT16` / `INT32` / `UINT32` / `FLOAT32` / `HEX` / `STRING`，支持 `ABCD / CDAB / BADC / DCBA` 字节序切换、Modicon 地址解析、1s 定时轮询、默认只读锁 + 写入二次确认弹窗。
- **西门子 S7 点位读写**：纯 Python ISO-on-TCP（TPKT + COTP + S7comm，默认 102 端口），内置 S7-1200/1500、S7-300、S7-400、S7-200 SMART 预设与自定义机架/槽号，支持 `DB / M / I / Q` 区（如 `DB1.DBX0.0`、`DB1.DBW2`、`DB1.DBD4`、`MW10`），支持 `BOOL / BYTE / INT / WORD / DINT / DWORD / REAL / STRING / ASCII` 与默认只读锁 + 写入二次确认。
  > 现场提示：S7-1200/1500 需在 TIA Portal（博途）中开启「允许来自远程对象的 PUT/GET 通信访问」，且待读写的 DB 块需关闭「优化的块访问」。
- **串口通讯工具（UART）**：纯 Python `termios` 实现（零外部依赖），自动发现 `/dev/ttyUSB*`、`/dev/ttyACM*`、`/dev/ttyAMA*`、`/dev/ttyS*`，支持 9600–921600 波特率、数据位/校验位/停止位切换、ASCII/HEX 收发、结尾符切换与快捷指令。

## 功能总览（12 项）

| 分类 | 功能 |
|---|---|
| **网络侦测** | 局域网侦测（扫描 / 完整 IEEE 厂商识别 / 新增高亮 / 历史对比 / 导出）、Wi-Fi 分析仪（热点 / 信道拥挤 / 实时信号）、网络配置（指定网卡/网络的 IP、掩码、网关、DNS，DHCP/静态，常用方案） |
| **网络诊断** | Ping 测试（ICMP/TCP 波形）、端口扫描、非 root 路由追踪、DNS 查询 |
| **协议调试** | TCP / UDP 客户端与监听、HTTP 请求（耗时拆分与 TLS 证书）、串口通讯（UART） |
| **工业协议** | Modbus TCP 点位读写与轮询、西门子 S7 点位读写与轮询 |

## 常用按键

- **方向移动**：`↑↓←→` 或 `F/X/Z/C`
- **确认 / 进入**：`Enter`
- **返回上一步**：短按 `Esc`
- **退出应用**：长按 `Esc`（≥ 0.75 秒）或 `Ctrl+Q`
- **网络配置**：`↑↓` 选择，`Enter` 进入/编辑，`←→` 切换 DHCP/静态，`A` 应用配置，`D` 一键恢复 DHCP，`P` 常用方案（方案页 `Enter` 套用、`S` 保存当前、`D` 删除），列表页 `U` 激活所选网络、`R` 刷新
- **设备详情联动**：`P` Ping、`O` 端口扫描、`H` HTTP、`M` Modbus TCP、`N` 备注
- **手机网页端**：应用打开时访问 `http://<Zero的IP>:8089`，支持编辑共享的点位表与快捷指令，退出应用自动停止。

## 构建与测试

```bash
python3 -m unittest discover -s tests -v
bash scripts/build-deb.sh
```

## 许可协议

GPL-3.0-only。详见 `LICENSE` 与 `assets/OUI-NOTICE.txt`。
