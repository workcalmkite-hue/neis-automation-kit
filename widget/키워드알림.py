# -*- coding: utf-8 -*-
"""문서등록대장 키워드 알림 — 제목에 «AI»·«연수» 같은 낱말이 든 공문을 찾아 위젯에 «AI 2 · 연수 1»로 보여 준다.

엔진(바로가기_엔진.py edufine kw)이 이 파일의 함수를 쓴다. AI(LLM)는 부르지 않는다 — 글자 규칙만으로 거른다.

- 찾기: 문서등록대장 화면의 [조회]와 같은 값(basicSj·sj + 등록일 basicReportDe~3)을 POST 로 보낸다. 최근 7일, 키워드당 한 번
  (상세검색 날짜 reportDe 까지 채우면 0건이 나온다 · 한 쪽 100건이라 5쪽까지 넘겨 읽는다)
- 빼기: 참관·수업공개 등 / 구독·구입·계약·품의 같은 돈 공문 / 마감이 지난 것. 마감을 못 찾은 것(선착순·붙임 참고)은 남긴다
- «연수»는 일주일에 수십 건이 걸려서, 신청·모집하는 연수 공문만 남긴다(결과·명단·대상자 알림·우리 학교 내부결재는 뺀다)
- 마감: 제목의 «11월 3일까지» → 없으면 본문(ODT)의 «신청 기간 …» 줄. 공문마다 한 번만 읽고 LOCALAPPDATA 에 적어 둔다
"""
import io
import json
import re
import zipfile
from datetime import date, timedelta

DEFAULT_KEYWORDS = ["AI", "연수"]
DAYS = 7

# 문서등록대장 제목 검색. 내 에듀파인 아이디(g_userid)는 본문(ODT) 주소에 들어가서 같은 HTML 에서 같이 읽는다 —
# 학교·사람마다 다르므로 코드에 적어 두지 않는다
JS_SEARCH = r"""async ([u, sj, frm, to]) => {
  const T = () => AbortSignal.timeout(20000);       // 한 요청 20초 — 걸려 있으면 이번 차례는 실패로 (숫자는 그대로)
  const h0 = await (await fetch(u, {credentials: 'include', signal: T()})).text();
  const d0 = new DOMParser().parseFromString(h0, 'text/html');
  if (!d0.forms[0] || !d0.querySelector('#tbList')) return null;
  const um = h0.match(/g_userid\s*=\s*'([^']+)'/);
  const out = [];
  for (let pg = 1; pg <= 5; pg++) {
    const fd = new FormData(d0.forms[0]);
    fd.delete('docinfo'); fd.delete('chkAll');
    for (const [k, v] of Object.entries({basicSj: sj, sj: sj, basicReportDe: frm, basicReportDe3: to, pageUnit: '100', pageIndex: String(pg)}))
      fd.set(k, v);
    const h = await (await fetch(u, {method: 'POST', credentials: 'include', body: new URLSearchParams(fd), signal: T()})).text();
    const d = new DOMParser().parseFromString(h, 'text/html');
    if (!d.querySelector('#tbList')) return null;     // 세션이 끊겼거나 오류 화면 — «0건»으로 치지 않는다
    const rows = [...d.querySelectorAll('#tbList tbody tr')].map(tr => {
      const a = tr.querySelector('a.ellipsisTitle');
      const m = a && (a.getAttribute('onclick') || '').match(/'([A-Z0-9]{20})'/);
      const c = [...tr.cells].map(x => x.textContent.replace(/\s+/g, ' ').trim());
      return m ? {id: m[1], title: c[3] || '', date: c[6] || '', from: c[7] || ''} : null;
    }).filter(Boolean);
    out.push(...rows);
    if (rows.length < 100) break;
  }
  return {uid: um ? um[1] : null, rows: out};
}"""

# 본문 원본(ODT) 받기 — 접수 문서의 «문서 파일». 열 개씩 묶어 부른다
JS_ODT = r"""async ([ids, uid]) => { const out = [];
  for (const did of ids) { try {
    const u = '/bms/cz/cb/wrt/retrieveDocFile.do?UID=' + encodeURIComponent(uid) + '&DID=' + did + '&apprID=' + did.slice(0, 17) + '001&fileType=attach';
    const a = new Uint8Array(await (await fetch(u, {credentials: 'include', signal: AbortSignal.timeout(15000)})).arrayBuffer()); let s = '';
    for (let i = 0; i < a.length; i++) s += String.fromCharCode(a[i]);
    out.push({did, b64: btoa(s)});
  } catch (e) { out.push({did, err: String(e)}); } }
  return out; }"""

