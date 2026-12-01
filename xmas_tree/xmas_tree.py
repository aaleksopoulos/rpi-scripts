#!/usr/bin/env python3
"""Εφέ φωτισμού και έλεγχος για το 3D RGB Xmas Tree της The Pi Hut (25 LEDs).

Χρειάζεται το tree.py της The Pi Hut στον ίδιο φάκελο (δες README.md).
"""
import argparse
import colorsys
import datetime as dt
import itertools
import json
import math
import random
import signal
import sys
import threading
import time
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
MAP_FILE = HERE / "led_map.json"

LED_COUNT = 25
STAR_INDEX = 3
# Το tree.py στέλνει τη φωτεινότητα ως int(brightness * 31): κάτω από 1/31 τα LEDs
# σβήνουν, και υπάρχουν μόνο 31 σκαλοπάτια (περίπου 0.032 το καθένα).
MIN_BRIGHTNESS = 0.04
DEFAULT_INTERVAL = 180  # δευτερόλεπτα ανά εφέ όταν εναλλάσσονται πολλά
DEFAULT_PORT = 8765
FADE_SECONDS = 1.5      # σβήσιμο/άναμμα όταν αλλάζει το εφέ
FADE_STEP = 0.05        # ρυθμός ανανέωσης κατά το fade
POLL = 0.2              # μέγιστη αναμονή πριν ξαναελεγχθούν αλλαγές, σήματα και ωράριο

BLACK = (0.0, 0.0, 0.0)
DATE_OVERRIDE = None    # --date, για δοκιμή του advent σε άλλη μέρα


def today():
    return DATE_OVERRIDE or dt.date.today()


def scale(color, k):
    return tuple(c * k for c in color)


