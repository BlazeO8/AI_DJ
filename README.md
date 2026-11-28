# MashupAI

AI-planned, beat-matched DJ mashups with a performance-style console. Pick songs from Spotify (or just from
your library), the app finds the audio files on your computer, analyses tempo/key/beat grid, plans the mashup from a
plain-language request, and renders it. Or mix by hand on two live decks.

## Run
    pip install -r requirements.txt
    python backend/app.py          # then open http://127.0.0.1:5000
Needs python 3.10+ and ffmpeg (with the `rubberband` filter and `libmp3lame`; on Windows use the "full" build from gyan.dev).
Windows shortcut: `run.sh` does the same on Mac/Linux.

## Using it
1. **Link your music folder** (button top right). The app only reads it: your files are never moved, copied or deleted.
2. **Spotify** (optional): put `{"client_id": "..."}` in `spotify_config.json` next to this file, restart, click *Log in with Spotify*.
   Pick a playlist in the sidebar. Each song is matched to a file in your folder (tags first, then file name):
   - *In library*: ready. Load to deck A/B or add to the AI mashup.
   - *In your folder*: press *Add to library* (or *Add N from your folder*) to analyse it.
   - *Needs a file*: drop the audio file onto the row (or click it to browse). The app remembers the link.
3. **Decks**: drag a song onto a deck or press A/B. Scrolling colour waveform (red bass, green mids, blue highs) with the beat grid,
   3-band EQ (left end kills the band), crossfader, tempo fader, Sync (to the other deck or the master tempo),
   *Start on beat* (launches in time with the other deck), mouse wheel on a waveform zooms, drag it to scrub.
4. **AI mashup** (right panel): add songs, describe what you want in your own words, *Plan mashup*, change any move, *Render mashup*.
   The finished mashup opens on the main panel (**Mashup** tab): whole-song timeline with one lane per song, a close-up strip with the beat grid
   around the playhead, and a list of events ("Bar 33: Song B's hook rides on top of Song A's groove; bass swaps on bar 38"). Click anything to jump there.

### What the AI does
It finds each song's structure by looking for where the music actually changes (levels, instrumentation, harmony), so sections can be any length (a 10-bar chorus, a 5-bar break) instead of being forced onto an 8-bar grid. Songs are still beat-locked, but joins land on real changes in the music. Then it arranges like a DJ:
- **Hook layer**: the hook plays, repeats, and the next song's vocal/lead rides on the repeat while the first song keeps the drums and bass; then the bass swaps over.
- **Blend**: the next song fades in under the end of the last one, bass swap on a beat.
- **Drop**: riser, one beat of air, impact, and the next song's hook lands on the downbeat (used when tempos are too far apart to blend, or the next song hits harder).
- Wild mode adds stutter rolls and layers everywhere. *Style* (Options) forces clean / creative / wild; default is creative.
- Songs stay at their own tempo; tempo only glides inside a join (limit 12% by default). Half/double-time is used when it fits better.

### Checking and correcting the AI's picks
Each song in the plan has a strip of its sections (grey intro/outro, slate verse, violet hook). The AI's hook is outlined in white and its runner-ups have a thin outline. **Hear hook** plays it on deck A. Click any section to make it the hook and the plan is rebuilt.

### Free-form requests
With `ANTHROPIC_API_KEY` set, Claude reads anything you type ("make it blow my mind", "open with song 2, end big") together with the song list.
With a key, Claude also reviews the detected structure and can change which section is the hook (untested against the live API). Without a key, keyword rules understand common phrases (blow my mind, repeat the hook, layer, build up, 3 minutes, start with <song>, no effects, keep original tempo ...).

