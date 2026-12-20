# encoding=utf-8
"""向后兼容导出层：指向 ``modules.captcha.click_captcha``。"""
import sys

from modules.captcha import click_captcha as _impl

sys.modules[__name__] = _impl
