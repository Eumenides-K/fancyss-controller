# FancySS Controller

FancySS 桌面管理客户端 — 通过 SSH 连接华硕路由器（官改固件 + FancySS 3.x），
提供节点管理、批量测速与代理服务控制。无需安装 Python，解压即用。

## 快速开始

1. 解压压缩包到任意目录（首次运行时程序会自动生成 `config.yaml` 与 `logs/`）。
2. 编辑 `config.yaml` 的 `router` 段，改成你的路由器信息：

   ```yaml
   router:
     host: "192.168.50.1"   # 路由器 IP
     port: 22              # SSH 端口
     username: "admin"      # 路由器管理员用户名
   ```

3. 运行 `FancySS-Controller.exe`（程序以管理员权限启动：非管理员时会弹出
   Windows UAC 确认，请选择「是」）。应用启动后会自动连接路由器并检测
   FancySS 环境。

## 认证方式（`ssh.auth_method`）

| 方式 | 说明 |
| --- | --- |
| `key` | 使用系统 OpenSSH 免密配置（`~/.ssh`），应用不保存任何凭据；Windows 需已安装系统 OpenSSH 客户端 |
| `password`（默认） | 经 paramiko SSH2 加密通道认证；密码默认仅存会话内存，重启后需重新输入 |

「记住密码」（仅密码认证）：密码经 Windows DPAPI 加密保存到
`credentials.dat`（仅当前 Windows 账户 + 本机可解密）；关闭时密码仅存
会话内存，重启后需重新输入。

## 平台说明

| 压缩包 | 适用设备 |
| --- | --- |
| `win-x64` | Windows 10 / 11（Intel/AMD 64 位），Windows on ARM64 设备也可通过系统 x64 模拟运行 |
| `win-arm64` | Windows 11 ARM64（骁龙等，原生运行） |

> 说明：PySide6（Qt for Python）官方未提供 32 位 Windows 二进制，因此无
> 32 位（x86）专用包；64 位 Windows 请直接使用 `win-x64`。
> Windows 10 未经实机验证，理论兼容（欢迎反馈）。

## 第三方组件

- **Noto Color Emoji**（Google，SIL Open Font License 1.1）：随包内嵌
  分发，用于节点名中国旗 emoji 的彩色显示（Windows 系统字体不含国旗字形）。
  许可证全文见包内 `LICENSE-NotoColorEmoji.txt`。

## 更新与数据保留

- 覆盖更新：替换 `FancySS-Controller.exe` 即完成升级；`config.yaml`、
  `credentials.dat` 与 `logs/` 与程序分离，更新时请保留这些文件。
- 日志位于程序旁的 `logs/` 目录（滚动保留，默认 10MB × 5 份）。

## 常见问题

- **连接失败**：确认路由器 SSH 已启用、IP/端口/用户名正确、`~/.ssh` 免密配置可用（密钥认证）。
- **插件不可用**：确认路由器已安装 FancySS 3.x；客户端对非 3.5.30 的 3.x 小版本提示「未通过适配验证」但仍放行操作。
- **批量测速中请勿在 Web 端同时执行配置变更**（fancyss 原生 apply 会终止测速轮）。

详细需求与设计见项目仓库文档（PRD）。
