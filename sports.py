"""Stage 3: event status (Upcoming / Live / Finished / Unknown) and final scores
from free, keyless sources:
 1) ESPN public scoreboard JSON: free, no key, unofficial, no published limit -> cached 10 min, called gently.
 2) TheSportsDB with its free public key 123: 30 requests/minute, limited results -> fallback only.
Nothing here needs an account, a card or a trial."""
import concurrent.futures, json, logging, re, time, unicodedata, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from playwright_stealth import Stealth

LEAGUES = {
    "football": ["soccer/all", "soccer/eng.1", "soccer/eng.2", "soccer/esp.1", "soccer/ger.1", "soccer/ita.1", "soccer/fra.1",
                 "soccer/ned.1", "soccer/por.1", "soccer/tur.1", "soccer/sco.1", "soccer/bel.1", "soccer/uefa.champions",
                 "soccer/uefa.europa", "soccer/uefa.europa.conf", "soccer/fifa.world", "soccer/usa.1"],
    "basketball": ["basketball/nba", "basketball/wnba", "basketball/mens-college-basketball"],
    "hockey": ["hockey/nhl"],
    "american_football": ["football/nfl"],
    "baseball": ["baseball/mlb"],
}
REG_PERIODS = {"soccer": 2, "hockey": 3, "basketball": 4, "football": 4, "baseball": 9}
UA = {"User-Agent": "personal-tips-monitor/1.0 (non-commercial)"}
_cache = {}

def get_json(url, ttl=600):
    now = time.time()
    hit = _cache.get(url)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
            data = json.load(r)
    except Exception:
        data = None
    _cache[url] = (now, data)
    time.sleep(0.4)
    return data

TR = dict(zip("\u0430\u0431\u0432\u0433\u0434\u0435\u0451\u0436\u0437\u0438\u0439\u043a\u043b\u043c\u043d\u043e\u043f\u0440\u0441\u0442\u0443\u0444\u0445\u0446\u0447\u0448\u0449\u044a\u044b\u044c\u044d\u044e\u044f\u0456\u0457\u0454\u0491",
              ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya", "i", "i", "e", "g"]))
STOP = {"fc", "cf", "sc", "ac", "afc", "cd", "sv", "fk", "ud", "club", "the", "calcio", "\u0444\u043a"}

def norm(name, aliases=None):
    n = (name or "").strip()
    if aliases:
        n = aliases.get(n.lower(), n)
    n = re.sub(r"[/–—−-]", " ", n)
    n = "".join(TR.get(c, c) for c in n.lower())
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode()
    words = [w for w in re.split(r"[^a-z0-9]+", n) if w and w not in STOP]
    return " ".join(words)

def sim(a, b, aliases=None):
    x, y = norm(a, aliases), norm(b, aliases)
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    if (len(x) >= 4 and x in y) or (len(y) >= 4 and y in x):
        return 0.9
    return SequenceMatcher(None, x, y).ratio()

def match_one(h, a, eh, ea, aliases=None):
    """Only one tip team is known: match it to either side of the event (stricter threshold applies in lookup)."""
    known, is_home = (h, True) if h else (a, False)
    sh, sa = sim(known, eh, aliases), sim(known, ea, aliases)
    s = max(sh, sa)
    swapped = (sa > sh) if is_home else (sh > sa)
    return s, swapped

def match_pair(h, a, eh, ea, aliases=None):
    if not (h and a):
        return match_one(h, a, eh, ea, aliases)
    return _match_pair_both(h, a, eh, ea, aliases)

def _match_pair_both(h, a, eh, ea, aliases=None):
    s1 = min(sim(h, eh, aliases), sim(a, ea, aliases))
    s2 = min(sim(h, ea, aliases), sim(a, eh, aliases))
    return (s2, True) if s2 > s1 else (s1, False)

def _ts(s):
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())
    except Exception:
        return None

def espn_events(path, day):
    data = get_json(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day:%Y%m%d}")
    out = []
    for ev in (data or {}).get("events", []):
        try:
            comp = ev["competitions"][0]
            side = {c["homeAway"]: c for c in comp["competitors"]}
            st = ev["status"]["type"]
            home, away = side["home"]["team"]["displayName"], side["away"]["team"]["displayName"]
        except (KeyError, IndexError, TypeError):
            continue
        name = st.get("name", "")
        state = {"pre": "Upcoming", "in": "Live", "post": "Finished"}.get(st.get("state"), "Unknown")
        postponed = "POSTPONED" in name or "DELAYED" in name
        cancelled = any(k in name for k in ("CANCELED", "CANCELLED", "ABANDONED", "FORFEIT"))
        reg = REG_PERIODS.get(path.split("/")[0], 99)
        period = ev["status"].get("period") or 0
        detail = st.get("shortDetail") or st.get("detail") or name
        extra = period > reg or bool(re.search(r"AET|PEN|OVERTIME|SHOOTOUT", name)) or bool(re.search(r"\b(AET|OT|SO|Pens?)\b", detail or ""))
        def sc(c):
            try:
                return int(float(c.get("score")))
            except (TypeError, ValueError):
                return None
        out.append({"home": home, "away": away, "start": _ts(ev.get("date", "")),
                    "status": "Unknown" if postponed else ("Finished" if cancelled else state),
                    "postponed": postponed, "void": cancelled, "extra_time": extra,
                    "home_score": sc(side["home"]), "away_score": sc(side["away"]),
                    "detail": detail, "source": f"ESPN {path}"})
    return out

TSDB_DONE = {"match finished", "ft", "aet", "pen", "aot", "ap", "aw", "finished"}

def tsdb_events(home, away):
    q = urllib.parse.quote(f"{home}_vs_{away}".replace(" ", "_"))
    data = get_json(f"https://www.thesportsdb.com/api/v1/json/123/searchevents.php?e={q}")
    out = []
    for e in (data or {}).get("event") or []:
        raw = (e.get("strStatus") or "").strip()
        s = "postponed" if (e.get("strPostponed") or "").lower() == "yes" else raw.lower()
        start = _ts(e.get("strTimestamp") or "") or _ts((e.get("dateEvent") or "") + "T" + (e.get("strTime") or "00:00:00"))
        if s in TSDB_DONE:
            status = "Finished"
        elif s in ("postponed", "pst"):
            status = "Unknown"
        elif s in ("canc", "cancelled", "abd", "abandoned"):
            status = "Finished"
        elif s in ("ns", "not started", "", "tbd"):
            status = "Upcoming" if not start or start > time.time() else "Unknown"
        else:
            status = "Live"
        def sc(v):
            try:
                return int(v)
            except (TypeError, ValueError):
                return None
        out.append({"home": e.get("strHomeTeam"), "away": e.get("strAwayTeam"), "start": start, "status": status,
                    "postponed": s in ("postponed", "pst"), "void": s in ("canc", "cancelled", "abd", "abandoned"),
                    "extra_time": s in ("aet", "pen", "aot", "ap"), "home_score": sc(e.get("intHomeScore")),
                    "away_score": sc(e.get("intAwayScore")), "detail": raw or "no status", "source": "TheSportsDB (free key)"})
    return out


# ---- 3) SofaScore search via Playwright Chromium ----
SOFA = {"football": "football", "basketball": "basketball", "handball": "handball", "hockey": "ice-hockey",
        "tennis": "tennis", "esports": "esports", "american_football": "american-football", "baseball": "baseball"}
SOFA_SPORT = {slug: sport for sport, slug in SOFA.items()}
_SOFA_SPORT_ALIASES = {"counter-strike": "esports", "counterstrike": "esports", "cs2": "esports"}


def _sofa_sport_slug(sport):
    if not sport:
        return None
    key = re.sub(r"[\s_]+", "-", str(sport).strip().casefold())
    key = _SOFA_SPORT_ALIASES.get(key, key)
    return SOFA.get(key, SOFA.get(key.replace("-", "_"), key))


def _sofa_sport_name(sport):
    slug = _sofa_sport_slug(sport)
    return SOFA_SPORT.get(slug, slug) if slug else None


WOMEN_TAGS = re.compile(r"\b(?:women(?: s)?|woman|ladies|w|female|femenino|femenil|feminino|feminin)\b")
_SQUAD_TAG = r"u\s?\d{2}|ii|iii|b|reserves?|youth|academy"
_SQUAD_SUFFIX = re.compile(rf"\s+({_SQUAD_TAG})$")
_SQUAD_MARKERS = re.compile(rf"\b(?:{_SQUAD_TAG})\b")
SOFA_PAGE_TIMEOUT_MS = 10_000
SOFA_SEARCH_SECONDS = 60
SOFA_START_TIMEOUT_MS = 20_000
SOFA_VERIFICATION_TIMEOUT_MS = 45_000
_SOFA_CACHE_TTL = {"Upcoming": 300, "Live": 60, "Finished": 3600}
_sofa_cache = {}
SOFA_HOME = "https://www.sofascore.com/"
SOFA_FOCUSED_INPUT = 'input:focus:is(:not([type]), [type="search"], [type="text"]):not([readonly]):not([disabled]):visible'
SOFA_MATCH_LINK = re.compile(r"/(?P<sport>[-\w]+)/match/(?P<teams>[^/]+)/[^/]+/?$")
SHOW_BROWSER = False
CDP_ENDPOINT = "http://localhost:9222"
_pw = {"page": None}
_pw_ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)

