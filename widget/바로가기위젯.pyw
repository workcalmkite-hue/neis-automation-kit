# -*- coding: utf-8 -*-
"""나이스·에듀파인 바로가기 위젯 — 바탕화면에 떠 있는 작은 단추 넷.

  .\\.venv\\Scripts\\pythonw.exe widget\\바로가기위젯.pyw      (설정하면 바탕화면 바로가기가 생긴다)

  [나이스] [에듀파인] [문서등록대장] [공람] [검수] [복무]  — 앞의 넷은 누르면 인증서 자동 로그인까지 해서 그 화면을 맨 앞에 띄운다.
  [검수]: 밀린 검사검수 건을 조회해 목록을 보여 주고, [등록하기]를 눌러야 등록한다 (edufine_inspect.py --go).
  [복무]: 작은 창에서 종류(조퇴·외출·지각·병조퇴·병외출·병지각·육아시간)·날짜·시각·사유를 고르고 [상신]을 누르면 나이스에 승인요청까지 올린다
          (main_bokmu.py). 종료 시각 기본값은 설정의 «퇴근 시각»(학교마다 다르다 — 처음 설정에서 묻는다).
  위젯이 뜰 때 두 크롬을 «최소화된 채로» 미리 로그인해 두고 5분마다 세션을 살려 두므로, 클릭은 보통 1~2초.
  오른쪽 클릭: 인증서 설정 · 미리 열어두기 켜고 끄기 · 크롬 창 닫기 · 위젯 끄기.  끌어서 옮길 수 있다.
  위젯이 안 보이면 바탕화면 바로가기를 한 번 더 누른다 — 떠 있던 위젯이 앞으로 나온다 (멈춰 있었으면 새로 뜬다).
  2초마다 «숨었나·화면 밖인가·맨 위가 풀렸나»를 보고 되돌린다 (모니터·프로젝터를 빼거나 해상도가 바뀐 경우).
  키워드 알림: [문서등록대장] 옆 «AI 2 · 연수 1» — 위젯 크롬이 에듀파인에 로그인돼 있는 동안 5분마다 최근 7일 문서등록대장
  제목을 찾아 새로 들어온 건수를 보여 준다(엔진 `edufine kw`). 누르면 목록 창. 키워드는 오른쪽 클릭 «알림 키워드 바꾸기…»
  (teacher_config.json 의 alert_keywords, 기본 AI·연수). 본 것은 widget_state.json 의 kw_seen.

안 될 때: %LOCALAPPDATA%\\neis-automation\\widget.log 에 무슨 명령이 얼마 걸려 어떻게 끝났는지 한 줄씩 남는다.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE / "바로가기_엔진.py"
SETUP = HERE / "바로가기_설정.py"
PY = Path(sys.executable).with_name("python.exe")
BASE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation"
STATE = BASE / "widget_state.json"
LOG = BASE / "widget.log"
CONFIG = BASE / "teacher_config.json"
NO_WINDOW = 0x08000000
ENV = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
WARM_EVERY = 5 * 60 * 1000
RELAUNCH_EVERY = 60 * 1000      # 크롬을 닫았으면 1분 안에 다시 최소화로 띄워 데운다 (안 데우려면 메뉴 «미리 열어두기» 끄기)
PORTS = {"neis": 9322, "edufine": 9324}

BG, INK, LINE = "#fffaf2", "#3b2f25", "#d9ccb8"
BTNS = [("나이스", "neis", "open", "#1b6fb5"), ("에듀파인", "edufine", "main", "#2f7d4f"),
        ("문서등록대장", "edufine", "open", "#8a5a2b"), ("공람", "edufine", "cnrs", "#6b4fb5"),
        ("검수", "inspect", "check", "#d63a30"), ("복무", "bokmu", "form", "#c2417a")]
INSPECT = HERE.parent / "edufine_inspect.py"      # 키트의 물품 검사검수 (조회만 / --go 등록)
BOKMU = HERE.parent / "main_bokmu.py"             # 키트의 복무(근무상황) 상신
BOKMU_TYPES = ["조퇴", "외출", "지각", "병조퇴", "병외출", "병지각", "육아시간"]
MUTEX = "neis-edufine-widget"
SHOW_EVENT, ACK_EVENT = "neis-edufine-widget-show", "neis-edufine-widget-shown"   # 바로가기를 또 누르면 «앞으로 나와» / «나왔어»
GUARD_EVERY = 5                 # tick(0.4초) 다섯 번마다 = 2초마다 «보이나·화면 안인가·맨 위인가» 확인
DEFAULT_KEYWORDS = ["AI", "연수"]
KW_NEW, KW_NONE = "#d9480f", "#b5a593"     # 새 공문 있음(주황) / 없음(회색)


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(**kw):
    st = load_state()
    st.update(kw)
    BASE.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def log(what, lines, t0):
    try:
        steps = " / ".join(ln[5:].split("  (")[0] for ln in lines if ln.startswith("STEP "))[:300]
        last = next((ln for ln in reversed(lines) if ln.startswith(("READY", "FAIL", "CLOSED"))), "(없음)")
        row = "%s  %s  %.1fs  %s  [%s]" % (datetime.now().strftime("%m-%d %H:%M:%S"), what, time.time() - t0, last[:100], steps)
        # 지역마다 다른 인증서 창 — [진단] 줄(입력칸 이름표만, 값 없음)은 통째로 남겨 선생님이 복사해 보낼 수 있게
        row += "".join("\n    " + ln.strip()[:600] for ln in lines if "[진단]" in ln)
        old = LOG.read_text(encoding="utf-8").splitlines()[-300:] if LOG.exists() else []
        BASE.mkdir(parents=True, exist_ok=True)
        LOG.write_text("\n".join(old + [row]) + "\n", encoding="utf-8")
    except Exception:
        pass


def log_line(text):
    try:
        old = LOG.read_text(encoding="utf-8").splitlines()[-300:] if LOG.exists() else []
        BASE.mkdir(parents=True, exist_ok=True)
        LOG.write_text("\n".join(old + ["%s  %s" % (datetime.now().strftime("%m-%d %H:%M:%S"), text[:300])]) + "\n", encoding="utf-8")
    except Exception:
        pass


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def fit_on_screen(x, y, w, h):
    """위젯 네 귀퉁이가 모두 어떤 모니터 위에 있으면 그대로, 하나라도 밖이면 가장 가까운 모니터의 작업 영역 안으로.
    모니터를 빼거나(TV·프로젝터) 해상도가 바뀌면 저장해 둔 자리가 화면 밖이 된다 — 그러면 위젯은 떠 있는데 안 보인다 (10/23 재현)."""
    u = ctypes.windll.user32
    u.MonitorFromPoint.restype = wt.HMONITOR
    u.MonitorFromRect.restype = wt.HMONITOR
    corners = [(x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)]
    if all(u.MonitorFromPoint(wt.POINT(cx, cy), 0) for cx, cy in corners):     # 0 = MONITOR_DEFAULTTONULL
        return x, y
    hm = u.MonitorFromRect(ctypes.byref(wt.RECT(x, y, x + w, y + h)), 2)       # 2 = MONITOR_DEFAULTTONEAREST
    mi = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
    if not hm or not u.GetMonitorInfoW(hm, ctypes.byref(mi)):
        return x, y
    a = mi.rcWork
    return max(a.left, min(x, a.right - w)), max(a.top, min(y, a.bottom - h))


def _kernel32():
    k = ctypes.windll.kernel32
    k.CreateMutexW.restype = k.CreateEventW.restype = k.OpenEventW.restype = wt.HANDLE
    k.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    k.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    k.SetEvent.argtypes = k.ResetEvent.argtypes = k.CloseHandle.argtypes = [wt.HANDLE]
    k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    return k


def kill_other_widgets():
    """대답 없는(멈춘) 위젯을 끈다 — 나와 내 부모(venv 의 pythonw 런처)는 빼고."""
    try:
        import psutil
        me = psutil.Process()
        mine = {me.pid} | {p.pid for p in me.parents()}
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            args = p.info.get("cmdline") or []
            if p.info["pid"] not in mine and (p.info.get("name") or "").lower().startswith("python") \
                    and any(a.endswith(("바로가기위젯.pyw", "바로가기위젯_상벌점.pyw", "바로가기위젯_출결.pyw")) for a in args[1:3]):
                p.kill()
    except Exception:
        pass


def single_instance():
    """위젯은 하나만. 이미 떠 있으면 그 위젯을 «앞으로 나오게» 하고 True(나는 끝낸다)를 돌려준다.
    예전엔 그냥 꺼졌다 — 작업표시줄 아이콘이 없는 창이라, 숨은 위젯은 설치 파일을 다시 돌려야만 되찾을 수 있었다 (10/23 제보).
    떠 있는 위젯이 5초 안에 대답이 없으면(멈춤) 끄고 내가 대신 뜬다."""
    k = _kernel32()
    globals()["_mutex"] = k.CreateMutexW(None, False, MUTEX)
    if k.GetLastError() != 183:                     # 183 = ERROR_ALREADY_EXISTS
        return False
    show = k.OpenEventW(0x00100002, False, SHOW_EVENT)     # SYNCHRONIZE | EVENT_MODIFY_STATE
    ack = k.OpenEventW(0x00100002, False, ACK_EVENT)
    if show and ack:
        k.ResetEvent(ack)
        k.SetEvent(show)
        if k.WaitForSingleObject(ack, 5000) == 0:
            return True
    log_line("widget  떠 있는 위젯이 대답이 없어 끄고 새로 띄움")
    kill_other_widgets()
    for _ in range(50):                             # 죽은 프로세스의 뮤텍스가 풀릴 때까지
        time.sleep(0.1)
        k.CloseHandle(globals()["_mutex"])
        globals()["_mutex"] = k.CreateMutexW(None, False, MUTEX)
        if k.GetLastError() != 183:
            break
    return False


def port_alive(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port, timeout=1.5) as r:
            return bool(json.load(r).get("Browser"))
    except Exception:
        return False


def configured():
    try:
        return bool(json.loads(CONFIG.read_text(encoding="utf-8")).get("cert_name"))
    except Exception:
        return False


def cfg():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def round5(hm):
    h, m = map(int, hm.split(":"))
    m = round(m / 5) * 5
    if m == 60:
        h, m = (h + 1) % 24, 0
    return "%02d:%02d" % (h, m)


WEEK = "월화수목금토일"


def date_label(iso):
    """2026-10-16 → «2026-10-16 (금) 📅» (단추 글자)"""
    from datetime import date
    try:
        return "%s (%s)  📅" % (iso, WEEK[date.fromisoformat(iso).weekday()])
    except ValueError:
        return iso + "  📅"


def date_picker(parent, var, bg, on_pick=None):
    """작은 달력 — 날짜를 누르면 var 에 YYYY-MM-DD 가 들어간다 (10/16 사용자: 날짜는 치지 말고 달력에서 클릭)"""
    import calendar
    from datetime import date
    f, fb = ("Malgun Gothic", 8), ("Malgun Gothic", 9, "bold")
    try:
        d0 = date.fromisoformat(var.get())
    except ValueError:
        d0 = date.today()
    shown = [d0.year, d0.month]
    box = tk.Frame(parent, bg=bg)
    head = tk.Frame(box, bg=bg)
    head.pack(fill="x")
    title = tk.Label(head, bg=bg, font=fb)
    days = tk.Frame(box, bg=bg)
    days.pack()

    def move(step):
        y, m = shown[0], shown[1] + step
        if m < 1:
            y, m = y - 1, 12
        elif m > 12:
            y, m = y + 1, 1
        shown[:] = [y, m]
        draw()

    def pick(iso):
        var.set(iso)
        draw()
        if on_pick:
            on_pick(iso)

    def draw():
        for w in days.winfo_children():
            w.destroy()
        y, m = shown
        title.config(text="%d년 %d월" % (y, m))
        for i, d in enumerate("일월화수목금토"):           # 일요일부터 — 우리 달력 모양
            tk.Label(days, text=d, bg=bg, font=f, width=3,
                     fg="#c0392b" if i == 0 else "#1b6fb5" if i == 6 else "#8a7a68").grid(row=0, column=i)
        sel, today = var.get(), date.today().isoformat()
        for r, week in enumerate(calendar.Calendar(firstweekday=6).monthdayscalendar(y, m), start=1):
            for c, d in enumerate(week):
                if not d:
                    continue
                iso = "%04d-%02d-%02d" % (y, m, d)
                on = iso == sel
                tk.Button(days, text=str(d), width=3, relief="flat", bd=0, font=f, cursor="hand2",
                          bg="#c2417a" if on else "#fde7f0" if iso == today else "white",
                          fg="white" if on else "#c0392b" if c == 0 else "#1b6fb5" if c == 6 else "#3b2f25",
                          activebackground="#f4c2d7",
                          command=lambda iso=iso: pick(iso)).grid(row=r, column=c, padx=1, pady=1)
    tk.Button(head, text="◀", relief="flat", bd=0, bg=bg, font=f, cursor="hand2", command=lambda: move(-1)).pack(side="left", padx=4)
    tk.Button(head, text="▶", relief="flat", bd=0, bg=bg, font=f, cursor="hand2", command=lambda: move(1)).pack(side="right", padx=4)
    title.pack(side="left", expand=True)
    draw()
    return box


class Widget:
    def __init__(self):
        st = load_state()
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        sw = self.root.winfo_screenwidth()
        self.root.geometry("+%d+%d" % (st.get("x", sw - 470), st.get("y", 12)))
        self.prewarm = st.get("prewarm", False)   # 기본 끔 — 누르기 전에 창이 뜨면 «안 누른 문서등록대장이 켜진다»로 보인다 (2026-10-23)
        self.locks = {"neis": threading.Lock(), "edufine": threading.Lock(), "inspect": threading.Lock(),
                      "kw": threading.Lock()}     # 키워드 알림은 에듀파인 잠금을 안 잡는다 — 단추를 막지 않게
        self.busy = None
        self.note = ("", INK)
        self.dragging = False
        self.ticks = 0
        self.root.report_callback_exception = lambda *a: log_line("ERROR  " + " ".join(str(x) for x in a[:2]))
        k = _kernel32()
        self.ev_show = k.CreateEventW(None, False, False, SHOW_EVENT)   # 자동 리셋
        self.ev_ack = k.CreateEventW(None, False, False, ACK_EVENT)

        fr = tk.Frame(self.root, bg=BG, highlightbackground=LINE, highlightthickness=1)
        fr.pack()
        grip = tk.Label(fr, text="⋮", bg=BG, fg="#b5a593", font=("Malgun Gothic", 12), cursor="fleur", padx=4)
        grip.pack(side="left", fill="y")
        self.buttons = {}
        for text, site, cmd, color in BTNS:
            b = tk.Label(fr, text=text, bg=BG, fg=color, font=("Malgun Gothic", 10, "bold"), padx=9, pady=6, cursor="hand2")
            b.pack(side="left")
            b.bind("<Button-1>", lambda e, s=site, c=cmd, t=text: self.click(s, c, t))
            b.bind("<Enter>", lambda e, w=b: w.configure(bg="#f3e9da"))
            b.bind("<Leave>", lambda e, w=b: w.configure(bg=BG))
            self.buttons[text] = b
        # 키워드 알림 «AI 2 · 연수 1» — [문서등록대장] 바로 옆
        self.kw_rows, self.kw_labels, self.kw_ok, self.kw_counted = [], {}, False, set()
        self.kw_seen = set(st.get("kw_seen", []))
        self.kw_based = set(st.get("kw_based", []))
        self.kwbox = tk.Frame(fr, bg=BG)
        self.kwbox.pack(side="left", fill="y", after=self.buttons["문서등록대장"])
        self.kwbox.bind("<Button-3>", self.menu)
        self.kw_build()
        self.status = tk.Label(fr, text="", bg=BG, fg="#8a7a68", font=("Malgun Gothic", 9), padx=6)
        self.spacer = tk.Label(fr, text=" ", bg=BG, font=("Malgun Gothic", 12), padx=4)   # 왼쪽 ⋮ 와 같은 폭 → 좌우 대칭
        self.spacer.pack(side="left", fill="y")
        for w in (fr, grip):
            w.bind("<ButtonPress-1>", self.press)
            w.bind("<B1-Motion>", self.drag)
            w.bind("<ButtonRelease-1>", self.release)
        for w in (fr, grip, self.status, *self.buttons.values()):
            w.bind("<Button-3>", self.menu)

        self.m = tk.Menu(self.root, tearoff=0, font=("Malgun Gothic", 9))
        self.m.add_command(label="인증서 설정 (처음 한 번)", command=self.open_setup)
        self.prewarm_var = tk.BooleanVar(value=self.prewarm)
        self.m.add_checkbutton(label="미리 열어두기 (빠른 클릭)", variable=self.prewarm_var, command=self.toggle_prewarm)
        self.m.add_command(label="지금 미리 열어두기", command=lambda: self.warm_all(True))
        self.m.add_separator()
        self.m.add_command(label="알림 키워드 바꾸기…", command=self.kw_edit)
        self.m.add_separator()
        self.m.add_command(label="위젯용 크롬 창 닫기", command=self.close_chrome)
        self.m.add_command(label="위젯 끄기", command=self.root.destroy)

    # ── 끌기 ──
    def press(self, e):
        self.dragging = True
        self.sx, self.sy = e.x_root, e.y_root
        self.wx, self.wy = self.root.winfo_x(), self.root.winfo_y()

    def drag(self, e):
        self.root.geometry("+%d+%d" % (self.wx + e.x_root - self.sx, self.wy + e.y_root - self.sy))

    def release(self, e):
        self.dragging = False
        self.keep_visible()                      # 화면 밖으로 끌어 놓았으면 안으로 되돌린 뒤 저장
        save_state(x=self.root.winfo_x(), y=self.root.winfo_y())

    # ── 안 보이게 되지 않게 ──
    def hwnd(self):
        try:
            return int(self.root.wm_frame(), 16)
        except Exception:
            return 0

    def keep_visible(self, raise_=False):
        """최소화·숨김이면 다시 보이게, 화면 밖이면 안으로, 맨 위(topmost)가 풀렸으면 다시. raise_=True 면 맨 앞으로 꺼낸다.
        저장해 둔 자리는 바꾸지 않는다 — 프로젝터를 잠깐 뺀 것 때문에 선생님이 정한 자리를 잃지 않게 (끌어서 놓을 때만 저장)."""
        try:
            u = ctypes.windll.user32
            h = self.hwnd()
            if self.root.state() != "normal" or (h and (not u.IsWindowVisible(h) or u.IsIconic(h))):
                self.root.deiconify()
                log_line("widget  숨어 있던 위젯을 다시 보이게 함 (state=%s)" % self.root.state())
            self.root.update_idletasks()
            x, y = self.root.winfo_x(), self.root.winfo_y()
            nx, ny = fit_on_screen(x, y, self.root.winfo_width(), self.root.winfo_height())
            if (nx, ny) != (x, y):
                self.root.geometry("+%d+%d" % (nx, ny))
                log_line("widget  화면 밖(%d,%d) → 안(%d,%d)으로 옮김" % (x, y, nx, ny))
            if h and (raise_ or not (u.GetWindowLongW(h, -20) & 0x8)):    # -20 = GWL_EXSTYLE, 8 = WS_EX_TOPMOST
                self.root.attributes("-topmost", True)
                u.SetWindowPos(wt.HWND(h), wt.HWND(-1), 0, 0, 0, 0, 0x0013)   # HWND_TOPMOST · NOSIZE|NOMOVE|NOACTIVATE
        except Exception as e:
            log_line("widget  keep_visible 오류 %r" % e)

    def come_back(self):
        """바로가기를 또 눌렀다 — 숨었든 화면 밖이든 앞으로 꺼내고 «여기 있어요» 라고 알린다."""
        self.keep_visible(raise_=True)
        self.say("여기 있어요!", "#2f7d4f", 3000)
        log_line("widget  바로가기를 다시 눌러 앞으로 꺼냄")

    def menu(self, e):
        self.m.tk_popup(e.x_root, e.y_root)

    # ── 말풍선 ──
    def show_status(self, text, color):
        """상태 글자는 있을 때만 막대에 붙인다 (없을 땐 빼서 단추만 남게)."""
        if text:
            self.status.configure(text=text, fg=color)
            if not self.status.winfo_ismapped():
                self.status.pack(side="left", before=self.spacer)
        else:
            self.status.configure(text="")
            self.status.pack_forget()

    def say(self, text, color=INK, ms=4000):
        self.show_status(text, color)
        self.root.after(ms, lambda: self.show_status("", color) if self.status.cget("text") == text else None)

    def tick(self):
        if self.busy:
            dots = "." * (int(time.time() * 2) % 3 + 1)
            self.show_status(self.busy + dots, "#8a7a68")
        k = ctypes.windll.kernel32
        if self.ev_show and k.WaitForSingleObject(wt.HANDLE(self.ev_show), 0) == 0:
            self.come_back()
            k.SetEvent(wt.HANDLE(self.ev_ack))
        self.ticks += 1
        if self.ticks % GUARD_EVERY == 0 and not self.dragging:
            self.keep_visible()
        self.root.after(400, self.tick)

    # ── 엔진 부르기 ──
    def run(self, site, cmd, extra=(), what=None, on_step=None, out=None):
        t0 = time.time()
        seen, last = [], ""
        with self.locks["kw" if cmd == "kw" else site]:
            p = subprocess.Popen([str(PY), "-X", "utf8", str(ENGINE), site, cmd, *extra], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                 env=ENV, cwd=str(HERE), creationflags=NO_WINDOW)
            try:
                ctypes.windll.user32.AllowSetForegroundWindow(p.pid)   # 클릭을 받은 건 위젯 — 창 꺼낼 권한을 넘긴다
            except Exception:
                pass
            for line in p.stdout:
                line = line.strip()
                seen.append(line)
                if line.startswith("STEP ") and on_step:
                    on_step(line[5:].split("  (")[0])
                elif line.startswith(("READY", "FAIL", "CLOSED")):
                    last = line
            p.wait()
        if out is not None:
            out.extend(seen)
        log(what or "%s %s" % (site, cmd), seen, t0)
        return last

    def click(self, site, cmd, text):
        if self.busy:
            return
        if not configured():
            self.say("먼저 오른쪽 클릭 → 인증서 설정", "#c0392b", 6000)
            return
        if site == "inspect":
            self.inspect_check()
            return
        if site == "bokmu":
            self.bokmu_form()
            return
        self.busy = text + " 여는 중"

        def fn():
            try:
                last = self.run(site, cmd, what="click " + text, on_step=lambda s: setattr(self, "busy", s))
            finally:
                self.busy = None
            if last.startswith("READY"):
                self.root.after(0, self.say, "짠! 열렸어요", "#2f7d4f")
                if site == "edufine" and time.time() - getattr(self, "kw_at", 0) > 120:
                    threading.Thread(target=self.kw_check, daemon=True).start()   # 방금 로그인했으면 바로 숫자를 채운다
            else:
                self.root.after(0, self.say, "앗, 실패: " + (last[5:] or "알 수 없는 오류"), "#c0392b", 10000)
        threading.Thread(target=fn, daemon=True).start()

    # ── 검수 (물품 검사검수) ──
    def run_inspect(self, go):
        """edufine_inspect.py 를 돌려 RESULT_JSON 을 돌려준다. 자기 크롬(chrome_profile_edufine)을 띄우므로 창이 보인다."""
        t0 = time.time()
        args = [str(PY), "-X", "utf8", str(INSPECT)] + (["--go"] if go else [])
        with self.locks["inspect"]:
            p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=ENV, cwd=str(INSPECT.parent), creationflags=NO_WINDOW, timeout=900)
        lines = (p.stdout or "").splitlines() + (p.stderr or "").splitlines()
        res = next((ln[12:] for ln in reversed(lines) if ln.startswith("RESULT_JSON=")), "")
        log("inspect" + (" --go" if go else ""), ["READY " + res[:80] if res else "FAIL " + " ".join(lines[-3:])[:120]], t0)
        try:
            return json.loads(res)
        except Exception:
            return None

    def inspect_check(self):
        self.busy = "검수 대기 조회 중"

        def fn():
            try:
                r = self.run_inspect(False)
            finally:
                self.busy = None
            if r is None:
                self.root.after(0, self.say, "앗, 검수 목록을 못 읽었어요 (widget.log 참고)", "#c0392b", 10000)
                return
            pend = r.get("대기", [])
            if not pend:
                self.root.after(0, self.say, "검수 대기 0건 — 할 게 없어요", "#2f7d4f", 6000)
                return
            text = "검수 대기 %d건\n\n" % len(pend) + "\n".join(
                "• %s  %s  (요청 %s · 완료요구 %s)" % (x.get("계약번호", ""), x.get("계약명", ""), x.get("요청일자", ""), x.get("완료요구일", ""))
                for x in pend) + "\n\n[등록하기]를 누르면 위 건을 모두 검사검수 등록합니다. 되돌리기 어렵습니다."
            self.root.after(0, self.confirm, text, "등록하기", self.inspect_go)
        threading.Thread(target=fn, daemon=True).start()

    def inspect_go(self):
        self.busy = "검수 등록 중"

        def fn():
            try:
                r = self.run_inspect(True)
            finally:
                self.busy = None
            if r is None:
                self.root.after(0, self.say, "앗, 검수 등록 결과를 못 받았어요 (widget.log 참고)", "#c0392b", 10000)
                return
            done = r.get("처리", [])
            ok = sum(1 for x in done if x.get("성공"))
            bad = [x for x in done if not x.get("성공")]
            msg = "검수 등록 끝 — 성공 %d건" % ok + ("\n실패 %d건:\n" % len(bad) + "\n".join("• %s %s" % (x.get("계약번호", ""), x.get("오류", "")[:80]) for x in bad) if bad else "")
            self.root.after(0, self.info, msg)
        threading.Thread(target=fn, daemon=True).start()

    # ── 복무 (근무상황 상신) ──
    def bokmu_form(self):
        c = cfg()
        now = round5(datetime.now().strftime("%H:%M"))
        end_default = c.get("work_end") or "16:20"
        tip, fr = self.popup("복무 상신 — 고르고 [상신]을 누르면 나이스에 승인요청까지 올립니다")
        g = tk.Frame(fr, bg=BG)
        g.pack(padx=12, pady=(0, 6), anchor="w")
        kind = tk.StringVar(value="조퇴")
        v_date = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        v_start = tk.StringVar(value=now)
        v_end = tk.StringVar(value=end_default)
        v_reason = tk.StringVar(value="")
        v_contact = tk.StringVar(value=c.get("contact", ""))
        v_line = tk.StringVar(value=c.get("approval_line", ""))
        v_child = tk.StringVar(value=c.get("child", ""))
        f = ("Malgun Gothic", 9)

        def row(r, label, var, width=12):
            tk.Label(g, text=label, bg=BG, fg=INK, font=f).grid(row=r, column=0, sticky="w", pady=2)
            e = tk.Entry(g, textvariable=var, font=f, width=width)
            e.grid(row=r, column=1, sticky="w", padx=(8, 0), pady=2)
            return e
        tk.Label(g, text="종류", bg=BG, fg=INK, font=f).grid(row=0, column=0, sticky="w", pady=2)
        kinds = tk.Frame(g, bg=BG)
        kinds.grid(row=0, column=1, sticky="w", padx=(8, 0))
        for i, k in enumerate(BOKMU_TYPES):      # 한 줄에 셋 — 한 줄로 늘어놓으면 창 밖으로 나간다
            tk.Radiobutton(kinds, text=k, variable=kind, value=k, bg=BG, font=f, activebackground=BG, width=7, anchor="w").grid(row=i // 3, column=i % 3, sticky="w")
        # 날짜 — 치지 않고 단추를 눌러 달력에서 고른다
        tk.Label(g, text="날짜", bg=BG, fg=INK, font=f).grid(row=1, column=0, sticky="nw", pady=2)
        df = tk.Frame(g, bg=BG)
        df.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=2)
        db = tk.Button(df, text=date_label(v_date.get()), font=f, relief="groove", bg="white", cursor="hand2", anchor="w")
        db.pack(anchor="w")
        cal = {"box": None}

        def picked(iso):
            db.config(text=date_label(iso))
            toggle_cal()

        def toggle_cal():
            if cal["box"]:
                cal["box"].destroy(); cal["box"] = None
            else:
                cal["box"] = date_picker(df, v_date, BG, picked)
                cal["box"].pack(anchor="w", pady=(4, 2))
            self.place_tip(tip)                    # 크기가 바뀌었으니 다시 가운데로
        db.config(command=toggle_cal)
        row(2, "시작", v_start, 7)
        row(3, "종료", v_end, 7)
        e_reason = row(4, "사유", v_reason, 30)
        row(5, "연락처", v_contact, 16)
        row(6, "결재선", v_line, 24)
        row(7, "자녀", v_child, 12)
        hint = tk.Label(g, text="조퇴 종료 = 설정의 퇴근 시각 %s · 지각 시작 = 출근 시각 %s · 5분 단위\n자녀 = 육아시간일 때만 적어요 (자녀가 한 명이면 비워 둬도 돼요)\n결재선 = 나이스 «개인결재선»에 이름 붙여 저장해 둔 그 이름 (없으면 나이스에서 먼저 만들어 두세요)" % (end_default, c.get("work_start") or "08:40"),
                        bg=BG, fg="#8a7a68", font=("Malgun Gothic", 8), justify="left", wraplength=420)
        hint.grid(row=8, column=0, columnspan=2, sticky="w", pady=(2, 0))

        def on_kind(*_):
            k = kind.get()
            if k in ("조퇴", "병조퇴"):
                v_start.set(round5(datetime.now().strftime("%H:%M"))); v_end.set(end_default)
            elif k == "육아시간":                # 보통 퇴근 전 2시간 (하루 최대 2시간)
                e = datetime.strptime(end_default, "%H:%M"); v_start.set((e - timedelta(hours=2)).strftime("%H:%M")); v_end.set(end_default)
            elif k in ("외출", "병외출"):
                t = datetime.now(); v_start.set(round5(t.strftime("%H:%M"))); v_end.set(round5((t + timedelta(hours=1)).strftime("%H:%M")))
            else:
                v_start.set(c.get("work_start") or "08:40"); v_end.set(round5(datetime.now().strftime("%H:%M")))
        kind.trace_add("write", on_kind)
        e_reason.focus_set()
        btns = tk.Frame(fr, bg=BG)
        btns.pack(pady=(0, 10))
        tk.Button(btns, text="상신", font=("Malgun Gothic", 9, "bold"), bg="#c2417a", fg="white", relief="flat", padx=12,
                  command=lambda: self.bokmu_submit(tip, kind.get(), v_date.get().strip(), v_start.get().strip(), v_end.get().strip(), v_reason.get().strip(), v_contact.get().strip(), v_line.get().strip(), v_child.get().strip())).pack(side="left", padx=4)
        tk.Button(btns, text="닫기", font=f, relief="flat", padx=10, command=tip.destroy).pack(side="left", padx=4)

    def bokmu_submit(self, tip, kind, d, start, end, reason, contact, line, child=""):
        for hm in (start, end):
            if not re.fullmatch(r"\d{1,2}:\d{2}", hm):
                self.say("시각은 15:30 처럼 적어 주세요", "#c0392b", 5000); return
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            self.say("날짜는 2026-10-16 처럼 적어 주세요", "#c0392b", 5000); return
        if not reason:
            self.say("사유를 적어 주세요", "#c0392b", 5000); return
        if not re.fullmatch(r"[\d-]{9,14}", contact):
            self.say("연락처를 010-1234-5678 처럼 적어 주세요 (나이스가 요구해요)", "#c0392b", 6000); return
        if not line:
            self.say("결재선 이름을 적어 주세요 (나이스 개인결재선에 저장한 이름)", "#c0392b", 7000); return
        tip.destroy()
        self.busy = "복무 상신 중"
        c = cfg()
        if c.get("contact") != contact or c.get("approval_line") != line or (child and c.get("child") != child):  # 다음부터 기본값으로
            try:
                c["contact"], c["approval_line"] = contact, line
                if child:
                    c["child"] = child
                CONFIG.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
        args = [str(PY), "-X", "utf8", str(BOKMU), "--type", kind, "--date", d, "--start", round5(start), "--end", round5(end),
                "--reason", reason, "--contact", contact, "--approval-line", line]
        if kind == "육아시간" and child:
            args += ["--child", child]

        def fn():
            t0 = time.time()
            try:
                with self.locks["neis"]:        # 나이스 크롬 프로필을 쓰는 동안 위젯의 나이스 데우기와 겹치지 않게
                    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       env=ENV, cwd=str(BOKMU.parent), creationflags=NO_WINDOW, timeout=900)
                lines = [ln for ln in ((p.stdout or "") + "\n" + (p.stderr or "")).splitlines() if ln.strip()]
                ok = p.returncode == 0 and any("상신 완료" in ln for ln in lines)
                log("bokmu %s %s %s~%s" % (kind, d, start, end), ["READY" if ok else "FAIL " + " / ".join(lines[-3:])[:200]], t0)
            except Exception as e:
                ok, lines = False, [str(e)]
            finally:
                self.busy = None
            if ok:
                self.root.after(0, self.info, "상신 완료 — %s %s %s~%s\n사유: %s\n\n나이스 개인근무상황관리에서 한 번 확인하세요." % (kind, d, start, end, reason))
            else:
                self.root.after(0, self.info, "앗, 상신이 안 됐어요.\n\n" + "\n".join(lines[-4:])[:500] + "\n\n(크롬 창이 남아 있으면 거기서 직접 마무리할 수 있어요)")
        threading.Thread(target=fn, daemon=True).start()

    # ── 작은 창 ──
    def popup(self, text):
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        fr = tk.Frame(tip, bg=BG, highlightbackground=LINE, highlightthickness=2)
        fr.pack()
        tk.Label(fr, text=text, font=("Malgun Gothic", 9), bg=BG, fg=INK, wraplength=420, justify="left", padx=12, pady=10).pack(anchor="w")
        self.place_tip(tip)
        tip.after(30, lambda: tip.winfo_exists() and self.place_tip(tip))   # 단추·입력칸이 다 붙은 뒤 한 번 더
        return tip, fr

    def place_tip(self, tip):
        """작은 창은 위젯 가운데 바로 아래 (한쪽으로 치우치지 않게). 밑에 자리가 없으면 위젯 위로."""
        tip.update_idletasks()
        w, h = tip.winfo_reqwidth(), tip.winfo_reqheight()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = min(max(0, self.root.winfo_x() + self.root.winfo_width() // 2 - w // 2), sw - w)
        y = self.root.winfo_y() + self.root.winfo_height() + 6
        if y + h > sh - 56:
            y = max(0, self.root.winfo_y() - h - 6)
        tip.geometry("+%d+%d" % (x, y))

    def confirm(self, text, ok_label, on_ok):
        tip, fr = self.popup(text)
        row = tk.Frame(fr, bg=BG)
        row.pack(pady=(0, 10))
        tk.Button(row, text=ok_label, font=("Malgun Gothic", 9, "bold"), bg="#e5484d", fg="white", relief="flat", padx=10,
                  command=lambda: (tip.destroy(), on_ok())).pack(side="left", padx=4)
        tk.Button(row, text="닫기", font=("Malgun Gothic", 9), relief="flat", padx=10, command=tip.destroy).pack(side="left", padx=4)

    def info(self, text):
        tip, fr = self.popup(text)
        tk.Button(fr, text="확인", font=("Malgun Gothic", 9), relief="flat", command=tip.destroy).pack(pady=(0, 10))

    # ── 미리 열어두기 ──
    def warm(self, site, launch):
        if not configured() or not self.locks[site].acquire(blocking=False):
            return
        self.locks[site].release()
        self.run(site, "warm", ["--launch"] if launch else [], what="warm %s%s" % (site, " --launch" if launch else ""))

    def warm_all(self, launch):
        threading.Thread(target=self.warm, args=("neis", launch), daemon=True).start()
        threading.Thread(target=lambda: (self.warm("edufine", launch), self.kw_check()), daemon=True).start()

    def loop_warm(self):
        if self.prewarm and not self.busy:
            self.warm_all(False)
        elif not self.busy:
            threading.Thread(target=self.kw_check, daemon=True).start()   # 미리 열어두기를 꺼 놨어도 위젯 크롬이 떠 있으면 센다
        self.root.after(WARM_EVERY, self.loop_warm)

    def loop_relaunch(self):
        """닫힌 크롬을 다시 데운다 — 1분마다 포트만 보고, 없을 때만 warm --launch."""
        if self.prewarm and not self.busy and configured():
            for site, port in PORTS.items():
                if not port_alive(port):
                    threading.Thread(target=self.warm, args=(site, True), daemon=True).start()
        self.root.after(RELAUNCH_EVERY, self.loop_relaunch)

    def toggle_prewarm(self):
        self.prewarm = bool(self.prewarm_var.get())
        save_state(prewarm=self.prewarm)
        self.say("미리 열어둘게요" if self.prewarm else "미리 안 열어요")
        if self.prewarm:
            self.warm_all(True)

    # ── 키워드 알림 (문서등록대장 제목) ──
    def keywords(self):
        kws = cfg().get("alert_keywords")
        return DEFAULT_KEYWORDS[:] if kws is None else [k for k in kws if isinstance(k, str) and len(k) >= 2][:3]

    def kw_build(self):
        """키워드마다 작은 글자 하나. 아직 한 번도 못 셌으면 «AI ·» (에듀파인이 열려 있어야 센다)."""
        for w in self.kwbox.winfo_children():
            w.destroy()
        self.kw_labels = {}
        for kw in self.keywords():
            lb = tk.Label(self.kwbox, text=kw + " ·", bg=BG, fg=KW_NONE, font=("Malgun Gothic", 9, "bold"), padx=3, pady=6, cursor="hand2")
            lb.pack(side="left")
            lb.bind("<Button-1>", lambda e, k=kw: self.kw_click(k))
            lb.bind("<Button-3>", self.menu)
            lb.bind("<Enter>", lambda e, w=lb: w.configure(bg="#f3e9da"))
            lb.bind("<Leave>", lambda e, w=lb: w.configure(bg=BG))
            self.kw_labels[kw] = lb
        self.kw_paint()

    def kw_new(self, kw):
        return [r for r in self.kw_rows if r["kw"] == kw and r["id"] not in self.kw_seen]

    def kw_paint(self):
        for kw, lb in self.kw_labels.items():
            if not self.kw_ok or kw not in self.kw_counted:     # 아직 못 센 키워드 (방금 더한 것 포함)
                lb.configure(text=kw + " ·", fg=KW_NONE)
                continue
            n = len(self.kw_new(kw))
            lb.configure(text="%s %d" % (kw, n), fg=KW_NEW if n else KW_NONE)

    def kw_check(self):
        """엔진 `edufine kw` — 위젯 크롬이 떠 있고 로그인돼 있을 때만 센다(띄우지도·로그인하지도 않는다)."""
        if not configured() or not self.keywords() or not port_alive(PORTS["edufine"]):
            return
        if self.locks["edufine"].locked() or self.locks["kw"].locked():
            return                                   # 단추를 눌러 여는 중이거나 이미 세는 중 — 다음 차례에
        out, kws = [], self.keywords()
        self.run("edufine", "kw", what="kw", out=out)
        if not any(ln.startswith("KWOK") for ln in out):
            return                                   # KWSKIP·KWFAIL — 숫자는 그대로 둔다
        rows = []
        for ln in out:
            if ln.startswith("KW "):
                f = ln[3:].split("|", 5)
                if len(f) == 6:
                    rows.append(dict(zip(("id", "date", "from", "kw", "due", "title"), f)))
        self.kw_at = time.time()
        try:
            self.root.after(0, self.kw_apply, rows, kws)
        except Exception:
            pass                                     # 세는 동안 위젯을 껐다

    def kw_apply(self, rows, kws=None):
        today = datetime.now().strftime("%Y-%m-%d")
        kws = kws or self.keywords()
        for kw in kws:
            if kw not in self.kw_based:              # 처음 보는 키워드 — 어제까지 것은 본 것으로 치고 오늘 것만 새로
                self.kw_seen |= {r["id"] for r in rows if r["kw"] == kw and r["date"] < today}
                self.kw_based.add(kw)
        self.kw_rows, self.kw_ok, self.kw_counted = rows, True, set(kws)
        self.kw_save()
        self.kw_paint()

    def kw_save(self):
        live = {r["id"] for r in self.kw_rows}
        keep = [i for i in self.kw_seen if i in live] + [i for i in self.kw_seen if i not in live]
        self.kw_seen = set(keep[:1000])
        save_state(kw_seen=sorted(self.kw_seen), kw_based=sorted(self.kw_based))

    def kw_click(self, kw):
        if self.busy:
            return
        rows = [r for r in self.kw_rows if r["kw"] == kw]
        if not self.kw_ok or kw not in self.kw_counted:
            self.say("에듀파인을 한 번 열면 5분마다 세요", INK, 5000)
            return
        if not rows:
            self.click("edufine", "open", "문서등록대장")
            return
        self.kw_list(kw, rows)

    def kw_list(self, kw, rows):
        """목록 창 — 한 건 = NEW 딱지 + 굵은 제목 / 회색 «받은 날 · 마감 D-n · 보낸 곳». 새 것 먼저."""
        from datetime import date
        old = getattr(self, "kw_tip", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        new_ids = {r["id"] for r in self.kw_new(kw)}
        rows = sorted(rows, key=lambda r: r["date"], reverse=True)
        rows = sorted(rows, key=lambda r: r["id"] not in new_ids)
        shown = rows[:8]                             # 화면 밖으로 안 넘치게 8건까지 — 나머지는 «외 N건»
        tip = tk.Toplevel(self.root)
        self.kw_tip = tip
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        fr = tk.Frame(tip, bg=BG, highlightbackground=LINE, highlightthickness=2)
        fr.pack()
        head = "«%s» 들어간 공문 — 새 것 %d건 (최근 7일, 모두 %d건)" % (kw, len(new_ids), len(rows))
        tk.Label(fr, text=head, font=("Malgun Gothic", 9, "bold"), bg=BG, fg=INK, padx=12, pady=8).pack(anchor="w")
        today = date.today()
        for i, r in enumerate(shown):
            if i:
                tk.Frame(fr, bg=LINE, height=1).pack(fill="x", padx=12)
            box = tk.Frame(fr, bg=BG, padx=12, pady=5)
            box.pack(fill="x")
            top = tk.Frame(box, bg=BG)
            top.pack(fill="x")
            if r["id"] in new_ids:
                tk.Label(top, text="NEW", bg=KW_NEW, fg="white", font=("Malgun Gothic", 7, "bold"), padx=3).pack(side="left", anchor="n", padx=(0, 6), pady=2)
            tk.Label(top, text=r["title"], bg=BG, fg=INK, font=("Malgun Gothic", 10, "bold"), wraplength=440, justify="left").pack(side="left", anchor="w")
            sub = tk.Frame(box, bg=BG)
            sub.pack(fill="x")
            g = {"bg": BG, "fg": "#8a7a68", "font": ("Malgun Gothic", 8)}
            tk.Label(sub, text="%s 받음" % r["date"][5:].replace("-", "/"), **g).pack(side="left")
            if r["due"]:
                try:
                    left = (date.fromisoformat(r["due"]) - today).days
                    d = "마감 %s (%s)" % (r["due"][5:].replace("-", "/"), "오늘" if left == 0 else "D-%d" % left)
                    tk.Label(sub, text=" · ", **g).pack(side="left")
                    tk.Label(sub, text=d, bg=BG, fg="#c0392b" if left <= 3 else "#8a7a68",
                             font=("Malgun Gothic", 8, "bold" if left <= 3 else "normal")).pack(side="left")
                except ValueError:
                    pass
            if r["from"]:
                tk.Label(sub, text=" · " + r["from"][:30], **g).pack(side="left")
        if len(rows) > len(shown):
            tk.Label(fr, text="… 외 %d건은 문서등록대장에서" % (len(rows) - len(shown)), bg=BG, fg="#8a7a68",
                     font=("Malgun Gothic", 8), padx=12).pack(anchor="w")
        row = tk.Frame(fr, bg=BG)
        row.pack(pady=(8, 10))

        def seen_all():
            self.kw_seen |= {r["id"] for r in rows}
            self.kw_save()
            self.kw_paint()
            tip.destroy()

        def open_list():
            tip.destroy()
            self.click("edufine", "open", "문서등록대장")
        tk.Button(row, text="다 봤어요", font=("Malgun Gothic", 9, "bold"), bg=KW_NEW, fg="white", relief="flat", padx=10,
                  command=seen_all).pack(side="left", padx=4)
        tk.Button(row, text="문서등록대장 열기", font=("Malgun Gothic", 9), relief="flat", padx=10, command=open_list).pack(side="left", padx=4)
        tk.Button(row, text="닫기", font=("Malgun Gothic", 9), relief="flat", padx=10, command=tip.destroy).pack(side="left", padx=4)
        self.place_tip(tip)
        tip.after(30, lambda: tip.winfo_exists() and self.place_tip(tip))

    def kw_edit(self):
        """알림 키워드 바꾸기 — 쉼표로 여러 개(최대 3개), 한 글자는 안 된다(에듀파인 화면도 1자 검색은 막는다). 비우면 알림 끔."""
        tip, fr = self.popup("문서등록대장 제목에 이 낱말이 들어간 공문이 오면 알려 드려요.\n"
                             "쉼표로 여러 개 (최대 3개, 두 글자 이상). 다 지우면 알림을 꺼요.")
        var = tk.StringVar(value=", ".join(self.keywords()))
        ent = tk.Entry(fr, textvariable=var, font=("Malgun Gothic", 10), width=30)
        ent.pack(padx=12, pady=(0, 6))
        ent.focus_set()
        msg = tk.Label(fr, text="", bg=BG, fg="#c0392b", font=("Malgun Gothic", 8))
        msg.pack()
        row = tk.Frame(fr, bg=BG)
        row.pack(pady=(4, 10))

        def save():
            kws, bad = [], []
            for k in var.get().replace("，", ",").split(","):
                k = " ".join(k.split())
                if k and k not in kws:
                    (kws if len(k) >= 2 and "|" not in k else bad).append(k)
            if bad:
                msg.configure(text="두 글자 이상만 돼요 (| 는 못 써요): " + ", ".join(bad))
                return
            if len(kws) > 3:
                msg.configure(text="최대 3개까지예요")
                return
            try:
                c = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
                c["alert_keywords"] = kws
                BASE.mkdir(parents=True, exist_ok=True)
                tmp = CONFIG.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, CONFIG)
            except Exception as e:
                msg.configure(text="저장 못 했어요: %s" % e)
                return
            tip.destroy()
            self.kw_rows = [r for r in self.kw_rows if r["kw"] in kws]
            self.kw_build()
            self.say("키워드: " + (", ".join(kws) if kws else "끔"), "#2f7d4f")
            threading.Thread(target=self.kw_check, daemon=True).start()
        ent.bind("<Return>", lambda e: save())
        tk.Button(row, text="저장", font=("Malgun Gothic", 9, "bold"), bg="#2f7d4f", fg="white", relief="flat", padx=10,
                  command=save).pack(side="left", padx=4)
        tk.Button(row, text="닫기", font=("Malgun Gothic", 9), relief="flat", padx=10, command=tip.destroy).pack(side="left", padx=4)
        self.place_tip(tip)

    # ── 설정·닫기 ──
    def open_setup(self):
        # 마우스로 고르는 설정 창 (클로드 없이 쓰는 선생님도 같은 창). 검은 창판(바로가기_설정.py)은 클로드 지시서용으로 남겨 둔다
        subprocess.Popen([str(PY.with_name("pythonw.exe")), str(HERE / "바로가기_설정창.pyw")], cwd=str(HERE), env=ENV)
        self.say("설정 창에서 마쳐 주세요", INK, 8000)

    def close_chrome(self):
        def fn():
            for site in ("neis", "edufine"):
                self.run(site, "close", what="close " + site)
            self.root.after(0, self.say, "닫았어요")
        threading.Thread(target=fn, daemon=True).start()

    def mainloop(self):
        self.root.after(200, self.keep_visible)      # 저장해 둔 자리가 지금 화면 밖이면 바로 안으로 (크기가 잡힌 뒤)
        self.tick()
        self.root.after(WARM_EVERY, self.loop_warm)
        self.root.after(RELAUNCH_EVERY, self.loop_relaunch)
        if not configured():
            self.root.after(800, lambda: self.say("오른쪽 클릭 → 인증서 설정부터 해 주세요", "#c0392b", 15000))
        elif self.prewarm:
            self.root.after(1500, lambda: self.warm_all(True))
        self.root.mainloop()


def breakaway():
    """클로드(코드 화면)가 띄운 명령은 «잡(job)»으로 묶여서, 클로드 쪽 프로세스가 끝나거나 죽으면 같이 죽는다
    (10/16 엔드투엔드 실측: 클로드 프로세스를 끊자 위젯도 사라짐). 잡 안에서 시작됐으면 잡 밖으로 나를 다시 띄우고 끝낸다."""
    if "--unjobbed" in sys.argv:
        return False
    try:
        k = ctypes.windll.kernel32
        injob = ctypes.c_int(0)
        if not k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(injob)) or not injob.value:
            return False
        flags = 0x01000000 | 0x00000008 | 0x00000200          # CREATE_BREAKAWAY_FROM_JOB | DETACHED | NEW_PROCESS_GROUP
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--unjobbed"], cwd=str(HERE),
                         creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False          # 잡이 breakaway 를 안 허용하면 그냥 이대로 돈다


if __name__ == "__main__":
    if breakaway():
        sys.exit(0)
    if single_instance():      # 이미 떠 있다 → 그 위젯을 앞으로 꺼내고 나는 끝
        sys.exit(0)
    Widget().mainloop()
