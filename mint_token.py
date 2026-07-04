import os, time, app

# Uses app.py's own signer and the SAME secret app.py loaded at import,
# so the token verifies against the running server.
payload = {
    "sub": "live-test-user",
    "role": "patient",
    "aud": "session",
    "exp": time.time() + 3600,
}
print(app.sign_payload(payload, app.SESSION_SECRET))