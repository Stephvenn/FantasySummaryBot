"""Weekly streaming for a points basketball league: who to add and drop with the week's acquisitions.

Pure functions, no I/O (stream.py fetches the data). A player's worth is his expected points per game: his scoring rate per
minute (steadier than points per game) times the minutes he is likely to play (a teammate's absence opens some). A roster's worth is
what its best daily lineups score this week, plus a share of what the same roster scores next week, so an add is credited for the
games he'll have after Sunday and a drop is charged for what it costs then.

Past next week, only a player's keeper value counts: what he scores above replacement level (what the free-agent pool reliably
gives you, since you can stream that every week) over the rest of the season's games. A streamer at replacement level is worth
nothing to keep, so dropping him costs nothing; a core player's surplus is lost for good when he's dropped, and a breakout add's is
gained."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, replace

OUT = {"OUT", "INJURY_RESERVE", "SUSPENSION"}
MAYBE = {"DAY_TO_DAY", "QUESTIONABLE"}
END = 10**6  # "to the end of the week"
BIG_MINUTES = 24  # a teammate averaging this many minutes leaves a real hole when he's out
MAX_MINUTES = 38  # nobody plays much more than this, however many teammates are out
SPILL = 0.8  # share of an absent player's minutes his position-mates absorb (the rest goes to the rest of the rotation)
PRIOR_MINUTES = 150  # about five games of ESPN's projection, mixed into a player's recent rate so a small sample can't swing it
OUT_NEXT_WEEK = 0.5  # odds an injured player is back next week when ESPN gives no return date
RETURN_CONFIDENCE = 0.85  # odds an injured player plays once his expected return date arrives (the estimates slip)
FALLBACK_SPREAD = 0.3  # without enough games to measure, a player's game-to-game spread is about this share of his average
DECIDED = 0.97  # a week you're this likely to win counts as decided
ESTIMATE_ERROR = 0.11  # a team's expected points can be off by about this share: the model's weekly totals ran 13% high against history, +-13%
MIN_WEIGHT = 0.05  # even a lost-cause or won-already week's points still count for a little (they break a points tie)
SHORT_GAME = 0.6  # a game under this share of his usual minutes looks like an injury (or a blowout, or a minutes limit)
RETURN_FRACTION = 0.85  # a player back from injury plays at least this share of his season minutes, whatever his last few games say
LONG_TERM_DECAY = 0.85  # each week further out counts this much less than the one before (form, injuries and roles change)
PLAYOFF_WEIGHT = 1.5  # a playoff week's points count this much more: losing one ends the season
STREAM_GAMES = 2.0  # a typical streaming move adds about this many starter-games at replacement level
CORE_MARGIN = 3.0  # points per game above replacement level that make a player core (keep him) rather than a bubble player


@dataclass(frozen=True)
class Player:
    id: int
    name: str
    team: int  # NBA team id
    slots: frozenset  # lineup slots he can fill (PG, SG, ..., UT)
    value: float  # expected points per game he plays this week: rate x minutes x injury odds
    ppg: float = 0.0  # his normal output (rate x usual minutes), before this week's injury and role adjustments
    reasons: tuple = ()
    next_value: float | None = None  # the same for next week (None: same as `value`)
    spread: float = 0.0  # standard deviation of his points from game to game
    back_day: int = 0  # the first scoring period he's expected to play (ESPN's return date); 0 = no restriction


@dataclass(frozen=True)
class Stint:
    """A player holding one roster spot from day `start` to day `end` (scoring periods, inclusive). A spot's stints, in order, are
    its history for the week: the player it started with, then each player added over him."""
    player: Player
    start: int
    end: int = END
    added: bool = False
    spot: int = 0


def points_per_minute(splits: list[tuple[float, float]], projection: tuple[float, float] | None = None) -> float:
    """Fantasy points per minute from (points, minutes) for the last 7 days, last 15 and the season. They overlap, so recent minutes
    count several times over. ESPN's season projection joins as PRIOR_MINUTES of extra evidence, which steadies a small sample."""
    points = sum(p for p, m in splits if m > 0)
    minutes = sum(m for _, m in splits if m > 0)
    if projection and projection[1] > 0:
        points += PRIOR_MINUTES * projection[0] / projection[1]
        minutes += PRIOR_MINUTES
    return points / minutes if minutes else 0.0


