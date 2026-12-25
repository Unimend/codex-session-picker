# Codex Session Picker · 会话迁移助手

在本机挑选 Codex 历史对话，按项目查找，导出 Markdown 或原始会话日志。无需 API Key 或网站账号。此项目由社区独立开发，与 OpenAI 和 Orca 没有关联。

**[下载 Windows x64 便携版](https://github.com/Unimend/codex-session-picker/releases/latest/download/codex-session-picker-windows-x64.zip)** · [所有版本与校验文件](https://github.com/Unimend/codex-session-picker/releases) · [MIT 许可](LICENSE)

**适合** 换电脑前备份选定的记录、整理项目问答、制作可读的离线笔记。

**范围** 只读取本机的 Codex 会话。工具不会替你登录、同步云端历史、复制项目目录或写入目标客户端的数据库。原始日志能否续聊取决于目标客户端、工作区与记录完整性。

## 快速启动

| 系统 | 启动方式 |
| --- | --- |
| Windows x64 便携版 | 完整解压 `codex-session-picker-windows-x64.zip`，双击 `Start.cmd`。压缩包已包含 Python。 |
| Windows 源码版 | 安装包含 SQLite 和 Zstandard 的 Python 3.14，在项目目录运行 `py -3.14 app.py`。 |
| macOS / Linux 源码版 | 准备 Python 3.14，然后在项目目录运行 `python3.14 app.py` 或 `sh start.command`。 |

程序通过默认浏览器打开仅在本机运行的中文界面。保持终端窗口打开。若浏览器没有弹出，在同一台电脑上打开终端显示的完整链接。不要分享链接或包含它的截图。完成后在终端按 Ctrl+C。关闭网页后，服务会在约 5 分钟没有新请求时退出。

### 先用示例试一遍

在解压目录打开终端，运行以下命令之一。演示模式使用临时生成的虚构会话，导出的示例 ZIP 仍会保存在本机。

```powershell
.\Start.cmd --demo
```

```sh
python3.14 app.py --demo
```

### 选择和导出

1. 从「全部对话」开始，或点击左侧项目。选择「含归档」查看旧记录。找不到项目时，也可以在「未分项目」中按标题、工作目录名或会话 ID 搜索。
2. 按创建月份筛选，按最近更新、创建时间或大小排序。表头复选框只影响当前筛选结果，可以跨项目勾选。进入「已选择」核对全部勾选项。
3. 点击「核对并导出」，选择格式。点击「检查敏感信息」可在本机检查常见风险特征。手动核对内容和权限后，再确认导出。
4. ZIP 默认写入用户主目录下的 `Downloads/Codex-Exports`。点击「打开所在文件夹」查看结果。

| 格式 | 包含的数据 | 用途 |
| --- | --- | --- |
| 仅对话文字 | `notes/*.md` 和 `manifest.json` | 阅读、整理、作为新对话的参考材料 |
| 原始日志 ＋ 可提取的问答 | 上述内容、可用的 `sessions/` 或 `archived_sessions/` 日志及校验信息 | 备份和尝试恢复。原始日志可能包含图片、代码、路径及工具输出 |

> **导出包未加密。** 只导出有权带走的内容。仅文字也可能包含敏感信息。切勿把会话包、选中记录、本地数据库或终端链接上传到公开仓库。详见 [隐私与本地数据](SECURITY.md)。

## 数据来源与限制

- 默认使用 `CODEX_HOME`，未设置时使用当前用户目录下的 `.codex`。Windows 原生环境与 WSL 可能有不同的目录。可传入 `--home` 指定 Codex 数据根目录，使用 `--out` 指定输出目录。不要把输出放进仓库。
- 查找 `sessions` 和 `archived_sessions` 中带标准会话 ID 的 `rollout-*.jsonl` 与 `.jsonl.zst`。按会话 ID 去重，优先使用本地索引指向的文件，否则选择最近修改的记录。过滤可识别的后台子任务。
- 如果有可用索引，读取项目、标题和文字问答。缺少索引时，尽量从日志提取内容，界面会标记「日志提取」。提取可能包含环境信息、遗漏或重复的消息。超出 16 MiB 的日志行在提取文字时用说明代替。原始日志按块解压写入 ZIP。
- 分支或分段会话可能依赖其他历史。工具不自动加入未选择的父会话或其他日志文件。只选择分支也可能带有先前对话的部分内容。
- 尝试在另一台电脑或 Orca 中恢复前，请备份目标记录并关闭相关客户端。先验证一条样本，避免覆盖同 ID 的文件。新电脑上的工作区路径、外部附件和原项目不会自动恢复。工具不提供一键导入。
- 列表所示大小是本机单个日志文件的实际占用字节数，压缩后大小可能不同。正在写入的会话可能需要等到本轮结束再操作。

```sh
python3.14 app.py --home /path/to/.codex --out /path/to/exports
python3.14 app.py --no-browser
```

## 测试与构建

在项目根目录运行。运行程序与测试只依赖 Python 3.14 标准库。

```sh
python3.14 -m unittest discover -s tests -v
python3.14 tools/build.py
```

构建脚本从 [Python 官方发布页](https://www.python.org/downloads/release/python-31411/) 对应的下载地址取得 Windows x64 嵌入版并核对 SHA-256。离线构建可传入 `--runtime /path/to/python-3.14.11-embed-amd64.zip`。Windows 包保留官方运行时及其 `runtime/LICENSE.txt`。

构建结果在 `dist/`。源码包和便携包均按明确的文件清单生成。[GitHub Actions](https://github.com/Unimend/codex-session-picker/actions/workflows/check.yml) 在 Windows、macOS 和 Linux 上运行测试，并在 Windows 上验证便携包。手动运行工作流时，可填写版本号（如 `v1.0.0`）验证已发布的 Windows 包。工作流只生成构建产物，不自动发布 Release。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。Windows 便携包内附的 Python 运行时及第三方组件遵循各自的许可条款。
