# plan.md

Why Is My PC Slow? — A to Z Build Plan
Dec 8, 2026 · @Nghile
The idea in plain words
whyslowpc is a small Python package that runs quietly in the background, watches how your computer is behaving, and answers one question in plain language: why is my PC slow right now? You install it with pip install whyslowpc, and it tells you things like "Chrome has 41 tabs using 6.2 GB of RAM, so Windows is swapping to disk" instead of showing a wall of graphs.
It works in two layers:
• A local rule engine (always on, free, offline). It collects CPU, memory, disk, network, temperature and process data, and spots the usual suspects with simple rules: a runaway process, memory pressure, a full disk, thermal throttling, too many startup apps.
• An optional AI layer (on demand). When you want a deeper explanation, it sends a short, privacy-filtered summary to an AI model you choose: Claude, OpenAI (the models behind Codex and ChatGPT), or a free local model through Ollama. The AI ranks the causes, explains them like a technician would, and suggests safe fixes.
Who it's for: everyday users who just want an answer, students and developers whose laptops crawl during builds, and IT helpers who need a quick diagnosis on someone else's machine.
What makes it different: Task Manager and Activity Monitor show what is happening. whyslowpc explains why it matters and what to do, while using almost no resources itself.
Name note: whyslow is already taken on PyPI, so this plan uses whyslowpc (free as of today). Check again before you publish.
How it works
The tool is a pipeline of five small parts. Data flows in one direction, and the AI is the last step, so it is optional.
1.  Collector: a background loop that samples system metrics every 5 seconds (psutil) and keeps the last 10 minutes in memory.
2.  Store: a tiny SQLite file holding one-minute summaries for the last 7 days, so the tool can say "this started after Tuesday's update".
3.  Analyzer (rule engine): turns raw numbers into findings, each with a cause, severity and evidence.
4.  AI explainer (optional): sends the findings plus a compact snapshot to the chosen model and gets back a ranked, plain-language diagnosis.
5.  Reporter: shows results in the terminal, as a desktop notification, or as a saved HTML/Markdown report.
What the rule engine detects
Cause
Signal it watches
Example finding
Runaway process
One process above 80% of a CPU core for 2+ minutes
"MsMpEng.exe (Defender scan) has used 95% CPU for 6 min"
Memory pressure
RAM above 90% and swap/page file growing
"RAM is 15.1/16 GB; Chrome uses 6.2 GB across 38 processes"
Disk bottleneck
Disk busy above 90% or long queue
"Disk is 100% busy; OneDrive.exe is writing 40 MB/s"
Low disk space
System drive under 10% free
"C: has 4 GB free; Windows needs room for updates and swap"
Thermal throttling
CPU clock well below base speed while hot
"CPU at 1.1 GHz of 2.8 GHz at 96 °C; check vents and fans"
Startup overload
Many apps launching at boot
"14 apps start with Windows; 5 are rarely used"
Battery saver
Power plan or battery mode limiting speed
"Laptop is on battery saver, which caps CPU speed"
Long uptime
No reboot for many days, with memory creep
"Uptime 23 days; a restart will clear leaked memory"
Network hog
One process saturating bandwidth
"steam.exe is downloading at 95% of your bandwidth"
Each finding is a small data object (cause, severity, evidence, suggested_fix), so it can go to the terminal, a notification or the AI in the same shape.
Design principles
A tool that diagnoses slowness must never be the cause of it. Set a hard resource budget on day one and test against it in every release.
Budget
Target
How you hit it
Average CPU
under 0.5%
Sample every 5 s, not every second; one psutil.process_iter() call with only the fields you need
Memory (RAM)
under 40 MB
Fixed-size ring buffer (collections.deque(maxlen=120)); no pandas or numpy in the background process
Disk writes
under 1 MB per hour
Write one-minute averages to SQLite, never raw samples; prune data older than 7 days
Network
zero by default
The AI is only called when the user asks, or when a serious problem lasts 3+ minutes (opt-in)
Startup time
under 1 s
Lazy-import AI libraries only when an AI call happens
Rules first, AI second. The local rules catch the common causes instantly and for free. The AI adds the explanation and the tricky cases. This keeps cost near zero and lets the tool work offline.
Privacy by default. Before anything leaves the machine, the tool strips usernames from file paths, drops command-line arguments (they can hold tokens), and shows the user exactly what will be sent with whyslowpc ask --dry-run. No telemetry is ever sent to you, the developer.
Read-only and safe. Version 1 never kills processes or changes settings. It suggests fixes and the user acts. An optional fix command can come later, always with a confirmation prompt.
Cross-platform from the start. Target Windows 10/11, macOS 12+ and Ubuntu 22.04+. psutil covers most metrics on all three; small platform modules fill the gaps (temperature, power plan, startup apps).
Friendly when things are fine. If nothing is wrong, say so: "Your PC looks healthy. CPU 12%, RAM 58%, disk 9% busy."
Tech stack and package layout
Keep dependencies few and small: the core install should be a single pip install of under 5 MB, with AI providers as optional extras.
Job
Library
Why this one
System metrics
psutil
Cross-platform CPU, RAM, disk, network, process and battery data
Command-line interface
typer
Clean commands and help text with very little code
Pretty terminal output
rich
Tables, colours and live views for whyslowpc top
Settings
tomllib (built in) + platformdirs
Config lives in the right folder on each OS
Storage
sqlite3 (built in)
No server, one file, tiny footprint
API keys
keyring
Stores keys in Windows Credential Manager / macOS Keychain, not in plain text
Notifications
plyer or desktop-notifier
Native desktop pop-ups on all three OSes
AI: Claude
anthropic (extra)
Official Anthropic SDK
AI: OpenAI
openai (extra)
Official OpenAI SDK
AI: local
httpx to Ollama
Free, private, runs on your own machine
Tests and quality
pytest, ruff, mypy
Standard Python tooling
Install options for users:
pip install whyslowpc              # rules only, no AI
pip install "whyslowpc[claude]"    # + Claude
pip install "whyslowpc[openai]"    # + OpenAI
pip install "whyslowpc[all]"       # every provider
Project layout (the src layout avoids import mistakes during testing):
whyslowpc/
├── pyproject.toml
├── README.md
├── LICENSE                  # MIT is a good default
├── src/whyslowpc/
│   ├── __init__.py
│   ├── cli.py               # typer commands: scan, top, ask, report, service
│   ├── config.py            # load/save settings
│   ├── collector/
│   │   ├── sampler.py       # psutil loop + ring buffer
│   │   ├── windows.py       # power plan, startup apps, temps
│   │   ├── macos.py
│   │   └── linux.py
│   ├── store.py             # SQLite history
│   ├── analyzer/
│   │   ├── models.py        # Finding dataclass
│   │   └── rules.py         # one function per cause
│   ├── ai/
│   │   ├── base.py          # Provider interface
│   │   ├── claude.py
│   │   ├── openai_provider.py
│   │   ├── ollama.py
│   │   ├── prompt.py        # builds the prompt
│   │   └── redact.py        # privacy filter
│   ├── report.py            # terminal, Markdown, HTML output
│   ├── notify.py            # desktop notifications
│   └── service/             # autostart installers per OS
└── tests/
    ├── fixtures/            # recorded snapshots of slow PCs
    └── test_rules.py
