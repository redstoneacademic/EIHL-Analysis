"""Run with: streamlit run app.py"""
from datetime import datetime
import json
import pandas as pd
import streamlit as st
import hockey
from team_pdf import build_team_pdf

st.set_page_config(page_title="Commentary Desk", page_icon="🏒", layout="wide")


@st.cache_data(ttl=3600, show_spinner=False)
def seasons():
    return hockey.discover_seasons()


@st.cache_data(ttl=3600, show_spinner=False)
def stages(season):
    return hockey.discover_stages(season)


@st.cache_data(ttl=1800, show_spinner=False)
def data(season, stage):
    """Fetch season context; revision 3 invalidates pre-GSAA cached bundles."""
    return hockey.load_season(season, stage)


def fmt(value, digits=1, suffix=""):
    return "—" if pd.isna(value) else f"{value:,.{digits}f}{suffix}"


STAT_DECIMALS = {"S%": 1, "FO%": 1, "SV%": 1, "MIN": 0}


def show_table(frame, columns=None):
    if frame.empty:
        st.info("No matching published statistics.")
        return
    cols = [c for c in (columns or list(frame)) if c in frame]
    st.dataframe(frame[cols], hide_index=True, use_container_width=True,
                 column_config={c: st.column_config.NumberColumn(format=f"%.{STAT_DECIMALS.get(c, 2)}f")
                                for c in cols if c in STAT_DECIMALS or pd.api.types.is_float_dtype(frame[c])})


# Match Preview: scope is deliberately limited to the verified 2026/27 league mapping.
TRACKING_ROOT = "https://s3.eu-west-1.amazonaws.com/eihl.hokejovyzapis.cz"


def tracking_json(path):
    from urllib.request import urlopen
    with urlopen(f"{TRACKING_ROOT}/{path}", timeout=8) as response:
        return json.load(response)


@st.cache_data(ttl=900, show_spinner=False)
def preview_schedule():
    rows = tracking_json("league-matches/2026/3.json")["matches"]
    if not rows or any(str(m["league_id"]) != "3" or str(m["season"]) != "2026" for m in rows):
        raise ValueError("Tracking schedule did not match the selected competition.")
    return sorted({m["id"]: m for m in rows if m["status"] == "AFTER_MATCH"}.values(),
                  key=lambda m: (m["start_date"], m["id"]), reverse=True)


@st.cache_data(ttl=3600, show_spinner=False)
def preview_tracking(match_id, home_id, away_id, date):
    from math import isfinite

    m = tracking_json(f"visualization/shots/{match_id}.json")["match"]
    if (str(m["id"]), str(m["home_id"]), str(m["visitor_id"]), m["date"]) != (
            str(match_id), str(home_id), str(away_id), date):
        raise ValueError("Tracking metadata does not match the fixture.")
    shots = m["shots"]
    story = m["xGStory"]["xGPeriod"]
    totals = m["deserve2win"]
    if m["status"] != "AFTER_MATCH":
        # Game 7137's Tracking feed retained a stale LIVE flag. The finished
        # official box score verifies 0:1, attempts 40:59 and SOG 25:31.
        # https://www.eliteleague.co.uk/game/7137-gla-bel/team-stats
        if (str(match_id), date, m["status"]) != ("4456", "2026-10-23", "LIVE"):
            raise ValueError("Tracking is not final.")
        counts = [(sum(str(s["team_id"]) == str(tid) for s in shots),
                   sum(str(s["team_id"]) == str(tid) and s["match_shot_resutl_id"] in (1, 4) for s in shots))
                  for tid in (home_id, away_id)]
        if totals.get("score") != "0:1" or counts != [(40, 25), (59, 31)] or not {"1", "2", "3"} <= set(story):
            raise ValueError("Tracking does not match the completed box score.")
    out = {"periods": story}
    for label, tid, key in [("home", home_id, "homeExGoals"), ("guest", away_id, "visitorExGoals")]:
        events = [s for s in shots if str(s["team_id"]) == str(tid)]
        xg = float(totals[key])
        if not events or not isfinite(xg) or xg < 0:
            raise ValueError("Missing or invalid shot data.")
        out[label] = {"SOG": sum(s["match_shot_resutl_id"] in (1, 4) for s in events),
                      "xG": xg, "HD": sum(s.get("xG_type") == "HD" for s in events)}
    return out


