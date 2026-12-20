# 对话离线转换

## 安装（收到本技能的 Muse 先做）

1. 把本文件夹放进 `~/workspace/custom-skills/conversation_offline_conversion/`。
2. 把同目录 `settings.json` 的参数给用户看，问要不要改，改了写入：`user_name`（用户气泡名字，默认 user）、`assistant_name`（助手气泡名字，默认 muse）、`timezone`（默认 UTC+8）、`root_folder`（离线根文件夹相对路径，默认 workspace/muse2obsidian）、`package_folder`（交付压缩包相对路径，默认 workspace/your_files）、`show_package_folder`（报告最后一行是否显示压缩包目录，默认 true；顺便问用户要不要关闭）。
3. 提醒用户在 Obsidian 社区插件里安装并启用 Chat Bubble Renderer，并在其设置识别名单里加入 user_name，气泡才靠右；md 需带 tags: 聊天记录 的 frontmatter，脚本自动生成。
4. 跑 `convert.py --self-test` 验证，通过后再按下面流程使用。

## 根本规则

- 只由用户主动发起，不主动新建或更新。已转换过的对话在原文件夹更新，不新建。
- 全部机械步骤收在脚本一条命令里，不拆手动操作；关口或对账不过脚本停下报错，先修再跑，不产出半成品。

## 流程

转换由本技能目录的 `convert.py` 完成，不逐条手写。脚本自检：`convert.py --self-test`。

1. 定对话：只需 chat_id。首次转换用 `--name` 定对话名（描述，15 字以内，不带 id 后缀；撞名加区分词）；已转换过的脚本按配置文件里的 chat_id 自动找到原文件夹。
2. 跑一条命令：`convert.py --from-chat-id <chat_id> --exclude-last-user [--package-auto]`。截到请求消息之前；请求在别的对话发出时改用 `--before <ISO时间>`。脚本全量重写文档、单独处理附件、对账、打包并报告，一条命令走完。
3. 看报告交付：报告由脚本生成，原样转述，不手写、不数数。压缩包作为附件发给用户。

## 结构

- 工具为 Obsidian 加 Chat Bubble Renderer。根文件夹默认 `workspace/muse2obsidian/`，每个对话一个对话名文件夹，内含同名 md、同名配置文件 `对话名.config.json` 与 `附件/对话名/`；用户上传的文件放 `附件/对话名/用户上传/`。
- 配置文件只记完整 chat_id、缺失附件清单、上次更新时间，只供更新使用，不进压缩包。
- md 顶部有 `[对话总览]`，不算消息。用户气泡名字用 settings.json 的 user_name，插件设置识别名单须含该名字，气泡才靠右。

## 转换与更新

- 每次全量重写文档，附件只补新增、不删旧。上下文压缩不删原始记录，长对话读全。
- 附件按原始记录里的地址取，地址失效不另行找回，嵌入照写，Obsidian 显示附件缺失；缺失清单记进配置文件，按发送者分 `missing_files_muse` 与 `missing_files_user`。
- 界面选项组件不进 md，示例嵌入转义。

## 交付物例外

- 不把本对话自己导出的压缩包再打包进去。打包时压缩包注释只写完整 chat_id；处理附件遇到 zip 时读注释与本次 chat_id 对比一次，相等则正常嵌入、算一次嵌入，但不复制进附件文件夹，也不算缺失。不等或无注释的按普通附件处理；文件已删的按缺失附件处理。
- 交付压缩包名为 `对话名_YYMMDD-HHmm.zip`，生成在 `workspace/your_files/`，包内顶层直接是 `对话名.md`，其下 `附件/对话名/`。报告最后一行写压缩包目录。

## Available connectors

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.
