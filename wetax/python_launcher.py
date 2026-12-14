# -*- coding: utf-8 -*-
"""프로그램을 항상 Python 3.12로 실행되게 하는 자동 재실행 도우미.

CAPTCHA 자동 풀이에 쓰는 paddlepaddle 이 Python 3.14 배포판을 내지 않아 3.12가 필요하다.
사용자가 `python 지방세_v<버전>.py`, 더블클릭, `지방세 실행.cmd` 등 어떤 Python으로
띄우더라도 이 모듈이 3.12를 찾아 같은 인자로 다시 실행하고 그 결과 코드로 종료한다.

3.12를 찾는 순서:
  1. 저장소 폴더의 `.venv`(uv로 만든 3.12 가상환경, 지금 requirements.txt 로 설치를 마친 것만)
  2. 직접 설치한 3.12(`py -3.12`, python.org 설치 위치, PATH의 `python3.12`)
  3. 둘 다 없으면 uv로 `.venv`를 새로 만들고(`uv venv --python 3.12`) 의존성을 설치한다.
     requirements.txt·uv-excludes.txt 가 바뀌었으면 같은 방법으로 새로 만든다.
     uv도 없으면 설치 방법을 한 줄로 안내하고 멈춘다(종료 코드 2).

처음 설치만 따로 하려면: `py -m wetax.python_launcher setup` (저장소 폴더에서).

env:
  WETAX_NO_REEXEC=1  재실행 금지(자식 프로세스에 자동으로 설정돼 무한 재귀를 막는다).
                     3.12 없이 현재 버전으로 억지로 돌릴 때도 쓴다(자동 풀이만 꺼짐).
"""
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, Sequence

REQUIRED = (3, 12)
_GUARD_ENV = "WETAX_NO_REEXEC"
REPO_ROOT = Path(__file__).resolve().parents[1]
VENV_DIRNAME = ".venv"
REQUIREMENTS = "requirements.txt"
UV_EXCLUDES = "uv-excludes.txt"   # 함께 깔리면 부딪치는 패키지(opencv-python) 제외 목록
READY_STAMP = ".wetax_ready"   # 의존성 설치를 끝낸 requirements.txt 의 해시
EXIT_NO_UV = 2
EXIT_SETUP_FAILED = 1

UV_INSTALL_HINT = (
    "Python 3.12도 uv도 찾지 못했습니다. uv를 설치한 뒤 다시 실행하세요: "
    "py -m pip install uv   (또는 winget install astral-sh.uv)"
)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def venv_python(root: Optional[Path] = None) -> Path:
    """저장소의 3.12 가상환경 파이썬 경로(있든 없든)."""
    base = Path(root) if root is not None else REPO_ROOT
    if os.name == "nt":
        return base / VENV_DIRNAME / "Scripts" / "python.exe"
    return base / VENV_DIRNAME / "bin" / "python"


def _requirements_hash(base: Path) -> str:
    h = hashlib.sha256()
    for name in (REQUIREMENTS, UV_EXCLUDES):
        try:
            h.update((base / name).read_bytes())
        except OSError:
            if name == REQUIREMENTS:
                return ""
        h.update(b"\0")
    return h.hexdigest()


def venv_ready(root: Optional[Path] = None) -> bool:
    """`.venv`가 있고 지금 requirements.txt 로 설치를 끝냈는지(중간에 실패한 가상환경은 쓰지 않는다)."""
    base = Path(root) if root is not None else REPO_ROOT
    stamp = base / VENV_DIRNAME / READY_STAMP
    try:
        return venv_python(base).exists() and stamp.read_text(encoding="ascii").strip() == _requirements_hash(base)
    except OSError:
        return False


def _candidates(root: Optional[Path] = None) -> List[List[str]]:
    """3.12 인터프리터일 가능성이 있는 실행 명령들(우선순위 순)."""
    cands: List[List[str]] = []
    if venv_ready(root):
        cands.append([str(venv_python(root))])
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
            creationflags=_NO_WINDOW,
        )
    except Exception:
        return False
    return out.returncode == 0 and out.stdout.strip() == "%d.%d" % REQUIRED


def find_python312(root: Optional[Path] = None) -> Optional[List[str]]:
    """3.12 실행 명령(저장소 .venv 우선)을 돌려준다. 없으면 None."""
    for cmd in _candidates(root):
        if _is_required_version(cmd):
            return cmd
    return None


def find_uv() -> Optional[List[str]]:
    """uv 실행 명령. PATH의 uv.exe → 현재 파이썬에 pip로 깐 uv(`python -m uv`) 순."""
    exe = shutil.which("uv")
    if exe:
        return [exe]
    try:
        probe = subprocess.run(
            [sys.executable, "-m", "uv", "--version"],
            capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW,
        )
        if probe.returncode == 0:
            return [sys.executable, "-m", "uv"]
    except Exception:
        pass
    return None


def _mentions_playwright(req: Path) -> bool:
    try:
        lines = req.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return any(line.split("#")[0].strip().lower().startswith("playwright") for line in lines)


def _stderr_target():
    try:
        sys.stderr.flush()
        return sys.stderr.fileno()
    except Exception:
        return None


