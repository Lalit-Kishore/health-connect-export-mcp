# health-connect-export-mcp

Ask Claude, or any AI app that supports MCP, about the sleep, heart rate, steps and workouts your
watch records on Android.

![Your watch sends data to Health Connect on your phone, which saves a daily export to Google Drive. From there, use the MCP server on your computer or a cloud task without one, and ask how you slept this week.](docs/overview.svg)

It reads the backup that Android's Health Connect already makes. So there is no watch-maker password
to hand over, no extra phone app, and no server to host.

I built it for my Amazfit watch, but it doesn't talk to Amazfit at all. It should work for any watch,
ring or phone whose app writes to Health Connect. See [what has been tested](#what-has-been-tested).

## Two ways to use it

| | On your computer | No computer |
|---|---|---|
| What runs | This MCP server | A Claude cloud scheduled task that runs this project's `report` command |
| Good for | Asking anything, whenever you like | A regular report you can read on your phone |
| You need | Python, and the export synced to your computer | A paid Claude plan, with Google Drive and GitHub connected |
| Older days | Kept, even after they leave the export | Only the days in the current export |
| Where the export is read | On your computer | In Anthropic's cloud |

Both start with the same two steps on your phone.

## On your phone

You need Android 14 or later.

**1. Connect your watch's app to Health Connect.** The setting is in the watch's app. In Zepp, look for
third-party account linking, choose Health Connect, and allow everything you want to ask about.

**2. Turn on the export.** On the phone, open Settings and search for Health Connect. Then go to
Manage data > Backup and restore > Scheduled export, choose daily, and save it to Google Drive.
Google has [the full steps](https://support.google.com/android/answer/15323271).

## Option A: on your computer

When you ask something, the server checks whether the export has changed, imports it if so, and answers
from its own small database.

**1. Get the zip onto your computer.** A sync app such as Google Drive for desktop keeps it up to date
by itself. Downloading it by hand works too.

**2. Install the server.** It needs Python 3.11 or later.

```
pip install git+https://github.com/Lalit-Kishore/health-connect-export-mcp
```

**3. Add it to your AI app.** For Claude Desktop, open Settings > Developer > Edit Config and add this,
with the path to your own zip. Then restart the app.

```json
{
  "mcpServers": {
    "health-connect": {
      "command": "health-connect-export-mcp",
      "env": { "HEALTH_CONNECT_EXPORT": "G:/My Drive/Health Connect.zip" }
    }
  }
}
```

For Claude Code:

```
claude mcp add health-connect -e "HEALTH_CONNECT_EXPORT=G:/My Drive/Health Connect.zip" -- health-connect-export-mcp
```

If the app can't find the command, use its full path. `where health-connect-export-mcp` (Windows) or
`which health-connect-export-mcp` (Mac, Linux) shows it.

### Try it without a watch

This writes two weeks of made-up data. Point `HEALTH_CONNECT_EXPORT` at the file it creates.

```
health-connect-export-mcp sample sample.zip
```

## Option B: no computer

A [cloud scheduled task](https://code.claude.com/docs/en/routines) runs on Anthropic's computers, so
yours can stay off. It doesn't use the MCP server. It fetches the export through Claude's Google Drive
connector and runs one command from this repository, with nothing to install.

1. In Claude, connect [Google Drive](https://claude.ai/customize/connectors).
2. Open [claude.ai/code/routines](https://claude.ai/code/routines) and create a task.
3. As the repository, choose this one. Or fork it first and choose your fork, so the code only changes
   when you update it.
4. Under connectors, keep only Google Drive.
5. Pick a daily schedule. More often won't help, because Android exports once a day.
6. Paste this as the instructions, and change the questions to your own:

```
Find the newest file called "Health Connect.zip" in my Google Drive and download it. If it arrives as
base64 text, decode it into a file. Then, in the health-connect-export-mcp repository, run:

PYTHONPATH=src python3 -m health_connect_export_mcp report PATH_TO_THE_ZIP --days 14

Using only that output, tell me how I slept, how my resting heart rate moved and how much I trained,
compared with the week before. Leave out days marked as not complete. If the command fails, show me
its message. Don't change anything in Drive, and don't commit or push anything.
```

Each run opens as a chat, on the web or in the Code tab of the Claude app, so you can ask follow-up
questions there.

## What the MCP server can answer

| Tool | Answers |
|---|---|
| `data_status` | Which days exist, which apps they came from, and whether the export has stopped working |
| `get_day` | Everything about one day |
| `get_sleep` | One night: stages, bedtime, HRV, blood oxygen, breathing |
| `get_heart_rate` | One day, hour by hour, with the resting heart rate |
| `get_workouts` | Workouts between two dates, with heart rate, calories and distance |
| `get_trends` | Sleep, resting heart rate, HRV and steps over up to 100 days, with averages |

All six only read.

## Good to know about the numbers

- **Fresh once a day.** Android exports daily at most, so today is usually missing or unfinished.
  Unfinished days are marked, and left out of averages.
- **Two devices, one count.** Your phone and watch both count steps. The server uses whichever counted
  more that day, instead of adding them up. A night or workout recorded twice is also counted once.
- **Sleep belongs to the day you woke up.** Naps are kept separate, and time awake is not sleep.
- **Calories are only what the app recorded.** Some watches record just walks and workouts, so
  `recorded_kcal` may not be your whole day's burn.
- **No stress score.** Health Connect has no place for one, so watch makers can't share it there.

## Privacy

- This project's code makes no network requests. The server's history is one file on your computer,
  `~/.health-connect-export-mcp/history.db`. Delete that folder to erase it, or set
  `HEALTH_CONNECT_HISTORY` to keep the file somewhere else.
- GPS routes are inside Android's export, and can show where you live. The server never reads them.
- With the server, only its answers go to your AI app. With the cloud task, the whole export is copied to
  Anthropic's cloud for the run, routes included, though this code never opens them.
- If you report a problem, please don't attach your export. A made-up one from `sample` is safe to share.

This is not a medical device, and nothing here is medical advice.

## What has been tested

- **With real data:** one Amazfit Balance through the Zepp app, about a month of it.
- **With made-up data:** two apps recording at once, naps, nights saved in many pieces, time zones,
  missing tables, and damaged or outdated exports.
- **The cloud option:** the `report` command is tested on Linux without anything installed. I use a
  similar cloud task for my own watch.

I don't have other watches to try. If yours works, or doesn't, please
[open an issue](https://github.com/Lalit-Kishore/health-connect-export-mcp/issues) saying which watch and app.

## If this isn't what you need

- For an Amazfit or Zepp watch, [ZeppBridge](https://github.com/lingcang728/ZeppBridge) and
  [zepp-mcp](https://github.com/DhavalBhimani44/zepp-mcp) sign in to your Zepp account instead. They
  need your login, and give you more: stress, readiness, and details inside each workout.
- For data straight from the phone instead of a daily export,
  [HealthQuery](https://github.com/nikira-studio/healthquery) uses an extra Android app and a server
  that you host. It also has a dashboard.

## Work on it

```
git clone https://github.com/Lalit-Kishore/health-connect-export-mcp
cd health-connect-export-mcp
pip install -e ".[dev]"
pytest
```

- `importer.py` turns the export into the history. `QUERIES` has one SQL query per kind of data.
- `history.py` answers questions from the history.
- `server.py` has the six tools, and `__main__.py` the commands.
- `sample.py` makes the made-up export that the tests use.

Weight, nutrition and blood pressure are in the export too, but not read yet. Help is welcome.

## Licence

[MIT](LICENSE). Not affiliated with Google, Zepp or Anthropic.
