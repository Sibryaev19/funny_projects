"""Источник VK: трек, плейлист, своя или чужая библиотека."""

from __future__ import annotations

import getpass
import re
import time
from pathlib import Path
from typing import Callable

from core.config import Config
from core.models import ActionField, ActionSpec, Track

from .base import BaseSource

_TRACK_RE = re.compile(r"audio_?(-?\d+)_(\d+)", re.IGNORECASE)
_PLAIN_ID_RE = re.compile(r"^(-?\d+)_(\d+)$")
_PLAYLIST_RES = (
    re.compile(r"(?:playlist|album)[/=]?(-?\d+)_(\d+)(?:_([A-Za-z0-9_-]+))?", re.IGNORECASE),
    re.compile(r"audio_playlist(-?\d+)_(\d+)(?:_([A-Za-z0-9_-]+))?", re.IGNORECASE),
)
_VK_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def _parse_track_ref(raw: str) -> tuple[str, str]:
    value = (raw or "").strip()
    match = _TRACK_RE.search(value) or _PLAIN_ID_RE.match(value)
    if not match:
        raise ValueError(
            "Не удалось распознать ссылку/ID трека VK. "
            "Ожидается ссылка вида https://vk.com/audio-123_456 или ID 123_456"
        )
    return match.group(1), match.group(2)


def _parse_playlist_ref(raw: str) -> tuple[int, int, str]:
    value = (raw or "").strip()
    for pattern in _PLAYLIST_RES:
        match = pattern.search(value)
        if match:
            return int(match.group(1)), int(match.group(2)), match.group(3) or ""
    raise ValueError(
        "Не удалось распознать ссылку на плейлист VK. "
        "Ожидается ссылка вида https://vk.com/music/playlist/123_456_abcdef"
    )


def _song_to_track(song) -> Track:
    return Track(
        source="vk",
        artist=str(getattr(song, "artist", "") or ""),
        title=str(getattr(song, "title", "") or ""),
        duration=int(getattr(song, "duration", 0) or 0),
        source_id=f"{song.owner_id}_{song.track_id}",
        source_url="",
        thumbnail_url="",
        extra={
            "url": str(getattr(song, "url", "") or ""),
            "owner_id": str(song.owner_id),
            "track_id": str(song.track_id),
        },
    )


def authenticate_vk(
    config: Config,
    login: str,
    password: str,
    on_2fa: Callable[[], str] | None = None,
    on_captcha: Callable[[str], str] | None = None,
    log: Callable[[str], None] = print,
) -> str:
    from vkpymusic import TokenReceiver
    from vkpymusic.client import VkMobileClient

    if not login:
        raise ValueError("Не указан логин VK")
    if password is None or password == "":
        # У аккаунта без пароля VK требует SMS-код, пароль игнорируется.
        password = "__passwordless__"
    if on_2fa is None:
        on_2fa = lambda: input("Код подтверждения VK (из SMS): ").strip()
    if on_captcha is None:
        on_captcha = lambda url: input(f"Капча: {url}\nВведите текст с картинки: ").strip()

    receiver = TokenReceiver(login, password)
    if not receiver.auth(on_2fa=on_2fa, on_captcha=on_captcha):
        raise RuntimeError("Авторизация VK не удалась")
    token = receiver.get_token()
    if not token:
        raise RuntimeError("VK не вернул токен")
    config.update_system(
        {"VK_USER_AGENT": VkMobileClient.user_agent, "VK_TOKEN": token}
    )
    log("Токен VK сохранён в .env")
    return token


