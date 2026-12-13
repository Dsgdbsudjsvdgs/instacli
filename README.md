# InstaCLI

[Português (Brasil)](README.pt-BR.md) · [Releases](../../releases)

Read your Instagram inbox from a Linux terminal, keep a small local index and search it offline. The Linux x86-64 release bundles the Python runtime into **one executable**. It does not bundle Chrome, log you in or reply automatically. This is an unofficial client of Instagram Web, not a Meta API product.

## Install and connect

Download `instacli-linux-x86_64` and `SHA256SUMS` from the same release. In the download directory:

```sh
sha256sum -c SHA256SUMS
sudo install -Dm755 instacli-linux-x86_64 /usr/local/libexec/instacli
sudo ln -s /usr/local/libexec/instacli /usr/local/bin/instacli
instacli --version
```

If the link already exists, inspect it first instead of overwriting a local integration. Start Chrome as your **regular desktop user** with a dedicated profile, then sign in manually at Instagram:

```sh
google-chrome --user-data-dir="$HOME/.config/instacli-chrome" \
  --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222
instacli doctor
instacli session status
```

`doctor` checks Chrome reachability and optional media tools; `session status` checks the inbox. Never expose port 9222 to a network or untrusted local users: access to the debugger is effectively access to the signed-in browser. Keep the Chrome profile, runtime cache and message database private.

## First search

```sh
instacli inbox --limit 5 --json
instacli read THREAD_ID --limit 10 --json
instacli sync THREAD_ID --limit 20
instacli --read-only messages search 'meeting' --thread THREAD_ID
```

Replace `THREAD_ID` with the exact ID printed by `inbox`. `read` does not request a read receipt by default; `--mark-seen` does. `sync-recent` reads at most five recent threads and indexes at most twenty records per thread. Repeating it updates existing IDs, so its counts are **records processed**, not necessarily new messages. This is not a full archive, deletion mirror or real-time subscription.

## Activity status

```sh
instacli activity-status status   # read current visibility
instacli activity-status on       # show activity
instacli activity-status off      # hide activity
```

`on`/`off` change the signed-in account's Instagram privacy setting. When off, you also cannot see others' activity status. The command opens a temporary background tab, requires Instagram Web in English or Brazilian Portuguese, and checks persistence by reloading. Instagram can change its interface; if verification fails, inspect the setting before retrying. The `status` action is also allowed in `--read-only` mode.

## Run periodically with systemd

From the source checkout, after installing the executable under `/usr/local/libexec`:

```sh
sudo install -m644 systemd/instacli-sync.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start instacli-sync.service
sudo journalctl -u instacli-sync.service -n 10
sudo systemctl enable --now instacli-sync.timer
systemctl list-timers instacli-sync.timer
```

The timer triggers after boot and ten minutes after each run completes. A successful **oneshot** service becomes `inactive (dead)`; the **timer** should remain active. It uses a dynamic service account and a private database, separate from your interactive index. To search the daemon's index without changing permissions:

```sh
sudo env INSTACLI_STORE_DIR=/var/lib/instacli/store /usr/local/libexec/instacli --read-only messages search 'meeting'
```

## Operations and limits

- `--read-only` (or `INSTACLI_READONLY=1`) permits `doctor` and offline `messages search`. Sync writes SQLite and is intentionally blocked in this mode.
- `send THREAD_ID --text '…'` sends a real DM; opening a thread to send can mark it seen. `send-mim` supports split text. Do not retry uncertain delivery without checking the conversation. Quoted `reply` is disabled because the backend cannot reliably verify the target.
- `INSTACLI_RUNTIME_DIR` defaults to `~/.local/state/instacli`; `INSTACLI_STORE_DIR` defaults to that runtime directory. Use separate state directories **and browser profiles** for different accounts. Do not commit or share these directories.
- `media` is experimental. It needs `ffmpeg`/`ffprobe` for video; `INSTACLI_VISION_CMD` optionally names a trusted executable that receives `--prompt TEXT IMAGE_PATH`. Check its privacy policy before giving it DM media.
- If Chrome is unavailable, check the loopback debugging endpoint; if authentication fails, sign in manually. If the website changes its query format or rate-limits requests, stop the timer and inspect the service log rather than polling faster.

## Build or remove

On Linux with Python 3.10+, in a clean source checkout:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-build.txt
.venv/bin/pyinstaller --clean --noconfirm instacli.spec
./dist/instacli --version
```

To stop background work: `sudo systemctl disable --now instacli-sync.timer` and `sudo systemctl stop instacli-sync.service`. Remove the two installed units and run `sudo systemctl daemon-reload` to uninstall them. This leaves `/var/lib/instacli` and your Chrome profile intact; they contain private account data.