The commands users will see:
Command
What it does
whyslowpc scan
One-off 30-second check, prints findings
whyslowpc top
Live view of the heaviest processes, with plain-English labels
whyslowpc ask
Sends the latest findings to your AI model for a full diagnosis
whyslowpc report
Saves an HTML or Markdown report you can share
whyslowpc history
Shows when slowdowns happened over the last 7 days
whyslowpc service install
Starts the background watcher at login
whyslowpc config
Choose AI provider, model, alert levels
Build phases, A to Z
The build runs in eight phases over about 10 weeks for one person working part-time. Each phase ends with something that works and can be shown, which is also what makes it strong on a resume.
1.  Phase A: Set up the project (week 1)
    ◦ Create the GitHub repo, src layout, pyproject.toml, MIT licence and a virtual environment.
    ◦ Add ruff, pytest and a GitHub Actions workflow that runs tests on Windows, macOS and Linux.
    ◦ Write a one-paragraph README stating the goal and the resource budget.
    ◦ Done when: pip install -e . works and whyslowpc --version prints.
2.  Phase B: Collect metrics (weeks 1–2)
    ◦ Write sampler.py: every 5 s, read CPU %, per-core load, RAM, swap, disk busy %, disk free, network bytes, battery and the top 15 processes.
    ◦ Keep 120 samples (10 minutes) in a ring buffer.
    ◦ Add whyslowpc top with rich to see the data live.
    ◦ Done when: the sampler runs for an hour under 0.5% CPU and 40 MB RAM (measure it with psutil on itself).
