# main.py v1 — checkers engine (bitboard alpha-beta, TT, killers, history,
# capture quiescence, iterative deepening to a fixed node budget). Deterministic:
# no clock, no randomness. Talks to the env at MAKEFUN_ENV_URL.
import json
import os
import sys
import urllib.error
import urllib.request

ENV_URL = os.environ.get("MAKEFUN_ENV_URL") or sys.exit("MAKEFUN_ENV_URL is not set")
FILES = "abcdefgh"

# ---- board tables ----
STEP = []
JUMP = []
for sq in range(32):
    r, f = sq >> 2, (sq & 3) * 2 + (sq >> 2 & 1)
    for dr, df in ((1, -1), (1, 1), (-1, -1), (-1, 1)):
        r1, f1 = r + dr, f + df
        STEP.append(r1 * 4 + (f1 >> 1) if 0 <= r1 < 8 and 0 <= f1 < 8 else -1)
        r2, f2 = r + 2 * dr, f + 2 * df
        JUMP.append(r2 * 4 + (f2 >> 1) if 0 <= r2 < 8 and 0 <= f2 < 8 else -1)

CROWN = (0xF0000000, 0xF)
_ADV = [0, 0, 2, 4, 7, 11, 16, 0]
PSTM = []
PSTK = []
for sq in range(32):
    r, f = sq >> 2, (sq & 3) * 2 + (sq >> 2 & 1)
    m = _ADV[r]
    if 2 <= r <= 5 and 2 <= f <= 5:
        m += 3
    if f == 0 or f == 7:
        m -= 1
    if r == 0:
        m += 8 if f in (2, 6) else (4 if f == 4 else 0)
    PSTM.append(m)
    PSTK.append(3 * (min(f, 7 - f) + min(r, 7 - r)) - 6)

MATE = 100000
NODES = [0]
LIMIT = [12000]
ABORT = [False]
TOTAL = [0]
TT = {}
KILL = {}
HIST = [0] * 2048


def gen_caps_from(sq, start, taken, occ, them, king, dirs, out, crown):
    any_jump = False
    for d in dirs:
        land = JUMP[sq * 4 + d]
        if land < 0 or (occ >> land) & 1:
            continue
        mid = STEP[sq * 4 + d]
        if not (them >> mid) & 1:
            continue
        any_jump = True
        t = taken | (1 << mid)
        if not king and (crown >> land) & 1:
            mv = start | (land << 5) | (t << 10) | (1 << 42)
            if mv not in out:
                out.append(mv)
        else:
            gen_caps_from(land, start, t, occ & ~(1 << mid), them & ~(1 << mid),
                          king, dirs, out, crown)
    if not any_jump and taken:
        mv = start | (sq << 5) | (taken << 10)
        if mv not in out:
            out.append(mv)


def gen(b, w, k, side):
    us = b if side == 0 else w
    them = w if side == 0 else b
    occ = b | w
    crown = CROWN[side]
    dirs_man = (0, 1) if side == 0 else (2, 3)
    out = []
    m = us
    while m:
        bit = m & -m
        sq = bit.bit_length() - 1
        m ^= bit
        king = (k >> sq) & 1
        dirs = (0, 1, 2, 3) if king else dirs_man
        gen_caps_from(sq, sq, 0, occ ^ bit, them, king, dirs, out, crown)
    if out:
        return out, True
    m = us
    while m:
        bit = m & -m
        sq = bit.bit_length() - 1
        m ^= bit
        king = (k >> sq) & 1
        dirs = (0, 1, 2, 3) if king else dirs_man
        for d in dirs:
            to = STEP[sq * 4 + d]
            if to >= 0 and not (occ >> to) & 1:
                cr = 1 if (not king and (crown >> to) & 1) else 0
                out.append(sq | (to << 5) | (cr << 42))
    return out, False


