<p align="center">
  <img src="assets/app_icon.png" width="120" alt="Note Archiver 图标">
</p>

<h1 align="center">Note Archiver</h1>

<p align="center">把零散的学习碎片交给 AI 整理，再安全归档进 Obsidian。</p>

Note Archiver 是一个 Windows 桌面小工具：输入一段口语化笔记、刷题思路或一张学习截图，程序调用 DeepSeek 把它整理成结构化 Markdown，并推荐一个契合现有仓库目录的归档路径；你确认后，笔记会被写入本地 Obsidian 仓库。已存在的笔记只做日期追加，不会覆盖历史内容。

## 主要功能

- **碎片输入**：支持纯文字、截图，或两者同时输入；`Ctrl+V` 智能识别剪贴板里的图片或文本。
- **AI 结构化整理**：固定骨架（问题出发点 / 核心思路 / 关键代码或步骤 / 易错点与复盘），无内容的小节自动省略。
- **路径推荐与实时校验**：结合仓库现有目录与已有笔记推荐路径；输入时实时提示"新建 / 追加 / 非法"。
- **只追加不覆盖**：目标 `.md` 已存在时，追加 `---` 与 `## YYYY-MM-DD 补充`，历史内容不会被截断。
- **截图留档**：可把原图写入仓库 `assets/`，并在正文末尾插入 Obsidian 双链 `![[文件名]]`。
- **重复建档防护**：已有同主题笔记时，优先复用其路径；模型仍推荐新路径时会弹窗确认是否改为追加。
- **连续追加**：归档后保留路径，并提供「继续追加到上一篇」。
- **生成可取消**：生成期间显示已等待秒数，可随时取消，输入内容保留。
- **界面收纳**：右栏可折叠为窄窗口，支持窗口置顶。
- **配置本地保存**：仓库路径、API Key 等只写入本地 `config.json`，不会上传到任何服务器。

## 环境要求

- Windows 10 / 11（依赖 Windows 剪贴板取图与任务栏图标行为）
- Python 3.12（仅源码运行或自行打包时需要）
- 一个已存在的 Obsidian 仓库目录
- 可用的 DeepSeek API Key

## 安装与启动

### 方式一：源码运行

```powershell
git clone https://github.com/Joppi-spn/note-archiver.git
cd note-archiver
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy config.example.json config.json
```

编辑 `config.json`，至少填好 `vault_path` 与 `api_key`，然后启动：

```powershell
.\.venv\Scripts\python main.py
```

### 方式二：打包成免安装程序

```powershell
.\.venv\Scripts\pip install pyinstaller
.\.venv\Scripts\pyinstaller --noconfirm --clean --windowed --name NoteArchiver `
  --icon "assets\app_icon.ico" `
  --add-data "assets\app_icon.ico;assets" `
  --add-data "assets\app_icon.png;assets" `
  --collect-all customtkinter main.py
```

打包结果在 `dist\NoteArchiver\`。把 `config.example.json` 复制为 **exe 同级目录**的 `config.json` 并填好，双击 `NoteArchiver.exe` 即可运行。分发时请整体拷贝该文件夹（含 `_internal`），且不要把你自己的 `config.json` 一起发出去。

## 配置项

程序读取的配置文件叫 `config.json`：

- 源码运行：项目根目录
- 打包运行：`NoteArchiver.exe` 所在目录

从示例复制后填写：

```powershell
copy config.example.json config.json
```

| 字段 | 说明 |
|---|---|
| `vault_path` | Obsidian 仓库根目录的绝对路径，必须是已存在的文件夹，例如 `D:\Notes\YourVault` |
| `assets_dir` | 附件目录名（相对仓库根目录），默认 `assets`，留空会回退为 `assets` |
| `api_key` | DeepSeek API Key；留空或仍是占位符时程序视为未配置 |
| `base_url` | OpenAI 兼容接口地址，默认 `https://api.deepseek.com`，使用中转时修改 |
| `model_name` | 模型名，默认 `deepseek-flash`；设置弹窗中没有此项，需直接编辑配置文件 |

