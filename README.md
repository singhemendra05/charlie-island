# Charlie Island

**An island-style pill for the top of Windows 11, with a pixel-art puppy living inside it.**

Charlie Island is a small black pill at the top centre of the screen. It grows smoothly to show what is
happening (music, videos, timers, notifications, calls, battery, volume and more) and shrinks back to a
thin line when nothing needs you. Charlie, a pixel German Shepherd pup, lives inside it and reacts to
everything: he bobs his head to music, eats popcorn during videos, wears glasses while a timer runs and
jumps out of the pill to bark when it ends.

It is inspired by the "island" pop-ups on phones, but uses no Apple names, logos, icons, sounds or fonts:
the text is Segoe UI, the icons are simple drawn shapes, and Charlie's bark, whine and yip are synthesised in code.

- Windows 10/11, Python 3.11+, PySide6 and the Windows Runtime (PyWinRT)
- No admin rights, no telemetry, no account. Only Weather (and an optional calendar link) use the internet, and both are off until you set them up.
- Never steals keyboard focus, lets clicks pass through its empty areas, and hides during full-screen games and videos.

## Contents
- [Features](#features)
- [Charlie](#charlie)
- [Install and run](#install-and-run)
- [Using it](#using-it)
- [Settings](#settings)
- [How it works](#how-it-works)
- [Privacy and safety](#privacy-and-safety)
- [Project structure](#project-structure)
- [Testing](#testing)
- [Performance](#performance)
- [Player support](#player-support)
- [Limits](#limits)
- [Uninstall](#uninstall)
- [Credits](#credits)

## Features

**Music and video** (Windows media sessions: Spotify, YouTube in Edge/Chrome, Media Player...)
- Compact pill with album art or thumbnail, moving bars or the video title, and play/pause.
- Card with title, artist or channel, app, a **draggable timeline** (drag the handle or click to jump), Previous, Play/Pause and Next.
- Previous / Next always work: they skip when the app allows it; when it doesn't (a single YouTube video), Previous restarts and Next jumps to the end so YouTube's autoplay moves on.
- **Click the cover or title to open the app** that is playing (Spotify, the browser window with the video...).
- A new session must play for 2 s before the pill reacts (no flicker from previews); the most recently started player wins.

**Messages that pop up by themselves**
| Feature | What you see |
|---|---|
| App notifications | App, sender and a one-line preview for 4 s (WhatsApp, Teams, Outlook, Discord...). Option to hide the text, and an ignore list. |
| Incoming calls | Caller with a pulsing green handset while the call notification is up. |
| Volume and brightness | A live level bar while you change them. |
| Wi-Fi and Bluetooth | "Bluetooth connected - earbuds", "Wi-Fi disconnected"... |
| Downloads | "Download finished" with a Show button that opens the folder. |
| Meetings | A heads-up 5 minutes before (Outlook while it is open, or a private .ics link). |
| Reminders | Your own reminders with Done and Snooze 10 min. |
| Battery | Charger plugged in or removed, low battery at 20 % and 10 %. |
| Energy Saver | "Energy Saver on / off" with a shortcut to Windows' settings. |
| Clipboard peek | What you just copied, for a moment (off by default). |

Several messages at once never overlap: they queue and show one after another, more urgent first, with a
**+N** badge for how many are waiting. Messages that arrive while Charlie is hidden wait for him to come back.

**Tools in the card**
- **Timer** (5 / 10 / 25 min or custom: `7`, `7:30`, `1h20`, `90s`), survives sleep and restarts.
- **Stopwatch** and **Pomodoro** (focus and break phases on repeat, default 25/5, counts sessions).
- **Weather** (optional): temperature in the idle pill and the next 6 hours in the card.

**Around the pill**
- **Two pills**: with two things active (e.g. a timer and music) a small round pill appears beside the main one; click it to swap them.
- **Camera and microphone dots**: green while any app uses the camera, orange for the microphone.
- **Themes**: Black, Midnight blue, Graphite, Light.
- **Low power mode**: Charlie holds still and checks less often (automatic with Energy Saver or on low battery).
- **Steps aside for pop-ups**: when another app's pop-up (e.g. an Acer NitroSense "Balanced mode" message) appears where the pill is, Charlie fades out until it is gone (at most 8 s).

## Charlie

| Situation | Charlie |
|---|---|
| Idle | sleeps, breathing slowly (or sits, or lies with eyes open: your choice) |
| Music playing / paused | bobs his head / sits |
| Video playing / paused | eats popcorn / looks up at the pill |
| Timer running / Pomodoro focus | wears glasses |
| Pomodoro break | naps |
| Timer finished | jumps out below the pill and barks twice |
| Charger connected / removed | chews a bone while the battery fills / looks up |
| Low battery | lies down with tired eyes and whines |
| Rain (Weather on) | holds an umbrella |
| You click him | happy wiggle, and the pet counter goes up |
| You double-click him | a spin, then a roll-over |

Behaviour modes (Settings > Charlie): **Automatic**, **Sleepy**, **Awake**, **Playful** (trots back and
forth) and **Calm** (no bobbing, shaking or jumping). Moods by time of day: asleep 22:00-06:00, lively 06:00-10:00.

## Install and run

```bat
git clone https://github.com/singhemendra05/charlie-island
cd charlie-island
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
run_charlie_island.bat
```
Or start it directly with `.venv\Scripts\pythonw main.py`. Only one copy runs at a time.
To start it with Windows, tick **Start with Windows** in Settings.

## Using it
- **Hover** the thin line to show the pill, **click** the pill to open the card, **click outside** to close it.
- **Drag** the pill to move it; Reset position is in the tray menu.
- **Right-click the tray icon** (Charlie, near the clock) for Show/Hide, Mute, Low power mode, Settings, Reset position and Quit.
- In the card: tabs for Media, Timer (Timer / Stopwatch / Pomodoro) and Weather.

## Settings

Saved in `%APPDATA%\CharlieIsland\settings.json` (a damaged file is kept as `settings.json.bad` and defaults are used).

| Tab | Options |
|---|---|
| General | Theme; when idle: thin line or small pill; size; Charlie's sounds on/off and **which events make a sound** (notifications, calls, timer, reminders, meetings, low battery, charger); low power mode (Automatic / Always on / Off, battery level); step aside for other apps' pop-ups; shrink to a line while watching the video's window; Start with Windows; reset position |
| Features | Turn each feature on or off; hide notification text; apps to ignore |
| Reminders | Add, edit, switch off and delete reminders: once (today or on a date), daily at a time on chosen weekdays, or every N minutes between two times |
| Charlie | Behaviour mode, idle pose, moods by time of day, tricks, pet counter, Pomodoro lengths |
| Online | Weather city and units, optional calendar (.ics) link |

With **Thin line** selected, the pill also shrinks to the line 5 s after music, a timer or anything else
starts, and comes back when you hover it. An incoming call always stays visible.

## How it works

```
 Windows                         providers (threads)                    UI thread (Qt)
 ───────                         ───────────────────                    ──────────────
 Media sessions (WinRT)   ──►    media.py          ─┐
 Notifications (WinRT)    ──►    notifications.py   │                  ┌─────────────┐
 Core Audio / WMI         ──►    system.py          │  emit(event) ──► │ island.py   │ ──► window, drawing,
 Registry, Downloads,     ──►    (levels, privacy,  ├─ Bridge signal ─►│  on_event   │     springs, input
 Network, Bluetooth              network, ...)      │                  │      │      │
 GetSystemPowerStatus     ──►    battery.py         │                  │  state.py   │ ◄── priorities, queue,
 clock                    ──►    timer.py, reminders.py                │  (no Qt)    │     modes
 Open-Meteo (optional)    ──►    online.py         ─┘                  └─────────────┘
```

- **Providers** all share one small interface: `start(emit)`, `command(action, **kw)`, `stop()`.
  `ProviderHost` catches their errors, so a failing provider never crashes the app. Events reach the UI
  thread through a queued Qt signal.
- **State machine** (`state.py`, no Qt, fully unit-tested): modes Hidden, Line, Idle, Compact, Alert,
  Expanded; activities ranked by priority (call > timer > stopwatch > media); an alert queue with
  priorities, stale-alert expiry and a short gap between different alerts.
- **Animation**: one spring system (stiffness 420, damping ratio 0.72) drives width, height, corner radius
  and the second pill. Content fades separately and is laid out against the live edges, so text is never
  stretched. The 60 FPS timer only runs while something moves.
- **Window**: frameless, always on top, tool window, `WS_EX_NOACTIVATE` and `WM_MOUSEACTIVATE` → no-activate,
  so it never takes focus. Per-pixel-alpha layered window: transparent pixels pass clicks through; the thin
  line is fully click-through (`WS_EX_TRANSPARENT`) and hover is read from the cursor position.
- **Full-screen detection**: the foreground window covers its monitor, or `SHQueryUserNotificationState`
  reports a game, D3D full screen or presentation mode.
- **Pop-up avoidance**: every 0.4 s, visible caption-less windows of other apps that overlap the pill and
  newly appeared make it fade out for at most 8 s.
- **Charlie** is drawn pixel by pixel (port of `draw_dog` from the Charlie desktop pet) at a whole-number
  scale in physical pixels with a 1-pixel outline, so he stays sharp at every DPI.

## Privacy and safety
- No telemetry, no accounts, no admin rights. Nothing is sent anywhere unless you turn on Weather (only the
  city name and its coordinates go to Open-Meteo) or add a calendar link.
- Notification text and clipboard contents are shown for a moment and never stored or logged.
- Calls are only displayed: answering or declining from the pill is not possible.
- Outlook is read only while it is already running; it is never started by Charlie Island.
- Start with Windows writes one value, `CharlieIsland`, under `HKCU\...\CurrentVersion\Run`, and removes it when unticked.
- No microphone or voice features at all.

## Project structure
```
main.py            startup, single instance, tray, settings window, reminder editor
island.py          window, input, drawing, animation, provider glue
state.py           modes, priorities, alert queue (no Qt)
spring.py          spring animation maths (no Qt)
charlie.py         the pixel sprite and his moods
themes.py          colour themes
appwindow.py       bring the playing app's window to the front
sounds.py          bark, whine and yip synthesis
settings.py        settings file and Start with Windows
providers/
  __init__.py      Provider interface and ProviderHost
  media.py         Windows media sessions (music/video)
  timer.py         timer, stopwatch, Pomodoro
  battery.py       battery, charger, Energy Saver, low-power rule
  notifications.py notifications and calls
  system.py        volume/brightness, camera/mic, Wi-Fi/Bluetooth, downloads, calendar
  reminders.py     reminder scheduling
  online.py        weather (Open-Meteo)
tests/             pytest suite
run_charlie_island.bat
```

## Testing
```bat
.venv\Scripts\python -m pytest -q
```
82 tests: modes and alert queue (several messages at once, messages waiting while hidden, two pills, live
level bar, thin-line shrinking), springs, timer (restart, late finish, Pomodoro, stopwatch), battery and
Energy Saver alerts, low-power rule, settings, media selection, reminders (once, daily, every N minutes,
snooze), call detection and the calendar-link reader.

## Performance
Idle, measured over 30 s on the development laptop with every default feature on: about 0.4 % of one CPU
core (0.03 % of the whole CPU), 98 MB RSS (45 MB private). Low power mode lowers this further.

## Player support
| Player | Status |
|---|---|
| Spotify | Session read on the development PC; skips with Previous/Next. |
| YouTube in Edge | Tested: title, channel, thumbnail and seeking. Single videos can't skip, so Previous/Next use the restart / jump-to-end fallback. |
| YouTube in Chrome | Not tested (same Chromium media session as Edge). |
| Windows Media Player | Not tested with playback; reports Music or Video per file. |
| VLC | VLC 3.x does not publish a Windows media session, so it will probably not appear. |

Browsers report every tab as Music, so browser sessions are treated as video; a wrong guess only changes the layout.

## Limits
- Calls: no Answer/Decline buttons (Windows does not allow it); calls are recognised from the notification wording.
- Notifications are checked every 2 s (5 s in low power mode), because Windows gives unpackaged apps no live event.
- Calendar links: single events only; repeating events are skipped.
- Earbud battery level is not shown (Windows does not report it reliably).
- Windows does not let apps switch Energy Saver on directly; the button opens its settings page.

## Uninstall
Untick **Start with Windows** (or delete the `CharlieIsland` value under
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`), quit from the tray, then delete the project folder
and `%APPDATA%\CharlieIsland`.

## Credits
Built with [Claude Code](https://claude.com/claude-code). Charlie's sprite comes from the Charlie desktop pet project.
Weather data by [Open-Meteo](https://open-meteo.com/).