3.  Phase C: Find the causes (weeks 2–4)
    ◦ Define the Finding dataclass: cause, severity (info/warning/critical), evidence, suggested_fix.
    ◦ Write one rule function per cause from the table above. Group child processes (Chrome, Edge, VS Code) into one app.
    ◦ Add a friendly-name map, such as MsMpEng.exe → "Microsoft Defender antivirus".
    ◦ Ship whyslowpc scan.
    ◦ Done when: you can make your own PC slow on purpose (open 50 tabs, run a stress test, fill the disk) and each rule fires with the right message.
4.  Phase D: Add history (week 4)
    ◦ Save one-minute averages and findings to SQLite; prune after 7 days.
    ◦ Add whyslowpc history to show when slowdowns happened and what caused them.
    ◦ Done when: the database stays under 10 MB after a week.
5.  Phase E: Connect the AI (weeks 5–6)
    ◦ Build the provider interface and the Claude, OpenAI and Ollama providers (details in the next section).
    ◦ Build the privacy filter and the --dry-run preview.
    ◦ Ship whyslowpc ask and whyslowpc config.
    ◦ Done when: the same snapshot gives a sensible diagnosis from at least two providers.
6.  Phase F: Run in the background (weeks 6–7)
    ◦ Add the watcher mode: sample continuously, notify when a warning lasts 3+ minutes, at most one notification every 15 minutes.
    ◦ Add whyslowpc service install/uninstall for each OS.
    ◦ Done when: after a reboot the watcher starts by itself and a forced slowdown triggers one notification.
7.  Phase G: Reports and polish (weeks 7–8)
    ◦ Add whyslowpc report (HTML and Markdown), clear error messages, and --json output for scripts.
    ◦ Write the README with a GIF demo, install steps and an FAQ on privacy.
8.  Phase H: Test, package and launch (weeks 9–10)
    ◦ Beta test with 5–10 friends on different machines; collect their reports.
    ◦ Publish to TestPyPI, then PyPI, and announce it (see the last section).
After launch, the alphabet keeps going: a system-tray icon, a one-click fix command with confirmation, and a small desktop app wrapper if users ask for it.
Connecting the AI
There are two ways to connect an AI, and the plan builds both. Mode 1 is for everyone. Mode 2 is for people who already use Claude or Codex as an assistant.
Mode 1: whyslowpc calls the AI (API key)
The user picks a provider once with whyslowpc config, and whyslowpc ask does the rest. A ChatGPT or Claude chat subscription does not include API access, so users need an API key from the provider's developer console, or they can use Ollama, which is free and local.
Provider
What the user needs
Good for
Claude (Anthropic)
API key from the Anthropic Console
Clear explanations, careful reasoning
OpenAI
API key from the OpenAI platform
Users already in the OpenAI ecosystem
Ollama (local)
Ollama installed plus a small model
Free, offline, nothing leaves the PC
Every provider uses the same small interface, so adding Gemini or another model later is one new file:
# ai/base.py
from typing import Protocol

class Provider(Protocol):
    name: str
    def diagnose(self, snapshot: dict, findings: list[dict]) -> str:
        """Return a plain-language diagnosis in Markdown."""
The model name is a setting, not hard-coded, because providers release new models often.
What gets sent. A compact JSON summary of about 2–4 KB, never raw logs:
{
  "os": "Windows 11 23H2", "cpu": "i5-1135G7, 4 cores", "ram_gb": 16,
  "uptime_days": 23, "power_mode": "battery_saver",
  "last_10_min": {"cpu_avg": 71, "ram_pct": 94, "disk_busy": 98, "temp_c": 91},
  "top_apps": [{"name": "Google Chrome", "cpu": 34, "ram_gb": 6.2, "procs": 38}],
  "findings": [{"cause": "memory_pressure", "severity": "critical"}]
}
The prompt (kept in ai/prompt.py):
You are a friendly PC technician. Using only the data below, explain why this computer is slow. List the top 3 causes from most to least likely, each with the evidence, a one-line explanation a non-expert understands, and one safe fix. If the data shows no real problem, say so. Never suggest deleting system files or disabling security software.
Cost control. One diagnosis is a few thousand tokens, which costs a fraction of a cent on small models. Add a daily cap in the config (default: 20 AI calls a day) and cache the answer if the snapshot has not changed.
Mode 2: Claude or Codex calls whyslowpc (MCP server)
The Model Context Protocol (MCP) lets AI assistants use local tools. Ship a small MCP server with pip install "whyslowpc[mcp]" that exposes three read-only tools: get_snapshot, get_findings and get_history. The user adds it to Claude Desktop, Claude Code or Codex, then simply asks: "Why is my PC slow?" The assistant calls the tools and explains, using the subscription they already have, with no separate API key.
This mode is the best answer to "connect it to Claude or Codex", and it is a strong resume point because MCP is a current, in-demand skill.
Packaging, publishing and background running
A PyPI package is the right first form. It is quick to ship, easy to update, and it shows real engineering skill. A desktop app can wrap the same core later.
pyproject.toml (the heart of the package)
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "whyslowpc"
version = "0.1.0"
description = "Find out why your PC is slow, explained in plain English, with optional AI."
readme = "README.md"
requires-python = ">=3.10"
license = "MIT"
dependencies = ["psutil", "typer", "rich", "platformdirs", "keyring", "desktop-notifier"]

