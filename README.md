# video-to-knowledge

把公开 B 站视频转成精读笔记、时间戳逐字稿和 Mermaid 知识图。Agent 阅读原始材料并撰写笔记。Python 脚本处理提取、分块、证据复用和文件导出。

## 能做什么

- 优先提取可访问的平台字幕和 AI 字幕，缺少字幕时使用本地语音识别。
- 获取标题、投稿者、发布时间和时长，保留逐字稿时间戳与原片跳转链接。
- 按时间和文本长度分块阅读长视频，复用缓存回答后续追问。
- 根据理论课程、实操教程、商业案例和观点访谈组织精读笔记，嵌入 Mermaid 知识图。
- 按需抽帧核对 PPT、板书或界面信息，使用相对路径保存必要附件。
- 导出两份互相链接的 Markdown，支持 Obsidian 与按视频分类归档。

中文原视频的逐字稿使用简体，非中文视频保留原语言。笔记写作由使用该 Skill 的 Agent 完成，可指定额外分析重点。

## 安装与兼容

下载仓库 ZIP 并解压，或克隆项目：

```powershell
git clone https://github.com/curlyy-031203/video-to-knowledge.git
cd video-to-knowledge
```

把整个 `video-to-knowledge` 文件夹导入支持 Agent Skills 的宿主。标准目录、Windows PowerShell 命令和脚本均可独立使用。

| 环境 | 使用方式 |
| --- | --- |
| 豆包工作 | 在支持导入自定义 Skill 和运行本地 Python 的客户端导入整个文件夹。具体入口、外网和本地文件权限取决于客户端配置 |
| Codex / Claude Code | 把文件夹放进该宿主配置的技能目录，或从工作区显式要求读取 `SKILL.md`。可用自然语言指定视频及分析目标 |
| 其他 Agent | 加载 `SKILL.md`，提供 Python 执行、文件读写和视频来源网络访问。有图像能力时可读取关键帧 |

Python 3.11+。公开元数据和字幕路径使用标准库。简体导出使用轻量的 OpenCC Python 版本，缺少字幕时按需安装本地转写，备用下载和抽帧需要对应工具。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/vtk.py doctor
```

- `requirements.txt` 安装备用下载器 `yt-dlp`。平台变化时先用 `python -m pip install -U yt-dlp` 更新，再重试原链接。
- 本地转写使用 `python -m pip install -r requirements-asr.txt`。该文件包含经 Windows 实测的 faster-whisper 和 PyAV 版本组合。流水线默认 CPU/INT8 和 `small` 模型，首用下载权重到工作缓存。本地已有权重时使用 `--model 'D:\Models\whisper-small' --offline-model`。首次使用前可用 `doctor` 检查安装和 Python 导入。
- 抽帧需要 [FFmpeg 可执行文件](https://ffmpeg.org/download.html)。加入 PATH，或在 `frames` / `doctor` 使用 `--ffmpeg` 指定路径。
- Windows 命令里的视频链接、本地目录和包含空格的参数要加引号。在 macOS 或 Linux 使用 `.venv/bin/python`，其余命令形式相同。

## 运行

中文原视频的逐字稿统一使用简体，非中文原视频保留原语言。缓存保留原始文本。如果字幕语言与原音轨不一致，用 `--source-language en` 等代码指定原音轨语言。

日常固定仓库可在 Skill 根目录创建 `settings.local.json`，内容形如 `{"vault": "D:/Obsidian/Learning", "folder": "视频学习"}`。此后导出时省略 `--vault` 和 `--output` 即使用该位置。`folder` 是 Vault 内已有的相对目录，可省略。分发 Skill ZIP 时排除此个人设置文件。

向 Agent 提供视频及目标，例如「把 https://www.bilibili.com/video/BV1rz4y1Z7XT/?p=3 整理成算法复习笔记，重点解释复杂度、比较口径和原视频时间戳」。也可以按下面步骤逐个运行命令。

```powershell
$video = 'https://www.bilibili.com/video/BV1rz4y1Z7XT/?p=3'
python scripts/vtk.py prepare $video --cache '.vtk-work' --language en
python scripts/vtk.py plan $video --cache '.vtk-work'
python scripts/vtk.py chunk $video --cache '.vtk-work' --start 1 --end 10
python scripts/vtk.py search $video --cache '.vtk-work' --term sort --term complexity
python scripts/vtk.py frames $video --cache '.vtk-work' --at 00:01:20 --at 00:02:00
python scripts/vtk.py export $video --cache '.vtk-work' --draft 'draft.md' --output 'notes' --category 理论课程 --tag 算法 --date 2026-11-29
```

`chunk` 的开始和结束索引来自 `plan`，从 1 起且包含两端。上面的数字用于展示单次读取，完整分析应覆盖清单给出的全部范围。可用 `--max-chars` 或 `--max-seconds` 调整分块。省略 `?p=3` 或 `--part` 会处理所有分 P。短链和 av 号由 `prepare` 解析，后续命令使用它返回的 BV 号和分 P。`search` 是本地字面检索，可以同时传中英文关键词。

`draft.md` 由 Agent 根据视频正文撰写。`--category` 接受理论课程、实操教程、商业案例、观点访谈。Agent 根据正文选择一个主分类，也可以遵从用户指定的类别。

```text
notes/
└── 理论课程/
    └── 基础算法知识总结/
        ├── 学习笔记.md
        ├── 完整逐字稿.md
        └── attachments/  （有引用截图时才创建）
