"""Owner: Person A.

python -m replay.run --start 2026-01-23 --end 2026-01-30. Writes out/replay/{forecasts,orders,decisions,tiers,pnl,settlements}. Never calls approval.request_approval (TEAM-PLAN fix 2): ESCALATE orders are settled in advance as PENDING_HUMAN and the dashboard asks the human.
"""
