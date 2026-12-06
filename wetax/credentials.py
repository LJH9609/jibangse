# -*- coding: utf-8 -*-
"""공통 로그인 금고(``jhvault``) 연결, 이중 읽기, 잠금 연동 및 비밀 마스킹 모듈.

원칙:
1. ``wetax/`` 패키지는 앱 본체(``지방세_v<버전>.py``)를 import하지 않는다.
2. 위택스 공동인증서(``cert``)와 2CAPTCHA API 키(``twocaptcha``)는 공통 금고를 먼저 읽고,
   금고에 없을 때만 기존 저장소(``config.json`` 또는 ``TWOCAPTCHA_API_KEY``)를 예비로 읽는다.
   기존 ``config.json``은 자동 삭제하거나 변경하지 않는다.
3. 금고에 ``AUTH_BLOCKED`` 잠금이 걸려 있으면 절대 ``config.json``으로 우회하지 않고 즉시 중단한다.
4. 꺼낸 비밀번호·API 키는 불투명 ``Secret`` 래퍼로만 보관하고 ``use()`` 안에서만 짧게 사용하며,
   모든 로그·예외 출력은 ``SecretMasker``로 가린다.
"""

from __future__ import annotations

import hmac
import importlib.util
import json
import os
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Literal, TypeVar

CONSUMER_NAME = "지방세"
CERT_SERVICE = "cert"
TWOCAPTCHA_SERVICE = "twocaptcha"

# 계층 3 표준 종료 코드 (통합 설계안 2-4)
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CANCELLED = 2
EXIT_NEED_LOGIN = 3
EXIT_AUTH_BLOCKED = 4

MASK_TOKEN = "***"

REPO_ROOT = Path(__file__).resolve().parents[1]
VAULT_LINK_PATH = REPO_ROOT / "vault_link.py"

_T = TypeVar("_T")

# 주민등록번호(하이픈/공백 유무 포함) 및 비밀번호 키=값 마스킹 패턴 (금고 미설치 폴백용)
_RRN_PATTERN = re.compile(r"(?<!\d)\d{6}[-\s]?[1-8]\d{6}(?!\d)")
_KV_SECRET_PATTERN = re.compile(
    r"""(?i)(["']?(?:password|passwd|pwd|cert_pw|cert_password|api_key|apikey|api_token|"""
    r"""secret|token|비밀번호|비번|인증서암호|인증서비밀번호|주민번호|주민등록번호)"""
    r"""["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,&;}\]]+)"""
)

# 위택스/공동인증서 창 비밀번호 거절 명확 문구 목록
# (전자신고 wetax/login.py의 _CERT_REJECTED_PATTERNS와 일관되게 유지하고,
# "5회"·"초과"·"오류" 단독 안내 문구로 인한 오탐을 배제한다)
_CERT_REJECTED_PHRASES: tuple[str, ...] = (
    "비밀번호가 틀",
    "비밀번호가 일치하지",
    "비밀번호가 올바르지",
    "비밀번호가 잘못",
    "비밀번호를 잘못",
    "비밀번호가 맞지 않",
    "비밀번호 불일치",
    "틀린 비밀번호",
    "틀린 인증서 비밀번호",
    "잘못된 비밀번호",
    "잘못된 인증서 비밀번호",
    "올바르지 않은 비밀번호",
    "올바르지 않은 인증서 비밀번호",
    "암호가 틀",
    "암호가 일치하지",
    "암호가 올바르지",
    "암호가 잘못",
    "암호를 잘못",
    "암호가 맞지 않",
    "암호 불일치",
    "틀린 암호",
    "틀린 인증서 암호",
    "잘못된 암호",
    "잘못된 인증서 암호",
    "올바르지 않은 암호",
    "올바르지 않은 인증서 암호",
    "인증서 로그인에 실패",
)

# "비밀번호 오류 시 인증서가 잠깁니다" 같은 조건 안내 문구는 제외하고 실제 오류 통지만 잡는다.
_CERT_ERROR_NOTICE_PATTERN = re.compile(r"(?:비밀번호|암호)\s*오류(?!\s*시)")


def _validate_config_path(path: Path) -> Path:
    """테스트 격리 가드 훅(기본 구현은 경로를 그대로 돌려준다)."""
    return path