```

写入 Vault 时，可把 `--output 'notes'` 换成 `--vault 'D:\Obsidian\Learning'`，也可以加 `--folder '视频笔记'`，把分类目录放进 Vault 中已有的「视频笔记」。`--folder` 已指向同名分类目录时直接复用该目录。打开「分类 / 视频标题 / 学习笔记.md」，在 Obsidian 阅读视图查看 Mermaid。笔记和逐字稿使用相对链接互相跳转。

目录名默认取视频标题。单独处理多 P 投稿中的一个分 P 时取该分 P 的标题。脚本会转换 Windows 文件名中的禁用字符，并截短特别长的标题。同名目录已存在时会保留原文件并报错，可改用其他输出位置。

观点访谈使用 `01-观点访谈/01-1-视频标题`，随后依次为 `01-2-视频标题`、`01-3-视频标题`。脚本按已有最大编号加一分配序号，不填补旧编号空缺。同名视频已经存在时提示检查已有笔记。其他分类沿用现有目录规则。

缓存存放视频元数据、逐条转写和按需关键帧。临时下载的音视频在命令退出时清理。缓存适合留在 Vault 外，便于后续问答及手动管理。换模型、切换首选字幕语言或重取内容时使用 `--refresh`。任何对 Vault 的写入由 `export` 执行。

## 当提取失败时

| 状态 | 处理方式 |
| --- | --- |
| 字幕为空或提示登录 | 自动尝试公开音轨加本地 ASR。用 `--subtitle-language zh` 优先选择能访问的中文轨，用 `--no-asr` 只检查字幕 |
| 反爬、地区或登录限制、视频删除、公开音轨不可下载 | 报告失败分 P 和错误，核实在普通浏览器能否观看。若用户有对应字幕，先取得或复用视频元数据，再用 `prepare 链接 --import-subtitles 'P3.srt'` 导入单 P。接受 UTF-8 SRT、VTT、B 站 `body` JSON 或下述片段 JSON |
| 转写偏差、视频含纯画面、文本覆盖不足 | 选择正确语种、模型或替代后端。`--prefer-asr` 可明确指定重做语音转写。比对音频/画面和字幕时间，标注无法确认的位置 |
| `prepare` 退出码 2 | 至少一个分 P 未成功。成功结果保留。先修复失败分 P，再导出整条视频，也可按明确指定的单 P 导出 |
| 没得到正文 | 输出原因及恢复路径。已有元数据仍可用于定位，不能替代正文 |

### 替换本地转写后端

`prepare --backend-script 'D:\Tools\transcribe_local.py'` 通过当前 Python 解释器调用用户信任的脚本。它接收 `--input 绝对媒体路径`，同时在显式设置时接收 `--language 语言代码`。标志和路径以独立参数传入。向 stdout 输出单个 UTF-8 JSON 对象，日志写 stderr，失败退出非零。时间单位为秒。

```json
{
  "origin": "本地转写引擎名称",
  "language": "zh",
  "media_duration": 16.8,
  "segments": [
    {"start": 2.15, "end": 5.72, "text": "这里是实际识别得到的内容。"}
  ]
}
```

`origin`、`language`、`media_duration` 可省略。传入已知时长可以检测明显的媒体截断。只选择可信脚本。Skill 默认没有云端转写或 Cookie 接口，也不会上传本地媒体和 Vault 内容。

## 平台扩展

优先验收 B 站普通公开视频。增加新平台时替换来源适配器，输出同样的元数据、分段身份、字幕片段和跳转链接，复用本地转写、分段、搜索与 Markdown 导出。抖音、YouTube、独立本地视频尚未集成。

技术取舍、源码审阅和许可证在 [references/upstream.md](references/upstream.md)。格式遵循 [Agent Skills 规范](https://agentskills.io/specification)，笔记使用 Obsidian 的 [属性](https://obsidian.md/help/properties) 和 [Mermaid](https://obsidian.md/help/advanced-syntax)。

## 验证与当前范围

在 Windows 11、Python 3.12 上使用公开 B 站视频测试了获取元数据、公开音轨下载、本地转写、分块阅读、抽帧、缓存追问和 Markdown 导出。CS50 样片生成了 84 条片段，另一段 16 分 26 秒的中文视频生成了 574 条片段。中文简体转换、英文原文保留、分类编号以及已有文件保护也通过了检查。

Obsidian 1.15.1 阅读视图已验证 YAML 属性、Mermaid、公式、表格、截图和两个 Markdown 文件之间的跳转。豆包工作的客户端内执行尚未验收。公开视频的字幕和音轨可用性仍受平台接口、登录及地区限制影响。机器转写中的同音词和专名需要结合原片核对。

## 许可与致谢

项目使用 [MIT 许可证](LICENSE)。B 站公开提取逻辑部分改写自 [Rimagination/bili-note](https://github.com/Rimagination/bili-note)，保留其 [版权与许可声明](references/bili-note-LICENSE.txt)。其他参考项目、复用范围及依赖说明见 [上游审阅记录](references/upstream.md)。