## How it works
| Stage | File | What it does |
|---|---|---|
| Analysis | `backend/analysis.py` | BPM (autocorrelation + kick-weighted comb fit), beat grid, downbeat, key + Camelot code, bar energy, 3-band waveform. numpy/scipy only. |
| Folder | `backend/folder.py` | Scans the linked folder (cached tags), fuzzy-matches Spotify titles to files, folder picker support. |
| Director | `backend/director.py` | Song structure, order, tempo map, key shifts, hook repeats, blend / layer / drop moves, FX, event list. |
| Renderer | `backend/mixer.py: render_plan` | Bar-by-bar Rubber Band stretch onto the tempo map, 3-band layering and bass swaps, risers, stutter rolls, echo tails, loudness match, limiter. |
| Requirements | `backend/requirements_parser.py` | Free text to planner parameters. Uses Claude if `ANTHROPIC_API_KEY` is set, keyword rules otherwise. |
| API | `backend/app.py` | Flask: library, folder, import jobs, plan/render jobs, audio streaming, Spotify login (PKCE). |
| UI | `frontend/index.html`, `style.css`, `app.js` | The console. |

## Spotify: what it can and can't do
- Spotify is used to **pick** songs (playlists, Liked Songs). Its streams are DRM-protected: the mixing engine uses audio files you own.
  Spotify's own DJ integration exists only for partner apps (rekordbox, Serato, djay) and doesn't allow stems or recording either.
- Since Feb 2026, apps in development mode can only read songs from playlists **you own or collaborate on**, the app owner needs
  Premium, and new apps allow 5 users. Other playlists show greyed out.
- The return address is derived from the port the app runs on (`http://127.0.0.1:PORT/auth/spotify/callback`): add exactly that
  in your Spotify app's Redirect URIs. The `SPOTIFY_REDIRECT_URI` environment variable is deliberately ignored.

## Known limits
- No stem separation yet, so "vocal on top" is done with frequency bands (the next song's mids/highs over the first song's bass and drums). Demucs would make it much cleaner.
- Assumes a roughly constant tempo per song. Section detection is heuristic (energy, layers, repetition) and untested on a large real library.
- Tested on synthetic tracks and in headless Chromium: tune on real music. Bahnschrift (readout font) ships with Windows 10/11; other systems fall back.
- Not yet packaged as an installable desktop app.

## Tests
    python3 tests/make_test_tracks.py tests/audio    # synthetic tracks with known BPM/key
    python3 tests/check_analysis.py                  # analysis accuracy
    python3 tests/make_songs.py                      # songs with intro/verse/hook/break structure
    python3 tests/engine_test.py creative            # director + renderer: length, beat lock, tempo limits (also: clean, wild)
    python3 tests/api_test.py                        # API
    python3 tests/folder_test.py                     # folder link, matching, import, safe delete, aliases
    python3 tests/run_fake_server.py & python3 tests/ui2_test.py   # browser run with mocked Spotify (needs playwright)

---

## Added in this version

**Mashup engine**
- **Stems (optional).** With Demucs installed (`pip install demucs`), "Separate stems" splits a song into vocals/drums/bass/other (cached in `data/stems/`). Layer moves then put the *real* vocal over the other song's instrumental. You can also import stems you already have (`POST /api/stems/import`). Without stems the app uses frequency bands.
- **Vocal detection** (from stems) feeds section detection, so hooks are picked where the singing is.
- **Tempo drift.** Songs recorded by a live drummer are analysed for beat-grid wander (`grid_drift_ms`); the renderer re-anchors them to their local beat grid and the director avoids long layers on them.
- **Join effects:** filter sweep, reverb tail, tape stop, backspin (auto-chosen by style; changeable per join in the plan panel).

**DJ features** (header buttons and per-deck pads)
- 4 **hot cues** per deck (click to set/jump, Shift-click or right-click to delete; saved per song) and **loops** of 1-32 beats.
- **Keyboard**: `?` shows the list (Z/X play, 1-4 / 7-0 cues, L / . loops, S sync, arrows crossfader, Space plays the mashup, Ctrl+Z undoes a plan edit).
- **MIDI**: header "MIDI" → pick an action → *learn* → move a control. Mappings are saved. Needs a Chromium browser (Chrome, Edge, or the desktop app).
- **Rec**: records what you play on the decks and saves it as MP3.
- **Camelot wheel** of the songs in the mashup (green = harmonic, amber = pitch shift needed, red = clash).

