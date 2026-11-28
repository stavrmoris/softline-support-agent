"""Constraints stated by the customer and markers of unfinished customer replies."""
import re

from softline_catalog.catalog import normalize

HOME = re.compile(r"домашн\w+\s+(?:пк|компьютер\w*|ноутбук\w*|устройств\w*)|для дома|для личного (?:пк|использования)")
SOFTWARE = re.compile(r"\b(?:по|софт|программ\w*|приложени\w*)\b")
REQUEST = re.compile(r"\b(?:какие|какой|какая|какое|посовету\w*|порекоменд\w*|подбер\w*|подбери\w*|нужн\w*|постав\w*|установ\w*|накат\w*)\b")
FILLER = re.compile(
    r"\b(?:мне|лучше|можно|стоит|что|на|для|мой|моем|еще|вообще|себе|нов\w*|сво\w*|"
    r"\w{0,2}-?нибудь|полезн\w*|базов\w*|пк|компьютер\w*|ноутбук\w*|windows|macos|linux|"
    r"домашн\w*|рабоч\w*|личн\w*|повседневн\w*|использован\w*|\d+)\b"
)
BUSINESS = re.compile(r"коммерческ|корпоратив|для бизнеса|для организаций|для компаний|для серверов")
DRAFT = re.compile(
    r"^\s*(?:[-*•👉]+\s*)?(?:\*\*)?(?:проверю|поищу|продолжу поиск|сначала проверю|"
    r"следующий вызов|вызову инструмент|нужно вызвать инструмент)\b[^\n]*[.!…]?\s*$", re.I | re.M
)

CLARIFICATION_PROMPT = (
    "Ты консультант по выбору программ. Пользователь назвал окружение, но не назвал задачи. "
    "Ответь по-русски двумя короткими предложениями. Объясни, что выбор зависит от задач, "
    "приведи несколько разных задач как ориентиры и задай один вопрос. "
    "Не выдавай товар, марку или категорию за уже выбранную клиентом. Не используй инструменты, ссылки и JSON."
)
CLARIFICATION_FALLBACK = (
    "Начните с программ под ваши задачи: браузер, работа с документами, резервные копии, игры или монтаж. "
    "Для чего в основном используете компьютер?"
)


def open_software_request(question):
    query = normalize(question)
    if not SOFTWARE.search(query) or not REQUEST.search(query):
        return False
    rest = query
    for pattern in (HOME, SOFTWARE, REQUEST, FILLER):
        rest = pattern.sub(" ", rest)
    return not re.search(r"\w", rest)


def home_recommendation(question, previous=""):
    query = normalize(question)
    if re.search(r"для (?:компании|организации|бизнеса|сервера)|корпоративн", query):
        return False
    return bool(HOME.search(query) or (previous and HOME.search(normalize(previous))))


def business_only(record):
    params = record.get("params") or {}
    scope = " ".join(params.get("Тип организации", []) + params.get("Назначение", []))
    return bool(BUSINESS.search(normalize(scope + " " + (record.get("name") or ""))))
