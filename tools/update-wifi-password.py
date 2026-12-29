#!/usr/bin/env python3
"""Set the Wi-Fi network on the oven clock's microSD card.

  python3 tools/update-wifi-password.py --check       list saved networks, change nothing
  python3 tools/update-wifi-password.py               new password for the one saved network
  python3 tools/update-wifi-password.py --ssid NEW --remove OLD
                                                      switch networks

It backs up the card's file first and saves the network at the top of the list.
The password is typed at a hidden prompt and never printed. The file format is
the one in firmware/src/network/WifiCredentialStore.cpp.
"""
import argparse
import datetime
import getpass
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

KEY = bytes([0x50, 0x61, 0x70, 0x79, 0x72, 0x69, 0x78])
VERSION = 1
MAX_NETWORKS = 8


def xor(data):
    return bytes(b ^ KEY[i % len(KEY)] for i, b in enumerate(data))


def parse(raw):
    if len(raw) < 2 or raw[0] != VERSION:
        raise ValueError("not a version 1 wifi.bin")
    pos, nets = 2, []

    def field(limit):
        nonlocal pos
        if pos >= len(raw):
            raise ValueError("file is cut short")
        size = raw[pos]
        data = raw[pos + 1:pos + 1 + size]
        if size > limit or len(data) != size:
            raise ValueError("bad field length")
        pos += 1 + size
        return data

    for _ in range(raw[1]):
        ssid = field(32)
        nets.append((ssid, xor(field(64))))
    if pos != len(raw):
        raise ValueError("unexpected extra data")
    return nets


def build(nets):
    out = bytearray([VERSION, len(nets)])
    for ssid, password in nets:
        out += bytes([len(ssid)]) + ssid + bytes([len(password)]) + xor(password)
    return bytes(out)


def find_card(given):
    roots = [Path(given)] if given else sorted(Path("/Volumes").iterdir())
    cards = []
    for root in roots:
        try:
            if (root / ".papyrix/wifi.bin").is_file():
                cards.append(root)
        except OSError:
            pass
    if len(cards) != 1:
        sys.exit(f"Found {len(cards)} clock cards, need exactly 1. Is the microSD card in the Mac?")
    return cards[0]


def ask_password(ssid):
    if not sys.stdin.isatty():
        sys.exit("Run this in a terminal, so the password can be typed hidden.")
    first = getpass.getpass(f"Password for {ssid} (hidden): ")
    if not 8 <= len(first) <= 63 or not all(32 <= ord(c) <= 126 for c in first):
        sys.exit("Needs 8 to 63 plain characters. Nothing changed.")
    if getpass.getpass("Type it again: ") != first:
        sys.exit("They don't match. Nothing changed.")
    return first.encode()


def main():
    ap = argparse.ArgumentParser(description="Set the Wi-Fi network on the oven clock's card.")
    ap.add_argument("--check", action="store_true", help="only list what's saved")
    ap.add_argument("--ssid", help="network to save (default: the only one on the card)")
    ap.add_argument("--remove", help="network to take off the card")
    ap.add_argument("--card", help="card path, if it isn't found on its own")
    ap.add_argument("--backup-root", default=str(Path.home() / "Backups/oven-clock"))
    args = ap.parse_args()

    card = find_card(args.card)
    wifi = card / ".papyrix/wifi.bin"
    raw = wifi.read_bytes()
    try:
        nets = parse(raw)
    except ValueError as err:
        sys.exit(f"Can't read {wifi}: {err}. Nothing changed.")
    print(f"Card: {card}")
    print("Saved networks:", ", ".join(s.decode("utf-8", "replace") for s, _ in nets) or "none")
    hook = card / ".papyrix/apps/homeassistant.txt"
    if hook.is_file():
        # Host only: the rest of the address is a secret webhook ID.
        print("Battery reports go to:", urlsplit(hook.read_text().strip()).netloc or "unreadable address")
    else:
        print("Battery reports: off (no homeassistant.txt)")
    if args.check:
        return

    if args.ssid:
        target = args.ssid.encode()
    elif len(nets) == 1:
        target = nets[0][0]
    else:
        sys.exit("Say which network with --ssid. Nothing changed.")
    name = target.decode("utf-8", "replace")
    drop = {target, (args.remove or "").encode()}
    keep = [(s, p) for s, p in nets if s not in drop]
    if not 1 <= len(target) <= 32 or len(keep) + 1 > MAX_NETWORKS:
        sys.exit("Bad network name, or too many saved networks. Nothing changed.")

    print(f'This saves "{name}"' + (f' and removes "{args.remove}".' if args.remove else "."))
    password = ask_password(name)
    # The clock tries networks in order, with 15 seconds in all, so this one goes first.
    new = build([(target, password)] + keep)

    now = datetime.datetime.now()
    folder = Path(args.backup_root) / f"{now:%Y-%m-%d}-wifi-password"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    saved = folder / f"wifi-{now:%H%M%S}.bin"
    shutil.copyfile(wifi, saved)
    os.chmod(saved, 0o600)
    if saved.read_bytes() != raw:
        sys.exit("The backup doesn't match the card. Nothing changed.")
    (folder / "README.txt").write_text(
        "Oven clock microSD /.papyrix/wifi.bin before changing its Wi-Fi networks.\n"
        "Holds old Wi-Fi passwords, barely scrambled. Made by tools/update-wifi-password.py.\n")

    tmp = wifi.with_name("wifi.bin.new")
    with open(tmp, "wb") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, wifi)
    if wifi.read_bytes() != new:
        sys.exit(f"The card didn't save correctly. Restore {saved} to {wifi}.")
    print("Saved networks now:", ", ".join(s.decode("utf-8", "replace") for s, _ in parse(new)))
    print(f"Backup: {saved}")
    print("Eject the card before taking it out.")


if __name__ == "__main__":
    main()