# 알림에서 뺄 공문 — 참관·수업공개 / 돈 공문(구독·이용료·구입·계약·품의 …)
DROP = re.compile(r"참관|수업 ?공개|공개 ?수업|수업 ?나눔|공개의 ?날|"
                  r"구독|이용료|사용료|지출|구입|구매|대금|납품|견적|계약|정산|품의")

# «연수» 키워드일 때: 신청·모집하는 연수만. 결과·명단·대상자 알림·강사 위촉 같은 «이미 정해진 것» 알림은 뺀다
YS_KEEP = re.compile(r"연수|아카데미|워크숍|워크샵|웨비나|과정 ?(모집|안내)")
YS_APPLY = re.compile(r"신청|모집|참가|참여|개설|운영 ?안내|운영 ?및|희망")
YS_DROP = re.compile(r"대상자 ?(알림|안내|확정|통보)|확정 ?명단|이수자|이수 ?현황|명단|결과|"
                     r"강사 ?(위촉|초빙)|출강|원고 ?검토|간담회|등재|학부모|만족도|설문|퇴직")


def keep(title, kw, sender=""):
    """이 공문을 알릴까. kw 는 찾은 키워드."""
    if DROP.search(title):
        return False
    if kw == "연수":
        if sender == "내부결재":                     # 우리 학교가 기안한 것 (출장·결과 보고 등)
            return False
        if not YS_KEEP.search(title) or not YS_APPLY.search(title) or YS_DROP.search(title):
            return False
    return True


def clean_keywords(text):
    """«AI, 연수 ,  메타버스» → ['AI','연수','메타버스']. 화면도 1자 제목 검색은 막아서 2자 이상만, 같은 것은 한 번, 최대 3개."""
    out = []
    for k in re.split(r"[,，、\n]+", text or ""):
        k = " ".join(k.split())
        if k and k not in out:
            out.append(k)
    bad = [k for k in out if len(k) < 2 or "|" in k]
    return out[:3], bad, len(out) > 3


# ───────────────────────── 마감일 ─────────────────────────

TITLE_DUE = re.compile(r"(?:(\d{4})\s*[년.]\s*)?(\d{1,2})\s*[월.]\s*(\d{1,2})\s*일?\.?\s*(?:\([월화수목금토일]\))?\s*까지")
RANGE = re.compile(r"(?:\d{4}\.\s*)?\d{1,2}\.\s*\d{1,2}\.?\s*(?:\([월화수목금토일]\))?\s*(?:\d{1,2}:\d{2})?"
                   r"(?:\s*[~∼]\s*(?:\d{4}\.\s*)?\d{1,2}\.\s*\d{1,2}\.?\s*(?:\([월화수목금토일]\))?\s*(?:\d{1,2}:\d{2})?)?\s*(?:까지)?")
YMD = re.compile(r"(?:(\d{4})\.\s*)?(\d{1,2})\.\s*(\d{1,2})\.?")
HEAD = re.compile(r"(신청|접수|제출|등록)\s*\(?\s*(기간|기한|마감)")


def _md(base, mo, d, year=None):
    """연도가 없는 «월·일»을 받은 날 기준으로 날짜로. 12월에 받은 공문의 «1월 5일까지»는 다음 해다."""
    try:
        if year:
            return date(int(year), int(mo), int(d))
        x = date(base.year, int(mo), int(d))
    except ValueError:
        return None
    try:
        if x < base - timedelta(days=60):           # 12월에 받은 «1월 5일까지» → 다음 해
            x = date(base.year + 1, int(mo), int(d))
        elif x > base + timedelta(days=300):        # 1월에 받은 «12월 31일까지» → 지난해 (이미 지난 것)
            x = date(base.year - 1, int(mo), int(d))
    except ValueError:
        return None
    return x


def due_from_title(title, base):
    m = TITLE_DUE.search(title)
    return _md(base, m[2], m[3], m[1]) if m else None


