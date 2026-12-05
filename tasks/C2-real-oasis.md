# C2: Real Oasis approval

- **Owner:** Elia, in Coder (plus a second person or phone as the risk officer)
- **Slot:** now until **2:30 PM ET** (decision time), freeze 3:30 PM
- **Consumes:** an escalated `Order` and `Decision`
- **Produces:** one human `Decision` in `out/approvals/decisions.jsonl` with `approver` starting `oasis:`
- **Files:** none to edit unless the probe shows a field mismatch; `approval/oasis.py` (`HUMAN_SENDER_TYPES`, `_sender`, `_reply_verdict`)

## Steps in Coder

1. In Oasis: create (or pick) a room for the risk officer, then Settings → API → create a workspace API key. Copy the room id from the room's URL or settings.
2. In `.env`:
   ```
   APPROVAL_BACKEND=oasis
   OASIS_API_KEY=...
   OASIS_ROOM_ID=...
   ```
3. Probe (posts the fixture escalation to the room, waits 60 s):
   ```bash
   git pull && . .venv/bin/activate
   python -m approval.oasis --probe
   ```
   In Oasis, reply **in the thread** with `APPROVE`, or post exactly `APPROVE <order_id>` in the room (the id is printed in the message). Expect `result: APPROVE`.
4. If the probe prints `result: REJECT` although you replied: the reply was not recognised. Run once more and reply with the exact room command `APPROVE <order_id>`. If that also fails, print what the API returns:
   ```bash
   python -c "from dotenv import load_dotenv; load_dotenv(); from approval.oasis import OasisClient as C; import json; print(json.dumps(C.from_env().list_messages()[:3],indent=1,default=str))"
   ```
   and check the sender type field against `HUMAN_SENDER_TYPES`.
5. Live path in the app: `./run_app.sh`, go to January 25 (or any day with "Waiting for a human"). With `APPROVAL_BACKEND=oasis` the card posts the escalation to the room; reply APPROVE in Oasis and the card updates. The dashboard button stays available and answers the same request.
6. Check the record: `tail -1 out/approvals/decisions.jsonl` shows `"approver": "oasis:<name>"` and `HUMAN_APPROVED`.

## Capture on video (about 25 s)

- Dashboard: the escalation card on January 25 ("Waiting for a human").
- Oasis: the message arriving in the room, the risk officer replying APPROVE.
- Dashboard: the card switching to approved, with the simulated P&L added.
- Line to say: "The agent cannot approve itself. A person in Oasis decides; no answer means no trade."

## If it fails

- **2:30 PM ET without a working probe: stop.** Set `APPROVAL_BACKEND=dashboard`, use the dashboard button live on video, and keep README saying Oasis is "client built, dashboard button is the working path".
- Never leave `APPROVAL_BACKEND=oasis` set for the recording unless the probe passed in the last 30 minutes: a timeout rejects the order on camera.
