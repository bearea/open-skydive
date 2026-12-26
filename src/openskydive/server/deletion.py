"""Local assistant policy shared by intent routing and command dispatch."""
import re
import unicodedata


def destructive(text):
    text = unicodedata.normalize("NFKC", text).lower()
    return bool(re.search(
        r"删|彻底清理|清空|抹掉|销毁|卸载|格式化磁盘|(?:移入|移到|放入|扔进|丢进|扔到|移至)(?:废纸篓|回收站|垃圾桶)"
        r"|\b(?:delete|erase|uninstall|rm|rmdir|shred|unlink|empty (?:the )?trash|move to trash)\b",
        text,
    ))


def system_power(text):
    """Reject power requests even when embedded in another local action."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    if re.search(r"(?<![a-z])(?:re[ _-]?boot|re[ _-]?start|halt|systemctl)(?![a-z])", normalized):
        return True
    s = re.sub(r"[\s\u200b\u200c\u200d\ufeff_-]+", "", normalized)
    return bool(re.search(
        r"关机|關機|重启|重啟|重新启动|重新啟動|重新开机|重新開機|断电|關閉電腦"
        r"|(?:关掉|关闭|关上|关|停掉)(?:这台|我的|本机|一下|掉)?(?:电脑|计算机|系统(?!设置|信息|偏好设置)|mac|电源|机器)"
        r"|(?:电脑|计算机|系统(?!设置|信息|偏好设置)|mac|电源|机器)(?:给我|帮我|直接|马上)?关(?:掉|闭|了|一下|上|$)"
        r"|shutdown|poweroff|restart|(?<![a-z])reboot|(?:turnoff|powerdown)(?:the|my|this)?(?:mac|computer|system|pc)"
        r"|(?:power|turn)(?:the|my|this)?(?:mac|computer|system|pc)off", s))
