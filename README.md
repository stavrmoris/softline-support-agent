# Softline Support Agent

Веб-чат для консультаций по каталогу Softline, расчёта стоимости и формирования PDF-КП. В проект входят кабинет оператора, база знаний, поиск по товарному фиду и отдельная демонстрационная витрина.

## Запуск из свежего клона

Нужны Python 3.11 с SQLite FTS5 и Node.js 20.19+ или 22.12+.

```sh
python3.11 -m venv softline_catalog/.venv
softline_catalog/.venv/bin/python -m pip install -r softline_catalog/requirements-search.txt -r softline_web/requirements.txt
npm --prefix softline_web/ui ci
npm --prefix softline_web/ui run build
```

Подготовьте ONNX-модель и токенизатор по [инструкции каталога](softline_catalog/README.md#установка-и-обновление). Для первого запуска соберите локальный снимок. Если есть готовый каталог, скопируйте `catalog.sqlite3`, `catalog.images.sqlite3` и совместимый `semantic.npz` в `softline_catalog/`.

```sh
softline_feed_tmp=$(mktemp -d)
curl --fail --show-error --silent https://store.softline.ru/feeds/Mindbox.yml.gz -o "$softline_feed_tmp/Mindbox.yml.gz"
gzip -dc "$softline_feed_tmp/Mindbox.yml.gz" > "$softline_feed_tmp/Mindbox.xml"
softline_catalog/.venv/bin/python -m softline_catalog.build_index "$softline_feed_tmp/Mindbox.xml"
softline_catalog/.venv/bin/python -m softline_catalog.images "$softline_feed_tmp/Mindbox.xml"
softline_catalog/.venv/bin/python -m softline_catalog.semantic
```

Задайте `SOFTLINE_LLM_API_KEY` в окружении или используйте локальную конфигурацию NSU в OpenCode. По умолчанию веб-сервис использует `qwen3.8-flash-next`. Для другого провайдера задайте `SOFTLINE_LLM_BASE_URL` и `SOFTLINE_LLM_MODEL`.

```sh
sh softline_web/run.sh
```

- [Клиентский чат](http://127.0.0.1:8765/)
- [Кабинет оператора](http://127.0.0.1:8765/operator) и [настройка учётной записи](softline_web/README_OPERATOR.md)
- [Демонстрационная витрина](softline_store_demo/README.md)
- [База знаний](softline-knowledge-base/README.md)

После запуска веб-сервис проверяет фид каждые восемь часов. Интервал задаётся через `SOFTLINE_FEED_REFRESH_HOURS`. Операционная база создаётся локально при первом запуске.

## Проверки

```sh
softline_catalog/.venv/bin/python -m unittest discover -s softline_web -q
softline_catalog/.venv/bin/python -m unittest softline_agent.test_agent softline_catalog.test_refresh -q
```