def preview_team_games(games, name):
    return [m for m in games if name in (m["home"]["name"], m["guest"]["name"])]


def preview_sides(m, name):
    return ("home", "guest") if m["home"]["name"] == name else ("guest", "home")


def preview_score(m, name):
    side, other = preview_sides(m, name)
    final = m["results"]["score"]["final"]
    return final[f"score_{side}"], final[f"score_{other}"]


PREVIEW_RESULT_MEASURES = ("Record (W–L–OTL/SOL)", "Goals for / game", "Goals against / game")


def preview_summary(games, name, tracked):
    size = len(games)
    score = [preview_score(m, name) for m in games]
    wins = sum(f > a for f, a in score)
    otl = sum(f < a and (m["results"].get("extra_time") or m["results"].get("shooting"))
              for (f, a), m in zip(score, games))
    stats = {"Games": str(size), PREVIEW_RESULT_MEASURES[0]: f"{wins}–{size - wins - otl}–{otl}" if size else "—"}
    rates = {PREVIEW_RESULT_MEASURES[0]: (2 * wins + otl) / (2 * size) if size else None}

    def show_rate(label, value, decimals=2, suffix=""):
        rates[label] = value
        stats[label] = fmt(value, decimals, suffix)

    def average(total, count):
        return total / count if count else None

    show_rate("Goals for / game", average(sum(f for f, _ in score), size))
    show_rate("Goals against / game", average(sum(a for _, a in score), size))
    paired = [(tracked[m["id"]], *preview_sides(m, name)) for m in games if m["id"] in tracked]
    count = len(paired)
    stats["Tracking coverage"] = f"{count}/{size} games"
    values = {k: (sum(b[s][k] for b, s, _ in paired), sum(b[o][k] for b, _, o in paired))
              for k in ("SOG", "xG", "HD")}
    for label, key in [("Shots on goal", "SOG"), ("Expected goals", "xG")]:
        f, a = values[key]
        show_rate(f"{label} for / game", average(f, count))
        show_rate(f"{label} against / game", average(a, count))
        show_rate(f"{label} share", average(100 * f, f + a), 1, "%")
    show_rate("High-danger attempts for / game", average(values["HD"][0], count))
    show_rate("High-danger attempts against / game", average(values["HD"][1], count))
    return stats, rates, count


def preview_ranks(windows, summaries, season_complete, last_five=False):
    from math import isclose

    out = {name: {} for name in summaries}
    measures = next(iter(summaries.values()))[1] if summaries else ()
    for measure in measures:
        lower_better = "against / game" in measure
        results_only = measure in PREVIEW_RESULT_MEASURES
        eligible = {
            name: rates[measure]
            for name, (_, rates, tracked) in summaries.items()
            if season_complete[name] and windows[name] and (not last_five or len(windows[name]) == 5)
            and (results_only or tracked == len(windows[name])) and rates[measure] is not None
        }
        for name, value in eligible.items():
            ahead = sum((other < value if lower_better else other > value)
                        and not isclose(other, value, rel_tol=1e-12, abs_tol=1e-12)
                        for other in eligible.values())
            out[name][measure] = f"{ahead + 1}/{len(eligible)}" if len(eligible) > 1 else "—"
    return out


@st.cache_data(ttl=600, show_spinner=False)
def preview_league_tracking(fixtures):
    from concurrent.futures import ThreadPoolExecutor

    def read(fixture):
        match_id = fixture[0]
        try:
            return match_id, preview_tracking(*fixture)
        except Exception:
            return match_id, None

    with ThreadPoolExecutor(max_workers=8) as pool:
        return {i: v for i, v in pool.map(read, fixtures) if v is not None}