ROOT = Path(__file__).resolve().parent
SOFA_SEARCH_SCREENSHOT = ROOT / "debug_no_searchbar.png"
PROFILE = ROOT / "data" / "browser_profile"
DEFAULT_VISIBLE_PROFILE = "./chrome_profile"
_PROFILE_MARKER = ".sofascore-browser-profile"
class SofaBrowserError(RuntimeError):
    pass


class SofaVerificationRequired(SofaBrowserError):
    pass


def _is_sofa_verification(url):
    parts = urllib.parse.urlsplit(url)
    return parts.hostname in ("www.sofascore.com", "sofascore.com") and parts.path.rstrip("/") == "/captcha.html"


def _wait_for_sofa_verification(page, *, show_browser, deadline):
    if not _is_sofa_verification(page.url):
        return False
    log = logging.getLogger("tips")
    if not show_browser:
        message = "Cloudflare blocked. Set show_browser = true and solve manually in the visible browser."
        log.warning(message)
        raise SofaVerificationRequired(message)

    from playwright.sync_api import TimeoutError as BrowserTimeout

    message = "Manual SofaScore verification did not complete in time."
    timeout = _sofa_wait_ms(deadline, SOFA_VERIFICATION_TIMEOUT_MS)
    log.warning("SofaScore requires manual verification. Complete it in the visible window (up to %g seconds).",
                round(timeout / 1000, 1))

    def verified_destination(url):
        parts = urllib.parse.urlsplit(url)
        return (parts.scheme == "https" and parts.hostname in ("www.sofascore.com", "sofascore.com")
                and not _is_sofa_verification(url))

    try:
        page.wait_for_url(verified_destination, wait_until="domcontentloaded", timeout=timeout)
    except BrowserTimeout as exc:
        if not _sofa_time_left(deadline):
            raise concurrent.futures.TimeoutError from exc
        raise SofaVerificationRequired(message) from exc
    return True


def open_sofa_home(page, deadline):
    from playwright.sync_api import Error

    try:
        response = page.goto(SOFA_HOME, wait_until="domcontentloaded",
                             timeout=_sofa_wait_ms(deadline, SOFA_PAGE_TIMEOUT_MS))
        if response and response.status >= 400 and not _is_sofa_verification(page.url):
            logging.getLogger("tips").warning("SofaScore homepage returned HTTP %s.", response.status)
    except Error as exc:
        logging.getLogger("tips").warning("SofaScore homepage did not open at startup (%s).", type(exc).__name__)


def _sofa_time_left(deadline):
    return max(0.0, deadline - time.monotonic())


def _sofa_wait_ms(deadline, cap_ms):
    remaining = _sofa_time_left(deadline)
    if not remaining:
        raise concurrent.futures.TimeoutError
    return min(cap_ms, max(1, int(remaining * 1000)))