# ----------------------------------------------------------------------------
# 예외 및 표준 프로토콜 문구
# ----------------------------------------------------------------------------
class CertCredentialError(RuntimeError):
    """공동인증서 자격 증명 조회·잠금·금고 오류."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "VAULT_ERROR",
        exit_code: int = EXIT_ERROR,
        item_ref: str = CERT_SERVICE,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.item_ref = item_ref

    @property
    def protocol_line(self) -> str:
        if self.code in ("NEED_LOGIN", "AUTH_BLOCKED"):
            return f"{self.code} {self.item_ref}"
        return f"ERROR {mask_text(str(self))}"


class CertNotRegisteredError(CertCredentialError):
    """공통 금고와 예비 설정 어디에도 공동인증서가 등록되지 않았을 때 발생한다."""

    def __init__(self, item_ref: str = CERT_SERVICE, detail: str = "") -> None:
        base = f"NEED_LOGIN {item_ref}"
        msg = (
            f"{base}: 로그인 금고에 공동인증서({item_ref})가 등록되어 있지 않습니다. "
            f"`py -3.12 -m jhvault card {item_ref}` 또는 앱의 [공동인증서 금고 설정]으로 등록해 주세요."
        )
        if detail:
            msg = f"{base}: {detail}"
        super().__init__(msg, code="NEED_LOGIN", exit_code=EXIT_NEED_LOGIN, item_ref=item_ref)


class CertAuthBlockedError(CertCredentialError):
    """직전 비밀번호 거절로 잠금 방지(AUTH_BLOCKED) 상태일 때 발생한다."""

    def __init__(self, item_ref: str = CERT_SERVICE, detail: str = "") -> None:
        base = f"AUTH_BLOCKED {item_ref}"
        msg = (
            f"{base}: 직전 인증서 비밀번호 거절로 잠금 방지 중입니다. "
            f"추가 시도를 중단합니다. 로그인 금고(`py -3.12 -m jhvault card {item_ref}`)에서 "
            "비밀번호를 바꿔 저장하거나, 비밀번호가 맞다면 카드 상단의 "
            "「그대로 한 번 더 시도 (잠금 해제)」를 눌러 주세요."
        )
        if detail:
            msg = f"{base}: {detail}"
        super().__init__(msg, code="AUTH_BLOCKED", exit_code=EXIT_AUTH_BLOCKED, item_ref=item_ref)


def format_need_login(item_ref: str = CERT_SERVICE) -> str:
    return f"NEED_LOGIN {item_ref}"


def format_auth_blocked(item_ref: str = CERT_SERVICE) -> str:
    return f"AUTH_BLOCKED {item_ref}"


def format_result(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return f"RESULT {mask_text(raw)}"


# ----------------------------------------------------------------------------
# vault_link.py 로더
# ----------------------------------------------------------------------------
def _load_vault_link_module() -> ModuleType | None:
    if not VAULT_LINK_PATH.is_file():
        return None
    existing = sys.modules.get("vault_link")
    if existing is not None and getattr(existing, "__file__", None):
        try:
            if Path(existing.__file__).resolve() == VAULT_LINK_PATH.resolve():
                return existing
        except OSError:
            pass
    spec = importlib.util.spec_from_file_location("vault_link", str(VAULT_LINK_PATH))
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["vault_link"] = mod
    spec.loader.exec_module(mod)
    return mod


def is_vault_disabled() -> bool:
    link = _load_vault_link_module()
    if link is not None:
        return bool(link.is_disabled())
    return os.environ.get("JHVAULT_DISABLE", "").strip().lower() in {"1", "true", "yes", "on"}


def load_vault_module() -> ModuleType | None:
    """``vault_link.py``로 ``jhvault`` 패키지를 불러온다. 비활성화·미설치면 ``None``."""
    if is_vault_disabled():
        return None
    link = _load_vault_link_module()
    if link is None:
        return None
    try:
        return link.load_module(start=REPO_ROOT)
    except ImportError:
        return None


def is_vault_available() -> bool:
    """이 PC에서 공통 로그인 금고(``jhvault``)를 사용할 수 있는지 확인한다."""
    if is_vault_disabled():
        return False
    link = _load_vault_link_module()
    if link is None:
        return False
    return link.find_vault_package(start=REPO_ROOT) is not None


def open_vault_or_none(vault_dir: str | os.PathLike[str] | None = None) -> Any | None:
    """공통 로그인 금고 ``Vault`` 인스턴스를 돌려준다. 비활성화·미설치면 ``None``."""
    mod = load_vault_module()
    if mod is None:
        return None
    return mod.open_vault(vault_dir=vault_dir)


# ----------------------------------------------------------------------------
# 불투명 Secret 및 SecretMasker (금고 미설치 환경에서도 동일 보호 보장)
# ----------------------------------------------------------------------------
class _FallbackMasker:
    """``jhvault``가 없는 환경에서 사용하는 경량 비밀·주민번호 가리개."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._secrets: set[str] = set()

    def register(self, *secrets: Any) -> None:
        with self._lock:
            for value in secrets:
                if value is None:
                    continue
                hook = getattr(value, "_jhvault_register_into", None)
                if callable(hook):
                    hook(self)
                    continue
                if isinstance(value, str) and value and value.strip():
                    self._add_raw(value)

    def _add_raw(self, raw: str) -> None:
        with self._lock:
            if raw and raw.strip():
                self._secrets.add(raw)
                escaped = json.dumps(raw, ensure_ascii=False)[1:-1]
                if escaped != raw and escaped.strip():
                    self._secrets.add(escaped)

    def clear(self) -> None:
        with self._lock:
            self._secrets.clear()

    def mask(self, text: str) -> str:
        if not text:
            return text
        masked = str(text)
        with self._lock:
            ordered = sorted(self._secrets, key=len, reverse=True)
        for secret in ordered:
            if secret in masked:
                masked = masked.replace(secret, MASK_TOKEN)
        masked = _RRN_PATTERN.sub(MASK_TOKEN, masked)
        masked = _KV_SECRET_PATTERN.sub(rf"\1{MASK_TOKEN}", masked)
        return masked