def show_match_preview(bundle, teams, focus, opponent, source_mode):
    st.markdown("### Season vs last five")
    if source_mode == "Saved snapshot":
        st.info("Match Preview uses the online match feed. Saved snapshots only contain the existing season tables.")
        return
    if bundle["season"] != 57 or bundle["stage"] not in (None, 1):
        st.info("This first preview covers the 2026/27 regular-season league only. Select it in the sidebar.")
        return
    st.caption("2026/27 EIHL league only · last five completed league games for each team, not their last five meetings.")
    try:
        with st.spinner("Loading league results…"):
            games = preview_schedule()
    except Exception:
        st.warning("The league results feed is temporarily unavailable. The rest of the Desk is unaffected.")
        return
    selected = (focus, opponent)
    gp = teams.set_index("Team")["GP"]
    by_team = {name: preview_team_games(games, name) for name in gp.index}
    if any(not by_team.get(name) for name in selected):
        st.info("No completed league games found for one of these teams.")
        return
    season_complete = {name: pd.notna(gp[name]) and int(gp[name]) == len(team_games)
                       for name, team_games in by_team.items()}
    if not all(season_complete.values()):
        st.warning("The match feed and standings disagree on games played for some teams. Those teams are excluded from ranks until the feeds agree.")
    fixtures = tuple((m["id"], m["home"]["id"], m["guest"]["id"], m["start_date"][:10]) for m in games)

    with st.spinner("Loading league-wide shots and xG for rankings…"):
        tracked = preview_league_tracking(fixtures)

    last_five = {name: rows[:5] for name, rows in by_team.items()}
    season_summary = {name: preview_summary(rows, name, tracked) for name, rows in by_team.items()}
    last_five_summary = {name: preview_summary(rows, name, tracked) for name, rows in last_five.items()}
    season_rank = preview_ranks(by_team, season_summary, season_complete)
    last_five_rank = preview_ranks(last_five, last_five_summary, season_complete, last_five=True)

    for column, name in zip(st.columns(2), selected):
        with column:
            st.markdown(f"#### {name}")
            season, recent = season_summary[name][0], last_five_summary[name][0]
            df = pd.DataFrame({
                "Measure": list(season), "Season": list(season.values()),
                "Season rank": [season_rank[name].get(label, "—") for label in season],
                "Last Five": list(recent.values()),
                "Last five rank": [last_five_rank[name].get(label, "—") for label in season],
            })
            st.dataframe(df, hide_index=True, use_container_width=True, height=492,
                         column_config={"Season rank": st.column_config.TextColumn("Rank", width="small"),
                                        "Last five rank": st.column_config.TextColumn("Rank", width="small")})
    st.caption("Rank = place / eligible teams. Ties share rank. Record is ranked by points percentage; lower is better for against measures. Games and coverage are not ranked.")
    if len(tracked) < len(games):
        st.info("Shot and xG values use the tracked games shown in the coverage row. Tracking ranks only include teams with complete tracking for that window; a dash means no rank. Results use all completed games in the window.")
    st.caption("xG is the EIHL’s all-situations shot-quality model, not a prediction or a five-on-five split. Share = for ÷ (for + against). Goal averages use official final scores, including the deciding goal in shootouts.")

    st.markdown("### Game-by-game xG")
    selected_team = st.radio("Team to inspect", selected, horizontal=True, key="match_preview_inspect")
    recent_games = by_team[selected_team][:5]
    rows, labels = [], {}
    for m in recent_games:
        side, other = preview_sides(m, selected_team)
        f, a = preview_score(m, selected_team)
        suffix = " SO" if m["results"].get("shooting") else " OT" if m["results"].get("extra_time") else ""
        other_code = m[other]["shortcut"]
        labels[m["id"]] = f"{m['start_date'][:10]} · {'vs' if side == 'home' else 'at'} {other_code} · {f}–{a}{suffix}"
        b = tracked.get(m["id"])
        rows.append({"Date": m["start_date"][:10], "Opponent": m[other]["name"], "Venue": "Home" if side == "home" else "Away",
                     "Result": f"{'W' if f > a else 'L'} {f}–{a}{suffix}",
                     "xG for": b[side]["xG"] if b else None, "xG against": b[other]["xG"] if b else None,
                     "HD for": b[side]["HD"] if b else None, "HD against": b[other]["HD"] if b else None})
    show_table(pd.DataFrame(rows))
    available = [m for m in recent_games if m["id"] in tracked]
    if available:
        chosen_id = st.selectbox("Game to break down by period", [m["id"] for m in available],
                                 format_func=lambda i: labels[i], key=f"match_preview_period_{selected_team}")
        m = next(m for m in available if m["id"] == chosen_id)
        side, other = ("home", "visitor") if m["home"]["name"] == selected_team else ("visitor", "home")
        data = [{"Period": {"1": "1st", "2": "2nd", "3": "3rd"}.get(k, k), "xG for": v[side], "xG against": v[other]}
                for k, v in tracked[chosen_id]["periods"].items() if side in v and other in v]
        if data:
            st.bar_chart(pd.DataFrame(data).set_index("Period"), horizontal=True, stack=False, sort=False)
        st.markdown(f"[Open official EIHL tracking for this game](https://eihl.hokejovyzapis.cz/visualization-new/?match={chosen_id})")



