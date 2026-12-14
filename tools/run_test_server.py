#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试用启动器：python tools/run_test_server.py <port> <data_dir> [user:pass]

与 server.py 的 main() 等价地起一个绑定 127.0.0.1 的服务，但不打开浏览器、不写项目目录里的
server.log / port.txt，方便自动化冒烟测试。
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

port = int(sys.argv[1])
os.environ["FREEMUSIC_DATA"] = sys.argv[2]
if len(sys.argv) > 3 and sys.argv[3]:
    auth = sys.argv[3]
    os.environ["FREEMUSIC_AUTH"] = auth

import server  # noqa: E402

if len(sys.argv) > 3 and sys.argv[3]:
    server.AUTH_CREDS = tuple(sys.argv[3].split(":", 1)) if ":" in sys.argv[3] else ("freemusic", sys.argv[3])
server.PORT = port

srv = server.Server(("127.0.0.1", port), server.Handler)
print("LISTENING %d" % port, flush=True)
try:
    srv.serve_forever()
except KeyboardInterrupt:
    pass
