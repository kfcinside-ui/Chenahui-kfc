# Кнопка лайка и «В профиль»: план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Цель:** в настройках My Wave выбирается, что делает сердечко: «Нравится», «В профиль» или «Спрашивать». В окне «+» Spotify-скина Player Skins появляется строка «В профиль».

**Архитектура:**
- My Wave сам шлёт `TLRPC.TL_account_saveMusic`, повторяя `PlayerActions.saveToProfile` из exteraGram: при ошибке file reference перезапрашивает сообщение, после успеха обновляет `SavedMusicIds` и `UserFull`.
- Режим кнопки читается в одной точке, `action_like(mode=None)`. Все места, где рисуется сердечко, берут состояние из `heart_on()`.
- Player Skins для строки «В профиль» зовёт родной `ctrl.actions.setInProfile` / `isInProfile`, а состояние сердечка берёт у My Wave.

**Стек:** Python-плагины exteraGram (Chaquopy, Java-классы через импорт). Тесты — скрипты на MagicMock-окружении в scratchpad.

**Спека:** `docs/superpowers/specs/2026-12-13-like-button-profile-design.md`

`$SP` = `/tmp/claude-0/-home-user-Chenahui-kfc/fa2987df-2a90-501c-af03-ee2ba2601e54/scratchpad`. Тесты лежат там, а не в репозитории.

## Глобальные ограничения

- В коде My Wave нет комментариев и docstring. В Player Skins у новых методов есть docstring.
- Каждая новая строка `tl("…")` в My Wave получает EN-перевод в `mwave/core.py`; `en_check.py` должен показать `missing []`.
- Каждая новая строка Player Skins добавляется в таблицу `T()` в `pskins/core.py` парой (RU, EN).
- Версии: My Wave `2.3.20` (`metainfo.yml`, `VERSION` в `mwave/core.py`), Player Skins `0.8.32` (`metainfo.yml`, `VERSION` в `pskins/core.py`). Минимальную версию exteraGram не трогать.
- Значение по умолчанию — «Нравится»: без изменения настройки поведение как в 2.3.19.
- Строку `author:` не трогать. В коммитах нет идентификатора модели; трейлеры как в предыдущих коммитах.

## На что смотреть при ревью

1. **Трек из списка музыки профиля** (`mo.getId() < 0`) с протухшим file reference: перезапросить сообщение нельзя. Ждём тост с ошибкой без падения и без повторного запроса. Тест в задаче 1.
2. **Список профиля ещё грузится** (`SavedMusicIds.loading`): нажатие в режиме «В профиль» ничего не меняет и показывает «Профиль ещё загружается», как родной плеер. Тест в задаче 2.
3. **Двойное быстрое нажатие:** пока запрос по этому документу в полёте, второе нажатие игнорируется. Ровно один запрос. Тест в задаче 2.
4. **Трек сменился до ответа сервера:** обновляется `SavedMusicIds` исходного документа, а не нового трека. Тест в задаче 2.
5. **Новый Player Skins со старой My Wave** (у `action_like` нет параметра, нет `heart_on`): Player Skins откатывается на `action_like()` и `is_liked()` без падения. Тест в задаче 3.

---

### Задача 1: My Wave — работа с музыкой профиля (`mwave/tg.py`)

**Файлы:**
- Изменить: `my_wave_elyx/mwave/tg.py`
- Тест: `$SP/mw_profile_music_test.py` (прелюдия `mw211main.py`, как у `mw_drop_lists_test.py`)

**Интерфейсы (создаёт):**
- `profile_doc(mo) -> TLRPC.Document | None` — документ, если трек можно положить в профиль. Иначе `None`: нет документа, служебный трек (`mo.eventId != 0` или `mo.getId() <= -2000000000`), запрет пересылки. Запрет пересылки: `PlayerActions.isNoForwards(acc, mo)` из `com.exteragram.messenger.player.PlayerActions`, а если класса нет — `MessagesController.getInstance(acc).isPeerNoForwards(did) or mo.messageOwner.noforwards`.
- `in_profile(mo) -> bool` — `getSavedMusicIds().ids.contains(doc.id)` для `acc = mo.currentAccount`.
- `profile_loading(acc: int) -> bool` — `getSavedMusicIds().loading`.
- `mark_in_profile(acc: int, doc, save: bool) -> None` — вызывать на UI-потоке. Повторяет `PlayerActions.saveToProfile`, строки 383–396: `SavedMusicIds.update`, `UserFull.saved_music` и `flags2` (бит 21), `MessagesStorage.updateUserInfo`, `NotificationCenter.profileMusicUpdated`.
- `TgApi.refetch_message(account: int, mo) -> TLRPC.Message | None` — `TL_messages_getMessages` при `did >= 0`, иначе `TL_channels_getMessages` с `getInputChannel(-did)`.
- `TgApi.save_music(account: int, mo, save: bool) -> TLRPC.Document`
  - Блокирующий; вызывать не с UI-потока.
  - Шлёт `TL_account_saveMusic` с `unsave = not save` и `id = TL_inputDocument(id, access_hash, file_reference or b"")`.
  - При `TgError`, текст которой начинается с `FILE_REFERENCE_`, и `mo.getId() > 0`: один раз берёт документ из `refetch_message` и повторяет.
  - Иначе пробрасывает `TgError`. Возвращает документ, с которым запрос прошёл.

