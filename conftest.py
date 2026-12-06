"""pytest 的外层配置文件：进程级的前置设置，必须早于所有项目模块的导入。

这里只做两件事。导入期只用标准库，不导入任何项目模块：

1. 让测试进程的框架日志不写共享的 .log/log.txt。排查具体测试时设环境变量 ZZZ_TEST_LOG_FILE，日志改写 .log/test.log。
2. 把测试进程的优先级降到「低于正常」。基准对比时设环境变量 ZZZ_TEST_NORMAL_PRIORITY 关闭。

为什么单独放一个文件，不写进 test/conftest.py：
one_dragon.utils.log_utils 被导入的那一刻，就给 OneDragon 日志器挂上写 .log/log.txt 的文件处理器。
要拦住它，第 1 件事必须排在所有项目模块的导入之前。pytest 按目录从外到内加载 conftest，
本文件在测试仓根目录，先于 test/conftest.py 被导入。写在 test/conftest.py 里并排到导入之前的话，
后面每一行导入都违反代码检查的 E402 规则。

本文件不对外提供任何名字。这是约定，不是做不到：pytest 会把它所在的目录加进模块搜索路径，
模块名就是 conftest，别的模块 import conftest 导入得到。
"""

import logging
import os
import sys
from contextlib import suppress

_LOGGER_NAME = 'OneDragon'
"""框架日志器的名字，和 one_dragon.utils.log_utils 的 LOGGER_NAME 一致。"""

_HANDLER_OWNER_ATTR = '_one_dragon_logger_owner'
"""框架给它自己创建的处理器打的归属标记，和 log_utils 的同名常量一致。"""


class _WarningStreamHandler(logging.StreamHandler):
    """级别固定在警告的处理器。

    框架的 set_log_level 会把传入的级别同时设到归属本日志器的处理器上，测试上下文初始化时传的是调试级。
    不锁级别的话，初始化之后调试日志又会刷到屏幕上。锁在处理器上，之后任何代码再调 set_log_level 也冲不掉。
    """

    def setLevel(self, level: int) -> None:
        super().setLevel(logging.WARNING)


def _close_owned_handlers(logger: logging.Logger) -> None:
    """关闭并移除归属本日志器的处理器。

    和 one_dragon.utils.log_utils 的 _close_managed_handlers 做同一件事。这里内联一份，
    是为了在这一步不导入 log_utils：导入它本身就会挂上文件处理器。
    """
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_OWNER_ATTR, None) != logger.name:
            continue
        logger.removeHandler(handler)
        with suppress(Exception):
            handler.close()


def _apply_test_logging(logger: logging.Logger) -> None:
    """让测试进程的框架日志不写共享文件。"""
    _close_owned_handlers(logger)

    if os.environ.get('ZZZ_TEST_LOG_FILE'):
        # 排查用：日志写 .log/test.log，不输出到屏幕。级别由测试上下文初始化时设定，是调试级。
        from one_dragon.utils.log_utils import (
            LoggerConfig,
            configure_logger,
            get_log_file_path,
        )

        configure_logger(logger, LoggerConfig(
            log_file_path=get_log_file_path(default_name='test.log'),
            add_console_handler=False,
            propagate=False,
        ))
        return

    # 默认：不写文件。挂一个带归属标记的处理器，log_utils 之后看到它，就不会再挂默认的文件处理器。
    # 级别设在警告：测试上下文初始化出错时框架只打一条错误日志然后正常返回，不挂这个处理器就看不到它。
    handler = _WarningStreamHandler(sys.stderr)
    handler.setLevel(logging.WARNING)
    setattr(handler, _HANDLER_OWNER_ATTR, logger.name)
    logger.addHandler(handler)
    logger.propagate = False


def _lower_process_priority() -> None:
    """把测试进程的优先级降到「低于正常」。同机有游戏在跑时，把处理器时间让给游戏。降不了就算了。"""
    if os.environ.get('ZZZ_TEST_NORMAL_PRIORITY'):
        return
    try:
        import psutil

        try:
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        except AttributeError:
            psutil.Process().nice(10)
    except Exception:
        pass


_apply_test_logging(logging.getLogger(_LOGGER_NAME))
_lower_process_priority()