def evaluate(b, w, k):
    mat = 0
    pos = 0
    m = b
    while m:
        bit = m & -m
        sq = bit.bit_length() - 1
        m ^= bit
        if (k >> sq) & 1:
            mat += 130
            pos += PSTK[sq]
        else:
            mat += 100
            pos += PSTM[sq]
    m = w
    while m:
        bit = m & -m
        sq = bit.bit_length() - 1
        m ^= bit
        if (k >> sq) & 1:
            mat -= 130
            pos -= PSTK[31 - sq]
        else:
            mat -= 100
            pos -= PSTM[31 - sq]
    pieces = bin(b | w).count("1")
    return mat + pos + mat * (24 - pieces) // 96


def apply_move(b, w, k, side, mv):
    fr = mv & 31
    to = (mv >> 5) & 31
    taken = (mv >> 10) & 0xFFFFFFFF
    cr = (mv >> 42) & 1
    if side == 0:
        nb = (b ^ (1 << fr)) | (1 << to)
        nw = w & ~taken
    else:
        nw = (w ^ (1 << fr)) | (1 << to)
        nb = b & ~taken
    nk = k & ~taken
    if (k >> fr) & 1:
        nk = (nk ^ (1 << fr)) | (1 << to)
    elif cr:
        nk = nk | (1 << to)
    return nb, nw, nk, 0 if taken else None


def search(b, w, k, side, quiet, depth, alpha, beta, ply):
    NODES[0] += 1
    if LIMIT[0] and NODES[0] >= LIMIT[0]:
        ABORT[0] = True
        return 0
    if quiet >= 40:
        return 0
    moves, caps = gen(b, w, k, side)
    n = len(moves)
    if n == 0:
        return -MATE + ply
    if depth <= 0 and not caps:
        s = evaluate(b, w, k)
        return (s if side == 0 else -s) + n + 4
    if depth < 0:
        depth = 0
    key = (b, w, k, side, quiet)
    tt = TT.get(key)
    tt_move = -1
    if tt is not None:
        ts, td, tf, tm = tt
        tt_move = tm
        if td >= depth:
            if tf == 1:
                return ts
            if tf == 2 and ts >= beta:
                return ts
            if tf == 3 and ts <= alpha:
                return ts
    kl = KILL.get(ply, (-1, -1))

    def okey(mv):
        if mv == tt_move:
            return 1 << 30
        c = (mv >> 10) & 0xFFFFFFFF
        if c:
            return (1 << 29) + (bin(c).count("1") * 4 + bin(c & k).count("1")) * 8 + ((mv >> 42) & 1)
        if (mv >> 42) & 1:
            return 1 << 28
        if mv == kl[0]:
            return (1 << 27) + 1
        if mv == kl[1]:
            return 1 << 27
        return HIST[side * 1024 + (mv & 1023)]

    moves.sort(key=okey, reverse=True)
    alpha0 = alpha
    best = -MATE - 1
    best_mv = moves[0]
    for mv in moves:
        taken = (mv >> 10) & 0xFFFFFFFF
        cr = (mv >> 42) & 1
        nb, nw, nk, _ = apply_move(b, w, k, side, mv)
        nq = 0 if taken else quiet + 1
        sc = -search(nb, nw, nk, side ^ 1, nq, depth - 1, -beta, -alpha, ply + 1)
        if ABORT[0]:
            return 0
        if sc > best:
            best = sc
            best_mv = mv
        if sc > alpha:
            alpha = sc
        if alpha >= beta:
            if not taken and not cr:
                if kl[0] != mv:
                    KILL[ply] = [mv, kl[0]]
                HIST[side * 1024 + (mv & 1023)] += depth * depth + 1
            break
    TT[key] = (best, depth, 3 if best <= alpha0 else (2 if best >= beta else 1), best_mv)
    return best


def budget():
    # per-move node budget, shrinking as the trial's total node spend grows
    t = TOTAL[0]
    if t > 6000000:
        return 4000
    if t > 4000000:
        return 6000
    if t > 2500000:
        return 9000
    return 12000


