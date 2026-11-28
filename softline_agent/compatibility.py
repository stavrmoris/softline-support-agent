"""Evidence rules for compatibility questions and reviewed manufacturer references."""
import re

from softline_catalog.catalog import normalize

QUESTION = re.compile(
    r"совместим|поддержива|запустит|\b(?:пойдет|заработает|работает|работать)\b.{0,32}\b(?:на|под|с)\b|"
    r"можно ли .{0,50}установить",
    re.I,
)
CLAIM = re.compile(
    r"\b(?:не\s+)?(?:поддерживается|поддерживают|поддерживает|совместим[аыо]?|"
    r"несовместим[аыо]?|нет совместимости|не\s+подходит|работает|работают|запустится|заработает|пойдет)\b", re.I,
)
UNCERTAINTY = re.compile(
    r"не (?:подтвержд\w*|наш[её]л|найден\w*|известн\w*|могу (?:сказать|подтвердить))|"
    r"нет (?:сведений|данных|подтверждения)|(?:нужно|стоит|следует) (?:проверить|уточнить|подтвердить)|"
    r"зависит от|проверьте|уточните|не указано|данных недостаточно|требует проверки",
    re.I,
)
ONE_C = re.compile(r"(?<!\w)1[сc](?!\w)")
ALT_11 = re.compile(r"\bальт(?:\s+рабочая\s+станция)?\s*11\b")
REFERENCED_PLATFORM = re.compile(r"\bна (?:ней|этой\s+(?:ос|системе)|этом\s+альте)\b")

UNCONFIRMED = (
    "По данным каталога совместимость этой связки подтвердить не удалось. "
    "Для проверки нужны точные версии программы и системы, а также способ запуска. "
    "Какие версии планируете использовать?"
)


def asks_compatibility(question):
    return bool(QUESTION.search(normalize(question)))


def unsupported_claim(answer):
    for line in re.split(r"(?<=[.!?;])\s+|\n|\b(?:но|поэтому|следовательно)\b", normalize(answer)):
        if CLAIM.search(line) and not UNCERTAINTY.search(line) and not line.rstrip().endswith("?"):
            return True
    return False


def manufacturer_reference(question, context=""):
    """Return reviewed facts only for the products and versions named in the question."""
    question = normalize(question)
    if not ONE_C.search(question):
        return None
    platform_explicit = ALT_11.search(question)
    platform_referenced = REFERENCED_PLATFORM.search(question) and ALT_11.search(normalize(context))
    if not (platform_explicit or platform_referenced):
        return None
    if not (asks_compatibility(question) or REFERENCED_PLATFORM.search(question)):
        return None
    return (
        "**Нативный клиент 1С на «Альт Рабочей станции 11» пока не подтверждён.** "
        "В матрице 1С для тонкого и толстого клиента указана «Альт Рабочая станция 10» / К10. "
        "Для версии 11 нужно сверить конкретный релиз платформы и архитектуру.\n\n"
        "### Что проверить перед закупкой\n"
        "- **Нативный клиент.** Уточните релиз платформы 1С, конфигурацию и архитектуру ПК. "
        "Протестируйте на одном ПК запуск и рабочие операции, особенно печать, ЭП и внешние компоненты, если они нужны.\n"
        "- **Веб-клиент.** 1С указывает поддерживаемые браузеры для Linux. Уточните, опубликована ли база и доступны ли через браузер нужные операции.\n"
        "- **Сервер.** Если разворачиваете его сами, отдельно сверьте ОС сервера и СУБД. Если сервер уже есть, проверьте доступ к нему с рабочих мест.\n\n"
        "У вас уже есть база 1С с доступом через браузер или нужен локальный клиент на рабочих местах?\n\n"
        "[Системные требования 1С](https://v8.1c.ru/tekhnologii/systemnye-trebovaniya-1s-predpriyatiya-8/operatsionnye-sistemy/)"
    )
