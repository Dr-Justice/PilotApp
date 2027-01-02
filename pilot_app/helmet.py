"""Local-only helmet observations from the active Star Citizen build."""
import os
import re
import threading
from pathlib import Path

import psutil

HANDLE = re.compile(rb'Handle\[([\w-]{2,32})\]|nickname="([\w-]{2,32})"')
ATTACH = re.compile(
    rb'<AttachmentReceived> Player\[([^\]]+)\] Attachment\[[^,\]]+, '
    rb'(\w+), (\d+)\].*?Port\[(\w+)\]'
)
STORE = re.compile(rb"<StoreItem> Request\[\d+\] store '[^']*' \[(\d+)\]")


class HelmetState:
    def __init__(self):
        self.handle = self.item = self.equipped = None

    def feed(self, line):
        if b'Handle[' in line or b'nickname="' in line:
            match = HANDLE.search(line)
            if match:
                handle = (match[1] or match[2]).lower()
                if handle != self.handle:
                    self.handle = handle
                    self.item = self.equipped = None
        if not self.handle:
            return
        if b'<AttachmentReceived>' in line:
            match = ATTACH.search(line)
            if not match or match[1].lower() != self.handle:
                return
            _, cls, item, port = match.groups()
            if port == b'Body_ItemPort':
                self.item = self.equipped = None
            elif port == b'Armor_Helmet':
                # The inventory UI can attach a temporary placeholder after storage.
                if cls == b'Default' and b'Attachment[Inventory_LocalAttach_Item,' in line:
                    return
                if cls == b'Default' or int(item) == 0:
                    self.item = self.equipped = None
                else:
                    self.item, self.equipped = item, True
            elif item == self.item:
                # An unfamiliar location cannot confirm either state.
                self.equipped = False if port.startswith(
                    (b'helmethook', b'weapon_attach_hand')) else None
        elif self.item and b'<StoreItem>' in line:
            match = STORE.search(line)
            if match and match[1] == self.item:
                self.equipped = False


def active_game():
    """Avoid guessing between installed builds or reading an old session."""
    games = []
    for process in psutil.process_iter(['name']):
        if (process.info['name'] or '').lower() != 'starcitizen.exe':
            continue
        try:
            exe = Path(process.exe())
            if exe.name.lower() != 'starcitizen.exe' or exe.parent.name.lower() != 'bin64':
                return None
            games.append((exe.parent.parent / 'Game.log', process.create_time()))
        except psutil.Error:
            return None
    return games[0] if len(games) == 1 else None


class HelmetLog:
    def __init__(self):
        self.source = None
        self.offset = 0
        self.tail = b''
        self.state = HelmetState()

    def read(self, path, started):
        with path.open('rb') as stream:
            stat = os.fstat(stream.fileno())
            if stat.st_mtime < started:
                self.source = None
                return None
            source = (path, started, stat.st_dev, stat.st_ino)
            # Also detect a truncate/rewrite that already grew past our cursor.
            stream.seek(self.offset - len(self.tail))
            if source != self.source or stream.read(len(self.tail)) != self.tail:
                self.state = HelmetState()
                self.offset = 0
                self.tail = b''
                self.source = source
            stream.seek(self.offset)
            # Read only through the size observed at the start of this poll.
            # Leave an unfinished line for the next poll, including its prefix.
            while self.offset < stat.st_size:
                line = stream.readline(stat.st_size - self.offset)
                if not line.endswith(b'\n'):
                    break
                self.state.feed(line)
                self.offset += len(line)
                self.tail = line[-128:]
            return self.state.equipped


class HelmetMonitor:
    """One worker per in-game session. Only the UI thread touches Tk."""
    def __init__(self):
        self.equipped = None
        self.stop = threading.Event()
        threading.Thread(target=self._run, daemon=True, name='helmet-log').start()

    def _run(self):
        reader = HelmetLog()
        while not self.stop.is_set():
            try:
                game = active_game()
                self.equipped = reader.read(*game) if game else None
                if not game:
                    reader = HelmetLog()
            except (OSError, ValueError, psutil.Error):
                self.equipped = None
                reader = HelmetLog()
            self.stop.wait(0.5)
