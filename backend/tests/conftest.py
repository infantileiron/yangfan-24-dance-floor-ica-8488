import os

for key, value in {
    "DATABASE_URL": "sqlite+pysqlite:///:memory:",
    "REDIS_URL": "redis://localhost:6379/0",
    "JWT_SECRET": "test-secret-test-secret-test-secret-0123456789",
    "JWT_ISSUER": "yangfan-24-dance-floor-ica-test",
}.items():
    os.environ.setdefault(key, value)