def _visible_profile(profile_path):
    if profile_path is None:
        profile_path = DEFAULT_VISIBLE_PROFILE
    if not isinstance(profile_path, str) or not profile_path.strip():
        raise SofaBrowserError("chrome_profile_path must be a nonempty directory path.")
    try:
        path = (ROOT / Path(profile_path).expanduser()).resolve()
        path.mkdir(parents=True, exist_ok=True)
        marker = path / _PROFILE_MARKER
        if marker.is_file() and not marker.is_symlink():
            return path
        if not any(path.iterdir()):
            marker.touch()
            return path
    except (OSError, RuntimeError) as exc:
        raise SofaBrowserError(f"Cannot prepare chrome_profile_path: {exc}") from exc
    raise SofaBrowserError(
        "Choose an empty directory for chrome_profile_path, or reuse a profile created by this monitor. "
        "Do not use your everyday Chrome profile.")


def launch_context(p, headless=None, *, profile_path=None, deadline=None):
    headless = not SHOW_BROWSER if headless is None else headless
    if not Path(p.chromium.executable_path).is_file():
        raise SofaBrowserError("Chromium не установлен. Выполни: python -m playwright install chromium")
    profile = PROFILE if headless else _visible_profile(profile_path)
    if headless:
        profile.mkdir(parents=True, exist_ok=True)
    timeout = SOFA_START_TIMEOUT_MS if deadline is None else _sofa_wait_ms(deadline, SOFA_START_TIMEOUT_MS)
    
    # Убираем все флаги, которые палит Cloudflare
    args = ["--start-maximized", "--window-position=100,100", "--disable-backgrounding-occluded-windows"]
    
    launch_args = {}
    if not headless:
        launch_args["no_viewport"] = True
        
    return p.chromium.launch_persistent_context(
        str(profile), channel="chrome", headless=headless, locale="en-US", timeout=timeout, 
        ignore_default_args=["--enable-automation"], # Убираем флаг автоматизации, который добавляет Playwright
        args=args, **launch_args
    )

def _ensure_page(deadline=None):
    if _pw["page"] is None or _pw["page"].is_closed():
        if deadline is None:
            deadline = time.monotonic() + (SOFA_START_TIMEOUT_MS + SOFA_PAGE_TIMEOUT_MS) / 1000
        if deadline is not None and not _sofa_time_left(deadline):
            raise concurrent.futures.TimeoutError
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise SofaBrowserError("Playwright не установлен.") from exc
        if _pw.get("playwright"):
            _close_browser_on_worker()
        p = sync_playwright().start()
        cdp_connected = False
        cdp_target_id = None
        try:
            try:
                browser = p.chromium.connect_over_cdp(
                    CDP_ENDPOINT, timeout=_sofa_wait_ms(deadline, SOFA_START_TIMEOUT_MS))
                ctx = browser.contexts[0]
                page = next((tab for tab in ctx.pages
                             if urllib.parse.urlsplit(tab.url).hostname in ("sofascore.com", "www.sofascore.com")), None)
                if page is None:
                    page = ctx.new_page()
                cdp_connected = True
                try:
                    session = ctx.new_cdp_session(page)
                    try:
                        cdp_target_id = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
                    finally:
                        session.detach()
                except Exception:
                    pass
                logging.getLogger("tips").info("УСПЕХ: Подключились к твоему запущенному Chrome!")
            except Exception as e:
                logging.getLogger("tips").warning(f"Не удалось подключиться к Chrome на порту 9222 ({e}). Запускаю встроенный браузер.")
                ctx = launch_context(p, headless=not _pw.get("show_browser", SHOW_BROWSER),
                                     profile_path=_pw.get("profile_path"), deadline=deadline)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()

            _pw.update(page=page, context=ctx, playwright=p, cdp_connected=cdp_connected, cdp_target_id=cdp_target_id)
            Stealth().apply_stealth_sync(page)
            
            page.set_default_timeout(SOFA_PAGE_TIMEOUT_MS)
            page.set_default_navigation_timeout(SOFA_PAGE_TIMEOUT_MS)
            open_sofa_home(page, deadline)
        except Exception:
            if _pw.get("playwright") is p:
                _close_browser_on_worker()
            else:
                p.stop()
            raise
    return _pw["page"]

def warm_up(*, show_browser=SHOW_BROWSER, profile_path=None):
    """Check dependencies and launch Chromium before starting the monitor."""
    deadline = time.monotonic() + (SOFA_START_TIMEOUT_MS + SOFA_PAGE_TIMEOUT_MS) / 1000
    _pw.update(show_browser=show_browser, profile_path=profile_path)
    try:
        _pw_ex.submit(_ensure_page, deadline).result(timeout=_sofa_time_left(deadline))
    except SofaBrowserError:
        raise
    except Exception as exc:
        raise SofaBrowserError(
            "Chromium не запустился. Выполни: python -m playwright install chromium. "
            "На Linux проверь системные зависимости; для видимого окна нужен графический сеанс.") from exc

def _close_browser_on_worker():
    page = _pw.get("page")
    context = _pw.get("context")
    playwright = _pw.get("playwright")
    cdp_connected = _pw.get("cdp_connected", False)
    try:
        if cdp_connected:
            if page is not None and not page.is_closed():
                page.close()
        elif context is not None:
            context.close()
    finally:
        try:
            if playwright is not None:
                playwright.stop()
        finally:
            _pw.update(page=None, context=None, playwright=None, cdp_connected=False,
                       cdp_target_id=None)

def _close_cdp_page(endpoint, target_id, timeout=0.2):
    if not target_id:
        return False
    url = f"{endpoint.rstrip('/')}/json/close/{urllib.parse.quote(target_id, safe='')}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 300
    except OSError:
        return False

def close_browser(timeout=0.25):
    """Close the sync Playwright session on its owning thread, without blocking indefinitely."""
    target_id = _pw.get("cdp_target_id")
    future = _pw_ex.submit(_close_browser_on_worker)
    try:
        future.result(timeout=max(0, timeout))
    except Exception:
        # The Playwright worker may still be waiting for a page when Ctrl+C arrives.
        return _close_cdp_page(CDP_ENDPOINT, target_id)
    return True