def create_venv(root: Optional[Path] = None, uv: Optional[List[str]] = None,
                log: Callable[[str], None] = print,
                run: Callable[..., int] = subprocess.call) -> Path:
    """uv로 저장소에 3.12 가상환경을 만들고 의존성·Chromium을 설치해 그 파이썬 경로를 돌려준다.

    실패하면 RuntimeError. uv가 없으면 FileNotFoundError(안내 문구 포함).
    """
    base = Path(root) if root is not None else REPO_ROOT
    uv_cmd = uv or find_uv()
    if not uv_cmd:
        raise FileNotFoundError(UV_INSTALL_HINT)
    vpy = venv_python(base)
    req = base / REQUIREMENTS
    excludes = base / UV_EXCLUDES
    # 늘 새로 만든다(--clear): 중간에 실패했거나 목록이 바뀐 가상환경에 남은 패키지가 섞이지 않게.
    # 받은 패키지는 uv 캐시에 있어 두 번째부터는 빠르다.
    steps: List[Sequence[str]] = [
        uv_cmd + ["venv", "--clear", "--python", "%d.%d" % REQUIRED, str(base / VENV_DIRNAME)],
    ]
    install = uv_cmd + ["pip", "install", "--python", str(vpy), "-r", str(req)]
    if excludes.exists():
        install += ["--excludes", str(excludes)]
    steps.append(install)
    if _mentions_playwright(req):
        steps.append([str(vpy), "-m", "playwright", "install", "chromium"])
    log("Python 3.12 가상환경을 준비합니다(처음 한 번, 몇 분 걸립니다): %s" % (base / VENV_DIRNAME))
    for step in steps:
        log("> " + " ".join(step))
        # 설치 진행 출력은 stderr 로 보낸다(`-m wetax.headless` 의 stdout 결과(JSON)를 더럽히지 않게).
        rc = run(list(step), cwd=str(base), stdout=_stderr_target())
        if rc != 0:
            raise RuntimeError("가상환경 준비 중 실패(종료 코드 %s): %s" % (rc, " ".join(step)))
    (base / VENV_DIRNAME / READY_STAMP).write_text(_requirements_hash(base), encoding="ascii")
    return vpy


def reexec_if_needed(script: Optional[str] = None, argv: Optional[List[str]] = None,
                     log: Callable[[str], None] = print, *, module: Optional[str] = None,
                     root: Optional[Path] = None) -> None:
    """현재 인터프리터가 3.12가 아니면 3.12로 다시 실행하고 그 종료 코드로 끝낸다.

    - script: 다시 실행할 파일. module 을 주면 `python -m module` 로 다시 실행한다.
    - 이미 3.12이거나, EXE(frozen)이거나, WETAX_NO_REEXEC 가 설정돼 있으면 아무 것도 안 한다.
    - 3.12가 없으면 uv로 저장소 `.venv`를 만든다. uv도 없으면 안내하고 종료 코드 2로 멈춘다.
    """
    if getattr(sys, "frozen", False):
        return
    if sys.version_info[:2] == REQUIRED:
        return
    if os.environ.get(_GUARD_ENV):
        return

    base = Path(root) if root is not None else REPO_ROOT
    cmd = find_python312(base)
    if not cmd:
        try:
            cmd = [str(create_venv(base, log=log))]
        except FileNotFoundError as e:
            log(str(e))
            sys.exit(EXIT_NO_UV)
        except Exception as e:
            log("%s\n가상환경 폴더(%s)를 지우고 다시 실행해 보세요." % (e, base / VENV_DIRNAME))
            sys.exit(EXIT_SETUP_FAILED)

    args = list(argv if argv is not None else sys.argv[1:])
    if module:
        full = cmd + ["-m", module] + args
    else:
        full = cmd + [str(Path(script or sys.argv[0]).resolve())] + args
    log("Python %d.%d 대신 3.12로 다시 실행합니다: %s" % (sys.version_info[0], sys.version_info[1], " ".join(cmd)))
    env = dict(os.environ)
    env[_GUARD_ENV] = "1"
    if module:
        # `-m wetax.xxx` 가 어느 폴더에서 불려도 패키지를 찾게 한다.
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(base), env.get("PYTHONPATH", "")) if p)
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


def main(argv: Optional[Sequence[str]] = None) -> int:
    """`py -m wetax.python_launcher setup|status`: 3.12 가상환경을 미리 만들거나 상태를 본다."""
    args = list(argv if argv is not None else sys.argv[1:])
    action = args[0] if args else "status"
    if action == "status":
        cmd = find_python312()
        print("3.12: " + (" ".join(cmd) if cmd else "없음"))
        uv = find_uv()
        print("uv: " + (" ".join(uv) if uv else "없음"))
        return 0
    if action == "setup":
        try:
            vpy = create_venv(log=print)
        except FileNotFoundError as e:
            print(e)
            return EXIT_NO_UV
        except Exception as e:
            print(e)
            return EXIT_SETUP_FAILED
        print("준비 완료: %s" % vpy)
        return 0
    print("사용법: py -m wetax.python_launcher [status|setup]")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
