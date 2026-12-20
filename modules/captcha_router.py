# encoding=utf-8
"""向后兼容导出层：指向 ``modules.captcha.captcha_router``。"""
import sys

from modules.captcha import captcha_router as _impl

sys.modules[__name__] = _impl