_FALLBACK_MASKER = _FallbackMasker()


def get_masker() -> Any:
    """현재 프로세스의 공용 ``SecretMasker``(금고 우선, 없으면 폴백)를 돌려준다."""
    mod = load_vault_module()
    if mod is not None:
        return mod.get_process_masker()
    return _FALLBACK_MASKER


def reset_masker() -> None:
    """테스트 정리용으로 마스커 등록 목록을 비운다."""
    _FALLBACK_MASKER.clear()
    mod = sys.modules.get("jhvault")
    if mod is not None and hasattr(mod, "reset_process_masker"):
        mod.reset_process_masker()


def mask_text(text: Any) -> str:
    """문자열에서 등록된 모든 비밀값과 주민번호 패턴을 ``***``로 가린다."""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return s
    # 금고 마스커와 폴백 마스커를 모두 통과시켜 어느 경로로 등록된 비밀이든 누락 없이 가린다.
    masked = _FALLBACK_MASKER.mask(s)
    mod = sys.modules.get("jhvault")
    if mod is not None and hasattr(mod, "get_process_masker"):
        masked = mod.get_process_masker().mask(masked)
    return masked


class _FallbackSecret:
    """``jhvault.Secret``과 동일한 계약을 지키는 폴백 불투명 비밀 래퍼."""

    __slots__ = ("_reveal", "_length")

    def __init__(self, value: str, *, register: bool = True) -> None:
        if not isinstance(value, str):
            raise TypeError("Secret 값은 문자열(str)이어야 합니다.")
        captured = value

        def _reveal() -> str:
            return captured

        object.__setattr__(self, "_reveal", _reveal)
        object.__setattr__(self, "_length", len(captured))
        if register and captured:
            _FALLBACK_MASKER._add_raw(captured)

    def use(self, fn: Callable[[str], _T]) -> _T:
        if not callable(fn):
            raise TypeError("use()에는 호출 가능한 함수를 넘겨야 합니다.")
        return fn(self._reveal())

    def matches(self, other: Any) -> bool:
        if isinstance(other, _FallbackSecret):
            return hmac.compare_digest(self._reveal().encode("utf-8"), other._reveal().encode("utf-8"))
        if hasattr(other, "use") and callable(other.use):
            return other.use(lambda s: hmac.compare_digest(self._reveal().encode("utf-8"), s.encode("utf-8")))
        if isinstance(other, str):
            return hmac.compare_digest(self._reveal().encode("utf-8"), other.encode("utf-8"))
        return False

    def _jhvault_register_into(self, masker: Any) -> None:
        masker._add_raw(self._reveal())

    def __len__(self) -> int:
        return self._length

    def __bool__(self) -> bool:
        return self._length > 0

    def __str__(self) -> str:
        return MASK_TOKEN

    def __repr__(self) -> str:
        return f"Secret({MASK_TOKEN!r})"

    def __format__(self, format_spec: str) -> str:
        return format(MASK_TOKEN, format_spec)

    def __bytes__(self) -> bytes:
        raise RuntimeError("Secret 객체는 bytes로 직접 변환할 수 없습니다.")

    def __add__(self, other: Any) -> Any:
        raise RuntimeError("Secret 객체는 문자열과 직접 이어 붙일 수 없습니다.")

    def __radd__(self, other: Any) -> Any:
        raise RuntimeError("Secret 객체는 문자열과 직접 이어 붙일 수 없습니다.")

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("Secret 객체는 수정할 수 없습니다.")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("Secret 객체는 수정할 수 없습니다.")

    def __reduce__(self) -> Any:
        raise RuntimeError("Secret 객체는 pickle 직렬화할 수 없습니다.")

    def __reduce_ex__(self, protocol: int) -> Any:
        raise RuntimeError("Secret 객체는 pickle 직렬화할 수 없습니다.")

    def __getstate__(self) -> Any:
        raise RuntimeError("Secret 객체의 상태는 직렬화할 수 없습니다.")

    def __copy__(self) -> Any:
        raise RuntimeError("Secret 객체는 copy할 수 없습니다.")

    def __deepcopy__(self, memo: Any) -> Any:
        raise RuntimeError("Secret 객체는 deepcopy할 수 없습니다.")

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _FallbackSecret):
            return self.matches(other)
        return NotImplemented

    __hash__ = None  # type: ignore[assignment]


