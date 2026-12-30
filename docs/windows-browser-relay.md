# Sharing a Windows HITL Browse Session with Linux (DGX) Agents over SSH

A single `browse` browser extension can hold an active WebSocket to **one relay at
a time**. If a `browse` relay runs on the DGX (Linux), it claims the extension and
the Windows relay drops to `paired-offline`.

**Solution:** run `browse` and its relay only on Windows (`127.0.0.1:19988`), and
have every Linux AI agent (OpenCode on the DGX, Claude Code, etc.) launch
`browse.exe mcp` over passwordless SSH. Local and remote agents then share the
same Windows browser session and HITL browser MCP.

```text
DGX / Linux agent  ──SSH──┐
Windows agent      ───────┼──► browse.exe mcp ──► browse relay 127.0.0.1:19988
                          │                            ▲
                          └────────────────────────────┘ WebSocket
                                                Windows browser extension
```

---

## 1. Remove the competing Linux relay

On the **DGX / Linux** machine:

```bash
browse uninstall
```

This removes the local relay and stale local MCP entries so nothing else claims
the extension.

## 2. Install and start OpenSSH Server on Windows

In **PowerShell as Administrator** on the **Windows** machine:

```powershell
Get-WindowsCapability -Online | Where-Object Name -like 'OpenSSH*'
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0

Start-Service sshd
Set-Service -Name sshd -StartupType 'Automatic'
Get-Service sshd
```

If you connect by IP rather than hostname, find the Windows IPv4 address:

```powershell
(Get-NetIPAddress -AddressFamily IPv4 |
  Where-Object PrefixOrigin -ne 'WellKnown').IPAddress
```

## 3. Configure passwordless SSH key auth

On **Linux**, print the public key (generate one first if missing):

```bash
ssh-keygen -t ed25519   # only if ~/.ssh/id_ed25519.pub does not exist
cat ~/.ssh/id_ed25519.pub
```

On **Windows (Administrator PowerShell)**, append the full public key line to
`administrators_authorized_keys` and restrict its ACL:

```powershell
$pubKey = "ssh-ed25519 AAAA... <user>@<linux-host>"
$authKeys = "$env:ProgramData\ssh\administrators_authorized_keys"
Add-Content -Force -Path $authKeys -Value $pubKey
icacls.exe $authKeys /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F"
```

Back on **Linux**, accept the host key and verify non-interactive execution:

```bash
ssh -o StrictHostKeyChecking=accept-new -o BatchMode=yes \
  '<user>@<windows-host>' 'C:\Users\<user>\.local\bin\browse.exe status'
```

> Note: `sshd` on Windows uses the `administrators_authorized_keys` file only
> for accounts in the local Administrators group. The Windows account must be
> an admin, or you must configure per-user `~/.ssh/authorized_keys` instead.

## 4. Point the Windows extension at the local relay

1. Open the **Browse** extension options/popup in the Windows browser.
2. Under **Advanced**, set **Relay address** to `127.0.0.1:19988`.
3. Click **Connect**. If prompted for a pairing code, run `browse pair` in
   Windows PowerShell and enter the `XXXX-XXXX` code.
4. Verify from Linux that the extension is connected:

```bash
ssh -o BatchMode=yes '<user>@<windows-host>' \
  'C:\Users\<user>\.local\bin\browse.exe' status
```

Expect `Extension: connected` in the output.

## 5. Configure Linux AI agents to use Browse MCP over SSH

### OpenCode (`~/.config/opencode/opencode.jsonc`)

```jsonc
{
  "$schema": "https://opencode.ai",
  "websearch": false,
  "permissions": [
    { "action": "skill", "resource": "*", "effect": "allow" }
  ],
  "mcp": {
    "servers": {
      "browse": {
        "type": "local",
        "command": [
          "ssh",
          "-o", "BatchMode=yes",
          "<user>@<windows-host>",
          "C:\\Users\\<user>\\.local\\bin\\browse.exe",
          "mcp"
        ],
        "timeout": { "startup": 15000 }
      }
    }
  }
}
```

### Claude Code (`~/.claude.json`), Kilo Code (`~/.config/kilo/kilo.json`), Pi (`~/.pi/agent/mcp.json`)

```json
{
  "mcpServers": {
    "browse": {
      "command": "ssh",
      "args": [
        "-o", "BatchMode=yes",
        "<user>@<windows-host>",
        "C:\\Users\\<user>\\.local\\bin\\browse.exe",
        "mcp"
      ]
    }
  }
}
```

### GitHub Copilot CLI (`~/.copilot/mcp-config.json`)

```json
{
  "mcpServers": {
    "browse": {
      "type": "local",
      "command": "ssh",
      "args": [
        "-o", "BatchMode=yes",
        "<user>@<windows-host>",
        "C:\\Users\\<user>\\.local\\bin\\browse.exe",
        "mcp"
      ]
    }
  }
}
```

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `paired-offline` in the Windows extension | Another relay (usually on Linux) still holds the extension. Run `browse uninstall` on Linux, set relay address to `127.0.0.1:19988`, and reconnect. |
| `Permission denied (publickey)` over SSH | Verify the Windows account is in Administrators, the key is in `$env:ProgramData\ssh\administrators_authorized_keys`, and the ACL grants only `Administrators:F` and `SYSTEM:F`. |
| SSH prompts for a password | `BatchMode=yes` failed to find a usable key; check `~/.ssh/id_ed25519.pub` was copied verbatim, including the `ssh-ed25519` prefix. |
| MCP server fails to start in the agent | Confirm the quoted Windows path to `browse.exe` resolves under the SSH user, and that `ssh ... browse.exe status` succeeds interactively first. |
| HITL actions hang or time out | Raise `timeout.startup` and check `browse.exe status` on Windows for `Extension: connected`. |

## Security notes

- SSH is the only authentication boundary for remote agents; keep `BatchMode=yes`
  so a failed key never blocks an agent waiting on a password prompt.
- The Windows account running `browse.exe` has full access to that user's browser
  session, including logged-in sites. Restrict the SSH key to a dedicated Windows
  account if agents should not share the operator's personal profile.
- No `browse` relay is exposed on the LAN; the extension talks only to
  `127.0.0.1:19988` on Windows, and remote agents reach it through SSH.