def _parse_sofa(data, sport_slug):
    out = []
    for ev in (data or {}).get("events", []):
        try:
            home, away = ev["homeTeam"]["name"], ev["awayTeam"]["name"]
            st = ev.get("status") or {}
            kind = (st.get("type") or "").lower()
        except (KeyError, TypeError):
            continue
        postponed = kind in ("postponed", "delayed")
        cancelled = kind in ("canceled", "cancelled", "abandoned")
        state = {"notstarted": "Upcoming", "inprogress": "Live", "finished": "Finished"}.get(kind, "Unknown")
        hs, as_ = ev.get("homeScore") or {}, ev.get("awayScore") or {}
        def sc(d):
            for key in ("display", "current"):
                try:
                    return int(d[key])
                except (KeyError, TypeError, ValueError):
                    pass
            return None
        extra = any(scores.get(k) is not None for scores in (hs, as_)
                    for k in ("overtime", "extra1", "extra2", "penalties"))
        extra = extra or any(x in (st.get("description") or "").lower() for x in
                             ("extra time", "overtime", "penalties", "shootout"))
        tournament = ev.get("tournament") or {}
        women = any(WOMEN_TAGS.search(norm(t.get("name"))) for t in (tournament, tournament.get("uniqueTournament") or {}))
        out.append({"home": home, "away": away, "start": ev.get("startTimestamp"), "women": women,
                    "event_id": ev.get("id"), "sport": SOFA_SPORT.get(sport_slug),
                    "status": "Finished" if cancelled else ("Unknown" if postponed else state),
                    "postponed": postponed, "void": cancelled, "extra_time": extra,
                    "home_score": sc(hs), "away_score": sc(as_), "detail": st.get("description") or kind,
                    "source": f"SofaScore ({sport_slug})"})
    return out


_SOFA_CLUB_PREFIXES = {"cdt"}
_SOFA_ACRONYM_JOINERS = {"de", "del", "el", "la", "las", "los", "y"}
_SOFA_EXACT_TEAM = 4
_SOFA_NAME_VARIANTS = {"nagariya": "ironi nahariya", "ironi nagariya": "ironi nahariya",
                       "nahariya": "ironi nahariya", "lroninahariya": "ironi nahariya"}


def _sofa_name(value, aliases=None, sport=None):
    value = (value or "").strip()
    value = (aliases or {}).get(value.lower(), value)
    normalized = "abt" if value.casefold() == "авт" else norm(value)
    normalized = _SOFA_NAME_VARIANTS.get(normalized, normalized)
    if _sofa_sport_slug(sport) == "esports" and normalized.endswith(" esports"):
        normalized = normalized[:-len(" esports")]
    return normalized


def _sofa_squad(name):
    name = name.strip()
    match = _SQUAD_SUFFIX.search(name)
    if not match:
        return name, None
    suffix = match[1].replace(" ", "")
    if suffix in ("reserve", "reserves", "b", "ii"):
        suffix = "reserve"
    return name[:match.start()], suffix


def _sofa_team_rank(want, got):
    want, want_squad = _sofa_squad(want)
    got, got_squad = _sofa_squad(got)
    want, got = (_SOFA_NAME_VARIANTS.get(name, name) for name in (want, got))
    left, right = want.split(), got.split()
    if (not left or not right or want_squad != got_squad
            or set(_SQUAD_MARKERS.findall(want)) != set(_SQUAD_MARKERS.findall(got))):
        return 0
    left, right = (words[1:] if len(words) > 1 and words[0] in _SOFA_CLUB_PREFIXES else words
                   for words in (left, right))
    if left == right:
        return _SOFA_EXACT_TEAM
    if len(left) > len(right):
        left, right = right, left
    if len(left) > 1 and left[1:] == right[1:]:
        short, full = sorted((left[0], right[0]), key=len)
        if len(short) < 3 and short.isalpha() and full.startswith(short):
            return 3
    if len(left) == 1 < len(right) and left[0].isalpha():
        token = left[0]
        if len(token) >= 4 and token == right[-1]:
            return 2
        acronym = "".join(word[0] for word in right if word not in _SOFA_ACRONYM_JOINERS)
        if len(token) >= 3 and token == acronym:
            return 1
    if 2 <= len(left) < len(right) and (left == right[:len(left)] or left == right[-len(left):]):
        return 1
    return 0


def _sofa_pair_rank(want, got):
    ranks = [_sofa_team_rank(left, right) for left, right in zip(want, got)]
    for i, j in ((0, 1), (1, 0)):
        # An explicit reserve matchup can carry the same suffix to its unqualified opponent.
        if ranks[i] == _SOFA_EXACT_TEAM and not ranks[j] and _sofa_squad(want[i])[1] == "reserve":
            wanted, wanted_squad = _sofa_squad(want[j])
            found, found_squad = _sofa_squad(got[j])
            if wanted_squad is None and found_squad == "reserve" and _sofa_team_rank(wanted, found) == _SOFA_EXACT_TEAM:
                ranks[j] = 3
    weak, strong = sorted(ranks)
    # Acronyms and clipped names require the other team to match in full.
    return weak if strong >= (_SOFA_EXACT_TEAM if weak == 1 else 3) else 0


def _sofa_event_names(name, candidate, aliases, women, sport=None):
    want, got = _sofa_name(name, aliases, sport), _sofa_name(candidate, aliases, sport)
    if WOMEN_TAGS.search(want):
        if not women and not WOMEN_TAGS.search(got):
            return want, ""
        want, got = WOMEN_TAGS.sub(" ", want), WOMEN_TAGS.sub(" ", got)
    elif WOMEN_TAGS.search(got):
        return want, ""
    return want, got


