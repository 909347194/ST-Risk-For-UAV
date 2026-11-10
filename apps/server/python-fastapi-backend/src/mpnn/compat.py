"""与 Node 端既有报文的兼容层。

Node 的 ``AlgorithmClient`` 目前对适配评估只发 ``{uavId, taskId}``，
而特征工程需要完整的 UAV / Task 对象。这里用一个进程内登记表兜住：

- ``/tasks/allocate`` 收到完整对象时顺手登记；
- 之后 ``/adaptability/evaluate`` 只带 ID 也能解析出来。

⚠️ 这是**兼容垫片**，不是设计目标：
   - 进程重启即失效；
   - 多 worker 部署时各自一份，命中率取决于负载均衡；
   - 因此生产建议 Node 直接传完整对象（契约里已声明为可选字段）。
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable

from src.domain.models import Task

_MAX_ENTRIES = 1024


class TaskRegistry:
    """按 ID 记住最近见过的任务对象（LRU）。"""

    def __init__(self, max_entries: int = _MAX_ENTRIES) -> None:
        self._items: OrderedDict[str, Task] = OrderedDict()
        self.max_entries = max_entries

    def remember(self, tasks: Iterable[Task]) -> None:
        for task in tasks:
            self._items[task.id] = task
            self._items.move_to_end(task.id)
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)

    def get(self, task_id: str) -> Task | None:
        task = self._items.get(task_id)
        if task is not None:
            self._items.move_to_end(task_id)
        return task

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


_registry = TaskRegistry()


def get_task_registry() -> TaskRegistry:
    return _registry
