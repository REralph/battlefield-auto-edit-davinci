# BF5 Edit Tool: user guide

The detailed guide. For an overview, see the [README](../README.md).

## Quick start

1. **Open it** -- double-click **`run.bat`** (or a Desktop shortcut to it); it runs
   `.venv\Scripts\pythonw.exe main.py` with no console window.
2. **Set up the skull once** -- the quick way is **SKULL SETUP**, the drop-down at the top of BOOKMARKING (click it to
   open): **1 SKULL IMAGES** add a picture of the skull for every colour and look it can have; **2 WHERE IT APPEARS**
   upload a screenshot and drag a box around where the skulls show up; **3 HOW LONG IT STAYS** (optional) upload clips
   with a skull in them. It is remembered
   for every future video. (The detailed way -- test clips, AUTO-DETECT, the timing pin -- is the **CALIBRATION** page:
   the small **gear** at the top of BOOKMARKING; **BACK** returns.)
3. **Every recording** -- **UPLOAD**: drag the video onto the big box (the app jumps to BOOKMARKING by itself).
   **BOOKMARKING**: **START BOOKMARKING**, then with Resolve open on a timeline, **SEND N MARKERS TO RESOLVE**.
4. **Optional -- cut the dead air** (**DELETE DEAD AIR**) -- **FIND DEAD AIR** or **CUT THE SCENE**, glance at the
   joins, **ACCEPT THESE CUTS**, then **CREATE CUT TIMELINE IN RESOLVE** and/or **RENDER VIDEO FILE**.
5. **Optional -- make Shorts** (**EDIT YOUTUBE SHORT**) -- **CREATE BOOKMARKS**, then **SAVE ALL CLIPS**.
6. **Optional -- put yourself on the long video** (**CAMERA**) -- with the gameplay timeline open in Resolve,
   **ADD CAMERA TO LONG VIDEO**.

## The app at a glance

Six tabs along the top, each an icon over its name, in the order you use them (the look follows the ME app: a black
page, thin white neon lines between sections, glass buttons, the tab you are on glowing). There is also a **CALIBRATION** page that is not a tab -- you reach it with the gear on BOOKMARKING.

```
UPLOAD → BOOKMARKING → DELETE DEAD AIR → EDIT YOUTUBE SHORT → CAMERA → SETTINGS
                              (CALIBRATION: gear on BOOKMARKING, BACK to return)
```

| Where | What it does |
|---|---|
| **UPLOAD** | One big drop box: drag a recording onto it (or click to SELECT VIDEO). As soon as the video has loaded the app takes you to BOOKMARKING. (If you are already on another tab when it finishes loading, you are left where you are.) Underneath, **LOAD SAVED BOOKMARKS** brings back an earlier scan (see "Getting lost bookmarks back"). |
| **BOOKMARKING** | Top to bottom: **SKULL SETUP** (shut until clicked), then **1. START BOOKMARKING** (one row: the button, then a progress bar while it runs, then "Finished -- N kills found" with BOOKMARK AGAIN); **2. KILLS FOUND** (one row: the count, going up as it works, and REVIEW MARKERS, which opens PREVIEW); **3. SEND N MARKERS TO RESOLVE** (one row: the button, shaded until there is something to send, and what it will do); then **BOOKMARK SETTINGS** and **CALIBRATION** (MANAGE CALIBRATION: inspect what is saved, or reset it) -- below. At the top: a small **gear** (opens CALIBRATION) and a small **Resolve status button** -- it shows whether Resolve is connected, and clicking it reconnects. |
| **DELETE DEAD AIR** | Cut the blank gaps out between your kills: finds every long gap with no kill in it, builds a new, shorter timeline in Resolve (and can render it to a video file), joined in the middle of a turn where there is one. You accept the cuts before anything is built. |
| **EDIT YOUTUBE SHORT** | White start and end bookmarks round every kill, every clip saved as its own vertical video, or the open timeline turned into a Short (see "EDIT YOUTUBE SHORT" below). |
| **CAMERA** | Puts the video of you over your long video in Resolve, and finds the camera files for both (see "CAMERA" below). |
| **SETTINGS** | Developer Mode (and Save Settings) -- nothing else. Everything about bookmarking lives on the BOOKMARKING tab: the settings, the skull setup and the calibration. |
| **CALIBRATION** *(gear on BOOKMARKING)* | Teach the app what the skull looks like and where it appears -- done once, remembered permanently: skull images (any skull or colour you upload), 5-10 second test clips you can step through frame by frame, the search area, the **BOOKMARK TIMING** timeline (below), and the tests. |
| **PREVIEW** *(via REVIEW MARKERS)* | Step through the detected events with box overlays and zoom, add a marker by hand, delete one. |

The nav bar only ever reflects real state (the current tab is lit; BOOKMARKING stays lit while you are on PREVIEW or
CALIBRATION). The **REF CODES** switch at the top right of the window shows click-to-copy reference numbers (see
"Reference codes" below).

## SKULL SETUP: the quick way to teach it the skull

A drop-down at the top of BOOKMARKING, in three steps (the three tabs inside it). It stays shut until you click it;
its header says what is still needed ("2 skull images · needs a search box").
It writes to the same permanent calibration the CALIBRATION page uses, so the two always agree.

1. **SKULL IMAGES** -- **ADD SKULL IMAGES** (pick several at once): a picture for every colour and look the skull can
   take -- white, gold, zoomed in, damaged. The more variations you show it, the fewer kills are missed. The background
   is removed automatically and the real colour is kept. **REMOVE** takes one out.
