import os
import threading
from urllib.request import getproxies
import time
from queue import Empty, Queue
from typing import Dict, Optional

import requests


MAX_RETRY_WAIT_SECONDS = 120.0


def _new_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    # Honor the existing OS network route (not browser credentials).
    explicit = os.getenv("PAPER_RADAR_HTTP_PROXY")
    configured = {"http": explicit, "https": explicit} if explicit else getproxies()
    session.proxies.update({k: v for k, v in configured.items() if k in {"http", "https"} and v})
    return session


def _stream_pdf(session, url, headers, deadline):
    """Resume a dropped response only if the byte range matches exactly."""
    data = bytearray()
    size = None
    validator = None
    for attempt in range(4):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise requests.Timeout("PDF download deadline")
        extra = {"Accept-Encoding": "identity"}
        if data:
            extra["Range"] = f"bytes={len(data)}-"
            if validator:
                extra["If-Range"] = validator
        with session.get(url, headers={**headers, **extra}, stream=True,
                         timeout=(min(10, remaining), min(18, remaining))) as response:
            response.raise_for_status()
            tag = response.headers.get("ETag") or response.headers.get("Last-Modified")
            if response.status_code == 200:
                data.clear()
                size = int(response.headers.get("Content-Length", 0)) or None
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    size = None
                validator = tag
            elif (response.status_code != 206 or not size or not data
                  or response.headers.get("Content-Range") != f"bytes {len(data)}-{size-1}/{size}"
                  or (validator and tag and tag != validator)):
                raise ValueError("Unverified PDF range")
            try:
                for block in response.iter_content(65536):
                    data.extend(block)
                    if time.monotonic() >= deadline or len(data) > 150*1024*1024:
                        raise ValueError("Exceeded PDF retrieval limits")
            except requests.RequestException:
                if not size or not data or not data.startswith(b"%PDF"):
                    raise
            if not size or len(data) == size:
                return bytes(data)
            if len(data) > size or not data.startswith(b"%PDF"):
                break
    raise requests.RequestException("Incomplete PDF")


def _get_bytes_attempt(
    session: requests.Session,
    url: str,
    headers: Dict[str, str],
    timeout: float,
) -> bytes:
    """Fetch one response within a wall-clock deadline.

    Socket connect and DNS calls are not reliably interruptible by Python
    signals on every platform or from a worker thread.  Run the attempt in a
    daemon worker and return control to the pipeline once its total budget is
    exhausted.  The attempt owns and closes its response; the caller closes
    the session before a retry can begin.
    """

    budget = max(1.0, float(timeout))
    outcome: Queue[tuple[str, object]] = Queue(maxsize=1)

    def _run() -> None:
        response = None
        try:
            deadline = time.monotonic() + budget
            if headers.get("Accept") == "application/pdf":
                outcome.put(("value", _stream_pdf(session, url, headers, deadline)))
                return
            response = session.get(
                url,
                headers=headers,
                timeout=(budget, budget),
                allow_redirects=True,
                stream=True,
            )
            response.raise_for_status()
            chunks = []
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if time.monotonic() >= deadline:
                    raise requests.Timeout(f"request exceeded {budget}s total timeout")
                if chunk:
                    chunks.append(chunk)
            if time.monotonic() >= deadline:
                raise requests.Timeout(f"request exceeded {budget}s total timeout")
            outcome.put(("value", b"".join(chunks)))
        except Exception as exc:
            outcome.put(("error", exc))
        finally:
            if response is not None:
                response.close()

    worker = threading.Thread(target=_run, name="paper-radar-http-attempt", daemon=True)
    worker.start()
    try:
        kind, value = outcome.get(timeout=budget)
    except Empty as exc:
        raise requests.Timeout(f"request exceeded {budget}s total timeout") from exc
    if kind == "error":
        if isinstance(value, BaseException):
            raise value
        raise requests.RequestException("HTTP attempt failed without an exception")
    if isinstance(value, bytes):
        return value
    raise requests.RequestException("HTTP attempt returned a non-bytes payload")


def _probe_url_attempt(
    session: requests.Session,
    url: str,
    headers: Dict[str, str],
    timeout: float,
) -> int:
    """Probe one URL within a hard wall-clock deadline.

    ``requests`` socket timeouts do not always return control when a proxy
    stalls below Python's TLS layer.  Source probes run before discovery, so a
    stalled probe must not hold an entire weekly issue open indefinitely.
    """

    budget = max(1.0, float(timeout))
    outcome: Queue[tuple[str, object]] = Queue(maxsize=1)

    def _run() -> None:
        response = None
        try:
            response = session.get(url, headers=headers, timeout=(budget, budget), allow_redirects=True)
            response.raise_for_status()
            outcome.put(("value", response.status_code))
        except Exception as exc:
            outcome.put(("error", exc))
        finally:
            if response is not None:
                response.close()

    worker = threading.Thread(target=_run, name="paper-radar-http-probe", daemon=True)
    worker.start()
    try:
        kind, value = outcome.get(timeout=budget)
    except Empty as exc:
        raise requests.Timeout(f"probe exceeded {budget}s total timeout") from exc
    if kind == "error":
        if isinstance(value, BaseException):
            raise value
        raise requests.RequestException("HTTP probe failed without an exception")
    if isinstance(value, int):
        return value
    raise requests.RequestException("HTTP probe returned a non-status value")


def get_bytes(url: str, headers: Dict[str, str], timeout: int = 15, retries: int = 3) -> bytes:
    last_exc = None
    for attempt in range(retries):
        session = _new_session()
        try:
            return _get_bytes_attempt(session, url, headers, timeout)
        except Exception as exc:
            last_exc = exc
        finally:
            session.close()
        if attempt < retries - 1:
            retry_delay = _retry_delay_seconds(last_exc, attempt)
            # A very long Retry-After means the source has exhausted a quota
            # for this run. Respect it by not retrying early, but do not put
            # the whole weekly workflow to sleep for hours.
            if retry_delay is None:
                break
            time.sleep(retry_delay)
    raise last_exc


def probe_url(url: str, headers: Dict[str, str], timeout: int = 8) -> int:
    session = _new_session()
    try:
        return _probe_url_attempt(session, url, headers, timeout)
    finally:
        session.close()


def _retry_delay_seconds(exc: Exception, attempt: int) -> Optional[float]:
    base_delay = float(2 ** attempt)
    if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code == 429:
        retry_after = exc.response.headers.get("Retry-After")
        try:
            retry_after_seconds = float(retry_after) if retry_after else 0.0
        except ValueError:
            retry_after_seconds = 0.0
        if retry_after_seconds > MAX_RETRY_WAIT_SECONDS:
            return None
        return max(base_delay, retry_after_seconds, 8.0 * (attempt + 1))
    return base_delay
