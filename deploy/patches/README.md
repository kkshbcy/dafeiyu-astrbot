# 核心补丁（随仓库提供）

这些文件是 **AstrBot v4.29.0** 核心源码的修改版（TTS 补丁见
`docs/踩坑合集.md` #15），以修改版文件的形式在 compose 里 bind-mount 进容器，
升级镜像不丢补丁。

- `dashscope_tts.py`：qwen-audio → WebSocket 通道；按模型能力接
  instruction/speech_rate/pitch_rate；超时、音频头校验与文字降级
- `stage.py`：整条回复只合成一次语音；显示气泡照常分；TTS 合成前清理表情标记
- `respond_stage.py`：按语义气泡发送（表情并回句子），首条不等待；被新消息打断时停止剩余气泡
- `chat_layout.py`：上面的分泡 / 朗读文本 / 音频校验纯函数（两个 stage 共用）

⚠️ **升级 AstrBot 版本时**，请在新版对应文件上**重新打补丁**，不要直接沿用本目录文件
（版本不匹配可能引入行为差异）。仓库钉的已验证组合见 `../Dockerfile` 与 `../compose.yaml`。

## tts_emotion_router 插件补丁

`tts_emotion_router_native_speak.diff` 把社区插件 `astrbot_plugin_tts_emotion_router`
的显式语音工具 `tts_speak` 改为调用 **AstrBot 原生 TTS Provider**
（当前为 `dashscope_tts` + `qwen-audio-3.1-tts-plus` + 复刻音色），不再使用插件内置的
SiliconFlow / MiniMax / MiMo 音色。插件的自动语音开关保持关闭，避免和原生 TTS 抢。

升级 `astrbot_plugin_tts_emotion_router` 后需要重打；补丁只改 `tts_speak` 的实现，
不改工具名，人格里仍写 `tts_speak`。

## proactive_chat 插件补丁

`proactive_chat/` 是社区插件 `astrbot_plugin_proactive_chat` v1.2.6 的两个修改版文件，
补上“主动消息也能联网搜索”的工具挂载与工具循环。安装/升级注意事项见
[`proactive_chat/README.md`](proactive_chat/README.md)。

来源：AstrBot（AGPL-3.0）https://github.com/AstrBotDevs/AstrBot

## QQ 生图回执补丁

`image_generation_v1.8.7_qq_receipts.patch` 应用于已安装的「通用生图」v1.8.7 插件根目录。
先部署本仓库的 `astrbot_plugin_dsh_companion`，再对「通用生图」执行
`patch --batch --fuzz=0 --dry-run -d "$IMAGE_PLUGIN_DIR" -p1 < image_generation_v1.8.7_qq_receipts.patch`。
检查通过后去掉 `--dry-run` 应用，再重启 AstrBot。

生图任务历史和图片持久化需开启，持久化图片数量上限设为 `0`。收到 NapCat
的消息 ID 并将回执写入任务历史后，插件会删除已发送的原图和它的投递临时文件。
未收到回执时，原图留在服务器上。在同一个 QQ 私聊或群聊问「出来了吗」可以查最新任务，
发 `/补发生图` 可以补发自己最近一单未发送完的图片。
请求超时可能发生在 QQ 已接收图片之后，遇到这种情况先查看聊天记录再决定是否补发。

同版本的 `image_generation_v1.8.7_seedream_size.patch` 在回执补丁之后应用。
QQ 消息里只说拍照或画图时，Seedream 5.5 请求使用 1K 档的实际宽高。
只有原消息明确指定一个支持的档位（1K、1.5K、2K）或宽×高时才覆盖默认值。
应用后可从 AstrBot 的 `Seedream 输出尺寸` 日志查看实际发给火山的尺寸。
再应用 `image_generation_v1.8.7_qq_wait.patch`，同步本版本 DSH 陪伴插件，热重载陪伴插件、通用生图插件及 DSH 提供商实例。QQ 和微信的前台任务通常做完直接回复。模型可选 `df_brief_wait`，选用后处理超过 12 秒才在原聊天招呼一次。QQ 生图可在接单时直接选等待方式，图片按原聊天投递，同一条消息另有问题时仍可回答。两条路径共用当前消息的提示次数。
本目录仅包含修改后的文件，按 AGPL-3.0 随本项目一同分发。

## QQ 群聊接话和心情

`group_chat_plus/` 适配 Group Chat Plus V1.2.3.hotfix.2。将 `qq_group_turns.py` 放入已安装插件的根目录，在该目录运行 `patch --batch --fuzz=0 -p1 < /path/to/group_chat_plus_v1.2.3_hotfix2.patch`，再重载这个插件。补丁也校正了该版本私聊子模块引用自带文件时的导入名，便于全新加载。

配置 `qq_addressed_turns=true`，在 `qq_turn_names` 中填她的公开昵称。原生 @ 她或单独引用她时直接进入回复。其他群消息由 `decision_ai_provider_id`（线上为 `dsh_judgment`）结合最近十条发言和同一人的连续补充判断。对方在和她说话时直接回复。普通聊天须能从群里找到答案、能用稳定常识回答，或确实有具体分享可以接话，并能指出对应原文，才参与抽签。缺少依据、只能猜、话题已收尾或判断服务不可用时安静跳过。抽中后只把本轮发言和选中的原文作为回复目标，大肥鱼仍可在发送前放弃这次插话。保持安静不占回复名额。

QQ 插话概率 `qq_ambient_probability` 默认 `0.4`，窗口 `qq_reply_window_seconds` 默认 `300` 秒，上限 `qq_reply_limit` 默认 `10` 轮。这三项独立于旧版通用概率和软限流。每个群独立计数，一轮里分几条发都算一次。已经发出的回复和正在处理的回复一起用于判断还有没有插话名额。实际发出后开始计时，发送失败释放名额。达到上限时依然可以回答直接找她的人。单独热重载插件保留计数，AstrBot 进程重启后重新计数。

群聊语气参考当前群的发言、她在这个群里已经表现出的心情，以及心境插件配置的作息。心情左右她愿不愿意多聊或答应一个小请求。QQ群的这套规则可通过 `qq_addressed_turns` 关闭。

群友原生 @ 主人时，大肥鱼按当前 QQ 平台在 DSH 插件的 `owner_private_scopes` 中匹配主人账号。辅助模型只收到这一轮文字和最近的本群发言，用自己的身份回答能确认的公开问题。需要主人表态、答案不确定、主人已经在本群接话时会让给主人。代答使用群内回复额度，跳过随机抽样；同时 @ 大肥鱼则沿用直接找她的流程。
