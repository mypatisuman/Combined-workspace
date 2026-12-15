# Redis Infrastructure Notes

Redis serves three roles in the Combined WS modular monolith:
1. Celery task broker (`CELERY_BROKER_URL`, DB `1`).
2. Celery result backend (`CELERY_RESULT_BACKEND`, DB `2`).
3. Sliding-window rate limiting & short-lived cache (`REDIS_URL`, DB `0`).
