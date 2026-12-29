import os
import threading
import time
from http.client import HTTPConnection, HTTPException

THREADS = 10
PAUSE = THREADS / float(os.environ["RATE"])


def customer():
    due = time.monotonic()
    while True:
        due += PAUSE
        time.sleep(max(0, due - time.monotonic()))
        connection = HTTPConnection("shop", timeout=5)
        try:
            connection.request("GET", "/")
            connection.getresponse().read()
        except (OSError, HTTPException) as error:
            print(f"no answer: {error!r}", flush=True)
        finally:
            connection.close()


for _ in range(THREADS):
    threading.Thread(target=customer).start()
