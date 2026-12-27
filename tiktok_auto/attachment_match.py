"""Select the newest video from the task's WEEEK attachments."""
from datetime import datetime
from .core import AmbiguousVideo

VIDEO_EXTENSIONS = ('.mp4', '.mov', '.webm', '.m4v')


def latest_attachment(attachments):
    if not isinstance(attachments, list):
        raise ValueError('Неизвестный формат вложений WEEEK')
    videos = []
    for item in attachments:
        if not isinstance(item, dict):
            raise ValueError('Неизвестный формат вложения WEEEK')
        if not str(item.get('name', '')).lower().endswith(VIDEO_EXTENSIONS):
            continue
        if not all(item.get(k) for k in ('id', 'createdAt', 'url', 'size')):
            raise ValueError('Во вложении видео недостаточно данных')
        try:
            created = datetime.fromisoformat(str(item['createdAt']).replace('Z', '+00:00'))
        except ValueError as exc:
            raise ValueError('Некорректная дата вложения') from exc
        if created.tzinfo is None:
            raise ValueError('Дата вложения без часового пояса')
        videos.append((created, item))
    if not videos:
        return None
    newest = max(date for date, _ in videos)
    selected = [item for date, item in videos if date == newest]
    if len(selected) != 1:
        raise AmbiguousVideo('Несколько последних видео имеют одинаковое время; выберите файл вручную')
    return selected[0]
