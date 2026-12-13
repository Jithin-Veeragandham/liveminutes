# Built storyboards: action items (F2)

Screenshots of the action-item storyboards as built. The original storyboards are in [docs/course/LiveMinutes_Storyboards.pdf](../../course/LiveMinutes_Storyboards.pdf).

- **Storyboard A:** a task said clearly (“can you deliver the landing page by this Friday?” / “I’ll have the menu page ready by Friday”) becomes an action item with owner, due date and the line it came from.
- **Storyboard B:** a joke (“make ChatGPT from scratch by this Friday” / “sounds good, why not”) is taken as a real task. A person fixes it in one step, and the fix is logged.

## From the final demo video (Dec 8, 2026, the deployed app)

Frames from `LiveMinutes_Final_Demo.mp4` (1920×1080), cropped to the app with `crop=1670:925:0:155`, so the URL bar, browser profile and camera tiles don’t show:

```
ffmpeg -ss <seconds> -i LiveMinutes_Final_Demo.mp4 -frames:v 1 -vf "crop=1670:925:0:155" <name>.png
```

| File | Video time | What it shows |
|---|---|---|
| [storyboard_A_item_2m13s.png](storyboard_A_item_2m13s.png) | 2:13 | Storyboard A: “Deliver the landing page · Aatmaj Amol Salunke · Fri, Dec 11 · Pending · 01:39”, and the summary point marked Decision |
| [storyboard_B_item_2m40s.png](storyboard_B_item_2m40s.png) | 2:40 | Storyboard B: the joke as an item, “Make chat gpt from scratch · Fri, Dec 11 · Pending · 02:33”, and as a Decision in the summary. The organizer had paused recording (yellow banner) |
| [storyboard_B_edit_form_2m46s.png](storyboard_B_edit_form_2m46s.png) | 2:46 | The edit form open on that item: text, owner, due date, status |

The video has no frame after a saved edit, so the fix was shown again in a replay (below).

## Replay: the fix (Dec 12, 2026, local)

The two storyboard exchanges (7 lines, written from the demo) played through the real live-notes code with real Gemini calls (`gemini-3.5-flash-lite`, 3 calls, 4,006 tokens in and 546 out, about $0.003):

```
cd 1_ingestion
LIVE_NOTES_GEMINI_KEY=paid ../.venv/bin/python tests/replay_transcript.py <transcript.txt>
```

Then the page `http://localhost:8777/live/bot_replayDemo` was driven with Playwright (Chromium, 1670×925, dark theme): wait for the final notes update, delete the ChatGPT item from its “Item actions” menu, open the Edit log tab. The Ask panel shows sample data because the knowledge base did not start in this local run; it plays no part here.

| File | What it shows |
|---|---|
| [replay_B_before_delete.png](replay_B_before_delete.png) | Gemini again turned both exchanges into action items: “Deliver the menu landing page” and the joke, “Make ChatGPT from scratch” (both Aatmaj, Fri, Dec 18, Pending) |
| [replay_B_after_delete.png](replay_B_after_delete.png) | After the delete: only the real task is left, and the toast offers Undo |
| [replay_B_edit_log.png](replay_B_edit_log.png) | The Edit log: “Organizer deleted an action item · just now · v2” |

Gemini’s output differs from the video (the item text is “menu landing page”, and the due date is the next Friday from the replay date), as expected from a new run.
