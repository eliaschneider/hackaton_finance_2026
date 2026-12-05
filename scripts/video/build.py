import json, subprocess
from pathlib import Path
HERE = Path(__file__).parent
t = json.loads((HERE / "timeline.json").read_text())
st, total = t["stamps"], t["total"]
lines = []
for i, s in enumerate(st):
    nxt = st[i + 1] if i + 1 < len(st) else total
    lines += [f"file 'frames/f{i:05d}.jpg'", f"duration {max(nxt - s, 0.01):.3f}"]
lines.append(f"file 'frames/f{len(st) - 1:05d}.jpg'")
(HERE / "frames.txt").write_text("\n".join(lines))
cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "frames.txt"]
filt = []
for k, (name, at) in enumerate(t["cues"], 1):
    cmd += ["-i", f"{name}.aiff"]
    filt.append(f"[{k}:a]adelay={int(max(at, 0) * 1000)}:all=1[a{k}]")
mix = "".join(f"[a{k}]" for k in range(1, len(t["cues"]) + 1))
filt.append(f"{mix}amix=inputs={len(t['cues'])}:normalize=0[aout]")
cmd += ["-filter_complex", ";".join(filt), "-map", "0:v", "-map", "[aout]", "-vf", "fps=25,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "128k", "-t", f"{total:.2f}", "walkthrough.mp4"]
subprocess.run(cmd, check=True, cwd=HERE)
print("built", round(total, 1))
