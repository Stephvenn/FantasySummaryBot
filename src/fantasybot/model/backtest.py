"""Walk-forward backtest: for each season, train only on earlier seasons, predict every
fantasy-relevant player's season (points per game x games), and compare with what happened.

    python -m fantasybot.model.backtest                 # PPR, 2016-2025
    python -m fantasybot.model.backtest --rec 0.5 --from 2019

Baselines:
  fair baseline  last season's points per game and games, but told the same preseason facts the
                 model gets: who isn't on the active roster at week 1 (they get the typical games
                 such players play) and each rookie's draft pick (a pick-only model)
  last season    repeat last year; every rookie gets the average rookie season
  3-year         weighted average of the last three seasons

Rank correlation (Spearman of projected vs actual season points, 1 = perfect) for three groups,
all chosen from preseason information only:
  draftable   the players fantasy drafts are about: the top 32 QB / 64 RB / 80 WR / 32 TE by last
              season's points, plus rookies drafted in the top 64. The hardest and the headline.
  active      everyone on an active roster going into week 1
  all         every fantasy-relevant player, including the cut, injured and practice-squad ones
              who are easy to rank last
Plus ppg error (average miss in points per game, players with 4+ games) and top-N hit (share
of the predicted top 12 QB/TE, 24 RB, 30 WR who finished top N).
"""

from __future__ import annotations

import argparse
import math
from collections import defaultdict
from statistics import mean

from ..net import DiskCache, budget
from .data import depth_chart, games, week1_rosters, weekly_stats
from .features import Row, SeasonData, attach_outcomes, build_rows, points, season_games
from .fit import MIN_GAMES, MIN_ROWS, POSITIONS, Projector, Ridge

TOP_N = {"QB": 12, "RB": 24, "WR": 30, "TE": 12}
DRAFTABLE = {"QB": 32, "RB": 64, "WR": 80, "TE": 32}  # veterans, by last season's points
DRAFTABLE_ROOKIE_PICK = 64
FIRST_DATA = 2010
FIRST_TRAIN = 2013  # needs three seasons of history behind it


def _ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2
        i = j + 1
    return ranks


