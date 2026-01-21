import os
import sys

# التأكد من تثبيت hypercorn
try:
    import hypercorn
except ImportError:
    print("Installing Hypercorn...")
    os.system('.venv\\Scripts\\pip install hypercorn')

# أمر التشغيل
cmd = '.venv\\Scripts\\hypercorn app:app --bind 0.0.0.0:5001 --certfile cert.pem --keyfile key.pem --reload --access-log -'

print(f"Starting WSGI Server (Hypercorn) on https://127.0.0.1:5001")
print("Press Ctrl+C to stop.")

os.system(cmd)