def pin(text, key):
    if st.button("Pin to notes", key=key):
        if not any(n["text"] == text for n in notes):
            notes.append({"text": text, "used": False})
        st.toast("Pinned to Match notes")


def snapshot_bytes(bundle):
    payload = {k: v.to_json(orient="table", index=False) if isinstance(v, pd.DataFrame) else v
               for k, v in bundle.items()}
    return json.dumps({"format": "blaze-desk-1", "bundle": payload}, indent=2)


def restore_snapshot(raw):
    from io import StringIO
    payload = json.loads(raw)
    if payload.get("format") != "blaze-desk-1":
        raise ValueError("This is not a Blaze Desk snapshot.")
    result = payload["bundle"]
    for key in ("teams", "skaters", "goalies"):
        result[key] = pd.read_json(StringIO(result[key]), orient="table")
    if not {"Team", "GP", "GF", "GA"} <= set(result["teams"]):
        raise ValueError("Snapshot team columns are missing.")
    for key in ("season", "stage", "fetched_at", "sources", "errors"):
        if key not in result:
            raise ValueError(f"Snapshot is missing {key}.")
    result["goalies"] = hockey.add_gsaa(result["goalies"], complete=not result["errors"])
    return result


st.title("Commentary Desk")
with st.sidebar:
    st.header("Match setup")
    source_mode = st.radio("Data source", ["EIHL website", "Saved snapshot"])
    if source_mode == "Saved snapshot":
        upload = st.file_uploader("Open saved stats snapshot", type="json")
        if upload is None:
            st.info("Upload a snapshot exported from this app to use previously fetched statistics.")
            st.stop()
        try:
            bundle = restore_snapshot(upload.getvalue())
        except Exception as exc:
            st.error(f"Could not open snapshot: {exc}")
            st.stop()
        season_id, stage_id = bundle["season"], bundle["stage"]
        season_label = bundle.get("season_label", f"Season {season_id}")
        stage_label = bundle.get("stage_label", "Published default")
    else:
        if st.button("Reload season list"):
            seasons.clear()
            stages.clear()
        try:
            season_options = seasons()
        except Exception as exc:
            st.warning(f"Season discovery unavailable: {exc}")
            season_options = {}
        manual = st.checkbox("Enter competition IDs manually", value=not bool(season_options))
        if manual:
            st.caption("Copy id_season and id_stage from the EIHL stats page URL.")
            season_id = int(st.number_input("Season ID", min_value=1, value=57, step=1))
            stage_number = int(st.number_input("Stage ID (0 = website default)", min_value=0, value=1, step=1))
            stage_id = stage_number or None
            season_label, stage_label = f"Season {season_id}", f"Stage {stage_id or 'default'}"
        else:
            season_label = st.selectbox("Season / competition", list(season_options))
            season_id = season_options[season_label]
            try:
                stage_options = stages(season_id)
            except Exception as exc:
                st.error(f"Stage discovery failed: {exc}. Use manual IDs or a saved snapshot.")
                st.stop()
            stage_label = st.selectbox("Stage", list(stage_options)) if stage_options else "Published default"
            stage_id = stage_options.get(stage_label)
        if st.button("Refresh statistics", use_container_width=True):
            data.clear(season_id, stage_id)
        cache_key = f"last_good_{season_id}_{stage_id}"
        try:
            with st.spinner("Reading official EIHL statistics…"):
                bundle = data(season_id, stage_id)
            if bundle["errors"]:
                # Do not cache transient or partial failures for half an hour.
                data.clear(season_id, stage_id)
            else:
                st.session_state[cache_key] = bundle
        except Exception as exc:
            if cache_key not in st.session_state:
                st.error(f"Could not load this competition: {exc}")
                st.info("Try Refresh statistics, select another competition, or open a saved snapshot.")
                st.stop()
            bundle = st.session_state[cache_key]
            st.warning(f"Refresh failed. Showing this session's last successful fetch: {exc}")
        bundle = dict(bundle, season_label=season_label, stage_label=stage_label)

