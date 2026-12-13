<div align="center">

<img src="assets/logo.png" alt="FancySS Controller" width="128"/>

# FancySS Controller

**[FancySS](https://github.com/hq450/fancyss) 的 Windows 桌面管理客户端**

[![Platform](https://img.shields.io/badge/platform-Windows%20(x64%20%2F%20ARM64)-blue)](https://github.com/Eumenides-K/fancyss-controller)
[![Python](https://img.shields.io/badge/python-3.13%20%2B-blue)](https://www.python.org/)
[![fancyss](https://img.shields.io/badge/fancyss-3.x-ff5c5c)](https://github.com/hq450/fancyss)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

</div>

---

每次想在华硕 Merlin / 官改路由器上操作[科学上网](https://github.com/hq450/fancyss)，你大概都经历过这样的流程：

> 打开浏览器 → 输入 `192.168.50.1` → 登录路由器后台 → 进「软件中心」→ 找到「科学上网」→ 点开插件标签页，才能切换一个节点、跑一次测速或者开关代理。

链路长、层级深，而且：

- **操作入口藏得深** —— 高频操作（切节点、测速、开关代理）每次都要重走一遍"登录后台 → 软件中心 → 科学上网"；
- **节点切换不便捷** —— 需要在网页里翻列表找目标节点，再手动确认；
- **测速与选择割裂** —— 网页里先启动测速，等结果出来再回到列表里手动切换，两步操作来回跳；
- **缺少独立桌面入口** —— 无法从开始菜单直接管理代理服务。

FancySS Controller 把这些高频操作收进一个轻量的桌面窗口：**打开即自动连接路由器，一步完成节点切换、批量测速与代理开关** —— 不开浏览器、不进软件中心。

FancySS Controller 通过 SSH 连接华硕官改固件路由器，以原生桌面应用的方式管理 [FancySS](https://github.com/hq450/fancyss)（华硕 Merlin / 官改固件的科学上网插件）。**只调用路由器端 FancySS 的原生脚本与工具**，不在客户端重复实现任何代理与测速逻辑。

## 功能一览

### 仪表盘 —— 代理总控制台

![Dashboard](assets/screenshot-dashboard.png)

- **代理核心卡**：一键开关代理、运行状态 / 运行时长 / SOCKS 端口、守护进程健康状态；
- **当前活动节点卡**：节点名称、协议、服务器、实时延迟，一键跳转切换；
- **路由器卡**：设备型号 / IP / 架构、CPU 负载与内存占用实时指标；
- **FancySS 运行日志**：实时只读展示插件日志，支持级别过滤与复制输出；
- **同步与重启**：手动同步状态，或调用原生配置链路重启插件服务。

### 节点管理 —— 一屏看清、一键切换

![Nodes](assets/screenshot-nodes.png)

- 节点列表：状态、名称、协议、Web 延迟、操作，当前节点整行高亮；
- **一键切换**：行内点击即可切换节点，结果以路由器实际状态为准复核回显；
- **批量测速**：复用 FancySS 原生 `webtest` 能力全量测速，实时进度、完成后按延迟着色排序；
- 搜索、协议筛选、延迟升降序、分页与统计（最快节点 / 全量平均延迟）。

### 设置 —— 连接与偏好

![Settings](assets/screenshot-settings.png)

- 路由器连接配置（IP / 端口 / 用户名）与「测试 SSH 连接」；
- 密钥/密码认证方式可随时切换：

- 界面主题（浅色 / 深色 / 跟随系统）、刷新间隔、开机自启。

> 所有远程操作默认带超时与状态复核；操作结果以路由器真实状态为准，不做"发了命令就算成功"的乐观假设。

## 前置要求

- **路由器端需已启用 SSH**：先在路由器 Web 管理后台「系统管理 - 系统设置」中将「启用SSH」设置为 **LAN only** 或 **LAN & WAN**（固件默认关闭，未启用时客户端无法连接路由器）。
- 密钥认证需要系统 OpenSSH 客户端（Windows 10+ 自带，需在「可选功能」中启用）。

## 本地运行

> - Python 3.13+

```powershell
# Windows（PowerShell）
git clone https://github.com/Eumenides-K/fancyss-controller.git
cd fancyss-controller
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 运行（程序以管理员权限运行：非管理员启动时自动弹 UAC 提权；
# 首次运行自动在程序旁生成默认 config.yaml）
.venv\Scripts\python.exe main.py
```

### 开发与测试

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest              # 全量测试
.venv\Scripts\python.exe main.py --screenshot .temp\shots   # 开发辅助：连接路由器后自动截图三页（全程只读）
```

## 打包

本地打包脚本也是 CI 使用的同一套（见下节）：

```powershell
scripts\build.ps1                     # 默认：onefile + 冒烟测试 + 组装发布目录并压缩 zip
scripts\build.ps1 -Mode onedir        # onedir 布局（启动更快，无自解压）
scripts\build.ps1 -Version 1.0.0      # 版本号写入 exe 版本资源
scripts\build.ps1 -SkipSmoke          # 跳过冒烟，快速重打
```

产物输出到 `dist/release/`：`FancySS-Controller-<版本>-<平台>.zip`（内含 exe、`config.yaml` 模板与 RELEASE-README）。每次打包都会执行 PyInstaller → offscreen 冒烟启动（校验「主窗口已显示」）→ 组装发布目录 → 压缩，任一环节失败即终止。

## GitHub Actions

只有一个工作流 [`.github/workflows/release.yml`](.github/workflows/release.yml)，两种触发方式：

| 触发 | 行为 |
| --- | --- |
| 推送 `v*` 标签（如 `git tag v1.0.0 && git push origin v1.0.0`） | Windows 双架构矩阵构建 → 自动创建 GitHub Release 并上传 zip（含自动生成的 Release Notes） |
| `workflow_dispatch` 手动触发（可选填版本号） | Windows 双架构矩阵构建 → 仅上传 artifacts，不建 Release |

构建矩阵（PyInstaller 不支持交叉编译，逐架构原生构建）：

| 平台 | Runner | 说明 |
| --- | --- | --- |
| `win-x64` | `windows-latest` | Windows 10 / 11 Intel/AMD（ARM 设备经系统 x64 模拟层亦可运行） |
| `win-arm64` | `windows-11-arm` | Windows 11 ARM64 原生 |

## 已验证环境

本项目目前仅在以下环境完成实机验证：

| 项 | 环境 |
| --- | --- |
| 路由器 | [ASUS TUF-BE3600](https://www.asus.com.cn/networking-iot-servers/wifi-routers/asus-gaming-routers/tuf-gaming-3600/) |
| 固件 | [TUF-BE3600_3.0.0.6_102_34193_koolcenter_nand_squashfs-b8c7e96](https://fw0.koolcenter.com/KoolCenter_ASUS_Official_Mod/TUF-BE3600/TUF-BE3600_3.0.0.6_102_34193_koolcenter_nand_squashfs-b8c7e96.pkgtb) |
| 插件 | [fancyss_hnd_full 3.5.30](https://raw.githubusercontent.com/hq450/fancyss/3.0/packages/fancyss_hnd_v8_full.tar.gz) |

**其他路由器型号、固件版本与 fancyss 版本未经适配验证，行为可能不符预期。**

欢迎贡献代码适配不同平台。 所有与路由器端交互的命令都封装在 `core/fancyss_adapter.py` 一个适配层里，适配新版本通常只需调整该层，动手前建议先跑通 `pytest`。

## 许可

[MIT](LICENSE)