2. **WHERE IT APPEARS** -- **UPLOAD SCREENSHOT** (a game screenshot with a skull on screen), then **drag a box** around
   where the skulls appear. The box is saved at once. The app also looks for your skull images inside the box and measures how
   big the skull really is on screen, then fits every skull image to that size -- that is what makes a big, zoomed-in
   picture usable. If it cannot find a skull in the box it says so (the box is still saved) and tells you which images
   are still too big to match.
3. **HOW LONG IT STAYS** (optional) -- **ADD SKULL VIDEOS**: short clips in which a skull shows. Each is watched and the
   time the skull stays on screen is listed with a small picture of it; **STOP** ends early, **REMOVE** forgets one.
   Only the times and pictures are kept, not the clips. Bookmarking uses the usual time to ignore a weak flash that is
   gone far sooner than a real skull.

**Where bookmarking looks:** your box, and also the area above it and a little to each side. The game pushes the whole
kill stack **up** when a score line appears under a kill ("ENEMY HIT +172"), and a second kill moves the skulls
sideways -- either way the skull leaves a snug box. A find **outside** your box has to be surer (80%) than one inside
it, so scenery there is not mistaken for a skull.

Notes: use a screenshot at the same resolution as your recordings (the panel tells you when they differ); the skull
images you add later are fitted to the size already learned; nothing here can be changed while bookmarking is running;
changing the setup never saves a bookmark time adjustment you are still trying out on the CALIBRATION page.

## BOOKMARK SETTINGS (bottom of BOOKMARKING)

Everything that decides how the kills are found and where the bookmarks land. Each setting has a **!** beside it: click
it and a plain-words explanation opens underneath (click again to close it) -- nothing pops up.

* **Place each bookmark ___ seconds before the kill** -- by default a bookmark lands at the moment the skull first
  appears. Type **2.5** (or press **2.5 s BEFORE** / **3.3 s BEFORE**) and every bookmark lands that much earlier, so in
  DaVinci Resolve you see how the kill built up. **AT THE KILL** is 0; a minus number places it after the kill. It is
  applied when you send to Resolve, saved with the calibration (so the CALIBRATION page shows the same number) and the
  note beside SEND TO RESOLVE always says what it will do.
* **Detection confidence** -- how sure the app must be that something is a skull. Higher = fewer wrong bookmarks but
  it can miss a blurry or half-hidden skull; lower = catches more but may bookmark things that are not kills.
* **Frame sampling** -- how many frames it looks at. Every 1 = every frame (slowest, most careful); every 10 = one in
  ten (much faster, usually fine).
* **Multiple skull detection** -- treat skulls that appear together (a double kill) as one kill with two skulls.
* **Marker name / Marker colour** -- what each bookmark is called and which colour flag it gets in Resolve.

Settings apply at once and are written a moment later (and when you close the window).

## Calibration is permanent, not per-video

Everything lives in `calibration/` beside the app and is reused automatically for every video:

```
calibration/
    calibration.json      detection region + the resolution it was drawn at, each reference's learned
                          scale and appearance, the bookmark time adjustment
    references/           one or more skull reference images (e.g. White and Gold) -- copied in, never moved
    test_footage/         1-3 short clips, each showing one skull appearance inside a drawn green box
```

1. **SKULL REFERENCE** -- upload a clean image of each skull variant (white, gold, ...). The background
   is removed automatically; the skull's **colour is kept** (the thumbnail shows the real colour and
   what the app read from the file, e.g. "Gold / Yellow · colour information available").
2. **TEST FOOTAGE** -- add the short clips. The green box is *training information only*: it tells the
   app where and when the skull really is. Real gameplay never needs one.
3. **SEARCH AREA** -- **AUTO-DETECT FROM TEST FOOTAGE** learns the search region, each reference's real
   on-screen size, and the colour of a coloured skull as it appears in *your* recordings.
   **FIND SKULL POSITION** and **SELECT SEARCH AREA** are manual fallbacks.
4. **CALIBRATION TEST** / **TEST GOLD SKULL** -- run the real detector against your clips and report what it
   finds, including the per-signal evidence in Developer Mode. These (and AUTO-DETECT) run on a
   background thread: the window stays responsive and the buttons are disabled until they finish.
5. **SAVE CALIBRATION** -- writes it to `calibration/`. Changes you make before saving are held in memory;
   a "not saved yet" note appears next to the bookmark adjustment until you save.