# Derived metrics must also work with cached bundles from earlier app versions.
# Recompute before both the cards and snapshot export, using the full population.
bundle = dict(bundle)
bundle["goalies"] = hockey.add_gsaa(bundle["goalies"], complete=not bundle["errors"])
teams, skaters, goalies = (bundle[k] for k in ("teams", "skaters", "goalies"))
team_names = sorted(teams.Team.tolist(), key=str.casefold)
if not team_names:
    st.warning("No team totals have been published for this competition.")
    st.stop()
with st.sidebar:
    focus = st.selectbox("Your team", team_names, index=None, placeholder="Select your team")
    opponents = [t for t in team_names if t != focus]
    if not opponents:
        st.info("At least two teams are needed for a match comparison.")
        st.stop()
    opponent = st.selectbox("Opponent", opponents, index=None, placeholder="Select opponent", disabled=focus is None)
    match_label = st.text_input("Match label", value=datetime.now().strftime("%Y-%m-%d"), help="Use a date or fixture label to keep notes for different games separate.")
    st.divider()
    st.caption("Statistics are fetched on demand and cached for up to 30 minutes. This is season context, not a live game feed.")
    st.download_button("Save stats snapshot", snapshot_bytes(bundle), "blaze_stats_snapshot.json", "application/json")

if focus is None or opponent is None:
    st.info("Choose your team and opponent in the sidebar to open the commentary desk.")
    st.stop()

scope = f"notes:{season_id}:{stage_id}:{focus}:{opponent}:{match_label}"
notes = st.session_state.setdefault(scope, [])
st.subheader(f"{focus}  ·  {opponent}")
st.caption(f"{season_label} · {stage_label} · Fetched {bundle['fetched_at']}" + (" · SAVED SNAPSHOT" if source_mode == "Saved snapshot" else ""))
complete = not bundle["errors"] and not skaters.empty
if bundle["errors"]:
    st.warning("Some player data is missing. Player league ranks are disabled until every team loads.")
    with st.expander("Source problems"):
        for error in bundle["errors"]:
            st.write(error)

view = st.radio("Desk view", ["Tonight’s game", "Match Preview", "Player lookup", "Situation lookup", "Match notes"], horizontal=True, label_visibility="collapsed")
selected_teams = [focus, opponent]

with st.expander("Download team sheets · landscape PDF"):
    st.caption("One A4 landscape page per team, with all loaded skaters and goalies. Player search and leaderboard filters do not affect the export.")
    for column, team in zip(st.columns(2), selected_teams):
        with column:
            try:
                st.download_button(f"Download {team} PDF", build_team_pdf(bundle, team, match_label),
                                   team.lower().replace(" ", "_") + "_stats.pdf", "application/pdf", key=f"pdf_{team}")
            except ValueError as exc:
                st.warning(str(exc))

if view == "Tonight’s game":
    st.markdown("### At a glance")
    compare = teams.set_index("Team")
    stat_labels = [("GF/GP", "Goals for / game"), ("GA/GP", "Goals against / game"), ("PP%", "Power play %"), ("PK%", "Penalty kill %")]
    for col, (stat, label) in zip(st.columns(4), stat_labels):
        with col:
            if stat in compare:
                st.metric(label, f"{fmt(compare.loc[focus, stat])} / {fmt(compare.loc[opponent, stat])}")
    st.caption(f"Each pair shows {focus} / {opponent}.")
    rows = []
    for stat, label in stat_labels + [("SF Av.", "Shots for / game"), ("SA Av.", "Shots against / game")]:
        if stat in teams:
            row = {"Measure": label}
            for team in selected_teams:
                val = compare.loc[team, stat]
                row[team] = fmt(val)
                row[f"{team} rank"] = hockey.rank(teams, stat, val, ascending=stat in ("GA/GP", "SA Av."))
            rows.append(row)
    show_table(pd.DataFrame(rows))
    st.markdown("### Ready to say")
    for i, team in enumerate(selected_teams):
        for j, (stat, label) in enumerate(stat_labels):
            val = compare.loc[team, stat] if stat in compare else float("nan")
            if pd.notna(val):
                text = f"{team}: {fmt(val)} {label.lower()}, ranked {hockey.rank(teams, stat, val, ascending=stat == 'GA/GP')} in this competition."
                st.write(text)
                pin(text, f"point_{i}_{j}")
    st.markdown("### Scoring leaders in this matchup")
    if not skaters.empty:
        show_table(skaters[skaters.Team.isin(selected_teams)].sort_values("PTS", ascending=False).head(10),
                   ["Jersey", "Player", "Team", "GP", "G", "A", "PTS", "PTS/GP", "TOI/Game"])
    with st.expander("All teams · official totals"):
        show_table(teams)

