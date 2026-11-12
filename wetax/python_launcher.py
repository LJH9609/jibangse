# -*- coding: utf-8 -*-
"""프로그램을 항상 Python 3.12로 실행되게 하는 자동 재실행 도우미.

paddlepaddle/ddddocr 는 Python 3.13+ 배포판이 없어, 3.14로 실행하면 CAPTCHA 자동
풀이가 조용히 꺼진다. 사용자가 `python 지방세_v<버전>.py`나 더블클릭으로 다른 버전을
띄우더라도, 이 모듈이 설치된 3.12를 찾아 같은 인자로 다시 실행하고 그 결과 코드로
종료한다. 3.12를 못 찾으면 현재 인터프리터로 계속 진행한다(자동 풀이만 비활성).

env:
  WETAX_NO_REEXEC=1  재실행 금지(자식 프로세스에 자동으로 설정돼 무한 재귀를 막는다)
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

REQUIRED = (3, 12)
_GUARD_ENV = "WETAX_NO_REEXEC"


def _candidates() -> List[List[str]]:
    """3.12 인터프리터일 가능성이 있는 실행 명령들(우선순위 순)."""
    cands: List[List[str]] = []
    py = shutil.which("py")
    if py:
        cands.append([py, "-3.12"])
    local = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    for path in (
        Path(local) / "Python" / "pythoncore-3.12-64" / "python.exe",      # python.org 신형 설치 위치
        Path(local) / "Programs" / "Python" / "Python312" / "python.exe",  # python.org 구형 설치 위치
        Path(program_files) / "Python312" / "python.exe",
        Path(r"C:\Python312\python.exe"),
    ):
        if path.exists():
            cands.append([str(path)])
    for name in ("python3.12", "python312"):
        exe = shutil.which(name)
        if exe:
            cands.append([exe])
    return cands


def _is_required_version(cmd: List[str]) -> bool:
    try:
        out = subprocess.run(
            cmd + ["-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return False
    return out.returncode == 0 and out.stdout.strip() == "%d.%d" % REQUIRED


def find_python312() -> Optional[List[str]]:
    """설치된 Python 3.12 실행 명령을 돌려준다. 없으면 None."""
    for cmd in _candidates():
        if _is_required_version(cmd):
            return cmd
    return None


def reexec_if_needed(script: str, argv: Optional[List[str]] = None,
                     log=print) -> None:
    """현재 인터프리터가 3.12가 아니면 3.12로 스크립트를 다시 실행하고 종료한다.

    - 이미 3.12이거나, EXE(frozen)이거나, WETAX_NO_REEXEC 가 설정돼 있으면 아무 것도 안 한다.
    - 3.12를 찾지 못하면 안내만 남기고 현재 인터프리터로 계속 진행한다.
    """
    if getattr(sys, "frozen", False):
        return
    if sys.version_info[:2] == REQUIRED:
        return
    if os.environ.get(_GUARD_ENV):
        return

    cmd = find_python312()
    if not cmd:
        log("Python 3.12를 찾지 못해 현재 버전(%d.%d)으로 실행합니다. "
            "CAPTCHA 자동 풀이를 쓰려면 `py install 3.12` 후 다시 실행하세요."
            % sys.version_info[:2])
        return

    args = list(argv if argv is not None else sys.argv[1:])
    full = cmd + [str(Path(script).resolve())] + args
    log("Python %d.%d 대신 3.12로 다시 실행합니다: %s" % (sys.version_info[0], sys.version_info[1], " ".join(cmd)))
    env = dict(os.environ)
    env[_GUARD_ENV] = "1"
    try:
        sys.stdout.flush()
    except Exception:
        pass
    try:
        rc = subprocess.call(full, env=env)
    except Exception as e:
        log(f"3.12 재실행 실패({e}). 현재 버전으로 계속 진행합니다.")
        return
    sys.exit(rc)
