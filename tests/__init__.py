import os

# Seed the environment for tests before application modules are imported
os.environ.setdefault("SESSION_SECRET", "test-session-secret-seeded-by-init")
os.environ.setdefault("MEDSGUARD_HMAC_SECRET", "test-hmac-secret-seeded-by-init")