def back_from_injury(logs: list[float], mpg_season: float | None, missed: int) -> bool:
    """His last games look injury-hit: he missed some of his team's last five games, or played well under his usual minutes in one."""
    if not mpg_season or mpg_season < 15:
        return False
    return missed >= 1 or any(m < SHORT_GAME * mpg_season for m in logs)


def expected_minutes(logs: list[float], mpg7: float | None, games7: int, mpg_season: float | None, mpg_projected: float | None, missed: int = 0) -> float:
    """Minutes he'll play: the average of his last games (the most recent show his current role), else his last 7 days, else the season.
    When those games look injury-hit, the short ones are left out and he's counted for at least RETURN_FRACTION of his season minutes:
    a player easing back from injury is still the player he was."""
    if back_from_injury(logs, mpg_season, missed):
        clean = [m for m in logs if m >= SHORT_GAME * mpg_season]
        return max(sum(clean) / len(clean) if clean else 0.0, RETURN_FRACTION * mpg_season)
    if len(logs) >= 3:
        return sum(logs) / len(logs)
    if mpg7 and games7 >= 2:
        return mpg7
    return mpg_season or mpg_projected or 0.0


def game_spread(points: list[float], usual: float) -> float:
    """Standard deviation of a player's points from game to game, from his recent games (a share of his usual output if there are too
    few). A handful of games can look steadier than a player really is, so it never falls below half that share."""
    if len(points) < 3:
        return FALLBACK_SPREAD * usual
    mean = sum(points) / len(points)
    return max(math.sqrt(sum((p - mean) ** 2 for p in points) / (len(points) - 1)), 0.5 * FALLBACK_SPREAD * usual)


def side_spread(game_noise: float, expected_remaining: float) -> float:
    """How far one team's final points can land from the expectation: its players' game-to-game swings (independent, so they partly
    cancel) plus how far the expectation itself can be off (the same for every player, so it doesn't cancel)."""
    return math.hypot(game_noise, ESTIMATE_ERROR * expected_remaining)


def _margin_z(my_points: float, their_points: float, my_spread: float, their_spread: float) -> float:
    spread = math.hypot(my_spread, their_spread)
    margin = my_points - their_points
    return margin / spread if spread > 0 else math.copysign(math.inf, margin) if margin else 0.0


def win_chance(my_points: float, their_points: float, my_spread: float, their_spread: float) -> float:
    """Chance of winning the week from each side's expected final points and spread, taking the margin as normally distributed."""
    return 0.5 * (1 + math.erf(_margin_z(my_points, their_points, my_spread, their_spread) / math.sqrt(2)))


def this_week_weight(my_points: float, their_points: float, my_spread: float, their_spread: float) -> float:
    """How much a point this week is worth next to a point in a toss-up week (1.0): the more lopsided the matchup, the less a point can
    change who wins. It follows the bell curve of the margin, so it falls smoothly from 1 as the lead grows, down to MIN_WEIGHT."""
    z = _margin_z(my_points, their_points, my_spread, their_spread)
    return max(MIN_WEIGHT, math.exp(-z * z / 2)) if math.isfinite(z) else MIN_WEIGHT


def play_prob(status: str | None) -> float:
    if status in OUT:
        return 0.0
    if status in MAYBE:
        return 0.6
    if status == "DOUBTFUL":
        return 0.3
    return 1.0


