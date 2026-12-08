import sys, time, urllib.request
deadline=time.monotonic()+60
while time.monotonic()<deadline:
    try:
        with urllib.request.urlopen('http://127.0.0.1:19222/json/version', timeout=2) as reply:
            if reply.status==200: sys.exit(0)
    except OSError:
        pass
    time.sleep(1)
sys.exit('Chromium did not open its local control port')
