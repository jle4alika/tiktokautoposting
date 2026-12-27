from pathlib import Path
from urllib.parse import urlparse
import os
import httpx

API = 'https://api.weeek.net/public/v1'

class Weeek:
    def __init__(self, token, transport=None):
        if not token: raise ValueError('Укажите WEEEK_TOKEN в окружении')
        self.client = httpx.Client(base_url=API, headers={'Authorization': 'Bearer '+token}, timeout=30, transport=transport)
    def close(self): self.client.close()
    def pages(self, endpoint, key, params, size_param, size=100):
        offset = 0
        seen = set()
        while True:
            r=self.client.get(endpoint, params={**params, size_param:size, 'offset':offset})
            r.raise_for_status()
            body=r.json()
            items=body.get(key)
            if not isinstance(items,list) or not isinstance(body.get('hasMore'),bool):
                raise ValueError(f'Неожиданный формат WEEEK: {endpoint}')
            ids=tuple(str(x.get('id')) for x in items if isinstance(x,dict))
            if body['hasMore'] and (not items or ids in seen):
                raise ValueError('Некорректная пагинация WEEEK')
            seen.add(ids)
            yield from items
            if not body['hasMore']: break
            offset += len(items)
    def tasks(self, cfg):
        params={'projectId':cfg['project_id']}
        if cfg.get('ready_board_id'): params['boardId']=cfg['ready_board_id']
        if cfg.get('ready_column_id'): params['boardColumnId']=cfg['ready_column_id']
        if not params['projectId'] or not (cfg.get('ready_board_id') or cfg.get('ready_column_id')):
            raise ValueError('Укажите project_id и ready_board_id или ready_column_id в config.json')
        return list(self.pages('/tm/tasks','tasks',params,'perPage'))
    def comments(self, task):
        return list(self.pages(f'/tm/tasks/{int(task)}/comments','comments',{},'limit'))
    def download(self, url, path, allowed_hosts):
        parsed=urlparse(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.hostname.lower() not in allowed_hosts or parsed.username or parsed.password:
            raise ValueError('Адрес вложения не входит в download_hosts')
        path=Path(path)
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_suffix(path.suffix+'.part')
        # Never forward the API token to storage hosts or redirects.
        try:
            with httpx.stream('GET', url, timeout=60, follow_redirects=False) as response:
                response.raise_for_status()
                if response.status_code != 200: raise ValueError('Перенаправление при скачивании запрещено')
                size=0
                with open(tmp,'wb') as out:
                    os.chmod(tmp,0o600)
                    for chunk in response.iter_bytes():
                        size+=len(chunk)
                        if size > 1024*1024*1024: raise ValueError('Видео больше 1 ГБ')
                        out.write(chunk)
                if size == 0: raise ValueError('Пустой файл')
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    def move_published(self, task_id, cfg):
        """Move only if the task remains in the configured source column."""
        path=f'/tm/tasks/{int(task_id)}'
        def current():
            r=self.client.get(path); r.raise_for_status()
            task=r.json()['task']
            return [x for x in task.get('locations',[]) if x.get('projectId')==cfg['project_id']]
        locations=current()
        if len(locations)!=1: raise ValueError('Невозможно однозначно определить расположение задачи в проекте')
        item=locations[0]
        target=cfg['published_column_id']
        if item.get('boardColumnId')==target: return
        if item.get('boardId')!=cfg['ready_board_id'] or item.get('boardColumnId')!=cfg['ready_column_id']:
            raise ValueError('Задача больше не находится в «Готово»: проверьте её вручную')
        r=self.client.post(path+'/locations',json={'projectId':cfg['project_id'],'boardColumnId':target})
        r.raise_for_status()
        locations=current()
        if len(locations)!=1 or locations[0].get('boardColumnId')!=target:
            raise ValueError('WEEEK не подтвердил перенос задачи')