def blend(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


# --- Θέση των LEDs -----------------------------------------------------------

class Layout:
    """Πού βρίσκεται κάθε LED. Το ύψος έρχεται από το led_map.json (--map). Χωρίς
    αυτό χρησιμοποιείται η σειρά καλωδίωσης, που ΔΕΝ αντιστοιχεί σε ύψος."""

    def __init__(self, heights=None, n=LED_COUNT, star=STAR_INDEX):
        self.n = n
        self.star = star
        self.others = [i for i in range(n) if i != star]
        self.mapped = heights is not None
        if heights is None:
            heights = [0.0] * n
            for rank, i in enumerate(self.others):
                heights[i] = float(rank)
            heights[star] = float(len(self.others))
        lo, hi = min(heights), max(heights)
        span = (hi - lo) or 1.0
        self.height = [(h - lo) / span for h in heights]  # 0 = βάση, 1 = κορυφή
        self.bottom_up = sorted(self.others, key=lambda i: heights[i])
        self.levels = []  # LEDs με το ίδιο ύψος, από κάτω προς τα πάνω (χωρίς το αστέρι)
        for i in self.bottom_up:
            if self.levels and heights[self.levels[-1][0]] == heights[i]:
                self.levels[-1].append(i)
            else:
                self.levels.append([i])


def load_layout():
    if not MAP_FILE.exists():
        return Layout()
    try:
        heights = json.loads(MAP_FILE.read_text(encoding="utf-8"))["heights"]
        if len(heights) != LED_COUNT or not all(isinstance(h, (int, float)) for h in heights):
            raise ValueError(f"χρειάζονται {LED_COUNT} αριθμοί")
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Αγνοώ το {MAP_FILE.name}: {e}", file=sys.stderr)
        return Layout()
    return Layout([float(h) for h in heights])


# --- Εφέ ---------------------------------------------------------------------
# Κάθε εφέ είναι generator που δίνει (καρέ, δευτερόλεπτα μέχρι το επόμενο καρέ).
# Καρέ = λίστα με ένα (r, g, b) από 0 έως 1 για κάθε LED.

def fx_classic(layout):
    star, red, green = (1.0, 0.65, 0.05), (1.0, 0.0, 0.0), (0.0, 0.8, 0.1)
    flip = False
    while True:
        frame = [red if (i % 2 == 0) ^ flip else green for i in range(layout.n)]
        frame[layout.star] = star
        yield frame, 1.5
        flip = not flip


def fx_aurora(layout):
    hue = 0.0
    while True:
        # Το "- h" κάνει τα χρώματα να ανεβαίνουν από τη βάση προς την κορυφή.
        yield [colorsys.hsv_to_rgb((hue - 0.6 * h) % 1.0, 0.95, 1.0) for h in layout.height], 0.05
        hue = (hue + 0.005) % 1.0


def fx_candle(layout):
    while True:
        frame = []
        for i in range(layout.n):
            f = random.uniform(0.55, 1.0)
            frame.append((1.0, 0.6 * f, 0.08 * f) if i == layout.star else (f, 0.32 * f, 0.02 * f))
        yield frame, random.uniform(0.08, 0.18)


def fx_frost(layout):
    palette = [(0.1, 0.7, 1.0), (0.85, 0.95, 1.0), (0.0, 0.2, 0.95), (0.2, 0.85, 0.9)]
    frame = [random.choice(palette) for _ in range(layout.n)]
    frame[layout.star] = (1.0, 1.0, 1.0)
    while True:
        yield list(frame), 0.25
        frame[random.choice(layout.others)] = random.choice(palette)


def fx_sparkle(layout):
    base, flash, star = (0.0, 0.16, 0.04), (1.0, 0.92, 0.75), (1.0, 0.72, 0.12)
    level = [0.0] * layout.n
    while True:
        if random.random() < 0.45:
            level[random.choice(layout.others)] = 1.0
        frame = [blend(base, flash, s) for s in level]
        frame[layout.star] = star
        yield frame, 0.05
        level = [max(0.0, s - 0.12) for s in level]


def fx_breathing(layout):
    palette = [(1.0, 0.05, 0.05), (0.0, 0.85, 0.15), (1.0, 0.55, 0.02), (0.1, 0.65, 1.0)]
    star = (1.0, 0.65, 0.05)
    color, phase = 0, 0.0
    while True:
        wave = 0.5 * (1.0 - math.cos(phase))
        frame = [scale(palette[color], 0.08 + 0.92 * wave)] * layout.n
        frame[layout.star] = scale(star, 0.35 + 0.65 * wave)
        yield frame, 0.04
        phase += 0.06
        if phase >= 2.0 * math.pi:
            phase -= 2.0 * math.pi
            color = (color + 1) % len(palette)


def fx_night(layout):
    frame = [BLACK] * layout.n
    frame[layout.star] = (1.0, 0.3, 0.0)
    while True:
        yield frame, 1.0


def fx_snow(layout):
    """Νιφάδες που κατεβαίνουν από επίπεδο σε επίπεδο, από την κορυφή προς τη βάση."""
    sky, white, star = (0.0, 0.03, 0.15), (0.9, 0.95, 1.0), (0.8, 0.85, 1.0)
    top = len(layout.levels) - 1
    glow = [0.0] * layout.n
    flakes = []  # το επίπεδο όπου βρίσκεται κάθε νιφάδα
    for tick in itertools.count():
        if tick % 4 == 0:  # οι νιφάδες κατεβαίνουν ένα επίπεδο κάθε 0.2 δευτ.
            flakes = [f - 1 for f in flakes if f > 0]
            if random.random() < 0.3:
                flakes.append(top)
            for f in flakes:
                glow[random.choice(layout.levels[f])] = 1.0
        frame = [blend(sky, white, g) for g in glow]
        frame[layout.star] = star
        yield frame, 0.05
        glow = [max(0.0, g - 0.1) for g in glow]


def fx_advent(layout):
    """Ημερολόγιο Advent: τη Ν-οστή μέρα του Δεκέμβρη ανάβουν Ν LEDs από τη βάση προς
    τα πάνω και το σημερινό αναπνέει. Από τις 25/12 ανάβει όλο το δέντρο με το αστέρι."""
    palette = [(1.0, 0.08, 0.02), (1.0, 0.55, 0.05), (0.05, 0.8, 0.15), (1.0, 0.8, 0.55)]
    order = layout.bottom_up  # 24 LEDs, όσες και οι μέρες ως την παραμονή
    colors = {led: palette[k % len(palette)] for k, led in enumerate(order)}
    star = (1.0, 0.65, 0.05)
    phase = 0.0
    while True:
        day = today()
        frame = [BLACK] * layout.n
        if day.month == 12 and day.day >= 25:
            for led in order:
                frame[led] = (1.0, 1.0, 1.0) if random.random() < 0.04 else colors[led]
            frame[layout.star] = star
        elif day.month == 12:
            lit = order[:day.day]
            for led in lit:
                frame[led] = colors[led]
            frame[lit[-1]] = scale(colors[lit[-1]], 0.25 + 0.75 * 0.5 * (1.0 - math.cos(phase)))
        else:
            frame[layout.star] = scale(star, 0.4)  # εκτός Δεκεμβρίου μόνο το αστέρι
        yield frame, 0.1
        phase += 0.15


Effect = namedtuple("Effect", "func brightness")

# Η ένταση είναι η προεπιλογή κάθε εφέ, όταν δεν δίνεται --brightness.
EFFECTS = {
    "classic": Effect(fx_classic, 0.15),
    "aurora": Effect(fx_aurora, 0.18),
    "candle": Effect(fx_candle, 0.12),
    "frost": Effect(fx_frost, 0.10),
    "sparkle": Effect(fx_sparkle, 0.15),
    "breathing": Effect(fx_breathing, 0.18),
    "snow": Effect(fx_snow, 0.15),
    "advent": Effect(fx_advent, 0.12),
    "night": Effect(fx_night, 0.05),
}
CYCLE_MODES = ["classic", "aurora", "candle", "frost", "sparkle", "breathing", "snow"]


# --- Ρυθμίσεις: έλεγχος τιμών (κοινός για γραμμή εντολών και HTTP) ---------------

def parse_modes(text):
    text = text.strip()
    if text == "cycle":
        return list(CYCLE_MODES)
    names = [m.strip() for m in text.split(",") if m.strip()]
    if not names:
        raise ValueError("Δεν ορίστηκε mode.")
    unknown = [m for m in names if m not in EFFECTS]
    if unknown:
        raise ValueError(f"Άγνωστο mode: {', '.join(unknown)}. Διαθέσιμα: cycle, {', '.join(EFFECTS)}")
    return names


def parse_brightness(text):
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"Μη έγκυρη ένταση: {text}") from None
    if not MIN_BRIGHTNESS <= value <= 1.0:
        raise ValueError(f"Η ένταση πρέπει να είναι από {MIN_BRIGHTNESS} έως 1.0.")
    return value


