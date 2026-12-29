# Протокол WebSocket

Транспорт: один WebSocket на игрока, URL = `base_path + "ws"` (например `wss://host/.../proxy/9000/ws`). Сообщения — JSON-объекты с полем `t` (тип). Все координаты — в тайлах (1 тайл = 48 px на клиенте), углы — радианы.

## Клиент → сервер
### `join`
```json
{"t":"join","name":"Вася","cls":"knight"}
```
Ник: 1–20 символов, уникален среди онлайн. `cls` — ключ из `config.json → classes`. При ошибке сервер шлёт `error` и закрывает соединение.

### `in` (ввод, ~30 Гц)
```json
{"t":"in","seq":123,"mx":0,"my":-1,"aim":1.57,"fire":true,
 "ability":false,"super":false,"use":false,"swap":false,"item":false}
```
- `mx`,`my` — направление движения (-1..1, нормализуется сервером).
- `aim` — угол прицела.
- `fire` — удержание огня/атаки текущим оружием.
- `ability`,`super`,`use`,`swap`,`item` — фронты действий (сервер реагирует на переход false→true). Отдельного удара рукой (`punch`) больше нет.

### `admin`
Только для создателя (иначе `error`/тост).
```json
{"t":"admin","cmd":"restart"}
{"t":"admin","cmd":"set_player","id":3,"hp":80,"coins":100,"energy":50}
```
В `set_player` поля опциональны; `hp` клампится 0..max_hp (0 → лежачий, >0 → поднять), `coins` ≥ 0, `energy` 0..energy_cap.

## Сервер → клиент
### `hello`
```json
{"t":"hello","id":1,"creator":true,"cls":"knight",
 "profile":{"coins":0,"energy":50,"stats":{"kills":0,"deaths":0,"rooms_cleared":0,"bosses_killed":0,"best_depth":0,"play_seconds":0}}}
```

### `room` (при входе/смене комнаты)
```json
{"t":"room","id":"0,0","gx":0,"gy":0,"type":"start","subtype":null,"depth":0,
 "w":24,"h":14,"rows":["111...","100..."],"doors":["N","E"],"locked":false,
 "visited":true,"cleared":true,
 "neighbors":[{"dir":"E","id":"1,0","gx":1,"gy":0,"type":"enemy","subtype":null,"depth":1,"visited":false,"cleared":false}],
 "tr":{"from":"0,0","dir":"E"}}
```
- `rows[y][x]` — `'1'` стена/препятствие, `'0'` пол. Дверные тайлы в рядах — `'0'`; при `locked=true` сервер считает их стенами и не пускает (клиент тоже для предсказания).
- `type`: `start`|`enemy`|`safe`|`boss`; `subtype` для safe: `shop`|`supplies`|`object`.
- `visited`/`cleared` — текущая комната посещена/зачищена.
- `neighbors` — известные соседние комнаты (метаданные для миникарты и подсказок у дверей); `dir` — направление двери из текущей комнаты.
- `tr` — информация о переходе для слайд-анимации: `from` — id покинутой комнаты, `dir` — направление перехода (`N`/`E`/`S`/`W` или `null` для fade, например при сборе всех в бой). У входа/рестарта `tr: null`.

