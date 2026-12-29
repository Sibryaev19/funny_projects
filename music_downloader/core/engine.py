"""Оркестратор скачивания: resolve → download → mp3/теги → манифесты."""

from __future__ import annotations

import random
import shutil
import time
import uuid
from pathlib import Path
from typing import Callable

from sources.registry import get_source

from . import library, manifests
from .audio import convert_to_mp3, ensure_jpeg, get_duration, write_tags
from .config import Config
from .naming import filename_for


def _fmt_duration(seconds: float) -> str:
    total = int(round(seconds or 0))
    mm, ss = divmod(total, 60)
    return f"{mm}:{ss:02d}"


def run_task(
    source_name: str,
    action: str,
    values: dict[str, str],
    config: Config,
    log: Callable[[str], None] = print,
) -> dict:
    source = get_source(source_name)
    status = source.status(config)
    if not status.get("configured"):
        raise RuntimeError(status.get("message") or f"Источник {source.display_name} не настроен")

    input_value = (values.get("input") or "").strip()
    manual = (values.get("filename") or "").strip() or None
    log(f"Источник: {source.display_name} · действие: {action}")

    tracks = source.resolve(action, values, config, log=log)
    total = len(tracks)
    if not total:
        log("Треки не найдены")
        return {
            "total": 0,
            "downloaded": [],
            "skipped": [],
            "failed": [],
            "files": [],
        }
    log(f"Найдено треков: {total}")

    music_dir = config.music_dir
    music_dir.mkdir(parents=True, exist_ok=True)
    overwrite = config.get_bool("OVERWRITE", False)
    retries = max(1, config.get_int("RETRIES", 3))
    bitrate = config.get_int("AUDIO_BITRATE", 320)

    use_job_manifest = action != "track" or total > 1
    job_file: Path | None = None
    job_data: dict | None = None
    if use_job_manifest:
        entries = [
            {
                "n": i,
                "artist": t.artist,
                "title": t.title,
                "duration": t.duration,
                "source_id": t.source_id,
                "status": "pending",
                "file": None,
                "error": None,
            }
            for i, t in enumerate(tracks, start=1)
        ]
        job_file, job_data = manifests.create_job(
            config.state_dir, source_name, action, input_value, entries
        )

    downloaded: list[str] = []
    skipped: list[str] = []
    failed: list[tuple[str, str]] = []
    files: list[str] = []
    consecutive_ok = 0
    manual_warned = False

    for idx, track in enumerate(tracks, start=1):
        track_manual = manual if total == 1 else None
        if manual and total > 1 and not manual_warned:
            log("Внимание: ручное имя файла применяется только для одного трека — игнорирую")
            manual_warned = True
        fname = filename_for(track, track_manual)
        dest = music_dir / fname
        name_label = f"{track.artist} — {track.title}".strip(" —")
        label = f"[{idx:>3}/{total}] {name_label}"

        if dest.exists() and not overwrite:
            skipped.append(fname)
            log(f"{label} — уже есть, пропускаю")
            if job_data is not None and job_file is not None:
                manifests.update_track(job_file, job_data, idx - 1, status="skipped", file=fname)
            continue

        done = False
        last_error = ""
        attempt = 0
        while attempt < retries:
            attempt += 1
            work_dir = config.tmp_dir / f"dl-{uuid.uuid4().hex}"
            work_dir.mkdir(parents=True, exist_ok=True)
            try:
                raw_audio = source.download_audio(track, work_dir, config, log=log)
                final_mp3 = convert_to_mp3(
                    raw_audio, work_dir / "final.mp3", bitrate=bitrate, log=log
                )
                actual_duration = get_duration(final_mp3)
                if (
                    track.source == "vk"
                    and track.duration
                    and abs(actual_duration - track.duration)
                    > max(10, track.duration * 0.2)
                ):
                    raise RuntimeError(
                        f"длительность не совпадает ({_fmt_duration(actual_duration)} "
                        f"вместо {_fmt_duration(track.duration)} — похоже на рекламу)"
                    )

                cover_bytes = None
                try:
                    raw_cover = source.fetch_cover(track, config)
                    if raw_cover:
                        cover_bytes = ensure_jpeg(
                            raw_cover, config.get_int("COVER_QUALITY", 95)
                        )
                except Exception:
                    cover_bytes = None

                track_num = idx if (total > 1 or action != "track") else None
                write_tags(
                    final_mp3,
                    track.artist,
                    track.title,
                    track_num=track_num,
                    total=total if total > 1 else None,
                    cover_jpeg=cover_bytes,
                )

                tmp_dest = dest.parent / (dest.name + ".part")
                shutil.copyfile(final_mp3, tmp_dest)
                tmp_dest.replace(dest)

                duration = actual_duration or track.duration
                entry = library.entry_from_track(track, fname, duration)
                library.add_entry(music_dir, entry)
                done = True
                break
            except Exception as exc:
                last_error = str(exc)
                if attempt < retries:
                    wait = config.get_float("RETRY_DELAY", 3)
                    if "429" in last_error or "HTTP 5" in last_error:
                        wait = wait * (2 ** attempt) + random.uniform(0, 2)
                    log(
                        f"{label} — ошибка ({last_error}), "
                        f"попытка {attempt + 1}/{retries} через {wait:.0f} с"
                    )
                    time.sleep(wait)
                else:
                    log(f"{label} — НЕ УДАЛОСЬ: {last_error}")
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)

        if done:
            downloaded.append(fname)
            files.append(str(dest))
            log(f"{label} — ok ({dest.name})")
            if job_data is not None and job_file is not None:
                manifests.update_track(job_file, job_data, idx - 1, status="downloaded", file=fname)

            consecutive_ok += 1
            if idx < total:
                pause = random.uniform(
                    config.get_float("PAUSE_MIN", 5),
                    config.get_float("PAUSE_MAX", 8),
                )
                if consecutive_ok >= max(1, config.get_int("LONG_EVERY", 20)):
                    pause = random.uniform(
                        config.get_float("LONG_PAUSE_MIN", 20),
                        config.get_float("LONG_PAUSE_MAX", 40),
                    )
                    consecutive_ok = 0
                    log(f"    ...передышка {pause:.0f} с")
                time.sleep(pause)
        else:
            failed.append((fname, last_error))
            if job_data is not None and job_file is not None:
                manifests.update_track(
                    job_file, job_data, idx - 1, status="failed", file=fname, error=last_error
                )

    summary = {
        "total": total,
        "downloaded": downloaded,
        "skipped": skipped,
        "failed": failed,
        "files": files,
    }
    log(
        f"Итог: всего {total}, скачано {len(downloaded)}, "
        f"пропущено {len(skipped)}, ошибок {len(failed)}"
    )
    for name, reason in failed:
        log(f"  - {name}: {reason}")
    return summary


