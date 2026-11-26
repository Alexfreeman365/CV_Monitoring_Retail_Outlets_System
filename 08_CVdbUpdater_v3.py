import atexit
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from utils.db import DatabaseBackupError, backup_database_file
from utils.funcs_TxtUI_request_app_description import (
    cleanup_mei_folders,
    get_app_name,
    log_event,
    request_app_description,
)


PROMPT = (
    "ИНСТРУКЦИЯ: Данные вносить строго после '->:'\n"
    "1. Исходный путь (папка проекта) ->:\n"
    "2. Целевой путь (Google Диск) ->:\n"
    "3. Игнорировать папки (через запятую) ->: .git, .idea, venv, __pycache__\n"
    "4. Интервал проверки, минут (0 — проверять изменения каждые 5 секунд) ->: 0"
)
DESCRIPTION = "--- Параметры синхронизации проекта ---"
DATABASE_NAME = 'cv.db'
DATABASE_SIDECARS = {'cv.db-wal', 'cv.db-shm', 'cv.db-journal'}


def parse_interval(config):
    value = config[3].strip() if len(config) >= 4 else ''
    try:
        minutes = int(value or '0')
        if minutes >= 0:
            return minutes
    except ValueError:
        pass
    raise ValueError('Пункт 4: укажите целое число минут от 0, например 60.')


def file_signature(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns


def copy_file(source, target):
    """Publish a complete file so an interrupted copy leaves the previous version intact."""
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.cv-sync-', delete=False) as temp:
        temp_path = Path(temp.name)
    try:
        shutil.copy2(source, temp_path)
        os.replace(temp_path, target)
    finally:
        temp_path.unlink(missing_ok=True)


def sync_database(source, target, last_synced):
    source_signature = (
        file_signature(source),
        file_signature(source.with_name(source.name + '-wal')),
    )
    target_signature = file_signature(target)
    if target_signature is not None and last_synced.get(source) == (source_signature, target_signature):
        return False

    with tempfile.TemporaryDirectory(prefix='cv-snapshot-') as temp_dir:
        snapshot = Path(temp_dir) / DATABASE_NAME
        backup_database_file(source, snapshot, check_integrity=True)
        if target_signature is not None:
            if source.samefile(target):
                raise OSError('Источник и целевой файл базы совпадают.')
            backup_database_file(snapshot, target)
        else:
            copy_file(snapshot, target)

    # Use the signature from before the snapshot so writes during the copy are checked again.
    last_synced[source] = source_signature, file_signature(target)
    return True


def perform_sync(source_path, target_path, ignore_list, app_name, cwd, last_synced):
    own_log = Path(cwd, f'{app_name}_event_log.csv').resolve()

    def report_error(error):
        log_event(cwd, app_name, 'Error', f'Ошибка при синхронизации: {error}')

    copied = 0
    for root, dirs, files in os.walk(source_path, onerror=report_error):
        dirs[:] = [name for name in dirs if not name.startswith('.') and name not in ignore_list]
        source_dir = Path(root)
        target_dir = target_path / source_dir.relative_to(source_path)
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            report_error(error)
            dirs.clear()
            continue

        for name in files:
            if name.startswith('.') or name in ignore_list or name.lower() in DATABASE_SIDECARS:
                continue
            source, target = source_dir / name, target_dir / name
            if source == own_log:
                continue
            try:
                if name.lower() == DATABASE_NAME:
                    copied += sync_database(source, target, last_synced)
                else:
                    source_signature = file_signature(source)
                    if source_signature is not None and source_signature != file_signature(target):
                        copy_file(source, target)
                        copied += 1
            except (OSError, DatabaseBackupError) as error:
                report_error(f'{source}: {error}')

    if copied:
        log_event(cwd, app_name, 'Sync', f'Обновлено файлов: {copied}')


def main():
    app_name, cwd = get_app_name(), os.getcwd()
    config = request_app_description(app_name, cwd, PROMPT, DESCRIPTION)
    if len(config) < 3:
        return 0

    try:
        minutes = parse_interval(config)
        source = Path(config[0].strip('"')).resolve()
        target = (Path(config[1].strip('"')) / source.name).resolve()
        if not source.is_dir():
            raise ValueError(f'Папка источника не найдена: {source}')
        if source == target or source in target.parents or target in source.parents:
            raise ValueError('Источник и целевая папка должны быть отдельными деревьями.')
    except (OSError, ValueError) as error:
        log_event(cwd, app_name, 'Error', str(error))
        return 1

    ignore_list = {item.strip() for item in config[2].split(',') if item.strip()}
    period = f'{minutes} мин.' if minutes else '5 сек.'
    log_event(cwd, app_name, 'System', f'Интервал проверки: {period}')
    last_synced = {}
    try:
        while True:
            perform_sync(source, target, ignore_list, app_name, cwd, last_synced)
            time.sleep(minutes * 60 if minutes else 5)
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    atexit.register(cleanup_mei_folders)
    sys.exit(main())