def minutes_gained(pid: int, out_mates: list[tuple[int, str, float, frozenset]], mates: list[tuple[int, float, frozenset]]) -> list[tuple[str, float]]:
    """Minutes player `pid` picks up from each absent teammate (id, name, minutes, positions). SPILL of the absent player's minutes go to
    the teammates who can play his positions (those who play at least 8 minutes), in proportion to the minutes they play now."""
    mine = next((m for m in mates if m[0] == pid), None)
    gains = []
    for oid, name, minutes, slots in out_mates:
        if oid == pid or mine is None:
            continue
        pool = [m for m in mates if m[2] & slots - {"UT"} and m[1] >= 8]
        total = sum(m[1] for m in pool)
        if total and mine in pool:
            gains.append((name, SPILL * minutes * mine[1] / total))
    return gains


def replacement_level(free_ppgs: list[float], depth: int) -> float:
    """Points per game the free-agent pool reliably gives: the `depth`-th best healthy free agent's normal output. With `depth` set to
    the weekly acquisitions, that is the level you can stream every week, so it's what a roster spot is worth without a keeper in it."""
    ranked = sorted((x for x in free_ppgs if x > 0), reverse=True)
    return ranked[min(max(depth, 1), len(ranked)) - 1] if ranked else 0.0


def future_week_weights(weeks: int, lookahead: float, playoff_from: int | None = None, long_term: float = 1.0) -> list[float]:
    """How much a point in each week after next counts next to one this week: next week counts `lookahead`, and each week after that
    LONG_TERM_DECAY less again. Weeks from `playoff_from` on (0 = the week after next) count PLAYOFF_WEIGHT more. `long_term` scales
    the lot (0 turns it off)."""
    return [long_term * lookahead * LONG_TERM_DECAY ** (k + 1) * (PLAYOFF_WEIGHT if playoff_from is not None and k >= playoff_from else 1.0)
            for k in range(max(0, weeks))]


def stream_games(team_games: list[int]) -> float:
    """Games a streamed roster spot gets in a week: streamers are picked for their schedule, so about what the busiest teams play
    (the 80th percentile of every NBA team's games that week), not the average team's."""
    ranked = sorted(team_games)
    return float(ranked[int(0.8 * (len(ranked) - 1))]) if ranked else 0.0


def keeper_value(ppg: float, replacement: float, games: list[float], weights: list[float], streamed: list[float] | None = None) -> float:
    """What holding a player is worth after next week, in this week's points: for each future week, what he scores in his games
    (expected, so an injured player's are already cut) above what a streamed spot scores in that week (replacement level in
    `streamed` games; his own games if not given), weighted by `future_week_weights`. His light weeks count against him (his spot
    can't be streamed while he holds it); a total below zero is nothing, since he can just be dropped."""
    streamed = streamed if streamed is not None else games
    return max(0.0, sum(w * (ppg * g - replacement * sg) for g, sg, w in zip(games, streamed, weights)))


def acquisition_cost(replacement: float, season_left: int | None, weeks_left: int, weekly_limit: int) -> float:
    """What an acquisition is worth later, in points, when a season-long cap means spending one now leaves one fewer for later weeks:
    a typical stream's gain (STREAM_GAMES at replacement level) times how scarce they are (0 when the cap can't bind)."""
    if season_left is None or weeks_left <= 0 or weekly_limit <= 0:
        return 0.0
    return STREAM_GAMES * replacement * max(0.0, 1 - season_left / (weeks_left * weekly_limit))


def tier(ppg: float, replacement: float) -> str:
    """core: clearly better than the wire, keep him. bubble: a little better. stream: no better than the wire, so his spot is the one
    to churn every week."""
    return "core" if ppg - replacement >= CORE_MARGIN else "bubble" if ppg > replacement else "stream"


def roles(ppgs: dict[int, float], replacement: float, bar: float, spots: int, protected: set[int] = frozenset()) -> dict[int, str]:
    """Each rostered player's role. Core and bubble are judged per game against replacement level (`tier`): what you'd hold in his place
    if you couldn't stream it. A streamed spot does better than that (`bar`: replacement level in the busy schedules streamers are
    picked for), but only as many spots can be streamed as there are acquisitions a week (`spots`), so the weakest players under that
    bar who can be dropped fill those, lowest first, and the rest stay bubble."""
    out = {pid: tier(ppg, replacement) for pid, ppg in ppgs.items()}
    for pid in [pid for pid, role in out.items() if role == "stream" and pid in protected]:
        out[pid] = "bubble"  # never dropped, so his spot can't be churned
    streamed = sum(1 for role in out.values() if role == "stream")
    for pid in sorted((pid for pid, role in out.items() if role == "bubble" and pid not in protected and ppgs[pid] < bar), key=ppgs.get):
        if streamed >= spots:
            break
        out[pid], streamed = "stream", streamed + 1
    return out


