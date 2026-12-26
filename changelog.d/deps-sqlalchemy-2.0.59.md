### Changed

- **SQLAlchemy 2.0.59, pydantic 2.14.4 and python-multipart 0.0.36.** They were 2.0.49, 2.13.3 and 0.0.31. A database error that came through asyncpg as a plain `DBAPIError` now has the class for its kind, such as `OperationalError` for a deadlock. Each is still a `DBAPIError`, so the code catches them as before. The log, the operators' message about a job that was given up and `GET /api/v1/ops/health` show the new class's name.
- **`requirements.txt` pins `starlette` 1.11.2 and `opentelemetry-api` 1.46.2.** fastapi asks for both, and `setup.py` names them too.
