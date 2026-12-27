"""
url_manager.py
==============
จัดการ QUIKSTRIKE_URL แบบ self-healing — ไม่ต้องแก้ URL ด้วยมือทุกครั้งที่ qsid หมดอายุ

Retry ladder (เรียงตามลำดับที่ get_url() ลอง):
1. URL ที่เคยเซฟไว้ใน Supabase (public.app_config) — ถ้า validate() ผ่าน ใช้เลย
2. QUIKSTRIKE_URL จาก env/Secret — ถ้า validate() ผ่าน ใช้แล้วเซฟทับของเก่า
3. discover() — เปิด QuikStrike ตั้งแต่ entry point ที่ไม่ต้องมี qsid ล่วงหน้า
   (bootstrap URL ที่มี userId/jobRole/company/companyType ฝังไว้ ทำให้ระบบ
   ออก session ใหม่ให้เองอัตโนมัติ) แล้ว sniff network request หา qsid/insid จริง
   จากนั้นประกอบเป็น URL แบบเดิมที่ scraper.py ใช้ได้ปกติ, เซฟไว้ใช้ต่อ
4. ถ้า discover() ก็ล้มเหลว -> raise ให้ main.py ไปแจ้ง Telegram/admin ต่อ

หมายเหตุ: เซฟ state ไว้ใน Supabase (ไม่ใช่ไฟล์ local) เพราะ GitHub Actions runner
เป็นเครื่องใหม่ทุกครั้งที่รัน ไฟล์ local จะหายหมดหลังจบ job
"""

import os
import re
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
import time
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .scraper import _launch_browser
from .supabase_client import get_client

CONFIG_KEY = "quikstrike_url"

# entry point ที่ "bootstrap" session ใหม่ได้เองโดยไม่ต้องมี qsid ที่ยังไม่หมดอายุอยู่ก่อน
# (userId/jobRole/company/companyType เป็นพารามิเตอร์สาธารณะที่ CME ใช้ระบุ user ประเภท trial/demo
# ไม่ใช่ credential ลับอะไร แต่ก็ไม่ควร hardcode ผิดที่ผิดทาง — ย้ายมาเป็นค่า default ที่ override ได้)
DISCOVER_ENTRY_URL_TEMPLATE = (
    "https://cmegroup-tools.quikstrike.net/User/QuikStrikeTools.aspx?"
    "viewitemid=IntegratedV2VExpectedRange"
    "&pid={pid}"
    "&userId={user_id}"
    "&jobRole={job_role}"
    "&company={company}"
    "&companyType={company_type}"
)

# URL แบบเต็มที่ scraper.py ใช้งานได้จริง (รูปแบบเดียวกับที่เคยตั้งเองใน .env.example)
FINAL_URL_TEMPLATE = (
    "https://cmegroup-tools.quikstrike.net/User/QuikStrikeView.aspx?"
    "pid=40&pf=6&viewitemid=IntegratedV2VExpectedRange&insid={insid}&qsid={qsid}"
)

REFERER = "https://www.cmegroup.com/tools-information/quikstrike/vol2vol-expected-range.html"
SESSION_STATE_PATH = os.environ.get("QUIKSTRIKE_SESSION_STATE", "/tmp/quikstrike_storage_state.json")
LOCAL_URL_CACHE_PATH = ".runtime/quikstrike_url.json"
DEFAULT_VALIDATE_TIMEOUT_SECONDS = 12


def _redact_quikstrike_url(value: str) -> str:
    """Redact session identifiers before a QuikStrike URL reaches Actions logs."""
    try:
        parsed = urlsplit(str(value))
        query = [
            (key, "REDACTED" if key.lower() in {"qsid", "insid"} else item)
            for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        ]
        return urlunsplit((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urlencode(query),
            parsed.fragment,
        ))
    except ValueError:
        return "<unparseable QuikStrike URL>"


class UrlManagerError(Exception):
    pass