def _visible_sofa_links(scope):
    return scope.locator('a[href*="/match/"]:visible').evaluate_all(
        """links => links.flatMap(a => {
            const parent = a.closest('[role="option"], [role="listitem"], [role="row"], li');
            const card = parent?.querySelectorAll('a[href*="/match/"]').length === 1 ? parent : a;
            const dates = [a, card, ...card.querySelectorAll('time, [datetime], [data-start-timestamp]')].flatMap(node =>
                [node.getAttribute('datetime'), node.getAttribute('data-start-timestamp')]).filter(Boolean);
            const href = a.getAttribute('href');
            const labels = [card.innerText, a.innerText, a.getAttribute('aria-label'),
                            card.getAttribute('aria-label'), a.getAttribute('title')];
            const hints = [...new Set([...dates, ...(card.innerText || '').split(/\\n+/)].map(s => s.trim())
                .filter(Boolean))];
            return [...new Set(labels.filter(Boolean).map(s => s.trim()))].map(label => [label, href, hints]);
        })""")


def _sofa_link_rows(scope):
    return list(dict.fromkeys((label, href, tuple(hints)) for label, href, hints in _visible_sofa_links(scope)))


def _open_sofa_search(page, deadline, trace):
    from playwright.sync_api import TimeoutError as BrowserTimeout

    box = page.locator(SOFA_FOCUSED_INPUT).first
    if box.count():
        trace("Reusing the focused SofaScore search input.")
        return box

    trace("Trying Ctrl+K to open SofaScore search.")
    # Playwright emits "K" for an uppercase literal; the shortcut sends "k" without Shift.
    page.keyboard.press("Control+k")
    try:
        box.wait_for(timeout=_sofa_wait_ms(deadline, 1500))
    except BrowserTimeout:
        pass
    else:
        trace("Opened SofaScore search with Ctrl+K.")
        return box

    icon = page.get_by_role("button", name=re.compile(r"^search(?: sofascore)?$", re.I))
    label = page.get_by_text(re.compile(r"^Search Sofascore$", re.I))
    for method, trigger in (("search icon", icon), ('"Search Sofascore" label', label)):
        trace(f"Trying the {method} to open SofaScore search.")
        try:
            trigger.and_(page.locator(":visible")).first.click(timeout=_sofa_wait_ms(deadline, 2000))
            box.wait_for(timeout=_sofa_wait_ms(deadline, 2000))
        except BrowserTimeout:
            continue
        trace(f"Opened SofaScore search with the {method}.")
        return box
    raise BrowserTimeout("No editable input was focused by Ctrl+K, the search icon, or the search label.")


def fill_sofa_search(page, query, *, deadline, show_browser=False, trace=None):
    from playwright.sync_api import Error, TimeoutError as BrowserTimeout

    _wait_for_sofa_verification(page, show_browser=show_browser, deadline=deadline)
    log = logging.getLogger("tips")
    trace = trace or log.info
    try:
        box = _open_sofa_search(page, deadline, trace)
        box.fill("", timeout=_sofa_wait_ms(deadline, 1000))
    except BrowserTimeout as exc:
        log.warning("SofaScore search overlay did not focus an input at %s: %s", page.url, exc)
        try:
            page.screenshot(path=SOFA_SEARCH_SCREENSHOT, timeout=_sofa_wait_ms(deadline, 1000))
            log.warning("Saved %s.", SOFA_SEARCH_SCREENSHOT.name)
        except (Error, concurrent.futures.TimeoutError):
            pass
        raise SofaBrowserError("SofaScore search overlay unavailable; the page was not reloaded.") from exc
    before = set(_sofa_link_rows(page))
    trace(f'Typing query: "{query}"')
    if _sofa_time_left(deadline) <= len(query) * 0.1 + 1:
        raise concurrent.futures.TimeoutError
    page.keyboard.type(query, delay=100)
    page.wait_for_timeout(_sofa_wait_ms(deadline, 1000))
    return box, before


def wait_for_sofa_results(page, box, before, *, deadline, ready=None):
    from playwright.sync_api import TimeoutError as BrowserTimeout

    end = min(deadline, time.monotonic() + SOFA_PAGE_TIMEOUT_MS / 1000)
    try:
        controls = box.get_attribute("aria-controls", timeout=_sofa_wait_ms(end, 500))
    except BrowserTimeout:
        controls = None
    selector = ", ".join(f"[id={json.dumps(value, ensure_ascii=False)}]:visible"
                         for value in (controls or "").split())
    scope = page.locator(selector) if selector else None
    links = []
    while _sofa_time_left(end):
        scoped = _sofa_link_rows(scope) if scope is not None else []
        # The overlay can render results outside aria-controls or reuse an existing href.
        links = list(dict.fromkeys(scoped + [row for row in _sofa_link_rows(page) if row not in before]))
        if ready is not None and ready(links):
            break
        remaining = int(_sofa_time_left(end) * 1000)
        if remaining:
            page.wait_for_timeout(min(500, remaining))
    return page, links


_SOFA_SCORE = re.compile(r"\(\s*\d+\s*[:：–—-]\s*\d+\s*\)")
_SOFA_PAIR_SEPARATOR = re.compile(r"\s+(?:vs?\.?|[-/])\s+|\s*[–—−]\s*", re.I)
_SHORT_RESULT_DATE = r"\d{1,2}/\d{1,2}(?![/\d])"
_RESULT_DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}|"
    rf"{_SHORT_RESULT_DATE}|today|tomorrow|yesterday|live)\b", re.I)


def _sofa_result_day(label, hints, today):
    relative = {"today": 0, "live": 0, "tomorrow": 1, "yesterday": -1}
    dates = _RESULT_DATE.findall(_SOFA_SCORE.sub(" ", label))
    if any(word.strip().lower() in ("today", "live") for word in (*dates, *hints)):
        return today
    for value in (*hints, *dates):
        text = value.strip()
        if text.lower() in relative:
            return today + timedelta(days=relative[text.lower()])
        if re.fullmatch(r"\d{10}(?:\d{3})?", text):
            return _local_day(int(text) / (1000 if len(text) == 13 else 1))
        if re.fullmatch(_SHORT_RESULT_DATE, text):
            month, day = map(int, text.split("/"))
            if month > 12:
                month, day = day, month
            candidates = []
            for year in (today.year - 1, today.year, today.year + 1):
                try:
                    candidates.append(date(year, month, day))
                except ValueError:
                    continue
            if candidates:
                return min(candidates, key=lambda d: (abs((d - today).days), d > today))
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            pass
        text = text.replace(",", "").replace("-", "/").lower()
        formats = ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y",
                   "%d.%m.%Y", "%d.%m.%y", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%d/%m/%y")
        for fmt in formats:
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    return None