### `state` (30 Гц)
```json
{"t":"state","tick":100,"phase":"playing","creator":1,"room":"0,0","locked":false,
 "players":[{"id":1,"n":"Вася","cl":"knight","x":5.5,"y":7.2,"a":1.57,
             "hp":140,"ar":80,"dn":0,"rv":0,"iv":0,"ds":0,"w":"knife"}],
 "enemies":[{"id":4,"k":"slime","x":10.2,"y":4.1,"hp":20,"mhp":28,"r":0.38,"st":0,"el":0,"sl":0}],
 "bullets":[{"id":9,"x":6,"y":7,"r":0.1,"c":"#ffd866","en":0}],
 "pickups":[{"id":3,"k":"coin","x":8,"y":5,"amt":2,"w":null,"it":null}],
 "objects":[{"id":2,"k":"shop_offer","x":12,"y":3,"price":40,"w":"pistol","it":null,"st":0}],
 "you":{"coins":10,"energy":40,"super":30,"abil_cd":0,"abil_cd_max":10,
        "weapons":["knife","pistol"],"slot":0,"item":"potion","spd_left":0,
        "dash_left":0,"dash_vx":0,"dash_vy":0},
 "ev":[{"e":"hit","x":10,"y":4,"d":12,"to":"enemy"}]}
```
- `online` — всего онлайн; `players` — только игроки в комнате клиента. `dn` — лежачий (0/1), `rv` — прогресс подъёма 0..1, `iv` — остаток неуязвимости (сек), `ds` — идёт кувырок/рывок (0/1), `w` — активное оружие.
- `enemies`: `k` — ключ из `enemies`/`bosses`, `st` — состояние ИИ (0 обычное, 1 замах, 2 рывок, 3 фитиль и т.п.), `el` — тир усиления, `sl` — замедление (0..1 фактор, 1 = не замедлен).
- `bullets`: `en` — 1 если вражеская пуля; `c` — цвет; `r` — радиус.
- `pickups`: личные (`coin`/`energy`) приходят только владельцу; `weapon` (поле `w`) и `item` (`it`) — общие.
- `objects`: `chest` (сундук, `st` 0/1 открыт), `altar`, `fountain`, `shop_offer` (`price`, `w` или `it`, `st` 0/1 продан).
- `you`: приватные данные; `spd_left` — остаток ускорения (сек), `super_active`/`super_left` — активный супер, `dash_left`/`dash_vx`/`dash_vy` — состояние рывка (для синхронизации предсказания), `seq` — последний обработанный номер ввода, `stats` — живая статистика игрока.
- Если клиент — создатель, в `state` добавляется `admin_players`: `[{"id","n","cl","hp","mhp","coins","energy","room","dn"}]` — все онлайн-игроки для окна «Участники».
- `ev` — события тика (см. ниже); приходят только релевантные комнате/глобальные.

### События (`ev`)
- `{"e":"join","n":"Вася"}`, `{"e":"leave","n":"Вася"}`, `{"e":"restart"}`, `{"e":"defeat"}`
- `{"e":"shot","id":3,"x":..,"y":..,"a":..,"w":"pistol"}`, `{"e":"hit","x":..,"y":..,"d":12,"to":"enemy"|"player"|"boss"}`
- `{"e":"explode","x":..,"y":..,"r":2.0}`, `{"e":"kill","x":..,"y":..}`, `{"e":"slash","id":3,"w":"knife","a":..,"rg":..,"arc":..}`, `{"e":"block","x":..,"y":..}` (взмах холодного оружия сбил пулю)
- `{"e":"freeze","x":..,"y":..,"r":4}`, `{"e":"heal","x":..,"y":..,"r":3}`, `{"e":"whirl","id":3,"r":2.5}`, `{"e":"telegraph","x":..,"y":..,"r":2.2,"t":0.6}`, `{"e":"tp","x":..,"y":..}`, `{"e":"chest","x":..,"y":..,"w":"pistol"}`, `{"e":"take","id":3}`, `{"e":"item","id":3,"it":"potion"}`
- `{"e":"room_clear","room":"2,-1"}`, `{"e":"boss","k":"slime_king","n":"Король слизней","x":..,"y":..}`, `{"e":"boss_phase","name":"Король слизней","id":..}`
- `{"e":"down","id":3}`, `{"e":"revive","id":3}`, `{"e":"super","id":3,"k":"whirlwind"}`, `{"e":"ability","id":3,"k":"shield"}`
- `{"e":"toast","m":"Текст"}`

### `error`
```json
{"t":"error","msg":"Ник уже занят"}
```
При ошибке `join` соединение закрывается; при прочих — остаётся.

## HTTP
- `GET {base_path}api/meta` → публичные данные контента: `classes` (имя, hp, armor, speed, skin, ability/super), `abilities`, `supers`, `weapons`, `items`, `enemies`, `bosses`, `elite_colors` (цвета усиленных врагов), `super` (макс. заряд), `world` (размеры комнаты, tile_size, player_radius, pickup_range, revive_time, starter_weapon).
- `GET {base_path}` → `static/index.html`; остальные файлы — относительными путями.

## Примечания
- При ошибке `join` соединение закрывается. Клиент при «Ник уже занят» делает до 3 повторов (гонка при перезагрузке страницы).
- При возврате ника первого вошедшего (`creator_name`) роль создателя возвращается ему; иначе при выходе создателя она временно переходит самому раннему из оставшихся.
