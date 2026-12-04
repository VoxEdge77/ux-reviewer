# Образ бэкенда «UX-рецензент сайта» (FastAPI + uvicorn).
# Сборка: docker compose build (версия: $env:APP_VERSION="1.0.0" перед сборкой).
FROM python:3.13-slim

# Вывод логов без буфера; .pyc не пишем (файлы кода только для чтения).
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Пользователь без root и без домашней папки с правами на код.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app

# Сначала зависимости: слой кэшируется, пока requirements.txt не меняется.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Только нужный код; владелец — root, у пользователя app — только чтение.
COPY api.py agent.py openai_module.py page_fetcher.py page_parser.py ./

# Версия приложения: печатается в логе при старте. Объявлена после
# установки зависимостей, чтобы новая версия не сбрасывала кэш pip-слоя.
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

USER app

EXPOSE 8000

# Проверка живости средствами Python (curl в slim-образе нет).
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"]

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
