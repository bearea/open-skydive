"""Run the stock MLX server only for the lifetime of its owning Mac app."""
import os
import runpy
import sys
import threading


def watch_owner():
    sys.stdin.buffer.read()
    os._exit(0)


threading.Thread(target=watch_owner, daemon=True).start()
runpy.run_module("mlx_vlm.server", run_name="__main__")
