import sys, qi
for port in sys.argv[1:]:
    s = qi.Session()
    try:
        s.connect(f"tcp://127.0.0.1:{port}")
        m = s.service("ALMotion")
        print(port, "-> ALMotion OK, robotIsWakeUp =", m.robotIsWakeUp())
    except Exception as e:
        print(port, "-> eroare:", e)