- [ ] **Шаг 1: Написать тесты** в `$SP/mw_profile_music_test.py`. Каждая проверка через `check(name, ok)`:
  - `profile_doc`:
    - обычный `mo` с документом → документ;
    - `eventId = 5` → `None`;
    - `getId() = -2000000001` → `None`;
    - `isNoForwards` вернул True → `None`;
    - `getDocument() = None` → `None`.
  - `in_profile`: `ids = {42}`, документ id 42 → True; id 43 → False. Счёт `mo.currentAccount = 1` берёт `MessagesController.getInstance(1)`.
  - `save_music(…, True)`: один запрос, `req.unsave is False`, `req.id.id == 42`, `req.id.access_hash == doc.access_hash`.
  - `save_music(…, False)` → `req.unsave is True`.
  - Ошибка file reference: первый `call` бросает `TgError("FILE_REFERENCE_EXPIRED")`, `refetch_message` отдаёт сообщение с документом, у которого новый `file_reference` → два запроса, у второго новый `file_reference`.
  - Тот же сценарий при `mo.getId() = -7` → `TgError` наружу, `refetch_message` не вызывался, запрос один.
  - `mark_in_profile(1, doc42, True)` → `update(42, True)` у `getSavedMusicIds()` счёта 1, разосланное уведомление `profileMusicUpdated`. При `False` → `update(42, False)`.
- [ ] **Шаг 2: Запустить и убедиться, что падает:** `cd $SP && python3 -B mw_profile_music_test.py /home/user/Chenahui-kfc/my_wave_elyx`. Ожидается `AttributeError` или `NameError` на `profile_doc`.
- [ ] **Шаг 3: Реализовать** интерфейсы выше в `mwave/tg.py`. Классы `PlayerActions` и `NotificationCenter` получать через `java_class(...)` или `try`-импорт. Если класса нет — откат, описанный выше.
- [ ] **Шаг 4: Запустить тест:** та же команда. Ожидается, что все строки `PASS` и код выхода 0.
- [ ] **Шаг 5: Коммит** `my_wave_elyx/mwave/tg.py`. Сообщение: «My Wave: profile music helpers».

### Задача 2: My Wave — режимы кнопки лайка

**Файлы:**
- Изменить: `my_wave_elyx/main.py`, `my_wave_elyx/mwave/core.py` (константы, EN-строки, `VERSION`), `my_wave_elyx/mwave/panel.py`, `my_wave_elyx/mwave/screen.py`, `my_wave_elyx/mwave/bits.py`, `my_wave_elyx/metainfo.yml`
- Тест: `$SP/mw_like_mode_test.py`

**Интерфейсы:**
- Использует: всё из задачи 1.
- Создаёт:
  - в `mwave/core.py`: `LIKE_PLAIN, LIKE_PROFILE, LIKE_ASK = 0, 1, 2`, плюс добавить их в `__all__`;
  - в `MyWavePlugin`:
    - `like_mode() -> int` — настройка `like_mode`, по умолчанию 0;
    - `action_like(self, mode=None) -> None` — `None` значит взять из настройки;
    - `heart_on() -> bool` — для текущего трека:
      - `LIKE_PLAIN` → `is_liked`;
      - `LIKE_PROFILE` → `in_profile(mo)`;
      - `LIKE_ASK` → `is_liked or in_profile(mo)`;
    - `like_label(lit: bool, long: bool = False) -> str` — подписи ниже;
    - `_set_like(artist, title, mo, on: bool, quiet: bool = False) -> bool` — ставит или снимает «Нравится», только если состояние меняется. Тосты только при `quiet=False`. `_toggle_like` переписать через него.

Поведение `action_like` (сейчас играющий трек, `mo, meta = self._current_keys()`; без `meta` — прежний тост «Сейчас не играет музыка»):

