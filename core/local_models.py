"""可选的本地检索模型。隔离 PyTorch 环境，任一阶段不可用时返回 None。"""
import atexit
import json
import logging
import math
from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread
from time import monotonic


ROOT = Path(__file__).resolve().parents[1] / "assets" / "retrieval"
FOLDERS = {"vector": "bge-small-zh-v1.5", "rerank": "bge-reranker-base"}
_LOG = logging.getLogger(__name__)


def _interpreter() -> Path:
    """优先使用本机独立的模型解释器，未配置时复用当前环境。"""
    config = ROOT / "python.txt"
    if not config.is_file():
        return Path(sys.executable)
    path = Path(config.read_text("utf-8-sig").strip())
    if not path.is_absolute() or not path.name.lower().startswith("python"):
        raise ValueError("invalid interpreter")
    return path


def _exchange(process, payload, response):
    """管道写和读都在超时范围内，子进程退出时主线程降级。"""
    try:
        process.stdin.write(payload + "\n")
        process.stdin.flush()
        response.append(process.stdout.readline())
    except (OSError, ValueError):
        pass


class LocalModels:
    """进程内复用单个模型工作进程，多会话串行访问，失败后短暂退避。"""

    def __init__(self):
        """延迟启动，阅读课程或不安装模型时不占用显存。"""
        self.lock = Lock()
        self.process = None
        self.retry_at = {}
        self.device = None
        self.version = None

    def close(self):
        """停止当前进程，避免在应用退出后占用模型资源。"""
        process, self.process = self.process, None
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()

    def _start(self):
        """模型被替换后重启。仅加载工作区中的推理脚本。"""
        python = _interpreter()
        worker = Path(__file__).with_name("model_worker.py")
        files = [p for folder in FOLDERS.values() for p in (ROOT / folder).glob("*")
                 if p.suffix in (".json", ".safetensors", ".txt")]
        version = (python, worker.stat().st_mtime_ns,
                   sorted((str(p), p.stat().st_mtime_ns) for p in files))
        if self.process and self.process.poll() is None and version == self.version:
            return
        self.close()
        self.process = subprocess.Popen(
            [str(python), "-I", "-B", "-X", "utf8", str(worker)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.version = version

    def scores(self, op: str, query: str, documents: list[str], timeout=90) -> list | None:
        """验证模型输出与输入一一对应，异常信息不含问题、密钥或原文。"""
        if not documents or not (ROOT / FOLDERS[op] / "model.safetensors").is_file():
            return None
        with self.lock:
            if monotonic() < self.retry_at.get(op, 0):
                return None
            try:
                self._start()
                payload = json.dumps(dict(op=op, query=query, documents=documents), ensure_ascii=False)
                response = []
                thread = Thread(target=_exchange, args=(self.process, payload, response), daemon=True)
                thread.start()
                thread.join(timeout)
                if not response or not response[0]:
                    self.close()
                    raise TimeoutError
                reply = json.loads(response[0])
                values = reply.get("scores") if isinstance(reply, dict) else None
                if (not isinstance(values, list) or len(values) != len(documents)
                        or not all(math.isfinite(x) for x in values)):
                    raise ValueError
                self.device = reply["device"]
                return values
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                _LOG.warning("本地检索模型 %s 进入降级模式 (%s)", op, type(exc).__name__)
                self.retry_at[op] = monotonic() + 60
                return None


MODELS = LocalModels()
atexit.register(MODELS.close)