def is_secret(value: Any) -> bool:
    """값이 불투명 ``Secret`` 래퍼인지 확인한다."""
    return callable(getattr(value, "use", None)) and callable(getattr(value, "matches", None))


def wrap_secret(value: Any) -> Any:
    """문자열 또는 기존 ``Secret``을 불투명 ``Secret``으로 감싸고 마스커에 등록한다."""
    if value is None:
        value = ""
    if is_secret(value):
        get_masker().register(value)
        _FALLBACK_MASKER.register(value)
        return value
    if not isinstance(value, str):
        raise TypeError("비밀 값은 문자열 또는 Secret이어야 합니다.")
    mod = load_vault_module()
    if mod is not None:
        sec = mod.Secret(value, masker=mod.get_process_masker(), register=True)
        if value:
            _FALLBACK_MASKER._add_raw(value)
        return sec
    return _FallbackSecret(value, register=True)


class _MaskedLogProxy:
    """로그 콜백을 감싸 모든 출력에서 비밀·주민번호를 가린다.

    ``unittest.mock.Mock`` 등 원본 콜백의 속성(``call_args_list`` 등)도 그대로 위임한다.
    """

    def __init__(self, target: Callable[[str], Any]) -> None:
        self._target = target

    def __call__(self, message: Any) -> Any:
        return self._target(mask_text(str(message)))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target, name)


def wrap_log_callback(log_fn: Callable[[str], Any]) -> Callable[[Any], Any]:
    if isinstance(log_fn, _MaskedLogProxy):
        return log_fn
    return _MaskedLogProxy(log_fn)


# ----------------------------------------------------------------------------
# 공동인증서(cert) 이중 읽기 · 상태 조회 · 잠금 보고 · 카드 팝업
# ----------------------------------------------------------------------------
def normalize_cert_ref(cert: str | None = "default") -> str:
    """``'default'`` → ``'cert'``, ``'법인'`` → ``'cert@법인'`` 으로 정규화한다."""
    if cert is None:
        return CERT_SERVICE
    raw = str(cert).strip()
    if not raw or raw.lower() in ("default", CERT_SERVICE):
        return CERT_SERVICE
    if raw.lower().startswith(f"{CERT_SERVICE}@"):
        return raw
    if "@" in raw:
        raise CertCredentialError(
            f"지방세는 '{CERT_SERVICE}' 항목만 사용할 수 있습니다: {raw!r}",
            code="VAULT_SCHEMA_ERROR",
            exit_code=EXIT_ERROR,
            item_ref=CERT_SERVICE,
        )
    return f"{CERT_SERVICE}@{raw}"