| Режим | Что делает |
|---|---|
| `LIKE_PLAIN` | Прежний `_toggle_like`. |
| `LIKE_PROFILE`, `profile_doc(mo) is None` | `_set_like(on=not liked, quiet=True)`. При постановке тост «Этот трек нельзя добавить в профиль, поставил «Нравится»», при снятии — «Убрано из «Нравится»». |
| `LIKE_PROFILE`, `profile_loading(acc)` | Тост «Профиль ещё загружается», больше ничего. |
| `LIKE_PROFILE`, запрос по этому `doc.id` в полёте | Ничего. Множество `self._profile_busy`. |
| `LIKE_PROFILE`, `save = not in_profile(mo)` | Сразу `_set_like(on=save, quiet=True)`. Потом в `self.net_q.submit("profile_%d" % doc.id, …)`: `self.tg.save_music(acc, mo, save)`. Успех: `ui(mark_in_profile(acc, doc, save))`, тост «Добавлено в профиль: %s» (название) или «Убрано из профиля», `self._panel_refresh()`. `TgError`: тост «Не удалось изменить профиль: %s» с `e.text`, «Нравится» не откатывать. |
| `LIKE_ASK` | `_like_menu(mo, meta)`. |

`_like_menu`:
- `BottomSheet.Builder(act).setItems(items, icons, listener)`, два пункта:
  - «Нравится» с `msg_fave` (или `msg_unfave`, если уже нравится);
  - «В профиль» с `msg_openprofile`.
- К включённому пункту в конце текста добавить `  ✓`.
- «Нравится» переключает через `_toggle_like`. «В профиль» переключает профиль по строке `LIKE_PROFILE` таблицы, но не трогает «Нравится».
- Если `profile_doc(mo) is None`, «В профиль» показывает тост «Этот трек нельзя добавить в профиль» и больше ничего.

Подписи `like_label(lit, long)`:

| Режим | `lit` | Короткая (кнопка на панели) | Длинная (пункт меню ⋮) |
|---|---|---|---|
| любой | True | «Убрать» | `LIKE_PROFILE`: «Убрать из профиля»; иначе прежнее «Убрать из «Нравится»» |
| любой | False | `LIKE_PROFILE`: «В профиль»; иначе «Нравится» | так же |

Настройка: сразу после строки `Selector(key="mood", …)` в `create_settings` — `Selector(key="like_mode", text=tl("Кнопка лайка"), default=0, items=[tl("Нравится"), tl("В профиль"), tl("Спрашивать")], icon="msg_fave", on_change=lambda *_: self._panel_refresh())`.

Заменить чтение состояния сердечка на `heart_on()` и подписи на `like_label(...)`:
- `mwave/panel.py`: `_signature` (строка ~158) и `_track_actions` (~261);
- `mwave/screen.py`: `_signature` (~671);
- `mwave/bits.py`: `_liked` (~150);
- `main.py`: `_wave_menu_items` (~1872), иконка `msg_unfave` / `msg_fave` по `heart_on()`.

EN-строки в `mwave/core.py`:

| RU | EN |
|---|---|
| «Кнопка лайка» | "Like button" |
| «В профиль» | "To profile" |
| «Спрашивать» | "Ask" |
| «Убрать из профиля» | "Remove from profile" |
| «Добавлено в профиль: %s» | "Added to profile: %s" |
| «Убрано из профиля» | "Removed from profile" |
| «Этот трек нельзя добавить в профиль, поставил «Нравится»» | "This track can't go to your profile, liked it instead" |
| «Этот трек нельзя добавить в профиль» | "This track can't go to your profile" |
| «Профиль ещё загружается» | "Profile is still loading" |
| «Не удалось изменить профиль: %s» | "Couldn't update profile: %s" |

