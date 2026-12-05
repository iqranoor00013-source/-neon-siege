#!/usr/bin/env python3
"""
NEON SIEGE - a twin-stick arena shooter for Linux with full gamepad support.

Run from source:   pip install pygame   then   python3 neon_siege.py
Options:           --fullscreen   start fullscreen
                   --selftest     run a headless bot for a few seconds (for testing)
"""
import array
import json
import math
import os
import random
import sys

import pygame
from pygame import Vector2 as V2

try:
    from pygame._sdl2 import controller as sdlc
except Exception:  # very old pygame builds
    sdlc = None

W, H = 1280, 720
FPS = 120
TITLE = "NEON SIEGE"

BG = (8, 9, 18)
CYAN = (60, 240, 255)
PINK = (255, 70, 150)
YELLOW = (255, 225, 80)
ORANGE = (255, 150, 50)
PURPLE = (175, 95, 255)
GREEN = (90, 255, 140)
RED = (255, 75, 75)
WHITE = (235, 240, 255)
GREY = (120, 130, 160)


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def dead(x, y, dz=0.22):
    """Radial dead zone with rescaling so small stick drift is ignored."""
    v = V2(x, y)
    m = v.length()
    if m < dz:
        return V2()
    return v / m * min(1.0, (m - dz) / (1.0 - dz))


def save_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "neon-siege")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def load_best():
    try:
        with open(os.path.join(save_dir(), "highscore.json")) as f:
            return int(json.load(f).get("best", 0))
    except Exception:
        return 0


def store_best(v):
    try:
        with open(os.path.join(save_dir(), "highscore.json"), "w") as f:
            json.dump({"best": int(v)}, f)
    except Exception:
        pass


# ---------------------------------------------------------------- gamepad ---
class Pad:
    """Wraps SDL's GameController API (Xbox/PlayStation/Switch/8BitDo etc. all
    map to the same layout). Falls back to the raw joystick API for pads SDL
    has no mapping for."""

    def __init__(self):
        self.ctrl = None
        self.joy = None
        self.name = ""
        self.timer = 0.0
        self.scan()

    @property
    def connected(self):
        return self.ctrl is not None or self.joy is not None

    def scan(self):
        try:
            n = pygame.joystick.get_count()
        except pygame.error:
            n = 0
        for i in range(n):
            try:
                if sdlc is not None and sdlc.is_controller(i):
                    self.ctrl = sdlc.Controller(i)
                    self.name = self.ctrl.name or "Controller"
                    return
                j = pygame.joystick.Joystick(i)
                j.init()
                self.joy = j
                self.name = j.get_name()
                return
            except Exception:
                continue

    def housekeeping(self, dt):
        """Detect hot-plug / unplug about once per second."""
        self.timer += dt
        if self.timer < 1.0:
            return
        self.timer = 0.0
        if self.ctrl is not None:
            try:
                if not self.ctrl.attached():
                    self.ctrl = None
            except Exception:
                self.ctrl = None
        elif self.joy is not None:
            try:
                self.joy.get_axis(0)
                if pygame.joystick.get_count() == 0:
                    raise pygame.error("gone")
            except Exception:
                self.joy = None
        if not self.connected:
            self.name = ""
            self.scan()

    def read(self):
        s = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0, "btn": set()}
        try:
            if self.ctrl is not None:
                c = self.ctrl
                ax = c.get_axis
                s["lx"] = ax(pygame.CONTROLLER_AXIS_LEFTX) / 32768.0
                s["ly"] = ax(pygame.CONTROLLER_AXIS_LEFTY) / 32768.0
                s["rx"] = ax(pygame.CONTROLLER_AXIS_RIGHTX) / 32768.0
                s["ry"] = ax(pygame.CONTROLLER_AXIS_RIGHTY) / 32768.0
                s["lt"] = ax(pygame.CONTROLLER_AXIS_TRIGGERLEFT) / 32767.0
                s["rt"] = ax(pygame.CONTROLLER_AXIS_TRIGGERRIGHT) / 32767.0
                names = {
                    "a": pygame.CONTROLLER_BUTTON_A, "b": pygame.CONTROLLER_BUTTON_B,
                    "x": pygame.CONTROLLER_BUTTON_X, "y": pygame.CONTROLLER_BUTTON_Y,
                    "lb": pygame.CONTROLLER_BUTTON_LEFTSHOULDER, "rb": pygame.CONTROLLER_BUTTON_RIGHTSHOULDER,
                    "back": pygame.CONTROLLER_BUTTON_BACK, "start": pygame.CONTROLLER_BUTTON_START,
                    "up": pygame.CONTROLLER_BUTTON_DPAD_UP, "down": pygame.CONTROLLER_BUTTON_DPAD_DOWN,
                    "left": pygame.CONTROLLER_BUTTON_DPAD_LEFT, "right": pygame.CONTROLLER_BUTTON_DPAD_RIGHT,
                }
                for k, v in names.items():
                    if c.get_button(v):
                        s["btn"].add(k)
            elif self.joy is not None:
                j = self.joy
                n = j.get_numaxes()
                g = lambda i: j.get_axis(i) if i < n else 0.0
                s["lx"], s["ly"] = g(0), g(1)
                if n >= 6:  # Xbox-style raw layout: triggers on 2 and 5
                    s["rx"], s["ry"] = g(3), g(4)
                    s["lt"], s["rt"] = (g(2) + 1) / 2, (g(5) + 1) / 2
                else:
                    s["rx"], s["ry"] = g(2), g(3)
                nb = j.get_numbuttons()
                for k, i in {"a": 0, "b": 1, "x": 2, "y": 3, "lb": 4, "rb": 5, "back": 6, "start": 7}.items():
                    if i < nb and j.get_button(i):
                        s["btn"].add(k)
                if j.get_numhats():
                    hx, hy = j.get_hat(0)
                    if hx < 0: s["btn"].add("left")
                    if hx > 0: s["btn"].add("right")
                    if hy > 0: s["btn"].add("up")
                    if hy < 0: s["btn"].add("down")
        except Exception:
            pass
        return s

    def rumble(self, low, high, ms):
        try:
            if self.ctrl is not None:
                self.ctrl.rumble(low, high, ms)
            elif self.joy is not None:
                self.joy.rumble(low, high, ms)
        except Exception:
            pass


