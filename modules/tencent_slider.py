# encoding=utf-8
"""向后兼容导出层：指向 ``modules.captcha.tencent_slider``。"""
import sys

from modules.captcha import tencent_slider as _impl

sys.modules[__name__] = _impl
