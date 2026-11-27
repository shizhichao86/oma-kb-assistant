"""日志配置：全局过滤，确保 API key 永不出现在日志中。"""
from __future__ import annotations

import logging

from .config import get_settings


class RedactingFilter(logging.Filter):
    def __init__(self, secret: str):
        super().__init__()
        self.secret = secret

    def filter(self, record: logging.LogRecord) -> bool:
        if self.secret and len(self.secret) >= 4:
            msg = record.getMessage()
            if self.secret in msg:
                record.msg = msg.replace(self.secret, "<redacted>")
                record.args = ()
        return True


def setup_logging(level: int = logging.INFO) -> None:
    s = get_settings()
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
    red = RedactingFilter(s.oma_api_key)
    handler.addFilter(red)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # 给所有已存在 logger 也装上过滤
    for lg in (logging.getLogger(n) for n in ("kb", "kb.oma", "kb.loop", "kb.provision")):
        for h in lg.handlers:
            h.addFilter(red)
