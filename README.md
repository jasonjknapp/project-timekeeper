# Project Timekeeper

**A local project tracker for people who switch tasks throughout the day.** Start a timer in the Mac menu bar, change projects with a click and see how your week compares with your goals. The command line and dashboard also work on Linux.

[Set up with your AI assistant](START-HERE.md) · [Try it yourself](#try-it-yourself) · [See the tests](test_timekeeper.py)

![Weekly dashboard with 11.25 hours across three fictional projects](dashboard.png)

*Sample week with fictional projects. The tracker generated this dashboard from the same report the menu uses.*

## Why I built it

By Wednesday, a weekly goal of ten hours raises a practical question. Am I on pace, or should I make more room for this project before Friday? I wanted that answer in the menu bar, where I could see it while deciding what to work on next.

I built Timekeeper into my own workflow. When someone else wanted to use it, I separated the tracking engine from my personal dashboard and added a setup guide an AI assistant can follow on a new computer.

## How it works

- **Count each minute once.** If you log a meeting from 10:30 to 11:00 inside a 10:00 to 11:30 work session, the total stays at 90 minutes. The [attribution engine](timekeeper/attribute.py) resolves overlapping claims before adding up the week.
- **Keep the evidence local.** Manual tracking needs no access to your windows. Optional Mac matching checks a title against keywords on your computer and saves the matching project and time. It discards the title.
- **Use one report everywhere.** The [reporting code](timekeeper/report.py) reads a local event log. The menu, command line and browser dashboard use those totals. You can run the tracker without a server, account or subscription.

## Try it yourself

Use Python 3.11 or newer on macOS or Linux. On Windows use a Linux environment such as WSL. Native Windows lacks the file locking this version uses. Only macOS supports the SwiftBar menu and automatic matching. There are no Python packages to install.

Download and extract the ZIP from GitHub or clone this repository. Run these commands from its folder. Replace the example project with your own. The tests use temporary data and never sample your desktop.

```sh
python3 -m unittest -v
python3 tt init
python3 tt configure project studio --display "Studio" --short ST
python3 tt week
python3 tt dashboard
```

## Daily use

| Task | Command |
| --- | --- |
| Start or switch projects | `python3 tt start studio -m "Layout sketches"` |
| See the current timer | `python3 tt status` |
| Stop the timer | `python3 tt stop` |
| Record a missed block today | `python3 tt add studio 13:00-14:30 -m "Research"` |
| Record a past block | Append `--date YYYY-MM-DD` to the add command |
| Review prior work | `python3 tt week --last` or `python3 tt log --last` |
| Inspect flagged time | `python3 tt review` |
| Regenerate the dashboard | `python3 tt dashboard` |

Timers keep running when the terminal closes, even during sleep. Starting another project stops the previous timer. Reports use local time, Monday through Sunday, in minute increments. Overlapping time counts once. The dashboard shows a snapshot as of the last generation. Reopen it from the menu to refresh.

For a weekly goal, substitute the actual effective date in `python3 tt configure target studio --from YYYY-MM-DD --hours 5 --kind commitment`. Use `cap` for an upper limit. End a goal with `python3 tt configure target studio --from YYYY-MM-DD --end`. Pace assumes a Monday to Friday workweek. The internal JSON uses `clients` for projects and `billable_hours` for counted time, even for personal projects. No invoices are generated.

## Mac menu and optional matching

Use SwiftBar's existing plugin folder or pick a dedicated folder in SwiftBar. Run `python3 tt plugin "/absolute/path/to/plugin folder"` and refresh SwiftBar. Each project has a Start or Stop submenu. The plugin runs every 30 seconds. Keep the checkout in place.

Manual timers work without any access to your windows. To opt in to matching, first add a distinctive title keyword with `python3 tt configure project studio --display "Studio" --web-title-keyword "Studio Workspace"`. Run `python3 tt auto on` and check the Auto line in SwiftBar. macOS may ask for Automation access to System Events and Accessibility access. You can decline and keep using manual timers.

When enabled, each menu refresh checks idle time and reads the foreground app and window title locally. It skips five minutes or more of inactivity and recognized chat titles. It records a project ID and timestamp for matches, discarding app names and titles. It never queries browser URLs or reads transcripts. A match can count up to one minute. Broad keywords can misclassify work. Manual timers take priority. Use `python3 tt auto off` to disable sampling. Stopping a manual timer alone leaves matching on.

This standalone edition uses the original timer, event log, attribution and reporting code. It replaces the larger dashboard with a local snapshot and omits personal planner, calendar, Drive, billing exports and AI hooks.

## Data and removal

The private folder `~/.project-timekeeper` holds project definitions, change receipts, backups, monthly event files, the generated dashboard and the menu launcher. Notes can contain sensitive details. Keep the folder out of version control. Back it up privately before moving computers. A custom `PROJECT_TIMEKEEPER_HOME` must point outside the checkout. The plugin remembers that location and the Python executable used during setup.

To uninstall, stop the timer, turn matching off and move only `project-timekeeper.30s.sh` out of SwiftBar's plugin folder. Archive the checkout and private data separately. If moving the checkout or changing Python, archive the old `menu-tt` launcher outside the data folder, then rerun the plugin command. Other plugins and time records stay in place.
