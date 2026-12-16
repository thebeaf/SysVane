"""SysVane entry point.  Run:  python main.py"""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()      # CPU benchmark worker processes (needed for the .exe build)
    from sysvane.app import main
    sys.exit(main())
