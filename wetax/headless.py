# -*- coding: utf-8 -*-
"""AI 세션 및 무인 일괄 실행용 고정 진입점(``py -3.12 -m wetax.headless``).

비밀번호는 절대 인자·환경변수·표준입력으로 받지 않는다.
내부에서 ``지방세_v*.py``의 ``HeadlessRunner``를 불러 공통 로그인 금고(``cert``, 없으면 ``config.json`` 예비)에서
직접 꺼내 ``Secret.use()``로만 사용한다.

표준 종료 코드(계층 3):
  0: 일괄 실행 종료 / 상태 조회 정상 (개별 results의 실패·등록 결과 미확인·조회 건수 확인 필요 등을 별도 확인)
  1: 오류
  3: 카드 미등록 (``NEED_LOGIN cert``)
  4: 비밀번호 거절로 잠금 방지 (``AUTH_BLOCKED cert``)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, TextIO

from wetax.batch import BatchListError, read_batch_list
from wetax.credentials import (
    EXIT_AUTH_BLOCKED,
    EXIT_ERROR,
    EXIT_NEED_LOGIN,
    EXIT_OK,
    REPO_ROOT,
    format_result,
    get_cert_status,
    mask_text,
    wrap_log_callback,
)

_CACHED_APP_MODULE: ModuleType | None = None
_CACHED_APP_PATH: Path | None = None


def find_app_script(root: Path | None = None) -> Path:
    """저장소 루트의 유일한 앱 본체 파일(``지방세_v*.py``)을 찾아 돌려준다."""
    base = Path(root) if root is not None else REPO_ROOT
    candidates = sorted(base.glob("지방세_v*.py"))
    if len(candidates) != 1:
        raise FileNotFoundError(
            f"앱 본체 파일(지방세_v*.py)이 정확히 1개여야 합니다(현재 {len(candidates)}개): {base}"
        )
    return candidates[0]


def load_app_module(root: Path | None = None, *, force_reload: bool = False) -> ModuleType:
    """``지방세_v*.py`` 앱 본체를 동적으로 불러온다."""
    global _CACHED_APP_MODULE, _CACHED_APP_PATH
    script = find_app_script(root).resolve()
    if not force_reload and _CACHED_APP_MODULE is not None and _CACHED_APP_PATH == script:
        return _CACHED_APP_MODULE

    spec = importlib.util.spec_from_file_location("jibangse_app", str(script))
    if spec is None or spec.loader is None:
        raise ImportError(f"앱 본체 모듈을 불러올 수 없습니다: {script}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _CACHED_APP_MODULE = mod
    _CACHED_APP_PATH = script
    return mod


def check_cert_status(
    cert: str = "default",
    *,
    vault: Any | None = None,
    config_loader: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """복호화 없이 공동인증서 등록·잠금 상태를 확인한다."""
    if config_loader is None:
        try:
            app = load_app_module()
            config_loader = app.load_config
        except Exception:
            config_loader = None
    return get_cert_status(cert, config_loader=config_loader, vault=vault)


def run_headless(
    rows: Sequence[tuple[str, str, Sequence[int]]] | Sequence[Any],
    *,
    log: Callable[[str], Any] = print,
    select: Callable[[dict[str, Any]], bool] | None = None,
    cert: str = "default",
    do_delegate: bool = True,
    do_issue: bool = True,
    vault: Any | None = None,
    app_module: ModuleType | None = None,
    **forbidden_kwargs: Any,
) -> dict[str, Any]:
    """AI 세션에서 비밀번호 없이 ``HeadlessRunner.run(people)``을 호출하는 표준 진입 함수.

    ``rows``는 ``[(이름, 주민번호, [연도, ...]), ...]`` 또는 ``Person`` 목록을 받는다.
    비밀번호 인자(``pw``·``password``·``cert_password``)를 넘기면 즉시 ``TypeError``를 낸다.
    """
    if {"pw", "password", "cert_password"} & set(forbidden_kwargs):
        raise TypeError(
            "인증서 비밀번호는 인자로 받지 않습니다. "
            "로그인 금고(`py -3.12 -m jhvault card cert`)에 등록하세요."
        )
    if forbidden_kwargs:
        unknown = ", ".join(sorted(forbidden_kwargs))
        raise TypeError(f"run_headless()에 알 수 없는 인자가 전달되었습니다: {unknown}")

    app = app_module if app_module is not None else load_app_module()
    runner = app.HeadlessRunner(wrap_log_callback(log), select=select, vault=vault)
    items = list(rows)
    if items and not hasattr(items[0], "rrn"):
        people = runner.make_people(items)
    else:
        people = items
    return runner.run(people, cert=cert, do_delegate=do_delegate, do_issue=do_issue)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="py -3.12 -m wetax.headless",
        description="지방세 위택스 무인 실행기 (공통 로그인 금고 연동, 비밀번호 인자 금지)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="공동인증서 등록·잠금 상태 확인 (복호화 없음)")
    p_status.add_argument("--cert", default="default", help="공동인증서 프로필(기본: default)")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="JSON 형식으로 출력")

    p_run = sub.add_parser("run", help="명단 엑셀로 화면 없는 위임 등록·과세증명서 발급 실행")
    p_run.add_argument("--excel", required=True, help="일괄 처리 명단 엑셀(.xlsx) 경로")
    p_run.add_argument("--cert", default="default", help="공동인증서 프로필(기본: default)")
    p_run.add_argument(
        "--tax-filter",
        default="",
        help="세목명 포함 문자열 필터(예: 재산세). 비우면 조회된 전부 발급",
    )
    p_run.add_argument("--no-delegate", action="store_true", help="위임자 등록 단계 건너뛰기")
    p_run.add_argument("--no-issue", action="store_true", help="과세증명서 발급 단계 건너뛰기")

    return parser


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    vault: Any | None = None,
    app_module: ModuleType | None = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "status":
        loader = app_module.load_config if app_module is not None else None
        st = check_cert_status(args.cert, vault=vault, config_loader=loader)
        if args.as_json:
            print(json.dumps(st, ensure_ascii=False, sort_keys=True), file=out)
        else:
            print(st["protocol_line"], file=out)
        return int(st["exit_code"])

    if args.command == "run":
        try:
            people = read_batch_list(args.excel)
        except BatchListError as exc:
            for line in exc.errors[:15]:
                print(mask_text(line), file=err)
            return EXIT_ERROR

        tax_filter = args.tax_filter.strip()
        select_fn = (lambda it, f=tax_filter: f in str(it.get("세목명", ""))) if tax_filter else None

        result = run_headless(
            people,
            log=lambda msg: print(mask_text(msg), file=err),
            select=select_fn,
            cert=args.cert,
            do_delegate=not args.no_delegate,
            do_issue=not args.no_issue,
            vault=vault,
            app_module=app_module,
        )
        fatal = result.get("fatal")
        exit_code = int(result.get("exit_code", EXIT_ERROR if fatal else EXIT_OK))
        if fatal and (fatal.startswith("NEED_LOGIN ") or fatal.startswith("AUTH_BLOCKED ")):
            print(fatal, file=out)
            return exit_code

        payload = {
            "stopped": bool(result.get("stopped")),
            "fatal": fatal,
            "results": [list(r) for r in result.get("results", [])],
            "pdfs": {k: [str(p) for p in v] for k, v in result.get("pdfs", {}).items()},
        }
        print(format_result(payload), file=out)
        return exit_code

    return EXIT_ERROR


def main(argv: Sequence[str] | None = None) -> None:
    # 3.12가 아니면 저장소 .venv(없으면 uv로 생성) 또는 설치된 3.12로 `-m wetax.headless` 를 다시 실행한다.
    from wetax.python_launcher import reexec_if_needed

    reexec_if_needed(module="wetax.headless", argv=list(argv) if argv is not None else None,
                     log=lambda line: print(line, file=sys.stderr))
    raise SystemExit(run_cli(argv))


if __name__ == "__main__":
    main()
