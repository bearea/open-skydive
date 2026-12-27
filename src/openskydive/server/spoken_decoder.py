"""Constrained Chinese verb completion using the planner's existing Qwen weights."""

from .spoken import SLOTS

# Keep semantic labels distinct. Only local_planner.ACTIONS can become app commands.
WORDS = {
    "开": "打开",
    "切": "切换",
    "藏": "隐藏",
    "显": "恢复",
    "缩": "最小化",
    "关": "关闭",
    "退": "退出",
    "重": "重启",
    "全": "全屏",
    "刷": "刷新",
    "截": "截图",
    "设": "设置",
    "登": "登出",
    "卸": "卸载",
    "更": "更新",
    "版": "版本",
    "铃": "通知",
    "搜": "搜索",
    "发": "消息",
    "查": "状态",
    "播": "播放",
    "停": "暂停",
    "群": "群聊",
    "图": "图标",
    "诊": "诊断",
    "文": "文档",
    "志": "日志",
    "机": "关机",
    "启": "系统重启",
    "删": "删除",
    "问": "提问",
    "述": "描述",
    "否": "否定",
    "留": "保持",
    "时": "定时",
    "确": "确认",
    "撤": "取消",
    "疑": "不明",
}

SINGLE_PROMPT = """你是Mac指令翻译器。把用户想要的操作逐一翻译为标准中文动词和对应的软件编号。只翻译语义，不判断可否执行。应用编号为甲乙丙丁。用句号结束。
启动程序=打开，回到前台=切换，收起来放后台=隐藏，重新可见=恢复，缩到程序坞=最小化，关窗口=关闭，结束进程=退出。
允许的动词：""" + "、".join(WORDS.values())
SINGLE_EXAMPLES = """不知道甲怎么用：提问甲。
丙刚才打不开：描述丙。
不要关掉丙啊：否定丙。
保留丙的窗口：保持丙。
等十分钟再启动乙：定时乙。
看看丙有没有更新：版本丙。
我得从乙退出登录：登出乙。
帮我卸掉丙：卸载丙。
启动丙和丁两个程序：打开丙打开丁。
关掉丙与丁：关闭丙关闭丁。
把乙打开后再把它藏起来：打开乙隐藏乙。
先去乙接着退出它：切换乙退出乙。
启动乙最小化丙：打开乙最小化丙。
关掉乙再把丙缩小到Dock：关闭乙最小化丙。
启动丙，哦，我是说丁：打开丁。
从丙退出，等等，还是隐藏好了：隐藏丙。
关掉乙，算了别弄了：取消乙。
请给我运行一下乙程序：打开乙。
把乙收起来一会儿：隐藏乙。
让乙先闪到旁边去：隐藏乙。
我要去乙那边儿：切换乙。
把乙拉到最前面用：切换乙。
把乙从隐藏中唤回来：恢复乙。
把软件乙退了：退出乙。
关闭乙当前窗口：关闭乙。
乙先缩进Dock吧：最小化乙。
给我切回甲用一下：切换甲。
把甲还原到屏幕上：恢复甲。
能不能先把甲最小化呀：最小化甲。
把甲完全退出去：退出甲。
麻烦关上甲窗口吧：关闭甲。
把甲先收起来别碍事：隐藏甲。
请把甲藏到后台去：隐藏甲。
我要用甲程序：打开甲。
启动甲应用吧：打开甲。"""

SEQUENCE_PROMPT = """标注中文用户意图。无需考虑能否执行。把请求转换成规范动作名和应用标识，应用标识为甲、乙、丙、丁。多个操作依次输出，以句号结尾。改口以最后意图为准。提问、描述、否定、取消也按其语义标注。
可用类别：""" + "、".join(WORDS.values())
SEQUENCE_EXAMPLES = """试试使用丁吧：打开丁。
帮我把乙叫到前台：切换乙。
丙暂时别挡住我：隐藏丙。
把乙先收起来吧：隐藏乙。
重新显示刚才隐藏的丙：恢复丙。
把乙窗口缩小到程序坞：最小化乙。
关闭丙的窗口：关闭丙。
彻底退出软件乙：退出乙。
我打算查一下丙的版本：版本丙。
从丁注销登录：登出丁。
截张丙的图：截图丙。
进入乙的设置：设置乙。
我昨天用乙时卡住了：描述乙。
如何隐藏丙呢：提问丙。
别启动丁：否定丁。
暂时保留乙：保持乙。
一小时以后关闭乙：定时乙。
隐藏乙和丙：隐藏乙隐藏丙。
还原乙切换丙：恢复乙切换丙。
切到乙然后关闭它：切换乙关闭乙。
打开丙，改成乙：打开乙。
切到丙，不，我是说退出：退出丙。
打开乙，算了算了：取消乙。
启动甲程序：打开甲。
我要切回甲继续办公：切换甲。
请将甲移到后台：隐藏甲。
将甲从最小化中还原：恢复甲。
请最小化甲窗口：最小化甲。
请关上甲这扇窗：关闭甲。
结束甲的进程：退出甲。"""


class VerbDecoder:
    """Fixed-prefix completion, never an unconstrained chat or reasoning turn."""

    def __init__(self, planner, sequence=False):
        from mlx_lm.models.cache import make_prompt_cache

        self.planner = planner
        prompt, examples = (SEQUENCE_PROMPT, SEQUENCE_EXAMPLES) if sequence else (SINGLE_PROMPT, SINGLE_EXAMPLES)
        prefix = planner.tokens([{"role": "system", "content": prompt}], False)
        prefix += self.encode("<|im_start|>user\n" + examples + "\n")
        self.length = len(prefix)
        self.cache = make_prompt_cache(planner.model)
        mx = planner.mx
        mx.eval(planner.model.model(mx.array([prefix]), cache=self.cache))
        self.tokens = {symbol: self.encode(word) for symbol, word in WORDS.items()}
        self.tokens.update({s: self.encode(s) for s in SLOTS + "。"})
        if len({seq[0] for seq in self.tokens.values()}) != len(self.tokens):
            raise ValueError("Ambiguous Qwen verb tokens")

    def encode(self, text):
        return self.planner.tokenizer.encode(text, add_special_tokens=False)

    def predict(self, text, slots="甲", *, multi=False):
        mx = self.planner.mx
        model = self.planner.model.model
        suffix = self.encode(text + "：")
        if not slots or self.length + len(suffix) + 32 > 2048:
            return ""

        def choose(options):
            if len(options) == 1:
                return options
            hidden = model(mx.array([suffix]), cache=self.cache)
            logits = model.embed_tokens.as_linear(hidden[:, -1:, :])
            suffix.clear()
            ids = mx.array([self.tokens[c][0] for c in options])
            return options[mx.argmax(logits[0, 0, ids]).item()]

        result = ""
        try:
            for i in range(len(SLOTS) if multi else 1):
                symbol = choose("".join(WORDS) + ("。" if i else ""))
                if symbol == "。":
                    break
                suffix.extend(self.tokens[symbol])
                slot = choose(slots)
                result += symbol + slot
                suffix.extend(self.tokens[slot])
            return result
        finally:
            for layer in self.cache:
                layer.trim(layer.offset - self.length)
