# Базовый агент предпродажной поддержки Softline Store

Агент использует каталог из `softline_catalog` и справку из `softline-knowledge-base`. Он ведёт диалог в пределах одной сессии, вызывает локальные инструменты и возвращает текст ответа. Базовый интерфейс — Python и терминал.

## Запуск

Команды выполняются из корня проекта. Укажите базовый адрес своего Chat Completions API и название модели с поддержкой function calling. Если провайдер требует токен, передайте его через `SOFTLINE_LLM_API_KEY`. При удалённом API вопросы и результаты вызовов инструментов передаются этому провайдеру.

```sh
export SOFTLINE_LLM_BASE_URL='http://127.0.0.1:8000/v1'
export SOFTLINE_LLM_MODEL='имя-модели-на-вашем-сервере'
softline_catalog/.venv/bin/python -m softline_agent chat --trace
```

Можно передать один вопрос после `chat`. В интерактивном режиме `/reset` начинает новый диалог, `/exit` завершает программу. Для подключения к веб-интерфейсу создайте один `SupportAgent` на пользовательский диалог и вызовите `ask(question)`. Конструктор принимает клиент с методом `complete(messages, tools)` и `SupportTools`. Экземпляры SQLite-слоя используйте в том же рабочем потоке, где они были открыты.

### Локальная модель на Apple Silicon

На рабочей машине установлены MLX LM 0.32.2 и веса Qwen3 4B Instruct (4-bit, около 2,3 ГБ). Они лежат в `softline_agent/.llm-venv` и `softline_agent/models/qwen3-4b` и исключены из Git.

Сервер запускается в отдельном терминале с доступом к Metal.

```sh
HF_HUB_OFFLINE=1 softline_agent/.llm-venv/bin/mlx_lm.server --model softline_agent/models/qwen3-4b --host 127.0.0.1 --port 18765 --max-tokens 700
```

Чат запускается из второго терминала.

```sh
SOFTLINE_LLM_BASE_URL=http://127.0.0.1:18765/v1 SOFTLINE_LLM_MODEL=default_model softline_catalog/.venv/bin/python -m softline_agent chat --trace
```

На другой машине установите `mlx-lm==0.32.2` в отдельное окружение и скачайте [использованную сборку весов](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit/tree/50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b).

### Веб-витрина

Для запуска веб-чата с основной моделью `qwen3.8-flash-next` через NSU выполните `/bin/sh softline_web/run.sh` из корня проекта. Скрипт берёт ключ из `SOFTLINE_LLM_API_KEY` или из настройки провайдера NSU в OpenCode. Текущая модель отображается в `/api/meta`. Для отдельной проверки с уже запущенной локальной моделью используйте `/bin/sh softline_web/run.sh --local`.

Режим `SOFTLINE_TRACE=1 /bin/sh softline_web/run.sh` выводит в журнал Uvicorn записи `softline_search`. Идентификатор `turn` связывает аргументы инструментов, результаты, причины отсева и итоговые артикулы. Для большого набора исключений журнал показывает общие счётчики и первые 100 записей. Включайте этот режим для диагностики на тестовых запросах.

Интерфейс и API доступны на [127.0.0.1:8765](http://127.0.0.1:8765/). Установите зависимости веб-сервера командой `softline_catalog/.venv/bin/python -m pip install -r softline_web/requirements.txt`. Фронтенд использует React и assistant-ui. LocalRuntime управляет диалогом, а адаптер передаёт события чата из FastAPI. На чистой копии выполните `npm --prefix softline_web/ui ci`. После изменения исходников выполните `npm --prefix softline_web/ui run build`. Карточки можно отметить для сравнения, указать количество и скачать черновик КП в PDF по шаблону Softline. При запросе КП в диалоге агент прикладывает PDF прямо к ответу.

Тема использует Manrope и цвета опубликованных стилей [softline.ru](https://softline.ru/). Бордовый `#A50F2D` отвечает за основные действия, графит `#212424` — за текст, `#F2F5F8` — за фон, `#D2DCE5` — за границы и `#697279` — за вторичный текст.

## Проверка инструментов без LLM

```sh
softline_catalog/.venv/bin/python -m softline_agent tool search_products '{"query":"Astra Linux Special Edition","intent":"product","limit":2}'
softline_catalog/.venv/bin/python -m softline_agent tool search_products '{"query":"Нужна защита корпоративной почты от фишинга","intent":"need","available":true,"limit":3}'
softline_catalog/.venv/bin/python -m softline_agent tool validate_requirements '{"offer_id":"488190","available":true,"filters":{"Тип лицензии":"Полная версия"}}'
softline_catalog/.venv/bin/python -m softline_agent tool calculate_price '{"offer_id":"488190","quantity":2}'
softline_catalog/.venv/bin/python -m softline_agent tool search_knowledge '{"query":"Как получить бухгалтерские документы?"}'
```

## Инструменты

| Имя | Данные на выходе |
|---|---|
| `search_products` | Точные совпадения либо кандидаты с сигналами поиска. |
| `get_product` | Карточка предложения по `offer_id`, включая цену, параметры и ссылку. |
| `get_license_variants` | Варианты группы по известному `offer_id`, с фильтрами и пагинацией. |
| `compare_products` | Сопоставимые сведения по двум–четырём предложениям. |
| `validate_requirements` | Результат и фактическое значение каждого ограничения. `unknown` означает, что фид не подтверждает условие. |
| `calculate_price` | Ориентир в копейках из фида и количества единиц продажи. `price_unknown` при отсутствии цены. |
| `search_knowledge` | Разделы справки с исходными URL. По умолчанию поиск ограничен правилами Store. |

Поиск по потребности по умолчанию выбирает доступные на дату выгрузки предложения. В `filters` принимаются имена параметров фида. Для обязательной платформы или функции можно передать `evidence_terms`. Поиск возвращает только кандидатов из расширенной выдачи, в чьих карточках есть указанные термины. `evidence_not_found_in_shortlist` означает, что подтверждение в просмотренных карточках отсутствует. Упоминание платформы может описывать и ограничение, поэтому `validate_requirements` возвращает цитату со статусом `mentioned` и оставляет общий статус `unknown`.

Регрессионные проверки протокола и валидации запускаются командой `python3 -m unittest softline_agent.test_agent -v`.

Цена и наличие отражают дату снимка каталога. Инструменты хранят и считают суммы в копейках, а диалоговая модель получает готовые суммы в рублях. Подтверждение совместимости требует сведений о SKU, особенно при подборе лицензии на заданное число пользователей. Типовые проверочные диалоги — поиск конкретной редакции с уточнением количества и поиск защиты почты по требованиям заказчика.