def spearman(a: list[float], b: list[float]) -> float:
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = mean(ra), mean(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    var = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return cov / var if var else 0.0


def last_season_points(r: Row) -> float:
    return r.x.get("ppg1", 0.0) * r.x.get("games1", 0.0) * season_games(r.season - 1)


def draftable(rows: list[Row], pos: str) -> list[Row]:
    vets = sorted((r for r in rows if r.pos == pos and not r.rookie), key=lambda r: -last_season_points(r))[: DRAFTABLE[pos]]
    rookies = [r for r in rows if r.pos == pos and r.rookie and r.x["pick"] <= math.log(DRAFTABLE_ROOKIE_PICK)]
    return vets + rookies


def baselines(train: list[Row]) -> dict[str, callable]:
    """Simple rules to beat."""
    rookie_ppg = {p: mean([r.ppg for r in train if r.pos == p and r.rookie and (r.games or 0) >= MIN_GAMES] or [0]) for p in POSITIONS}
    rookie_g = {p: mean([(r.games or 0) / season_games(r.season) for r in train if r.pos == p and r.rookie] or [0.5]) for p in POSITIONS}
    # Fair baseline: the typical games share of players not active at week 1, and a pick-only rookie model.
    inactive_g = {p: mean([(r.games or 0) / season_games(r.season) for r in train if r.pos == p and not r.rookie and r.x["inactive"]] or [0.3])
                  for p in POSITIONS}
    by_pick = {}
    for p in POSITIONS:
        rk = [r for r in train if r.pos == p and r.rookie]
        scored = [r for r in rk if (r.games or 0) >= MIN_GAMES]
        if len(scored) >= MIN_ROWS:
            by_pick[p] = (Ridge(("pick",)).fit([r.x for r in scored], [r.ppg for r in scored]),
                          Ridge(("pick",)).fit([r.x for r in rk], [(r.games or 0) / season_games(r.season) for r in rk]))

    def last(r: Row):
        if r.rookie:
            return rookie_ppg[r.pos], rookie_g[r.pos] * season_games(r.season)
        return r.x["ppg1"] or r.x["ppg3"], max(r.x["games1"], 0.25) * season_games(r.season)

    def three(r: Row):
        if r.rookie:
            return rookie_ppg[r.pos], rookie_g[r.pos] * season_games(r.season)
        return r.x["ppg3"], r.x["games3"] * season_games(r.season)

    def fair(r: Row):
        if r.rookie and r.pos in by_pick:
            ppg_m, games_m = by_pick[r.pos]
            return max(0.0, ppg_m.predict(r.x)), min(1.0, max(0.0, games_m.predict(r.x))) * season_games(r.season)
        ppg, games = last(r)
        return ppg, (inactive_g[r.pos] * season_games(r.season) if r.x["inactive"] else games)

    return {"fair baseline": fair, "last season": last, "3-year": three}


def evaluate(rows: list[Row], predict: dict[str, callable]) -> dict[str, dict[str, dict[str, float]]]:
    """Metrics per method per position for one season."""
    out: dict[str, dict[str, dict[str, float]]] = defaultdict(dict)
    for pos in POSITIONS:
        group = [r for r in rows if r.pos == pos]
        n = TOP_N[pos]
        preds = {m: {r.id: f(r) for r in group} for m, f in predict.items()}
        actual_top = {r.id for r in sorted(group, key=lambda r: -(r.total or 0))[:n]}
        populations = {"draftable": draftable(rows, pos), "active": [r for r in group if not r.x["inactive"]], "all": group}
        for m, p in preds.items():
            total = lambda rs: [p[r.id][0] * p[r.id][1] for r in rs]  # noqa: E731
            scored = [r for r in group if (r.games or 0) >= MIN_GAMES]
            top = {pid for pid in sorted(p, key=lambda i: -(p[i][0] * p[i][1]))[:n]}
            out[m][pos] = {
                **{name: spearman(total(rs), [r.total or 0 for r in rs]) for name, rs in populations.items()},
                "ppg error": mean(abs(p[r.id][0] - r.ppg) for r in scored) if scored else 0.0,
                "top-N hit": len(top & actual_top) / n,
            }
    return out


def load(seasons: range, rec: float, cache: DiskCache) -> tuple[dict[int, SeasonData], dict[int, dict]]:
    sched = games(cache)
    rosters = {s: week1_rosters(s, cache) for s in seasons}
    kickoff = {s: min((g["gameday"] for g in sched if int(g["season"]) == s and g["gameday"]), default=f"{s}-09-05") for s in seasons}
    data = {s: SeasonData(s, weekly_stats(s, cache), sched, rec, depth_chart(s, kickoff[s], cache)) for s in seasons}
    return data, rosters


TUNING_LAST = 2022  # features were chosen on 2016-2022; later seasons are the holdout
# A plainly regressed model (last-season and 3-year ppg, games, age, draft pick, roster status): no depth chart, no curve term,
# no team change. The full model's gain over THIS is what the extra features really buy; the "fair baseline" has no regression at all.
LEAN_DROP = ("ppg3_sq", "team_change", "depth", "starter")

FEATURE_GROUPS = {
    "depth chart (starter or backup)": ("depth", "starter"),
    "roster status (reserve, released, practice squad)": ("inactive",),
    "availability (games played)": ("games1", "games3"),
    "elite production curve (ppg3 squared)": ("ppg3_sq",),
    "draft pick": ("pick",),
    "age": ("age_dev", "age_over"),
    "team change": ("team_change",),
}


def run(first: int, last: int, rec: float, cache: DiskCache, drop: tuple[str, ...] = ()) -> dict:
    data, rosters = load(range(FIRST_DATA, last + 1), rec, cache)
    rows_by_season = {}
    for s in range(FIRST_TRAIN, last + 1):
        history = {y: data[y] for y in (s - 1, s - 2, s - 3) if y in data}
        rows = build_rows(s, history, rosters[s], data[s])
        attach_outcomes(rows, data[s])
        rows_by_season[s] = rows

    results, model = {}, None
    for s in range(first, last + 1):
        train = [r for y, rows in rows_by_season.items() if y < s for r in rows]
        model = Projector(drop=drop).fit(train)
        lean = Projector(drop=drop + tuple(f for f in LEAN_DROP if f not in drop)).fit(train)
        methods = {"model": model.project, "lean regression": lean.project, **baselines(train)}
        results[s] = evaluate(rows_by_season[s], methods)
    return {"results": results, "model": model, "rows": rows_by_season}


def inseason(first: int, last: int, rec: float, cache: DiskCache, cut_weeks=(4, 6, 9), priors=(0, 1, 2, 3, 4, 6, 1000),
             share_priors=(0, 4, 8, 16, 1000), returned_priors=(None,)) -> dict:
    """How much weight a player's actual scoring should get against his preseason projection.
    For each season, cut it after week w, predict the rest of the season as
    blend_ppg(preseason ppg, points so far, games so far, prior) x games share x weeks left, where
    the games share blends the preseason share with the share of games played so far (`share_priors`,
    in weeks, the same way; `returned_priors`, if given, is used instead for players who played in
    week w, i.e. are back on the field),
    and score the ranking of rest-of-season points over the draftable group. prior 0 = actual only,
    1000 = preseason only."""
    from .project import blend_ppg, blend_share

    data, rosters = load(range(FIRST_DATA, last + 1), rec, cache)
    rows_by_season = {}
    for s in range(FIRST_TRAIN, last + 1):
        rows = build_rows(s, {y: data[y] for y in (s - 1, s - 2, s - 3) if y in data}, rosters[s], data[s])
        attach_outcomes(rows, data[s])
        rows_by_season[s] = rows
    scores: dict[tuple[int, float], list[float]] = defaultdict(list)
    for s in range(first, last + 1):
        model = Projector().fit([r for y, rows in rows_by_season.items() if y < s for r in rows])
        weekly: dict[str, dict[int, float]] = defaultdict(dict)
        for r in weekly_stats(s, cache):
            weekly[r["id"]][r["week"]] = points(r, rec)
        for w in cut_weeks:
            for pos in POSITIONS:
                pool = draftable(rows_by_season[s], pos)
                actual = [sum(v for wk, v in weekly[r.id].items() if wk > w) for r in pool]
                for k in priors:
                    for g in share_priors:
                        for back in returned_priors:
                            pred = []
                            for r in pool:
                                ppg, games_ = model.project(r)
                                so_far = [v for wk, v in weekly[r.id].items() if wk <= w]
                                g_used = back if back is not None and w in weekly[r.id] else g
                                share = blend_share(games_ / season_games(s), len(so_far), w, g_used)
                                pred.append(blend_ppg(ppg, sum(so_far), len(so_far), k) * share * (season_games(s) + 1 - w))
                            scores[(w, k, g if back is None else (g, back))].append(spearman(pred, actual))
    return {key: mean(v) for key, v in scores.items()}


def report(results: dict) -> str:
    methods = list(next(iter(results.values())))
    lines = []
    for metric, better in (("draftable", "rank corr, higher"), ("active", "rank corr, higher"), ("all", "rank corr, higher"),
                           ("ppg error", "lower"), ("top-N hit", "higher")):
        lines.append(f"\n{metric} ({better} is better), average over {len(results)} seasons")
        lines.append(f"{'':14}" + "".join(f"{p:>8}" for p in POSITIONS) + f"{'all':>8}")
        for m in methods:
            vals = [mean(results[s][m][p][metric] for s in results) for p in POSITIONS]
            lines.append(f"{m:14}" + "".join(f"{v:8.3f}" for v in vals) + f"{mean(vals):8.3f}")
    lines.append("\ndraftable rank corr by season (all positions)")
    lines.append(f"{'':14}" + "".join(f"{s:>7}" for s in results))
    for m in methods:
        lines.append(f"{m:14}" + "".join(f"{mean(results[s][m][p]['draftable'] for p in POSITIONS):7.3f}" for s in results))
    lines += _periods(results)
    return "\n".join(lines)


def _paired(results: dict, seasons: list[int], a: str, b: str) -> tuple[float, float]:
    """Mean and standard error of (a - b) draftable rank correlation across seasons."""
    diffs = [mean(results[s][a][p]["draftable"] - results[s][b][p]["draftable"] for p in POSITIONS) for s in seasons]
    if len(diffs) < 2:
        return (diffs[0] if diffs else 0.0), 0.0
    m = mean(diffs)
    return m, (sum((d - m) ** 2 for d in diffs) / (len(diffs) - 1)) ** 0.5 / len(diffs) ** 0.5


def _periods(results: dict) -> list[str]:
    """Draftable rank corr for the tuning seasons and the untouched holdout, reported separately."""
    spans = {"tuning": [s for s in results if s <= TUNING_LAST], "holdout": [s for s in results if s > TUNING_LAST]}
    spans = {k: v for k, v in spans.items() if v}
    methods = list(next(iter(results.values())))
    lines = ["\ndraftable rank corr (all positions), tuning seasons (2016-2022) and holdout (2023+) reported separately"]
    lines.append(f"{'':48}" + "".join(f"{k + ' ' + str(len(v)) + 'y':>16}" for k, v in spans.items()))
    for m in methods:
        lines.append(f"{m:48}" + "".join(f"{mean(mean(results[s][m][p]['draftable'] for p in POSITIONS) for s in v):16.3f}" for v in spans.values()))
    for a, b in (("model", "fair baseline"), ("model", "lean regression"), ("lean regression", "fair baseline")):
        if a in methods and b in methods:
            cells = "".join(f"{'%+.3f +/- %.3f' % _paired(results, v, a, b):>16}" for v in spans.values())
            lines.append(f"gain: {a} over {b}".ljust(48) + cells)
    lines.append("(gains are mean +/- standard error over seasons, paired by season)")
    return lines


def calibration_check(rec: float, cache: DiskCache) -> str:
    """Dynasty value factors fitted on early start seasons and scored on later ones: error of the projected four-season
    points above replacement with no factors, with age-group factors, and with age-and-position factors."""
    from .value import YEARS, calibration_cells, current_season, fit_factors

    cells = calibration_cells(rec, cache, current_season() - 1, 6)
    lines = ["Four-season points above replacement: error on start seasons held out of the factor fit (RMSE / bias, projected - actual)"]
    for split in (2018, 2019, 2020):
        train, test = [c for c in cells if c["start"] < split], [c for c in cells if c["start"] >= split]
        by_age, by_pos = fit_factors(train, False), fit_factors(train, True)
        row = []
        for name, f in (("none", None), ("age", by_age), ("age+position", by_pos)):
            errs = []
            for c in test:
                fs = ([1.0] * (YEARS + 1) if f is None else f.get(f"{c['group']}|{c['pos']}") or f.get(c["group"]) or [1.0] * (YEARS + 1))
                errs.append(sum(a * b for a, b in zip(fs[1:], c["projected"][1:])) - sum(c["actual"][1:]))
            row.append(f"{name}: {mean(e * e for e in errs) ** 0.5:4.0f} / {mean(errs):+4.0f}")
        lines.append(f"  fit before {split} ({len(train)} player-seasons), test on {len(test)}:  " + "   ".join(row))
    return "\n".join(lines)


def _score(results: dict, population: str = "draftable") -> float:
    return mean(results[s]["model"][p][population] for s in results for p in POSITIONS)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot.model.backtest", description="Backtest the player projection model")
    p.add_argument("--from", dest="first", type=int, default=2016)
    p.add_argument("--to", dest="last", type=int, default=2025)
    p.add_argument("--rec", type=float, default=1.0, help="points per reception (1 = PPR)")
    p.add_argument("--ablate", action="store_true", help="also re-run without each feature group, to see what helps")
    p.add_argument("--calibration", action="store_true", help="check the dynasty calibration factors on seasons held out of the fit")
    p.add_argument("--inseason", action="store_true", help="tune how actual scoring is blended in during the season")
    args = p.parse_args(argv)
    if args.calibration:
        print(calibration_check(args.rec, DiskCache()))
        return
    if args.inseason:
        res = inseason(args.first, args.last, args.rec, DiskCache())
        weeks = sorted({w for w, _, _ in res})
        print("Rest-of-season rank corr (draftable) after week w, by ppg prior and games-share prior (0 = actual only, 1000 = preseason only)")
        print(f"{'ppg':>5}{'share':>7}" + "".join(f"{'wk ' + str(w):>8}" for w in weeks) + f"{'mean':>8}")
        for k, g in sorted({(k, g) for _, k, g in res}):
            vals = [res[(w, k, g)] for w in weeks]
            print(f"{k:>5}{g:>7}" + "".join(f"{v:8.3f}" for v in vals) + f"{mean(vals):8.3f}")
        return
    out = run(args.first, args.last, args.rec, DiskCache())
    print(report(out["results"]))
    if args.ablate:
        base = _score(out["results"])
        print("\nWithout each feature group (change in rank corr, draftable / all; negative = the group helps):")
        for name, feats in FEATURE_GROUPS.items():
            res = run(args.first, args.last, args.rec, DiskCache(), feats)["results"]
            print(f"  {name:52} {_score(res) - base:+.4f} / {_score(res, 'all') - _score(out['results'], 'all'):+.4f}")
    print("\nWhat the latest model leans on (points per game, one standard deviation of each feature):")
    for pos in POSITIONS:
        m = out["model"].models.get((pos, "vet", "ppg"))
        if m:
            print(f"  {pos}: " + ", ".join(f"{k} {v:+}" for k, v in list(m.weights().items())[:6]))
    print("\n" + budget.summary())


if __name__ == "__main__":
    main()
