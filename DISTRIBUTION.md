# Раздача плагина через общий git-репозиторий

Репозиторий: `git@github.com:zhuravlstrogo/presentation.git`

Схема: вы один раз выкладываете код в репозиторий. Сотрудник на своём компьютере двумя командами в Claude Code подключает репозиторий как «каталог плагинов» и ставит из него плагин `deckforge`. Когда вы обновляете репозиторий, сотрудники получают новую версию.

## Часть 1. Выложить код в репозиторий (на текущей машине)

Папка проекта сейчас не под git. Выполните в ней:

```bash
git init -b main
git remote add origin git@github.com:zhuravlstrogo/presentation.git
git status
```

**Перед коммитом посмотрите вывод `git status`.** В репозиторий не должны попасть:
- `.env` — в нём ключ доступа. Он уже в `.gitignore`, в списке его быть не должно;
- `check_api.py` — ваш личный скрипт проверки, добавлен в `.gitignore`;
- `__pycache__/`, `preview/`, `.history/` — тоже в `.gitignore`.

Если `.env` в списке есть, не коммитьте, сначала проверьте `.gitignore`.

```bash
git add .
git status          # ещё раз проверьте список
git commit -m "deckforge: плагин для создания презентаций"
git push -u origin main
```

Должны попасть в репозиторий: `.claude-plugin/`, `skills/`, `examples/`, `tests/`, `install.py`, `README.md`, `DISTRIBUTION.md`.

## Часть 2. Установка на другой машине

### Что должно быть на машине

- Claude Code (расширение VS Code или консоль).
- Python 3.8 или новее. На Windows ставить с python.org, заглушка Microsoft Store не подходит.
- Git, и доступ к репозиторию по SSH. Проверка: `ssh -T git@github.com` должен ответить приветствием с вашим именем. Если репозиторий приватный, ключ этой машины должен быть добавлен в ваш аккаунт GitHub (Settings → SSH keys) или как deploy key репозитория.
- Edge или Chrome, для PDF и картинок-превью. Без них PowerPoint и HTML соберутся, PDF нет.

### Шаги

В чате Claude Code по очереди:

```text
/plugin marketplace add git@github.com:zhuravlstrogo/presentation.git
/plugin install deckforge@corporate-tools
```

Затем перезагрузите окно VS Code (*Developer: Reload Window*) или начните новую сессию Claude Code.

Проверьте, что плагин виден: команда `/plugin` покажет `deckforge` в списке установленных. Скилл `presentation` появится среди доступных скиллов.

### Проверка работы

1. Создайте пустую папку, откройте её в VS Code и положите туда любой документ (md, docx, xlsx) или просто напишите тему.
2. Попросите Claude: «Сделай презентацию на 6 слайдов про ...».
3. Ожидаемый результат: папка `presentations/<имя>/` с файлами `deck.pptx`, `deck.pdf`, `deck.html`.
4. Откройте `deck.pptx` в PowerPoint и сравните с `examples/support-q3/deck.pptx`. На Windows посмотрите отдельно кольцевую диаграмму (цвета сегментов) и маркеры в списках: на Mac это проверить не удалось.

### Разрешения

Claude будет спрашивать подтверждение при каждом запуске `deck.py`. Чтобы не подтверждать каждый раз, добавьте в `%USERPROFILE%\.claude\settings.json` (на Mac и Linux `~/.claude/settings.json`):

```json
{
  "permissions": {
    "allow": [
      "Bash(python *deck.py *)",
      "Bash(py -3 *deck.py *)",
      "Bash(python3 *deck.py *)"
    ]
  }
}
```

Для плагина `install.py --allow` не нужен: он ставит скилл другим способом.

## Часть 3. Обновление

1. На вашей машине вносите изменения, затем `git commit` и `git push`.
2. Поднимите версию в `.claude-plugin/plugin.json` (поле `version`). Без новой версии Claude Code может не заметить обновление.
3. На другой машине: `/plugin marketplace update corporate-tools`, затем обновите плагин через меню `/plugin`.

## Свой фирменный стиль

Плагин ставится в системную папку Claude Code, и править там файлы не нужно. Есть два способа добавить стиль компании:
- **В репозиторий плагина.** Положите папку `skills/presentation/designs/<имя>/` с `DESIGN.md` и логотипом, закоммитьте. Стиль будет у всех сотрудников после обновления. Это основной способ для общего корпоративного стиля.
- **На одной машине.** Положите `DESIGN.md` в папку проекта `designs/<имя>/` или укажите папку в переменной окружения `DECK_DESIGNS` (удобно для общей сетевой папки). Тогда Claude увидит стиль без обновления плагина.

## Если не работает

| Симптом | Что делать |
|---|---|
| `/plugin marketplace add` пишет ошибку доступа | `ssh -T git@github.com` на этой машине. Если не отвечает приветствием, проблема в SSH-ключе |
| Плагин установился, но Claude не создаёт презентацию | Перезагрузите окно VS Code, затем проверьте `/plugin`: плагин должен быть включён |
| «python не найден» | Установите Python с python.org, отметьте «Add to PATH», перезапустите VS Code |
| `python` открывает Microsoft Store | Claude должен использовать `py -3`; если нет, отключите «App execution aliases» для python в настройках Windows |
| Нет PDF | Edge или Chrome не найден. Задайте путь в переменной `CHROME_PATH` |
| Нужно быстро поставить без плагина | `py -3 install.py` из скачанной копии репозитория (см. README) |
