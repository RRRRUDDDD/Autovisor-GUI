# encoding=utf-8
"""向后兼容导出层：指向 ``modules.captcha.slider``。"""
import sys

from modules.captcha import slider as _impl

sys.modules[__name__] = _impl
