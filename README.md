# health-connect-export-mcp

Ask Claude, or any AI app that supports MCP, about the sleep, heart rate, steps and workouts your
watch records on Android.

It reads the backup that Android's Health Connect already makes. So there is no watch-maker password
to hand over, no extra phone app, and no server to run. Your history stays on your computer.

> How did I sleep last week, and was my resting heart rate higher after the short nights?

I built it for my Amazfit watch, but it doesn't talk to Amazfit at all. It should work for any watch,
ring or phone whose app writes to Health Connect. See [what has been tested](#what-has-been-tested).

## How it works

```
watch  →  its phone app  →  Health Connect  →  Health Connect.zip in your cloud drive
                                                          ↓
                   your AI app  ←  this server  ←  the zip, synced to your computer
```

When you ask something, the server checks whether the zip has changed, imports it if so, and answers
from its own small database. Older days stay even after Health Connect stops exporting them.

## Set it up

You need Android 14 or later, and Python 3.11 or later on your computer.

**1. Connect your watch's app to Health Connect.** The setting is in the watch's app. In Zepp, look for
third-party account linking, choose Health Connect, and allow everything you want to ask about.

**2. Turn on the export.** On the phone, open Settings and search for Health Connect. Then go to
Manage data > Backup and restore > Scheduled export, choose daily, and save it to a cloud drive.
Google has [the full steps](https://support.google.com/android/answer/15323271).

**3. Get the zip onto your computer.** A sync app such as Google Drive for desktop keeps it up to date
by itself. Downloading it by hand works too.

**4. Install the server.**

```
pip install git+https://github.com/Lalit-Kishore/health-connect-export-mcp
```

**5. Add it to your AI app.** For Claude Desktop, open Settings > Developer > Edit Config and add this,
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

## What you can ask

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

- The server makes no network requests. Its history is one file, `~/.health-connect-export-mcp/history.db`.
  Delete that folder to erase it, or set `HEALTH_CONNECT_HISTORY` to keep the file somewhere else.
- GPS routes are inside Android's export, and can show where you live. The server never reads them.
- What a tool returns goes to the AI app you use, under that app's privacy terms.
- If you report a problem, please don't attach your export. A made-up one from `sample` is safe to share.

This is not a medical device, and nothing here is medical advice.

## What has been tested

- **With real data:** one Amazfit Balance through the Zepp app, about a month of it.
- **With made-up data:** two apps recording at once, naps, nights saved in many pieces, time zones,
  missing tables, and damaged or outdated exports.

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
- `server.py` has the six tools.
- `sample.py` makes the made-up export that the tests use.

Weight, nutrition and blood pressure are in the export too, but not read yet. Help is welcome.

## Licence

[MIT](LICENSE). Not affiliated with Google, Zepp or Anthropic.