def parse_interval(text):
    try:
        value = int(text)
    except ValueError:
        raise ValueError(f"Μη έγκυρη διάρκεια: {text}") from None
    if value < 1:
        raise ValueError("Η διάρκεια πρέπει να είναι τουλάχιστον 1 δευτερόλεπτο.")
    return value


def parse_fade(text):
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"Μη έγκυρη διάρκεια fade: {text}") from None
    if not 0.0 <= value <= 10.0:
        raise ValueError("Το fade πρέπει να είναι από 0 έως 10 δευτερόλεπτα.")
    return value


def parse_clock(text):
    try:
        return dt.datetime.strptime(text, "%H:%M").time()
    except ValueError:
        raise ValueError(f"Η ώρα πρέπει να είναι ΩΩ:ΛΛ, όχι {text}") from None


def parse_date(text):
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"Η ημερομηνία πρέπει να είναι ΕΕΕΕ-ΜΜ-ΗΗ, όχι {text}") from None


def parse_listen(text):
    host, _, port = text.rpartition(":")
    try:
        port = int(port)
    except ValueError:
        raise ValueError(f"Μη έγκυρη θύρα: {text}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"Μη έγκυρη θύρα: {text}")
    return host or "127.0.0.1", port


class Profile:
    """Τι παίζει: ένα ή περισσότερα εφέ, ένταση (None = του κάθε εφέ) και διάρκεια ανά εφέ."""

    def __init__(self, modes, brightness=None, interval=DEFAULT_INTERVAL):
        self.modes = modes
        self.brightness = brightness
        self.interval = interval

    @classmethod
    def from_params(cls, params):
        if not params.get("mode"):
            raise ValueError("Λείπει το mode.")
        brightness, interval = params.get("brightness"), params.get("interval")
        return cls(
            parse_modes(params["mode"]),
            parse_brightness(brightness) if brightness else None,
            parse_interval(interval) if interval else DEFAULT_INTERVAL,
        )

    def to_dict(self):
        return {"modes": self.modes, "brightness": self.brightness, "interval": self.interval}


def parse_off_mode(text):
    return None if text.strip() == "off" else Profile(parse_modes(text))


class Schedule:
    """Ωράριο: από --on έως --off παίζει το κύριο προφίλ, τις υπόλοιπες ώρες το off_profile
    (None = σβηστό). Το παράθυρο μπορεί να περνά τα μεσάνυχτα (π.χ. 17:00-01:00)."""

    def __init__(self, on, off, off_profile=None):
        self.on, self.off, self.off_profile = on, off, off_profile

    def active(self, now):
        t = now.time()
        if self.on <= self.off:
            return self.on <= t < self.off
        return t >= self.on or t < self.off

    def to_dict(self):
        return {
            "on": self.on.strftime("%H:%M"),
            "off": self.off.strftime("%H:%M"),
            "off_mode": self.off_profile.to_dict() if self.off_profile else "off",
        }


# --- Έλεγχος -----------------------------------------------------------------

class Controller:
    """Ποιο προφίλ πρέπει να παίζει τώρα. Το αλλάζουν το HTTP API (άλλο thread), το ωράριο
    και τα σήματα τερματισμού. Το κύριο thread απλώς το ακολουθεί, πάντα ανάμεσα σε καρέ."""

    def __init__(self, main_profile, schedule=None, clock=dt.datetime.now):
        self.main = main_profile
        self.schedule = schedule
        self.clock = clock
        self.stopping = False  # το θέτει ο signal handler
        self.effect = None     # το εφέ που παίζει αυτή τη στιγμή
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._version = 0
        self._window = schedule.active(clock()) if schedule else None
        self._profile = self.scheduled()

    def scheduled(self):
        """Το προφίλ που ορίζει το ωράριο για τώρα (ή το κύριο, αν δεν υπάρχει ωράριο)."""
        if self.schedule is None or self._window:
            return self.main
        return self.schedule.off_profile

    def set(self, profile):
        with self._lock:
            self._profile = profile
            self._version += 1
        self._wake.set()

    def auto(self):
        self.set(self.scheduled())

    def current(self):
        with self._lock:
            return self._version, self._profile

    def changed(self, version):
        return self.stopping or version != self._version

    def wait(self, seconds):
        """Περιμένει έως `seconds` (το πολύ POLL), ξυπνά νωρίτερα σε αλλαγή, και ελέγχει
        το ωράριο. Μια χειροκίνητη αλλαγή ισχύει μέχρι το επόμενο --on ή --off."""
        self._wake.wait(max(0.0, min(seconds, POLL)))
        self._wake.clear()
        if self.schedule is not None:
            active = self.schedule.active(self.clock())
            if active != self._window:
                self._window = active
                self.auto()

    def status(self):
        _, profile = self.current()
        return {
            "on": profile is not None,
            "effect": self.effect,
            "profile": profile.to_dict() if profile else None,
            "schedule": self.schedule.to_dict() if self.schedule else None,
            "available": ["cycle", *EFFECTS],
        }


class Display:
    """Στέλνει καρέ στο δέντρο μόνο όταν αλλάζουν: στο Pi Zero κάθε αποστολή κοστίζει CPU."""

    def __init__(self, tree):
        self.tree = tree
        self.brightness = None
        self._sent = None

    def set_brightness(self, value):
        if value != self.brightness:
            self.tree.brightness = value
            self.brightness = value

    def show(self, frame, level=1.0):
        out = [tuple(min(1.0, max(0.0, c * level)) for c in px) for px in frame]
        key = [tuple(int(255 * c) for c in px) for px in out]  # ό,τι στέλνει τελικά το tree.py
        if key != self._sent:
            self.tree.value = out
            self._sent = key


class Player:
    def __init__(self, display, layout, ctrl, fade=FADE_SECONDS):
        self.display, self.layout, self.ctrl, self.fade = display, layout, ctrl, fade

    def run(self):
        while not self.ctrl.stopping:
            version, profile = self.ctrl.current()
            if profile is None:
                self.idle(version)
            else:
                self.play_profile(version, profile)

    def idle(self, version):
        self.ctrl.effect = None
        print("■ σβηστό", flush=True)
        self.display.show([BLACK] * self.layout.n)
        while not self.ctrl.changed(version):
            self.ctrl.wait(POLL)

    def play_profile(self, version, profile):
        duration = profile.interval if len(profile.modes) > 1 else None
        for name in itertools.cycle(profile.modes):
            brightness = profile.brightness or EFFECTS[name].brightness
            if not self.play_effect(version, name, brightness, duration):
                return

    def fade_level(self, elapsed):
        return 1.0 if self.fade <= 0 else min(1.0, elapsed / self.fade)

    def play_effect(self, version, name, brightness, duration):
        """Παίζει ένα εφέ με fade-in και fade-out. Επιστρέφει True όταν λήξει ο χρόνος του
        και False όταν ζητηθεί αλλαγή ή τερματισμός. Τελειώνει πάντα με σβηστό δέντρο."""
        self.display.set_brightness(brightness)  # το δέντρο είναι σβηστό εδώ
        self.ctrl.effect = name
        print(f"▶ {name} (ένταση {brightness})", flush=True)
        frames = EFFECTS[name].func(self.layout)
        frame, delay = next(frames)
        start = time.monotonic()
        next_frame = start + delay
        end = start + duration if duration else None
        fade_out_from, finished = None, False

        while True:
            now = time.monotonic()
            if fade_out_from is None:
                if self.ctrl.changed(version):
                    fade_out_from = now
                elif end is not None and now >= end:
                    fade_out_from, finished = now, True

            # Αν το Pi δεν προλαβαίνει, παραλείπονται καρέ ώστε το εφέ να κρατά τον ρυθμό του.
            if now - next_frame > 1.0:
                next_frame = now
            while now >= next_frame:
                frame, delay = next(frames)
                next_frame += delay

            level = self.fade_level(now - start)
            if fade_out_from is not None:
                level = min(level, 1.0 - self.fade_level(now - fade_out_from))
                if level <= 0.0:
                    self.display.show(frame, 0.0)
                    return finished
            self.display.show(frame, level)

            wake_at = next_frame if level >= 1.0 else min(next_frame, now + FADE_STEP)
            if end is not None and fade_out_from is None:
                wake_at = min(wake_at, end)
            self.ctrl.wait(wake_at - time.monotonic())


# --- HTTP API ----------------------------------------------------------------

class ApiHandler(BaseHTTPRequestHandler):
    """GET /status, POST /set (mode, brightness, interval), POST /off, POST /auto."""

    def do_GET(self):
        if urlsplit(self.path).path == "/status":
            self.reply(200, self.server.ctrl.status())
        else:
            self.reply(404, {"error": "Άγνωστη διαδρομή."})

    def do_POST(self):
        ctrl = self.server.ctrl
        url = urlsplit(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 10_000:
                raise ValueError("Πολύ μεγάλο αίτημα.")
            body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
            params = {k: v[-1] for k, v in parse_qs(url.query).items()}
            params.update({k: v[-1] for k, v in parse_qs(body).items()})
            if url.path == "/set":
                ctrl.set(Profile.from_params(params))
            elif url.path == "/off":
                ctrl.set(None)
            elif url.path == "/auto":
                ctrl.auto()
            else:
                self.reply(404, {"error": "Άγνωστη διαδρομή."})
                return
        except ValueError as e:
            self.reply(400, {"error": str(e)})
            return
        self.reply(200, ctrl.status())

    def reply(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_server(host, port, ctrl):
    server = HTTPServer((host, port), ApiHandler)
    server.ctrl = ctrl
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"HTTP έλεγχος στο http://{host}:{port}", flush=True)
    return server


# --- Χάρτης LEDs ---------------------------------------------------------------

def run_map(tree):
    print("Χάρτης LEDs: ανάβει ένα LED τη φορά με λευκό. Γράψε πόσο ψηλά είναι:")
    print("1 = η χαμηλότερη σειρά, μεγαλύτερος αριθμός = πιο ψηλά (ή ύψος σε εκατοστά).\n")
    heights = []
    for i in range(LED_COUNT):
        frame = [(0.0, 0.0, 0.04)] * LED_COUNT
        frame[i] = (1.0, 1.0, 1.0)
        tree.value = frame
        while True:
            answer = input(f"LED {i:2}: ").strip().replace(",", ".")
            try:
                heights.append(float(answer))
                break
            except ValueError:
                print("  Γράψε έναν αριθμό.")
    MAP_FILE.write_text(json.dumps({"heights": heights}) + "\n", encoding="utf-8")
    print(f"\nΑποθηκεύτηκε στο {MAP_FILE}. Επανεκκίνησε το service για να το χρησιμοποιήσει.")


# --- main --------------------------------------------------------------------

def arg_type(parse):
    """Μετατρέπει έναν parser που ρίχνει ValueError σε type για το argparse."""
    def wrapper(text):
        try:
            return parse(text)
        except ValueError as e:
            raise argparse.ArgumentTypeError(str(e)) from None
    wrapper.__name__ = parse.__name__
    return wrapper


def build_parser():
    p = argparse.ArgumentParser(description="Εφέ και έλεγχος για το RGB Xmas Tree")
    p.add_argument("--mode", type=arg_type(parse_modes), default="classic",
                   help="Ένα εφέ (π.χ. aurora), 'cycle' για εναλλαγή, ή λίστα με κόμμα (π.χ. sparkle,snow)")
    p.add_argument("--brightness", type=arg_type(parse_brightness),
                   help=f"Ένταση από {MIN_BRIGHTNESS} έως 1.0 για όλα τα εφέ (προεπιλογή: η ένταση κάθε εφέ)")
    p.add_argument("--interval", type=arg_type(parse_interval), default=DEFAULT_INTERVAL,
                   help=f"Δευτερόλεπτα ανά εφέ όταν εναλλάσσονται πολλά (προεπιλογή: {DEFAULT_INTERVAL})")
    p.add_argument("--fade", type=arg_type(parse_fade), default=FADE_SECONDS,
                   help=f"Δευτερόλεπτα για σβήσιμο/άναμμα στην αλλαγή εφέ, 0 = καθόλου (προεπιλογή: {FADE_SECONDS})")
    p.add_argument("--listen", type=arg_type(parse_listen), metavar="[HOST:]PORT",
                   help=f"Άνοιγμα HTTP API για έλεγχο (π.χ. {DEFAULT_PORT} ή 0.0.0.0:{DEFAULT_PORT})")
    p.add_argument("--on", type=arg_type(parse_clock), metavar="ΩΩ:ΛΛ", help="Ώρα που ανάβει (μαζί με --off)")
    p.add_argument("--off", type=arg_type(parse_clock), metavar="ΩΩ:ΛΛ", help="Ώρα που σβήνει (μαζί με --on)")
    p.add_argument("--off-mode", type=arg_type(parse_off_mode), default=None, metavar="MODE",
                   help="Τι παίζει εκτός ωραρίου: 'off' (προεπιλογή) ή ένα εφέ, π.χ. night")
    p.add_argument("--map", action="store_true", help="Δημιουργία led_map.json (ύψος κάθε LED)")
    p.add_argument("--date", type=arg_type(parse_date), metavar="ΕΕΕΕ-ΜΜ-ΗΗ",
                   help="Προσποίηση άλλης ημερομηνίας (για δοκιμή του advent)")
    return p


def main():
    global DATE_OVERRIDE
    parser = build_parser()
    args = parser.parse_args()
    if (args.on is None) != (args.off is None):
        parser.error("Τα --on και --off δίνονται μαζί.")
    if args.on is not None and args.on == args.off:
        parser.error("Τα --on και --off πρέπει να διαφέρουν.")
    DATE_OVERRIDE = args.date

    try:
        from tree import RGBXmasTree
    except ImportError:
        print(f"Λείπει το tree.py της The Pi Hut από το {HERE} (δες README.md).", file=sys.stderr)
        sys.exit(2)

    if args.map:
        tree = RGBXmasTree(brightness=args.brightness or 0.1)
        try:
            run_map(tree)
        except (KeyboardInterrupt, EOFError):
            print("\nΑκυρώθηκε, δεν αποθηκεύτηκε τίποτα.")
        finally:
            tree.off()
            tree.close()
        return

    layout = load_layout()
    if not layout.mapped:
        print("Δεν υπάρχει led_map.json: τα εφέ με ύψος ακολουθούν τη σειρά καλωδίωσης.", flush=True)
    schedule = Schedule(args.on, args.off, args.off_mode) if args.on else None
    ctrl = Controller(Profile(args.mode, args.brightness, args.interval), schedule)

    # Τα σήματα μόνο σημαδεύουν τον τερματισμό. Το πρόγραμμα σταματά ανάμεσα σε καρέ, οπότε
    # δεν κόβεται ποτέ μια αποστολή στη μέση και το δέντρο σβήνει σίγουρα.
    def request_stop(signum, frame):
        ctrl.stopping = True
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    tree = RGBXmasTree(brightness=MIN_BRIGHTNESS)
    server = None
    try:
        if args.listen:
            server = start_server(*args.listen, ctrl)
        Player(Display(tree), layout, ctrl, args.fade).run()
    finally:
        if server is not None:
            server.shutdown()
        tree.off()
        tree.close()


if __name__ == "__main__":
    main()