**Editing and files**
- Per-join type, length and effect; change the hook of any song; **Undo**; **Save project / Projects** (queue, request, plan edits).
- **History** of renders (reopen any). **Export** WAV (24-bit), FLAC, MP3 320k, and a **cue sheet** with the time each song enters.
- **Setup check** (`GET /api/health`): shows a banner with the fix if ffmpeg/rubberband/MP3 support is missing; clearer error messages.
- Analysis of many songs now runs in parallel.

New endpoints: `/api/health`, `/api/history[/<id>]`, `/api/export/<id>?format=wav|flac|mp3|cue`, `/api/projects[/<id>]`, `/api/record`, `/api/stems/*`.

## Fixes from testing on real songs
Tested with three Bollywood tracks plus a mashup made from them (the author can't listen; these were measured):
- **Loudness.** Mashups came out ~6 dB quieter (about -14 LUFS) than the songs (-7 to -9 LUFS). Output now matches the songs' own level (about -9 LUFS) using a look-ahead limiter instead of scaling the mix down for stray peaks.
- **Key guesses.** On dense/modal pop the key detector is often near a coin flip. Songs whose key confidence is low are no longer pitch-shifted or reordered by key; shifts also cost more (fewer, smaller shifts).
- **No stems = no stacking.** Two full songs layered on top of each other clash (two vocals). Without stems, "hook layer" is now a **cut-up**: the songs trade the hook in phrases of 8, 4, 2, 1 beats and the new song gets the last word. With Demucs stems it is still a real vocal-over-instrumental layer.

**Merge here.** Play a song on a deck, stop at the exact moment you want it to join (e.g. the repeated "bar bar bar"), press **Merge here**. The AI starts that song's hook on the nearest bar and builds the join around it (`overrides.hook_times`). Merge points survive re-planning and are saved with projects.

## New look (v2)
Colour tells you who is acting: turmeric = deck A, peacock teal = deck B, rani pink = the AI (Plan, Live, Render, hooks). Aubergine-black base, sentence-case labels, rounded controls. The header now has just **Live DJ** plus a **More** menu (Record, History, Projects, MIDI, Shortcuts). The AI panel is titled **AI DJ**; the key wheel moved to the bottom of it. Waveforms and decks are larger.

## Live DJ mode
Header → **● Live DJ**. The AI performs your mashup in real time on the two decks, with no render wait, and you can steer it while it plays.
- One program clock drives everything; each deck follows it with a phase-locked loop (tiny speed nudges, hard seek only when far off). Joins use the same plan as the renderer: bass-swap blends, drops, and cut-ups (songs trade the hook in 8/4/2/1-beat phrases).
- Steer with the buttons or by typing: *skip*, *hold* (loop 8 bars) / *resume*, *repeat* (replay 8 bars), *hype* (next join becomes a drop), *chill* (smooth blend), *cut-up*. Moves land on the next bar.
- Live limits: no pitch shifting, no stem layering and no render-only effects (those need the render). Test: `tests/live_test.py` (about 2 minutes).

## Desktop app (Electron)

Files: `package.json`, `electron/main.js`, `scripts/build_backend.py`. **These have not been built or run by the author** (the build machine had no npm access). Steps on the OS you are packaging for:

```
pip install pyinstaller flask numpy scipy
npm install
npm run dist:win     # or: npm run dist:mac
```
`build_backend.py` needs a *full* ffmpeg build (with rubberband and libmp3lame) on PATH, or `--ffmpeg path --ffprobe path`; it is copied into the installer. In development, `npm install && npm start` runs the Python backend from source. The app prefers port 5000 (so your Spotify redirect URI `http://127.0.0.1:5000/auth/spotify/callback` keeps working); user data lives in the app's user-data folder; put `spotify_config.json` there.

## Tests (`tests/`)
`make_songs.py` (synthetic songs incl. one with tempo drift, plus ground-truth stems) · `engine_test.py [creative|wild]` · `drift_test.py` · `api_test.py` · UI tests with Playwright: start `FAKE_DIR=/tmp/mashup_ui_fixed2 PORT=5057 python tests/run_fake_server.py`, then `python tests/ui2_test.py` and `python tests/ui3_test.py`.

## Known limits
Not yet done: re-rendering only one changed section (every render is full), dragging clips on the timeline / nudging a join by bars, and Demucs / real-music / Electron behaviour is untested by the author (see above).