class UrlManager:
    def __init__(self):
        self._client = None
        try:
            self._client = get_client()  # public schema — app_config อยู่ตรงนี้
        except Exception as exc:
            # A missing app_config table or a project-identity mismatch must
            # not prevent use of the encrypted Actions-cache fallback.
            print(
                f"⚠️  QuikStrike URL manager: Supabase config store unavailable "
                f"({type(exc).__name__})",
                flush=True,
            )

    def _local_cache_path(self) -> Path:
        configured = os.environ.get(
            "QUIKSTRIKE_LOCAL_URL_CACHE_PATH",
            LOCAL_URL_CACHE_PATH,
        )
        return Path(configured).expanduser()

    @staticmethod
    def _is_valid_cached_url(value: str) -> bool:
        """Accept only a QuikStrike OI view URL from CME's official host."""
        try:
            parsed = urlsplit(str(value).strip())
            query = parse_qs(parsed.query)
        except ValueError:
            return False
        qsid = (query.get("qsid") or [""])[0]
        insid = (query.get("insid") or [""])[0]
        return bool(
            parsed.scheme == "https"
            and parsed.hostname == "cmegroup-tools.quikstrike.net"
            and parsed.path == "/User/QuikStrikeView.aspx"
            and re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                qsid,
            ) is not None
            and insid.isdigit()
            and (query.get("viewitemid") or [""])[0] == "IntegratedV2VExpectedRange"
        )

    def get_local_saved_url(self) -> str | None:
        path = self._local_cache_path()
        try:
            value = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            return None
        return value if value and self._is_valid_cached_url(value) else None

    def save_local_url(self, url: str) -> bool:
        if not self._is_valid_cached_url(url):
            print("⚠️  QuikStrike local cache rejected a non-CME or malformed URL", flush=True)
            return False
        path = self._local_cache_path()
        temporary = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(str(url).strip() + "\n", encoding="utf-8")
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return True
        except OSError as exc:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            print(
                f"⚠️  บันทึก QuikStrike URL ลง local runtime cache ไม่สำเร็จ: "
                f"{type(exc).__name__}",
                flush=True,
            )
            return False

    # ---------- Supabase persistence ----------

    def get_saved_url(self) -> str | None:
        if self._client is None:
            return None
        try:
            result = (
                self._client.table("app_config")
                .select("value")
                .eq("key", CONFIG_KEY)
                .execute()
            )
            if result.data:
                return result.data[0]["value"]
        except Exception as e:
            print(f"⚠️  อ่าน {CONFIG_KEY} จาก Supabase ไม่สำเร็จ: {e}")
        return None

    def save_url(self, url: str) -> None:
        # Save locally first so the next Actions runner can recover even when
        # app_config is absent. The workflow encrypts this file before caching.
        local_saved = self.save_local_url(url)
        if self._client is None:
            if local_saved:
                print("✅ บันทึก QuikStrike URL ลง local runtime cache แล้ว", flush=True)
            return
        try:
            self._client.table("app_config").upsert(
                {"key": CONFIG_KEY, "value": url}
            ).execute()
            print(f"✅ บันทึก QuikStrike URL ใหม่ลง Supabase (app_config) แล้ว")
        except Exception as e:
            print(f"⚠️  บันทึก {CONFIG_KEY} ไม่สำเร็จ: {type(e).__name__}")
            if local_saved:
                print("✅ ใช้ local runtime cache เป็น fallback สำหรับรอบถัดไป", flush=True)

    # ---------- validate ----------

    def validate(self, url: str) -> bool:
        """ตรวจแบบเร็วเท่านั้น; validation ห้ามกลายเป็นคอขวดของ live scrape."""
        started = time.monotonic()
        try:
            configured_timeout = int(
                os.environ.get(
                    "QUIKSTRIKE_URL_VALIDATE_TIMEOUT_SECONDS",
                    DEFAULT_VALIDATE_TIMEOUT_SECONDS,
                )
            )
        except (TypeError, ValueError):
            configured_timeout = DEFAULT_VALIDATE_TIMEOUT_SECONDS
        timeout_seconds = max(5, min(15, configured_timeout))
        try:
            with sync_playwright() as p:
                browser = _launch_browser(p)
                context_options = {
                    "viewport": {"width": 1600, "height": 1000},
                    "extra_http_headers": {"Referer": REFERER},
                }
                if Path(SESSION_STATE_PATH).exists():
                    context_options["storage_state"] = SESSION_STATE_PATH
                context = browser.new_context(**context_options)
                page = context.new_page()
                try:
                    response = page.goto(
                        url,
                        wait_until="commit",
                        timeout=timeout_seconds * 1000,
                    )
                except PlaywrightTimeoutError as exc:
                    print(
                        f"⚠️  validate() navigation timeout after {timeout_seconds}s ({type(exc).__name__})",
                        flush=True,
                    )
                    browser.close()
                    return False

                if response is not None and response.status >= 400:
                    print(f"⚠️  validate() QuikStrike HTTP status={response.status}", flush=True)
                    browser.close()
                    return False

                # QuikStrike can return a branded ErrorPage.aspx while
                # the HTTP request itself is still 200. Detect this immediately
                # instead of waiting for chart rendering.
                page_url = page.url or ""
                page_title = (page.title() or "").strip().lower()
                page_text_now = (
                    page.evaluate(
                        "() => document.body ? document.body.innerText : ''"
                    ) or ""
                ).lower()
                objectstore_error = (
                    "errorpage.aspx" in page_url.lower()
                    or "quikstrike error" in page_title
                    or ("objectstore" in page_text_now and "not found" in page_text_now)
                    or "stored object" in page_text_now
                )
                if objectstore_error:
                    print(
                        f"⚠️  validate() QuikStrike ObjectStore/session invalid: "
                        f"title={page.title()!r} url={_redact_quikstrike_url(page_url)!r}",
                        flush=True,
                    )
                    browser.close()
                    return False

                try:
                    page.wait_for_function(
                        """() => document.querySelectorAll('map area[fields]').length > 0 ||
                        (typeof Highcharts !== 'undefined' && Highcharts.charts && Highcharts.charts.some(c => c)) ||
                        !!document.querySelector('img.chart') ||
                        !!document.querySelector('[dataobjectid]')""",
                        timeout=min(8_000, timeout_seconds * 1000),
                    )
                except Exception:
                    pass

                has_chart = page.evaluate(
                    "() => typeof Highcharts !== 'undefined' "
                    "&& Highcharts.charts && Highcharts.charts.some(c => c)"
                )
                has_image_map = page.locator("map area[fields]").count() > 0
                has_chart_image = page.locator("img.chart").count() > 0
                has_data_object = page.locator("[dataobjectid]").count() > 0
                page_text = (page.evaluate("() => document.body.innerText") or "").lower()
                has_error_text = any(
                    kw in page_text
                    for kw in (
                        "session expired",
                        "session has expired",
                        "not found",
                        "an error occurred",
                    )
                )
                usable = has_image_map or has_chart or (has_chart_image and has_data_object)
                browser.close()
                return usable and not has_error_text
        except Exception as e:
            print(f"⚠️  validate() เปิด URL ไม่สำเร็จ: {type(e).__name__}", flush=True)
            return False
        finally:
            print(
                f"    [url] validation elapsed={time.monotonic() - started:.1f}s",
                flush=True,
            )

    # ---------- discover ----------

    def _try_extract_from_html(self, page) -> tuple[str | None, str | None]:
        """เช็คก่อนสุด: qsid/insid อาจฝังอยู่ใน HTML/JS ของหน้าตรงๆ (เร็วและชัวร์กว่า sniff
        network event ซึ่งมีปัญหาเรื่อง timing — อาจ capture ไม่ทันถ้า request ยิงเร็วเกินไป)"""
        try:
            html = page.content()
        except Exception:
            return None, None

        qsid = None
        insid = None

        # qsid มักเป็นรูปแบบ GUID (8-4-4-4-12 hex)
        m = re.search(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            html, re.I,
        )
        if m:
            qsid = m.group(0)

        m = re.search(r"\binsid['\"=: ]+(\d+)", html, re.I)
        if m:
            insid = m.group(1)

        return qsid, insid

    def _try_extract_from_window(self, page) -> tuple[str | None, str | None]:
        """เช็คลำดับ 2: ตัวแปรใน window object ที่ชื่อคล้าย qs/session/ins/quik/view"""
        try:
            keys = page.evaluate("""
                () => Object.keys(window).filter(k => /qs|session|ins|quik|view/i.test(k))
            """)
        except Exception:
            return None, None

        qsid = None
        insid = None
        for k in keys or []:
            try:
                value = page.evaluate(f"() => window['{k}']")
            except Exception:
                continue
            if not isinstance(value, str):
                continue
            if not qsid and re.match(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", value, re.I):
                qsid = value
            if not insid and re.match(r"^\d+$", value):
                insid = value

        return qsid, insid

    def _try_extract_from_network(
        self, page, context, entry_url: str, wait_ms: int
    ) -> tuple[str | None, str | None]:
        """fallback สุดท้าย: sniff network request หา qsid/insid จาก AjaxPages call
        (วิธีนี้ใช้ตอนที่ qsid/insid ถูกสร้างฝั่ง server แล้วส่งผ่าน request เท่านั้น
        ไม่เคยโผล่ใน HTML/window เลย — จากที่คุณเทสมา นี่คือ pattern ที่พบบ่อยสุดของ QuikStrike)"""
        urls: list[str] = []

        def capture(req):
            url = req.url
            if "QuikStrike" in url or "qsid" in url or "insid" in url or "AjaxPages" in url:
                urls.append(url)

        page.on("request", capture)
        try:
            # Bootstrap can keep DOMContentLoaded open while already emitting
            # the qsid/insid request. "commit" is sufficient for network sniffing.
            page.goto(entry_url, wait_until="commit", timeout=30_000)
        except PlaywrightTimeoutError as exc:
            print(f"⚠️  [discover/network] bootstrap navigation timeout; continue sniffing ({type(exc).__name__})")
        page.wait_for_timeout(wait_ms)

        qsid = None
        insid = None
        for u in urls:
            m = re.search(r"qsid=([^&]+)", u)
            if m:
                qsid = m.group(1)
            m = re.search(r"insid=([^&]+)", u)
            if m:
                insid = m.group(1)

        if not qsid or not insid:
            print(
                f"⚠️  [discover/network] หา session identifiers ไม่ครบ "
                f"(qsid={'present' if qsid else 'missing'}, "
                f"insid={'present' if insid else 'missing'}); "
                f"captured_requests={len(urls)}"
            )

        return qsid, insid

    def discover(
        self,
        pid: str = "25",
        user_id: str = "UR000777286",
        job_role: str = "Trading/Investing",
        company: str = "IVR",
        company_type: str = "University/Education",
        wait_ms: int = 20000,
    ) -> str | None:
        """เปิด QuikStrike จาก entry point ที่ bootstrap session ใหม่ได้เอง
        ลองหา qsid/insid ตามลำดับ: HTML regex -> window vars -> network sniffing"""
        entry_url = DISCOVER_ENTRY_URL_TEMPLATE.format(
            pid=pid, user_id=user_id, job_role=job_role,
            company=company, company_type=company_type,
        )

        qsid = None
        insid = None

        try:
            with sync_playwright() as p:
                browser = _launch_browser(p)
                context = browser.new_context(extra_http_headers={"Referer": REFERER})
                page = context.new_page()

                print("    [discover] เปิด QuikStrike bootstrap entry point...")
                try:
                    # Do not wait for DOMContentLoaded on this application page.
                    # The session identifiers are emitted by HTML/window/network
                    # independently of the document lifecycle.
                    page.goto(entry_url, wait_until="commit", timeout=30_000)
                except PlaywrightTimeoutError as exc:
                    print(
                        f"⚠️  [discover] bootstrap navigation timeout; "
                        f"continue probing ({type(exc).__name__})",
                        flush=True,
                    )
                page.wait_for_timeout(5000)

                # ลำดับ 1: HTML regex (เร็วสุด ไม่มีปัญหาเรื่อง timing)
                qsid, insid = self._try_extract_from_html(page)
                if qsid and insid:
                    print("    [discover] เจอ session identifiers จาก HTML โดยตรง")

                # ลำดับ 2: window object
                if not (qsid and insid):
                    w_qsid, w_insid = self._try_extract_from_window(page)
                    qsid = qsid or w_qsid
                    insid = insid or w_insid
                    if qsid and insid:
                        print("    [discover] เจอ session identifiers จาก window object")

                # ลำดับ 3: network sniffing (ต้อง reload ใหม่เพื่อจับ request ตั้งแต่ต้น)
                if not (qsid and insid):
                    print("    [discover] ไม่เจอใน HTML/window — reload แล้ว sniff network request แทน")
                    n_qsid, n_insid = self._try_extract_from_network(page, context, entry_url, wait_ms)
                    qsid = qsid or n_qsid
                    insid = insid or n_insid

                try:
                    context.storage_state(path=SESSION_STATE_PATH)
                    print(f"    [discover] บันทึก QuikStrike session state: {SESSION_STATE_PATH}")
                except Exception as e:
                    print(f"⚠️  [discover] บันทึก session state ไม่สำเร็จ: {e}")
                browser.close()
        except Exception as e:
            print(f"⚠️  [discover] เปิดหน้าไม่สำเร็จ: {type(e).__name__}")
            return None

        if not qsid or not insid:
            print("⚠️  [discover] หา session identifiers ไม่ครบทั้ง 3 วิธี")
            return None

        new_url = FINAL_URL_TEMPLATE.format(insid=insid, qsid=qsid)
        print(
            "✅ [discover] สร้าง QuikStrike session URL ใหม่แล้ว "
            f"({_redact_quikstrike_url(new_url)})",
            flush=True,
        )
        return new_url

    # ---------- orchestrator (retry ladder) ----------

    def get_url(self) -> str:
        started = time.monotonic()
        env_url = os.environ.get("QUIKSTRIKE_URL", "").strip()
        prefer_direct = os.environ.get("QUIKSTRIKE_PREFER_ENV_URL", "1").strip().lower() in {
            "1", "true", "yes", "on"
        }
        validate_env = os.environ.get("QUIKSTRIKE_VALIDATE_ENV_URL", "0").strip().lower() in {
            "1", "true", "yes", "on"
        }

        # Explicit env URLs can become invalid server-side during the same day
        # (for example a QuikStrike ObjectStore/instance is removed). Never trust
        # the secret blindly: perform one bounded probe and self-heal immediately.
        if env_url and prefer_direct:
            print("    [url] probing explicit QUIKSTRIKE_URL for live QuikStrike session...", flush=True)
            if self.validate(env_url):
                print("✅ ใช้ QUIKSTRIKE_URL จาก env/Secret (live probe ผ่าน)", flush=True)
                self.save_url(env_url)
                return env_url
            print("⚠️  QUIKSTRIKE_URL ใช้งานไม่ได้/หมดอายุ — จะไม่ scrape ต่อด้วย URL เดิม", flush=True)

        saved = self.get_saved_url()
        if saved and (not env_url or saved != env_url) and self.validate(saved):
            print("✅ ใช้ URL ที่เคยบันทึกไว้ใน Supabase (ยังใช้งานได้)", flush=True)
            self.save_local_url(saved)
            return saved

        local_saved = self.get_local_saved_url()
        if local_saved and (not env_url or local_saved != env_url) and self.validate(local_saved):
            print("✅ ใช้ QuikStrike URL จาก encrypted Actions runtime cache", flush=True)
            return local_saved

        if env_url and not prefer_direct and validate_env and self.validate(env_url):
            print("✅ ใช้ URL จาก env/Secret (validation ผ่าน)", flush=True)
            self.save_url(env_url)
            return env_url

        print("⚠️  URL เดิมใช้ไม่ได้แล้ว กำลัง discover QuikStrike session ใหม่...", flush=True)
        new_url = self.discover()
        if new_url:
            if self.validate(new_url):
                self.save_url(new_url)
                return new_url
            # Do not immediately validate again or enter another retry ladder.
            # The newly discovered URL is the only fallback generated in this run.
        raise UrlManagerError(
            "หา QuikStrike URL ที่ใช้งานได้ไม่สำเร็จเลย "
            "(env/saved/discover ล้มเหลวหรือ validation ไม่ผ่าน)"
        )
        