def due_from_text(text, base):
    """본문에서 «신청 기간 10. 12.(월) ~ 11. 2.(월)» · «신청 기간 2026년 10월 12일 ~ 11월 22일» 꼴의 끝 날짜."""
    flat = " ".join(text.split())
    passes = [HEAD.pattern, r"신청|기\s*한"]
    for pat in passes:
        for m in re.finditer(pat, flat):
            w = flat[m.end():m.end() + 90]
            if "연장" in w[:6] or "관련" in w[:25]:      # «신청 기간 연장 안내 1. 관련: …» 같은 제목줄
                continue
            for r in RANGE.finditer(w):
                g = r.group(0).strip()
                ok = True
                if pat == passes[1]:
                    ok = "까지" in g or "기한" in m.group(0)
                    if ("~" in g or "∼" in g) and "까지" not in g:
                        ok = False                       # «신청 일시 10.12~11.1» 은 연수 기간일 때가 많다
                if ok and YMD.search(g) and len(g) > 6:
                    if w[r.end():r.end() + 3].lstrip().startswith(("~", "∼")):
                        return None                      # «9. 29.(화) ~» 선착순 — 끝 날짜 없음
                    last = None
                    for y, mo, d in YMD.findall(g):
                        last = _md(base, mo, d, y) or last
                    return last
    for m in HEAD.finditer(flat):                        # «2026년 10월 12일(월) ~ 11월 22일(일) 자정까지»
        md = re.findall(r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일", flat[m.end():m.end() + 80])
        if md:
            y, mo, d = md[-1]
            x = _md(base, mo, d, y)
            if x:
                return x
    return None


def odt_text(data):
    try:
        x = zipfile.ZipFile(io.BytesIO(data)).read("content.xml").decode("utf-8")
    except Exception:
        return ""
    x = re.sub(r"</text:p>|<text:line-break/>|</text:h>", "\n", x)
    x = re.sub(r"<[^>]+>", "", x)
    return x.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def base_date(s):
    try:
        return date.fromisoformat(s[:10])
    except Exception:
        return date.today()


# ───────────────────────── 찾기 (엔진이 부른다) ─────────────────────────

def search(page, list_url, keywords, cache_file, days=DAYS):
    """돌려주는 값: [{id,date,from,kw,due,title}] (마감 지난 것·뺄 것은 이미 뺐다). 못 읽으면 예외."""
    import base64
    to = date.today()
    frm = to - timedelta(days=days)
    found, uid = {}, None
    for kw in keywords:
        r = page.evaluate(JS_SEARCH, [list_url, kw, frm.isoformat(), to.isoformat()])
        if r is None:
            raise RuntimeError("문서등록대장을 못 읽었어요")
        uid = uid or r.get("uid")
        for x in r["rows"]:
            if x["date"][:10] < frm.isoformat():        # 등록일 밖의 것이 섞여 온다 (10/27 실측)
                continue
            if not keep(x["title"], kw, x["from"]):
                continue
            found.setdefault((kw, x["id"]), dict(x, kw=kw))   # 한 공문이 «AI»·«연수» 둘 다면 두 숫자에 다 센다

    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    ids = {i: x for (_, i), x in found.items()}
    for i, x in ids.items():
        if i not in cache:
            d = due_from_title(x["title"], base_date(x["date"]))
            if d:
                cache[i] = d.isoformat()
    need = [i for i in ids if i not in cache][:20]   # 한 차례에 20건까지 — 처음 켠 날 오래 붙잡지 않게
    if need and uid:
        try:
            for k in range(0, len(need), 10):
                for r in page.evaluate(JS_ODT, [need[k:k + 10], uid]):
                    if r.get("b64"):
                        d = due_from_text(odt_text(base64.b64decode(r["b64"])), base_date(ids[r["did"]]["date"]))
                        cache[r["did"]] = d.isoformat() if d else ""
        except Exception:
            pass                                        # 마감을 못 읽어도 알림은 낸다 (다음번에 다시 본다)
    try:
        cache = dict(list(cache.items())[-2000:])
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    today = to.isoformat()
    out = []
    for x in found.values():
        x["due"] = cache.get(x["id"], "")
        if x["due"] and x["due"] < today:
            continue                                    # 마감 지난 것
        out.append(x)
    return out
