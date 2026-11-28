"""Season simulation for the basketball streaming plan: compare streaming strategies in a league where nobody else streams.

A pool of players whose true points per game drift week to week (form, role changes, breakouts, injuries). Nine rivals hold their
drafted rosters all season and set their best lineup; we use the real planner (analysis/streaming.py) with 4 acquisitions a week.
Strategies: none (never stream), week (this week only), next (the default: next week at 50%), long<w> (plus the rest of the
season at weight w, judged against a player's own games), longS<w> (the same against a streamed spot's games, as stream.py does).

    .venv/bin/python scripts/simulate_streaming.py 1 next     # one season (seed 1); prints JSON
    .venv/bin/python scripts/simulate_streaming.py --compare 6 none next longS0.5   # mean over seeds 1-6 (slow: ~20 s a season)

The planner sees only noisy estimates of each player's true rate; points are scored from the true rate plus game-to-game noise.
"""

import random
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fantasybot.analysis.streaming import (Player, day_lineup, future_week_weights, keeper_value, plan_moves, replacement_level,  # noqa: E402
                                           stream_games)

TEAMS, ROSTER, WEEKS, MOVES, POOL = 10, 13, 20, 4, 320
SLOTS = {"G": 2, "F": 2, "C": 1, "UT": 5}
POS = [frozenset({"G", "UT"}), frozenset({"F", "UT"}), frozenset({"C", "F", "UT"}), frozenset({"G", "F", "UT"})]
REGULAR = 17  # weeks 18-20 are the playoffs


def season(seed):
    rng = random.Random(seed)
    days = 7 * (WEEKS + 1)
    games = {t: {d for d in range(1, days + 1) if rng.random() < 0.49} for t in range(30)}  # ~3.4 games a week, uneven by week
    true = {i: max(4.0, 52 * (0.985 ** i) + rng.gauss(0, 3)) for i in range(POOL)}  # a star-heavy curve, like real fantasy points
    team = {i: rng.randrange(30) for i in range(POOL)}
    slots = {i: POS[rng.randrange(4)] for i in range(POOL)}
    # Each week: drift, breakouts, injuries (weeks out).
    path, out = [], []
    hurt = {i: 0 for i in range(POOL)}
    for w in range(WEEKS + 2):
        for i in range(POOL):
            true[i] = max(3.0, true[i] + rng.gauss(0, 1.2) + (rng.random() < 0.01) * rng.uniform(6, 14))
            hurt[i] = hurt[i] - 1 if hurt[i] > 0 else (rng.randint(1, 4) if rng.random() < 0.03 else 0)
        path.append(dict(true))
        out.append({i for i in range(POOL) if hurt[i] > 0})
    return rng, games, team, slots, path, out


def draft():  # snake draft over the top players; we pick 5th
    order = []
    for r in range(ROSTER):
        order += list(range(TEAMS)) if r % 2 == 0 else list(reversed(range(TEAMS)))
    rosters = {t: [] for t in range(TEAMS)}
    for pick, t in enumerate(order):
        rosters[t].append(pick)
    return rosters