def _parse_positive_int(value: Any, default: int = 1) -> int:
    try:
        parsed = int(str(value).strip())
        return parsed if parsed >= 1 else default
    except (ValueError, TypeError, AttributeError):
        return default


def _is_vault_exception(exc: BaseException, name: str) -> bool:
    return any(cls.__name__ == name for cls in type(exc).__mro__)


@dataclass(frozen=True)
class CertCredentials:
    """복호화된 공동인증서 자격 증명 핸들(비밀번호는 불투명 ``Secret``으로만 보관)."""

    password: Any
    cert_index: int
    cert_name: str = ""
    item_ref: str = CERT_SERVICE
    source: Literal["vault", "legacy_config", "explicit"] = "vault"

    def __repr__(self) -> str:
        return (
            f"CertCredentials(item_ref={self.item_ref!r}, cert_index={self.cert_index}, "
            f"cert_name={self.cert_name!r}, source={self.source!r}, password='***')"
        )

    def __str__(self) -> str:
        return self.__repr__()


def resolve_cert_credentials(
    cert: str | None = "default",
    *,
    config_loader: Callable[[], dict[str, Any]] | None = None,
    unprotect_fn: Callable[[str], str] | None = None,
    vault: Any | None = None,
    consumer: str = CONSUMER_NAME,
) -> CertCredentials:
    """공동인증서를 공통 금고 ``cert``에서 먼저 읽고, 없을 때만 ``config.json``을 예비로 읽는다.

    - 금고에 ``AUTH_BLOCKED``가 걸려 있으면 ``config.json``으로 넘어가지 않고 즉시 ``CertAuthBlockedError``.
    - 기존 ``config.json``은 삭제하거나 수정하지 않는다.
    """
    item_ref = normalize_cert_ref(cert)
    active_vault = vault if vault is not None else open_vault_or_none()

    if active_vault is not None:
        try:
            item = active_vault.open(item_ref, consumer=consumer)
        except Exception as exc:
            if _is_vault_exception(exc, "AuthBlockedError"):
                raise CertAuthBlockedError(item_ref) from None
            if _is_vault_exception(exc, "NotRegisteredError"):
                if item_ref != CERT_SERVICE:
                    raise CertNotRegisteredError(item_ref) from None
                # 기본 프로필(cert)이 미등록일 때만 아래 config.json 예비 경로로 내려간다.
            else:
                raise CertCredentialError(
                    f"로그인 금고에서 '{item_ref}' 항목을 읽지 못했습니다: {mask_text(str(exc))}",
                    code="VAULT_ERROR",
                    exit_code=EXIT_ERROR,
                    item_ref=item_ref,
                ) from None
        else:
            pw_secret = wrap_secret(item.secret("password"))
            raw_idx = item.text("cert_index", default="")
            if raw_idx:
                cert_index = _parse_positive_int(raw_idx, default=1)
            elif config_loader is not None:
                cfg = config_loader() or {}
                cert_index = _parse_positive_int(cfg.get("cert_index", 1), default=1)
            else:
                cert_index = 1
            cert_name = item.text("cert_name", default="")
            return CertCredentials(
                password=pw_secret,
                cert_index=cert_index,
                cert_name=cert_name,
                item_ref=getattr(item, "item_ref", item_ref),
                source="vault",
            )

    # 예비 경로: 기존 config.json (기본 프로필만, 자동 삭제·수정 없음)
    if item_ref == CERT_SERVICE and config_loader is not None and unprotect_fn is not None:
        cfg = config_loader() or {}
        token = cfg.get("cert_password", "")
        if isinstance(token, str) and token:
            try:
                raw_pw = unprotect_fn(token)
            except Exception:
                raw_pw = ""
            if raw_pw:
                pw_secret = wrap_secret(raw_pw)
                cert_index = _parse_positive_int(cfg.get("cert_index", 1), default=1)
                return CertCredentials(
                    password=pw_secret,
                    cert_index=cert_index,
                    cert_name="",
                    item_ref=CERT_SERVICE,
                    source="legacy_config",
                )

    raise CertNotRegisteredError(item_ref)


