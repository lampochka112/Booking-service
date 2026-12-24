# Сервис бронирования общих ресурсов (backend)
 
FastAPI, SQLAlchemy, SQLite, JWT.
 
## Запуск
    cp .env.example .env    # задайте SECRET_KEY и пароль администратора
    docker build -t booking .
    docker run --env-file .env -p 8000:8000 -v booking-data:/data booking
 
Без Docker (переменные из .env.example задаются в окружении):
 
    pip install -r requirements.txt
    uvicorn app.main:app --reload
 
Сайт: http://localhost:8000
Документация API (Swagger): http://localhost:8000/docs
 
Если открыть `app/static/index.html` как файл, сайт работает в демо-режиме без сервера.
Тесты: `python -m pytest`
 
## Соответствие требованиям
| Требование | Реализация |
|---|---|
| Календарь и доступность | `GET /bookings`, `GET /resources/{id}/availability` |
| Бронирование | `POST`, `PUT`, `DELETE /bookings` |
| Уведомления | `GET /notifications`, письма по SMTP (если задан `SMTP_HOST`) |
| Синхронизация календарей | подписка `GET /calendar/{calendar_token}.ics` |
| Защита от двойной брони | проверка пересечений в транзакции, ответ 409 |
| Управление ресурсами | `/resources`, поле `responsible_id` |
 
## Роли
- Администратор (создаётся из `ADMIN_EMAIL`): создаёт и удаляет ресурсы, назначает ответственных.
- Ответственный: редактирует свой ресурс, меняет и отменяет брони на него.
- Сотрудник: бронирует, управляет своими бронями.
 
Время передаётся в ISO 8601 с часовым поясом, хранится в UTC.
Ссылка на .ics секретная: любой, кто её знает, видит ваши брони.
Для подписки из Google Calendar сервис должен быть доступен из интернета.
 
## Ограничения
SQLite рассчитан на один сервер и небольшую нагрузку. Миграций нет.
 
