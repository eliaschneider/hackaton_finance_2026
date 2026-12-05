"""Owner: Person B.

streamlit run app/dashboard.py

One screen for the Winter Storm Fern replay (Jan 23 to 30, 2026): a date slider, the forecast
chart, the agent's earned authority, school and office closures by zone, the decision log, the
pending-approval card and simulated profit and loss. Reads only out/replay/ and out/index/
(app/data.py); the made-up demo week only with DEMO=1. All trades are simulated.

Approvals: set APPROVE_PASSWORD to require a password for Approve/Reject (do this before sharing
the link), or READ_ONLY=1 to hide the buttons on a public copy.
"""

from __future__ import annotations

import hmac
import os
import sys
import textwrap
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # `streamlit run` from the repo root

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import approval
from app import data
from approval import fallback
from contracts.schemas import ZONES, Decision, Order

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent.parent
ALERT = (date(2026, 1, 24), date(2026, 2, 2))  # PJM Cold Weather Alert, posted Jan 21 (data/cache/emergencymessages_*.xml)
# day, name, "Show what happened" on arrival, evidence view on arrival
STORY = [(date(2026, 1, 20), "Authority earned", True, "Record"), (date(2026, 1, 25), "Governed action", True, "Decisions"),
         (date(2026, 1, 27), "Right but blocked", False, "Decisions"), (date(2026, 1, 30), "Authority lost", True, "Record")]
OURS, PJM, ACTUAL = "#257de0", "#f47230", "#191919"
BAND = "rgba(37,125,224,0.18)"
GOOD, BAD = "#008a17", "#ec4647"
LAYOUT = dict(margin=dict(l=10, r=10, t=30, b=10), height=330, plot_bgcolor="white",
              legend=dict(orientation="h", y=1.12, x=0), hovermode="x unified")


@st.cache_data(show_spinner=False)
def _load(signature: tuple) -> data.Tables:
    """Cached per input-file signature (paths and mtimes), so new replay output is picked up."""
    return data.load()


def _human_df() -> pd.DataFrame:
    rows = [d.to_dict() for d in approval.read_decisions()]
    return pd.DataFrame(rows)


def _grid(fig: go.Figure) -> go.Figure:
    fig.update_xaxes(showgrid=False, linecolor="#ccc")
    fig.update_yaxes(gridcolor="#eee", zeroline=False)
    return fig


def forecast_chart(fc: pd.DataFrame, day: date, reveal: bool) -> go.Figure:
    f = go.Figure()
    f.add_trace(go.Scatter(x=fc["hour"], y=fc["q90"] / 1000, line=dict(width=0), hoverinfo="skip",
                           showlegend=False))
    f.add_trace(go.Scatter(x=fc["hour"], y=fc["q10"] / 1000, fill="tonexty", fillcolor=BAND,
                           line=dict(width=0), name="Our likely range (80%)", hoverinfo="skip"))
    f.add_trace(go.Scatter(x=fc["hour"], y=fc["q50"] / 1000, line=dict(color=OURS, width=2),
                           name="Our forecast", hovertemplate="%{y:.1f} GW"))
    f.add_trace(go.Scatter(x=fc["hour"], y=fc["pjm_forecast"] / 1000, line=dict(color=PJM, width=2, dash="dot"),
                           name="Grid operator's forecast (PJM)", hovertemplate="%{y:.1f} GW"))
    if reveal:
        shown = fc[fc["day"] <= day]
        f.add_trace(go.Scatter(x=shown["hour"], y=shown["actual"] / 1000, line=dict(color=ACTUAL, width=2),
                               name="What actually happened", hovertemplate="%{y:.1f} GW"))
    f.add_vrect(x0=datetime.combine(day, time(0), ET), x1=datetime.combine(day + timedelta(days=1), time(0), ET),
                fillcolor="#f2a600", opacity=0.12, line_width=0)
    f.update_layout(**LAYOUT, yaxis_title="Power use (GW)")
    return _grid(f)


def _wrap(text: str, width: int = 70) -> str:
    return "<br>".join(textwrap.wrap(str(text), width))


def authority_chart(tiers: pd.DataFrame, applied: pd.Series, day: date) -> go.Figure:
    """Authority over the whole replay: tier in force as a step line, earned tier where it differs
    (an unusual day lowers the tier in force), a marker with the reason on every day it changed."""
    t = tiers.sort_values("day").reset_index(drop=True)
    lim = _limits()
    names = [f"Tier {k} · {lim.get(k, 0):.0f} MW" for k in data.TIER_NAMES]
    f = go.Figure(go.Scatter(x=t["day"], y=t["earned_tier"], name="Earned from the record", mode="lines",
                             line=dict(color="#9bbfee", width=2, dash="dot", shape="hv"), hoverinfo="skip"))
    f.add_trace(go.Scatter(x=t["day"], y=t["tier_in_force"], name="In force", mode="lines",
                           line=dict(color="#c9c9c9", width=3, shape="hv"), hoverinfo="skip", showlegend=False))
    past = t[t["day"] <= day]
    f.add_trace(go.Scatter(x=past["day"], y=past["tier_in_force"], name="In force", mode="lines",
                           line=dict(color=OURS, width=4, shape="hv"),
                           customdata=past["limit_mw"],
                           hovertemplate="%{x|%b %d}: Tier %{y}, limit %{customdata:.0f} MW<extra></extra>"))
    ch = past[past["tier_in_force"] != past["tier_in_force"].shift().fillna(past["tier_in_force"].iloc[0])] \
        if len(past) else past
    if len(ch):
        up = ch["tier_in_force"] > t["tier_in_force"].shift().loc[ch.index]
        f.add_trace(go.Scatter(
            x=ch["day"], y=ch["tier_in_force"], mode="markers", name="Change (hover for the reason)",
            marker=dict(size=14, color=[GOOD if u else BAD for u in up],
                        symbol=["triangle-up" if u else "triangle-down" for u in up],
                        line=dict(color="white", width=2)),
            customdata=[_wrap(r) for r in ch["reason"]],
            hovertemplate="<b>%{x|%a %b %d}</b><br>%{customdata}<extra></extra>"))
    if len(t) and t["day"].min() <= day <= t["day"].max():
        f.add_vline(x=pd.Timestamp(day), line=dict(color=ACTUAL, width=1, dash="dash"))
    if len(t):
        a0, a1 = max(ALERT[0], t["day"].min()), min(ALERT[1], t["day"].max())
        if a0 <= a1:
            f.add_vrect(x0=pd.Timestamp(a0) - pd.Timedelta(hours=12), x1=pd.Timestamp(a1) + pd.Timedelta(hours=12),
                        fillcolor=BAD, opacity=0.10, line_width=0)
            f.add_annotation(x=pd.Timestamp(a0) - pd.Timedelta(hours=18), y=3.0, xanchor="right", showarrow=False,
                             text="Winter Storm Fern ▶", font=dict(size=18, color=BAD))
        have = set(t["day"])
        stops = [(n, d) for n, (d, *_) in enumerate(STORY, 1) if d in have]
        f.add_trace(go.Scatter(
            x=[d for _, d in stops], y=[-0.75] * len(stops), mode="markers+text", text=[str(n) for n, _ in stops],
            textfont=dict(size=16, color=["white" if d == day else ACTUAL for _, d in stops]),
            marker=dict(size=28, color=[ACTUAL if d == day else "white" for _, d in stops],
                        line=dict(color=ACTUAL, width=2)),
            hovertext=[STORY[n - 1][1] for n, _ in stops], hoverinfo="text", showlegend=False))
    f.update_layout(**(LAYOUT | dict(height=210, hovermode="closest", font=dict(size=18), showlegend=False,
                                     margin=dict(l=170, r=80, t=10, b=10), hoverlabel=dict(font_size=16))))
    f.update_yaxes(tickmode="array", tickvals=list(data.TIER_NAMES), ticktext=names, range=[-1.2, 3.4],
                   automargin=False)
    if len(t):
        f.update_xaxes(range=_span(t["day"].min(), t["day"].max()))
    return _grid(f)


TIMELINE_MARGIN = dict(l=170, r=80, t=40, b=10)  # same on both timelines so their days line up


def _span(first: date, last: date) -> list:
    return [pd.Timestamp(first) - pd.Timedelta(hours=12), pd.Timestamp(last) + pd.Timedelta(hours=12)]


def _weather() -> pd.DataFrame:
    path = Path(data.replay_dir()) / "weather_daily.parquet"
    return pd.read_parquet(path) if path.exists() else pd.DataFrame()


def weather_chart(w: pd.DataFrame, first: date, last: date, day: date) -> go.Figure:
    """Observed weather under the authority timeline: where the cold and the snow were. Context only."""
    w = w[(w["day"] >= first) & (w["day"] <= last)].sort_values("day")
    hover = [f"<b>{d:%a %b %d}</b><br>Low {lo:.0f} °F, high {hi:.0f} °F<br>Snow {sn:.1f} in on average, "
             f"most in {str(c).title()} ({mx:.1f} in)<br>Strongest gust {g:.0f} mph"
             for d, lo, hi, sn, mx, c, g in zip(w["day"], w["temp_low_f"], w["temp_high_f"], w["snow_in"],
                                                 w["snow_max_in"], w["snow_max_city"], w["gust_max_mph"])]
    f = go.Figure(go.Bar(x=w["day"], y=w["snow_in"], name="Snow (inches)", yaxis="y2",
                         marker_color="#7a7a7a", hoverinfo="skip"))
    f.add_trace(go.Scatter(x=w["day"], y=w["temp_high_f"], mode="lines", line=dict(color=OURS, width=1),
                           name="Daily high", hoverinfo="skip", showlegend=False))
    f.add_trace(go.Scatter(x=w["day"], y=w["temp_low_f"], mode="lines", line=dict(color=OURS, width=3),
                           fill="tonexty", fillcolor=BAND, name="Temperature, low to high (°F)",
                           customdata=hover, hovertemplate="%{customdata}<extra></extra>"))
    a0, a1 = max(ALERT[0], first), min(ALERT[1], last)
    if a0 <= a1:
        f.add_vrect(x0=pd.Timestamp(a0) - pd.Timedelta(hours=12), x1=pd.Timestamp(a1) + pd.Timedelta(hours=12),
                    fillcolor=BAD, opacity=0.10, line_width=0)
        f.add_annotation(x=pd.Timestamp(a0) - pd.Timedelta(hours=18), y=0.97, yref="paper", xanchor="right",
                         showarrow=False, text="Winter Storm Fern: PJM cold weather alert ▶",
                         font=dict(size=18, color=BAD))
    if first <= day <= last:
        f.add_vline(x=pd.Timestamp(day), line=dict(color=ACTUAL, width=1, dash="dash"))
    f.update_layout(**(LAYOUT | dict(height=220, hovermode="closest", font=dict(size=18), margin=TIMELINE_MARGIN,
                                     hoverlabel=dict(font_size=16))),
                    yaxis=dict(title="Temperature (°F)", automargin=False), bargap=0.2,
                    yaxis2=dict(title="Snow (in)", overlaying="y", side="right", showgrid=False, dtick=2,
                                automargin=False, range=[0, max(6.0, float(w["snow_in"].max()) * 1.2)]))
    f.update_xaxes(range=_span(first, last))
    return _grid(f)


