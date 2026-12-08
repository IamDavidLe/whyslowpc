# Let your AI assistant diagnose your PC

There are two ways to connect an AI to `whyslowpc`.

1. **`whyslowpc ask`** — whyslowpc calls a model with your own API key. See the README.
2. **The MCP server, below** — your assistant calls whyslowpc, using the subscription you
   already have. No API key, and nothing is billed per diagnosis.

With the second one set up, you ask your assistant *"why is my PC slow?"* in its own window and it
measures your machine itself.

## Install

```bash
pip install "whyslowpc[mcp]"
```

That adds a second command, `whyslowpc-mcp`, which speaks the Model Context Protocol over stdio.
You never run it by hand — your assistant starts it.

Find its full path, because the config files below need it:

```bash
which whyslowpc-mcp          # macOS, Linux
where whyslowpc-mcp          # Windows
```

## Claude Desktop

Edit `claude_desktop_config.json`:

- **macOS**: `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows**: `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "whyslowpc": {
      "command": "/full/path/to/whyslowpc-mcp"
    }
  }
}
```

Restart Claude Desktop. The three tools appear under the tools icon in the message box.

## Claude Code

From any directory:

```bash
claude mcp add whyslowpc -- /full/path/to/whyslowpc-mcp
```

Check it connected with `claude mcp list`, then ask "why is my PC slow?".

## Codex

Add to `~/.codex/config.toml`:

```toml
[mcp_servers.whyslowpc]
command = "/full/path/to/whyslowpc-mcp"
```

## The three tools

| Tool | What it does | Time |
| --- | --- | --- |
| `get_snapshot` | Current measurements, no diagnosis | ~10 s |
| `get_findings` | What the local rules concluded, plus the numbers behind it | ~30 s |
| `get_history` | When slowdowns happened in the last 7 days | instant |

They take a few seconds because they sample your machine live rather than reading a cached file.

## What the assistant can and cannot see

Every tool is **read-only**. There is no tool that stops a process, changes a setting, writes a
file, or alters your configuration — not hidden, not optional. The three above are all of them, and
each is marked read-only in the protocol so your assistant knows it too.

Every payload passes through the same privacy filter as `whyslowpc ask`, because an assistant is a
third party just as an API is:

**Never sent**: file paths, your username, process IDs, command-line arguments, drive and volume
names, timestamps, raw error text.

**Sent**: OS name and version, CPU model and core count, total RAM, uptime in days, power mode,
averaged CPU/memory/disk/network/temperature figures, up to five app names with their CPU and
memory totals, and the local findings.

To see exactly what your machine would send, run:

```bash
whyslowpc ask --dry-run
```

It prints the payload and sends nothing. The MCP tools use the same filter.

## If something is wrong

**The assistant does not list the tools.** Check the path is absolute and that
`whyslowpc-mcp --help` runs in your own shell. A relative path or a command that only exists inside
a virtual environment is the usual cause.

**`MCP support is not installed`.** You installed plain `whyslowpc`. Install
`whyslowpc[mcp]`.

**`get_history` says it is unavailable.** That build keeps no history yet. `get_findings` still
reports the machine's current state.

**A measurement comes back `null`.** It is genuinely unavailable on your platform — CPU temperature
and disk-busy time often are, especially on macOS. It does not mean zero, and a good assistant will
say "unknown" rather than assume.
