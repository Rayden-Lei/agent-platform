"""启动时收尾上一个进程留下的运行（docs/15 OP-10、WF-05）。

进程被杀时，正在执行的运行没有任何人收尾：记录永远停在 running，工作台一直报"卡住"、每条产生一条告警，
所在会话在一小时内继续发消息都是 409。执行它的进程已经不在了，这些运行不可能再有结果，启动时直接收成 failed。

只收**本机、且执行进程已经不在**的（core/node.left_behind）：共享库上别的机器正在跑的、同机其他进程正在跑的都不碰。
没有 node 的存量运行认不出是谁执行的，不在这里处理，由运行记录页人工"标记失败"。
awaiting_review 不是残留：检查点落在库里，重启后照样能审批续跑。
"""
import logging

from app.core.node import HOST_NAME, left_behind
from app.db.models import Run
from app.db.session import SessionLocal
from app.services import chat_service, run_service
from app.workflow.checkpointer import delete_thread_safely

logger = logging.getLogger(__name__)

INTERRUPTED_REASON = "服务重启，运行被中断"
INTERRUPTED_ANSWER = "服务重启，这条回答没有生成完，请重试"
# 单次启动最多收尾这么多条：正常只有个位数，数量异常时不拖住启动，剩下的下次启动再收
RECOVER_LIMIT = 200


def recover_interrupted_runs() -> int:
    """收尾本机上一个进程留下的 running 运行，返回条数。单条失败只记日志，不影响其余，也不影响启动。"""
    db = SessionLocal()
    recovered = 0
    try:
        rows = (
            db.query(Run.id, Run.node, Run.started_at)
            .filter(Run.status == "running", Run.node.startswith(HOST_NAME + "/", autoescape=True))
            .order_by(Run.id).limit(RECOVER_LIMIT).all()
        )
        for run_id in [r.id for r in rows if left_behind(r.node, r.started_at)]:
            try:
                recovered += _close(db, run_id)
            except Exception:
                db.rollback()
                logger.exception("启动收尾运行失败 run_id=%s", run_id)
    finally:
        db.close()
    if recovered:
        logger.warning("启动时收尾了 %d 条被上次重启中断的运行", recovered)
    return recovered


def _close(db, run_id: int) -> bool:
    """收尾一条。对话要补一条"生成失败"的回答：否则刷新后只剩一句孤零零的提问，没有重试入口（docs/15 CH-06）。"""
    run = db.get(Run, run_id, populate_existing=True)
    if run is None or run.status != "running":
        return False
    if run.conversation_id is not None:
        chat_service.finalize_failed_chat(db, run_id, run.conversation_id, "", [], [], error=INTERRUPTED_REASON, public_error=INTERRUPTED_ANSWER,
                                          duration_known=False)
    else:
        run_service.finalize_run(db, run, "failed", error=INTERRUPTED_REASON, duration_known=False)
    delete_thread_safely(str(run_id))
    return True
