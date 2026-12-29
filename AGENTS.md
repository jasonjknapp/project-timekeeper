# Set up Project Timekeeper for this computer

Complete the installation with the owner. Read README.md before running commands. Keep the checkout clean and the owner's projects private.

## Inspect and test

1. Prefer the supplied folder or ZIP. Otherwise clone the private repo using the owner's existing GitHub access. If access fails, ask for a ZIP or an accepted invitation. Never request tokens in chat. Use a stable location outside Downloads, such as ~/Projects/project-timekeeper. Preserve any existing checkout and local changes.
2. Inspect the OS and Python version. Use Python 3.11+ on macOS or Linux. On Windows offer existing WSL for the CLI and local HTML file. Ask before installing anything or modifying shell startup, login items or permissions. No pip, cloud service or elevated privileges are needed for the tracker.
3. From the checkout run `python3 -m unittest -v`. Resolve failures before configuring real data. Tests cover switching, weekly goals, overnight entries, menu generation, privacy and dashboard output. Never use real projects for test entries.
4. Check whether PROJECT_TIMEKEEPER_HOME is set. Confirm the intended data location if it overrides the default. Run `python3 tt init` and `python3 tt status --json`. Reuse existing projects. Preserve any running timer.

## Personalize

Ask which projects to show, preferred short names, and whether any have a weekly goal or limit. Ask for hours, meaning and effective date only for requested targets. Default to personal projects with no target. Ask about optional project folders or title matching separately. Don't scan files, history, mail or calendars to infer work.

Use the examples in README.md. Choose unique lowercase slugs starting with a letter, using letters, digits and hyphens. Avoid the reserved slug `unassigned`. Pass user values as individual arguments. Use `--path` with an absolute project folder to support `python3 /absolute/path/to/tt here` from that directory. This starts a manual timer and doesn't monitor files. Use only confirmed distinctive keywords for automatic matching. Repeating configure project with the same display name can add matchers. Read back each project and goal with `python3 tt week --json` and check future goals with `python3 tt week --date YYYY-MM-DD --json` for the relevant week.

## Finish and verify

- On a Mac offer SwiftBar. If approved and missing, install from its official distribution or use `brew install --cask swiftbar` with existing Homebrew. Ask the owner to select a plugin folder on first launch. Preserve any existing plugin folder. Use the plugin command in README.md and execute the generated script once to verify the project names and actions. Refresh SwiftBar and verify the menu appears. Never replace other plugins.
- Leave automatic tracking off unless explicitly requested. Explain title access, idle sampling, estimation errors, what gets saved and how to turn it off. Let the owner handle macOS permissions. With consent, verify the Auto line on a matching window. If blocked, switch it off and explain what still works.
- Run `python3 tt dashboard` and verify the project list, goals and timer state against `python3 tt status --json`. On a headless system use `python3 tt dashboard --no-open` and provide the local file path. Confirm no test time landed in the owner's history.
- Show the owner how to start, switch, stop, backfill and reopen the dashboard. Give the actual checkout and data paths, exact commands and any unresolved permission or UI checks. Don't publish changes, invite anyone, copy records to a remote service or enable other integrations.