class VkSource(BaseSource):
    name = "vk"
    display_name = "VK"
    actions = {
        "track": ActionSpec(
            name="track",
            label="Трек по ссылке/ID",
            description="Скачать один трек VK",
            fields=[
                ActionField(
                    name="input",
                    label="Ссылка на трек или ID",
                    placeholder="https://vk.com/audio-123456_7890",
                )
            ],
        ),
        "playlist": ActionSpec(
            name="playlist",
            label="Плейлист",
            description="Скачать все доступные треки плейлиста VK",
            fields=[
                ActionField(
                    name="input",
                    label="Ссылка на плейлист",
                    placeholder="https://vk.com/music/playlist/123456_789_abcdef",
                )
            ],
        ),
        "library": ActionSpec(
            name="library",
            label="Библиотека",
            description="Своя библиотека (оставь поле пустым) или библиотека пользователя/сообщества",
            fields=[
                ActionField(
                    name="input",
                    label="Ссылка/ID пользователя или сообщества",
                    placeholder="https://vk.com/id123456 или пусто — своя",
                    required=False,
                )
            ],
        ),
    }

    # ---------------------------------------------------------------- helpers
    def status(self, config: Config) -> dict:
        if config.secret("VK_TOKEN"):
            return {"configured": True, "message": "Токен VK задан"}
        return {
            "configured": False,
            "message": "Нужна авторизация VK (python main.py auth vk)",
        }

    def _service(self, config: Config):
        from vkpymusic import Service
        from vkpymusic.client import VkMobileClient

        token = config.secret("VK_TOKEN")
        if not token:
            raise RuntimeError(
                "VK не настроен: выполните `python main.py auth vk` или задайте VK_TOKEN в .env"
            )
        user_agent = config.secret("VK_USER_AGENT") or VkMobileClient.user_agent
        return Service(user_agent, token)

    def _with_retries(self, fn, config: Config, log=None):
        from vkpymusic.vk_api import VkApiException

        retries = max(1, config.get_int("RETRIES", 3))
        delay = config.get_float("RETRY_DELAY", 3)
        last_exc: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                return fn()
            except VkApiException as exc:
                last_exc = exc
                if attempt >= retries:
                    raise
                if log:
                    log(f"  ошибка API VK: {exc}, повтор {attempt}/{retries - 1}...")
                time.sleep(delay)
        if last_exc:
            raise last_exc

    def _paginate(self, fetch, config: Config, log=None) -> list:
        seen: set[tuple[str, str]] = set()
        result = []
        offset = 0
        page = 100
        for _ in range(1000):
            batch = self._with_retries(lambda: fetch(page, offset), config, log)
            if not batch:
                break
            fresh = []
            for song in batch:
                key = (str(song.owner_id), str(song.track_id))
                if key not in seen:
                    seen.add(key)
                    fresh.append(song)
            if not fresh:
                break
            result.extend(fresh)
            offset += len(batch)
        return result

    def _resolve_owner_id(self, service, config: Config, raw: str) -> int:
        value = (raw or "").strip()
        if not value:
            return int(service.get_user_info().userid)
        if re.fullmatch(r"-?\d+", value):
            return int(value)
        match = re.search(
            r"(?:vk\.com|vk\.ru)/(?:m\.)?(id|club|public|group|event)(\d+)",
            value,
            re.IGNORECASE,
        )
        if match:
            kind = match.group(1).lower()
            number = int(match.group(2))
            return -number if kind in ("club", "public", "group", "event") else number
        match = re.match(r"^(id|club|public)(\d+)$", value, re.IGNORECASE)
        if match:
            kind = match.group(1).lower()
            number = int(match.group(2))
            return -number if kind in ("club", "public") else number

        username = value
        match = re.search(r"(?:vk\.com|vk\.ru)/(?:m\.)?([A-Za-z0-9_.]+)", value, re.IGNORECASE)
        if match:
            username = match.group(1)
        username = username.strip("/")
        if not username or username.lower() in (
            "music", "audio", "playlists", "feed", "friends", "photos", "video", "im"
        ):
            raise ValueError("Не удалось распознать пользователя/сообщество VK")

        from curl_cffi import requests as curl_requests

        response = curl_requests.get(
            "https://api.vk.com/method/utils.resolveScreenName",
            params={
                "screen_name": username,
                "access_token": config.secret("VK_TOKEN"),
                "v": "5.131",
            },
            timeout=20,
        )
        data = response.json()
        obj = data.get("response")
        if not obj:
            raise RuntimeError(
                f"Пользователь/сообщество VK {username!r} не найдено"
            )
        obj_id = int(obj["object_id"])
        if obj.get("type") in ("group", "page", "event"):
            return -obj_id
        return obj_id

    # ---------------------------------------------------------------- resolve
    def resolve(
        self,
        action: str,
        values: dict[str, str],
        config: Config,
        log: Callable[[str], None] | None = None,
    ) -> list[Track]:
        service = self._service(config)
        raw = (values.get("input") or "").strip()

        if action == "track":
            owner_id, track_id = _parse_track_ref(raw)
            songs = self._with_retries(
                lambda: service.get_songs_by_id([f"{owner_id}_{track_id}"]),
                config,
                log,
            )
            if not songs:
                raise RuntimeError("Трек VK не найден или недоступен")
            return [_song_to_track(s) for s in songs]

        if action == "playlist":
            owner_id, playlist_id, access_key = _parse_playlist_ref(raw)
            songs = self._paginate(
                lambda count, offset: service.get_songs_by_playlist_id(
                    owner_id,
                    playlist_id,
                    access_key,
                    count=count,
                    offset=offset,
                ),
                config,
                log,
            )
            return [_song_to_track(s) for s in songs]

        if action == "library":
            owner_id = self._resolve_owner_id(service, config, raw)
            songs = self._paginate(
                lambda count, offset: service.get_songs_by_userid(
                    owner_id, count=count, offset=offset
                ),
                config,
                log,
            )
            return [_song_to_track(s) for s in songs]

        raise ValueError(f"Неизвестное действие VK: {action}")

    # --------------------------------------------------------------- download
    def download_audio(
        self,
        track: Track,
        work_dir: Path,
        config: Config,
        log: Callable[[str], None] | None = None,
    ) -> Path:
        url = str(track.extra.get("url") or "")
        if not url:
            raise RuntimeError("Нет ссылки на аудио VK (трек скрыт или недоступен)")
        work_dir.mkdir(parents=True, exist_ok=True)
        dst = work_dir / "audio.mp3"

        if "m3u8" in url.lower():
            if log:
                log("    HLS-поток VK → mp3...")
            try:
                from vkpymusic.utils.m3u8converter import download_m3u8_as_mp3_pyav

                download_m3u8_as_mp3_pyav(url, str(dst))
                if dst.exists() and dst.stat().st_size > 0:
                    return dst
            except Exception:
                from core.audio import ffmpeg_exe
                import subprocess

                cmd = [
                    ffmpeg_exe(),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    url,
                    "-vn",
                    "-acodec",
                    "libmp3lame",
                    "-b:a",
                    f"{config.get_int('AUDIO_BITRATE', 320)}k",
                    str(dst),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True)
                if proc.returncode != 0 or not dst.exists():
                    raise RuntimeError(
                        "Не удалось скачать HLS-поток VK: "
                        + (proc.stderr or proc.stdout or "").strip()
                    )
                return dst

        from curl_cffi import requests as curl_requests

        response = curl_requests.get(
            url, timeout=60, headers={"User-Agent": _VK_UA}
        )
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
        content = response.content
        if not content:
            raise RuntimeError("Пустой ответ от VK")
        ctype = response.headers.get("content-type", "").lower()
        if (
            content[:3] == b"ID3"
            or content[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
            or "mpeg" in ctype
        ):
            dst = work_dir / "audio.mp3"
        else:
            dst = work_dir / "audio.bin"
        dst.write_bytes(content)
        return dst

    def auth_interactive(self, config: Config, log=print) -> None:
        log("Вход в VK (логин, пароль или SMS-код)")
        login = input("Логин VK (телефон или email): ").strip()
        password = getpass.getpass(
            "Пароль VK (если пароля нет — просто Enter, войдём по коду из SMS): "
        )
        authenticate_vk(config, login, password, log=log)
