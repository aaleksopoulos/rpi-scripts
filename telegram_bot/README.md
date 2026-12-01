# Wake-on-LAN Telegram bot

Send `/wake` to the bot and the Pi sends a Wake-on-LAN magic packet to your PC. The bot can also control the [RGB Xmas Tree](../xmas_tree/) with `/tree`. Only the Telegram user set in `USER_ID` can use these commands; anyone else gets a refusal. The bot uses polling, so you don't need to open any ports on your router.

The bot's replies are in Greek; edit the strings in `rpi_wol.py` to change them.

For installing it (venv, requirements, `.env`), see the [general setup](../README.md#general-setup).

## Commands

| Command | Action |
| --- | --- |
| `/start` | Short greeting |
| `/wake` | Sends the magic packet (authorised user only) |
| `/tree` | Shows what the Xmas tree is playing (authorised user only, like the commands below) |
| `/tree MODE [brightness] [seconds]` | Changes the effect, e.g. `/tree aurora 0.2` or `/tree classic,candle - 60` (`-` keeps each effect's default brightness) |
| `/tree off` | Turns the tree off |
| `/tree auto` | Goes back to the tree's schedule |
| `/tree help` | Short help |

## Configuration (`.env`)

| Variable | Description |
| --- | --- |
| `API_TOKEN` | Bot token from [@BotFather](https://t.me/BotFather) |
| `USER_ID` | Your numeric Telegram user ID |
| `PC_MAC` | MAC address of the PC to wake, e.g. `AA:BB:CC:DD:EE:FF` |
| `XMAS_URL` | Optional. Where the Xmas tree's control API listens. Default: `http://127.0.0.1:8765` |

To find your user ID, start the bot with `USER_ID=0` and send it `/wake`. The bot prints `user_id <number>`; put that number in `.env` and restart the bot.

## Requirements for Wake-on-LAN

- Wake-on-LAN is enabled in the PC's BIOS/UEFI and in its network adapter settings.
- The PC is connected by Ethernet, on the same network as the Pi.
- The packet is broadcast to `255.255.255.255`, port 9.

## Controlling the Xmas tree

`/tree` talks to `xmas_tree.py`, which must be running as a service with `--listen` (see the [Xmas tree README](../xmas_tree/README.md)).

- **Tree on the same Pi as the bot:** nothing to configure.
- **Tree on another Pi:** start the tree with `--listen 0.0.0.0:8765` and set `XMAS_URL=http://<tree-pi-name-or-ip>:8765` in the bot's `.env`. Anyone on your local network can then control the tree's lights, so don't forward that port on your router.

If the tree service isn't running, `/tree` replies that the tree is not responding; the rest of the bot keeps working.

## Running it

```bash
venv/bin/python rpi_wol.py
```

To keep it running and start it at boot, use a systemd service. Create `/etc/systemd/system/wol-bot.service`, adjusting the user and paths:

```ini
[Unit]
Description=Wake-on-LAN Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/telegram_bot
ExecStart=/home/pi/telegram_bot/venv/bin/python rpi_wol.py
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now wol-bot
journalctl -u wol-bot -f      # follow the logs
```