elif view == "Match Preview":
    show_match_preview(bundle, teams, focus, opponent, source_mode)

elif view == "Player lookup":
    pool = st.selectbox("Search within", ["Tonight’s teams", "Whole competition"])
    position = st.radio("Player type", ["Skaters", "Goalies"], horizontal=True)
    frame = skaters if position == "Skaters" else goalies
    if frame.empty:
        st.info("No published player statistics were loaded.")
    else:
        frame = frame.copy()
        if pool == "Tonight’s teams":
            frame = frame[frame.Team.isin(selected_teams)]
        query = st.text_input("Name or shirt number", placeholder="Buzoverya or 77")
        if query:
            matches = frame.Player.astype(str).str.contains(query, case=False, regex=False)
            if "Jersey" in frame:
                matches |= frame.Jersey.astype(str).eq(query.strip().lstrip("#"))
            frame = frame[matches]
        if frame.empty:
            st.info("No players match that search.")
        else:
            indexes = frame.index.tolist()
            chosen = st.selectbox("Player", indexes, format_func=lambda i: f"#{frame.loc[i].get('Jersey', '—')} · {frame.loc[i, 'Player']} · {frame.loc[i, 'Team']}")
            row = frame.loc[chosen]
            st.markdown(f"### {row.Player} · {row.Team}")
            metrics = ["GP", "G", "A", "PTS", "S%", "FO%", "Team FO share %", "PTS/60", "G/60", "A/60"] if position == "Skaters" else ["GP", "W", "SV%", "GAA", "SO", "MIN", "GSAA", "GSAA/60"]
            for i in range(0, len(metrics), 4):
                for col, stat in zip(st.columns(4), metrics[i:i+4]):
                    value = row.get(stat, float("nan"))
                    display = f"{value:+.2f}" if stat in ("GSAA", "GSAA/60") and pd.notna(value) else fmt(value, STAT_DECIMALS.get(stat, 0 if stat in ("GP", "G", "A", "PTS", "W", "SO") else 2))
                    col.metric(stat, display)
            if position == "Goalies":
                st.caption("GSAA compares goals conceded with a competition-average goalie facing the same number of shots. Positive means goals saved above average; GSAA/60 adjusts for minutes played. The baseline uses all loaded goalies in the selected competition and stage, before any player filters. Unavailable if source coverage is incomplete.")
                if pd.isna(row.get("GSAA", float("nan"))):
                    st.warning("GSAA is unavailable because the competition-wide goalie totals are incomplete or invalid. Check Source problems above and try Refresh statistics.")
                elif pd.isna(row.get("GSAA/60", float("nan"))):
                    st.info("GSAA/60 is unavailable because this goalie's minutes are missing or zero.")
            show_table(pd.DataFrame([row]))
            stat = "PTS" if position == "Skaters" else "SV%"
            population = skaters if position == "Skaters" else goalies
            min_gp = st.number_input("Minimum GP for comparison rank", min_value=1, value=1, step=1)
            eligible = population[population.GP >= min_gp]
            if complete and row.GP >= min_gp and stat in eligible:
                text = f"{row.Player} ({row.Team}): {fmt(row.get(stat), STAT_DECIMALS.get(stat, 2))} {stat}; rank {hockey.rank(eligible, stat, row.get(stat))} among players with at least {min_gp} GP."
                st.write(text)
                pin(text, "pin_player")
            st.caption("Per-60 uses published TOI/game × GP, so it is approximate. Faceoff share is the player's share of recorded team faceoffs. Rate ranks depend on the GP filter; small samples need care.")