[project.optional-dependencies]
claude = ["anthropic"]
openai = ["openai"]
mcp    = ["mcp"]
all    = ["anthropic", "openai", "mcp"]

[project.scripts]
whyslowpc = "whyslowpc.cli:app"
Publishing steps
1.  Create accounts on TestPyPI and PyPI, with two-factor login on.
2.  Build: python -m build creates a .whl and a .tar.gz in dist/.
3.  Test upload: twine upload -r testpypi dist/*, then install it in a fresh virtual environment and run whyslowpc scan.
4.  Real upload: set up Trusted Publishing on PyPI with GitHub Actions, so every tagged release (git tag v0.1.0) publishes by itself, with no password or token stored anywhere.
5.  Tell users to install with pipx install whyslowpc, which keeps it in its own environment and puts the command on their path.
Running in the background
whyslowpc service install registers the watcher to start at login, using each OS's own built-in tool, so nothing extra runs:
OS
Mechanism
What the command creates
Windows
Task Scheduler, "at log on" trigger
A task running pythonw -m whyslowpc watch (no console window)
macOS
launchd LaunchAgent
~/Library/LaunchAgents/com.whyslowpc.watch.plist
Linux
systemd user service
~/.config/systemd/user/whyslowpc.service
The watcher runs at low priority (psutil.Process().nice() set to below normal), so it steps aside whenever the user's real work needs the CPU. whyslowpc service uninstall removes everything it created.
Testing, risks and launch
How to test it
• Rule tests with recorded snapshots. Save real snapshots from slow machines as JSON in tests/fixtures/, then check that each rule fires correctly. This works on any CI machine without needing a slow PC.
• Make slowness on purpose. Use stress-ng (Linux/macOS) or a small Python CPU/RAM hog script to confirm alerts arrive within 3 minutes.
• Budget test. A CI job runs the watcher for 10 minutes and fails if average CPU goes above 0.5% or memory above 40 MB.
• AI tests without spending money. Mock the providers in unit tests; run a small real-API check by hand before each release.
• Cross-platform matrix. GitHub Actions on Windows, macOS and Ubuntu, Python 3.10 to 3.13.
Risks and how to handle them
Risk
Impact
What to do
The tool itself slows the PC
Users uninstall and leave bad reviews
Enforce the resource budget in CI; low process priority
Private data reaches the AI
Loss of trust
Redaction filter, --dry-run preview, Ollama option, no telemetry
Antivirus flags the background process
Install fails or gets quarantined
Use OS-native autostart only; no hidden processes; signed releases later
Temperature data missing on Windows
Thermal rule cannot run
Mark it "unknown" instead of guessing; optional LibreHardwareMonitor support later
AI gives wrong or risky advice
User harms their system
Prompt bans risky fixes; show rule-engine evidence next to the AI text
API costs surprise the user
Unexpected bills
Daily call cap, caching, and showing the estimated cost before each call
Launch checklist
[ ] README with a 20-second GIF, install line, example output and privacy FAQ
[ ] Version 0.1.0 on PyPI, installed and tested on all three OSes
[ ] Short blog post or video: "I built a tool that tells you why your PC is slow"
[ ] Post to r/Python, Hacker News (Show HN) and relevant Discord groups
[ ] Add it to your resume with numbers: install count, supported OSes, resource footprint, test coverage
[ ] Open GitHub issues labelled "good first issue" to invite contributors
Roadmap after 1.0
• System-tray icon showing a green, yellow or red health light
• A fix command that applies safe fixes with confirmation (close an app, empty temp files, switch power plan)
• Weekly health email or report
• A packaged desktop app (built with PyInstaller or Tauri) for people who do not use Python
• Fleet mode for IT teams: collect reports from several PCs into one dashboard
