"""Neon Snake - a 2D .NTA game written in Python.

Classic snake, drawn in neon. Steer a glowing serpent around a dark grid,
eat the pulsing orbs, and never touch a wall or your own tail. Every orb
makes you longer and a little faster. Your best score is written to disk and
survives a reboot.

Controls
    ARROWS / WASD     steer
    SPACE             start, or pause while playing
    R                 restart after a game over
    ESC / BACKSPACE   quit

Rendering goes through OpenGL immediate mode, resolved with ctypes, so this
module has no third-party dependency. When the runtime reports gl_major == 0
(headless / CPU path) every draw call is skipped and only the simulation runs.
"""

import ctypes
import json
import math
import os
import random

# --- NTA ABI event types (mirror nta/include/nta.h) -------------------
EV_KEY_DOWN = 0
EV_KEY_UP = 1
EV_AXIS = 2
EV_BUTTON = 3
EV_QUIT = 4
EV_FOCUS = 5

# SDL2 scancodes.
SC_ESCAPE = 41
SC_BACKSPACE = 42
SC_RETURN = 40
SC_SPACE = 44
SC_LEFT = 80
SC_RIGHT = 79
SC_UP = 82
SC_DOWN = 81
SC_A = 4
SC_D = 7
SC_W = 26
SC_S = 22
SC_R = 21

# --- GL constants -----------------------------------------------------
GL_QUADS = 0x0007
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100
GL_BLEND = 0x0BE2
GL_SRC_ALPHA = 0x0302
GL_ONE = 1
GL_ONE_MINUS_SRC_ALPHA = 0x0303

_gl = None
_gl_tried = False


def _load_gl():
    """Resolve the handful of GL entry points we need, once."""
    global _gl, _gl_tried
    if _gl_tried:
        return _gl
    _gl_tried = True
    lib = None
    for name in ("libGL.so.1", "libGL.so"):
        try:
            lib = ctypes.CDLL(name)
            break
        except OSError:
            continue
    if lib is None:
        return None

    def bind(fn, restype, argtypes):
        f = getattr(lib, fn)
        f.restype = restype
        f.argtypes = argtypes
        return f

    f = ctypes.c_float
    _gl = {
        "ClearColor": bind("glClearColor", None, [f, f, f, f]),
        "Clear": bind("glClear", None, [ctypes.c_uint]),
        "Begin": bind("glBegin", None, [ctypes.c_uint]),
        "End": bind("glEnd", None, []),
        "Color4f": bind("glColor4f", None, [f, f, f, f]),
        "Vertex2f": bind("glVertex2f", None, [f, f]),
        "Enable": bind("glEnable", None, [ctypes.c_uint]),
        "Disable": bind("glDisable", None, [ctypes.c_uint]),
        "BlendFunc": bind("glBlendFunc", None, [ctypes.c_uint, ctypes.c_uint]),
    }
    return _gl


# --- board ------------------------------------------------------------
COLS = 28
ROWS = 20
STEP_START = 0.135          # seconds per move at score 0
STEP_MIN = 0.062            # fastest the snake ever gets
STEP_GAIN = 0.0035          # shaved off per orb eaten

DIRS = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}

_state = {}


def _save_path():
    """Where the high score lives. Survives reboots; the package dir does not."""
    base = os.environ.get("NOVOS_SAVE_DIR")
    if not base:
        xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "share"
        )
        base = os.path.join(xdg, "novos", "saves")
    return os.path.join(base, "neon-snake.json")


def _load_high():
    try:
        with open(_save_path(), "r", encoding="utf-8") as f:
            return int(json.load(f).get("high", 0))
    except (OSError, ValueError, TypeError):
        return 0


def _save_high(value):
    path = _save_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"high": int(value)}, f)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        print("[neon-snake] could not save high score: %s" % exc)
        return False