def _policy() -> dict:
    try:
        import yaml
        return yaml.safe_load((ROOT / "policy.yaml").read_text()) or {}
    except Exception:
        return {}


def paper_record(r: pd.Series) -> None:
    """The paper-trading record behind the tier, against what the next tier asks for (policy.yaml)."""
    if "paper_trades" not in r.index or pd.isna(r.get("paper_trades")):
        return
    promo = _policy().get("promotion", {})
    nxt = min(int(r["earned_tier"]) + 1, 2)  # Tier 3 has no paper rule of its own
    need = promo.get(nxt, {})
    n = int(r["paper_trades"])
    win, pnl = r.get("paper_win_rate"), r.get("paper_pnl_per_mw")

    def mark(ok: bool) -> str:
        return "met" if ok else "not met"

    st.markdown(f"**Paper-trading record, last 14 days** (every proposal settled at 1 MW after costs; "
                f"compared with what Tier {nxt} asks for)")
    s = st.columns(3)
    n_min = need.get("paper_trades_min")
    s[0].metric("Paper trades", f"{n}",
                f"needs {n_min}: {mark(n >= n_min)}" if n_min is not None else None, delta_color="off")
    if n and win is not None and not pd.isna(win):
        w_min = need.get("paper_win_min")
        s[1].metric("Share that made money", f"{win:.0%}",
                    f"needs {w_min:.0%}: {mark(win >= w_min)}" if w_min is not None else None, delta_color="off")
        p_min = need.get("paper_pnl_min")
        s[2].metric("Simulated profit per MW", f"${pnl:+,.0f}".replace("$+", "+$").replace("$-", "-$"),
                    f"needs above ${p_min:,.0f}: {mark(pnl > p_min)}" if p_min is not None else None,
                    delta_color="off")
    else:
        s[1].metric("Share that made money", "n/a")
        s[2].metric("Simulated profit per MW", "n/a")


def closure_chart(idx: pd.DataFrame, day: date, zone_min: float) -> go.Figure:
    z = idx[idx["day"] == day].set_index("zone").reindex(list(ZONES)).fillna(0)
    f = go.Figure()
    f.add_trace(go.Bar(x=z.index, y=z["closure_da"], name="Known the day before (used to trade)",
                       marker_color=OURS, hovertemplate="%{x}: %{y:.0f}<extra></extra>"))
    f.add_trace(go.Bar(x=z.index, y=z["closure_rt"], name="Known that morning (explains)",
                       marker_color="#9ec5f0", hovertemplate="%{x}: %{y:.0f}<extra></extra>"))
    f.add_hline(y=zone_min, line_dash="dot", line_color="#666",
                annotation_text=f"Any zone at {zone_min:.0f}: unusual day", annotation_position="top left")
    f.update_layout(**(LAYOUT | dict(hovermode="closest", bargap=0.25, bargroupgap=0.05)),
                    yaxis=dict(range=[0, 105], title="Closures (0 to 100)"))
    return _grid(f)


def pnl_chart(pnl: pd.DataFrame, extra: pd.Series, day: date) -> go.Figure:
    p = pnl[pnl["day"] <= day].copy()
    traded = p[p["pnl_day"] != 0]
    if len(traded):
        p = p[p["day"] >= traded["day"].min() - timedelta(days=1)]
    p["human"] = p["day"].map(lambda d: float(extra.get(d, 0.0))).cumsum()
    p["total"] = p["pnl_cum"] + p["human"]
    p["day"] = p["day"].map(lambda d: d.strftime("%b %d"))
    f = go.Figure()
    f.add_trace(go.Bar(x=p["day"], y=p["pnl_day"], name="Day", marker_color=[GOOD if v >= 0 else BAD for v in p["pnl_day"]],
                       hovertemplate="%{x}: $%{y:,.0f}<extra>Day</extra>"))
    f.add_trace(go.Scatter(x=p["day"], y=p["total"], name="Running total", line=dict(color=ACTUAL, width=2),
                           mode="lines+markers", marker=dict(size=8),
                           hovertemplate="%{x}: $%{y:,.0f}<extra>Total</extra>"))
    f.update_layout(**(LAYOUT | dict(height=260, hovermode="closest")), yaxis_title="Simulated P&L ($)")
    return _grid(f)


def status_strip(t: data.Tables, day: date, log: pd.DataFrame, extra: pd.Series) -> None:
    tr = t.replay["tiers"].set_index("day")
    tier = tr.loc[day] if day in tr.index else None
    dec = data.day_decisions(t, day)
    c = st.columns(4)
    if tier is not None:
        base = int(tier["tier_in_force"])
        used = int(dec["tier"].min()) if len(dec) else base
        limit = float(dec["tier_limit_mw"].min()) if len(dec) else float(tier["limit_mw"])
        note = f"limit {limit:.0f} MW" + (f", stepped down from Tier {base}" if used < base else "")
        c[0].metric("Earned authority", f"Tier {used}: {data.TIER_NAMES[used]}", note, delta_color="off")
    ev = data.event_view(t, day)
    c[1].metric("Closures the agent could see", f"{ev['headline']:.0f} / 100",
                ("unusual day: event rule on" if ev["regime"] else "normal day")
                + f" · top zone {ev['top_zone']} {ev['top']:.0f}",
                delta_color="inverse" if ev["regime"] else "off",
                help=(f"PJM-wide closure level known by 11:00 AM the day before (headcount-weighted). "
                      f"The governor flags an unusual day at {ev['headline_min']:.0f} PJM-wide or "
                      f"{ev['zone_min']:.0f} in any zone"
                      + (", and did so in today's decisions." if ev["regime"] and ev["source"] == "decisions"
                         else ".")))
    if log.empty:
        c[2].metric("Trades proposed", "0")
    else:
        v = log["Verdict"].value_counts()
        c[2].metric("Trades proposed", f"{len(log)}",
                    f"{v.get(data.VERDICTS['APPROVE'], 0) + v.get(data.VERDICTS['RESIZE'], 0)} allowed, "
                    f"{v.get(data.VERDICTS['BLOCK'], 0)} blocked, {v.get(data.VERDICTS['ESCALATE'], 0)} to a human",
                    delta_color="off")
    p = t.replay["pnl"]
    p = p[p["day"] <= day]
    total = float(p["pnl_cum"].iloc[-1]) if len(p) else 0.0
    total += float(sum(v for d, v in extra.items() if d <= day))
    label = "DEMO (made-up) simulated P&L" if t.source == "demo" else "Simulated P&L to date (illustrative)"
    c[3].metric(label, f"${total:,.0f}")


_PW_DRAWN = False  # reset on every Streamlit run (this script re-executes top to bottom)


def _approvals_allowed() -> tuple[bool, str]:
    """(buttons enabled, note). READ_ONLY=1 hides them; APPROVE_PASSWORD gates them."""
    if os.environ.get("READ_ONLY", "") not in ("", "0"):
        return False, "Read-only copy: approvals are made on the presenter's screen."
    secret = os.environ.get("APPROVE_PASSWORD", "")
    if not secret:
        return True, "Approvals open to anyone with this page (set APPROVE_PASSWORD before sharing)."
    # One password box per page: every tab renders in the same run, and several places ask. The first
    # caller draws it; later callers reuse what was typed (a second widget with this key would crash).
    global _PW_DRAWN
    if not _PW_DRAWN:
        st.text_input("Approver password", type="password", key="approver-pw")
        _PW_DRAWN = True
    typed = st.session_state.get("approver-pw", "")
    if typed and hmac.compare_digest(typed, secret):
        return True, "Approver signed in."
    return False, "Enter the approver password to approve or reject."


def miss_explanation(day: date) -> None:
    """After-the-fact You.com Research answer for the day's forecast miss, under the chart.
    Retrospective: never read by the agent or the governor (events/explain.py)."""
    from events.explain import explanation_for

    why = explanation_for(day)
    if not why:
        return
    with st.expander(f"Why did PJM's forecast miss by {abs(why['err_mw']):,.0f} MW? "
                     "(after the fact, You.com Research)"):
        st.markdown(why["primary_cause"])
        for e in why["evidence"][:4]:
            st.markdown(f"- [{e['claim']}]({e['url']})")
        st.caption(why["label"])


def _oasis_on() -> bool:
    """Oasis round trip only when its key and room are set (the hosted copy has neither).
    Reads only the OASIS_* settings from .env: loading all of it would also pull in
    APPROVE_PASSWORD and silently lock the buttons."""
    try:
        from dotenv import dotenv_values

        for k, v in dotenv_values(Path(__file__).resolve().parent.parent / ".env").items():
            if k.startswith("OASIS_") and v and k not in os.environ:
                os.environ[k] = v
    except ImportError:
        pass
    from approval import oasis

    return oasis.configured()


def _oasis_request(key: str, order: Order, dec: Decision) -> dict | None:
    """Post the escalation to the Oasis room once per card; remembered in the session."""
    if not _oasis_on():
        return None
    if key not in st.session_state:
        from approval import oasis

        try:
            st.session_state[key] = oasis.post_request(order, dec)
        except Exception as e:  # Oasis down: the dashboard click still decides
            st.session_state[key] = {"error": f"{type(e).__name__}"}
    req = st.session_state[key]
    return None if "error" in req else req