def _local_day(timestamp):
    return datetime.fromtimestamp(timestamp).date()


def _sofa_result_timestamp(label, hints, day):
    for value in (*hints, label):
        text = value.strip()
        if re.fullmatch(r"\d{10}(?:\d{3})?", text):
            stamp = int(text)
            return stamp / 1000 if len(text) == 13 else stamp
        if not re.search(r"[T ]\d{2}:\d{2}", text):
            continue
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
    # Do not treat a live timer or a score as a scheduled kickoff.
    text = _SOFA_SCORE.sub(" ", label)
    for match in _RESULT_DATE.finditer(text):
        if match[0].lower() == "live":
            continue
        clock = re.match(r"[\s•·,]+([01]?\d|2[0-3]):([0-5]\d)\b(?![:\d])", text[match.end():])
        if clock:
            hour, minute = map(int, clock.groups())
            return datetime(day.year, day.month, day.day, hour, minute).timestamp()
    return None


def _sofa_day_allowed(day, today, strength, *, known_event=False):
    if day is None:
        return known_event or strength == _SOFA_EXACT_TEAM
    age = (today - day).days
    return age >= -1 and (age <= 7 or known_event or strength == _SOFA_EXACT_TEAM)


def _exact_search_link(links, sport, home, away, aliases, today, *, event_id=None, start_day=None, now=None):
    def name(value):
        return " ".join(WOMEN_TAGS.sub(" ", _sofa_name(value, aliases, sport)).split())

    h, a = name(home), name(away)
    if not h or not a or h == a:
        return None

    def pair_rank(left, right):
        return max(_sofa_pair_rank((h, a), (left, right)), _sofa_pair_rank((h, a), (right, left)))

    def flat_rank(text):
        words = name(text).split()
        return max((pair_rank(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))),
                   default=0)

    def label_rank(label):
        ranks = [0]
        for title in _RESULT_DATE.split(_SOFA_SCORE.sub(" ", label)):
            lines = [line.strip() for line in title.splitlines() if name(line)]
            ranks.extend(pair_rank(name(title[:sep.start()]), name(title[sep.end():]))
                         for sep in _SOFA_PAIR_SEPARATOR.finditer(title))
            ranks.extend(map(flat_rank, lines))
            ranks.extend(pair_rank(name(left), name(right)) for left, right in zip(lines, lines[1:]))
        return max(ranks)

    sport_slug = _sofa_sport_slug(sport)
    candidates = []
    for label, href, hints in links:
        url = urllib.parse.urljoin(SOFA_HOME, href)
        parts = urllib.parse.urlsplit(url)
        match = SOFA_MATCH_LINK.search(parts.path)
        if (parts.scheme != "https" or parts.netloc != "www.sofascore.com" or not match
                or (sport_slug and match["sport"] != sport_slug)):
            continue
        strength = max(label_rank(label), flat_rank(urllib.parse.unquote(match["teams"])))
        if not strength:
            continue
        linked_id = re.fullmatch(r"id:(\d+)", parts.fragment)
        if event_id is not None and linked_id and linked_id[1] != str(event_id):
            continue
        known_event = event_id is not None and linked_id is not None
        day = _sofa_result_day(label, hints, today)
        if not _sofa_day_allowed(day, today, strength, known_event=known_event):
            continue
        kickoff_distance = abs((day - start_day).days) if day and start_day else 0
        if day and start_day and kickoff_distance > 1 and not known_event:
            continue
        distance = abs((day - today).days) * 86400 if day else 0
        if day is not None and now is not None:
            event_time = _sofa_result_timestamp(label, hints, day)
            if event_time is not None:
                distance = abs(event_time - now)
        rank = (not known_event, day is None, distance, -strength)
        candidates.append((rank, (label, href, url, match["sport"])))
    if not candidates:
        return None
    _, match = min(candidates, key=lambda item: item[0])
    return match


def _search_sofa_page(sport, home, away, aliases, today, event_id, deadline, *, start_day=None, now=None):
    from playwright.sync_api import Error

    log = logging.getLogger("tips")
    page = _ensure_page(deadline)
    show_browser = _pw.get("show_browser", SHOW_BROWSER)

    def query_name(team):
        team = (aliases or {}).get(team.lower(), team)
        if team.strip().casefold() == "авт":
            return "ABT"
        if variant := _SOFA_NAME_VARIANTS.get(norm(team)):
            return variant.title()
        team = re.sub(r"\s+\((?:w|women)\)$", "", team, flags=re.I)
        return " ".join(re.sub(r"[^\w\s]|_", " ", team).split())

    query = " ".join(map(query_name, (home, away)))

    def select(links):
        return _exact_search_link(links, sport, home, away, aliases, today, event_id=event_id,
                                  start_day=start_day, now=now)

    ready_state = {"rows": None, "since": None}

    def ready(links):
        match = select(links)
        in_requested_date_window = match is not None and any(
            (label, href) == match[:2]
            and (day := _sofa_result_day(label, hints, today)) is not None
            and (day == today if start_day is None else abs((day - start_day).days) <= 1)
            for label, href, hints in links)
        known_event = match is not None and event_id is not None and _sofa_linked_id(match[2]) == str(event_id)
        if not (in_requested_date_window or known_event):
            ready_state.update(rows=None, since=None)
            return False
        rows = tuple((label, href, tuple(hints)) for label, href, hints in links)
        clock = time.monotonic()
        if rows != ready_state["rows"]:
            ready_state.update(rows=rows, since=clock)
            return False
        return clock - ready_state["since"] >= 1

    box = None
    try:
        box, before = fill_sofa_search(page, query, deadline=deadline, show_browser=show_browser, trace=log.info)
        scope, links = wait_for_sofa_results(page, box, before, deadline=deadline, ready=ready)
        _sofa_wait_ms(deadline, 1)
        match = select(links)
        if match:
            return _open_sofa_result(page, scope, match, deadline, show_browser=show_browser, expected_id=event_id)
        log.info("No matching SofaScore link after checking %d dropdown candidates.", len({href for _, href, _ in links}))
    finally:
        try:
            clear = box if box is not None else page.locator(SOFA_FOCUSED_INPUT).first
            clear.fill("", timeout=500)
        except Error:
            pass
    return []


