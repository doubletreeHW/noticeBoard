"""여러 기능이 함께 쓰는 오류, 입력 검증, 횟수 제한, 메일 발송."""
import math
import os
import smtplib
import threading
import time
from email.message import EmailMessage

LIMITS = {}  # 키 → 시각 목록 (서버를 재시작하면 초기화된다)
LIMITS_LOCK = threading.Lock()


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def text(data, key, label, limit, minimum=1):
    value = data.get(key)
    value = value.strip() if isinstance(value, str) else ""
    if not minimum <= len(value) <= limit:
        raise ApiError(400, f"{label}: {minimum}~{limit}자로 입력해 주세요.")
    return value


def coord(data, lat_key="lat", lng_key="lng"):
    try:
        lat, lng = float(data[lat_key]), float(data[lng_key])
    except (KeyError, TypeError, ValueError):
        raise ApiError(400, "위치 좌표가 올바르지 않습니다.") from None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):  # NaN도 여기서 걸러진다
        raise ApiError(400, "위치 좌표가 범위를 벗어났습니다.")
    return round(lat, 7), round(lng, 7)


def number(data, key="id"):
    value = data.get(key)
    if type(value) is not int or not 0 < value < 2 ** 63:
        raise ApiError(400, "번호가 올바르지 않습니다.")
    return value


def need_user(user):
    if not user:
        raise ApiError(401, "로그인이 필요합니다.")
    return user


def limit(window, message, *rules):
    """rules의 (키, 최대 횟수)를 모두 확인하고 이번 시도를 기록한다. 하나라도 넘으면 막는다.

    확인하기 전에 기록하므로 동시에 여러 번 보내도 우회할 수 없다.
    """
    now = time.monotonic()
    with LIMITS_LOCK:
        for key in list(LIMITS):
            LIMITS[key] = [t for t in LIMITS[key] if t[1] > now]
            if not LIMITS[key]:
                del LIMITS[key]
        for key, most in rules:
            times = LIMITS.get(key, [])
            if len(times) >= most:
                wait = times[0][1] - now
                left = f"{math.ceil(wait / 60)}분" if wait > 60 else f"{math.ceil(wait)}초"
                raise ApiError(429, f"{message} {left} 뒤에 다시 시도해 주세요.")
        for key, _ in rules:
            LIMITS.setdefault(key, []).append((now, now + window))
    return now


def forgive(stamp, *keys):
    """성공한 시도는 횟수에서 뺀다."""
    with LIMITS_LOCK:
        for key in keys:
            LIMITS[key] = [t for t in LIMITS.get(key, []) if t[0] != stamp]


def reset_limit(key):
    with LIMITS_LOCK:
        LIMITS.pop(key, None)


def send_mail(to, subject, body):
    """메일을 보낸다. SMTP 설정이 없으면(개발 중) 보내지 않고 서버 창에 표시한다."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"\n[메일 미발송 - SMTP 설정 없음] {to}\n  제목: {subject}\n  " + body.replace("\n", "\n  "), flush=True)
        return "not_configured"
    msg = EmailMessage()
    msg["Subject"] = f"[방범앱] {subject}"
    msg["From"], msg["To"] = os.environ.get("SMTP_USER", ""), to
    msg.set_content(body)

    def send():
        try:
            with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=15) as smtp:
                smtp.starttls()
                smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                smtp.send_message(msg)
        except (OSError, KeyError, ValueError, smtplib.SMTPException) as err:
            print(f"[메일 발송 실패] {subject}: {err!r}", flush=True)
    threading.Thread(target=send, daemon=True).start()
    return "queued"
