"""긴 리뷰 향미 분석 작업자.

    python -m bottleuniverse.reviews.worker --once        # 지금 대기 중인 리뷰만 처리하고 종료
    python -m bottleuniverse.reviews.worker               # 계속 실행(대기열이 비면 --interval초 쉼)

여러 개를 동시에 실행해도 같은 리뷰를 중복 처리하지 않는다(FOR UPDATE SKIP LOCKED).
LLM 자격 증명·모델 설정이 잘못되면 리뷰의 시도 횟수를 쓰지 않고 종료한다.
로그에는 리뷰 본문을 남기지 않는다.
"""
from __future__ import annotations

import argparse
import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

from sqlalchemy.orm import Session

from . import service
from .analysis import AnalysisError, AnalyzerUnavailable, ReviewAnalyzer
from .config import ReviewSettings

log = logging.getLogger("bottleuniverse.reviews.worker")


@dataclass
class BatchReport:
    claimed: int = 0
    succeeded: int = 0
    no_flavor: int = 0
    failed: int = 0
    stale: int = 0


def run_batch(session_factory: Callable[[], Session], analyzer: ReviewAnalyzer, settings: ReviewSettings,
              limit: int = 10) -> BatchReport:
    report = BatchReport()
    with session_factory() as db:
        jobs = service.claim_analysis_jobs(db, limit, settings)
    report.claimed = len(jobs)
    for index, job in enumerate(jobs):
        try:
            result = analyzer.analyze(job.body, job.category)
        except AnalyzerUnavailable:
            with session_factory() as db:
                for pending in jobs[index:]:
                    service.release_analysis_job(db, pending.review_id, pending.content_version)
            raise
        except AnalysisError as exc:
            with session_factory() as db:
                applied = service.record_analysis_failure(db, job.review_id, job.content_version,
                                                          exc.code, exc.retryable, settings)
            report.failed += applied
            report.stale += not applied
            log.warning("review analysis failed review_id=%s code=%s retryable=%s", job.review_id, exc.code, exc.retryable)
            continue
        with session_factory() as db:
            applied = service.record_long_review_analysis(
                db, job.review_id, job.content_version, result.scores,
                model_name=result.model_name, prompt_version=result.prompt_version, evidence=result.evidence)
        if not applied:
            report.stale += 1  # 분석 중 본문 수정·방식 변경·삭제
        elif any(value is not None for value in result.scores.values()):
            report.succeeded += 1
        else:
            report.no_flavor += 1
        if result.dropped_axes:
            log.info("review_id=%s dropped ungrounded axes=%s", job.review_id, ",".join(result.dropped_axes))
    return report


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze pending long reviews into flavor scores")
    parser.add_argument("--once", action="store_true", help="drain the current queue and exit")
    parser.add_argument("--batch-size", type=int, default=10)
    parser.add_argument("--interval", type=float, default=5.0, help="seconds to sleep when the queue is empty")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    from ..database import SessionLocal
    from .analysis import default_analyzer
    from .config import get_review_settings

    settings = get_review_settings()
    analyzer = default_analyzer()
    log.info("review analysis worker started model=%s effort=%s endpoint=%s server_fallback=%s",
             settings.review_analysis_model, settings.review_analysis_effort,
             settings.review_analysis_base_url or "anthropic", settings.review_analysis_server_fallback)
    while True:
        try:
            report = run_batch(SessionLocal, analyzer, settings, args.batch_size)
        except AnalyzerUnavailable as exc:
            log.error("LLM analyzer is not usable (%s); check credentials and REVIEW_ANALYSIS_MODEL", exc)
            return 2
        if report.claimed:
            log.info("batch %s", report)
        elif args.once:
            return 0
        else:
            time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