def _reset(keep_high=True):
    high = _state.get("high", 0) if keep_high else 0
    _state.update(
        snake=[(COLS // 2, ROWS // 2), (COLS // 2 - 1, ROWS // 2), (COLS // 2 - 2, ROWS // 2)],
        dir="right",
        pending=None,
        food=(COLS - 6, ROWS // 2),
        score=0,
        high=high,
        step=STEP_START,
        acc=0.0,
        started=False,
        paused=False,
        over=False,
        t=0.0,
        frames=0,
        flash=0.0,
        eat_pulse=0.0,
        left=False,
        right=False,
        quit=False,
    )


_reset(keep_high=False)


def _free_cells():
    taken = set(_state["snake"])
    return [
        (x, y)
        for y in range(ROWS)
        for x in range(COLS)
        if (x, y) not in taken
    ]


def _place_food():
    free = _free_cells()
    _state["food"] = random.choice(free) if free else (-1, -1)


# --- ABI callbacks ----------------------------------------------------
def nta_init(width, height, game_root, fps, flags):
    _reset(keep_high=False)
    random.seed(0x5EA5E)
    _state["high"] = _load_high()
    # Headless smoke tests have no way to press SPACE.
    if os.environ.get("NTA_AUTOSTART") == "1":
        _state["started"] = True
    print(
        "[neon-snake] init %dx%d fps=%d high=%d save=%s"
        % (width, height, fps, _state["high"], _save_path())
    )
    return 0


def nta_update(dt):
    if dt <= 0.0:
        return
    if dt > 0.1:            # a stalled frame must not teleport the snake
        dt = 0.1
    s = _state
    s["t"] += dt
    s["frames"] += 1
    if s["flash"] > 0.0:
        s["flash"] = max(0.0, s["flash"] - dt * 2.2)
    if s["eat_pulse"] > 0.0:
        s["eat_pulse"] = max(0.0, s["eat_pulse"] - dt * 3.0)

    if not s["started"] or s["over"] or s["paused"]:
        return

    s["acc"] += dt
    while s["acc"] >= s["step"]:
        s["acc"] -= s["step"]
        _step()
        if s["over"]:
            break


def _step():
    s = _state
    if s["pending"] and s["pending"] != OPPOSITE[s["dir"]]:
        s["dir"] = s["pending"]
    s["pending"] = None

    dx, dy = DIRS[s["dir"]]
    hx, hy = s["snake"][0]
    nx, ny = hx + dx, hy + dy

    if nx < 0 or nx >= COLS or ny < 0 or ny >= ROWS:
        _die()
        return
    if (nx, ny) in s["snake"][:-1]:
        _die()
        return

    s["snake"].insert(0, (nx, ny))
    if (nx, ny) == s["food"]:
        s["score"] += 1
        s["eat_pulse"] = 1.0
        s["step"] = max(STEP_MIN, STEP_START - s["score"] * STEP_GAIN)
        if s["score"] > s["high"]:
            s["high"] = s["score"]
        _place_food()
        if s["food"] == (-1, -1):     # board full: a perfect run
            _die()
    else:
        s["snake"].pop()


def _die():
    s = _state
    s["over"] = True
    s["flash"] = 1.0
    if s["score"] >= s["high"]:
        s["high"] = s["score"]
        _save_high(s["high"])


def nta_render(w, h, gl_major):
    if gl_major <= 0:
        return                      # CPU / headless path: nothing to draw
    gl = _load_gl()
    if gl is None:
        return

    s = _state
    # Fit the board inside a 4:3-ish frame, letterboxed.
    board_w = 1.72
    board_h = board_w * ROWS / COLS
    sx = (h / w) if w > h else 1.0
    sy = (w / h) if h > w else 1.0

    def v(x, y):
        gl["Vertex2f"](x * sx, y * sy)

    def quad(cx, cy, hx, hy):
        v(cx - hx, cy - hy)
        v(cx + hx, cy - hy)
        v(cx + hx, cy + hy)
        v(cx - hx, cy + hy)

    def cell(cx, cy, inset=0.0):
        """Cell centre -> world centre, with a half-size in world units."""
        cw = board_w / COLS
        ch = board_h / ROWS
        return (
            -board_w / 2 + (cx + 0.5) * cw,
            -board_h / 2 + (cy + 0.5) * ch,
            cw * 0.5 - inset,
            ch * 0.5 - inset,
        )

    gl["ClearColor"](0.015, 0.012, 0.035, 1.0)
    gl["Clear"](GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
    gl["Enable"](GL_BLEND)
    gl["BlendFunc"](GL_SRC_ALPHA, GL_ONE)          # additive: neon glow

    # Grid.
    gl["Begin"](GL_QUADS)
    for gy in range(ROWS):
        for gx in range(COLS):
            if (gx + gy) % 2:
                continue
            x, y, hw, hh = cell(gx, gy, 0.0)
            gl["Color4f"](0.10, 0.05, 0.22, 0.30)
            quad(x, y, hw, hh)
    gl["End"]()

    # Food: pulsing orb with a halo.
    fx, fy, fw, fh = cell(s["food"][0], s["food"][1], 0.0)
    pulse = 0.75 + 0.25 * math.sin(s["t"] * 6.0)
    gl["Begin"](GL_QUADS)
    gl["Color4f"](1.0, 0.25, 0.55, 0.22 * pulse)
    quad(fx, fy, fw * 1.9, fh * 1.9)
    gl["Color4f"](1.0, 0.35, 0.65, 0.55 * pulse)
    quad(fx, fy, fw * 1.25, fh * 1.25)
    gl["Color4f"](1.0, 0.85, 0.95, 1.0)
    quad(fx, fy, fw * 0.55, fh * 0.55)
    gl["End"]()

    # Snake: head brightest, tail fading, each segment haloed.
    gl["Begin"](GL_QUADS)
    n = max(1, len(s["snake"]))
    for i, (cxx, cyy) in enumerate(s["snake"]):
        x, y, hw, hh = cell(cxx, cyy, 0.0)
        k = 1.0 - (i / n) * 0.65
        if i == 0:
            gl["Color4f"](0.55, 1.0, 0.95, 0.30)
            quad(x, y, hw * 1.45, hh * 1.45)
            gl["Color4f"](0.75, 1.0, 1.0, 1.0)
            quad(x, y, hw * 0.80, hh * 0.80)
        else:
            gl["Color4f"](0.15, 0.95, 0.85, 0.16 * k)
            quad(x, y, hw * 1.30, hh * 1.30)
            gl["Color4f"](0.10, 0.85, 0.75, 0.85 * k)
            quad(x, y, hw * 0.72, hh * 0.72)
    gl["End"]()

    # Board frame.
    gl["Begin"](GL_QUADS)
    gl["Color4f"](0.35, 0.85, 1.0, 0.55)
    t = 0.006
    quad(0.0, board_h / 2, board_w / 2 + t, t)
    quad(0.0, -board_h / 2, board_w / 2 + t, t)
    quad(board_w / 2, 0.0, t, board_h / 2 + t)
    quad(-board_w / 2, 0.0, t, board_h / 2 + t)
    gl["End"]()

    # HUD: score on the left, best on the right, above the board.
    hud_y = board_h / 2 + 0.085
    _draw_number(gl, v, s["score"], -board_w / 2, hud_y, 0.075, 0.014, (0.55, 1.0, 0.95))
    best = str(int(s["high"]))
    _draw_number(
        gl, v, s["high"], board_w / 2 - len(best) * 0.075 * 0.62 * 1.45, hud_y, 0.075, 0.014,
        (1.0, 0.45, 0.75),
    )

    if s["over"]:
        gl["Begin"](GL_QUADS)
        gl["Color4f"](1.0, 0.20, 0.35, 0.30 + 0.25 * math.sin(s["t"] * 7.0))
        quad(0.0, 0.0, board_w / 2, board_h / 2)
        gl["End"]()

    gl["Disable"](GL_BLEND)


# --- 7-segment digits (no font dependency) ----------------------------
_DIGITS = (0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F)


def _draw_number(gl, v, value, x, y, hgt, thick, rgb):
    """Draw `value` left-to-right starting at (x, y) in world units."""
    gl["Begin"](GL_QUADS)
    gl["Color4f"](rgb[0], rgb[1], rgb[2], 1.0)
    wid = hgt * 0.62
    gap = wid * 0.45
    for ch in str(int(value)):
        d = _DIGITS[ord(ch) - 48]
        mid = y + hgt * 0.5
        segs = (
            (0, x, y + hgt, x + wid, y + hgt),
            (1, x + wid, mid, x + wid, y + hgt),
            (2, x + wid, y, x + wid, mid),
            (3, x, y, x + wid, y),
            (4, x, y, x, mid),
            (5, x, y + hgt, x, mid),
            (6, x, mid, x + wid, mid),
        )
        for bit, x0, y0, x1, y1 in segs:
            if not (d >> bit) & 1:
                continue
            if y0 == y1:
                v(x0, y0 - thick * 0.5)
                v(x1, y1 - thick * 0.5)
                v(x1, y1 + thick * 0.5)
                v(x0, y0 + thick * 0.5)
            else:
                v(x0 - thick * 0.5, y0)
                v(x0 + thick * 0.5, y0)
                v(x1 + thick * 0.5, y1)
                v(x1 - thick * 0.5, y1)
        x += wid + gap
    gl["End"]()


# --- input ------------------------------------------------------------
def nta_event(etype, a, b, value):
    s = _state
    if etype == EV_QUIT:
        s["quit"] = True
        return
    if etype == EV_FOCUS:
        s["left"] = s["right"] = False
        return
    if etype != EV_KEY_DOWN:
        return

    if a in (SC_ESCAPE, SC_BACKSPACE):
        s["quit"] = True
    elif a == SC_SPACE:
        if not s["started"]:
            s["started"] = True
        elif not s["over"]:
            s["paused"] = not s["paused"]
    elif a == SC_R and s["over"]:
        _reset(keep_high=True)
        s["started"] = True
    elif a in (SC_UP, SC_W):
        s["pending"] = "up"
    elif a in (SC_DOWN, SC_S):
        s["pending"] = "down"
    elif a in (SC_LEFT, SC_A):
        s["pending"] = "left"
    elif a in (SC_RIGHT, SC_D):
        s["pending"] = "right"


def nta_audio(count, rate, channels):
    return None          # silence


def nta_quit_request():
    return 1 if _state.get("quit") else 0


def nta_shutdown():
    s = _state
    if s["score"] > s["high"]:
        s["high"] = s["score"]
    _save_high(s["high"])
    print(
        "[neon-snake] shutdown score=%d high=%d frames=%d"
        % (s["score"], s["high"], s["frames"])
    )
