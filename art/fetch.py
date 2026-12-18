"""Download the model one file at a time over a single connection (parallel connections are slower on this link),
resuming whenever the transfer stalls. Files land in a plain folder that mflux loads with --model <folder>."""
import json, pathlib, subprocess, sys, urllib.request

REPO = "mflux-community/flux2-klein-4b-mflux-q4"
DEST = pathlib.Path.home() / ".cache/huggingface/mflux-local" / REPO.split("/")[1]

files = json.load(urllib.request.urlopen(f"https://huggingface.co/api/models/{REPO}?blobs=true"))["siblings"]
for f in sorted(files, key=lambda f: f.get("size") or 0):
    out, want = DEST / f["rfilename"], f.get("size") or 0
    out.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(60):
        if out.exists() and out.stat().st_size == want:
            break
        # -C - resumes; --speed-limit aborts a transfer that crawls under 50 kB/s for 30 s so the loop can resume it
        subprocess.run(["curl", "-sS", "-L", "-C", "-", "--speed-limit", "50000", "--speed-time", "30",
                        "-o", str(out), f"https://huggingface.co/{REPO}/resolve/main/{f['rfilename']}"])
    else:
        sys.exit(f"gave up on {f['rfilename']}")
    print(f"{want >> 20:5} MB  {f['rfilename']}", flush=True)
print("done:", DEST)