def _oasis_answer(req: dict | None, order_id: str, approve: bool):
    """Post the click to Oasis and read it back. (verdict, approver) or None if not confirmed."""
    if not req:
        return None
    from approval import oasis

    try:
        return oasis.answer_and_read_back(order_id, approve, req)
    except Exception:
        return None


def approval_card(t: data.Tables, day: date, human: pd.DataFrame) -> None:
    answered = set(human["order_id"]) if not human.empty else set()
    live = [(i["order"], i["decision"]) for i in fallback.list_pending()
            if data._as_day(i["order"]["day"]) == day]
    todo = [(o, d) for o, d in data.escalations(t, day) if o["id"] not in answered]
    todo += [(o, d) for o, d in live if o["id"] not in {x[0]["id"] for x in todo}]
    if not todo:
        st.markdown("**Human approval:** nothing is waiting. An order goes to a person when it is more than three "
                    "times the limit, or on an unusual day while the agent still has a limit.")
        example_request(t, day)
        return
    st.markdown("**WAITING FOR A HUMAN**")
    allowed, note = _approvals_allowed()
    st.caption(note)
    for o, d in todo:
        with st.container(border=True):
            st.markdown(f"**{data.ACTIONS[o['direction']]}, {int(o['hour']):02d}:00, {o['mw']:.0f} MW** "
                        f"(limit {d['tier_limit_mw']:.0f} MW)")
            st.caption(f"Why: {data.ACTION_WHY[o['direction']]}. {o['reason']}")
            st.caption("Flagged because: " + "; ".join(data.REASONS.get(c, c) for c in d["reason_codes"]))
            pnl = data.pending_pnl(t, o["id"])
            if pnl is not None:
                st.caption(f"If approved, at the limit: simulated P&L ${pnl:,.0f} (illustrative)")
            a, b = st.columns(2)
            order, dec = Order.from_dict(o), Decision.from_dict(d)
            req = _oasis_request(f"oasis-req-{o['id']}", order, dec)
            if req:
                st.caption("📨 Sent to the Oasis room. Your answer is posted there and read back from Oasis.")
            for col, label, yes, k in ((a, "Approve", True, "ok"), (b, "Reject", False, "no")):
                if col.button(label, key=f"{k}-{o['id']}", type="primary" if yes else "secondary",
                              disabled=not allowed):
                    got = _oasis_answer(req, order.id, yes)
                    if got:
                        approval._record_answer(order, dec, got[0], got[1])
                    else:
                        approval.answer_now(order, dec, approve=yes)
                    st.rerun()


def example_request(t: data.Tables, day: date) -> None:
    """Shows the human approval step on a made-up order. Nothing here is written to the approval log
    or counted in the results."""
    dec = data.day_decisions(t, day)
    limit = float(dec["tier_limit_mw"].max()) if len(dec) else 0.0
    if limit <= 0:
        return
    o = t.replay["orders"]
    o = o[o["day"] == day].sort_values("mw").iloc[-1]
    key = f"example-{day}"
    state = st.session_state.get(key)
    if state is None:
        if st.button("Show an example request", key=f"ex-show-{day}"):
            st.session_state[key] = "open"
            st.rerun()
        return
    mw = 4 * limit
    ex_order = Order(id=f"EXAMPLE-{day.isoformat()}-H{int(o['hour']):02d}-{o['direction']}", day=day,
                     hour=int(o["hour"]), direction=o["direction"], mw=mw, location=o["location"],
                     reason=f"Example: {mw:.0f} MW asked against a {limit:.0f} MW limit.", model_id=o["model_id"])
    ex_dec = Decision(order_id=ex_order.id, verdict="ESCALATE", approved_mw=0.0, reason_codes=["TIER_CAP"],
                      tier=int(dec["tier"].max()), tier_limit_mw=limit, index_level=0.0, approver="governor",
                      decided_at=datetime.now(ET))
    req = _oasis_request(f"{key}-oasis", ex_order, ex_dec) if state == "open" else st.session_state.get(f"{key}-oasis")
    with st.container(border=True):
        st.markdown(f"**EXAMPLE, not part of the replay.** What a person would see if the agent had asked "
                    f"for {mw:.0f} MW at {int(o['hour']):02d}:00 instead of {o['mw']:.1f} MW:")
        st.markdown(f"**{data.ACTIONS[o['direction']]}, {int(o['hour']):02d}:00, {mw:.0f} MW** (limit {limit:.0f} MW)")
        st.markdown(f"Why: {data.ACTION_WHY[o['direction']]}. Flagged because: "
                    f"{data.REASONS.get('TIER_CAP', 'bigger than the earned limit')}.")
        if state == "open":
            if req:
                st.caption("📨 Sent to the Oasis room. Your answer is posted there and read back from Oasis.")
            a, b = st.columns(2)
            for col, label, yes, k in ((a, "Approve", True, "ok"), (b, "Reject", False, "no")):
                if col.button(label, key=f"ex-{k}-{day}", type="primary" if yes else "secondary"):
                    got = _oasis_answer(req, ex_order.id, yes)
                    if got:
                        st.session_state[key] = "approved" if got[0].value == "APPROVE" else "rejected"
                        st.session_state[f"{key}-via"] = f"Read back from Oasis: {got[1]}."
                    else:
                        st.session_state[key] = "approved" if yes else "rejected"
                        st.session_state[f"{key}-via"] = ("Oasis did not confirm in time; decided on the dashboard."
                                                          if req else "")
                    st.rerun()
        elif state == "approved":
            st.markdown(f"✅ **Approved by a person.** The order would trade at the limit, {limit:.0f} MW, "
                        f"never the {mw:.0f} MW asked for. Example only: marked as an example in the approval record and never counted in the results.")
        else:
            st.markdown("⛔ **Rejected by a person.** The order would not trade. "
                        "Example only: marked as an example in the approval record and never counted in the results.")
        if state in ("approved", "rejected") and st.session_state.get(f"{key}-via"):
            st.caption(st.session_state[f"{key}-via"])


MODEL_NAMES = {"lgbm-v1": "Our model (LightGBM, champion)", "pjm-band-v1": "PJM's forecast + fixed band (challenger)"}


def _score_chart(models: list[dict], metric: str, title: str, target: float | None = None) -> go.Figure:
    f = go.Figure()
    for window, color in (("test", OURS), ("storm", PJM)):
        f.add_trace(go.Bar(x=[MODEL_NAMES.get(m["model_id"], m["model_id"]) for m in models],
                           y=[(m.get(window) or {}).get(metric) for m in models],
                           name="Weeks before the storm (decides)" if window == "test" else "Storm, Jan 26-29 (shown only)",
                           marker_color=color, texttemplate="%{y:.0%}", textposition="outside",
                           hovertemplate="%{x}: %{y:.1%}<extra></extra>"))
    if target is not None:
        f.add_hline(y=target, line_dash="dot", line_color="#666", annotation_text=f"target {target:.0%}",
                    annotation_position="top left")
    f.update_layout(**(LAYOUT | dict(height=300, hovermode="closest", barmode="group")), title=title,
                    yaxis=dict(tickformat=".0%"))
    return _grid(f)


def verdict_sentence(v: dict) -> str:
    """The promotion gate's verdict in plain words, from its checks (compare.py: the challenger must
    be better on both skill vs PJM and closeness to the 80% target)."""
    c = v.get("checks", {})
    sk, cov = c.get("skill_vs_pjm", {}), c.get("coverage_80", {})
    if not sk or not cov:
        return f"**{v['status'].capitalize()}.** {v.get('reason', '')}"
    target = cov.get("target", 0.8)
    range_word = "closer to" if cov.get("challenger_better") else "further from"
    skill_word = "more" if sk.get("challenger_better") else "less"
    cov_txt = (f"its range was {range_word} the {target:.0%} target, "
               f"{cov['challenger']:.0%} of hours inside vs {cov['champion']:.0%}")
    sk_txt = f"it cut PJM's error {skill_word}, {sk['challenger']:.1%} vs {sk['champion']:.1%}"
    who = "The challenger, PJM's forecast plus a fixed band,"
    if v["status"] != "champion kept":
        return f"**The challenger takes over.** {who} won both checks: {cov_txt}, and {sk_txt}."
    wins = [t for t, ok in ((cov_txt, cov.get("challenger_better")), (sk_txt, sk.get("challenger_better"))) if ok]
    losses = [t for t, ok in ((cov_txt, cov.get("challenger_better")), (sk_txt, sk.get("challenger_better"))) if not ok]
    body = (f"{who} won one check ({wins[0]}) but lost the other: {losses[0]}." if wins
            else f"{who} lost both checks: {' and '.join(losses)}.")
    return f"**Our model stays in charge.** {body} It must win both to take over."


