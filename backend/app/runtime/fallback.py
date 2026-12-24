"""备用模型（docs/15 RS-03，D-37 选 A）：主模型在第一个字出来之前就失败、且换模型可能有用时，切到它重来一次。

判定"什么失败才切"在 model_gateway.breaker.can_fail_over；流式的切换在 gateway.astream_with_fallback，
工作流智能体节点的（非流式）在 workflow/engine。这里是两边都要用的部分：取备用模型、把切换记到运行上。
"""
import logging

from app.db.models import ModelConfig, Run
from app.db.session import SessionLocal
from app.model_gateway.gateway import ModelCall, build_llm

logger = logging.getLogger(__name__)


def fallback_call_of(db, model: ModelConfig, params: dict | None = None) -> ModelCall | None:
    """这个模型的备用模型与按它构建的 LLM（智能体参数同样覆盖它的默认值）；没配、已停用返回 None，即不切换。"""
    if model.fallback_model_id is None:
        return None
    backup = db.get(ModelConfig, model.fallback_model_id)
    if backup is None or not backup.is_enabled:
        return None
    return ModelCall(backup, build_llm(backup, params))


def record_model_switch(run_id: int, from_model_id: int, to_model_id: int) -> None:
    """这次运行从主模型切到了备用模型：model_id 改成实际回答的模型，收尾时成本按它的单价算；
    fallback_from_model_id 记原本该用的那个。工作流里可能有好几个智能体节点切换，只记第一次。

    自己开短会话：在回答中途调用，不能动调用方那个会话的事务。写失败不影响回答，只记日志 ——
    代价是这条运行的模型归属不准，好过让已经切换成功的回答因此失败。
    """
    db = SessionLocal()
    try:
        db.query(Run).filter(Run.id == run_id, Run.fallback_from_model_id.is_(None)).update(
            {Run.model_id: to_model_id, Run.fallback_from_model_id: from_model_id}, synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("记录模型切换失败 run_id=%s %s → %s", run_id, from_model_id, to_model_id)
    finally:
        db.close()