def _val(p: Player, nxt: bool) -> float:
    return p.next_value if nxt and p.next_value is not None else p.value


def day_lineup(players: list[Player], slots: dict[str, int], nxt: bool = False) -> tuple[float, list[Player]]:
    """The best starting lineup from the players who have a game: the highest-value players that can all be placed in a slot.
    Greedy is exact here (assignments to slots form a matroid), checking each one with an augmenting-path match."""
    units = [name for name, n in slots.items() for _ in range(n)]
    owner: list[Player | None] = [None] * len(units)

    def place(p: Player, seen: set[int]) -> bool:
        for i, u in enumerate(units):
            if u in p.slots and i not in seen:
                seen.add(i)
                if owner[i] is None or place(owner[i], seen):
                    owner[i] = p
                    return True
        return False

    started = [p for p in sorted(players, key=lambda p: (-_val(p, nxt), p.id)) if _val(p, nxt) > 0 and place(p, set())]
    return sum(_val(p, nxt) for p in started), started


def week_total(stints: list[Stint], days: list[int], games: dict[int, set[int]], slots: dict[str, int], nxt: bool = False) -> tuple[float, int]:
    """Expected points that count over the days, and how many starter-games that is."""
    points, count = 0.0, 0
    for d in days:
        playing = [s.player for s in stints if s.start <= d <= s.end and d in games.get(s.player.team, ()) and d >= s.player.back_day]
        pts, started = day_lineup(playing, slots, nxt)
        points, count = points + pts, count + len(started)
    return points, count


def week_spread(stints: list[Stint], days: list[int], games: dict[int, set[int]], slots: dict[str, int]) -> float:
    """How far a week's points can swing: every game a lineup starts adds its player's game-to-game variance."""
    variance = 0.0
    for d in days:
        playing = [s.player for s in stints if s.start <= d <= s.end and d in games.get(s.player.team, ()) and d >= s.player.back_day]
        variance += sum(p.spread ** 2 for p in day_lineup(playing, slots)[1])
    return math.sqrt(variance)


def next_week_total(stints: list[Stint], last: int, next_days: list[int], games: dict[int, set[int]], slots: dict[str, int]) -> float:
    """What the roster you hold on the last day of the week scores next week, if you make no more moves."""
    held = [Stint(s.player, next_days[0], END) for s in stints if s.start <= last <= s.end] if next_days else []
    return week_total(held, next_days, games, slots, nxt=True)[0] if held else 0.0


@dataclass
class _State:
    stints: list[Stint]
    this: dict[int, tuple[float, int]]  # day -> (points, starters)
    nxt: float
    kept: float  # keeper value of the roster held at the end of the week
    score: float  # this week's points + lookahead x next week's + keeper value


