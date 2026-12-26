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