class Input:
    ACTIONS = ("fire", "dash", "bomb", "confirm", "back", "pause", "up", "down", "left", "right", "fs")

    def __init__(self):
        self.pad = Pad()
        self.down = {a: False for a in self.ACTIONS}
        self.pressed = {a: False for a in self.ACTIONS}
        self.move = V2()
        self.aim = V2()
        self.mode = "pad" if self.pad.connected else "kb"
        self.mouse = V2(W / 2, H / 2)
        self._last_mouse = V2(self.mouse)

    def update(self, dt, player_pos):
        self.pad.housekeeping(dt)
        keys = pygame.key.get_pressed()
        mb = pygame.mouse.get_pressed()
        mp = V2(pygame.mouse.get_pos())
        s = self.pad.read()
        btn = s["btn"]

        pm = dead(s["lx"], s["ly"])
        pa = dead(s["rx"], s["ry"], 0.25)

        kmove = V2(
            (keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT]),
            (keys[pygame.K_s] or keys[pygame.K_DOWN]) - (keys[pygame.K_w] or keys[pygame.K_UP]),
        )
        if kmove.length_squared() > 0:
            kmove.normalize_ip()

        pad_active = (
            pm.length() > 0 or pa.length() > 0 or s["rt"] > 0.2 or s["lt"] > 0.2 or bool(btn)
        )
        kb_active = (
            kmove.length() > 0 or any(mb) or mp.distance_to(self._last_mouse) > 2
            or keys[pygame.K_SPACE] or keys[pygame.K_RETURN] or keys[pygame.K_e]
        )
        self._last_mouse = mp
        self.mouse = mp
        if pad_active:
            self.mode = "pad"
        elif kb_active:
            self.mode = "kb"

        if self.mode == "pad":
            self.move = pm
            self.aim = pa
        else:
            self.move = kmove
            d = mp - player_pos
            self.aim = d.normalize() if d.length() > 8 else V2()

        raw = {
            "fire": mb[0] or keys[pygame.K_k] or s["rt"] > 0.35 or pa.length() > 0.3,
            "dash": keys[pygame.K_SPACE] or keys[pygame.K_LSHIFT] or "a" in btn or "lb" in btn or s["lt"] > 0.5,
            "bomb": keys[pygame.K_e] or keys[pygame.K_q] or mb[2] or bool(btn & {"x", "y", "b", "rb"}),
            "confirm": keys[pygame.K_RETURN] or keys[pygame.K_SPACE] or "a" in btn,
            "back": keys[pygame.K_BACKSPACE] or "b" in btn,
            "pause": keys[pygame.K_ESCAPE] or keys[pygame.K_p] or "start" in btn,
            "up": keys[pygame.K_UP] or keys[pygame.K_w] or "up" in btn or s["ly"] < -0.6,
            "down": keys[pygame.K_DOWN] or keys[pygame.K_s] or "down" in btn or s["ly"] > 0.6,
            "left": keys[pygame.K_LEFT] or keys[pygame.K_a] or "left" in btn or s["lx"] < -0.6,
            "right": keys[pygame.K_RIGHT] or keys[pygame.K_d] or "right" in btn or s["lx"] > 0.6,
            "fs": keys[pygame.K_F11] or "back" in btn,
        }
        for a in self.ACTIONS:
            now = bool(raw[a])
            self.pressed[a] = now and not self.down[a]
            self.down[a] = now


# ------------------------------------------------------------------ audio ---
class Sfx:
    def __init__(self):
        self.ok = False
        self.s = {}
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(22050, -16, 1, 512)
            self.rate, fmt, self.ch = pygame.mixer.get_init()
            if fmt != -16:
                return
            pygame.mixer.set_num_channels(24)
            self.ok = True
            self._build()
        except Exception:
            self.ok = False

    def _make(self, dur, fn, vol):
        n = int(self.rate * dur)
        buf = array.array("h")
        for i in range(n):
            v = clamp(fn(i / self.rate, i / n), -1.0, 1.0) * vol
            sv = int(v * 32767)
            for _ in range(self.ch):
                buf.append(sv)
        return pygame.mixer.Sound(buffer=buf.tobytes())

    def _build(self):
        tau = 2 * math.pi
        rnd = random.uniform

        def sq(f, t):
            return 1.0 if math.sin(tau * f * t) >= 0 else -1.0

        for i, base in enumerate((820, 900, 980)):
            self.s[f"shoot{i}"] = self._make(0.07, lambda t, p, b=base: sq(b * (1 - 0.45 * p), t) * (1 - p) ** 1.5, 0.13)
        self.s["hit"] = self._make(0.05, lambda t, p: rnd(-1, 1) * (1 - p) ** 2, 0.22)

        state = {"lp": 0.0}

        def boom(t, p):
            state["lp"] += (rnd(-1, 1) - state["lp"]) * 0.18
            return state["lp"] * 3.2 * (1 - p) ** 2

        self.s["boom"] = self._make(0.38, boom, 0.55)
        self.s["pickup"] = self._make(0.18, lambda t, p: math.sin(tau * (520 + 620 * p) * t) * (1 - p), 0.32)
        self.s["dash"] = self._make(0.2, lambda t, p: rnd(-1, 1) * math.sin(math.pi * p) * 0.7, 0.28)
        self.s["hurt"] = self._make(0.35, lambda t, p: ((t * 150 % 1) * 2 - 1) * (1 - p) ** 1.3, 0.45)

        st2 = {"lp": 0.0}

        def bomb(t, p):
            st2["lp"] += (rnd(-1, 1) - st2["lp"]) * 0.05
            return (math.sin(tau * 55 * t) * 0.6 + st2["lp"] * 4) * (1 - p) ** 1.5

        self.s["bomb"] = self._make(0.7, bomb, 0.6)
        self.s["wave"] = self._make(0.4, lambda t, p: sq(330 if p < 0.5 else 495, t) * (1 - p) * 0.8, 0.2)
        self.s["over"] = self._make(0.9, lambda t, p: sq(220 * (1 - 0.7 * p), t) * (1 - p), 0.3)
        self.s["blip"] = self._make(0.05, lambda t, p: math.sin(tau * 700 * t) * (1 - p), 0.25)

    def play(self, name, vol=1.0):
        if not self.ok:
            return
        snd = self.s.get(name)
        if snd is not None:
            snd.set_volume(vol)
            snd.play()


# ---------------------------------------------------------------- objects ---
class Particle:
    __slots__ = ("x", "y", "vx", "vy", "life", "max", "col", "size")

    def __init__(self, x, y, vx, vy, life, col, size):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.life = self.max = life
        self.col = col
        self.size = size


