"""Fail closed immediately before TikTok Studio's final submission click."""


def _caption_text(text):
    return '\n'.join(line.strip() for line in text.replace('\r\n','\n').replace('\xa0',' ').strip().split('\n'))


def guard_post(page, caption, config):
    # The upstream uploader can swallow a file-upload timeout. Recheck it here.
    page.locator(f'xpath={config.selectors.upload.process_confirmation}').wait_for(state='attached',timeout=2000)
    editor=page.locator(f'xpath={config.selectors.upload.description}')
    if _caption_text(editor.inner_text()) != _caption_text(caption):
        raise ValueError('Описание в TikTok не совпадает с заданным')
    button=page.locator(f'xpath={config.selectors.upload.post}')
    button.wait_for(state='visible',timeout=10000)
    label=' '.join((button.inner_text() or '').split()).casefold()
    if not any(word in label for word in ('schedule','запланировать','планировать')):
        raise ValueError('Не подтверждено, что кнопка запускает планирование')
    if not button.is_enabled() or button.get_attribute('data-disabled')!='false':
        raise ValueError('Кнопка планирования недоступна')
    # Do not retry clicks or accept an ambiguous “post now” dialog.
    button.click()
    page.locator(f'xpath={config.selectors.upload.post_confirmation}').wait_for(state='attached',timeout=config.explicit_wait*1000)
