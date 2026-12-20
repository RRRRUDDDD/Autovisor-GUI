# encoding=utf-8
"""向后兼容导出层：指向 ``modules.captcha.yidun_click``。"""
import sys

from modules.captcha import yidun_click as _impl

sys.modules[__name__] = _impl