也可以通过界面右上角「⚙ 设置」修改仓库路径、附件目录、API Key 与 Base URL；保存前会校验仓库目录是否存在、Key 是否已填写。配置文件为明文 JSON，请勿提交到版本库。

## 典型使用流程

1. 在左侧输入碎片文字，或按 `Ctrl+V` 粘贴学习截图（可勾选"同时保留原图至 assets/ 并嵌入笔记"）。
2. 点击「✨ 生成结构化笔记」（或 `Ctrl+Enter`），等待 AI 返回；期间可看到已等待秒数，也可取消。
3. 检查右侧推荐的归档路径与 Markdown 正文，必要时直接修改路径或正文。路径下方会提示是新建还是追加，以及是否含非法字符。
4. 点击「✅ 确认归档至 Obsidian」。
   - 文件不存在：自动创建目录并新建。
   - 文件已存在：在末尾追加 `## YYYY-MM-DD 补充`，历史内容保持不变。
   - 勾选保留原图时，先把图片写入 `assets/`，再把 `![[文件名]]` 写入正文末尾。
5. 归档完成后路径会保留；如果还要往同一篇里记，点「↩ 继续追加到上一篇」即可。

如果仓库里已有同主题笔记，生成后会提示"可能已有相近笔记，是否改为追加"，避免同一道题或同一个知识点被建成两篇。

## 目录结构

```
note-archiver/
├── main.py                  # 入口：读取配置、设置 AppUserModelID、启动主窗口
├── requirements.txt         # 运行依赖
├── config.example.json      # 配置模板（Key 留空）
├── assets/                  # 应用图标（ico / png）
├── core/                    # 核心业务层：路径校验、提示词、编排
│   ├── vault_manager.py     # 扫描仓库、校验路径、新建/追加、保存图片
│   ├── prompt_builder.py    # 系统提示词与仓库上下文裁剪
│   └── orchestrator.py      # 调用 AI、解析 JSON、相似笔记检测
├── infra/                   # 基础设施层
│   ├── config_manager.py    # 配置读写与校验
│   ├── deepseek_client.py   # OpenAI 兼容客户端与异常翻译
│   └── image_helper.py      # 剪贴板/文件图片读取、缩放、Base64
├── ui/                      # 界面层（CustomTkinter）
│   ├── main_window.py       # 主窗口、线程调度、折叠/置顶、计时与取消
│   └── settings_dialog.py   # 设置弹窗
└── docs/                    # 设计文档与使用说明
```

分层约定：`UI → Core → Infra` 单向依赖，界面不直接发起网络请求或写文件；生成与归档都在后台线程执行，结果通过队列回到主线程更新界面。

## 技术与依赖

- **界面**：CustomTkinter（Tkinter 主题化封装）
- **模型调用**：OpenAI Python SDK，指向 DeepSeek 的 OpenAI 兼容接口，强制 JSON 输出，30 秒超时
- **图像处理**：Pillow（剪贴板取图、缩略图、等比缩放、Base64 编码）
- **运行依赖**：`customtkinter`、`openai`、`pillow`（见 `requirements.txt`）
- **打包**：PyInstaller（`--windowed`，图标与 assets 一起打入）

## 数据与隐私

- 配置只保存在本地 `config.json`，程序不会上传配置文件。
- 生成笔记时，输入文字与截图会发送到所配置的 AI 接口（默认 DeepSeek），请自行评估内容敏感性。
- 写入 Obsidian 前会做路径校验：自动补 `.md`、拦截 Windows 非法字符、拒绝逃逸出仓库根目录的 `..` 路径。
- 已存在的笔记只追加，不覆盖；图片按时间戳命名，同秒冲突自动加序号。

## 更多文档

- [使用说明与功能报告](docs/使用说明与功能报告.md)
- [系统架构设计文档](docs/系统架构设计文档.md)
- [技术可行性与技术选型报告](docs/技术可行性与技术选型报告.md)
- [开发计划与任务拆解](docs/开发计划与任务拆解.md)
- [UI/UX 与交互设计文档](docs/UI_UX%20与交互设计文档.md)