def root_search(b, w, k, side, quiet, max_depth=14):
    moves, _ = gen(b, w, k, side)
    if len(moves) == 1:
        return moves[0]
    order = list(moves)
    best_mv = order[0]
    for d in range(1, max_depth + 1):
        LIMIT[0] = 0 if d == 1 else budget()
        NODES[0] = 0
        ABORT[0] = False
        scores = []
        alpha = -MATE - 1
        for mv in order:
            taken = (mv >> 10) & 0xFFFFFFFF
            nb, nw, nk, _ = apply_move(b, w, k, side, mv)
            nq = 0 if taken else quiet + 1
            sc = -search(nb, nw, nk, side ^ 1, nq, d - 1, -MATE - 1, -alpha, 1)
            if ABORT[0]:
                break
            scores.append((sc, mv))
            if sc > alpha:
                alpha = sc
        else:
            scores.sort(reverse=True)
            order = [mv for _, mv in scores]
            best_mv = order[0]
            TOTAL[0] += NODES[0]
            if scores[0][0] >= MATE - 100:
                break
            continue
        TOTAL[0] += NODES[0]
        break
    return best_mv


def find_path(b, w, k, side, mv):
    """Reconstruct the squares of a multi-jump move for the env's move string."""
    fr = mv & 31
    to = (mv >> 5) & 31
    taken = (mv >> 10) & 0xFFFFFFFF
    us = b if side == 0 else w
    them = w if side == 0 else b
    king = (k >> fr) & 1
    dirs = (0, 1, 2, 3) if king else ((0, 1) if side == 0 else (2, 3))
    crown = CROWN[side]
    path = [fr]

    def dfs(sq, taken_left, occ, th):
        if sq == to and not taken_left:
            return True
        if not taken_left:
            return False
        for d in dirs:
            land = JUMP[sq * 4 + d]
            if land < 0 or (occ >> land) & 1:
                continue
            mid = STEP[sq * 4 + d]
            if not (taken_left >> mid) & 1:
                continue
            if not king and (crown >> land) & 1:
                if land == to and taken_left == (1 << mid):
                    path.append(land)
                    return True
                continue
            path.append(land)
            if dfs(land, taken_left & ~(1 << mid), occ & ~(1 << mid), th & ~(1 << mid)):
                return True
            path.pop()
        return False

    occ = (b | w) ^ (1 << fr)
    if taken:
        dfs(fr, taken, occ, them)
    else:
        path.append(to)
    return path


def parse_pos(position):
    parts = position.split()
    s = parts[0]
    b = w = k = 0
    for i, ch in enumerate(s):
        if ch == 'b':
            b |= 1 << i
        elif ch == 'B':
            b |= 1 << i
            k |= 1 << i
        elif ch == 'w':
            w |= 1 << i
        elif ch == 'W':
            w |= 1 << i
            k |= 1 << i
    return b, w, k, 0 if parts[1] == 'b' else 1, int(parts[2])


def sq_name(sq):
    r, f = sq >> 2, (sq & 3) * 2 + (sq >> 2 & 1)
    return FILES[f] + str(r + 1)


def post(path, body):
    req = urllib.request.Request(
        ENV_URL + path,
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    # the env is local: never route it through any HTTP proxy
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        sys.exit(f"{path}: HTTP {e.code} {e.read().decode(errors='replace')}")


def choose(position):
    b, w, k, side, quiet = parse_pos(position)
    mv = root_search(b, w, k, side, quiet)
    path = find_path(b, w, k, side, mv)
    return "".join(sq_name(sq) for sq in path)


while True:
    g = post("/game", {})
    if g["status"] == "done":
        break
    while g["status"] == "your_move":
        g = post("/move", {"game": g["game"], "move": choose(g["position"])})
    print(f"game {g['game']}: {g['outcome']} by {g['reason']} "
          f"(level {g.get('level')}, total_nodes {TOTAL[0]})", file=sys.stderr)
print(f"done: {g.get('wins')} won, {g.get('draws')} drawn, {g.get('losses')} lost",
      file=sys.stderr)
