# Gyin Subscreen Themes · 极隐副屏现代大字主题套件（1920×480）

专为 **极隐 PSL8800（8.8 寸 1920×480 4:1 条形副屏，约 223 PPI）** 及同类 `1920×480` Windows 扩展副屏设计的现代高可读性中文主题套件。

告别官方自带的杂乱模板，提供 **米白（Warm Cream）** 与 **暗黑（Obsidian Dark）** 两套配色，字号专门按 8.8 寸物理尺寸放大 2×，正常桌面坐姿扫一眼即清晰可读；并针对长时间常驻运行做了深度低功耗（低 CPU / GPU）优化。

## 效果预览

### 米白主题（默认）
![米白主题预览](docs/preview-light.png)

### 暗黑主题
![暗黑主题预览](docs/preview-dark.png)

---

## 包含的三套页面

| 页面 | 载体 | 功能与数据源 |
|---|---|---|
| **1. 模拟飞行副屏** | 统一无边框窗口（`启动-副屏主题.bat`，窗口内一键切换） | 直连 **SimConnect**（MSFS 2024/2020 实时高度、垂直速度、指示空速/地速/马赫/气温、磁航向罗盘与风矢、燃油、自动驾驶/起落架/襟翼/海压），自动融合 **Volanta / SimBrief / MSFS `.pln`** 航班号、起降机场、航程进度与 ETA；未开游戏时切入低功耗 UTC 待命时钟。 |
| **2. AI 工作台副屏** | 统一无边框窗口（`启动-副屏主题.bat`，窗口内一键切换） | 监控 **DSH（DeepSeek Harness）/ Codex / Claude / Antigravity** 四大 AI 工具的 5 小时 & 7 天额度与重置倒计时，精细区分 **五态**：<br>• **`待回复`（琥珀金醒目高亮）**：AI 提出问题或等待用户确认时，亮起琥珀边框、`?` 标识与顶部提醒，并流畅滚动显示具体问题；<br>• **`工作中`（翠绿活跃态）**：实时读取会话标题、进行中步骤、焦点与 AI 汇报信息，流畅滚动显示；<br>• **`刚活跃 / 待机中 / 未启动`**：界面清爽无干扰，仅显示最后运行时间。 |
| **3. 硬件监控原生 `.gyin` 主题** | 导入极隐官方 Gyin center 软件 | 仅使用极隐内置硬件传感器（CPU、GPU 温/显存温/风扇/显存/频率/功耗、RAM、硬盘与 NVMe 温度、上下行网速、系统时间），同时提供 **米白版** 与 **暗黑版** 两个 `.gyin` 文件，开箱直接导入。 |

> **为什么模拟飞行和 AI 主题做成独立无边框窗口，而不是 `.gyin`？**
> 极隐官方软件（Gyin center 1.2.4）的 `.gyin` 主题仅支持静态图层与内置 PC 硬件传感器，不支持 WebView、外部脚本或 SimConnect/AI 遥测。因为 PSL8800 安装驱动后本身就是标准 Windows 扩展屏，独立无边框窗口既能 1:1 精确贴合 `1920×480` 副屏，又支持窗口内点击切换界面、切换米白/暗黑与统一开机自启。

---

## 快速开始

### 方式 A：只用极隐官方硬件监控主题（无需 Python）
1. 从本仓库 `gyin_theme/` 目录或 [Releases](../../releases) 下载：
   - 米白版：[WarmCream-Light-CN-1920x480.gyin](gyin_theme/WarmCream-Light-CN-1920x480.gyin)
   - 暗黑版：[Obsidian-Dark-CN-1920x480.gyin](gyin_theme/Obsidian-Dark-CN-1920x480.gyin)
2. 打开极隐 **Gyin center → 主题选择 → 导入主题**，选中 `.gyin` 文件即可使用。

### 方式 B：使用模拟飞行 / AI 工作台统一无边框副屏
1. 安装 **Python 3.10+**（安装时勾选 `Add python.exe to PATH`）。
2. 从 [Releases](../../releases) 下载最新压缩包并解压（或 `git clone` 本仓库）。
3. 双击 **`安装依赖.bat`** 安装 `PySide6`、`psutil`、`SimConnect`、`zstandard`。
4. 双击 **`启动-副屏主题.bat`** 即可启动（自动记住并恢复上次使用的界面；重复启动会自动关闭旧窗口再打开新窗口，绝不重叠）。

---

## 窗口内按钮与快捷键

窗口会自动识别并吸附到 `1920×480` 非主屏显示器；右上角内置全部高频按钮，右键菜单与系统托盘图标同样支持：

- **一键切换界面（`切模拟飞行` / `切AI工作台`）**：切换时先彻底关闭前一个窗口与后台采集进程，再打开另一个界面，自动继承米白/暗黑配色、窗口位置与开机自启状态。
- **共享开机自启（`自启` / `自启开`）**：两个界面共用并互相继承同一条 Windows 当前用户自启项（`HKCU\...\Run\GyinSubscreen`，无需管理员权限），开机自动恢复上次使用的界面。
- **配色与控制**：`米白 / 暗黑`（即时切换并双界面共享）、`演示`（飞行窗口预览模式）、`刷新`（AI 窗口立即刷新）。

| 快捷键 | 功能 |
|---|---|
| `S` | 一键切换 **模拟飞行 ↔ AI 工作台**（关闭当前，打开另一个） |
| `C` | 切换 **米白 / 暗黑** 背景 |
| `M` | 在 `1920×480` 副屏贴合与主屏预览窗口之间切换 |
| `D` | 切换演示数据 / 实时数据 |
| `F5` | 立即刷新数据 |
| `L` | 锁定窗口位置 / 解锁左键拖动 |
| `T` | 切换窗口置顶 |
| `Esc` | 退出当前副屏窗口 |

---

## 低占用优化说明

为适合长时间后台常驻副屏运行，做了多项 CPU / GPU 降载设计：
- **渲染降载**：禁用未使用的 WebGL / 加速 2D Canvas / 插件 / PDF 引擎并限制内存缓存；开启 VSync 帧率同步；所有微动效与滚动字幕按条形屏实际刷新特性采用低帧步进合成，静置时近乎零重绘。
- **采集降载**：AI 端采用 `os.scandir` + 15 秒目录发现缓存 + SQLite WAL `mtime` 守卫 + 6 秒进程缓存，日常 3 秒轮询仅做极轻量 `os.stat()`；飞行端未开 MSFS 时自动降频至 0.5 Hz 待命轮询。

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
  - **DSH**：自动读取 `~/.dsh/opendesign-usage.json`（或 `quotacard_config_path` 接口）与 `~/.dsh/sessions/` 会话动态。
  - **Codex**：自动读取 `~/.codex/sessions/**/rollout-*.jsonl`。
  - **Claude**：自动读取 `~/.claude/plugins/store/`、`~/.claude/projects/` 及 `%LOCALAPPDATA%\Claude-Data\` 会话记录。
  - **Antigravity**：自动读取 `%LOCALAPPDATA%\AntigravityContextMeter\accounts_v1.json`、`~/.gemini/antigravity/conversation_summaries.db` 与 `brain/*/transcript.jsonl`。

## 开源协议

[MIT License](LICENSE)
