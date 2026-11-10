"""MPNN 子系统异常。

API 层的映射约定（与 ``docs/architecture/python-api-contract.md`` 一致）：
- ``MPNNConfigError`` / ``MPNNRequestError`` → 4xx，Node 不重试
- ``MPNNModelUnavailableError`` → 503，Node 可重试（模型正在加载 / 未就绪）
"""

from __future__ import annotations


class MPNNError(Exception):
    """MPNN 子系统异常基类。"""

    code = "MPNN_ERROR"
    http_status = 500
    retryable = False


class MPNNConfigError(MPNNError):
    """配置非法（维度不匹配、权重越界等）。"""

    code = "MPNN_CONFIG_INVALID"
    http_status = 400


class MPNNRequestError(MPNNError):
    """请求非法（超过规模上界、缺必填特征等）。"""

    code = "MPNN_REQUEST_INVALID"
    http_status = 400


class MPNNModelUnavailableError(MPNNError):
    """模型不可用（torch 未安装 / checkpoint 缺失 / 加载失败）。"""

    code = "MPNN_MODEL_UNAVAILABLE"
    http_status = 503
    retryable = True


class MPNNSchemaMismatchError(MPNNError):
    """特征 schema 与 checkpoint 记录的不一致，拒绝推理以免输出无意义分数。"""

    code = "MPNN_SCHEMA_MISMATCH"
    http_status = 409
