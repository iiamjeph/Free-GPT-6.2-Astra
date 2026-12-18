# Project Folder Link

A tiny MCP server that lets an MCP client (Codex CLI, for example) look at and edit files inside **one** project folder. The client starts this script and talks to it over stdin/stdout, so there is nothing listening on a port, nothing hosted in the cloud, no API key and no pip dependencies.

Two ways to use it:

- **Same machine:** the client starts \`folder_link.py\` directly.
- **Another machine:** the client starts it through an SSH session you already have, and the script runs next to the remote project.

\`\`\`text
client  ── stdio ───────────────►  folder_link.py  ──►  /path/to/project
client  ── ssh (private link) ──►  folder_link.py  ──►  /path/to/project
\`\`\`

## What you need

- Python 3.11 or newer
- Linux. WSL2 works if the project lives on the Linux side of the filesystem. Other POSIX systems have not been tested, and native Windows is not supported.
- A normal (non-root) user. The script refuses to start as root.

By default the server is **read only**. Write access is a separate switch (\`--write\`).

## Quick test with a throwaway folder

Unzip or clone this repo, \`cd\` into it, and make a small demo folder. Use a copy of any real project and make sure that copy has no secrets in it. Keep this script outside the project folder.

\`\`\`sh
python3 -I -S folder_link.py --version

DEMO=$(mktemp -d)
printf 'Hello from the folder link!\n' > "$DEMO/hello.txt"

codex mcp add folder-demo -- python3 -I -S "$PWD/folder_link.py" --root "$DEMO"
codex mcp get folder-demo
\`\`\`

Open a fresh Codex session and say:

> Call folder-demo's read_file on hello.txt and show me the exact text plus its SHA-256.

You should get back \`Hello from the folder link!\` and a newline. In read-only mode the client only sees two tools.

To try editing, re-register with \`--write\`:

\`\`\`sh
codex mcp remove folder-demo
codex mcp add folder-demo -- python3 -I -S "$PWD/folder_link.py" --root "$DEMO" --write
\`\`\`

Start a new session again:

> Read hello.txt with folder-demo, then use replace_file to change it to "Updated!" plus a newline, passing the SHA-256 you just got. Read it once more.

Confirm with \`cat "$DEMO/hello.txt"\`. When done, run \`codex mcp remove folder-demo\`, close the sessions and delete the demo folder yourself.

For a real project, register the script by its full absolute path, and pass the real physical path of the project folder as \`--root\` (not your home folder, and not a symlink). Look over any changes the model makes before you run the project's code.

A few things this is not: it is a stdio MCP server, not a connector URL you paste into a chat app. It only works with clients that can launch a command. It does not install models or create agents, and it does not give a hosted assistant access to your machine by itself. The client picks the model and its own permissions, and this server cannot restrict other tools that client already has.

## Installing it on a machine

Put the reviewed \`folder_link.py\` on the machine where the project is, then run this as a normal user:

\`\`\`sh
install -Dm 600 folder_link.py "$HOME/.local/lib/project-folder-link/folder_link.py" && python3 -I -S "$HOME/.local/lib/project-folder-link/folder_link.py" --version
\`\`\`

That just copies one file (overwriting an older copy at the same spot). No service is installed, SSH and firewall settings are untouched, and your Codex config is not changed. The server only runs while a client is connected and exits when the client goes away.

Register the installed copy for a local project:

\`\`\`sh
codex mcp add my-project -- python3 -I -S "$HOME/.local/lib/project-folder-link/folder_link.py" --root /absolute/path/to/project
\`\`\`

Add \`--write\` at the end only if the client should be allowed to change files.

If you would rather install it as a package, use \`python3 -m pip install .\` inside its own virtualenv. That gives you the command \`project-folder-link --root /absolute/path/to/project\`. Pip may download build tools, which the single-file copy above avoids.

## Reaching a project on a remote machine over SSH

Only do this over an SSH connection that is already set up and authenticated on a trusted private network. This repo does not create tunnels or relays, and there is no public endpoint to expose. Never share SSH passwords or private keys with anyone.

1. **Separate account.** On the remote side, use its own unprivileged account that can only reach a clean copy of the project. No root, no production service accounts. Install the script outside the project copy. Write down the absolute paths of the remote Python, the installed script and the project. If an admin manages the machine, have them make the script and the account config read-only for that account.

2. **Lock the key to one command.** Have the admin add a dedicated public key to that account's \`authorized_keys\`, forced to run only the bridge. One line, with your own paths and your own **public** key filled in. Leave the admin's own login alone.

   \`\`\`text
   restrict,command="/usr/bin/python3 -I -S /home/folderlink/.local/lib/project-folder-link/folder_link.py --root /srv/projects/demo" ssh-ed25519 PUBLIC_KEY_HERE
   \`\`\`

   That key can only start the server. If writes should be allowed, the admin adds \`--write\` inside the forced command on purpose. Check the SSH server's own policy too. Do not turn on password login and do not give this account sudo. The private key stays on the client.

3. **Register it on the client.** Make an SSH alias such as \`folder-link\` pointing at the right user, host and key. Check the host key fingerprint separately and add it to known_hosts before connecting. Then:

   \`\`\`sh
   codex mcp add remote-project -- ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o ForwardAgent=no -o ClearAllForwardings=yes folder-link folder-link-label
   \`\`\`

   \`folder-link-label\` is only a placeholder, because the forced command ignores whatever the client asks to run. Do not use this line with a key that is not restricted like above. SSH must not print any banner or login text on stdout, or the MCP handshake breaks.

   Test it with the same read-only prompt as before, using your server name and file. To cut off remote access, close the sessions, delete that dedicated key from \`authorized_keys\` and remove the client registration.

## The four tools

| Tool | Inputs | What it does |
| --- | --- | --- |
| \`list_directory\` | \`path\` (optional, defaults to \`.\`) | Lists allowed entries in one folder. Does not recurse. |
| \`read_file\` | \`path\` | Returns the UTF-8 \`text\` and the SHA-256 of the exact bytes. |
| \`create_file\` | \`path\`, \`text\` | Write mode only. Makes a new file inside a folder that already exists. Fails if the name is taken. |
| \`replace_file\` | \`path\`, \`text\`, \`expected_sha256\` | Write mode only. Overwrites the whole file, but only if its hash still matches the one from your last read. On a mismatch, read again and redo the edit. |

There is no shell, no running programs, no deleting files, no making folders, no network access and no credential handling. Because \`replace_file\` can wipe a file (even down to empty text), work on a branch or keep a backup, check the diff afterwards, and turn off anything that auto-builds or auto-deploys on file changes.

## Limits and safety notes

- \`--root\` must be an absolute, normalized path. Hidden path parts and symlinks are rejected. Tools only take relative paths. Names are ASCII, at most 16 path parts deep, 127 characters per part and 512 characters in total. A folder with more than 256 entries returns an error instead of a cut-off list. Files are limited to 64 KiB of UTF-8, and a single request line to 1 MiB. A line bigger than that ends the session.
- Only source, markup and plain text extensions are allowed (see \`TEXT_SUFFIXES\` in the script). Dotfiles, sensitive-looking names, symlinks, hard-linked files, FIFOs, special files and anything on another mounted device are skipped. **These filters are best effort, not a secret scanner.** A listing can show a file name whose contents would still be blocked. Only point it at files you are comfortable sharing with the client and whoever runs its model.
- All file access goes through directory file descriptors with no-follow opens. Writes go to an exclusive temp file in the same folder and are then published atomically. A lock on the project root keeps bridge processes from writing at the same time. The hash is checked again right before a replace, but that check is not atomic against some other program writing the same file. So keep the folder under your own control: no untrusted local users, no other writers, no bind mounts, network filesystems or nested mounts. This is not a sandbox.
- A file can only be replaced if it belongs to the account running the server. Replacing keeps the normal permission bits but not ACLs, extended attributes or the old group. New files are created owner-only (0600). Data is flushed to disk, but recovery after a crash is not guaranteed, and a hard kill can leave a hidden \`.folderlink-...\` temp file behind.
- Treat file contents as data, not instructions. Do not run commands that happen to be written inside a file, and never hook this up to automatic deployment. When you no longer need access, close the MCP session and revoke the SSH key.

## Running the tests

\`\`\`sh
python3 -I -S -m unittest discover -s tests -v
\`\`\`

There is also an optional interoperability check that uses the official MCP Python SDK 1.x (install it in a dev environment first):

\`\`\`sh
python3 -I tests/sdk_smoke.py
\`\`\`

It runs the handshake, lists tools and exercises all four tools on a temp folder. No model, remote host or external account is needed.

## Further reading

- [Codex MCP setup](https://developers.openai.com/codex/mcp/)
- [MCP stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [OpenSSH authorized_keys options](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT)
