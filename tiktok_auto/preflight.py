"""Fail closed if a queued WEEEK task or its video has changed."""
from pathlib import Path
from .attachment_match import latest_attachment


def verify_job(api, cfg, row):
    task_id=int(row['task_id'])
    response=api.client.get(f'/tm/tasks/{task_id}')
    response.raise_for_status()
    task=response.json()['task']
    if task.get('isDeleted') or task.get('isCompleted'):
        raise ValueError('Задача удалена или завершена в WEEEK')
    locations=task.get('locations')
    if not isinstance(locations,list) or not any(
        item.get('projectId')==cfg['project_id'] and
        item.get('boardId')==cfg['ready_board_id'] and
        item.get('boardColumnId')==cfg['ready_column_id'] for item in locations
    ):
        raise ValueError('Задача больше не находится в «Готово»')
    found=latest_attachment(task.get('attachments',[]))
    if not found or str(found['id'])!=row['video_id']:
        raise ValueError('Последнее видео изменилось; нужна повторная подготовка')
    video=Path(row['video_path'])
    if not video.is_file() or video.stat().st_size != int(found['size']):
        raise ValueError('Локальный файл видео отсутствует или имеет неверный размер')