def get_cert_status(
    cert: str | None = "default",
    *,
    config_loader: Callable[[], dict[str, Any]] | None = None,
    vault: Any | None = None,
) -> dict[str, Any]:
    """복호화 없이 공동인증서 금고 등록·잠금 상태와 기존 ``config.json`` 보유 여부를 조회한다."""
    item_ref = normalize_cert_ref(cert)
    active_vault = vault if vault is not None else open_vault_or_none()
    cfg = (config_loader() or {}) if config_loader is not None else {}
    legacy_present = bool(item_ref == CERT_SERVICE and cfg.get("cert_password"))
    legacy_index = _parse_positive_int(cfg.get("cert_index", 1), default=1)

    if active_vault is not None:
        try:
            st = active_vault.status(item_ref)
        except Exception as exc:
            return {
                "vault_available": True,
                "item_ref": item_ref,
                "registered": False,
                "auth_blocked": False,
                "corrupted": True,
                "display_hint": "",
                "saved_at": None,
                "last_login_ok": None,
                "last_login_reason": None,
                "legacy_config_present": legacy_present,
                "legacy_cert_index": legacy_index,
                "effective_source": "none",
                "exit_code": EXIT_ERROR,
                "protocol_line": f"ERROR {mask_text(str(exc))}",
            }

        if st.corrupted:
            exit_code = EXIT_ERROR
            protocol_line = f"CORRUPTED {st.item_ref}"
            effective = "none"
        elif st.auth_blocked:
            exit_code = EXIT_AUTH_BLOCKED
            protocol_line = format_auth_blocked(st.item_ref)
            effective = "none"
        elif st.registered:
            exit_code = EXIT_OK
            hint = f" ({st.display_hint})" if st.display_hint else ""
            protocol_line = f"OK {st.item_ref}{hint}"
            effective = "vault"
        elif legacy_present:
            exit_code = EXIT_OK
            protocol_line = f"OK {item_ref} (config.json 예비)"
            effective = "legacy_config"
        else:
            exit_code = EXIT_NEED_LOGIN
            protocol_line = format_need_login(st.item_ref)
            effective = "none"

        return {
            "vault_available": True,
            "item_ref": st.item_ref,
            "registered": bool(st.registered),
            "auth_blocked": bool(st.auth_blocked),
            "corrupted": bool(st.corrupted),
            "display_hint": str(st.display_hint or ""),
            "saved_at": st.saved_at,
            "last_login_ok": st.last_login_ok,
            "last_login_reason": st.last_login_reason,
            "legacy_config_present": legacy_present,
            "legacy_cert_index": legacy_index,
            "effective_source": effective,
            "exit_code": exit_code,
            "protocol_line": protocol_line,
        }

    # 금고 미설치·비활성화 환경
    if legacy_present:
        return {
            "vault_available": False,
            "item_ref": item_ref,
            "registered": False,
            "auth_blocked": False,
            "corrupted": False,
            "display_hint": "",
            "saved_at": None,
            "last_login_ok": None,
            "last_login_reason": None,
            "legacy_config_present": True,
            "legacy_cert_index": legacy_index,
            "effective_source": "legacy_config",
            "exit_code": EXIT_OK,
            "protocol_line": f"OK {item_ref} (config.json 예비)",
        }
    return {
        "vault_available": False,
        "item_ref": item_ref,
        "registered": False,
        "auth_blocked": False,
        "corrupted": False,
        "display_hint": "",
        "saved_at": None,
        "last_login_ok": None,
        "last_login_reason": None,
        "legacy_config_present": False,
        "legacy_cert_index": legacy_index,
        "effective_source": "none",
        "exit_code": EXIT_NEED_LOGIN,
        "protocol_line": format_need_login(item_ref),
    }


def ensure_cert_not_blocked(
    item_ref: str = CERT_SERVICE,
    *,
    vault: Any | None = None,
) -> None:
    """공통 금고에 잠금 방지(``AUTH_BLOCKED``)가 걸려 있으면 즉시 ``CertAuthBlockedError``를 올린다."""
    canonical = normalize_cert_ref(item_ref)
    active_vault = vault if vault is not None else open_vault_or_none()
    if active_vault is None:
        return
    try:
        st = active_vault.status(canonical)
    except Exception:
        return
    if getattr(st, "auth_blocked", False):
        raise CertAuthBlockedError(canonical)


