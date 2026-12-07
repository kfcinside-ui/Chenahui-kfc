# Random Spotify → плейлист

> Отдельный проект в этом репозитории: [`player/`](player/README.md), софт карманного плеера на Raspberry Pi Zero 2 W.

Бот раз в сутки добавляет в твой плейлист **30 случайных треков со всего Spotify**: любые жанры, языки, годы, от совсем нишевых до попсы. Дубликаты пропускаются, плейлист только растёт.

## Как устроена случайность (приблизительная)

У Spotify нет способа «выдать все треки», поэтому каждый трек ищется отдельным случайным броском:

| Шаг | Что делает |
|---|---|
| Случайный запрос | 1–2 символа из случайной письменности: латиница, кириллица, кана, иероглифы, хангыль, арабская, греческая, деванагари, иврит, тайская, грузинская, армянская, цифры |
| Год (~40%) | `year:` со случайным годом 1950–текущий, чтобы выдача не тянулась к свежему |
| Ниша (~30%) | поиск альбомов с `tag:hipster` (нижние 10% по популярности), из случайного альбома берётся случайный трек |
| Обычный поиск | случайный `offset` 0–990: маленький даёт хиты, большой даёт глубину |
| Выбор | 1 случайный трек из выдачи, не больше одного трека от артиста за запуск |

Ищется только то, что доступно в твоей стране (`market=from_token`).

## ⚠️ Нужен Spotify Premium

С февраля 2026 Spotify разрешает создавать developer-приложение только владельцам Premium (и не больше 5 пользователей на приложение). Если Premium нет, варианты такие:
- приложение создаёт друг с Premium и добавляет тебя в **User Management**;
- оформить Premium.

## Настройка (один раз)

1. **Приложение Spotify.** На https://developer.spotify.com/dashboard нажми Create app.
   - Redirect URI: `http://127.0.0.1:8888/callback`.
   - API: Web API.
   - Скопируй Client ID и Client Secret.
2. **Токен и плейлист.** Это делается у себя на компьютере:
   ```bash
   pip install -r requirements.txt
   export SPOTIFY_CLIENT_ID=...  SPOTIFY_CLIENT_SECRET=...
   python -m bot.auth --create-playlist "Random Spotify"
   ```
   Откроется браузер, войди в Spotify. Скрипт напечатает `SPOTIFY_REFRESH_TOKEN` и `SPOTIFY_PLAYLIST_ID`.
   Если плейлист у тебя уже есть, запусти без `--create-playlist` и возьми id из ссылки `open.spotify.com/playlist/<ID>`.
3. **GitHub.** Открой Settings → Secrets and variables → Actions.
   - **Secrets:** `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `SPOTIFY_REFRESH_TOKEN`.
   - **Variables:** `SPOTIFY_PLAYLIST_ID`.
   - По желанию ещё переменные: `TRACKS_PER_RUN` (по умолчанию 30), `HIPSTER_SHARE` (0.3), `YEAR_FILTER_SHARE` (0.4).
4. **Проверка.** Открой Actions → Random Spotify tracks → Run workflow.
   - Сначала можно поставить галочку `dry_run`: в логе будет список треков, но в плейлист ничего не добавится.

Дальше всё работает само каждый день в 04:17 UTC.

## Локально

```bash
export SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... SPOTIFY_REFRESH_TOKEN=... SPOTIFY_PLAYLIST_ID=...
python -m bot.main --dry-run --count 20   # только показать
python -m bot.main --count 50             # добавить 50
```

## Заметки

- GitHub выключает расписание, если в репозитории 60 дней не было коммитов. Тогда в Actions нужно нажать **Enable workflow**.
- Ошибка `403` обычно значит, что аккаунт не добавлен в User Management приложения или у владельца нет Premium.
- Тесты: `pip install pytest && pytest -q`.