def run(seed, strategy):
    rng, games, team, slots, path, out = season(seed)
    rosters = draft()
    me = 4
    noise = random.Random(seed * 7 + 1)
    my_pts, wins = 0.0, 0
    playoff_pts = 0.0
    for w in range(WEEKS):
        days = list(range(7 * w + 1, 7 * w + 8))
        nxt = list(range(7 * w + 8, 7 * w + 15))
        truth, hurt = path[w], out[w]
        owned = {p for r in rosters.values() for p in r}

        def est(i, ww=w):  # what the planner sees: a noisy, lagged read of the true rate
            return 0.0 if i in out[ww] else max(0.0, 0.5 * path[max(0, ww - 1)][i] + 0.5 * path[ww][i] + noise.gauss(0, 2.0))

        def P(i):
            v = est(i)
            nv = 0.0 if i in out[w + 1] and i in out[w] else v if v else 0.5 * path[w][i]
            return Player(i, str(i), team[i], slots[i], v, v or path[w][i], next_value=nv)

        if strategy != "none":
            mine = [P(i) for i in rosters[me]]
            free = [P(i) for i in range(POOL) if i not in owned]
            keeper = {}
            look = 0.0 if strategy == "week" else 0.5
            if strategy.startswith("long"):
                lt = float(strategy.lstrip("longS") or 1)
                fut = [list(range(7 * k + 1, 7 * k + 8)) for k in range(w + 2, WEEKS)]
                weights = future_week_weights(len(fut), look, playoff_from=max(0, REGULAR - (w + 2)), long_term=lt)
                repl = replacement_level([p.ppg for p in free if p.value > 0], MOVES)
                sg = [stream_games([sum(1 for d in wk if d in games[t]) for t in range(30)]) for wk in fut] if strategy.startswith("longS") else None
                for p in mine + free:
                    keeper[p.id] = keeper_value(p.ppg, repl, [sum(1 for d in wk if d in games[p.team]) for wk in fut], weights, sg)
            plan = plan_moves(mine, free, days, games, SLOTS, MOVES, set(), next_days=nxt, lookahead=look, keeper=keeper, reserve=0)
            by = {}
            # Replay the plan's moves onto real rosters: (day, add, drop) chains.
            for m in plan["moves"]:
                by.setdefault(m["drop"], []).append(m)
            held = list(rosters[me])
            st = []
            for i in held:
                start, cur = days[0], i
                chain = []
                while str(cur) in by:
                    m = by.pop(str(cur))[0]
                    chain.append((cur, start, m["day"] - 1))
                    start, cur = m["day"], int(m["add"])
                chain.append((cur, start, days[-1]))
                st += chain
            rosters[me] = [c for c, s, e in st if e == days[-1]]
        else:
            st = [(i, days[0], days[-1]) for i in rosters[me]]

        def score(stint_list):
            total = 0.0
            for d in days:
                playing = [Player(i, "", team[i], slots[i], truth[i] + noise.gauss(0, 0.25 * truth[i]))
                           for i, s, e in stint_list if s <= d <= e and d in games[team[i]] and i not in hurt]
                # set the lineup on expected (true) values, score the realised ones
                exp = sorted(playing, key=lambda p: -truth[p.id])
                _, started = day_lineup([Player(p.id, "", p.team, p.slots, truth[p.id]) for p in exp], SLOTS)
                ids = {p.id for p in started}
                total += sum(p.value for p in playing if p.id in ids)
            return total

        mine_w = score(st)
        rivals = [score([(i, days[0], days[-1]) for i in rosters[t]]) for t in range(TEAMS) if t != me]
        my_pts += mine_w
        wins += sum(mine_w > r for r in rivals) / len(rivals)  # all-play win share this week
        if w >= REGULAR:
            playoff_pts += mine_w
    core = sorted(rosters[me], key=lambda i: -path[WEEKS - 1][i])
    return my_pts, wins, playoff_pts, sum(path[WEEKS - 1][i] for i in core[:10])


if __name__ == "__main__":
    import json

    if sys.argv[1] == "--compare":
        n, strategies = int(sys.argv[2]), sys.argv[3:]
        res = {s: [run(seed, s) for seed in range(1, n + 1)] for s in strategies}
        print(f"{'strategy':10} {'season pts':>11} {'all-play win%':>14} {'playoff pts':>12} {'end top-10 ppg':>15}")
        for s, rows in res.items():
            print(f"{s:10} {statistics.mean(r[0] for r in rows):11.0f} {100 * statistics.mean(r[1] for r in rows) / WEEKS:13.1f}% "
                  f"{statistics.mean(r[2] for r in rows):12.0f} {statistics.mean(r[3] for r in rows):15.1f}")
    else:
        print(json.dumps([int(sys.argv[1]), sys.argv[2], run(int(sys.argv[1]), sys.argv[2])]))
