# B5: Approval

- **Owner:** Person B
- **Slot:** 2:30 to 3:00 ET
- **Consumes:** `Order`, `Decision` (ESCALATE)
- **Produces:** `ApprovalResult` and an approved Decision (`approver` = oasis:<name> or dashboard)
- **Files:** `approval/__init__.py`, `approval/oasis.py`, `approval/fallback.py`

## Done when
`request_approval(order, decision)` returns APPROVE or REJECT; REJECT on timeout (`policy.yaml` approval_timeout_s).

## Tests
Timeout returns REJECT; fallback path works with no Oasis key.

## Notes
Decide by 2:30 whether Oasis works; otherwise fallback with Oasis as record only.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md and contracts/schemas.py. Implement approval.request_approval(order, decision) -> ApprovalResult. Try Oasis (OASIS_API_KEY): post the order, governor reasons and index level to the risk officer, wait for a reply up to approval_timeout_s, REJECT on timeout. Fallback approval/fallback.py: write a pending request to out/approvals/ that the dashboard's approve/reject button resolves. Oasis and fallback must be interchangeable behind the same function. Show me the plan first.
```