If a video's resolution differs from the one you calibrated on, the search region is scaled
proportionally (and you're warned if the aspect ratio differs a lot).

### Bookmark time adjustment

At the top of the CALIBRATION page (and, as "seconds BEFORE the kill", in BOOKMARK SETTINGS on the BOOKMARKING page --
the same number, shown with the opposite sign there): a signed number of seconds applied to **every** marker, **once**, when you send
to Resolve. **Negative = earlier, positive = later, 0 = the exact detected moment** (the default). **TEST**
shows what a value does to the currently previewed frame before you commit to a whole batch. It is saved
with the calibration, so you only find the right value once. (Limit: ±600 s; anything that isn't a real
number is rejected.)

### BOOKMARK TIMING (placing the bookmark on the timeline)

Instead of typing seconds you can place the bookmark by eye, in the **SEARCH AREA & BOOKMARK TIMING** section, under
the test-clip viewer:

1. Step the clip to the frame where the skull first shows and press **SKULL APPEARS HERE** (green **A** flag).
2. Optionally step to where it has gone and press **SKULL GONE HERE** (red **G** flag); the readout then tells you how
   long the skull is on screen.
3. Drag the blue pin to where the bookmark should land -- before the skull, on it, or after it. The readout says, for
   example, "Bookmark: 0.80 s before the skull appears (-0.80 s)".
4. **USE THIS TIMING** copies that offset into the bookmark time adjustment box (applied at once); **SAVE CALIBRATION**
   keeps it.

The dotted line is the viewer's current frame. Marking a new clip clears the marks.

*Not built yet:* several pins per kill, and saving the skull's start/end time as a search-area window.

## How detection works

One pass over the video. For each *sampled* frame (every Nth, see BOOKMARK SETTINGS on the BOOKMARKING tab):

```
crop to the calibrated region
  → grayscale multi-template matching against every reference        (shape; the original detector)
  → colour-aware matching for coloured references such as gold       (structure + colour + edge + luminance,
                                                                       size, aspect, position)
  → merge candidates, name each skull from its own colour evidence
  → require the neighbouring frames to hold up too                   (rejects single-frame flashes)
  → event state machine: an event starts when the skull is confirmed, ends once it has been gone for a
    short grace period
```

Each event keeps four distinct moments -- never confuse them:

* **start** -- when the skull first appeared. **This is the bookmark** sent to Resolve.
* **end** -- the last frame it was still seen.
* **confirmation** -- when enough evidence existed to confirm (always after the end).
* **best frame** -- the clearest frame, used only for preview thumbnails.

Colour is a supporting signal for coloured skulls, never an exact-RGB test, and the global confidence
threshold is never lowered to make something "work".

## Result files

Every completed run writes to `<video name>_BF5AutoMarker_Output/` beside the video:
`kill_timestamps.csv`, `kill_timestamps.txt`, `detections.json`, `analysis_log.txt`. The original video is
never modified. If those files can't be written (a full drive, a read-only folder) the app says so and
carries on -- the markers are still found and can be sent to Resolve.

### Getting lost bookmarks back

If the bookmarks are gone (the app was closed, or they were erased from the Resolve timeline), there is no need to
scan the video again:

1. **UPLOAD** -> **LOAD SAVED BOOKMARKS**.
2. Choose the folder ending in `_BF5AutoMarker_Output` beside your recording. (Dragging that folder, or a file from
   it, onto the drop box does the same.)
3. The app opens the recording and its kills on BOOKMARKING. Press **SEND N MARKERS TO RESOLVE**. Markers that are
   still on the timeline are not added twice.

* It reads `detections.json`, or `kill_timestamps.csv` if that one is missing. Nothing in the folder is changed.
* If the recording is no longer there, the kills still load and can be sent; preview and editing need the video.
* The files hold what the **scan** found. Markers you added or deleted by hand in PREVIEW afterwards are not in them.
* Where the skull was on screen is not saved, so PREVIEW shows loaded kills without boxes.
* **BOOKMARK AGAIN** scans afresh and replaces the saved files with the new result.

## Sending to Resolve

Click **SEND N MARKERS TO RESOLVE** -- it sends immediately (no pop-up). The adjustment currently in
effect is shown above the button. The result is **verified by re-reading the timeline**, never assumed:

* **✓ MARKERS CREATED** appears only when every marker is really there.
* Sending the same events again doesn't duplicate anything ("already on the timeline").
* Resolve allows one marker per frame: if two markers would land on the same frame, or one of *your own*
  markers is already there, the new marker moves forward to the next free frame (and you're told).
* Anything that couldn't be created shows **MARKER VERIFICATION FAILED** with **VIEW ERRORS** and **RETRY**.
* If Resolve isn't reachable you get the specific reason and **RETRY**.

Marker positions are timeline-relative frame offsets (0 = the timeline's first frame), per Resolve's own
scripting documentation.

### One-time Resolve setup (Windows)

1. `DaVinci Resolve → Preferences → System → General → External scripting using` → **Local**
   (the free edition has no scripting API).
2. Non-default install location:
   ```powershell
   $env:RESOLVE_SCRIPT_API = "D:\Path\To\DaVinci Resolve\Support\Developer\Scripting"
   $env:RESOLVE_SCRIPT_LIB = "D:\Path\To\DaVinci Resolve\fusionscript.dll"
   python main.py
   ```
3. Open Resolve with a project and a timeline before sending.

## Settings and saving

Every control applies immediately and is written to `config.json` shortly after you stop changing it
(and when you close the window); **Save Settings** writes straight away. `config.json` and
`calibration.json` are written atomically, so a full disk or a crash can't leave a half-written file; if a
write fails you get a clear message and the setting stays active for the session. A damaged or hand-edited
file never stops the app from starting (bad values fall back to defaults, numbers are clamped to the slider
ranges).

## DELETE DEAD AIR: cutting the dead air

Needs a loaded video whose kills have been found (press START BOOKMARKING on the BOOKMARKING tab first). Nothing is changed in place: your
recording and your Resolve timeline are never touched -- the result is a **new timeline** beside the old one.

**The quiet pieces** switch (in CREATE THE EDIT) decides what that new timeline is:

* **ONLY CUT** (the default) -- your whole recording, split at every cut like pressing **Ctrl+B** there, with the quiet
  pieces coloured **orange**. Nothing is removed: you delete the ones you want in Resolve (right-click > Ripple Delete
  closes the gap). Resolve's scripting cannot press Ctrl+B on your own timeline, which is why it builds a new one.
* **CUT AND DELETE** -- the quiet pieces are left out for you.

Each setting has a very simple explanation written beside it, worked out from the numbers as you type them.

```
kill ........ long quiet gap ........ kill
[kill][a little after] ✂   ✂ [a little before][kill]
```

1. **FIND DEAD AIR** looks at consecutive kills. Two kills whose bookmarks are *Cut when kills are further apart than*
   seconds apart **or less are never cut apart** (the whole stretch stays). Further apart, the middle is cut, except
   *Keep after each kill* seconds after the first kill (it "ends" when its skull leaves the kill feed) and *Keep before
   the next kill* seconds before the next one. Optionally the footage before the first kill and after the last one is
   trimmed too. (Defaults: 16 s, 3 s, 4 s, both ends trimmed. They're remembered.)
   **Wait for my reload before cutting** (on by default): after each kill the app reads the ammo counter at the bottom
   right. When rounds move from the reserve figure into the big one (13 | 155 → 31 | 137) that is a reload, and the cut
   may not start before it is done -- so the join, and the turn it looks for, come after it. The first reload within 20
   seconds of the kill counts; *Keep after each kill* is still the minimum, so lower it if you want cuts to follow the
   reload closely. Switching weapons or picking up ammo doesn't add up that way and is ignored. It needs the standard
   HUD on a 16:9 picture; vehicles have no reserve to move rounds from, and a reserve figure lost against a very bright
   background means that reload is simply not seen (the cut is then made as usual). Each cut row says when a reload was
   seen. Looking for reloads makes FIND DEAD AIR take roughly half as long again.
2. **The join is chosen, not guessed.** Cutting out the middle of a gap leaves two pieces that butt together. If the
   camera is swinging left at the end of the first piece and the second starts with a still view (or a turn to the
   right) the cut jumps. So the app reads the camera motion in the footage around each gap -- the picture's slide
   between every frame, taken from the middle of the screen so the HUD, minimap and your weapon don't count -- and
   lists the **turns** on each side. It looks for a turn before the cut and a turn the **same way** after it, at a
   similar speed, and cuts in the **middle** of both: the first half of the turn plays before the join and the second
   half after it. Fast turns and long turns are preferred over small flicks. Each end of a cut may slide up to 6
   seconds into the quiet stretch, and up to three times as far if no strong turn is that close, so a join can keep
   noticeably more footage than the minimum.
   * **Death screens.** The app reads the ammo counter to tell whether you are playing: gone for 2.5 seconds or more
     means you are down, dead or on the deploy screen. A join is never matched on that footage.
   * **If the next clip would open on a death or spawn screen,** it starts when you are back in instead. That is the
     one case where less than *Keep before the next kill* is kept. The row says how much was skipped.
   * **When there is no turn to use** (you died just after the kill, spawned just before the next one, or only turned
     opposite ways), the app picks the closest match in how the camera is moving and how the picture looks, and the row
     says so.
3. **Review it.** The list has a row for every two kills in a row: how far apart they are, and either how much is
   cut off between them or why nothing is. Each cut has a tick box: untick it to keep that footage, click it to see the last frame kept next to the
   first frame after the cut, and **PLAY THE JOIN** to watch the second before and after the cut. The words on the row
   say what kind of join it is: "turning left → turning left · cut mid-way through a fast turn: ..." is a join on a
   turn; "no turn to cut on nearby ... match 62%" is not, so watch that one and untick it if it jumps.
   When you are happy, press **ACCEPT THESE CUTS**. Nothing is built or rendered until you do, and changing a cut or
   searching again takes the acceptance back, so what gets built is always exactly what you reviewed.
4. Once accepted, **CREATE SPLIT TIMELINE IN RESOLVE** (ONLY CUT) builds `BF5 split - <video name>`, every piece of the
   recording in order with the quiet ones orange; **CREATE CUT TIMELINE IN RESOLVE** (CUT AND DELETE) builds
   `BF5 cut - <video name>` from the kept stretches only (picture and sound
   together). Both are made with `CreateEmptyTimeline` + `AppendToTimeline`; Resolve's `CreateTimelineFromClips` is
   not used, because given several pieces of one recording it places only the first. The new timeline is **re-read afterwards** and the result says how many clips and how long it
   really is. **SAVE CUT LIST** writes `cut_list.csv` and `cut_plan.json` (what was removed, the kept frame ranges)
   beside the other result files, so the edit can also be rebuilt by hand. Resolve needs a project open, nothing more:
   if the recording is not in the Media Pool (or on the timeline) yet, **it is added to the Media Pool for you** and the
   result says so. If Resolve will not take the file (an MKV on some set-ups), remux it to MP4 (OBS: *File > Remux
   Recordings*) and upload that. Should the new timeline run at a different frame rate from the recording (a project set
   up for another rate), the result warns you.
5. **RENDER VIDEO FILE** (CUT AND DELETE only -- a split timeline is just the whole recording) renders the cut to a video file through Resolve's own render queue, so picture and sound come
   out exactly as in the timeline. It builds the cut timeline first if it hasn't been built yet (or if you've changed
   the cuts since), reuses it if it's still right, and saves into the folder shown in *Save the video in* (by default
   the video's `..._BF5AutoMarker_Output` folder; BROWSE picks another). The file is **MP4 / H.264 at high quality**
   when your Resolve offers it, otherwise whatever format the project is already set to render; the result line says
   which. A progress bar follows the render and **CANCEL RENDER** stops it. A render never overwrites a file: if
   `<video name> - cut.mp4` exists the new one is `... - cut (2).mp4`. When Resolve says it has finished, the app checks
   the file is really there before reporting success, then offers **SHOW IN FOLDER**. Resolve does the encoding (this
   machine has no separate encoder), so it must stay open until the render ends; you can keep using it meanwhile. Your
   project's render format is put back afterwards, but its Deliver-page folder and file name now point at this render
   (Resolve doesn't let a script read them back).

### CUT THE SCENE: your way

A second button under FIND DEAD AIR. It fills the same review list, so accepting, creating and rendering work the same.

1. You get a kill.
2. It waits until you reload your gun.
3. On your next good spin, it cuts.
4. The boring part is gone.
5. It comes back **10** seconds before your next kill. Still shooting then? It comes back earlier, up to **15** seconds
   before. (Both numbers can be changed.)
6. It joins on your best spin, turning the same way.

The small print, also behind the eye button on the page:

* **Reload** is read from the ammo counter; the first one within 30 seconds of the kill counts. With none (you died, or
  did not need one) it still cuts, no sooner than *Keep after each kill*.
* **Next good spin** means the first one within 12 seconds that has a turn the same way waiting on the other side;
  failing that, simply the first one, joined to the closest match. The row says which it was. Spins made by the camera
  as you go down are ignored.
* **Shooting** means your own gun, seen from the ammo number going down. Changing weapon and throwing a grenade or
  gadget do not count. The sound is not used.
* **Dead or spawning** where the next clip would start: it starts when you are back in, even if that is later.
* It uses *Cut when kills are further apart than*, *Keep after each kill* and the two trim boxes. *Keep before the next
  kill* and the reload box are for FIND DEAD AIR only.
* Not every join can be spin to spin: you have to have turned the same way in both places.

The plan goes stale -- and the buttons switch off -- if the video or the kills change (a marker added or deleted in
PREVIEW, a new analysis); press FIND DEAD AIR again. A long recording takes a little while: each gap's footage has to be
read to measure the camera (four gaps are examined at once, and CANCEL stops it).

## EDIT YOUTUBE SHORT: vertical Shorts

Two ways to work. **From an uploaded recording:** needs the kills (BOOKMARKING, or LOAD SAVED BOOKMARKS on UPLOAD) and
the recording they came from uploaded. **From your Resolve project**, when you have already edited: nothing to upload.

**ALREADY EDITED? USE YOUR PROJECT.** Open the timeline you are editing in Resolve and press **USE THE PROJECT I HAVE
OPEN**. The card says which project and timeline it is connected to, the recordings on it and how long it is. The whole
tab then works from that edit (**USE THE UPLOADED VIDEO** goes back):

* **Kills** come from the bookmarks loaded in the window, or the ones saved beside the recording; with neither, only
  the parts of the recording that are on your timeline are searched (needs SKULL SETUP). Kills in footage you cut out
  are not there.
* **CREATE BOOKMARKS** finds the clips; **SEND TO RESOLVE** beside it puts their bookmarks on your own timeline. If you
  cut or move footage in between, it asks you to press CREATE again rather than put them in the wrong places.
* **SHOW EACH CLIP**, then **SHOW IN RESOLVE** beside a clip, jumps the playhead to its start. To change a clip, move its
  bookmark in Resolve. A clip of your own is two markers named `SHORT 20 START` and `SHORT 20 END`.
* **REMOVE BOOKMARKS** takes them off again (your other markers stay). CREATE starts over.
* **SAVE ALL CLIPS** saves what is between each pair *as the bookmarks are now*, from your edit. A horizontal timeline
  gets a vertical copy (`<timeline> - SHORT`, your own zooms kept and scaled, camera added) and the clips are rendered
  from that; your edit is not changed. An already vertical timeline is rendered as it looks. Files go in
  `Shorts\<timeline name>\` beside the recording.

Only the lowest video track with gameplay on it is read.

**1. BOOKMARKS.** **CREATE BOOKMARKS** reads the footage round each kill and works out a start and an end. Nothing goes
to Resolve yet: the page shows a short summary, the three colours with the time each clip starts, and **SEND TO
RESOLVE** appears beside CREATE BOOKMARKS. **SHOW EACH CLIP** opens a row per clip saying why it starts and ends where
it does. There are three kinds:

* **White -- NORMAL KILLS.** One kill. A kill with no other within *Join kills within* (16 s) gets one; so does
  each kill inside a pink or purple clip, where there is room between it and its neighbours.
* **Pink -- MULTI KILLS.** Kills each within 16 s of the one before, all inside 20 s from first to last.
* **Purple -- KILL STREAKS.** Kills that keep coming for longer than that, as one long clip, from your first shot to
  after your last reload, end to end.

Where each one starts and ends is chosen so that it loops, and the loop comes first:

* **Start** -- halfway through a turn (the screen blurs), about *Before your first shot* seconds (6) before you open
  fire, which it sees from your ammo counter going down (on foot, in a tank or in a plane). If you have only just come
  back from a death, it starts as soon as you are back in.
* **End** -- halfway through a turn the same way, about *After your reload* seconds (4) after you reload. The end is
  the first half of a turn and the start the second half of one, so when the clip plays round again the turn carries on
  without a jump. It looks near those moments first, then wider (up to 15 s earlier for the start and 16 s later for
  the end) until it has two turns the same way; a gentler turn that loops is used before a strong one that does not. It
  never runs on to a death screen.
* **Length** -- at least about *Clips at least* seconds (15). Where dying or the next kill stops the end going later,
  the start goes earlier; a kill's own clip may show its neighbour to be long enough. Coming back in or the ends of the
  footage can still leave a clip shorter.
* "Halfway" is where half of the picture's slide is done, to the frame. Where no two turns match, each end takes the best
  turn it has, or is placed by time alone, and the row says so.

**SEND TO RESOLVE** puts two bookmarks per clip on the timeline open in Resolve (it must have the recording on it),
`SHORT 1 START` and `SHORT 1 END`, in the colour of its kind: white is **Cream** (Resolve has no white marker), pink is
**Pink**, purple is **Purple**. Pressing again replaces them; your other markers are left alone. **MAKE IN RESOLVE**
beside a row builds just that clip as a vertical timeline. Allow roughly 15 to 20 seconds of reading per kill.

**2. SAVE THE CLIPS.** **SAVE ALL CLIPS** builds a `<video name> - SHORT NN` timeline for every clip, vertical
1080 x 1920 with your zoom (and camera if there is footage), and has Resolve render each into
`Shorts\<video name>\` beside the recording. The timelines stay in the project.

**3. SHORT LAYOUT.** The camera's corner and size and the gameplay zoom, with a small picture of the result. They apply to
everything above and to **MAKE SHORT WITH CAMERA**, which works on **the timeline open in Resolve** and makes a
copy, `<name> - SHORT with camera`: vertical, the gameplay filling the height and zoomed to **0.842**, your camera in a
corner (bottom left to start with). A 25% camera in a bottom corner is exactly the black strip under the gameplay. With
no camera footage a Short is still made (vertical, zoomed).

## CAMERA: the video of you over the long video

**ADD CAMERA TO LONG VIDEO** works on **the timeline open in Resolve** and makes a **copy**,
`<name> - LONG with camera`: the same shape, your camera in a corner (bottom right to start with), cut to match every
piece of gameplay. Your own timeline is never changed.

* The layout has a corner, a size (percent of the video's width, 25% to start with) and a small picture of the result.
  They are remembered.
* The bottom right covers the ammo count and the bottom left covers the minimap.
* Pressing the button while the copy is open replaces its camera rather than adding a second one.
* With no camera footage it says what is missing.
* A slowed or sped-up piece gets camera footage at normal speed; the app says how many there are.

### Recording the camera

The camera has to be its **own file**, recorded at the same time as the game (a camera already mixed into the game
recording could not be moved afterwards). In OBS:

1. Add the camera as a **Video Capture Device** source.
2. Install the free **Source Record** plugin and add its filter to that source, set to record whenever OBS records.
3. Have it save into a folder called **Camera** inside your recordings folder, with the same file name format as the
   main recording (`%CCYY-%MM-%DD %hh-%mm-%ss`).

The app matches the two by name (start times within 10 seconds), looking in `Camera` beside the recording, then one
folder up, then in the recording's own folder for a file with "cam" in its name. **CHOOSE FOLDER** or **CHOOSE ONE
FILE** override that. If your reactions show up after what happens in the game, raise **Camera lag**.

## Reference codes (REF CODES switch, top right)

For pointing at exactly what to change: flip **REF CODES** at the top right of the window and every page,
section, tab, button and value gets a small faint number -- `[07]`, `[23]`, … -- drawn *over* the UI.

* **Click a code to copy it.** Only the short number is copied, followed by a space -- `23 ` -- so you can paste it
  straight into a message and carry on typing ("23 needs a bigger button"). Hover a code to see what it points at
  (page, section, button or value as it is right then).
* **It never moves anything.** The codes are placed on top of the layout, not packed into it, so switching them on
  or off leaves every widget exactly where it was (a test measures this on every page).
* **Shaded, not loud.** Each code is a muted shade of whatever it sits on -- soft grey on the dark panels, a darker
  orange on the orange buttons -- and brightens slightly when you hover it.
* **It turns itself off after two hours.** The time left shows beside the switch (`1h 59m` … `<1m`). Switching it
  off and on again restarts the two hours. It is deliberately never saved, so the app always starts with it off.

**Numbers never change.** The first time an element's code is drawn it takes the next free number, and the pair is
remembered in `reference_codes.json` beside `config.json` (keys look like `button:SELECT_VIDEO`). Rebuilding a
panel, or adding new elements later, never renumbers anything, and a retired number is never reused -- so a code you
paste back always means the same element. To see what a number is, open that file and find it; the part after the
colon is the identifier to search for in the code.

## Messages, errors and the log

**No pop-ups.** Nothing in the app opens a window to tell you something -- there is no welcome screen, and errors,
warnings and notes all appear in a banner just under the top bar, in the window you are already looking at. Errors
stay until you press its ✕; warnings and notes fade after a while. Click the message to copy its full text. (The
windows you open on purpose -- file pickers, ADD MARKER, MANAGE CALIBRATION -- are still windows. Destructive
buttons such as RESET CALIBRATION ask for a second click on the button itself instead of a confirmation window.)

**The log.** Everything that goes wrong is written to `app_log.txt` beside the app, on your computer only (it is
git-ignored). It records three things:

* **Errors** -- anything that fails, anywhere (a button, a background task, an unexpected crash), with the technical
  details.
* **Freezes** -- if the window stops responding for 3 seconds or more, the app records what it was busy doing at that
  moment and later how long it was gone (`FREEZE: the window has not responded...` / `UI responsive again after
  8.5 s`). Waiting on a file picker is not counted. (The check that keeps the Resolve status button up to date runs in
  a separate helper process: asked from inside the app, a busy Resolve could hold the whole window until it answered.)
* **How the app is used** -- one short line each time a video is loaded, an analysis runs or is cancelled, markers are
  sent, calibration is opened or saved, an edit is planned, accepted, built or rendered, a setting changes, or a page
  is opened. Nothing is sent anywhere.

To read it as a summary rather than line by line:

```bash
.venv\Scripts\python.exe -m core.log_report
```

It lists the sessions (and any that did not end cleanly), the errors grouped with counts, the freezes and what they
were stuck in, what you use and how often, and a short "worth a look" list. If you ask an assistant to improve the
app, give it this summary: it shows what to fix and where the app could work better for the way you use it.

## Developer Mode (SETTINGS → Developer Mode)

Off by default, purely additive, and separate from the reference codes: the reference profile of each calibration image
and the per-signal scores in the calibration tests, and on the BOOKMARKING page the granular connection diagnostics,
**TEST BOOKMARK** and **RESOLVE DEBUG**. (The strip of live-value chips that used to sit under the page was removed.)

## Project structure

```
BF5_Auto_Marker/
├── main.py                        entry point (drag-and-drop root window, crash reporting)
├── core/
│   ├── session.py                 AppSession -- the one shared state object (video, calibration, events)
│   ├── calibration_store.py       calibration/ persistence, validation, migrations from older layouts
│   ├── skull_setup.py             SKULL SETUP logic: add skull images, learn the box + the skull's size from a screenshot
│   ├── skull_videos.py            SKULL SETUP step 3: time how long the skull stays on screen in uploaded clips
│   ├── project_kills.py           the kills on an edited timeline (saved bookmarks, or a search of its footage)
│   ├── app_log.py                 the app log: errors, freezes (watchdog), usage events; size-capped app_log.txt
│   └── log_report.py              summarises app_log.txt (python -m core.log_report)
├── video/
│   ├── video_probe.py             metadata, frame extraction
│   ├── video_scanner.py           the scan loop: region crop, detection, neighbour check, event grouping
│   ├── dead_air.py                EDIT: which gaps to cut, the kept footage, cut-list files
│   ├── reload_finder.py           EDIT: reading the ammo counter to see when a reload finishes
│   ├── seam_finder.py             EDIT: finding the turns and choosing the join
│   ├── short_finder.py            SHORT: reads the ammo counter and the turns (with their middles) round each kill
│   └── timeline_capture.py        SHORT: an edited timeline read as if it were one video
├── detectors/
│   ├── skull_detector.py          grayscale multi-template matcher (the original detector)
│   ├── reference_profile.py       a reference as colour + mask + grayscale/edge/contrast/binary/inverted views
│   ├── colour_matcher.py          colour-aware matching for coloured references (gold), footage learning
│   ├── combined_detector.py       both matchers in one per-frame call; names each skull by its colour
│   └── green_box.py               finds the green training box in calibration test footage
├── resolve/
│   ├── resolve_controller.py      connection diagnostics, marker placement + verification, cuts, rendering
│   ├── status_probe.py            the background "is Resolve there?" check, in its own process
│   ├── short_export.py            the bookmarks (white, pink, purple), and saving every Short as a video
│   ├── project_link.py            SHORT from your project: read the open timeline, its bookmarks, save the clips
│   └── camera_overlay.py          the camera over the gameplay, and building the Shorts
├── data/
│   ├── config.py                  AppConfig -- validated settings, atomic save
│   ├── safe_io.py                 atomic JSON writes, tolerant reads, number sanitising
│   ├── detection.py               Event / SkullSighting, timestamp parsing + formatting
│   ├── colour_label.py            names a skull's colour ("White", "Gold") for labels
│   ├── export.py                  CSV / TXT / JSON writers, the analysis log
│   ├── saved_bookmarks.py         reads those files back (LOAD SAVED BOOKMARKS)
│   ├── camera.py                  finds the camera file, works out where it goes on screen
│   ├── shorts.py                  the three kinds of Short, and where each starts and ends
│   └── highlights.py              plain "N seconds either side of each kill" ranges (unused; EDIT supersedes it)
├── ui/
│   ├── main_window.py             shell: nav, page switching, worker→UI queue, analysis/send controllers
│   ├── window_perf.py             cheap resizing and monitor changes (see below)
│   ├── me_look.py                 the look shared with the ME app: colours, neon lines, icon tabs
│   ├── app_icon.py                the window/taskbar icon (and the Windows taskbar identity)
│   ├── skull_setup_panel.py       the SKULL SETUP drop-down on BOOKMARKING
│   ├── bookmark_settings.py       BOOKMARK SETTINGS (with the "!" help, help_mark.py) on BOOKMARKING
│   ├── manage_calibration_dialog.py  the CALIBRATION card on BOOKMARKING + the MANAGE CALIBRATION window
│   ├── pages/                     upload_page (+ video), bookmark_page (+ analyse/resolve), edit_page,
│   │                              short_page, camera_page, calibrate_page, preview_page, settings_page
│   └── …                          scrubber, timelines, preview panels, dialogs; devtools.py = the reference-code chips
├── scripts/                       publish.py (privacy scan, tests, push, release), make_screenshots.py (README pictures)
├── tests/                         the automated test suite (see below)
├── assets/                        app_icon.ico / .png (a faceted V + bookmark ribbon), make_icon.py redraws them;
│                                  skull_template.png is a legacy file nothing loads
├── calibration/                   your calibration (created by the app)
└── requirements.txt
```

## Installation & running

`setup.bat` and `run.bat` do this for you. By hand:

```bash
cd BF5_Auto_Marker
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

## Tests

A standard-library `unittest` suite -- no extra dependencies:

```bash
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

(≈ 15-20 minutes; the UI tests drive the real window, which is created fully transparent so nothing flashes on
screen. Run one file with e.g. `python -m unittest tests.test_resolve_markers`.)

It covers settings/persistence (incl. full-disk and damaged-file cases), calibration storage, the Resolve marker
logic against a fake timeline, the event model and result files, reference profiles, the colour matcher, the
combined detector, the whole scan loop on generated clips (one event per appearance, bookmark = start, flash
rejected, dropouts tolerated, cancellation), and the real `MainWindow` end to end -- analysis through the real
thread/queue, PREVIEW, sending, every failure path, the calibration block on synthetic test footage, the window
resize/monitor-change behaviour, and the REF CODES switch (appears/disappears, never moves a widget, copies the right
text, two-hour auto-off).

Safety: tests **never** touch your real `config.json`, `calibration/` or `app_log.txt` (paths are redirected to a
temporary folder), never write result folders beside real videos, and never talk to a real Resolve (a fake
timeline stands in).

## Publishing an update to GitHub

Finished, committed work goes to GitHub with one command (it takes about 12 minutes because it runs every test):

```bash
.venv\Scripts\python.exe scripts\publish.py --version 2.1.0 --notes-file release_notes.md
```

In order, and it stops at the first thing that is wrong -- before anything is pushed:

1. you are on `main` with nothing uncommitted, and the version is newer than the latest release;
2. the **privacy scan** passes: no email addresses, personal Windows paths, recording file names, tokens or keys in any
   tracked file; nothing that must stay on this PC is tracked (`config.json`, `calibration/`, logs, `output/`, videos,
   files over 5 MB); every unpushed commit is signed with the GitHub no-reply address;
3. the whole test suite passes (the suite also runs the scan, so a slip fails the tests on its own);
4. `git push`, a `vX.Y.Z` tag, and a GitHub release (`--notes-file`, or the commit titles since the last release).

`--dry-run` does steps 1-3 only, `--scrub-only` just the scan. After a visible change, `scripts\make_screenshots.py`
redraws the README pictures from the test clip first. `assets\make_icon.py` redraws the icon and the 1280 x 640
**social preview** card (GitHub has no way to set that one automatically: upload `assets/social_preview.png` in the
repository's Settings > General > Social preview).

## Performance notes

* Only the tab you're looking at is laid out; hidden tabs are unmapped, so resizing costs one tab's worth of work.
* While you drag a window edge the current tab holds its size and re-flows once the edge stops moving.
* On a monitor change (different scaling) only the visible tab is re-scaled immediately; the others catch up when
  you open them.
* Calibration actions that decode whole clips run off the UI thread.

## Not implemented (deliberate placeholder)

* `apply_color_grade()` (`resolve/resolve_controller.py`) -- needs your specific PowerGrade or LUT. Not reachable from
  the UI. (Cutting dead air, once a placeholder too, is the DELETE DEAD AIR tab.)

## Troubleshooting

**A skull isn't detected / too many false detections** -- open CALIBRATION (the gear on BOOKMARKING): AUTO-DETECT FROM TEST FOOTAGE, then
CALIBRATION TEST and TEST GOLD SKULL. In Developer Mode the calibration tests show the strongest near-miss and the
per-signal scores. Adjust Detection confidence (BOOKMARK SETTINGS) only as a last resort -- raising it too far drops the real
skulls, lowering it brings back false markers.

**Markers land slightly before/after the skull** -- set the bookmark time adjustment in CALIBRATION (use TEST, or place the pin in BOOKMARK TIMING), then
SAVE CALIBRATION.

**Resolve won't connect** -- RECONNECT runs a real step-by-step attempt (Resolve running → API → instance → project →
timeline → bookmark access) and says which stage failed. Developer Mode adds TEST BOOKMARK.

**"Result files not saved"** -- the drive is full or the folder is read-only. The markers are unaffected; free some space
and re-run if you want the files. (`app_log.txt` is capped at 1 MB; the previous one is kept as
`app_log.previous.txt`. The old `crash_log.txt`, if you have one, is no longer written to and can be deleted.)

**Analysis is slow** -- make sure a detection region is calibrated; a larger frame sampling number (every Nth frame) is
faster.

**Video won't open** -- some `.mkv`/`.avi` codecs aren't supported by this OpenCV build; re-export to `.mp4` (H.264).

## Assumptions the app makes

* **Windows + DaVinci Resolve Studio** with *External scripting using → Local* switched on (the free edition has no
  scripting API). Everything else runs without Resolve; only sending needs it.
* **Marker position = seconds into the analysed video.** Markers are placed at that offset from the timeline's first
  frame, so the clip is assumed to sit at the start of the timeline. If it sits later or is trimmed, use the bookmark
  time adjustment (or move the clip) -- the app does not read the clip's position on the timeline.
* **The kill-confirmed skull appears in one fixed region of the screen**, at about the same size in every clip of the
  same resolution (other resolutions are scaled proportionally).
* **EDIT only knows the kills found in this session** (plus any you added by hand). A kill the detector missed is
  treated as dead air inside the gap around it -- add it in PREVIEW before running EDIT.
* **White and gold skulls are the two variants.** Another colour works the same way if you upload a reference for it,
  but only white and gold have been checked on real footage.
* **Sampling every Nth frame is enough:** a skull must stay on screen long enough to be seen on neighbouring sampled
  frames (the neighbour check is what rejects one-frame flashes).

## Known limits

* The automated tests use generated clips and a fake Resolve timeline. Real gameplay footage was checked by hand
  during development and Resolve through actual use -- not by the suite -- so after a Resolve update, or a game
  HUD/skin change, re-run **CALIBRATION TEST** and send a handful of markers before trusting a big batch.
* EDIT's joins match camera motion and overall look; they cannot hide a change of place, and the sound is cut with
  the picture (no cross-fade is added). Not every join can be on a turn: it needs a turn the same way on both sides
  while you are alive. Appending pieces to a new timeline was checked in Resolve 21; the tests use a
  fake Resolve, and rendering has not been tried on a real one, so check the first split timeline and rendered file.
* Resolve allows one marker per frame, so when two markers would share a frame the later one moves to the next free
  frame (you're told).
* Reference codes keep their number per install (`reference_codes.json`). If you delete that file the numbers are
  handed out afresh, so a code copied earlier no longer matches.
* There is no undo for "RESET CALIBRATION"; it asks first and removes the saved region, references and test footage.
* `calibration/` (about 70 MB, mostly test footage), `config.json` and your footage are deliberately **not** in git
  (they are in `.gitignore`), so git does not back them up. Copy `calibration/` and `config.json` somewhere safe.

## Maintenance and next steps

* **Back up** `calibration/` (and `config.json`) -- it's the only thing that takes effort to recreate.
* **After changing code,** run the test suite (see Tests); a failing test names exactly which behaviour moved.
* **If detection drifts** (new HUD, new skull skin, different recording resolution): add a fresh reference and test clip,
  AUTO-DETECT again, SAVE. Don't lower the confidence threshold to compensate.
* **Optional ideas:** a marker-offset check that reads the clip's position on the timeline; per-kill-type marker
  colours (white vs gold); batch-analysing a folder of recordings; a stable, hand-written list of reference codes
  instead of build-order numbers; automatic highlight cutting (`data/highlights.py` has the maths).