def create_preview(
    source_name: str,
    action: str,
    values: dict[str, str],
    config: Config,
    log: Callable[[str], None] | None = None,
) -> dict:
    """Скачивает трек во временный кэш и возвращает данные для прослушивания."""
    source = get_source(source_name)
    status = source.status(config)
    if not status.get("configured"):
        raise RuntimeError(status.get("message") or f"Источник {source.display_name} не настроен")

    tracks = source.resolve(action, values, config, log=log)
    if not tracks:
        raise RuntimeError("Трек не найден")
    track = tracks[0]

    preview_dir = config.preview_dir
    preview_dir.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - 3600
    for old in preview_dir.glob("*.mp3"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    token = uuid.uuid4().hex[:16]
    work_dir = config.tmp_dir / f"preview-{token}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        raw_audio = source.download_audio(track, work_dir, config, log=log)
        out = convert_to_mp3(
            raw_audio,
            preview_dir / f"{token}.mp3",
            bitrate=config.get_int("AUDIO_BITRATE", 320),
            log=log,
        )
        try:
            write_tags(out, track.artist, track.title, cover_jpeg=None)
        except Exception:
            pass
        duration = get_duration(out) or track.duration
        return {
            "id": token,
            "track": track.to_dict(),
            "duration": int(round(duration or 0)),
            "url": f"/api/preview/{token}/stream",
        }
    except Exception:
        (preview_dir / f"{token}.mp3").unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
