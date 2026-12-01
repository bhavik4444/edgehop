#!/usr/bin/env python3
"""Run edgehop straight from a checkout: python3 phone_mouse.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from edgehop import main  # noqa: E402

if __name__ == "__main__":
    main()