- [ ] **Шаг 1: Написать тесты** в `$SP/mw_like_mode_test.py`:
  - Подготовка:
    - `net_q.submit` выполняет сразу, `ui` вызывает сразу;
    - `tg.save_music` подменён записью вызовов;
    - `SavedMusicIds.ids` — Python-множество, `loading = False`;
    - `_current_keys` отдаёт фиксированные `mo` (doc id 42) и `meta {"a": "A", "t": "T"}`.
  - Режим по умолчанию: `like_mode() == 0`; `action_like()` → `is_liked` True, `save_music` не вызывался.
  - `like_mode = 1`:
    - `action_like()` → один вызов `save_music(acc, mo, True)`, `42 in ids`, `is_liked` True, `heart_on()` True;
    - второй `action_like()` → `save_music(acc, mo, False)`, `42 not in ids`, `is_liked` False, `heart_on()` False.
  - `like_mode = 1`, `profile_doc` → `None`: вызовов нет, `is_liked` True, последний тост содержит «нельзя добавить в профиль».
  - `like_mode = 1`, `loading = True`: вызовов нет, `is_liked` не изменился, тост «Профиль ещё загружается».
  - `like_mode = 1`, `net_q.submit` откладывает задачи (копит, не выполняет), два `action_like()` подряд → в очереди одна задача.
  - Продолжение: перед выполнением отложенной задачи `_current_keys` переключён на трек с doc id 43 → после выполнения `42 in ids`, `43 not in ids`.
  - `like_mode = 1`, `save_music` бросает `TgError("PEER_ID_INVALID")` → `42 not in ids`, `is_liked` True, тост содержит «PEER_ID_INVALID».
  - `action_like(LIKE_PLAIN)` при `like_mode = 1` → `save_music` не вызывался, `is_liked` переключился.
  - `like_mode = 2`, захват `setItems`:
    - два пункта;
    - выбор 0 → `is_liked` True, `save_music` не вызывался;
    - выбор 1 → `save_music(acc, mo, True)`, `is_liked` не изменился;
    - при `profile_doc → None` выбор 1 → вызовов нет, тост «нельзя добавить в профиль».
  - `heart_on` в режиме 2: только `is_liked` → True; только `in ids` → True; ничего → False.
  - `like_label`: режим 1 — `(False)` → «В профиль», `(True, long=True)` → «Убрать из профиля»; режим 0 — `(False)` → «Нравится».
  - `create_settings()` содержит `Selector` с `key == "like_mode"`, `default == 0` и тремя пунктами.
- [ ] **Шаг 2: Запустить и убедиться, что падает:** `cd $SP && python3 -B mw_like_mode_test.py /home/user/Chenahui-kfc/my_wave_elyx`. Ожидается падение на `like_mode`.
- [ ] **Шаг 3: Реализовать** по таблицам выше и поднять версию до 2.3.20.
- [ ] **Шаг 4: Проверить:**
  - новый тест: все `PASS`;
  - `python3 -B en_check.py /home/user/Chenahui-kfc/my_wave_elyx` → `missing []`;
  - `bash run_mw_tests.sh $SP/mw_after_like /home/user/Chenahui-kfc/my_wave_elyx` → коды выхода как у `$SP/mwafter3` (у `capsule_test`, `controls_test`, `facts_test` выход 1 и раньше);
  - `python3 -m pyflakes` на изменённых файлах — новых предупреждений нет.
- [ ] **Шаг 5: Коммит** изменённых файлов My Wave. Сообщение: «My Wave 2.3.20: like button modes».

### Задача 3: Player Skins — строка «В профиль» в окне «+» Spotify

**Файлы:**
- Изменить: `player_skins_elyx/main.py`, `player_skins_elyx/pskins/ctrl.py` (~680), `player_skins_elyx/pskins/icons.py`, `player_skins_elyx/pskins/core.py` (строки, `VERSION`), `player_skins_elyx/metainfo.yml`
- Тест: `$SP/ps/t_profile_row.py` (прелюдия как у `t_stats.py`)

**Интерфейсы:**
- Использует: `wave.action_like(mode)`, `wave.heart_on()`, `LIKE_PLAIN = 0` из задачи 2. Для старой My Wave их может не быть.
- Создаёт:
  - `PlayerSkinsPlugin.heart_on() -> bool` — `wave.heart_on()`, если метод есть, иначе `is_liked()`. `ctrl.py:680` переходит на `self.p.heart_on()`.
  - `PlayerSkinsPlugin.toggle_like(ctrl, mo=None, plain=False)`. При `plain=True` для играющего трека: `wave.action_like(0)`, при `TypeError` — `wave.action_like()`. Строка «Любимое» в окне «+» зовёт `toggle_like(ctrl, own_mo, plain=True)`.
  - `PlayerSkinsPlugin.can_profile(ctrl, mo) -> bool` — у `ctrl.actions` есть `setInProfile` и `isInProfile`, `not ctrl.noforwards()`, `mo.getDocument() is not None`, `mo.eventId == 0`, `mo.getId() > -2000000000`.
  - Иконка `"person"` в `pskins/icons.py`: `[("s", 1.7, [("O", 12, 8, 3.8), ("M", 5.2, 20), ("C", 5.2, 15.9, 8.2, 13.6, 12, 13.6), ("C", 15.8, 13.6, 18.8, 15.9, 18.8, 20)])]`.
  - Строки `T()`:

    | Ключ | RU | EN |
    |---|---|---|
    | `pl_profile` | «В профиль» | "To profile" |
    | `pl_profile_sub_on` | «В профиле · нажмите, чтобы убрать» | "On your profile · tap to remove" |
    | `pl_profile_sub_off` | «Показать в профиле Telegram» | "Show on your Telegram profile" |

