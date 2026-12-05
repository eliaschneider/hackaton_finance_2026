# Recording the narrated walkthrough video

One command re-records the three-minute video: it generates the narration with the macOS voice, drives the dashboard in headless Chrome (clicking the same buttons a presenter would), and joins the frames and audio.

## Before you start

- macOS with Google Chrome and `ffmpeg` (`brew install ffmpeg`).
- The dashboard running from the repo root: `streamlit run app/dashboard.py --server.headless true --server.port 8501`
- For the live approval through Oasis, `OASIS_API_KEY` and `OASIS_ROOM_ID` in `.env`. Without them the approval is decided on the dashboard and the video still records.

## Record

```
scripts/video/make.sh
```

It takes about five minutes and writes `scripts/video/walkthrough.mp4`. Optional arguments: voice and speaking rate, for example `scripts/video/make.sh Samantha 195`.

## Change what is said or clicked

- **Words:** edit `narration.py`. Each entry is one clip. Spell out numbers and abbreviations the way they should be spoken ("P J M", "one hundred forty seven").
- **Clicks and timing:** edit the sequence in `main()` of `record.py`. `click(c, "text")` finds a button, tab or toggle by its visible text, so if a label changes in the dashboard, change it here too. `say("clip")` plays a clip and waits for it; `cue("clip")` starts a clip while clicks continue.
- If the video is over three minutes, raise the rate (second argument) or shorten a clip.

## If it fails

- "not found: <text>" means a label on the dashboard changed. Fix the text in `record.py`.
- A blank or half-loaded first frame means the dashboard was not running or was slow to load; start it and run again.