def report_cert_login(
    *,
    ok: bool,
    reason: str = "",
    item_ref: str = CERT_SERVICE,
    vault: Any | None = None,
    consumer: str = CONSUMER_NAME,
) -> Any | None:
    """로그인 결과를 공통 금고에 보고한다. ``ok=False, reason='auth_rejected'``면 전체 프로그램에 잠금 공유."""
    canonical = normalize_cert_ref(item_ref)
    active_vault = vault if vault is not None else open_vault_or_none()
    if active_vault is None:
        return None
    try:
        return active_vault.report_login(
            canonical,
            ok=bool(ok),
            reason=reason,
            consumer=consumer,
        )
    except Exception:
        return None


def launch_cert_card(
    item_ref: str = CERT_SERVICE,
    *,
    consumer: str = CONSUMER_NAME,
    vault: Any | None = None,
    python_executable: str | None = None,
) -> bool:
    """공통 금고 ``card cert`` 별도 프로세스 입력 창을 띄우고 변경 여부를 돌려준다."""
    canonical = normalize_cert_ref(item_ref)
    mod = load_vault_module()
    if mod is None:
        raise CertCredentialError(
            "로그인 금고가 이 PC에 없습니다. 도구연결 「받기·올리기」로 받아 주세요.",
            code="VAULT_UNAVAILABLE",
            exit_code=EXIT_ERROR,
            item_ref=canonical,
        )
    vault_dir = getattr(vault, "vault_dir", None) if vault is not None else None
    return bool(
        mod.launch_card_subprocess(
            canonical,
            consumer,
            vault_dir=vault_dir,
            python_executable=python_executable,
        )
    )


def is_cert_rejection_message(text: str | None) -> bool:
    """대화상자·알림창 문구가 인증서 비밀번호 거절(불일치·오류)인지 판별한다."""
    if not text:
        return False
    normalized = " ".join(str(text).split())
    if not normalized:
        return False
    if any(phrase in normalized for phrase in _CERT_REJECTED_PHRASES):
        return True
    return bool(_CERT_ERROR_NOTICE_PATTERN.search(normalized))


# ----------------------------------------------------------------------------
# 2CAPTCHA API 키 (금고 twocaptcha 우선, TWOCAPTCHA_API_KEY 환경변수 예비)
# ----------------------------------------------------------------------------
def resolve_twocaptcha_api_key(
    *,
    vault: Any | None = None,
    consumer: str = CONSUMER_NAME,
) -> Any | None:
    """2CAPTCHA API 키를 공통 금고 ``twocaptcha``에서 먼저 읽고, 없으면 ``TWOCAPTCHA_API_KEY`` 환경변수를 읽는다.

    반환값은 불투명 ``Secret`` 객체 또는 ``None``이다.
    """
    active_vault = vault if vault is not None else open_vault_or_none()
    if active_vault is not None:
        try:
            item = active_vault.open(TWOCAPTCHA_SERVICE, consumer=consumer)
            return wrap_secret(item.secret("api_key"))
        except Exception:
            pass

    env_key = os.getenv("TWOCAPTCHA_API_KEY", "").strip()
    if env_key:
        return wrap_secret(env_key)
    return None


__all__ = [
    "CONSUMER_NAME",
    "CERT_SERVICE",
    "TWOCAPTCHA_SERVICE",
    "EXIT_OK",
    "EXIT_ERROR",
    "EXIT_CANCELLED",
    "EXIT_NEED_LOGIN",
    "EXIT_AUTH_BLOCKED",
    "MASK_TOKEN",
    "CertCredentialError",
    "CertNotRegisteredError",
    "CertAuthBlockedError",
    "CertCredentials",
    "format_need_login",
    "format_auth_blocked",
    "format_result",
    "is_vault_disabled",
    "is_vault_available",
    "load_vault_module",
    "open_vault_or_none",
    "get_masker",
    "reset_masker",
    "mask_text",
    "is_secret",
    "wrap_secret",
    "wrap_log_callback",
    "normalize_cert_ref",
    "resolve_cert_credentials",
    "get_cert_status",
    "ensure_cert_not_blocked",
    "report_cert_login",
    "launch_cert_card",
    "is_cert_rejection_message",
    "resolve_twocaptcha_api_key",
    "_validate_config_path",
]
