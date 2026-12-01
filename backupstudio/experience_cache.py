"""Persistent public experience data. Never stores session or server identity."""
from pathlib import Path
import base64
import hashlib
import json
import time
from .storage import atomic_json


class ExperienceCache:
    def __init__(self, folder=None, hours=24):
        self.folder = Path(folder) if folder else None
        self.hours = hours
        self.memory = {}

    def key(self, kind, identity, language=""):
        return hashlib.sha256(f"{kind}:{identity}:{language}".encode()).hexdigest()

    def read(self, kind, identity, language="", allow_expired=False):
        key = self.key(kind, identity, language)
        data = self.memory.get(key)
        if data is None and self.folder:
            try:
                data = json.loads((self.folder / (key + '.json')).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return None
        if not isinstance(data, dict) or data.get('version') != 1:
            return None
        try:
            age = time.time() - float(data['fetched_at'])
            if age < 0 or (not allow_expired and age >= self.hours * 3600):
                return None
            if kind == 'place' and not str(data.get('universe_id', '')).isdigit():
                return None
            if kind == 'details' and (not isinstance(data.get('info'), dict) or
                    str(data['info'].get('universe_id')) != str(identity) or not data['info'].get('name')):
                return None
            return dict(data)
        except (TypeError, ValueError, KeyError):
            return None

    def write(self, kind, identity, language="", fetched_at=None, **values):
        key = self.key(kind, identity, language)
        data = dict(version=1, fetched_at=time.time() if fetched_at is None else fetched_at, **values)
        self.memory[key] = data
        while len(self.memory) > 128:
            self.memory.pop(next(iter(self.memory)))
        if self.folder:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                atomic_json(self.folder / (key + '.json'), data)
            except OSError:
                pass  # Cache failure must never discard a successful network result.
        return data

    def get_place(self, place):
        data = self.read('place', place)
        return data['universe_id'] if data else ''

    def put_place(self, place, universe):
        if str(place).isdigit() and str(universe).isdigit():
            self.write('place', place, universe_id=str(universe))

    def get_details(self, universe, language, allow_expired=False):
        data = self.read('details', universe, language, allow_expired)
        if data:
            try:
                data['image'] = base64.b64decode(data.get('image', ''), validate=True)
            except (ValueError, TypeError):
                return None
        return data

    def get_info(self, universe, language, allow_expired=False):
        data = self.read('info', universe, language, allow_expired)
        if not data:
            legacy = self.get_details(universe, language, allow_expired)
            if legacy:
                data = dict(info=legacy['info'], fetched_at=legacy['fetched_at'])
        if data and isinstance(data.get('info'), dict) and str(data['info'].get('universe_id')) == str(universe) and data['info'].get('name'):
            return data
        return None

    def put_info(self, universe, language, info, fetched_at=None):
        fields = ('universe_id', 'name', 'description', 'creator', 'root_place_id', 'icon_api')
        return self.write('info', universe, language, fetched_at=fetched_at,
                          info={key: info[key] for key in fields if key in info})

    def get_cover(self, universe, allow_expired=False, language=''):
        data = self.read('cover', universe, '', allow_expired)
        if not data:
            legacy = self.get_details(universe, language, allow_expired)
            if legacy and legacy.get('image'):
                return dict(image=legacy['image'], fetched_at=legacy['fetched_at'])
        if data:
            try:
                data['image'] = base64.b64decode(data['image'], validate=True)
            except (ValueError, TypeError, KeyError):
                return None
        return data

    def put_cover(self, universe, image, fetched_at=None):
        return self.write('cover', universe, fetched_at=fetched_at, image=base64.b64encode(image).decode('ascii'))

    def put_details(self, universe, language, info, image=b'', fetched_at=None):
        # Keep only shared public fields: never allow server/session fields into the cache.
        fields = ('universe_id', 'name', 'description', 'creator', 'root_place_id', 'icon_api')
        return self.write('details', universe, language, fetched_at=fetched_at,
                          info={key: info[key] for key in fields if key in info},
                          image=base64.b64encode(image).decode('ascii'))
