# skill-muse-2-obsidian-chat-bubble
A muse skill，让Muse将对话转换为Obsidian插件 Chat Bubble Renderer 支持的格式，做到接近Muse手机界面或者微信聊天界面的显示效果。

> [!WARNING]
> **本技能已失效（2026-12-25）**
>
> 本技能依赖 Muse 虚拟机本地的对话记录文件 `~/agents/*/sessions/*.jsonl`。
> 平台更新互联功能后该目录已被清空，对话记录只保存在系统数据库中，脚本无法读取，
> `--from-chat-id` 转换因此无法运行。官方数据导出包为合并时间线格式，
> 不含按对话拆分、上下文压缩与附件逐条对应信息，无法替代原记录格式。
>

让Muse将对话转换为Obsidian插件 Chat Bubble Renderer 支持的格式，做到接近Muse手机界面或者微信聊天界面的显示效果。
安装插件，离线对话放到Obsidian仓库里，进入阅读模式插件自动渲染为微信风格气泡对话框。
可手动操作。在右下角菜单-打开命令面板-输入chat筛选，就可以看到渲染为聊天气泡，退出聊天气泡。

插件识别右边聊天气泡，需要在插件设置里写关键词，默认[我, me]

chat-bubble-template.css 是我用到的插件的参数默认值模板。另外5个是我让Muse做的主题，比如接近微信和Muse官方的显示效果。想改更多参数，发参考图让muse自己改就完事了。

CSS放在 Documents/Obsidian/库名/.obsidian/snippets/
在 设置-外观-CSS样式代码片，里面打开使用。

名字行可以隐藏，但不能改格式，可以用不可见字符来只显示日期。
想要将语音消息显示为Obsidian原生的有进度控制条，语音引用![[muse.mp3]]放在文字一行就不会被被渲染。
单条语音，就在后面加能够满一行的文字，气泡长度按照文字长度。比如 ![[muse.mp3]]~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
当然，正确的做法是Fork插件仓库，自己Vibe coding。改CSS做不到那两种情况。

Chat Bubble Renderer可以在Obsidian社区插件市场安装使用。

插件仓库地址：
https://github.com/bruce2431/obsidian-chat-bubble-renderer

学习社区：
https://linux.do