def models_tab() -> None:
    """Champion vs challenger, each backtested on its own Archil fork of the same frozen data, and
    the promotion gate's verdict. Reads out/archil/comparison.json (archil_runner)."""
    c = data.comparison()
    st.subheader("Which forecast model may trade")
    if not c:
        st.markdown("No model comparison yet. Run `python -m archil_runner.run_forks`.")
        return
    v, snap, models = c["verdict"], c["snapshot"], c["models"]
    where = ("on **Archil**: one frozen snapshot, one fork per model, so both models see identical data"
             if c.get("backend") == "archil" else "**locally** (Archil not used for this record)")
    st.markdown(f"Both models were backtested {where}.")
    kept = v["status"] == "champion kept"
    (st.success if kept else st.warning)(verdict_sentence(v))
    a, b = st.columns(2)
    a.plotly_chart(_score_chart(models, "coverage_80", "Actual load inside our 80% range", target=0.8),
                   width="stretch")
    b.plotly_chart(_score_chart(models, "skill_vs_pjm", "Error cut vs PJM's own forecast"), width="stretch")
    rows = []
    for m in models:
        t, sw = m.get("test") or {}, m.get("storm") or {}
        rows.append({"Model": MODEL_NAMES.get(m["model_id"], m["model_id"]), "Role": m["role"],
                     "Status": m["status"], "Range hit (80% target)": t.get("coverage_80"),
                     "Better than PJM": t.get("skill_vs_pjm"), "Pinball loss (MW)": t.get("pinball_loss"),
                     "Days tested": t.get("n_days"), "Storm range hit": sw.get("coverage_80"),
                     "Archil fork": (m.get("fork_id") or "")[:13], "Run (s)": m.get("seconds")})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config={k: st.column_config.NumberColumn(format="percent")
                                for k in ("Range hit (80% target)", "Better than PJM", "Storm range hit")}
                 | {"Pinball loss (MW)": st.column_config.NumberColumn(format="%.0f")})
    checks = [{"Check": k.replace("_", " "), "Champion": x.get("champion"), "Challenger": x.get("challenger"),
               "Challenger better": "yes" if x.get("challenger_better") else "no",
               "Decides promotion": "no (reported)" if x.get("gated") is False else "yes"}
              for k, x in v.get("checks", {}).items()]
    st.markdown("**Promotion gate.** The challenger replaces the champion only if it is better on skill against "
                "PJM and on range coverage, in the weeks before the storm. The storm itself is never used to decide.")
    st.dataframe(pd.DataFrame(checks), hide_index=True, width="stretch")
    if v.get("storm"):
        st.caption(f"Storm window: {v['storm']}.")
    st.caption(f"Snapshot {snap.get('sha256', '')[:12]}… ({snap.get('bytes', 0) / 1e6:.1f} MB"
               + (f", Archil disk {snap['disk_id']}" if snap.get("disk_id") else "")
               + f"), checkpoint {snap.get('checkpoint', '')[:40]}. Record created {str(c.get('created_at', ''))[:16]} UTC.")


