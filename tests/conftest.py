"""지방세 테스트 공통 격리 가드 및 픽스처.

모든 테스트에서 실제 ``%LOCALAPPDATA%\\JHLoginVault``와 실제 저장소 폴더의 ``config.json``
접근을 원천 차단하고, 임시 폴더에서만 실행되도록 강제한다.
"""

from __future__ import annotations

import atexit
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wetax import credentials as cred_mod  # noqa: E402

PROTECTED_LOCALAPPDATA_DIRS: tuple[str, ...] = (
    "JHLoginVault",
    "yangdoseoksa",
    "realty_docs",
    "yangdobaksa-input",
)


def _strip_win_extended_prefix(raw: str) -> str:
    if raw.startswith("\\\\?\\UNC\\"):
        return "\\\\" + raw[8:]
    if raw.startswith("\\\\?\\"):
        return raw[4:]
    return raw


def _normalize_for_guard(path: Path) -> Path:
    raw = _strip_win_extended_prefix(str(path))
    resolved = Path(raw).resolve()
    cleaned = _strip_win_extended_prefix(str(resolved))
    return Path(os.path.normcase(os.path.normpath(cleaned)))


def _real_localappdata_root() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return _normalize_for_guard(Path(base))
    return _normalize_for_guard(Path.home() / "AppData" / "Local")


# 테스트 시작 시점의 실제 PC 인증 경로를 고정해 monkeypatch 뒤에도 원천 차단한다.
_INITIAL_LOCALAPPDATA_ROOT: Path = _real_localappdata_root()
_INITIAL_REAL_CONFIG: Path = _normalize_for_guard(REPO_ROOT / "config.json")
_INITIAL_PROTECTED_DIRS: tuple[tuple[str, Path], ...] = tuple(
    (name, _normalize_for_guard(_INITIAL_LOCALAPPDATA_ROOT / name))
    for name in PROTECTED_LOCALAPPDATA_DIRS
)
_SESSION_TMP_DIR: Path | None = None


def _is_inside(path: Path, parent: Path) -> bool:
    try:
        _normalize_for_guard(path).relative_to(_normalize_for_guard(parent))
        return True
    except ValueError:
        return False


def assert_not_real_protected_path(target: Path) -> None:
    """실제 ``%LOCALAPPDATA%\\JHLoginVault`` 등 인증 경로와 실제 ``config.json`` 접근을 즉시 차단한다."""
    resolved = _normalize_for_guard(target)
    if resolved == _INITIAL_REAL_CONFIG:
        raise RuntimeError(
            "테스트가 실제 저장소 폴더의 config.json에 접근하려 해 즉시 차단했습니다."
        )
    for name, real_dir in _INITIAL_PROTECTED_DIRS:
        if resolved == real_dir or _is_inside(resolved, real_dir):
            raise RuntimeError(
                f"테스트가 실제 인증 경로(%LOCALAPPDATA%\\{name})에 접근하려 해 즉시 차단했습니다."
            )
    current_local = _real_localappdata_root()
    current_real_vault = _normalize_for_guard(current_local / "JHLoginVault")
    if resolved == current_real_vault or _is_inside(resolved, current_real_vault):
        raise RuntimeError(
            "테스트가 실제 금고 경로(%LOCALAPPDATA%\\JHLoginVault)에 접근하려 해 즉시 차단했습니다."
        )


def _install_jhvault_guard() -> None:
    """``jhvault``를 불러올 수 있는 환경이면 ``resolve_vault_dir``에 경로 가드를 건다."""
    mod = cred_mod.load_vault_module()
    if mod is None:
        return
    store_mod = sys.modules.get("jhvault.store")
    if store_mod is None:
        return
    orig_resolve = store_mod.resolve_vault_dir
    if getattr(orig_resolve, "_jibangse_test_guarded", False):
        return

    def _guarded_resolve(vault_dir: Any = None) -> Path:
        resolved = orig_resolve(vault_dir)
        assert_not_real_protected_path(resolved)
        return resolved

    _guarded_resolve._jibangse_test_guarded = True  # type: ignore[attr-defined]
    store_mod.resolve_vault_dir = _guarded_resolve
    mod.resolve_vault_dir = _guarded_resolve


