---
layout: post
title: "How I Set Up SSH Access to My Azure VM and Connected It to VS Code"
date: 2026-02-28
categories: [devops, learning-journal]
tags: [ssh, azure, vscode, remote-development, linux, cloud]
summary: "Walked through why SSH keys matter, how Azure auth works, and wired up VS Code Remote SSH so I can develop directly on my cloud VM."
draft: true
---

# How I Set Up SSH Access to My Azure VM and Connected It to VS Code

## Context

I've been building CAMS — a campus activity management system — and at this point I have an Azure VM running at `52.184.81.146`. I want to be able to SSH into it from my local Linux machine and also open it in VS Code so I can code on it directly without having to copy files around.

This sounds simple but I ran into a key mismatch problem that taught me a lot about how SSH actually works.

---

## Problem (First Principles)

### What is SSH actually doing?

SSH (Secure Shell) uses **public-key cryptography** to authenticate you without a password.

Here's the core idea:
- You have **two keys**: a private key (stays on your machine, never shared) and a public key (placed on the server)
- When you try to connect, the server challenges your client to prove it holds the private key
- Your client signs that challenge with the private key
- The server verifies the signature using the public key it has on file
- If it matches → you're in, no password needed

The public key lives in a file on the server at:
```
~/.ssh/authorized_keys
```

**The root cause of my problem:** my local machine had an `id_ed25519` key pair, but my Azure VM had never been told about it. Nobody had ever put my public key into `authorized_keys` on that server. So every SSH attempt got rejected — the server said "I don't know you."

---

## What I Changed

### 1. Tested the connection first

I ran:
```bash
ssh -i ~/.ssh/id_ed25519 -o BatchMode=yes chandra@52.184.81.146 "echo connected"
```

Output:
```
Permission denied (publickey,password).
```

That confirmed: connection reaches the server, but auth fails. It's not a firewall or port issue — it's a key issue.

### 2. Tried common Azure usernames

Azure VMs default to `azureuser` as the username, not the name you give the VM. I tried `azureuser`, `ubuntu`, `admin` — all failed. This means either the username is unusual, or more importantly, **no key from this machine is registered on the VM at all**.

### 3. Created an SSH config file

SSH config (`~/.ssh/config`) is a file that lets you give short aliases to SSH destinations, set the key to use, and set keep-alive options. Without it, you'd have to type the full command every time.

I created it with:

```
Host azure-cams
    HostName 52.184.81.146
    User chandra
    IdentityFile ~/.ssh/id_ed25519
    Port 22
    ServerAliveInterval 60
    ServerAliveCountMax 3
```

**What each line does:**
- `Host azure-cams` — the alias I'll type: `ssh azure-cams`
- `HostName` — the actual IP
- `User` — the Linux username on the VM
- `IdentityFile` — which private key to use for auth
- `ServerAliveInterval 60` — every 60 seconds, send a keepalive ping so the connection doesn't drop when idle
- `ServerAliveCountMax 3` — if 3 pings go unanswered, disconnect cleanly

Then set correct permissions:
```bash
chmod 600 ~/.ssh/config
```

SSH refuses to use config/key files if they're readable by others. `600` means only the owner can read and write.

### 4. Fixed the actual auth problem via Azure Portal

Since I can't SSH in yet, I can't manually edit `authorized_keys`. Azure provides a recovery tool for exactly this: **Reset password** → **Reset SSH public key** in the VM's portal page.

Despite the scary name, this just injects your public key into `~/.ssh/authorized_keys` on the VM. Nothing else changes.

Steps:
1. Portal → VM → Help → Reset password
2. Mode: **Reset SSH public key**
3. Username: `chandra`
4. Paste the output of `cat ~/.ssh/id_ed25519.pub`
5. Click Update

---

## Trade-offs

**Why not use a password instead of keys?**

Password auth is off by default on Azure VMs for a reason. Password-based SSH is vulnerable to brute-force attacks — bots scan the internet constantly trying common passwords on port 22. Key-based auth is immune to this because even if someone finds your IP and port, they'd need the private key file, not just a guessable string.

**Why `ed25519` key type?**

`ed25519` is a modern elliptic-curve key. It's shorter, faster, and considered more secure than the older `RSA 2048` or `RSA 4096`. If you're generating a new key in 2025+, `ed25519` is the right choice.

**Why an SSH alias instead of the raw IP?**

IPs can change (especially if you stop/start a VM on a basic Azure plan). When it changes, I update one line in `~/.ssh/config` and everything else — VS Code, terminal commands, scripts — keeps working.

---

## VS Code Remote SSH Setup

VS Code has a first-class extension for this: **Remote - SSH** (already installed).

Once SSH config is working:
1. `Ctrl+Shift+P` → `Remote-SSH: Connect to Host`
2. Select `azure-cams`
3. VS Code opens a new window that is fully running on the VM

What this means practically:
- The file explorer shows the VM's filesystem
- The integrated terminal is a shell on the VM
- Extensions install on the VM (so Python, linting, etc. runs remotely)
- You edit files directly on the server — no syncing, no copying

This is huge for a project like CAMS where the staging environment lives on that VM.

---

## Validation

After adding the key via Azure Portal, the test command should work:
```bash
ssh azure-cams "echo connected && whoami"
```

Expected output:
```
connected
chandra
```

---

## What I Learned

- **SSH auth failure ≠ network failure.** "Permission denied (publickey)" means the connection succeeded but the server doesn't recognize your key. A network/firewall problem would look different (timeout, refused).
- **Azure VM usernames matter.** The username on the VM is set at creation time. Azure doesn't let you SSH in as root by default, and the username isn't necessarily your Azure account name.
- **SSH config is underrated.** Most beginners just type full commands. The config file is the proper way to handle multiple servers — it's cleaner, scriptable, and VS Code reads it automatically.
- **Azure's "Reset password" is your lifeline.** If you ever get locked out of a VM (wrong key, forgotten username), this portal tool lets you recover without destroying the VM.

---

## Next Step

- [ ] Verify connection works after Azure Portal key reset
- [ ] Set up the staging environment on the VM (`.env.staging`, Docker Compose)
- [ ] Consider adding a second key for team access or CI/CD pipelines later
- [ ] Optionally: set up a static IP on the VM so the IP never changes

---

*Manual polish checklist:*
- *Add the actual connection output once you test it*
- *Adjust username if Azure used something other than `chandra`*
- *Add a screenshot of the Azure Portal "Reset password" step if posting publicly*