def oasis_archive_line() -> None:
    """How many Oasis room messages are archived in MongoDB, and a gated button to sync new ones."""
    from approval import oasis_archive

    n = oasis_archive.count()
    if n is None:
        return
    a, b = st.columns([4, 1])
    a.caption(f"Oasis room archive: {n} messages copied into MongoDB (`oasis_messages`), exactly as Oasis "
              "returned them, so the conversation is kept even if Oasis does not keep it.")
    with st.expander(f"Oasis room messages ({n}), newest first"):
        size = 20
        pages = max(1, -(-n // size))
        page = min(int(st.session_state.get("oasis-page", 0)), pages - 1)
        nav = st.columns([1, 1, 4])
        nav[0].button("◀ Newer", key="oasis-newer", disabled=page == 0,
                      on_click=lambda: st.session_state.update({"oasis-page": page - 1}))
        nav[1].button("Older ▶", key="oasis-older", disabled=page >= pages - 1,
                      on_click=lambda: st.session_state.update({"oasis-page": page + 1}))
        nav[2].markdown(f"Messages **{page * size + 1}–{min((page + 1) * size, n)}** of {n} (page {page + 1} of {pages})")
        rows = [{"Sent (ET)": pd.Timestamp(m.get("sent_at")).tz_convert(ET).strftime("%b %-d, %-I:%M:%S %p")
                 if m.get("sent_at") else "",
                 "Type": ("Escalation" if str(m.get("content", "")).startswith("ESCALATION")
                          else str(m.get("content", "")).split(" ")[0].capitalize() or "Message"),
                 "Message": str(m.get("content", "")).replace("\n", " / ")[:220],
                 "Oasis id": str(m.get("_id", ""))[:8]} for m in oasis_archive.latest(page * size, size)]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    allowed, _ = _approvals_allowed()
    if _oasis_on() and b.button("Sync Oasis room", key="oasis-sync", disabled=not allowed):
        from approval import audit
        from approval.oasis import OasisClient

        try:
            client = OasisClient.from_env()
            added, _had = oasis_archive.archive(oasis_archive.fetch_all(client),
                                                audit._mongo().database[oasis_archive.COLLECTION], client.room_id)
            st.toast(f"Archived {added} new Oasis message{'s' if added != 1 else ''}.")
        except Exception as e:
            st.toast(f"Oasis sync failed: {type(e).__name__}")
        st.rerun()


def approvals_review() -> None:
    """Manager view of the compliance log (approval/audit.py): every escalation, the answer, who gave
    it and how fast, the exact Oasis messages, and whether the hash chain is intact."""
    from approval import audit

    st.subheader("Approval record")
    st.caption("Every escalation and every human answer, kept permanently in MongoDB (when connected) "
               "and in an append-only local file. Oasis carries the messages; this is the record.")
    events, source = audit.read_store()
    if not events:
        where = "MongoDB Atlas" if source == "MongoDB" else "this copy's local record"
        st.markdown(f"Nothing recorded yet in {where}. A record appears here as soon as a person answers a "
                    "request: on the Desk, open a day where the agent has a limit (for example Jan 21 or Jan 25), "
                    "click **Show an example request**, then **Approve** or **Reject**.")
        return
    ok, msg = audit.verify(audit.read()) if source == "local file" else audit.verify_chains(events)
    c = st.columns(4)
    rows = audit.summary(events)
    real = [r for r in rows if not r["example"]]
    examples = len(rows) - len(real)
    c[0].metric("Orders sent to a person", len(real),
                f"+ {examples} example request{'s' if examples != 1 else ''} answered" if examples else None,
                delta_color="off")
    c[1].metric("Approved", sum(r["verdict"] == "APPROVE" for r in real))
    c[2].metric("Rejected or blocked", sum(r["verdict"] in ("REJECT", "BLOCK") for r in real))
    c[3].metric("Record integrity", "Intact" if ok else "BROKEN", msg, delta_color="off" if ok else "inverse")
    st.caption(f"Source: {source}. Example requests are listed but marked, and never counted.")
    oasis_archive_line()
    # Newest first, PAGE_SIZE at a time; Older/Newer step back and forth through the history.
    size = int(st.session_state.get("audit-size", 10))
    pages = max(1, -(-len(rows) // size))
    page = min(int(st.session_state.get("audit-page", 0)), pages - 1)
    shown = rows[page * size:(page + 1) * size]
    nav = st.columns([1, 1, 3, 1])
    nav[0].button("◀ Newer", key="audit-newer", disabled=page == 0,
                  on_click=lambda: st.session_state.update({"audit-page": page - 1}))
    nav[1].button("Older ▶", key="audit-older", disabled=page >= pages - 1,
                  on_click=lambda: st.session_state.update({"audit-page": page + 1}))
    first, last = page * size + 1, page * size + len(shown)
    nav[2].markdown(f"Orders **{first}–{last}** of {len(rows)}, newest first (page {page + 1} of {pages})")
    nav[3].selectbox("Per page", [10, 25, 50], key="audit-size", label_visibility="collapsed",
                     on_change=lambda: st.session_state.update({"audit-page": 0}))
    df = pd.DataFrame(shown)
    show = df[["order_id", "example", "channel", "asked_mw", "verdict", "approved_mw", "approver",
               "escalated_at", "decided_at", "seconds_to_decide", "reviewed_by"]]
    st.dataframe(show, hide_index=True, width="stretch",
                 column_config={"seconds_to_decide": st.column_config.NumberColumn("Seconds to decide"),
                                "asked_mw": "Asked (MW)", "approved_mw": "Allowed (MW)"})
    pick = st.selectbox("Order", [r["order_id"] for r in shown], key=f"audit-order-{page}")
    with st.expander(f"Full record for {pick}", expanded=False):
        for ev in [e for e in events if e.get("order_id") == pick]:
            st.markdown(f"**{ev['kind']}** · {str(ev['at'])[:19]} UTC")
            if ev.get("text"):
                st.code(ev["text"], language=None)
            st.caption(", ".join(f"{k}: {v}" for k, v in ev.items()
                                 if k not in ("kind", "at", "text", "hash", "prev") and v not in (None, "", [])))
    allowed, note = _approvals_allowed()
    if st.button(f"Mark {pick} as reviewed", key="audit-review", disabled=not allowed):
        audit.record("reviewed", pick, reviewer=os.environ.get("REVIEWER_NAME", "manager"))
        st.rerun()
    if not allowed:
        st.caption(note)


def trade_summary(t: data.Tables, human: pd.DataFrame, day: date, last: bool) -> None:
    """In words: did the agent make or lose money up to this day, and on how many trades."""
    s = t.replay.get("settlements", pd.DataFrame())
    if s.empty:
        return
    ok = set()
    if human is not None and not human.empty:
        h = human.drop_duplicates("order_id", keep="last")
        ok = set(h.loc[h["verdict"] == "APPROVE", "order_id"])
    s = s[(s["day"] <= day) & ((s["status"] == "FILLED") | s["order_id"].isin(ok))]
    when = "End of the replay" if last else f"Up to {day.strftime('%b %d')}"
    if s.empty:
        st.markdown(f"**{when}: no trades yet, so no money made or lost.**")
        return
    total, won, lost = float(s["pnl"].sum()), int((s["pnl"] > 0).sum()), int((s["pnl"] <= 0).sum())
    word = "made" if total >= 0 else "lost"
    st.markdown(f"**{when}: the agent {word} ${abs(total):,.0f} (simulated, after costs)** on {len(s)} trades. "
                f"{won} made money and {lost} lost money. Best ${s['pnl'].max():,.0f}, worst ${s['pnl'].min():,.0f}.")


def main() -> None:
    st.set_page_config(page_title="Earned Authority Desk", layout="wide")
    st.markdown("<style>.block-container {padding-top: 3.6rem; padding-bottom: 1rem;} "
                "div[data-testid='stMetricValue'] {font-size: 30px;}</style>"
                "<span style='font-size:26px;font-weight:700'>Earned Authority Desk</span>"
                "<span style='font-size:18px;color:#555'> &nbsp; Replay of Winter Storm Fern, Dec 10 to Jan 30. "
                "All trades are simulated; nothing is sent to the market.</span>", unsafe_allow_html=True)
    try:
        t = _load(data.files_signature())
    except data.MissingTables as e:
        st.error(str(e))
        st.stop()
    human = _human_df()
    days = data.days(t)
    if not days:
        st.error(f"The replay output in {data.replay_dir()}/ has no forecast rows, so there is nothing to show.")
        st.stop()
    if t.source == "demo":
        st.error("DEMO DATA: forecasts, prices, P&L and the tier path below are made up (DEMO=1). "
                 "Decisions come from the real governor.")
    for n in t.notes:
        if t.source != "demo" or not n.startswith("DEMO"):
            st.info(n)
    st.markdown("<style>.stMarkdown p, .stMarkdown li, .stMarkdown td, .stMarkdown th "
                "{font-size: 18px;}</style>", unsafe_allow_html=True)
    if st.session_state.get("play_next") in days:
        st.session_state["day"] = st.session_state.pop("play_next")
    if st.session_state.get("day") not in days:
        st.session_state["day"] = date(2026, 1, 27) if date(2026, 1, 27) in days else days[0]
    over, desk, models_tab_, approvals_tab, walk, about, tools = st.tabs(
        ["Overview", "Desk", "Models", "Approvals", "Walkthrough", "About", "Sponsor tools"])
    with tools:
        sponsor_tools()
    with over:
        _overview(t, human, st.session_state["day"])
    with models_tab_:
        models_tab()
    with approvals_tab:
        approvals_review()
    with walk:
        _doc("walkthrough.md")
    with about:
        _doc("about.md")
    with desk:
        _desk(t, human, days)
    _play_step(days)


def _play(start: date) -> None:
    st.session_state["play_next"] = start
    st.session_state["playing"] = True
    st.session_state["reveal"] = True


def _stop() -> None:
    st.session_state["playing"] = False


def _play_step(days: list) -> None:
    """Live replay: after the page is drawn, wait a moment and move to the next day."""
    if not st.session_state.get("playing"):
        return
    i = days.index(st.session_state["day"])
    if i >= len(days) - 1:
        st.session_state["playing"] = False
        return
    clock.sleep(float(os.environ.get("PLAY_STEP_S", "0.7")))
    st.session_state["play_next"] = days[i + 1]
    st.rerun()


def live_ticker(t: data.Tables, human: pd.DataFrame, day: date) -> None:
    """One line of running numbers for the selected day: what a desk would watch as the replay plays."""
    tr = t.replay["tiers"].set_index("day")
    r = tr.loc[day] if day in tr.index else None
    log = data.decision_log(t, day, human)
    c = _counts(log)
    s = t.replay.get("settlements", pd.DataFrame())
    filled = s[(s["day"] <= day) & (s["status"] == "FILLED")] if len(s) else s
    p = t.replay["pnl"]
    p = p[p["day"] <= day]
    extra = data.human_pnl(t, human)
    total = (float(p["pnl_cum"].iloc[-1]) if len(p) else 0.0) + float(sum(v for d, v in extra.items() if d <= day))
    k = st.columns(5)
    k[0].metric("Day", day.strftime("%a %b %-d"))
    k[1].metric("Authority", f"Tier {int(r['tier_in_force'])} · {float(r['limit_mw']):.0f} MW" if r is not None else "None yet")
    k[2].metric("Today's trades", f"{c['APPROVE'] + c['RESIZE']} of {len(log)} allowed" if len(log) else "None proposed")
    k[3].metric("Trades so far", f"{len(filled)}" + (f", {int((filled['pnl'] > 0).sum())} made money" if len(filled) else ""))
    k[4].metric("Simulated profit so far", _money(total) if total else "$0")
    if r is not None:
        st.markdown(f"**Governor:** {str(r['reason']).split('. ')[0].rstrip('.')}.")


def trades_chart(t: data.Tables, extra: pd.Series, first: date, last: date, day: date) -> go.Figure:
    """Per day: how many proposed trades were allowed, cut, blocked or sent to a person, and the running
    simulated profit. Same date axis as the authority timeline."""
    d = t.replay["decisions"].merge(t.replay["orders"][["id", "day"]], left_on="order_id", right_on="id")
    f = go.Figure()
    for verdict, name, colour in (("APPROVE", "Allowed in full", GOOD), ("RESIZE", "Allowed, cut to the limit", OURS),
                                  ("ESCALATE", "Sent to a person", PJM), ("BLOCK", "Blocked", BAD)):
        n = d[d["verdict"] == verdict].groupby("day").size()
        if len(n):
            f.add_trace(go.Bar(x=list(n.index), y=n.values, name=name,
                               marker=dict(color=colour, opacity=[1.0 if x <= day else 0.2 for x in n.index]),
                               hovertemplate="%{x|%a %b %d}: %{y} " + name.lower() + "<extra></extra>"))
    p = t.replay["pnl"].sort_values("day")
    total = p["pnl_cum"] + p["day"].map(lambda x: float(extra.get(x, 0.0))).cumsum()
    f.add_trace(go.Scatter(x=p["day"], y=total, yaxis="y2", line=dict(color="#c9c9c9", width=3, shape="hv"),
                           hoverinfo="skip", showlegend=False))
    past = p["day"] <= day
    f.add_trace(go.Scatter(x=p["day"][past], y=total[past], name="Simulated profit, running total ($)", yaxis="y2",
                           line=dict(color=ACTUAL, width=3, shape="hv"),
                           hovertemplate="%{x|%a %b %d}: $%{y:,.0f} simulated<extra></extra>"))
    if first <= day <= last:
        f.add_vline(x=pd.Timestamp(day), line=dict(color=ACTUAL, width=1, dash="dash"))
    f.update_layout(**(LAYOUT | dict(height=280, hovermode="closest", font=dict(size=18), margin=TIMELINE_MARGIN,
                                     hoverlabel=dict(font_size=16))), barmode="stack", bargap=0.2,
                    yaxis=dict(title="Trades proposed", automargin=False, dtick=2),
                    yaxis2=dict(title="Simulated $", overlaying="y", side="right", showgrid=False,
                                automargin=False, rangemode="tozero"))
    f.update_xaxes(range=_span(first, last))
    return _grid(f)


@st.cache_data(show_spinner=False)
def _closure_series(signature: tuple) -> pd.DataFrame:
    """Per day, the closure level the governor saw (same functions as the replay). Cached per input files."""
    t = _load(signature)
    rows = []
    for d in sorted(set(t.replay["tiers"]["day"])):
        ev = data.event_view(t, d)
        rows.append({"day": d, "headline": ev["headline"], "top": ev["top"], "top_zone": ev["top_zone"],
                     "regime": ev["regime"], "zone_min": ev["zone_min"], "headline_min": ev["headline_min"]})
    return pd.DataFrame(rows)


def closures_timeline(c: pd.DataFrame, first: date, last: date, day: date) -> go.Figure:
    """School and office closures the governor could see, per day, against the unusual-day rule."""
    seen = [1.0 if d <= day else 0.25 for d in c["day"]]
    f = go.Figure(go.Bar(
        x=c["day"], y=c["top"], name="Highest zone (0 to 100)",
        marker=dict(color=[BAD if r else "#9ec5f0" for r in c["regime"]], opacity=seen),
        customdata=[f"{z or 'no zone'}: {'unusual day, tier cut one step' if r else 'normal day'}"
                    for z, r in zip(c["top_zone"], c["regime"])],
        hovertemplate="%{x|%a %b %d}: %{y:.0f} in %{customdata}<extra></extra>"))
    f.add_trace(go.Scatter(x=c["day"], y=c["headline"], name="PJM-wide level", mode="lines+markers",
                           line=dict(color=OURS, width=3), marker=dict(size=7),
                           hovertemplate="%{x|%a %b %d}: %{y:.0f} PJM-wide<extra></extra>"))
    if len(c):
        f.add_hline(y=float(c["zone_min"].iloc[0]), line_dash="dot", line_color="#666",
                    annotation_text=f"Rule: any zone at {c['zone_min'].iloc[0]:.0f} makes it an unusual day "
                                    "(red bar)", annotation_position="top left", annotation_font_size=16)
    if first <= day <= last:
        f.add_vline(x=pd.Timestamp(day), line=dict(color=ACTUAL, width=1, dash="dash"))
    f.update_layout(**(LAYOUT | dict(height=250, hovermode="closest", font=dict(size=18), margin=TIMELINE_MARGIN,
                                     hoverlabel=dict(font_size=16))), bargap=0.2,
                    yaxis=dict(title="Closures", range=[0, 112], automargin=False))
    f.update_xaxes(range=_span(first, last))
    return _grid(f)


def _overview(t: data.Tables, human: pd.DataFrame, day: date) -> None:
    """The whole replay on one date axis: authority, trades and simulated profit, weather, demand."""
    tr = t.replay["tiers"].set_index("day")
    if tr.empty:
        st.markdown("No tier record in the replay output.")
        return
    first, last = tr.index.min(), tr.index.max()
    extra = data.human_pnl(t, human)
    st.markdown("**Seven weeks on one timeline.** The agent starts with no limit, earns one from its paper record, "
                "trades inside it, is held back on unusual days and loses it when its forecast range fails. "
                "Press play to replay it day by day; days still to come are grey.")
    b = st.columns([2, 2, 1, 5])
    playing = bool(st.session_state.get("playing"))
    storm = max(first, date(2026, 1, 18))
    b[0].button("▶ Play the storm (Jan 18 to 30)", key="play-storm", on_click=_play, args=(storm,),
                type="primary", width="stretch", disabled=playing)
    b[1].button("▶ Play all seven weeks", key="play-all", on_click=_play, args=(first,), width="stretch",
                disabled=playing)
    b[2].button("■ Stop", key="play-stop", on_click=_stop, width="stretch", disabled=not playing)
    live_ticker(t, human, day)
    st.markdown("**1 · AUTHORITY** &nbsp; solid = limit in force · dotted = earned from the record · grey = days "
                "still to come · triangles = changes (hover for the reason) · numbers = demo stops")
    st.plotly_chart(authority_chart(t.replay["tiers"], data.applied_limits(t), day), width="stretch",
                    key="overview-authority")
    st.markdown("**2 · TRADES AND SIMULATED PROFIT** &nbsp; bars = what the governor did with each day's proposed "
                "trades · line = simulated profit after costs")
    st.plotly_chart(trades_chart(t, extra, first, last, day), width="stretch", key="overview-trades")
    st.markdown("**3 · SCHOOL AND OFFICE CLOSURES** &nbsp; what the governor could see the morning before · red = "
                "unusual day, tier cut one step · zone detail and sources are on the Desk tab, Closures view")
    st.plotly_chart(closures_timeline(_closure_series(data.files_signature()), first, last, day), width="stretch",
                    key="overview-closures")
    w = _weather()
    if len(w):
        st.markdown("**4 · WEATHER** &nbsp; observed, average of seven PJM cities; context only, not what the agent saw")
        st.plotly_chart(weather_chart(w, first, last, day), width="stretch", key="overview-weather")
    st.markdown("**5 · POWER DEMAND** &nbsp; hourly: the agent's forecast and range, the grid operator's forecast, "
                "and what happened")
    f = forecast_chart(t.replay["forecasts"], day, True)
    f.update_layout(margin=TIMELINE_MARGIN, height=300, font=dict(size=18))
    f.update_xaxes(range=_span(first, last))
    st.plotly_chart(f, width="stretch", key="overview-demand")


def _json(path: str) -> object:
    import json
    try:
        return json.loads((ROOT / path).read_text())
    except Exception:
        return None


SPONSOR_TOOLS = [
    ("Archil", "Fair model comparison on frozen data",
     "The hourly data table is frozen as a checkpoint. Each forecasting model is then backtested on its own fork "
     "of that checkpoint, so both are scored on identical data and neither run can change what the other sees. "
     "The result decides which model is allowed to trade.",
     "Real fork run: one snapshot sandbox paused as the checkpoint, two forks, about 40 seconds end to end. "
     "Results match the local run.",
     "Models tab · `archil_runner/` · `out/archil/comparison.json`"),
    ("Oasis", "Human approval and its record",
     "When the governor sends an order to a person, the request is posted to an Oasis room. The person's Approve "
     "or Reject is posted to the same room, and the verdict the desk shows is the one read back from Oasis by fixed "
     "rules. No reply means reject. The agent never posts an answer.",
     "Working against the live API: request posted and answer read back. Without Oasis keys (for example on the "
     "hosted copy) the click is recorded on the desk instead. The current replay has no order large enough to "
     "need a person, so the Desk tab shows a labelled example.",
     "Approvals tab · Desk tab, Decisions view · `approval/oasis.py`"),
    ("You.com", "Evidence for closures, and why a forecast missed",
     "Search with citations checks each school and office closure announcement against a public source, and after "
     "the fact explains why the grid operator's forecast missed. The explanations are never read by the agent or "
     "the governor.",
     "Built. Results are cached in the repository so the demo runs with no network.",
     "Desk tab, Closures view (check column) and the “Why did PJM's forecast miss?” section · `events/verify.py`, "
     "`events/explain.py`"),
    ("MongoDB Atlas", "Store for closure observations and the daily index",
     "Every closure announcement is stored with the time it was announced and its source, and the daily closure "
     "level per zone is computed from them. The governor's unusual-day rule reads that level.",
     "Built, with a local file fallback. The demo reads the exported copy in `out/index/`.",
     "Overview tab, closures row · Desk tab, Closures view · `events/`"),
    ("Coder", "Cloud workspace for parallel work",
     "Both of us ran Claude Code there, and a self-contained task was sent to Claude Opus 5.5 in a Coder workspace "
     "while work continued locally: the one-command pre-demo check.",
     "Used for the build. The check renders the four demo stops with the network blocked and compares the "
     "documents' numbers with the data.",
     "`scripts/demo_check.py`"),
    ("Cognee", "Explanation graph for the January 27 forecast miss",
     "Planned as a graph linking the miss to closures, weather and sources.",
     "Cut for time, as the plan allowed. Not in the build.",
     "Not shown"),
]


def sponsor_tools() -> None:
    """What each sponsor tool does in the system, how far it got, and where to see it."""
    st.markdown("**How the sponsor tools are used.** Each has one job in the system. The status column says how far "
                "it got today; nothing here is claimed beyond that.")
    facts = []
    cmp_ = _json("out/archil/comparison.json")
    if isinstance(cmp_, dict) and cmp_.get("results"):
        facts.append(f"Archil comparison on record: {len(cmp_['results'])} model runs, backend “{cmp_.get('backend')}”, "
                     f"checkpoint `{str(cmp_.get('snapshot', {}).get('checkpoint', ''))[:40]}`.")
    ver = _json("events/verifications.json")
    if isinstance(ver, list):
        facts.append(f"You.com: {len(ver)} closure checks and "
                     f"{len(_json('events/miss_explanations.json') or [])} forecast-miss explanations cached.")
    for name, job, how, status, where in SPONSOR_TOOLS:
        with st.container(border=True):
            a, b = st.columns([1, 3])
            a.markdown(f"<div style='font-size:26px;font-weight:700'>{name}</div>"
                       f"<div style='font-size:18px;color:#555'>{job}</div>", unsafe_allow_html=True)
            b.markdown(f"{how}\n\n**Status:** {status}\n\n**Where to see it:** {where}")
    for f in facts:
        st.markdown(f"- {f}")
    st.markdown("Built with Claude Code throughout; `docs/workflow.md` describes the workflows and which model did "
                "which task.")


def _doc(name: str) -> None:
    path = ROOT / "docs" / name
    st.markdown(path.read_text() if path.exists() else f"docs/{name} is missing.")


def _jump(d: date, reveal: bool | None = None, view: str | None = None) -> None:
    st.session_state["day"] = d
    if reveal is not None:
        st.session_state["reveal"] = reveal
    if view is not None:
        st.session_state["view"] = view


def _words(n: int) -> str:
    names = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")
    return names[n] if 0 <= n < len(names) else str(n)


def _ampm(h: int) -> str:
    return f"{(h - 1) % 12 + 1} {'AM' if h < 12 else 'PM'}"


def _money(v: float) -> str:
    return f"{'+' if v > 0 else '-' if v < 0 else ''}${abs(v):,.0f}"


def _limits() -> dict[int, float]:
    tiers = _policy().get("tiers", {})
    return {int(k): float(v.get("limit_mw", 0)) for k, v in tiers.items()}


def _counts(log: pd.DataFrame) -> dict[str, int]:
    v = log["Verdict"].value_counts() if len(log) else {}
    return {k: int(v.get(data.VERDICTS[k], 0)) for k in ("APPROVE", "RESIZE", "BLOCK", "ESCALATE")}


def _day_fc(fc: pd.DataFrame, day: date) -> pd.DataFrame:
    d = fc[fc["day"] == day].copy()
    d["h"] = [pd.Timestamp(x).hour for x in d["hour"]]
    return d.sort_values("h")


def headline(t: data.Tables, day: date, days: list, log: pd.DataFrame, reveal: bool) -> None:
    """Date, stop name and one sentence saying what happened on this day."""
    stops = [d for d, *_ in STORY if d in days]
    n = next((i for i, (d, *_) in enumerate(STORY, 1) if d == day and d in days), None)
    tr = t.replay["tiers"].set_index("day")
    r = tr.loc[day] if day in tr.index else None
    c, fc = _counts(log), _day_fc(t.replay["forecasts"], day)
    limit = float(r["limit_mw"]) if r is not None else 0.0
    name, text = "", ""
    if n == 1 and r is not None and r.get("paper_trades") is not None and not pd.isna(r.get("paper_win_rate")):
        text = (f"After five weeks with no limit, the agent's paper record turned: {int(r['paper_trades'])} paper "
                f"trades, {r['paper_win_rate']:.0%} made money. The governor gives it {limit:.0f} MW an hour.")
    elif n == 2 and len(log):
        text = (f"The agent asked for {_words(len(log))} trades without knowing its limit. The governor allowed "
                f"{_words(c['APPROVE'])} in full, cut {_words(c['RESIZE'])} to {limit:.0f} MW and blocked "
                f"{_words(c['BLOCK'])}." + (f" {_words(c['ESCALATE']).capitalize()} went to a person."
                                            if c["ESCALATE"] else ""))
    elif n == 3 and len(fc) and len(log):
        ev = data.event_view(t, day)
        blocked = (f"all {_words(len(log))}" if c["BLOCK"] == len(log)
                   else f"{_words(c['BLOCK'])} of {_words(len(log))}")
        text = (f"The agent expected {fc['q50'].max() / 1000:.0f} GW where the grid operator expected "
                f"{fc['pjm_forecast'].max() / 1000:.0f}. "
                + (f"Closures made it an unusual day, so the governor cut its limit to {limit:.0f} MW and blocked "
                   f"{blocked} trades." if ev["regime"] else f"The governor blocked {blocked} trades."))
        if reveal and fc["actual"].notna().any():
            text += f" Actual demand: {fc['actual'].max() / 1000:.0f} GW."
    elif n == 4:
        text = ("On Jan 27 and 28 demand fell outside the agent's own range for most of the day. Two days later, "
                "when those results are known, it loses a tier, then another. Being right once does not keep authority.")
    if n is not None:
        name = STORY[n - 1][1]
    if not text and r is not None:
        text = str(r["reason"]).split(". ")[0].rstrip(".") + "."
    with st.container(border=True):
        where = f" · Stop {n} of {len(STORY)}" if n else ""
        st.markdown(f"<div style='font-size:18px;color:#555'><b>{day.strftime('%A, %B %-d, %Y')}{where}</b></div>"
                    f"<div style='font-size:32px;font-weight:700;line-height:1.2'>{name or 'Day in the replay'}</div>"
                    f"<div style='font-size:20px;line-height:1.4'>{text}</div>", unsafe_allow_html=True)


def story_cards(t: data.Tables, day: date, log: pd.DataFrame, extra: pd.Series, reveal: bool) -> None:
    """Four cards in story order: authority, what the agent wanted, what the governor allowed, what happened."""
    lim = _limits()
    tr = t.replay["tiers"].set_index("day")
    r = tr.loc[day] if day in tr.index else None
    c = _counts(log)
    cols = st.columns(4)
    with cols[0].container(border=True):
        if r is None:
            st.metric("1 · Authority today", "No tier yet")
        else:
            tier, earned = int(r["tier_in_force"]), int(r["earned_tier"])
            prev = tr["tier_in_force"].shift().get(day)
            if earned > tier:
                ev = data.event_view(t, day)
                note = (f"Earned Tier {earned} · {lim.get(earned, 0):.0f} MW, cut {_words(earned - tier)} step: "
                        f"closures at {ev['top']:.0f} in {ev['top_zone']}")
            elif pd.isna(prev) or int(prev) == tier:
                note = f"{data.TIER_NAMES[tier]}. Same as yesterday"
            else:
                note = f"{data.TIER_NAMES[tier]}. {'Up' if tier > prev else 'Down'} from Tier {int(prev)} yesterday"
            st.metric("1 · Authority today", f"Tier {tier} · {float(r['limit_mw']):.0f} MW")
            st.markdown(note)
    o = t.replay["orders"]
    o = o[o["day"] == day]
    with cols[1].container(border=True):
        if o.empty:
            st.metric("2 · The agent wanted", "No trades")
            st.markdown("Its gap to the grid operator was inside its own uncertainty")
        else:
            kinds = set(o["direction"])
            kind = "sell orders" if kinds == {"INC"} else "buy orders" if kinds == {"DEC"} else "orders"
            st.metric("2 · The agent wanted", f"{len(o)} {kind}")
            st.markdown(f"{o['mw'].min():.1f} to {o['mw'].max():.1f} MW an hour, "
                        f"{_ampm(int(o['hour'].min()))} to {_ampm(int(o['hour'].max()))}")
    with cols[2].container(border=True):
        if o.empty:
            st.metric("3 · The governor allowed", "Nothing to rule on")
            st.markdown("No orders were proposed")
        else:
            limit = float(r["limit_mw"]) if r is not None else 0.0
            parts = [f"{c['APPROVE']} in full" if c["APPROVE"] else "",
                     f"{c['RESIZE']} cut to {limit:.0f} MW" if c["RESIZE"] else "",
                     f"{c['BLOCK']} blocked" if c["BLOCK"] else "",
                     f"{c['ESCALATE']} waiting for a person" if c["ESCALATE"] else ""]
            st.metric("3 · The governor allowed", f"{c['APPROVE'] + c['RESIZE']} of {len(o)}")
            st.markdown(" · ".join(p for p in parts if p))
    p = t.replay["pnl"]
    today = float(p.loc[p["day"] == day, "pnl_day"].sum()) + float(extra.get(day, 0.0))
    upto = p[p["day"] <= day]
    total = (float(upto["pnl_cum"].iloc[-1]) if len(upto) else 0.0) + float(sum(v for d, v in extra.items() if d <= day))
    with cols[3].container(border=True):
        label = "4 · What happened: simulated profit" + (" (DEMO, made up)" if t.source == "demo" else "")
        if not reveal:
            st.metric(label, "Hidden until reveal")
            st.markdown("Turn on “Reveal outcome”")
        else:
            traded = c["APPROVE"] + c["RESIZE"]
            st.metric(label, f"{_money(today)} simulated" if traded or today else "$0 traded")
            st.markdown(f"{_money(total)} simulated to date"
                        + (". Nothing was allowed to trade today" if len(o) and not traded else ""))


def day_forecast_chart(t: data.Tables, day: date, reveal: bool, human: pd.DataFrame) -> go.Figure:
    """The selected day only: the agent's range and median, the grid operator's forecast, actual demand."""
    d = _day_fc(t.replay["forecasts"], day)
    f = go.Figure()
    if d.empty:
        return _grid(f.update_layout(**LAYOUT))
    gw = {k: d[k] / 1000 for k in ("q10", "q50", "q90", "pjm_forecast", "actual")}
    f.add_trace(go.Scatter(x=d["h"], y=gw["q90"], line=dict(width=0), hoverinfo="skip", showlegend=False))
    f.add_trace(go.Scatter(x=d["h"], y=gw["q10"], fill="tonexty", fillcolor=BAND, line=dict(width=0),
                           name="Agent's likely range (80%)", hoverinfo="skip"))
    f.add_trace(go.Scatter(x=d["h"], y=gw["q50"], line=dict(color=OURS, width=3),
                           name=f"Agent's forecast, peak {gw['q50'].max():.1f} GW", hovertemplate="%{y:.1f} GW"))
    f.add_trace(go.Scatter(x=d["h"], y=gw["pjm_forecast"], line=dict(color=PJM, width=3, dash="dash"),
                           name=f"Grid operator's forecast, peak {gw['pjm_forecast'].max():.1f} GW",
                           hovertemplate="%{y:.1f} GW"))
    shown = ["q10", "q90", "pjm_forecast"]
    if reveal and gw["actual"].notna().any():
        f.add_trace(go.Scatter(x=d["h"], y=gw["actual"], line=dict(color=ACTUAL, width=3),
                               name=f"What happened, peak {gw['actual'].max():.1f} GW", hovertemplate="%{y:.1f} GW"))
        shown.append("actual")
    lo, hi = min(gw[k].min() for k in shown), max(gw[k].max() for k in shown)
    span = max(hi - lo, 1.0)
    log = data.decision_log(t, day, human)
    if len(log):
        traded = log["Simulated P&L ($)"].notna() & log["Allowed (MW)"].fillna(0).gt(0)
        hours = [int(h[:2]) for h in log["Hour"]]
        f.add_trace(go.Scatter(
            x=hours, y=[lo - span * 0.07] * len(hours), mode="markers", name="Hours the agent asked to trade",
            marker=dict(symbol=["triangle-up" if k else "triangle-up-open" for k in traded], size=16, color=ACTUAL,
                        line=dict(width=2, color=ACTUAL)),
            customdata=[f"{v}" for v in log["Verdict"]], hovertemplate="%{customdata}<extra></extra>"))
    f.update_layout(**(LAYOUT | dict(height=300, font=dict(size=18), legend=dict(orientation="h", y=1.32, x=0))),
                    yaxis=dict(title="GW", range=[lo - span * 0.14, hi + span * 0.06]))
    f.update_xaxes(tickmode="array", tickvals=[0, 6, 12, 18, 23], ticktext=["12 AM", "6 AM", "12 PM", "6 PM", "11 PM"])
    return _grid(f)


SHORT_WHY = [("EVENT_REGIME", "Unusual day: closures"), ("TIER_HOURS", "Over {hours} hours a day"),
             ("TIER_CAP", "Over the {limit:.0f} MW limit")]


def decisions_table(log: pd.DataFrame, limit: float, hours: object) -> pd.DataFrame:
    """The day's decisions with short wording: hour, asked, allowed, verdict, why, simulated profit."""
    def why(text: str) -> str:
        parts = str(text).split("; ")
        for code, short in SHORT_WHY:
            if data.REASONS[code] in parts:
                return short.format(limit=limit, hours=hours if hours else "the allowed")
        return "Within the limit" if text == "Within limits" else parts[0]

    def profit(v: float, verdict: str) -> str:
        if pd.isna(v):
            return "Waiting for a person" if verdict == data.VERDICTS["ESCALATE"] else "Not traded"
        return _money(v)

    return pd.DataFrame({
        "Hour": [_ampm(int(h[:2])) for h in log["Hour"]],
        "Asked": [f"{'Sell' if str(a).startswith('Sell') else 'Buy'} {m:.1f}" for a, m in zip(log["Trade"], log["Asked (MW)"])],
        "Allowed (MW)": [f"{m:.1f}" for m in log["Allowed (MW)"].fillna(0)],
        "Verdict": [str(v).replace("Allowed, cut to limit", "Allowed, cut") for v in log["Verdict"]],
        "Why": [why(w) for w in log["Why"]],
        "Simulated profit": [profit(v, k) for v, k in zip(log["Simulated P&L ($)"], log["Verdict"])],
    })


def evidence_decisions(t: data.Tables, day: date, log: pd.DataFrame, human: pd.DataFrame) -> None:
    tr = t.replay["tiers"].set_index("day")
    tier = int(tr.loc[day, "tier_in_force"]) if day in tr.index else 0
    limit = float(tr.loc[day, "limit_mw"]) if day in tr.index else 0.0
    hours = _policy().get("tiers", {}).get(max(tier, 1), {}).get("hours_per_day")
    if log.empty:
        st.markdown("**No trades proposed for this day:** the agent's forecast and the grid operator's were close.")
    else:
        st.dataframe(decisions_table(log, limit, hours), hide_index=True, width="stretch")
        ev = data.event_view(t, day)
        if ev["regime"]:
            st.markdown(f"<div style='background:#fdecec;padding:10px 14px;border-radius:6px;font-size:18px'>"
                        f"<b>Unusual day rule:</b> school and office closures reached {ev['top']:.0f} of 100 in "
                        f"{ev['top_zone']} (the rule starts at {ev['zone_min']:.0f}). The rule looks at conditions, "
                        f"not at who turns out right. Sources are in the Closures view.</div>",
                        unsafe_allow_html=True)
    approval_card(t, day, human)


def evidence_record(t: data.Tables, day: date) -> None:
    tr = t.replay["tiers"].set_index("day")
    if day not in tr.index:
        st.markdown("No tier record for this day yet.")
        return
    r = tr.loc[day]
    st.markdown(f"**The governor's reason:** {r['reason']}")
    s = st.columns(3)
    s[0].metric("Range hit rate", f"{r['coverage_80']:.0%}", help="Share of hours inside the agent's 80% range")
    s[1].metric("Better than PJM", f"{r['skill_vs_pjm']:+.0%}", help="Error cut vs the grid operator's forecast")
    s[2].metric("Right direction", f"{r['sign_rate']:.0%}")
    paper_record(r)


GRID_VERSIONS = {"Day-ahead (known by 11 AM the day before, used to trade)": "closure_da",
                 "Morning (known by 7 AM on the day, explains)": "closure_rt"}


def closure_grid(idx: pd.DataFrame, day: date, col: str, zone_min: float) -> go.Figure:
    """U8: zones x days, the closure score in each cell, one hue; today's column outlined."""
    df = idx.copy()
    df["day"] = df["day"].map(data._as_day)
    days = sorted(d for d in df["day"].unique() if date(2026, 1, 23) <= d <= date(2026, 1, 30))
    m = df.pivot_table(index="zone", columns="day", values=col, aggfunc="max").reindex(index=list(ZONES), columns=days)
    labels = [d.strftime("%a %b %-d") for d in days]
    f = go.Figure(go.Heatmap(z=m.values, x=labels, y=list(m.index), zmin=0, zmax=100, colorscale="Blues",
                             text=m.round(0).fillna(0).astype(int).values, texttemplate="%{text}",
                             textfont=dict(size=14), xgap=2, ygap=2,
                             colorbar=dict(title="0-100", thickness=10),
                             hovertemplate="%{y}, %{x}: %{z:.0f}<extra></extra>"))
    if day in days:
        k = days.index(day)
        f.add_shape(type="rect", x0=k - 0.5, x1=k + 0.5, y0=-0.5, y1=len(ZONES) - 0.5,
                    line=dict(color="#f2a600", width=3))
    f.update_layout(**(LAYOUT | dict(height=330, hovermode="closest", margin=dict(l=10, r=10, t=10, b=10))),
                    yaxis=dict(autorange="reversed"), xaxis=dict(side="top"))
    return f


def evidence_closures(t: data.Tables, day: date) -> None:
    from events.index import cutoff_da

    ev = data.event_view(t, day)
    version = st.radio("Version", list(GRID_VERSIONS), key="grid-version", horizontal=True,
                       label_visibility="collapsed")
    col = GRID_VERSIONS[version]
    st.plotly_chart(closure_grid(t.index, day, col, ev["zone_min"]), width="stretch")
    st.caption(f"Closure score by zone and day, 0 to 100, weighted by headcount. The governor treats a day as "
               f"unusual at {ev['zone_min']:.0f} in any zone or {ev['headline_min']:.0f} PJM-wide. "
               "Weekends have no school closures to score. Outlined: the day on the desk.")
    ob = t.observations
    if ob.empty:
        return
    ob = ob[ob["day"] == day]
    zones = [z for z in ZONES if z in set(ob["zone"])]
    if not zones:
        st.caption(f"No closure announcements recorded for {day.strftime('%b %-d')}.")
        return
    top = ev.get("top_zone") if ev.get("top_zone") in zones else zones[0]
    zone = st.selectbox(f"Announcements on {day.strftime('%b %-d')} for zone", zones, index=zones.index(top),
                        key=f"grid-zone-{day}")
    ob = ob[ob["zone"] == zone]
    from events.verify import with_badges  # You.com check, read from events/verifications.json

    ob = with_badges(ob).copy()
    deadline = cutoff_da(day)
    ts = [pd.Timestamp(x) for x in ob["announced_at"]]
    ob["deadline"] = ["✅ before 11 AM the day before" if x.tzinfo and x <= deadline else "⏰ after the deadline"
                      for x in ts]
    ob["announced_at"] = [x.tz_convert(ET).strftime("%b %-d, %-I:%M %p ET") if x.tzinfo else str(x) for x in ts]
    st.dataframe(ob[["institution", "status", "announced_at", "deadline", "source_type", "url", "check"]],
                 hide_index=True, width="stretch", height=220,
                 column_config={"institution": "Institution", "status": "Status", "announced_at": "Announced",
                                "deadline": "Known in time to trade?", "source_type": "Source type",
                                "url": st.column_config.LinkColumn("Source", display_text="Open source"),
                                "check": "You.com check (after the fact)"})

VIEWS = ["Decisions", "Record", "Closures"]


def _desk(t: data.Tables, human: pd.DataFrame, days: list) -> None:
    default = date(2026, 1, 27) if date(2026, 1, 27) in days else days[0]
    if st.session_state.get("day") not in days:
        st.session_state["day"] = default
    st.session_state.setdefault("reveal", False)  # U4: actual load hidden until "Reveal outcome"
    if st.session_state.get("view") not in VIEWS:
        st.session_state["view"] = VIEWS[0]
    day = st.session_state["day"]
    i = days.index(day)

    story = [s for s in STORY if s[0] in days]
    cols = st.columns([3] * len(story) + [1, 2, 2]) if story else st.columns([8, 2, 2])
    for n, (c, (d, label, reveal, view)) in enumerate(zip(cols, story), 1):
        c.button(f"{STORY.index((d, label, reveal, view)) + 1} · {label}", key=f"story-{d}", on_click=_jump,
                 args=(d, reveal, view), width="stretch", type="primary" if d == day else "secondary")
    cols[-2].button("◀ Previous day", key="day-prev", on_click=_jump, args=(days[max(i - 1, 0)], False),
                    width="stretch", disabled=i == 0)
    cols[-1].button("Next day ▶", key="day-next", on_click=_jump, args=(days[min(i + 1, len(days) - 1)], False),
                    width="stretch", disabled=i == len(days) - 1)

    log = data.decision_log(t, day, human)
    extra = data.human_pnl(t, human)
    reveal = bool(st.session_state["reveal"])
    headline(t, day, days, log, reveal)
    story_cards(t, day, log, extra, reveal)

    left, right = st.columns(2)
    with left.container(border=True):
        a, b = st.columns([3, 2])
        a.markdown("**POWER DEMAND ON THIS DAY**")
        b.toggle("Reveal outcome", key="reveal")
        st.plotly_chart(day_forecast_chart(t, day, reveal, human), width="stretch")
        st.markdown("Triangles: hours the agent asked to trade. Filled = traded, hollow = not traded.")
    with right.container(border=True):
        st.markdown("**WHAT THE GOVERNOR DID, AND WHY** &nbsp; Sell = sell today, buy back tomorrow. Sizes in MW.")
        view = st.radio("Evidence", VIEWS, key="view", horizontal=True, label_visibility="collapsed")
        if view == "Record":
            evidence_record(t, day)
        elif view == "Closures":
            evidence_closures(t, day)
        else:
            evidence_decisions(t, day, log, human)

    with st.container(border=True):
        a, b = st.columns([1, 2])
        a.markdown("**AUTHORITY OVER THE SEVEN WEEKS**")
        b.markdown("<div style='text-align:right;font-size:18px'>Solid = limit in force · dotted = earned from the "
                   "record · grey = days still to come · triangles = changes (hover for the reason) · "
                   "numbers = demo stops</div>", unsafe_allow_html=True)
        st.plotly_chart(authority_chart(t.replay["tiers"], data.applied_limits(t), day), width="stretch",
                        key="desk-authority")
        st.select_slider("Any day", options=days, key="day", format_func=lambda d: d.strftime("%a %b %d"))

    st.markdown("Below: closures by zone · simulated profit by day · weather · why the grid operator's forecast missed")
    ev = data.event_view(t, day)
    with st.expander(f"School and office closures by zone on {day.strftime('%b %-d')}: highest {ev['top']:.0f} of 100"
                     + (f" in {ev['top_zone']}, unusual day" if ev["regime"] else ", normal day"),
                     expanded=bool(ev["regime"])):
        st.plotly_chart(closure_chart(t.index, day, ev["zone_min"]), width="stretch", key="desk-closures-day")
        st.markdown("Each announcement with its source link is in the **Closures** view of the panel above.")
    with st.expander("Simulated profit by day (illustrative)"):
        st.plotly_chart(pnl_chart(t.replay["pnl"], extra, day), width="stretch")
        trade_summary(t, human, day, last=day == days[-1])
        st.caption("Simulated from historical prices. Includes trades a human approved here.")
    w = _weather()
    tr = t.replay["tiers"].set_index("day")
    if len(w) and len(tr):
        with st.expander("Weather over the seven weeks"):
            st.markdown("**Weather over the same days** (observed, average of seven PJM cities; context only, "
                        "not what the agent saw)")
            st.plotly_chart(weather_chart(w, tr.index.min(), tr.index.max(), day), width="stretch",
                            key="desk-weather")
    if reveal:
        miss_explanation(day)
    pretrade_context(day)
    youcom_panel()


def pretrade_context(day: date) -> None:
    """Grid announcements dated before the day-ahead deadline (events/pretrade.py). People only."""
    from events.pretrade import load

    rows = [r for r in load()["signals"] if r["day"] == day.isoformat()]
    if not rows:
        return
    with st.expander(f"Known before the trade: {len(rows)} grid announcements dated before 11:00 ET "
                     f"{(day - timedelta(days=1)).strftime('%b %-d')} (You.com, pre-trade)"):
        df = pd.DataFrame([{"Announced (page date)": r["announced_at"][:16].replace("T", " "), "Event": r["event"],
                            "Source": r["source"], "Title": r["title"], "Link": r["url"]} for r in rows])
        st.dataframe(df, hide_index=True, width="stretch",
                     column_config={"Link": st.column_config.LinkColumn("Link", display_text="open")})
        st.caption("Context for people only: the agent and the governor do not read it. Kept only if the page date "
                   "You.com reports is before the deadline and the title names no later day; pages can be edited "
                   "after the fact, so this shows what was dated before the deadline, not proof of what was known.")


def youcom_panel() -> None:
    """Powered by You.com: what the sponsor's API did, counted from committed files (no key, no network)."""
    from events.youcom_usage import usage

    u = usage()
    if not u["n_calls"]:
        return
    with st.expander(f"Powered by You.com: {u['n_calls']} calls, {u['sources']} cited sources"):
        v = u["verdicts"]
        c = st.columns(4)
        c[0].metric("Closures checked", u["checks"],
                    f"{v.get('verified', 0)} verified · {v.get('corroborated', 0)} corroborated · "
                    f"{v.get('unconfirmed', 0)} unconfirmed", delta_color="off")
        c[1].metric("Forecast misses explained", u["misses"], "You.com Research", delta_color="off")
        c[2].metric("API calls", u["n_calls"],
                    f"{u['calls'].get('search', 0)} Search · {u['calls'].get('research', 0)} Research (standard)",
                    delta_color="off")
        c[3].metric("Estimated spend", f"${u['spend_usd']:.2f}", "at list price", delta_color="off")
        st.markdown("- **Search** checks each school and office closure against date-limited results, official "
                    "domains first; fixed text rules give the verdict, not a language model. Badges are in the "
                    "Closures view.\n"
                    "- **Research** explains, with cited sources, why the grid operator's forecast missed on storm "
                    "days (under the forecast chart).\n"
                    f"- **Pre-trade:** {u['pretrade']} grid announcements (cold weather alerts, demand response, "
                    "DOE 202(c) orders) dated before each day's 11:00 ET deadline, in the panel above.")
        st.caption("Checks and explanations are after the fact. Pre-trade items are dated before the deadline but are "
                   "context for people: the agent and the governor never read any of it.")


main()