def plan_moves(roster: list[Player], free_agents: list[Player], days: list[int], games: dict[int, set[int]], slots: dict[str, int],
               moves_left: int, protected: set[int], open_spots: int = 0, min_gain: float = 5.0, pool: int = 30,
               next_days: list[int] | None = None, lookahead: float = 0.0, reserve: int = 0, reserve_gain: float = 25.0, beam: int = 6,
               this_weight: float = 1.0, keeper: dict[int, float] | None = None, move_cost: float = 0.0) -> dict:
    """Spend up to `moves_left` acquisitions on the add, drop and start day that raise the score the most, keeping the `beam` best
    partial plans at each step (so a pair of moves that only works together can still be found). A swap can land anywhere in a roster
    spot's week, so someone added earlier can be replaced later (a midweek swap, which uses another acquisition) and a short stream
    can slot in before a later one. Protected players are never dropped. The last `reserve` acquisitions are only spent on a move
    worth at least `reserve_gain`, so there is one left when somebody gets hurt. `this_weight` scales this week's points against next
    week's when choosing moves (turn it down once the week is decided); the points reported for each move are never scaled. `keeper`
    is each player's keeper value (see `keeper_value`): the roster held at the end of the week is credited with it, so dropping a
    core player costs his rest of season and a breakout add earns his. Each move must also beat `move_cost` (see `acquisition_cost`)."""
    keeper = keeper or {}
    if not days:
        return {"before": {"points": 0.0, "games": 0, "next_points": 0.0}, "after": {"points": 0.0, "games": 0, "next_points": 0.0}, "moves": []}
    last, next_days = days[-1], list(next_days or [])
    blank = lambda i: Player(-1 - i, "", 0, frozenset(), 0.0)  # noqa: E731  an open roster spot
    stints0 = [Stint(p, days[0], last, spot=i) for i, p in enumerate(roster)]
    stints0 += [Stint(blank(i), days[0], last, spot=len(roster) + i) for i in range(max(0, open_spots))]
    by_id = {s.player.id: s.player for s in stints0} | {p.id: p for p in free_agents}

    lineups: dict[tuple, tuple[float, int]] = {}

    def lineup(ids: tuple, nxt: bool) -> tuple[float, int]:
        key = (ids, nxt)
        if key not in lineups:
            pts, started = day_lineup([by_id[i] for i in ids], slots, nxt)
            lineups[key] = (pts, len(started))
        return lineups[key]

    def on(stints: list[Stint], d: int) -> tuple[float, int]:
        ids = tuple(sorted(s.player.id for s in stints if s.start <= d <= s.end and s.player.slots and d in games.get(s.player.team, ())
                           and d >= s.player.back_day))
        return lineup(ids, False)

    next_cache: dict[frozenset, float] = {}

    def kept(stints: list[Stint]) -> float:
        return sum(keeper.get(s.player.id, 0.0) for s in stints if s.start <= last <= s.end and s.player.slots)

    def following(stints: list[Stint]) -> float:
        held = frozenset(s.player.id for s in stints if s.start <= last <= s.end and s.player.slots)
        if held not in next_cache:
            next_cache[held] = sum(lineup(tuple(sorted(i for i in held if d in games.get(by_id[i].team, ()) and d >= by_id[i].back_day)), True)[0]
                                    for d in next_days)
        return next_cache[held]

    def state(stints: list[Stint], this: dict[int, tuple[float, int]], nxt: float) -> _State:
        k = kept(stints)
        spent = move_cost * sum(1 for s in stints if s.added)
        return _State(stints, this, nxt, k, this_weight * sum(v[0] for v in this.values()) + lookahead * nxt + k - spent)

    start = state(stints0, {d: on(stints0, d) for d in days}, following(stints0) if lookahead else 0.0)
    left_this = lambda p: sum(1 for d in days if d in games.get(p.team, ()) and d >= p.back_day)  # noqa: E731
    left_next = lambda p: sum(1 for d in next_days if d in games.get(p.team, ()) and d >= p.back_day)  # noqa: E731
    # Someone with no games left this week can still be worth adding (on the last day) for next week's.
    candidates = sorted((p for p in free_agents if p.value > 0 and (left_this(p) or (lookahead and left_next(p)))),
                        key=lambda p: -p.value * (this_weight * left_this(p) + lookahead * left_next(p)) - keeper.get(p.id, 0.0))[:pool]

    best, frontier = start, [start]
    for step in range(max(0, moves_left)):
        need_gain = reserve_gain if step >= moves_left - reserve else min_gain
        top: list[tuple[float, int]] = []  # the beam's scores, smallest first, so the one to beat is top[0]
        found: dict[tuple, _State] = {}
        for parent in frontier:
            taken = {s.player.id for s in parent.stints}
            for a in candidates:
                if a.id in taken:
                    continue
                a_days = [d for d in days if d in games.get(a.team, ()) and d >= a.back_day]
                a_next = lookahead * (a.value if a.next_value is None else a.next_value) * left_next(a) + keeper.get(a.id, 0.0)
                for t in a_days + ([last] if lookahead and left_next(a) and last not in a_days else []):
                    for s in parent.stints:
                        if not (s.start <= t <= s.end) or s.player.id in protected or (s.added and s.start == t):
                            continue
                        need = max(need_gain, top[0][0] - parent.score) if len(top) == beam else need_gain
                        # Adding a player can raise a roster's score by at most his own worth, so skip a move that can't reach `need`.
                        if this_weight * a.value * sum(1 for d in a_days if t <= d <= s.end) + (a_next if s.end == last else 0.0) < need + move_cost:
                            continue
                        trial = [x for x in parent.stints if x is not s] + [replace(s, end=t - 1), Stint(a, t, s.end, True, s.spot)]
                        this = dict(parent.this)
                        this.update({d: on(trial, d) for d in days if t <= d <= s.end})
                        child = state(trial, this, following(trial) if lookahead and s.end == last else parent.nxt)
                        if child.score - parent.score < need:
                            continue
                        sig = tuple(sorted((x.player.id, x.start, x.end) for x in trial if x.start <= x.end and x.player.slots))
                        if sig in found:
                            continue
                        found[sig] = child
                        heapq.heappush(top, (child.score, len(found)))
                        if len(top) > beam:
                            heapq.heappop(top)
        frontier = sorted(found.values(), key=lambda c: -c.score)[:beam]
        if not frontier:
            break
        if frontier[0].score > best.score:
            best = frontier[0]

    def summary(st: _State) -> dict:
        return {"points": round(sum(v[0] for v in st.this.values()), 1), "games": sum(v[1] for v in st.this.values()),
                "next_points": round(following(st.stints) if next_days else 0.0, 1), "long_term": round(st.kept, 1)}

    return {"before": summary(start), "after": summary(best), "moves": _moves(best.stints, days, next_days, games, slots, keeper)}


