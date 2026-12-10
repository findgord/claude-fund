# Step 0: set up the Linode server

About 45 minutes. Do the parts in order. Replace `<you>` with the username you want
on the server (e.g. `zmg`), `<ip>` with the Linode's IP address, and `<github-user>`
with your GitHub username.

---

## Part A: in your browser (before the server exists)

**A1. Anthropic API key** (Claude Console, platform.claude.com)
1. Create a workspace called `claude-fund` (keeps this server's spend separate).
2. Set a **monthly spend limit** on that workspace. Start small; you can raise it later.
3. Create an API key in that workspace named `claude-fund-linode`. Copy it somewhere
   safe for a few minutes. You'll paste it into the server in Part C.

**A2. GitHub**
Create a new **private** repository named `claude-fund`. Leave it completely empty:
no README, no .gitignore, no licence.

**A3. Linode** (cloud.linode.com → Create → Linode)

| Setting | Choose |
|---|---|
| Image | **Ubuntu 24.04 LTS** |
| Region | **Frankfurt, DE** (see the note below) |
| Plan | Shared CPU → **Linode 4 GB** (Dedicated 4 GB if you want steadier performance) |
| Label | `claude-fund` |
| Root password | a long random one; store it in your password manager |
| SSH keys | add your computer's public key (see below if you don't have one) |
| Backups | **on** |
| Firewall | create one: inbound policy **Drop**, one rule **Accept TCP 22**; outbound **Accept** |

Why Frankfurt: Bybit refuses connections from some countries, including the US,
Canada, Hong Kong and **Singapore**. Linode's Johannesburg location is a limited
"distributed" region that Akamai is retiring on 31 Dec 2026. The setup script's
first real check confirms Bybit answers from the server. If it fails, delete the
Linode and recreate it in **London** or **Amsterdam**.

*No SSH key yet?* On your computer, run `ssh-keygen -t ed25519` and press Enter through
the prompts. Your public key is in `~/.ssh/id_ed25519.pub` (on Windows:
`C:\Users\<name>\.ssh\id_ed25519.pub`). Paste its contents into the Linode form.

---

## Part B: run the setup script (your computer's terminal)

```bash
# B1. Upload the bundle (PowerShell on Windows works the same)
scp claude-fund-step0.tar.gz root@<ip>:/root/

# B2. Log in as root and unpack
ssh root@<ip>
tar -xzf /root/claude-fund-step0.tar.gz -C /root

# B3. Run the setup (asks you to choose a sudo password for <you>)
bash /root/claude-fund-step0/setup/bootstrap.sh <you>
```

The script prints PASS/FAIL lines at the end and shows a **deploy key**. Copy that key.

```bash
# B4. Still as root: put the plan and paper pages into the repo folder
cp -r /root/claude-fund-step0/docs /root/claude-fund-step0/setup /srv/claude-fund/
cp /root/claude-fund-step0/STEP0_RUNBOOK.md /srv/claude-fund/setup/
chown -R research:fund /srv/claude-fund
```

**B5. Keep the root window open.** In a **new** terminal window, check you can log in:

```bash
ssh <you>@<ip>
sudo whoami        # should print: root
```

Only close the root window once this works. From now on root can't log in over SSH.

---

## Part C: keys (logged in as `<you>`)

**C1. GitHub deploy key.** GitHub → `claude-fund` repo → Settings → Deploy keys →
Add deploy key. Paste the key from B3 and **tick "Allow write access"**.

**C2. Anthropic key.**
```bash
sudo nano /etc/claude-fund/research.env
# set:  ANTHROPIC_API_KEY=sk-ant-...      then Ctrl+O, Enter, Ctrl+X
```

---

## Part D: first commit and first Claude Code launch

```bash
sudo -iu research                 # become the research user; lands in /srv/claude-fund
git init
git remote add origin git@github.com:<github-user>/claude-fund.git
git add docs setup
git commit -m "Step 0: build plan, paper pages, server setup"
git push -u origin main

claude --version
claude                            # approve the API key when asked, then type /exit
```

---

## Part E: report back (approval gate)

Send me:
1. The PASS/FAIL block from the end of the setup script.
2. Confirmation that `git push` and `claude` both worked.

Once you approve Step 0, Step 1 starts. Paste the prompt in `docs/BUILD_PROMPT.md`
into Claude Code as the `research` user (`sudo -iu research`, then `claude`).

## If something goes wrong
- **Bybit check fails:** delete the Linode and recreate it in London or Amsterdam.
- **Locked out of SSH:** use the Linode web console (Linode → Launch LISH Console).
- **`claude` not found:** run `source ~/.bashrc` as research, or log out and back in.