def pytest_configure(config: pytest.Config) -> None:
    """테스트 수집 이전부터 실제 금고·config.json 접근을 원천 차단한다."""
    global _SESSION_TMP_DIR
    for env_key in ("JHVAULT_DIR", "WETAX_CONFIG_PATH"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            assert_not_real_protected_path(Path(env_val))

    _SESSION_TMP_DIR = Path(tempfile.mkdtemp(prefix="jibangse_pytest_"))
    atexit.register(lambda d=_SESSION_TMP_DIR: shutil.rmtree(d, ignore_errors=True))

    os.environ["JHVAULT_DIR"] = str(_SESSION_TMP_DIR / "session_vault")
    os.environ["WETAX_CONFIG_PATH"] = str(_SESSION_TMP_DIR / "session_config.json")
    os.environ["WETAX_LOG_DIR"] = str(_SESSION_TMP_DIR / "logs")     # 시험 줄이 실제 진행 기록에 섞이지 않게
    os.environ.pop("TWOCAPTCHA_API_KEY", None)

    orig_validate = cred_mod._validate_config_path
    if not getattr(orig_validate, "_jibangse_test_guarded", False):

        def _guarded_config_path(path: Path) -> Path:
            resolved = orig_validate(path)
            assert_not_real_protected_path(resolved)
            return resolved

        _guarded_config_path._jibangse_test_guarded = True  # type: ignore[attr-defined]
        cred_mod._validate_config_path = _guarded_config_path

    _install_jhvault_guard()


class FakeDpapiBackend:
    """비-Windows CI 및 결정적 시험용 가짜 DPAPI 백엔드."""

    _TAG = b"FAKEDPAPI1:"

    def __init__(self, *, key_salt: bytes = b"jibangse-test-machine") -> None:
        self._key_salt = key_salt

    def available(self) -> bool:
        return True

    def _keystream(self, entropy: bytes | None, length: int) -> bytes:
        seed = self._key_salt + b"|" + (entropy or b"")
        out = bytearray()
        counter = 0
        while len(out) < length:
            out.extend(hashlib.sha256(seed + counter.to_bytes(4, "big")).digest())
            counter += 1
        return bytes(out[:length])

    def _mac(self, entropy: bytes | None, payload: bytes) -> bytes:
        return hashlib.sha256(self._key_salt + b"|mac|" + (entropy or b"") + b"|" + payload).digest()

    def protect(self, data: bytes, entropy: bytes | None) -> bytes:
        stream = self._keystream(entropy, len(data))
        xored = bytes(a ^ b for a, b in zip(data, stream))
        return self._TAG + self._mac(entropy, xored) + xored

    def unprotect(self, data: bytes, entropy: bytes | None) -> bytes:
        if not data.startswith(self._TAG) or len(data) < len(self._TAG) + 32:
            raise RuntimeError("가짜 DPAPI 암호문 형식 손상")
        rest = data[len(self._TAG) :]
        expected_mac, xored = rest[:32], rest[32:]
        if self._mac(entropy, xored) != expected_mac:
            raise RuntimeError("가짜 DPAPI 복호화 실패")
        stream = self._keystream(entropy, len(xored))
        return bytes(a ^ b for a, b in zip(xored, stream))


@pytest.fixture(autouse=True)
def isolate_jibangse_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """모든 테스트에서 금고와 config.json을 임시 폴더로 격리하고 마스커를 초기화한다."""
    vault_dir = tmp_path / "isolated_vault"
    config_path = tmp_path / "isolated_config.json"
    monkeypatch.setenv("JHVAULT_DIR", str(vault_dir))
    monkeypatch.setenv("WETAX_CONFIG_PATH", str(config_path))
    monkeypatch.delenv("JHVAULT_DISABLE", raising=False)
    monkeypatch.delenv("TWOCAPTCHA_API_KEY", raising=False)

    # 이미 로드된 앱 모듈(test_issuance / test_app_fakes / wetax.headless)의 CONFIG_PATH도 함께 격리한다.
    for mod_name in ("wetax_under_test", "wetax_app_fakes", "jibangse_app"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "CONFIG_PATH"):
            monkeypatch.setattr(mod, "CONFIG_PATH", config_path)
            if hasattr(mod, "_validate_config_path"):
                monkeypatch.setattr(mod, "_validate_config_path", cred_mod._validate_config_path)

    _install_jhvault_guard()
    cred_mod.reset_masker()
    yield vault_dir
    cred_mod.reset_masker()


@pytest.fixture
def isolated_vault(isolate_jibangse_env: Path) -> Any:
    """``jhvault``가 설치된 환경이면 임시 폴더의 실제 ``Vault``(가짜 DPAPI)를 돌려준다."""
    mod = cred_mod.load_vault_module()
    if mod is None:
        pytest.skip("이 환경에 로그인금고(jhvault)가 없어 실제 Vault 통합 시험을 건너뜁니다.")
    return mod.open_vault(
        vault_dir=isolate_jibangse_env,
        backend=FakeDpapiBackend(),
        masker=mod.get_process_masker(),
    )