class Bullet:
    __slots__ = ("p", "v", "life", "mine", "r", "col")

    def __init__(self, p, v, mine, r, col, life=1.0):
        self.p, self.v, self.mine, self.r, self.col, self.life = V2(p), V2(v), mine, r, col, life


class Pickup:
    __slots__ = ("p", "kind", "t")

    def __init__(self, p, kind):
        self.p, self.kind, self.t = V2(p), kind, 9.0


PICK = {
    "hp": (GREEN, "+"),
    "rapid": (YELLOW, "R"),
    "spread": (CYAN, "S"),
    "bomb": (PINK, "B"),
}

KINDS = {
    "chaser": dict(hp=1, r=14, speed=135, score=10, col=RED),
    "swarm": dict(hp=1, r=9, speed=225, score=15, col=YELLOW),
    "shooter": dict(hp=3, r=17, speed=95, score=30, col=PURPLE),
    "tank": dict(hp=7, r=27, speed=75, score=50, col=ORANGE),
    "boss": dict(hp=45, r=48, speed=70, score=500, col=PINK),
}


class Enemy:
    def __init__(self, kind, pos, wave):
        d = KINDS[kind]
        self.kind = kind
        self.p = V2(pos)
        self.v = V2()
        self.r = d["r"]
        self.col = d["col"]
        self.score = d["score"]
        self.speed = d["speed"] * (1 + min(wave, 25) * 0.015)
        hp = d["hp"]
        if kind in ("tank", "shooter"):
            hp += wave // 6
        if kind == "boss":
            hp += 15 * (wave // 5)
        self.hp = self.maxhp = hp
        self.t = random.uniform(0, 6)
        self.phase = random.uniform(0, 6.28)
        self.flash = 0.0
        self.strafe = random.choice((-1, 1))
        self.cd = random.uniform(0.8, 1.8)
        self.cd2 = 3.0
        self.cd3 = 6.0
        self.rot = random.uniform(0, 6.28)

    def update(self, g, dt):
        to = g.player.p - self.p
        dist = to.length() or 0.001
        dv = to / dist
        side = V2(-dv.y, dv.x)
        self.t += dt
        self.rot += dt * (0.8 if self.kind != "boss" else 0.5)
        if self.flash > 0:
            self.flash -= dt
        k = self.kind
        steer = min(1.0, dt * 3)
        if k == "chaser":
            self.v += (dv * self.speed - self.v) * steer
        elif k == "swarm":
            wob = math.sin(self.t * 6 + self.phase)
            self.v += (dv * self.speed + side * wob * self.speed * 0.6 - self.v) * min(1.0, dt * 5)
        elif k == "tank":
            self.v += (dv * self.speed - self.v) * min(1.0, dt * 2)
        elif k == "shooter":
            if dist > 380:
                tgt = dv * self.speed
            elif dist < 260:
                tgt = -dv * self.speed * 0.8
            else:
                tgt = side * self.strafe * self.speed * 0.7
            self.v += (tgt - self.v) * steer
            self.cd -= dt
            if self.cd <= 0:
                self.cd = random.uniform(1.6, 2.4)
                g.enemy_shot(self.p, dv, 330)
        elif k == "boss":
            enrage = self.hp < self.maxhp * 0.5
            if dist > 360:
                tgt = dv * self.speed
            elif dist < 240:
                tgt = -dv * self.speed * 0.7
            else:
                tgt = side * self.strafe * self.speed * 0.8
            self.v += (tgt - self.v) * min(1.0, dt * 2)
            self.cd -= dt
            if self.cd <= 0:
                self.cd = 0.85 if enrage else 1.3
                base = math.atan2(dv.y, dv.x)
                n = 5 if enrage else 3
                for i in range(n):
                    a = base + (i - (n - 1) / 2) * 0.22
                    g.enemy_shot(self.p, V2(math.cos(a), math.sin(a)), 360)
            self.cd2 -= dt
            if self.cd2 <= 0:
                self.cd2 = 3.2 if enrage else 4.5
                n = 16 if enrage else 12
                off = random.random() * 6.28
                for i in range(n):
                    a = off + i * 6.2832 / n
                    g.enemy_shot(self.p, V2(math.cos(a), math.sin(a)), 240)
            self.cd3 -= dt
            if self.cd3 <= 0:
                self.cd3 = 7.0
                for _ in range(2):
                    off = V2(random.uniform(-60, 60), random.uniform(-60, 60))
                    g.add_enemy("chaser", self.p + off)
        self.p += self.v * dt
        self.p.x = clamp(self.p.x, self.r, W - self.r)
        self.p.y = clamp(self.p.y, self.r, H - self.r)


class Player:
    def __init__(self):
        self.p = V2(W / 2, H / 2)
        self.v = V2()
        self.r = 13
        self.hp = self.maxhp = 5
        self.bombs = 2
        self.face = V2(1, 0)
        self.fire_cd = 0.0
        self.dash_cd = 0.0
        self.dash_t = 0.0
        self.dash_dir = V2(1, 0)
        self.inv = 0.0
        self.rapid = 0.0
        self.spread = 0.0


# ------------------------------------------------------------------- game ---
class Game:
    def __init__(self, fullscreen=False, selftest=False):
        pygame.mixer.pre_init(22050, -16, 1, 512)
        pygame.init()
        pygame.display.set_caption(TITLE)
        pygame.joystick.init()
        if sdlc is not None:
            try:
                sdlc.init()
            except Exception:
                pass
        flags = pygame.SCALED | pygame.RESIZABLE
        if fullscreen:
            flags |= pygame.FULLSCREEN
        try:
            self.screen = pygame.display.set_mode((W, H), flags)
        except pygame.error:
            self.screen = pygame.display.set_mode((W, H))
        pygame.mouse.set_visible(False)
        self.canvas = pygame.Surface((W, H))
        self.clock = pygame.time.Clock()
        self.selftest = selftest
        self.sfx = Sfx()
        self.inp = Input()
        self.fonts = {}
        self.text_cache = {}
        self.glows = {}
        self.grid = self._make_grid()
        self.vignette = self._make_vignette()
        self.best = load_best()
        self.running = True
        self.state = "title"
        self.menu = 0
        self.time = 0.0
        self.shake = 0.0
        self.reset_world()

    # ------------------------------------------------------------ helpers ---
    def font(self, size):
        f = self.fonts.get(size)
        if f is None:
            f = pygame.font.Font(None, size)
            self.fonts[size] = f
        return f

    def text(self, surf, s, size, col, pos, anchor="center", shadow=True):
        key = (s, size, col)
        img = self.text_cache.get(key)
        if img is None:
            if len(self.text_cache) > 400:
                self.text_cache.clear()
            img = self.font(size).render(s, True, col)
            self.text_cache[key] = img
        r = img.get_rect()
        setattr(r, anchor, (int(pos[0]), int(pos[1])))
        if shadow:
            sk = (s, size, (0, 0, 0))
            sh = self.text_cache.get(sk)
            if sh is None:
                sh = self.font(size).render(s, True, (0, 0, 0))
                self.text_cache[sk] = sh
            surf.blit(sh, r.move(2, 2))
        surf.blit(img, r)
        return r

    def glow(self, col, r):
        key = (col, r)
        s = self.glows.get(key)
        if s is None:
            s = pygame.Surface((r * 2, r * 2))
            s.fill((0, 0, 0))
            for i in range(r, 0, -1):
                f = (1 - i / r) ** 2 * 1.0
                pygame.draw.circle(s, (int(col[0] * f), int(col[1] * f), int(col[2] * f)), (r, r), i)
            self.glows[key] = s
        return s

    def add_glow(self, surf, col, pos, r):
        surf.blit(self.glow(col, r), (int(pos[0]) - r, int(pos[1]) - r), special_flags=pygame.BLEND_ADD)

    def _make_grid(self):
        s = pygame.Surface((W, H))
        s.fill(BG)
        for x in range(0, W + 1, 64):
            pygame.draw.line(s, (18, 22, 42), (x, 0), (x, H))
        for y in range(0, H + 1, 64):
            pygame.draw.line(s, (18, 22, 42), (0, y), (W, y))
        pygame.draw.rect(s, (30, 70, 110), (0, 0, W, H), 4)
        return s

    def _make_vignette(self):
        sw, sh = 64, 36
        small = pygame.Surface((sw, sh), pygame.SRCALPHA)
        for y in range(sh):
            for x in range(sw):
                dx = (x / (sw - 1) - 0.5) * 2
                dy = (y / (sh - 1) - 0.5) * 2
                d = min(1.0, math.hypot(dx, dy) / 1.42)
                small.set_at((x, y), (0, 0, 0, int(150 * d ** 2.4)))
        return pygame.transform.smoothscale(small, (W, H))

    def burst(self, pos, col, n, speed, life=0.6, size=3):
        for _ in range(n):
            a = random.uniform(0, 6.2832)
            sp = random.uniform(0.25, 1.0) * speed
            self.parts.append(Particle(pos[0], pos[1], math.cos(a) * sp, math.sin(a) * sp,
                                       random.uniform(0.5, 1.0) * life, col, size))
        if len(self.parts) > 900:
            del self.parts[:200]

    def rumble(self, low, high, ms):
        self.inp.pad.rumble(int(low * 65535), int(high * 65535), ms)

    # -------------------------------------------------------------- world ---
    def reset_world(self):
        self.player = Player()
        self.enemies = []
        self.bullets = []
        self.ebullets = []
        self.pickups = []
        self.parts = []
        self.rings = []
        self.markers = []   # [pos, kind, timer]
        self.score = 0
        self.mult = 1
        self.combo_t = 0.0
        self.wave = 0
        self.queue = []
        self.spawn_t = 0.0
        self.phase = "banner"   # banner -> fight -> break
        self.phase_t = 0.0
        self.banner = ""
        self.over_t = 0.0
        self.new_best = False
        self.kills = 0

    def start_game(self):
        self.reset_world()
        self.state = "play"
        self.next_wave()

    def next_wave(self):
        self.wave += 1
        n = self.wave
        q = []
        if n % 5 == 0:
            q.append("boss")
            budget = 4 + n
            self.banner = f"WAVE {n}: BOSS"
        else:
            budget = 6 + int(n * 3.2)
            self.banner = f"WAVE {n}"
        while budget > 0:
            opts = [("chaser", 1)]
            if n >= 2: opts += [("swarm", 2)]
            if n >= 3: opts += [("shooter", 3)]
            if n >= 4: opts += [("tank", 5)]
            k, c = random.choice(opts)
            if c > budget:
                k, c = "chaser", 1
            q.append(k)
            budget -= c
        head = [k for k in q if k == "boss"]
        rest = [k for k in q if k != "boss"]
        random.shuffle(rest)
        self.queue = head + rest
        self.phase = "banner"
        self.phase_t = 2.0
        self.spawn_t = 0.0
        if n > 1:
            self.player.bombs = min(5, self.player.bombs + 1)
        self.sfx.play("wave")

    def add_enemy(self, kind, pos):
        self.enemies.append(Enemy(kind, pos, self.wave))

    def pick_spawn(self):
        for _ in range(12):
            side = random.randint(0, 3)
            m = 36
            if side == 0: p = V2(random.uniform(m, W - m), m)
            elif side == 1: p = V2(random.uniform(m, W - m), H - m)
            elif side == 2: p = V2(m, random.uniform(m, H - m))
            else: p = V2(W - m, random.uniform(m, H - m))
            if p.distance_to(self.player.p) > 280:
                return p
        return p

    def enemy_shot(self, pos, d, speed):
        self.ebullets.append(Bullet(pos, d * speed, False, 6, PINK, 6.0))

    def hurt(self):
        pl = self.player
        if pl.inv > 0 or self.state != "play":
            return
        pl.hp -= 1
        pl.inv = 1.3
        self.shake = max(self.shake, 14)
        self.mult = 1
        self.combo_t = 0
        self.burst(pl.p, CYAN, 22, 360)
        self.sfx.play("hurt")
        self.rumble(0.7, 0.9, 260)
        if pl.hp <= 0:
            self.burst(pl.p, WHITE, 70, 520, 1.0, 4)
            self.burst(pl.p, CYAN, 50, 380, 1.1, 3)
            self.shake = 26
            self.sfx.play("over")
            self.rumble(1.0, 1.0, 600)
            self.state = "over"
            self.over_t = 0.0
            if self.score > self.best:
                self.best = self.score
                self.new_best = True
                store_best(self.best)

    def kill(self, e):
        if e not in self.enemies:
            return
        self.enemies.remove(e)
        self.kills += 1
        if self.combo_t > 0:
            self.mult = min(8, self.mult + 1)
        else:
            self.mult = 1
        self.combo_t = 2.0
        self.score += e.score * self.mult
        big = e.kind in ("tank", "boss")
        self.burst(e.p, e.col, 34 if big else 14, 360 if big else 240, 0.7, 3)
        self.burst(e.p, WHITE, 6, 200, 0.4, 2)
        self.sfx.play("boom", 0.9 if big else 0.55)
        self.shake = max(self.shake, 9 if big else 3)
        self.rumble(0.3, 0.6 if big else 0.2, 120 if big else 60)
        self.rings.append([V2(e.p), 0.0, e.col, 70 if big else 36])
        if e.kind == "tank":
            for i in range(3):
                a = i * 2.094 + random.random()
                self.add_enemy("swarm", e.p + V2(math.cos(a), math.sin(a)) * 24)
        chance = {"chaser": 0.05, "swarm": 0.02, "shooter": 0.16, "tank": 0.4}.get(e.kind, 0)
        if e.kind == "boss":
            self.pickups.append(Pickup(e.p + V2(-30, 0), "hp"))
            self.pickups.append(Pickup(e.p + V2(30, 0), "bomb"))
        elif random.random() < chance:
            kind = random.choices(("hp", "rapid", "spread", "bomb"), (30, 28, 28, 14))[0]
            self.pickups.append(Pickup(e.p, kind))

    def use_bomb(self):
        pl = self.player
        if pl.bombs <= 0:
            return
        pl.bombs -= 1
        self.sfx.play("bomb")
        self.shake = max(self.shake, 22)
        self.rumble(0.9, 1.0, 380)
        self.rings.append([V2(pl.p), 0.0, PINK, 900])
        self.rings.append([V2(pl.p), -0.08, CYAN, 700])
        self.ebullets.clear()
        for e in list(self.enemies):
            e.hp -= 12 if e.kind != "boss" else 10
            e.flash = 0.12
            if e.hp <= 0:
                self.kill(e)

    def shoot(self):
        pl = self.player
        rate = 0.065 if pl.rapid > 0 else 0.12
        pl.fire_cd = rate
        angles = (0.0, -0.17, 0.17) if pl.spread > 0 else (0.0,)
        base = math.atan2(pl.face.y, pl.face.x) + random.uniform(-0.02, 0.02)
        for da in angles:
            a = base + da
            d = V2(math.cos(a), math.sin(a))
            self.bullets.append(Bullet(pl.p + d * 20, d * 980 + pl.v * 0.15, True, 4, CYAN, 0.85))
        self.sfx.play(f"shoot{random.randint(0, 2)}", 0.7)
        pl.v -= pl.face * 8
        self.parts.append(Particle(pl.p.x + pl.face.x * 22, pl.p.y + pl.face.y * 22,
                                   pl.face.x * 120, pl.face.y * 120, 0.12, CYAN, 3))

    # ------------------------------------------------------------- update ---
    def update(self, dt):
        self.time += dt
        inp = self.inp
        if inp.pressed["fs"] and not self.selftest:
            pygame.display.toggle_fullscreen()
        self.shake *= math.exp(-dt * 9)
        if self.shake < 0.2:
            self.shake = 0.0

        if self.state == "title":
            self.update_menu(("PLAY", "FULLSCREEN", "QUIT"), dt)
        elif self.state == "pause":
            self.update_menu(("RESUME", "RESTART", "FULLSCREEN", "QUIT TO TITLE"), dt)
        elif self.state == "over":
            self.over_t += dt
            self.update_world(dt, frozen_player=True)
            if self.over_t > 1.2:
                if inp.pressed["confirm"]:
                    self.start_game()
                elif inp.pressed["back"]:
                    self.state = "title"
                    self.menu = 0
        else:
            if inp.pressed["pause"] or (not self.selftest and not inp.pad.connected and inp.mode == "pad"):
                self.state = "pause"
                self.menu = 0
                return
            self.update_world(dt)

    def update_menu(self, items, dt):
        inp = self.inp
        if inp.pressed["up"]:
            self.menu = (self.menu - 1) % len(items)
            self.sfx.play("blip")
        if inp.pressed["down"]:
            self.menu = (self.menu + 1) % len(items)
            self.sfx.play("blip")
        if self.state == "pause" and inp.pressed["pause"]:
            self.state = "play"
            return
        if inp.pressed["confirm"]:
            choice = items[self.menu]
            self.sfx.play("pickup", 0.6)
            if choice in ("PLAY", "RESTART"):
                self.start_game()
            elif choice == "RESUME":
                self.state = "play"
            elif choice == "FULLSCREEN":
                if not self.selftest:
                    pygame.display.toggle_fullscreen()
            elif choice == "QUIT TO TITLE":
                self.state = "title"
                self.menu = 0
            elif choice == "QUIT":
                self.running = False

    def update_world(self, dt, frozen_player=False):
        pl = self.player
        inp = self.inp

        # ---- player
        if not frozen_player:
            pl.fire_cd -= dt
            pl.dash_cd -= dt
            pl.inv -= dt
            pl.rapid -= dt
            pl.spread -= dt
            if inp.aim.length() > 0.3:
                pl.face = inp.aim.normalize()
            elif inp.move.length() > 0.3 and inp.mode == "pad" and not inp.down["fire"]:
                pass
            if inp.pressed["dash"] and pl.dash_cd <= 0:
                pl.dash_cd = 1.1
                pl.dash_t = 0.17
                pl.dash_dir = inp.move.normalize() if inp.move.length() > 0.2 else V2(pl.face)
                pl.inv = max(pl.inv, 0.3)
                self.sfx.play("dash")
                self.rumble(0.0, 0.3, 80)
            if pl.dash_t > 0:
                pl.dash_t -= dt
                pl.v = pl.dash_dir * 1150
                self.parts.append(Particle(pl.p.x, pl.p.y, 0, 0, 0.3, CYAN, 7))
            else:
                target = inp.move * 370
                pl.v += (target - pl.v) * (1 - math.exp(-dt * 14))
            pl.p += pl.v * dt
            pl.p.x = clamp(pl.p.x, 20, W - 20)
            pl.p.y = clamp(pl.p.y, 20, H - 20)
            if inp.down["fire"] and pl.fire_cd <= 0:
                self.shoot()
            if inp.pressed["bomb"]:
                self.use_bomb()

        # ---- waves
        if self.state == "play":
            self.update_waves(dt)

        # ---- bullets
        for b in self.bullets:
            b.p += b.v * dt
            b.life -= dt
        self.bullets = [b for b in self.bullets if b.life > 0 and -20 < b.p.x < W + 20 and -20 < b.p.y < H + 20]
        for b in self.ebullets:
            b.p += b.v * dt
            b.life -= dt
        self.ebullets = [b for b in self.ebullets if b.life > 0 and -20 < b.p.x < W + 20 and -20 < b.p.y < H + 20]

        # ---- enemies
        for e in list(self.enemies):
            e.update(self, dt)
        n = len(self.enemies)
        for i in range(n):
            a = self.enemies[i]
            for j in range(i + 1, n):
                c = self.enemies[j]
                d = a.p - c.p
                dist = d.length()
                lim = (a.r + c.r) * 0.9
                if 0 < dist < lim:
                    push = d / dist * (lim - dist) * 0.5
                    if a.kind != "boss": a.p += push
                    if c.kind != "boss": c.p -= push

        # ---- player bullets vs enemies
        for b in self.bullets:
            for e in self.enemies:
                if (b.p - e.p).length_squared() < (b.r + e.r) ** 2:
                    e.hp -= 1
                    e.flash = 0.06
                    b.life = 0
                    self.sfx.play("hit", 0.5)
                    self.parts.append(Particle(b.p.x, b.p.y, random.uniform(-80, 80), random.uniform(-80, 80), 0.2, WHITE, 2))
                    if e.hp <= 0:
                        self.kill(e)
                    break

        # ---- hazards vs player
        if self.state == "play":
            for e in list(self.enemies):
                if (e.p - pl.p).length_squared() < (e.r + pl.r) ** 2 and pl.inv <= 0:
                    self.hurt()
                    if e.kind in ("chaser", "swarm"):
                        self.kill(e)
                    else:
                        pl.v += (pl.p - e.p).normalize() * 500 if (pl.p - e.p).length() > 0 else V2()
            for b in self.ebullets:
                if (b.p - pl.p).length_squared() < (b.r + pl.r) ** 2 and pl.inv <= 0:
                    b.life = 0
                    self.hurt()
            for pk in list(self.pickups):
                d = pl.p - pk.p
                if d.length() < 150:
                    pk.p += d.normalize() * 380 * dt if d.length() > 0 else V2()
                if d.length() < 26:
                    self.collect(pk)
        for pk in self.pickups:
            pk.t -= dt
        self.pickups = [p for p in self.pickups if p.t > 0]

        # ---- combo
        if self.combo_t > 0:
            self.combo_t -= dt
            if self.combo_t <= 0:
                self.mult = 1

        # ---- effects
        for p in self.parts:
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.vx *= math.exp(-dt * 2.5)
            p.vy *= math.exp(-dt * 2.5)
            p.life -= dt
        self.parts = [p for p in self.parts if p.life > 0]
        for r in self.rings:
            r[1] += dt
        self.rings = [r for r in self.rings if r[1] < 0.5]

    def collect(self, pk):
        pl = self.player
        self.pickups.remove(pk)
        self.sfx.play("pickup")
        self.rumble(0.0, 0.25, 70)
        self.burst(pk.p, PICK[pk.kind][0], 12, 220)
        if pk.kind == "hp":
            if pl.hp < pl.maxhp:
                pl.hp += 1
            else:
                self.score += 250
        elif pk.kind == "rapid":
            pl.rapid = 9.0
        elif pk.kind == "spread":
            pl.spread = 9.0
        elif pk.kind == "bomb":
            pl.bombs = min(5, pl.bombs + 1)

    def update_waves(self, dt):
        self.phase_t -= dt
        if self.phase == "banner":
            if self.phase_t <= 0:
                self.phase = "fight"
        elif self.phase == "fight":
            for m in self.markers:
                m[2] -= dt
            for m in [m for m in self.markers if m[2] <= 0]:
                self.markers.remove(m)
                if m[1] == "swarm":
                    for i in range(3):
                        self.add_enemy("swarm", m[0] + V2(random.uniform(-26, 26), random.uniform(-26, 26)))
                else:
                    self.add_enemy(m[1], m[0])
            self.spawn_t -= dt
            if self.queue and self.spawn_t <= 0 and len(self.enemies) + len(self.markers) < 40:
                kind = self.queue.pop(0)
                self.markers.append([self.pick_spawn(), kind, 0.8])
                self.spawn_t = max(0.22, 0.85 - self.wave * 0.035)
            if not self.queue and not self.markers and not self.enemies:
                self.phase = "break"
                self.phase_t = 2.2
                self.score += 100 * self.wave
                self.banner = f"WAVE {self.wave} CLEARED"
                self.sfx.play("pickup")
        elif self.phase == "break":
            if self.phase_t <= 0:
                self.next_wave()

    # --------------------------------------------------------------- draw ---
    def poly(self, surf, col, center, r, sides, rot, width=2):
        pts = [(center[0] + r * math.cos(rot + i * 6.2832 / sides), center[1] + r * math.sin(rot + i * 6.2832 / sides))
               for i in range(sides)]
        pygame.draw.polygon(surf, col, pts, width)

    def draw_enemy(self, s, e):
        col = WHITE if e.flash > 0 else e.col
        self.add_glow(s, e.col, e.p, int(e.r * 2.4))
        k = e.kind
        if k == "chaser":
            pygame.draw.circle(s, col, e.p, e.r, 3)
            pygame.draw.circle(s, col, e.p, 4)
        elif k == "swarm":
            ang = math.atan2(e.v.y, e.v.x) if e.v.length() > 1 else e.rot
            self.poly(s, col, e.p, e.r + 2, 3, ang, 2)
        elif k == "shooter":
            self.poly(s, col, e.p, e.r + 3, 4, e.rot, 3)
            pygame.draw.circle(s, col, e.p, 4)
        elif k == "tank":
            self.poly(s, col, e.p, e.r, 6, e.rot, 4)
            self.poly(s, col, e.p, e.r * 0.55, 6, -e.rot, 2)
        elif k == "boss":
            self.poly(s, col, e.p, e.r, 8, e.rot, 5)
            self.poly(s, col, e.p, e.r * 0.62, 8, -e.rot * 1.6, 3)
            pygame.draw.circle(s, col, e.p, 9)

    def draw_world(self):
        s = self.canvas
        s.blit(self.grid, (0, 0))
        pl = self.player

        for r in self.rings:
            t = max(0.0, r[1]) / 0.5
            rad = int(r[3] * t)
            if rad > 2:
                c = tuple(int(v * (1 - t)) for v in r[2])
                pygame.draw.circle(s, c, r[0], rad, max(1, int(5 * (1 - t))))

        for pk in self.pickups:
            col, ch = PICK[pk.kind]
            if pk.t < 2.5 and int(pk.t * 8) % 2 == 0:
                continue
            self.add_glow(s, col, pk.p, 34)
            pygame.draw.circle(s, col, pk.p, 13, 2)
            self.text(s, ch, 24, col, pk.p, shadow=False)

        for pos, kind, t in self.markers:
            f = 1 - t / 0.8
            rad = int(34 - 22 * f)
            col = KINDS[kind]["col"]
            pygame.draw.circle(s, tuple(int(v * (0.35 + 0.65 * f)) for v in col), pos, rad, 2)
            pygame.draw.circle(s, col, pos, 3)

        for b in self.ebullets:
            self.add_glow(s, PINK, b.p, 16)
            pygame.draw.circle(s, WHITE, b.p, 3)
            pygame.draw.circle(s, PINK, b.p, b.r, 2)

        for e in self.enemies:
            self.draw_enemy(s, e)

        for b in self.bullets:
            tail = b.p - b.v.normalize() * 16
            pygame.draw.line(s, CYAN, tail, b.p, 3)
            self.add_glow(s, CYAN, b.p, 14)

        if self.state in ("play", "pause"):
            blink = pl.inv > 0 and int(pl.inv * 22) % 2 == 0
            if not blink:
                ang = math.atan2(pl.face.y, pl.face.x)
                c, sn = math.cos(ang), math.sin(ang)
                pts = [(20, 0), (-14, -13), (-7, 0), (-14, 13)]
                pp = [(pl.p.x + x * c - y * sn, pl.p.y + x * sn + y * c) for x, y in pts]
                colp = YELLOW if pl.rapid > 0 else CYAN
                self.add_glow(s, colp, pl.p, 46)
                pygame.draw.polygon(s, (12, 20, 34), pp)
                pygame.draw.polygon(s, colp, pp, 3)
                if pl.spread > 0:
                    pygame.draw.circle(s, GREEN, pl.p, 22, 1)
            if pl.dash_cd > 0:
                w = 34 * (1 - pl.dash_cd / 1.1)
                pygame.draw.rect(s, (40, 50, 80), (pl.p.x - 17, pl.p.y + 24, 34, 4))
                pygame.draw.rect(s, CYAN, (pl.p.x - 17, pl.p.y + 24, w, 4))
            if self.inp.mode == "pad" and self.inp.aim.length() > 0.3:
                tip = pl.p + pl.face * 110
                self.add_glow(s, CYAN, tip, 14)
                pygame.draw.circle(s, CYAN, tip, 4, 1)

        for p in self.parts:
            f = p.life / p.max
            c = (int(p.col[0] * f), int(p.col[1] * f), int(p.col[2] * f))
            sz = max(1, int(p.size * (0.4 + f)))
            s.fill(c, (int(p.x), int(p.y), sz, sz), special_flags=pygame.BLEND_ADD)

        if self.inp.mode == "kb" and self.state in ("play", "over"):
            mx, my = self.inp.mouse
            pygame.draw.circle(s, CYAN, (mx, my), 11, 2)
            pygame.draw.line(s, CYAN, (mx - 17, my), (mx - 6, my), 2)
            pygame.draw.line(s, CYAN, (mx + 6, my), (mx + 17, my), 2)
            pygame.draw.line(s, CYAN, (mx, my - 17), (mx, my - 6), 2)
            pygame.draw.line(s, CYAN, (mx, my + 6), (mx, my + 17), 2)

    def heart(self, s, x, y, col, filled):
        pts = [(x, y + 8), (x - 11, y - 1), (x - 11, y - 6), (x - 6, y - 10), (x, y - 5),
               (x + 6, y - 10), (x + 11, y - 6), (x + 11, y - 1)]
        if filled:
            pygame.draw.polygon(s, col, pts)
        pygame.draw.polygon(s, col, pts, 2)

    def draw_hud(self):
        s = self.canvas
        pl = self.player
        for i in range(pl.maxhp):
            self.heart(s, 30 + i * 30, 28, RED if i < pl.hp else (70, 40, 50), i < pl.hp)
        for i in range(pl.bombs):
            self.poly(s, PINK, (26 + i * 24, 62), 8, 4, 0.785, 2)
            pygame.draw.circle(s, PINK, (26 + i * 24, 62), 2)
        if pl.rapid > 0:
            self.text(s, f"RAPID {pl.rapid:0.0f}", 22, YELLOW, (18, 86), "topleft")
        if pl.spread > 0:
            self.text(s, f"SPREAD {pl.spread:0.0f}", 22, GREEN, (18, 106), "topleft")
        self.text(s, f"{self.score:,}", 46, WHITE, (W / 2, 28))
        if self.mult > 1:
            self.text(s, f"x{self.mult}", 40, YELLOW, (W / 2, 66))
            pygame.draw.rect(s, YELLOW, (W / 2 - 34, 86, 68 * clamp(self.combo_t / 2.0, 0, 1), 4))
        self.text(s, f"WAVE {max(1, self.wave)}", 30, GREY, (W - 20, 18), "topright")
        self.text(s, f"BEST {self.best:,}", 22, GREY, (W - 20, 46), "topright")
        for e in self.enemies:
            if e.kind == "boss":
                w = 420
                pygame.draw.rect(s, (60, 30, 50), (W / 2 - w / 2, 108, w, 10))
                pygame.draw.rect(s, PINK, (W / 2 - w / 2, 108, w * clamp(e.hp / e.maxhp, 0, 1), 10))
                pygame.draw.rect(s, PINK, (W / 2 - w / 2, 108, w, 10), 1)
        if self.state == "play" and self.phase in ("banner", "break") and self.phase_t > 0:
            a = clamp(min(self.phase_t, 2.0) / 0.6, 0, 1)
            col = tuple(int(v * a) for v in (PINK if "BOSS" in self.banner else CYAN))
            self.text(s, self.banner, 84, col, (W / 2, H / 2 - 150))

    def draw_menu(self, items, title, sub=None):
        s = self.canvas
        dim = pygame.Surface((W, H), pygame.SRCALPHA)
        dim.fill((0, 0, 8, 150))
        s.blit(dim, (0, 0))
        self.text(s, title, 96, CYAN, (W / 2, 190))
        if sub:
            self.text(s, sub, 30, GREY, (W / 2, 250))
        for i, it in enumerate(items):
            sel = i == self.menu
            col = WHITE if sel else GREY
            y = 340 + i * 56
            self.text(s, ("> " if sel else "") + it + (" <" if sel else ""), 52 if sel else 44, col, (W / 2, y))

    def draw_title_glow(self):
        pulse = 0.5 + 0.5 * math.sin(self.time * 2.2)
        self.add_glow(self.canvas, (int(30 + 40 * pulse), int(90 + 70 * pulse), int(120 + 80 * pulse)), (W / 2, 190), 190)

    def draw_title_extras(self):
        s = self.canvas
        pad = self.inp.pad
        if pad.connected:
            self.text(s, f"Controller: {pad.name}", 26, GREEN, (W / 2, H - 150))
        else:
            self.text(s, "No controller detected: plug one in, or use keyboard + mouse", 26, ORANGE, (W / 2, H - 150))
        lines = [
            "LEFT STICK move     RIGHT STICK aim + fire (or RT)     A / LB dash",
            "X / B / Y / RB  smart bomb     START pause     BACK fullscreen",
            "Keyboard: WASD move, mouse aim + click, SPACE dash, E bomb, ESC pause",
        ]
        for i, ln in enumerate(lines):
            self.text(s, ln, 24, GREY, (W / 2, H - 112 + i * 28))
        if self.best:
            self.text(s, f"BEST SCORE {self.best:,}", 30, YELLOW, (W / 2, 260))

    def draw(self):
        self.draw_world()
        if self.state in ("play", "pause", "over"):
            self.draw_hud()
        s = self.canvas
        if self.state == "title":
            self.draw_title_glow()
            self.draw_menu(("PLAY", "FULLSCREEN", "QUIT"), TITLE)
            self.draw_title_extras()
        elif self.state == "pause":
            self.draw_menu(("RESUME", "RESTART", "FULLSCREEN", "QUIT TO TITLE"), "PAUSED")
        elif self.state == "over":
            self.text(s, "SYSTEM FAILURE", 100, RED, (W / 2, 220))
            self.text(s, f"SCORE {self.score:,}   WAVE {self.wave}   KILLS {self.kills}", 40, WHITE, (W / 2, 300))
            if self.new_best:
                self.text(s, "NEW BEST!", 44, YELLOW, (W / 2, 350))
            else:
                self.text(s, f"BEST {self.best:,}", 34, GREY, (W / 2, 350))
            if self.over_t > 1.2:
                self.text(s, "A / ENTER: retry        B / BACKSPACE: title", 32, CYAN, (W / 2, 430))
        s.blit(self.vignette, (0, 0))
        ox = oy = 0
        if self.shake > 0:
            ox = int(random.uniform(-1, 1) * self.shake)
            oy = int(random.uniform(-1, 1) * self.shake)
        self.screen.fill((0, 0, 0))
        self.screen.blit(s, (ox, oy))

    # ---------------------------------------------------------------- main ---
    def run(self):
        while self.running:
            dt = min(self.clock.tick(FPS) / 1000.0, 1 / 30)
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    self.running = False
            self.inp.update(dt, self.player.p)
            self.update(dt)
            self.draw()
            pygame.display.flip()
        pygame.quit()

    # ------------------------------------------------------------ self test ---
    def bot(self, frame):
        """Scripted input so the game can be exercised headlessly."""
        inp = self.inp
        for a in inp.ACTIONS:
            inp.pressed[a] = False
        pl = self.player
        nearest = None
        for e in self.enemies:
            if nearest is None or (e.p - pl.p).length() < (nearest.p - pl.p).length():
                nearest = e
        t = frame / 60.0
        inp.mode = "pad"
        inp.move = V2(math.cos(t * 0.8), math.sin(t * 1.1))
        if nearest is not None:
            d = nearest.p - pl.p
            inp.aim = d.normalize() if d.length() > 1 else V2(1, 0)
        else:
            inp.aim = V2(math.cos(t), math.sin(t))
        inp.down["fire"] = True
        if frame % 150 == 20:
            inp.pressed["dash"] = True
        if frame % 600 == 300:
            inp.pressed["bomb"] = True
        if self.state in ("title", "over") and frame % 30 == 0:
            inp.pressed["confirm"] = True
        if frame == 900:
            inp.pressed["pause"] = True
        if frame == 930:
            inp.pressed["pause"] = True

    def run_selftest(self, frames, shot_dir=None, kill_at=None):
        if shot_dir:
            os.makedirs(shot_dir, exist_ok=True)
        self.state = "title"
        self.update(1 / 60)
        if shot_dir:
            self.draw()
            pygame.image.save(self.screen, os.path.join(shot_dir, "title.png"))
        for f in range(frames):
            self.bot(f)
            if self.state == "pause" and f not in (900, 930):
                pass
            if f == 1 and os.environ.get("SELFTEST_WAVE") and self.state == "play":
                self.wave = int(os.environ["SELFTEST_WAVE"]) - 1
                self.queue, self.enemies, self.markers = [], [], []
                self.next_wave()
            if os.environ.get("SELFTEST_GOD") and self.state == "play":
                self.player.hp = self.player.maxhp
            if kill_at is not None and f == kill_at and self.state == "play":
                self.player.hp = 1
                self.player.inv = 0
                self.hurt()
            self.update(1 / 60)
            self.draw()
            if shot_dir and f in (200, 520, 1000, 1500, 700):
                pygame.image.save(self.screen, os.path.join(shot_dir, f"frame{f}.png"))
        print(f"selftest ok: wave={self.wave} score={self.score} kills={self.kills} state={self.state} "
              f"enemies={len(self.enemies)} audio={self.sfx.ok} controller_api={sdlc is not None}")


def main():
    args = sys.argv[1:]
    g = Game(fullscreen="--fullscreen" in args, selftest="--selftest" in args)
    if "--selftest" in args:
        shots = None
        if "--shots" in args:
            shots = args[args.index("--shots") + 1]
        g.run_selftest(int(os.environ.get("SELFTEST_FRAMES", "2400")), shots,
                   kill_at=int(os.environ["SELFTEST_KILL"]) if "SELFTEST_KILL" in os.environ else None)
        pygame.quit()
        return
    g.run()


if __name__ == "__main__":
    main()