elif view == "Situation lookup":
    situation = st.radio("Situation", ["Power play / penalty kill", "Faceoff", "Goaltending", "Shooting"], horizontal=True)
    if situation == "Power play / penalty kill":
        show_table(teams[teams.Team.isin(selected_teams)], ["Team", "GP", "PP%", "PK%"])
        if not skaters.empty:
            show_table(skaters[skaters.Team.isin(selected_teams)].sort_values("PPG", ascending=False), ["Jersey", "Player", "Team", "GP", "PPG", "SHG", "PTS"])
    elif situation == "Goaltending":
        show_table(goalies[goalies.Team.isin(selected_teams)] if not goalies.empty else goalies, ["Jersey", "Player", "Team", "GP", "MIN", "SA", "GA", "SV%", "GAA", "SO"])
    elif not skaters.empty:
        frame = skaters[skaters.Team.isin(selected_teams)]
        if situation == "Faceoff" and "FO taken" in frame:
            minimum = st.number_input("Minimum faceoffs taken", min_value=0, value=10, step=5)
            show_table(frame[frame["FO taken"] >= minimum].sort_values("FO%", ascending=False), ["Jersey", "Player", "Team", "FO taken", "FOW", "FOL", "FO%", "Team FO share %"])
        elif situation == "Shooting" and "S%" in frame:
            minimum = st.number_input("Minimum shots on goal", min_value=0, value=10, step=5)
            show_table(frame[frame.SOG >= minimum].sort_values("S%", ascending=False), ["Jersey", "Player", "Team", "G", "SOG", "S%", "SOG/GP", "SOG/60"])
        else:
            st.info("This source does not publish the requested statistics.")
    st.caption("These are season totals for the selected competition and stage, not in-game or strength-specific splits.")

else:
    st.markdown("### Your running sheet")
    st.caption("Notes stay in this browser session. Export them before closing or reloading the app; import to resume later.")
    with st.form("new_note", clear_on_submit=True):
        note_text = st.text_area("Add a talking point")
        if st.form_submit_button("Add note") and note_text.strip():
            notes.append({"text": note_text.strip(), "used": False})
    for i, note in enumerate(notes):
        a, b = st.columns([9, 1])
        with a:
            note["used"] = st.checkbox("Used", value=note["used"], key=f"{scope}:{i}:used")
            st.text_area("Note", value=note["text"], key=f"{scope}:{i}:text", on_change=lambda idx=i: notes[idx].update(text=st.session_state[f"{scope}:{idx}:text"]))
        with b:
            if st.button("Delete", key=f"{scope}:{i}:delete"):
                notes.pop(i)
                # Clear indexed widget state so later rows cannot inherit deleted values.
                for key in list(st.session_state):
                    if key.startswith(scope + ":"):
                        del st.session_state[key]
                st.rerun()
    if not notes:
        st.info("Pin a statistic from Tonight’s game or Player lookup, or add your own note here.")
    exported = {"format": "blaze-notes-1", "match": match_label, "teams": selected_teams, "season": season_id, "stage": stage_id, "notes": notes}
    st.download_button("Export notes to resume later", json.dumps(exported, indent=2), "blaze_match_notes.json", "application/json")
    sheet = f"# {focus} vs {opponent}\n{season_label} · {stage_label} · {match_label}\n\n" + "\n\n".join(f"{'[USED]' if n['used'] else '[ ]'} {n['text']}" for n in notes)
    st.download_button("Download readable running sheet", sheet, "blaze_running_sheet.md", "text/markdown")
    imported = st.file_uploader("Import notes into this match", type="json", key="notes_upload")
    if imported and st.button("Merge imported notes"):
        try:
            payload = json.loads(imported.getvalue())
            if payload.get("format") != "blaze-notes-1" or not isinstance(payload.get("notes"), list):
                raise ValueError("Not a Blaze notes export.")
            additions = []
            for n in payload["notes"]:
                if not isinstance(n, dict) or not isinstance(n.get("text"), str) or not isinstance(n.get("used"), bool):
                    raise ValueError("Invalid note entry.")
                additions.append({"text": n["text"], "used": n["used"]})
            for n in additions:
                if n["text"] not in [existing["text"] for existing in notes]:
                    notes.append(n)
            st.rerun()
        except (ValueError, KeyError, TypeError) as exc:
            st.error(f"Could not import notes: {exc}")

with st.expander("Sources and calculation notes"):
    st.write("Team GP, GF, GA, PP% and PK% come from the official team totals table. Player totals are not substituted for team totals. Player club spells remain separate. Goalies: SV% = (SA − GA) / SA × 100; GAA = GA / minutes × 60. Missing rates display as —. Ranks use unrounded values and competition ties.")
    st.write("Official goals are preserved, including EIHL shootout attribution. No inferred expected-goals or possession statistics are presented.")
    for url in bundle["sources"]:
        st.link_button("EIHL · " + url.split("eliteleague.co.uk/")[-1], url)
