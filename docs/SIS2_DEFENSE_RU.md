# Подготовка к защите SIS 2

## Что мы сделали

Это реализация URL Shortener из SIS 1 на Python. Сервис создаёт короткие ссылки, возвращает HTTP-редирект, проверяет срок ссылки и показывает приблизительное количество переходов. PostgreSQL и Redis настоящие, работают в Docker. Кроме REST есть gRPC, чтобы сравнить одинаковые операции. README содержит диаграммы, запуск и границы реализации.

Полную инфраструктуру из SIS 1 мы не развернули: нет балансировщика, нескольких реплик API, standby PostgreSQL и TLS. В текущем SIS 2 главное — интерфейс, идемпотентность, таймауты, повторы и реальные измерения. Не говори, что здесь уже доказаны 100 млн строк, 5 000 RPS или p99 <50 мс.

## Что запускать перед преподавателем

В первой вкладке терминала:

```bash
docker compose up -d --wait postgres redis
uv sync --python 3.12 --frozen
cp .env.example .env
uv run --env-file .env python -m shortener.main
```

Если .env уже настроен, повторно копировать его не нужно. Во второй вкладке:

```bash
uv run --env-file .env python scripts/demo.py
uv run pytest -q
```

Затем показать `README.md`, `proto/shortener.proto` и `docs/MEASUREMENTS.md`. Если просят измерения заново:

```bash
uv run --env-file .env python scripts/benchmark.py --requests 500 --trials 3 --concurrency 1 16 --output benchmarks/results/local.json
uv run python scripts/summarize_benchmark.py
```

## Как проходит запрос

Создание: HTTP или gRPC адаптер → общий сервис → PostgreSQL-транзакция → ответ с кодом.

Редирект: HTTP GET /code → Redis → при промахе PostgreSQL → 302 Location. Браузер сам открывает исходный адрес. После выбора редиректа API накапливает увеличение счётчика.

Сравнение протоколов: HTTP GET /api/v1/links/code и gRPC ResolveLink возвращают одинаковую информацию, не увеличивая счётчик. Их нельзя путать с публичным 302: 302 не содержит полный объект ссылки.

## Идемпотентность на конкретном примере

Я отправил URL с ключом `order-123`. База сохранила ссылку, но ответ потерялся. Я не знаю, прошло ли создание. Повторяю тот же URL с тем же ключом. Вместо второй ссылки получаю первоначальный код.

Таблица idempotency_keys хранит владельца, ключ, хэш тела и код результата. Резервирование ключа, создание ссылки и запись результата выполняются одной транзакцией. Конкурентная вставка того же ключа ждёт либо получает временную ошибку по таймауту. Другое тело с тем же действующим ключом даёт HTTP 409 / gRPC ALREADY_EXISTS.

Ключ живёт 24 часа. Это не обещание «ровно один раз навсегда». Важно: idempotency key относится к операции создания, short code — к готовой ссылке, batch_id — к пакету статистики. Это три разные сущности.

## Таймауты и повторы

Timeout — ограничение времени ожидания. Deadline — крайний срок всей операции. Они нужны, чтобы запрос не занимал ресурсы бесконечно.

Сервер ограничивает операцию одной секундой. Клиент может дать меньший бюджет. PostgreSQL ограничивает выполнение SQL, ожидание блокировки и ожидание соединения. Redis имеет короткие socket timeouts. Это защитные пределы, а не доказательство p99 <50 мс.

SDK делает максимум три попытки с одним и тем же ключом и телом. Между ними exponential backoff с jitter: увеличивающаяся случайная пауза. На все попытки есть общий лимит две секунды. Ошибки URL, авторизации и конфликт ключа не повторяются.

Таймаут после записи не означает, что транзакция точно отменена. Она могла успеть зафиксироваться. Поэтому повторы безопасны только с идемпотентностью.

## Что означает код Python

| Понятие | Смысл в этом проекте |
|---|---|
| FastAPI | HTTP-маршруты, проверка тела запроса, JSON и OpenAPI |
| Uvicorn | Сервер, принимающий HTTP-соединения и вызывающий приложение |
| grpc.aio | Асинхронный gRPC-сервер и клиент |
| Protobuf и .proto | Формат сериализации и схема сообщений/RPC |
| Generated stub | Сгенерированный клиент вызовов, а не бизнес-логика |
| async def | Функция, которая может приостанавливаться на ожидании |
| await | Ожидание I/O без блокировки всего event loop |
| Event loop | Планирует выполнение асинхронных задач; не превращает Python-код автоматически в параллельный |
| Pydantic | Проверяет поля и типы JSON; бизнес-правила проверяет ещё и domain/service |
| Connection pool | Переиспользует ограниченное число соединений с БД |
| Transaction | Несколько SQL-изменений фиксируются либо откатываются вместе |
| Fingerprint | SHA-256 от тела операции для сравнения повторных запросов |
| Cache-aside | Приложение проверяет кэш, а при промахе читает БД и заполняет кэш |
| Batch | Пакет увеличений счётчиков |

## Почему REST, если gRPC быстрее в тесте

REST не объявляется «быстрее» или «лучше во всём». В локальных измерениях этого проекта gRPC быстрее. Но обычный браузер следует HTTP 302 без RPC-клиента. Поэтому публичная ссылка остаётся HTTP, а REST/JSON удобен для небольшого API создания и статистики. gRPC полезен для внутреннего взаимодействия сервисов и сравнения.

