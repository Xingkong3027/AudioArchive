"""Small explicit UI catalogue; API request language is a separate preference."""
from PySide6.QtCore import QLocale
from .translations import ENGLISH

_language = 'zh-CN'


def resolve_language(value, locale=None):
    if value in ('zh-CN', 'en'):
        return value
    locale = locale or QLocale.system()
    return 'zh-CN' if locale.language() == QLocale.Language.Chinese else 'en'


def configure_language(value):
    global _language
    _language = resolve_language(value)
    return _language


def tr(text, *args):
    value = ENGLISH.get(text, text) if _language == 'en' else text
    return value.format(*args) if args else value


def current_language():
    return _language


def status_text(text):
    """Translate only application-owned cached labels, never user/game content."""
    for original in ('尚无体验信息', '未识别', '已识别', '待重试', '获取中', '获取失败', '可重建索引', '无法读取', '读取中', '未知'):
        if text in (original, ENGLISH.get(original)):
            return tr(original)
    return text
