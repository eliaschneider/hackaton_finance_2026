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


def authority_chart(tiers: pd.DataFrame, applied: pd.Series, day: date) -> go.Figure:
    t = tiers[tiers["day"] <= day]
    f = go.Figure(go.Scatter(x=t["day"], y=t["limit_mw"], line=dict(color=OURS, width=2, shape="hv"),
                             mode="lines+markers", marker=dict(size=8), name="Earned limit",
                             customdata=t["tier_in_force"].map(data.TIER_NAMES),
                             hovertemplate="%{x}: %{customdata}, %{y:.0f} MW<extra></extra>"))
    a = applied[[d <= day for d in applied.index]]
    f.add_trace(go.Scatter(x=list(a.index), y=a.values, mode="markers", name="Limit used after step-downs",
                           marker=dict(color=PJM, size=10, symbol="diamond", line=dict(color="white", width=2)),
                           hovertemplate="%{x}: %{y:.0f} MW used<extra></extra>"))
    f.update_layout(**(LAYOUT | dict(height=240, hovermode="closest")), yaxis_title="Trading limit (MW)")
    return _grid(f)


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


def _approvals_allowed() -> tuple[bool, str]:
    """(buttons enabled, note). READ_ONLY=1 hides them; APPROVE_PASSWORD gates them."""
    if os.environ.get("READ_ONLY", "") not in ("", "0"):
        return False, "Read-only copy: approvals are made on the presenter's screen."
    secret = os.environ.get("APPROVE_PASSWORD", "")
    if not secret:
        return True, "Approvals open to anyone with this page (set APPROVE_PASSWORD before sharing)."
    typed = st.text_input("Approver password", type="password", key="approver-pw")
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


def approval_card(t: data.Tables, day: date, human: pd.DataFrame) -> None:
    st.subheader("Waiting for a human")
    answered = set(human["order_id"]) if not human.empty else set()
    live = [(i["order"], i["decision"]) for i in fallback.list_pending()
            if data._as_day(i["order"]["day"]) == day]
    todo = [(o, d) for o, d in data.escalations(t, day) if o["id"] not in answered]
    todo += [(o, d) for o, d in live if o["id"] not in {x[0]["id"] for x in todo}]
    if not todo:
        st.caption("Nothing waiting for this day.")
        return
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
            if a.button("Approve", key=f"ok-{o['id']}", type="primary", disabled=not allowed):
                approval.answer_now(order, dec, approve=True)
                st.rerun()
            if b.button("Reject", key=f"no-{o['id']}", disabled=not allowed):
                approval.answer_now(order, dec, approve=False)
                st.rerun()


def main() -> None:
    st.set_page_config(page_title="Earned Authority Desk", layout="wide")
    st.title("Earned Authority Desk")
    st.caption("An AI trading agent that earns its limits through its track record. "
               "Replay of Winter Storm Fern, January 2026. All trades are simulated; nothing is sent to PJM.")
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
    default = date(2026, 1, 27) if date(2026, 1, 27) in days else days[0]
    day = st.select_slider("Day", options=days, value=default, format_func=lambda d: d.strftime("%a %b %d"))
    log = data.decision_log(t, day, human)
    extra = data.human_pnl(t, human)
    status_strip(t, day, log, extra)

    left, right = st.columns([2, 1])
    with left:
        st.subheader("Power use: our forecast vs the grid operator's")
        reveal = st.toggle("Show what actually happened", value=True)
        st.plotly_chart(forecast_chart(t.replay["forecasts"], day, reveal), width="stretch")
        if reveal:
            miss_explanation(day)
    with right:
        st.subheader("Earned authority")
        st.plotly_chart(authority_chart(t.replay["tiers"], data.applied_limits(t), day), width="stretch")
        tr = t.replay["tiers"].set_index("day")
        if day in tr.index:
            r = tr.loc[day]
            s = st.columns(3)
            s[0].metric("Range hit rate", f"{r['coverage_80']:.0%}", help="Share of hours inside our 80% range")
            s[1].metric("Better than PJM", f"{r['skill_vs_pjm']:+.0%}", help="Error cut vs the grid operator's forecast")
            s[2].metric("Right direction", f"{r['sign_rate']:.0%}")
            st.caption(f"Today: {r['reason']}")

    left, right = st.columns([2, 1])
    with left:
        st.subheader("Decision log")
        if log.empty:
            st.caption("No trades proposed for this day: our forecast and the grid operator's were close.")
        else:
            st.dataframe(log.drop(columns="order_id"), hide_index=True, width="stretch",
                         column_config={"Simulated P&L ($)": st.column_config.NumberColumn(format="$%.0f")})
    with right:
        approval_card(t, day, human)

    left, right = st.columns([1, 1])
    with left:
        st.subheader("School and office closures by zone")
        st.plotly_chart(closure_chart(t.index, day, data.event_view(t, day)["zone_min"]), width="stretch")
        ob = t.observations
        if not ob.empty:
            ob = ob[ob["day"] == day]
            if len(ob):
                from events.verify import with_badges  # You.com check, read from events/verifications.json

                ob = with_badges(ob)
                st.dataframe(ob[["zone", "institution", "status", "announced_at", "url", "check", "check_url",
                                 "check_excerpt"]], hide_index=True, width="stretch",
                             column_config={"url": st.column_config.LinkColumn("Source"),
                                            "check": "You.com check (after the fact)",
                                            "check_url": st.column_config.LinkColumn("Check source"),
                                            "check_excerpt": "Quoted"})
    with right:
        st.subheader("Simulated P&L (illustrative)")
        st.plotly_chart(pnl_chart(t.replay["pnl"], extra, day), width="stretch")
        st.caption("Simulated from historical prices. Includes trades a human approved here.")


main()
