# 上游审阅与技术选型

简体字形导出使用 [opencc-python-reimplemented](https://github.com/yichen0831/opencc-python)，采用 Apache-2.0 许可证，作为纯 Python 依赖安装。运行繁简转换时在本机处理文本。

审阅于 2026-11-29。使用下列源码提交和各仓库的许可证文本。代码审阅面向视频提取、转写、认证、网络请求和文件落盘的相关路径。

| 项目 | 许可证与审阅版本 | 可以复用的做法 | 取舍 |
| --- | --- | --- | --- |
| [Rimagination/bili-note](https://github.com/Rimagination/bili-note/tree/08fe81297ef876a668a7e187409fa2c3366b9faa) | MIT · `08fe812` | 标准库获取公开视频信息、分 P、字幕 JSON 和 DASH 音轨。原仓库还有浏览器登录态、评论归档、关键帧与多个转写后端 | 直接改写公开获取路径，保留许可证。移除浏览器调试端口、登录态和评论依赖，为 URL、重定向、响应大小与媒体完整性增加校验 |
| [lycohana/BiliSum](https://github.com/lycohana/BiliSum/tree/2ce5409a3a843729781cde203d3627cad77a1a17) | MIT · `2ce5409` | 通过 yt-dlp 解析，支持分离转写后端及本地执行 | 现有架构包含桌面端、服务和知识库。只借鉴后端解耦，避免引入服务、云端转写配置或浏览器凭据处理 |
| [PolinniZhong/doubao-video-knowledge-extractor](https://github.com/PolinniZhong/doubao-video-knowledge-extractor/tree/c47d7b67e525a58750dddb6e5235515c4d2426e0) | MIT · `c47d7b6` | Python 命令行、FFmpeg 抽帧及豆包工作流 | 转写路径涉及飞书，也可接收平台 Cookie。保留可用性思路，使用本地转写、通用脚本和宿主的图像分析能力 |
| [juejuexuan/bilibili-analyze-skill](https://github.com/juejuexuan/bilibili-analyze-skill/tree/cd4c50037f9153395bb06d4aa970c7b0af756385) | MIT · `cd4c500` | 先查字幕，再用 Whisper 转写，最后按段分析和导出 | 参考阶段设计。使用现成工具作为可选依赖，避免引入两套 Whisper、固定 HTML 构建及额外截图流程 |

`scripts/bilibili.py` 的公开 API 与 DASH 取流改写自 `bili-note/scripts/extract_bilibili.py` 的相关逻辑。保留原版权和 [MIT 许可证](bili-note-LICENSE.txt)。其余三个参考项目用于比较和设计调研。

运行时复用 [yt-dlp](https://github.com/yt-dlp/yt-dlp)、[faster-whisper](https://github.com/SYSTRAN/faster-whisper) 以及可选 [FFmpeg](https://ffmpeg.org/)。发行包内没有第三方二进制或模型权重，依赖由用户从各自官方来源安装。脚本以独立参数调用进程，禁用 yt-dlp 的用户配置与插件，只用已校验的 B 站视频链接作为网络下载输入。转写默认在本机进行，首次使用模型可能需要联网下载权重。