Тест сравнивает HTTP/1.1 + JSON + HTTPX с gRPC/HTTP2 + Protobuf. Разница включает весь стек, клиент, пул соединений и серверный адаптер, а не только бинарный формат. Тела меньше не означает, что измерен весь трафик: заголовки и сетевые кадры не посчитаны.

## Как честно объяснить результаты

Посмотри точные числа в MEASUREMENTS.md. Там три прогона, по 500 запросов на каждую комбинацию операции и конкуренции. Публикуются p50/p95/p99, достигнутый RPS, ошибки и размеры тел. Сырые значения сохранены в JSON.

Closed-loop означает, что каждый worker отправляет следующий запрос после ответа на предыдущий. Это не генератор фиксированных 5 000 запросов/с. Кэш прогрет, код горячий, база маленькая. HTTP p99 при 16 клиентах превышает исходную цель 50 мс; это ограничение, а не скрытая успешная проверка SIS 1.

Следующие шаги: профилировать клиент и сервер отдельно, проверить другой HTTP-стек/HTTP2 и несколько процессов, использовать open-loop нагрузку и репрезентативный объём данных.

## Рассказ на английском примерно на пять минут

My SIS 2 project implements the URL shortener that I designed in SIS 1. It creates short links, redirects browsers to the original URLs, supports expiration, and stores approximate redirect counts. I used Python, FastAPI, PostgreSQL and Redis. I also implemented a gRPC interface for a measured comparison with REST and JSON.

The two interfaces share the same application service and repository. This matters because I want to compare equivalent work. For example, the REST resolve endpoint and the gRPC ResolveLink method return the same link information without changing the redirect counter. The public browser redirect is measured separately because its response is a 302 with a Location header, not a full link object.

The most important addition is idempotent creation. Every create request includes an idempotency key. The database stores this key together with the owner, a request fingerprint and the resulting short code. The reservation, link creation and saved result are committed in one transaction. If the response is lost and the client retries with the same key and payload, it receives the same link. A different payload with the same active key returns a conflict. The key is retained for twenty-four hours, so this is a bounded guarantee.

I also implemented explicit deadlines and retry limits. The server has a maximum operation budget. The database pool, SQL statements, locks and Redis socket operations have their own time limits. The client allows up to three attempts with exponential backoff and jitter, within a total two-second deadline. It retries temporary network or availability failures, but not validation, authentication or idempotency conflicts. Importantly, a timeout does not prove that a write was not committed, which is why a retry must use the same idempotency key.

For redirects, the service checks Redis first and reads PostgreSQL on a cache miss. It checks expiration even on cache hits. Redis is replaceable, while PostgreSQL is the source of truth. Redirect counts are buffered and written in batches. A batch identifier prevents a repeated batch from adding its increments twice. However, process failure can lose buffered counts, so I explicitly describe these statistics as approximate.

I measured latency and application payload size using real local services. The benchmark warms connections, runs three trials at two concurrency levels, records failures, and saves raw samples. In this implementation gRPC has lower measured latency and smaller payloads. I still keep HTTP redirects because ordinary browsers can follow them directly. The measurements do not prove that every gRPC application is faster or that this prototype meets the original production capacity requirements.

There are important limits. The benchmark is closed-loop, uses a warm cache and a small dataset, and runs on one machine without TLS. The HTTP tail latency at higher concurrency exceeds the original fifty-millisecond target. I would investigate client and server overhead separately and run an open-loop test before making a production performance claim.

Finally, the repository includes tests for concurrent creation, lost responses, deadlines, cache fallback, ownership, expiration and batch deduplication. The README contains architecture diagrams, run commands and an explanation of the tradeoffs. This makes both the implementation and the measurements reproducible.

## Вопросы преподавателя

**Почему не gRPC для перехода?** Браузер ожидает HTTP-ответ с Location. Обычный gRPC-ответ сам по себе не является браузерным редиректом.

**Почему не WebSocket?** Нет задачи двустороннего потока событий. Добавление постоянного канала не решает потребность обычного открытия ссылки.

**Можно ли дважды создать ссылку на один URL?** Да, с разными idempotency keys. Идемпотентность защищает повтор операции, а не запрещает одинаковые URL.

**Если запрос отменён, база точно не изменилась?** Нет: отмена могла прийти после commit. Повтор с тем же ключом возвращает сохранённый результат.

**Твои тесты поднимают mock-базу?** Нет, основная интеграционная проверка использует PostgreSQL и Redis в Docker. Для отдельных ошибок намеренно вводятся контролируемые сбои, что видно в тестах.

**Где распределённая отказоустойчивость?** Пока не развёрнута. Standby, балансировщик, TLS и Kubernetes относятся к дальнейшему развёртыванию. Я не выдаю схему SIS 1 за работающий кластер.

**Зачем нужен uv.lock?** Он фиксирует версии Python-зависимостей, чтобы повторный запуск не подбирал произвольные новые версии.

**Что сдавать?** Ссылку на собственный Git-репозиторий с кодом, README, тестами и измерениями. Перед публикацией нужно прочитать код и уметь пройти по функциям в его карте. Дедлайн известен из курса/формы; дату в этом проекте мы не выдумываем.