Строка в `show_playlist_sheet`:
- Только если `not (is_ya or is_sc) and self.can_profile(ctrl, own_mo)`.
- Сразу после строки «Любимое»: `make_row("person", rgb(0x509BF5), WHITE, T("pl_profile"), sub, ctrl.actions.isInProfile(own_mo), on_profile_tap)`.
- `on_profile_tap`: `save = not isInProfile`, затем `ctrl.actions.setInProfile(own_mo, save, Runnable)`.
- Runnable на UI-потоке: `set_checked(isInProfile)`, обновить подпись, `ui(ctrl.update_state, 50)`.
- Ошибки показывает сам `PlayerActions`.
- Плюс к прежнему `ui(ctrl.update_state, 50)` после нажатия на сердечко в `ctrl.py` добавить `ui(ctrl.update_state, 1500)`: ответ на запрос профиля приходит позже.

- [ ] **Шаг 1: Написать тесты** в `$SP/ps/t_profile_row.py`. Захватывать тексты `TextView.setText` в порядке создания и `OnClickListener` строк.
  - Стиль Spotify:
    - тексты содержат `T("pl_profile")` сразу после `T("pl_liked")`;
    - при `isInProfile → False` подпись `pl_profile_sub_off`;
    - нажатие → `setInProfile(own_mo, True, <Runnable>)`;
    - при `isInProfile → True` нажатие → `setInProfile(own_mo, False, …)`.
  - Стили Яндекс и SoundCloud: `T("pl_profile")` в текстах нет.
  - Spotify при `ctrl.noforwards() → True` или при `ctrl.actions` без `setInProfile`: строки нет.
  - Нажатие на «Любимое» при установленной фейковой My Wave с `action_like(mode=None)` → вызвана с `0`. Со старой фейковой My Wave, где `action_like(self)` без параметра, → вызвана без аргументов, без исключения.
  - `heart_on()`: у My Wave есть `heart_on` → её значение; нет → `is_liked()`.
- [ ] **Шаг 2: Запустить и убедиться, что падает:** `cd $SP/ps && python3 -B t_profile_row.py /home/user/Chenahui-kfc/player_skins_elyx`.
- [ ] **Шаг 3: Реализовать** по интерфейсам выше с docstring у новых методов и поднять версию до 0.8.32.
- [ ] **Шаг 4: Проверить:**
  - новый тест: все `PASS`;
  - `bash run_ps_tests.sh` из архива передачи или цикл по `$SP/ps/t_*.py` с путём проекта → коды выхода как в `$SP/ps/after31` (у `t_motion_0825` выход 1 и раньше);
  - `python3 -B $SP/check2.py /home/user/Chenahui-kfc/player_skins_elyx` → `unresolved 4`, как раньше.
- [ ] **Шаг 5: Коммит.** Сообщение: «Player Skins 0.8.32: «В профиль» in the Spotify add sheet».

### Задача 4: Сборка и отправка

- [ ] **Шаг 1:** `python3 $SP/build_elyx.py /home/user/Chenahui-kfc/my_wave_elyx /home/user/Chenahui-kfc/dist/My_Wave_2.3.20.elyx` и `python3 $SP/build_elyx.py /home/user/Chenahui-kfc/player_skins_elyx /home/user/Chenahui-kfc/dist/Player_Skins_0.8.32.elyx`. Ожидается: в zip нет `__pycache__`, версии в `metainfo.yml` внутри zip — 2.3.20 и 0.8.32.
- [ ] **Шаг 2:** `git rm dist/My_Wave_2.3.19.elyx dist/Player_Skins_0.8.31.elyx`, `git add` новых файлов, коммит с трейлерами, `git push -u origin claude/latest-plugin-versions-inzxxa`. При сетевой ошибке до 4 повторов с паузой.
- [ ] **Шаг 3:** отправить оба `.elyx` через SendUserFile. Сказать, что на устройстве проверить:
  - добавление в профиль и его отображение в профиле Telegram;
  - меню «Спрашивать»;
  - строку «В профиль» в Spotify-окне «+».