def _sofa_linked_id(url):
    fragment = urllib.parse.urlsplit(url).fragment
    match = re.fullmatch(r"id:(\d+)", fragment)
    return match[1] if match else None


def _open_sofa_result(page, scope, match, deadline, *, show_browser, expected_id=None):
    from playwright.sync_api import Error, TimeoutError as BrowserTimeout

    log = logging.getLogger("tips")
    label, href, url, slug = match
    log.info('[Debug] Clicking result: "%s" (%s)', " ".join(label.split()) or url, url)
    result_url = urllib.parse.urlsplit(url)
    path = result_url.path.rstrip("/")
    selected_id = str(expected_id) if expected_id is not None else _sofa_linked_id(url)

    def is_match_page(value):
        parts = urllib.parse.urlsplit(value)
        route = SOFA_MATCH_LINK.search(parts.path)
        if parts.scheme != "https" or parts.hostname != "www.sofascore.com" or not route or route["sport"] != slug:
            return False
        opened_id = _sofa_linked_id(value)
        if selected_id is not None and opened_id is not None:
            return opened_id == selected_id
        return parts.path.rstrip("/") == path

    details_url = re.compile(r"^https://(?:www\.|api\.)?sofascore\.com/api/v1/event/(\d+)/?(?:\?.*)?$")
    requests, completed = {}, {}
    opened = False
    fetched = False

    def on_request(request):
        route = details_url.fullmatch(request.url)
        if opened and route and (selected_id is None or selected_id == route[1]):
            requests[request] = route[1]

    def on_finished(request):
        request_id = requests.pop(request, None)
        if request_id is not None:
            completed.setdefault(request_id, []).append(request)

    def read_event(response, event_id):
        if response is not None:
            if not response.ok:
                raise SofaBrowserError(f"SofaScore вернул HTTP {response.status} для матча.")
            try:
                data = response.json().get("event") or {}
                if str(data.get("id")) == event_id:
                    return data
            except (Error, ValueError, AttributeError):
                pass
        return None

    until = min(deadline, time.monotonic() + SOFA_PAGE_TIMEOUT_MS / 1000)
    verified = False
    link = scope.locator(f"a[href={json.dumps(href, ensure_ascii=False)}]:visible").first
    page.on("request", on_request)
    page.on("requestfinished", on_finished)
    try:
        try:
            opened = True
            link.click(timeout=_sofa_wait_ms(until, SOFA_PAGE_TIMEOUT_MS))
            page.wait_for_url(lambda value: is_match_page(value) or _is_sofa_verification(value),
                              wait_until="domcontentloaded", timeout=_sofa_wait_ms(until, SOFA_PAGE_TIMEOUT_MS))
        except (BrowserTimeout, concurrent.futures.TimeoutError):
            if not _is_sofa_verification(page.url):
                raise
        while True:
            if _is_sofa_verification(page.url):
                if verified:
                    raise SofaVerificationRequired("SofaScore still requires verification for the match page.")
                verified = _wait_for_sofa_verification(page, show_browser=show_browser, deadline=deadline)
                until = min(deadline, time.monotonic() + SOFA_PAGE_TIMEOUT_MS / 1000)
            if is_match_page(page.url):
                opened_id = selected_id or _sofa_linked_id(page.url)
                response_id = opened_id or (next(iter(completed)) if len(completed) == 1 else None)
                pending = completed.get(response_id, [])
                event = None
                for request in pending:
                    event = read_event(request.response(), response_id)
                    if event:
                        break
                pending.clear()
                if not event and opened_id and not fetched and opened_id not in requests.values():
                    # A cached navigation may not issue a new event request.
                    fetched = True
                    response = page.request.get(f"{SOFA_HOME}api/v1/event/{opened_id}",
                                                timeout=_sofa_wait_ms(until, SOFA_PAGE_TIMEOUT_MS))
                    try:
                        event = read_event(response, opened_id)
                    finally:
                        response.dispose()
                if event and is_match_page(page.url):
                    return [dict(parsed, match_url=page.url) for parsed in _parse_sofa({"events": [event]}, slug)]
            page.wait_for_timeout(_sofa_wait_ms(until, 250))
    except (BrowserTimeout, concurrent.futures.TimeoutError) as exc:
        if not _sofa_time_left(deadline):
            raise concurrent.futures.TimeoutError from exc
        try:
            title = page.locator("head > title").text_content(timeout=500)
        except BrowserTimeout:
            title = None
        log.warning('[Debug] Result timed out after 10s: title="%s"; URL=%s', title or "(unavailable)", page.url)
        raise SofaBrowserError("Истёк лимит загрузки страницы результата SofaScore (10 секунд).") from exc
    finally:
        page.remove_listener("request", on_request)
        page.remove_listener("requestfinished", on_finished)


def _search_sofa(sport, home, away, aliases, today, event_id, *, start_day=None, now=None):
    deadline = time.monotonic() + SOFA_SEARCH_SECONDS
    # Reserve a second for diagnostics and clearing the input before the caller moves on.
    future = _pw_ex.submit(_search_sofa_page, sport, home, away, aliases, today, event_id, deadline - 1,
                           start_day=start_day, now=now)
    try:
        return future.result(timeout=_sofa_time_left(deadline))
    except concurrent.futures.TimeoutError as exc:
        future.cancel()
        message = "SofaScore lookup unresolved: 60-second search limit reached."
        logging.getLogger("tips").warning("%s", message)
        raise SofaBrowserError(message) from exc
    except SofaBrowserError:
        raise
    except Exception as exc:
        future.cancel()
        raise SofaBrowserError(f"Ошибка поиска SofaScore ({type(exc).__name__}).") from exc


