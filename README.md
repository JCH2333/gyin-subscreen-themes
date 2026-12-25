# Gyin Subscreen Themes · 极隐副屏现代大字主题套件（1920×480）

专为 **极隐 PSL8800（8.8 寸 1920×480 4:1 条形副屏，约 223 PPI）** 及同类 `1920×480` Windows 扩展副屏设计的现代高可读性中文主题套件。

告别官方自带的杂乱模板，提供 **米白（Warm Cream）** 与 **暗黑（Obsidian Dark）** 两套配色，字号专门按 8.8 寸物理尺寸放大 2×，正常桌面坐姿扫一眼即清晰可读。

## 效果预览

### 米白主题（默认）
![米白主题预览](docs/preview-light.png)

### 暗黑主题
![暗黑主题预览](docs/preview-dark.png)

---

## 包含的三套页面

| 页面 | 载体 | 功能与数据源 |
|---|---|---|
| **1. 模拟飞行副屏** | 独立无边框窗口 (`启动-模拟飞行副屏.bat`) | 直连 **SimConnect**（MSFS 2024/2020 实时高度、垂直速度、指示空速/地速/马赫/气温、磁航向罗盘与风矢、燃油、自动驾驶/起落架/襟翼/海压），自动融合 **Volanta / SimBrief / MSFS `.pln`** 航班号、起降机场、航程进度与 ETA；未开游戏时切入 UTC 待命时钟。 |
| **2. AI 工作台副屏** | 独立无边框窗口 (`启动-AI状态副屏.bat`) | 监控 **DSH（DeepSeek Harness）/ Codex / Claude / Antigravity** 四大 AI 工具的 5 小时 & 7 天额度、重置倒计时与本机实时工作状态（`工作中 / 刚活跃 / 待机中 / 未启动`）。全程只读本地会话与已有配置接口。 |
| **3. 硬件监控原生 `.gyin` 主题** | 导入极隐官方 Gyin center 软件 | 仅使用极隐内置硬件传感器（CPU、GPU 温/显存温/风扇/显存/频率/功耗、RAM、硬盘与 NVMe 温度、上下行网速、系统时间），同时提供 **米白版** 与 **暗黑版** 两个 `.gyin` 文件，开箱直接导入。 |

> **为什么模拟飞行和 AI 主题做成独立无边框窗口，而不是 `.gyin`？**
> 极隐官方软件（Gyin center 1.2.4）的 `.gyin` 主题仅支持静态图层与内置 PC 硬件传感器，不支持 WebView、外部脚本或 SimConnect/AI 遥测。因为 PSL8800 安装驱动后本身就是标准 Windows 扩展屏，独立无边框窗口既能 1:1 精确贴合 `1920×480` 副屏，又支持窗口内点击切换米白/暗黑与开机自启。

---

## 快速开始

### 方式 A：只用极隐官方硬件监控主题（无需 Python）
1. 从本仓库 `gyin_theme/` 目录或 [Releases](../../releases) 下载：
   - 米白版：[WarmCream-Light-CN-1920x480.gyin](gyin_theme/WarmCream-Light-CN-1920x480.gyin)
   - 暗黑版：[Obsidian-Dark-CN-1920x480.gyin](gyin_theme/Obsidian-Dark-CN-1920x480.gyin)
2. 打开极隐 **Gyin center → 主题选择 → 导入主题**，选中 `.gyin` 文件即可使用。

### 方式 B：使用模拟飞行 / AI 工作台独立无边框副屏
1. 安装 **Python 3.10+**（安装时勾选 `Add python.exe to PATH`）。
2. 从 [Releases](../../releases) 下载最新压缩包并解压（或 `git clone` 本仓库）。
3. 双击 **`安装依赖.bat`** 安装 `PySide6`、`psutil`、`SimConnect`。
4. 按需双击启动（两个窗口完全独立，各自使用随机本地回环端口，零冲突）：
   - **`启动-模拟飞行副屏.bat`**
   - **`启动-AI状态副屏.bat`**

---

## 窗口内按钮与快捷键

两个无边框窗口都会自动识别并吸附到 `1920×480` 非主屏显示器；窗口右上角内置直接可点的控制按钮，右键菜单与系统托盘图标同样支持全部操作：

- **窗口内按钮**：`自启`（一键开关 Windows 当前用户开机自启，写入 `HKCU\...\Run`，无需管理员权限）、`米白 / 暗黑`（即时切背景并记忆）、`演示`（飞行窗口预览模式）、`刷新`（AI 窗口立即刷新）。

| 快捷键 | 功能 |
|---|---|
| `C` | 切换 **米白 / 暗黑** 背景 |
| `M` | 在 `1920×480` 副屏贴合与主屏预览窗口之间切换 |
| `D` | 切换演示数据 / 实时数据 |
| `F5` | 立即刷新数据 |
| `L` | 锁定窗口位置 / 解锁左键拖动 |
| `T` | 切换窗口置顶 |
| `Esc` | 退出当前副屏窗口 |

---

## 可选个性化配置（`config.local.json`）

不要直接往 `config.json` 里写敏感信息；在同一目录新建 `config.local.json`（已被 `.gitignore` 忽略），按需覆盖即可：

```json
{
  "flight": {
    "simbrief_username": "你的SimBrief用户名"
  },
  "ai": {
    "quotacard_config_path": "可选：你的 quotacard config.json 绝对路径"
  }
}
```

- **Volanta**：飞行前正常打开一次 Volanta 刷新本地登录态，程序会自动读取 `%APPDATA%\Orbx\Volanta\Configuration\.auth` 同步当前活动航班。
- **AI 四个平台**：
  - **DSH**：自动读取 `~/.dsh/opendesign-usage.json`（或你在 `quotacard_config_path` 中配置的接口）。
  - **Codex**：自动读取 `~/.codex/sessions/**/rollout-*.jsonl`。
  - **Claude**：自动读取 `~/.claude/plugins/store/` 插件快照或 `%LOCALAPPDATA%\Claude-Data\*\plan-usage-history.json`。
  - **Antigravity**：自动读取 `%LOCALAPPDATA%\AntigravityContextMeter\accounts_v1.json`。

## 开源协议

[MIT License](LICENSE)
