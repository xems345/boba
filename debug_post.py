"""Debug helper: runs the same steps as the monitor on the newest saved screenshot.
Usage: python debug_post.py ACES      (ACES = the caption you wrote under the screenshot)"""
import sys, time, json
from pathlib import Path
from datetime import datetime, timezone

caption = sys.argv[1] if len(sys.argv) > 1 else ""
imgs = sorted((Path(__file__).parent / "data" / "images").glob("*.jpg"), key=lambda p: p.stat().st_mtime)
if not imgs:
    raise SystemExit("No images in data\\images")
path = imgs[-1]
print("Image:", path.name)

import ocr, tipparse
t0 = time.time()
text, note = ocr.ocr_image(str(path))
print(f"\n--- OCR ({note}, {time.time()-t0:.1f}s) ---\n{text}")
full = (caption + "\n" + (text or "")).strip()
tips = tipparse.parse(full, datetime.now(timezone.utc), "Europe/Minsk", caption=caption or None)
print("\n--- PARSED TIPS ---")
print(json.dumps(tips, ensure_ascii=False, indent=1) if tips else "NO TIP FOUND")
if tips:
    import sports
    for t in tips:
        t0 = time.time()
        r = sports.lookup(t.get("sport"), t.get("home"), t.get("away"), t.get("event_time"), None, {})
        print(f"\n--- EVENT STATUS ({time.time()-t0:.1f}s) ---")
        print({k: r.get(k) for k in ("status", "source", "detail", "home", "away", "start")})

print("\n--- SOFASCORE BROWSER CHECK ---")
import sports
from datetime import timedelta
for d in (0, -1):
    day = datetime.now(timezone.utc) + timedelta(days=d)
    evs = sports.sofa_events("esports", day)
    print(day.strftime("%Y-%m-%d"), "esports events:", len(evs), [(e["home"], e["away"], e["status"]) for e in evs[:3]])