def lookup_sofascore(sport, home, away, start_ts=None, now=None, aliases=None, *, time_assumed=False, event_id=None):
    """Look up a fixture for settlement. A weak, one-team or ambiguous match is never enough."""
    now = int(now or time.time())
    sport = _sofa_sport_name(sport)
    today = _local_day(now)
    base = {"status": "unresolved", "checked_at": now, "source": None}
    if not (home and away):
        return dict(base, status="Unknown", detail="Для поиска матча нужно распознать обе команды или обоих участников.")
    start_day = _local_day(start_ts) if start_ts and not time_assumed else None

    def participant_ranks(candidate):
        category = candidate.get("sport") or sport
        def rank(first, second):
            left = _sofa_event_names(home, candidate[first], aliases, candidate["women"], category)
            right = _sofa_event_names(away, candidate[second], aliases, candidate["women"], category)
            return _sofa_pair_rank((left[0], right[0]), (left[1], right[1]))
        return rank("home", "away"), rank("away", "home")

    def matches_date(candidate, strength):
        start = candidate.get("start")
        return (start and _sofa_day_allowed(_local_day(start), today, strength, known_event=event_id is not None)
                and (event_id is not None or start_day is None or abs(start - start_ts) <= 12 * 3600))

    pair = tuple(sorted((_sofa_name(home, aliases, sport), _sofa_name(away, aliases, sport))))
    key = (sport, pair)
    clock = time.monotonic()
    for expired in [k for k, (until, _) in _sofa_cache.items() if until <= clock]:
        del _sofa_cache[expired]
    cached = _sofa_cache.get(key)
    candidates = (entry for (_, cached_pair), entry in _sofa_cache.items() if cached_pair == pair) if sport is None else (
        [cached] if cached else [])
    by_id = {}
    for _, item in candidates:
        if event_id is not None and str(item["event_id"]) != str(event_id):
            continue
        direct, reverse = participant_ranks(item)
        if direct != reverse and matches_date(item, max(direct, reverse)):
            # A cached historical fixture must not hide a rematch from an undated search.
            if start_day is None and event_id is None and (today - _local_day(item["start"])).days > 7:
                continue
            by_id[str(item["event_id"])] = item
    event = next(iter(by_id.values())) if len(by_id) == 1 else None
    hit = event is not None
    if not hit:
        try:
            events = _search_sofa(sport, home, away, aliases, today, event_id, start_day=start_day, now=now)
        except SofaBrowserError as exc:
            return dict(base, detail=str(exc))
        if len(events) != 1:
            return dict(base, detail="Не удалось однозначно найти матч SofaScore по обеим командам и дате.")
        event, = events
    if not event.get("event_id") or (event_id is not None and str(event["event_id"]) != str(event_id)):
        return dict(base, detail="Не удалось сверить идентификатор матча на SofaScore.")
    direct, reverse = participant_ranks(event)
    if direct == reverse:
        return dict(base, detail="Участники открытого матча на SofaScore не совпадают с прогнозом.")
    if not matches_date(event, max(direct, reverse)):
        return dict(base, detail="Дата открытого матча не подтверждена или не совпадает с прогнозом.")
    result = dict(event, swapped=reverse > direct, match_score=1.0)
    if result["status"] == "Finished" and not result.get("void") and (
            result.get("home_score") is None or result.get("away_score") is None):
        result["detail"] = "Матч завершён, но SofaScore пока не опубликовал итоговый счёт."
    elif result["status"] == "Unknown":
        result["detail"] = ("Матч перенесён; жду обновления SofaScore." if result.get("postponed")
                            else "SofaScore не присвоил матчу итоговый статус.")
    if not hit:
        event = dict(event, checked_at=now)
        ttl = _SOFA_CACHE_TTL.get(event["status"], 0)
        if event["status"] == "Upcoming":
            ttl = min(ttl, event["start"] - now)
        if event["status"] == "Finished" and not (
                event.get("void") or all(event.get(field) is not None for field in ("home_score", "away_score"))):
            ttl = 0
        if ttl > 0:
            entry = (time.monotonic() + ttl, event)
            _sofa_cache[key] = entry
            if sport is None and event.get("sport"):
                _sofa_cache[event["sport"], pair] = entry
    return dict(result, checked_at=event["checked_at"], fixture_verified=True)


def lookup(sport, home, away, start_ts=None, now=None, aliases=None, threshold=0.72):
    """Returns a dict with status, source, checked_at and (when finished) scores."""
    now = int(now or time.time())
    sport = _sofa_sport_name(sport)
    base = {"status": "Unknown", "checked_at": now, "source": None}
    threshold = threshold if (home and away) else 0.9  # a single known team must match almost exactly
    if not home and not away:
        return dict(base, detail="teams not identified in the tip")
    centre = datetime.fromtimestamp(start_ts or now, timezone.utc)
    days = [centre + timedelta(days=d) for d in (0, -1, 1)]
    paths = [] if sport == "esports" else (LEAGUES.get(sport) or (LEAGUES["football"] + LEAGUES["basketball"] + LEAGUES["hockey"]))
    deadline = time.time() + 90  # never spend more than ~90 s on one lookup
    best, best_s = None, 0.0
    for path in paths:
        if time.time() > deadline:
            break
        for day in days:
            for ev in espn_events(path, day):
                if start_ts and ev["start"] and abs(ev["start"] - start_ts) > 36 * 3600:
                    continue
                s, swapped = match_pair(home, away, ev["home"], ev["away"], aliases)
                if s >= threshold and s > best_s:
                    best, best_s = dict(ev, swapped=swapped, match_score=round(s, 2)), s
        if best_s >= 0.99:
            break
    if not best and sport != "esports" and home and away:
        ref = start_ts or now
        for ev in tsdb_events(norm(home, aliases) or home, norm(away, aliases) or away):
            if ev["start"] and abs(ev["start"] - ref) > 3 * 86400:
                continue
            s, swapped = match_pair(home, away, ev["home"], ev["away"], aliases)
            if s >= threshold and s > best_s:
                best, best_s = dict(ev, swapped=swapped, match_score=round(s, 2)), s
    if not best:
        return lookup_sofascore(sport, home, away, start_ts, now, aliases) if home and away else base
    if best["status"] == "Finished" and not best["void"] and (best["home_score"] is None or best["away_score"] is None):
        best["status"], best["detail"] = "Unknown", "finished but no score published"
    return dict(best, checked_at=now)