def _moves(stints: list[Stint], days: list[int], next_days: list[int], games: dict[int, set[int]], slots: dict[str, int],
           keeper: dict[int, float] | None = None) -> list[dict]:
    """The adds in the order they'd be made. Each carries the player he replaces and what he's worth given the others: the plan's
    points with him minus the points if that one move weren't made. (Adding them up one at a time would credit a move with
    only what it adds if made first, which misleads when moves depend on each other.)"""
    adds = sorted((s for s in stints if s.added), key=lambda s: (s.start, s.spot))
    spots: dict[int, list[Stint]] = {}
    for s in sorted(stints, key=lambda s: (s.start, s.added)):
        spots.setdefault(s.spot, []).append(s)

    def roster(done: set[int]) -> list[Stint]:  # the roster with only these adds made; whoever he replaced stays until the next add
        out = []
        for chain in spots.values():
            kept = [x for x in chain if not x.added or id(x) in done]
            out += [replace(x, end=(kept[i + 1].start - 1) if i + 1 < len(kept) else days[-1]) for i, x in enumerate(kept)]
        return out

    keeper = keeper or {}

    def worth(done: set[int]) -> tuple[float, int, float, float]:
        held = roster(done)
        pts, n = week_total(held, days, games, slots)
        kept = sum(keeper.get(x.player.id, 0.0) for x in held if x.start <= days[-1] <= x.end)
        return pts, n, next_week_total(held, days[-1], next_days, games, slots), kept

    everyone = {id(s) for s in adds}
    full = worth(everyone)
    moves = []
    for s in adds:
        pts, n, nxt, kept = worth(everyone - {id(s)})
        dropped = spots[s.spot][spots[s.spot].index(s) - 1].player
        moves.append({"day": s.start, "add": s.player.name, "drop": dropped.name or None, "points": round(full[0] - pts, 1),
                      "games": full[1] - n, "next_week_points": round(full[2] - nxt, 1), "long_term_points": round(full[3] - kept, 1),
                      "reasons": list(s.player.reasons)})
    return moves
